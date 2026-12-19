"""CLI subprocess tests for framecraft ocr: local text targets.

Two kinds of oracle. A stub helper (written into each test's temporary
tree and named by ``FRAMECRAFT_OCR_HELPER``) answers with canned lines and
records a decoded pixel of the image it received, so the output shape, the
floor/ceil/clip box arithmetic, the reading order, the slug naming and
de-duplication, the confidence filter, truncation, the ``--output`` file's
fitness for ``create --targets``, the project route's redactions and
read-only behaviour, the temporary image's removal, and every exit-4
failure (helper nonzero, invalid JSON, timeout, no helper at all) are
proven without Vision. The real-helper tests are skipped unless macOS has
a working ``xcrun swiftc``; they render a word in the bundled sans font,
assert the recognized label and that its box holds the glyph ink within
6 pixels, and prove the compiled helper is cached and reused. Every run
points ``XDG_CACHE_HOME`` at a temporary directory, one per test for the
stub tests and one shared per module for the real-helper tests, so nothing
is written under the real ``~/.cache``.
"""

from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from PIL import Image, ImageDraw

from tests.test_cli_subprocess import _make_exif_oriented, _read_json, _run_cli

FILL = "#1E1A16"
FILL_RGBA = (30, 26, 22, 255)

# The stub helper: pure stdlib, so it runs under any python3 the shebang
# finds. It decodes the received PNG's pixels itself, reports the PNG's
# own header size, prints the canned lines and appends what it saw (the
# received image path, plus a probed pixel when asked) to a record file.
_STUB_SOURCE = '''#!/usr/bin/env python3
"""Stub OCR helper: canned lines, plus a decoded pixel of the image received."""
import json
import os
import struct
import sys
import time
import zlib


def read_png(path):
    data = open(path, "rb").read()
    if data[:8] != b"\\x89PNG\\r\\n\\x1a\\n" or data[12:16] != b"IHDR":
        raise ValueError("not a png")
    width, height = struct.unpack(">II", data[16:24])
    channels = {0: 1, 2: 3, 4: 2, 6: 4}[data[25]]
    stride = width * channels
    chunks = []
    position = 8
    while position + 12 <= len(data):
        length = struct.unpack(">I", data[position : position + 4])[0]
        kind = data[position + 4 : position + 8]
        if kind == b"IDAT":
            chunks.append(data[position + 8 : position + 8 + length])
        position += 12 + length
    raw = zlib.decompress(b"".join(chunks))
    rows = []
    previous = bytes(stride)
    offset = 0
    for _ in range(height):
        filter_type = raw[offset]
        offset += 1
        row = bytearray(raw[offset : offset + stride])
        offset += stride
        if filter_type == 1:
            for i in range(channels, stride):
                row[i] = (row[i] + row[i - channels]) & 0xFF
        elif filter_type == 2:
            for i in range(stride):
                row[i] = (row[i] + previous[i]) & 0xFF
        elif filter_type == 3:
            for i in range(stride):
                left = row[i - channels] if i >= channels else 0
                row[i] = (row[i] + ((left + previous[i]) >> 1)) & 0xFF
        elif filter_type == 4:
            for i in range(stride):
                left = row[i - channels] if i >= channels else 0
                above = previous[i]
                corner = previous[i - channels] if i >= channels else 0
                target = left + above - corner
                pa = abs(target - left)
                pb = abs(target - above)
                pc = abs(target - corner)
                picked = (
                    left
                    if pa <= pb and pa <= pc
                    else (above if pb <= pc else corner)
                )
                row[i] = (row[i] + picked) & 0xFF
        rows.append(bytes(row))
        previous = rows[-1]
    return width, height, channels, b"".join(rows)


def main():
    with open(os.environ["FRAMECRAFT_OCR_STUB_CONFIG"]) as stream:
        config = json.load(stream)
    mode = config.get("mode", "ok")
    if mode == "fail":
        sys.stderr.write("stub helper failed on purpose\\n")
        return 1
    if mode == "invalid":
        sys.stdout.write("this is not json\\n")
        return 0
    if mode == "hang":
        time.sleep(60)
        return 0
    width, height, channels, pixels = read_png(sys.argv[1])
    sys.stdout.write(
        json.dumps(
            {"width": width, "height": height, "lines": config.get("lines", [])},
            sort_keys=True,
        )
    )
    if config.get("record"):
        entry = {"image": sys.argv[1]}
        if config.get("probe") is not None:
            x, y = config["probe"]
            start = (y * width + x) * channels
            entry["pixel"] = list(pixels[start : start + channels])
        with open(config["record"], "a") as stream:
            stream.write(json.dumps(entry) + "\\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
'''


def _plain_png(path: Path, width: int = 10, height: int = 8) -> None:
    Image.new("RGB", (width, height), (240, 240, 240)).save(path, "PNG")


def _make_secret_png(path: Path, width: int = 24, height: int = 18) -> None:
    """A gray source whose centre holds a distinctive magenta block."""
    image = Image.new("RGB", (width, height), (128, 128, 128))
    for y in range(6, 12):
        for x in range(8, 16):
            image.putpixel((x, y), (255, 0, 255))
    image.save(path, "PNG")


class OcrFixture(unittest.TestCase):
    def setUp(self) -> None:
        self._temp = tempfile.TemporaryDirectory(prefix="framecraft-ocr-")
        self.addCleanup(self._temp.cleanup)
        self.tmp = Path(self._temp.name)
        self.cache = self.tmp / "cache"
        self.cache.mkdir()
        self.stub = self.tmp / "stub-helper.py"
        self.stub.write_text(_STUB_SOURCE)
        self.stub.chmod(0o755)
        self.record = self.tmp / "record.jsonl"
        self._config: Path | None = None

    def configure(self, **payload) -> None:
        self._config = self.tmp / "stub-config.json"
        self._config.write_text(json.dumps(payload))

    def ocr(self, *args: str, stub: bool = True, env: dict | None = None):
        variables = {"XDG_CACHE_HOME": str(self.cache), "FRAMECRAFT_OCR_HELPER": ""}
        if stub:
            variables["FRAMECRAFT_OCR_HELPER"] = str(self.stub)
            if self._config is not None:
                variables["FRAMECRAFT_OCR_STUB_CONFIG"] = str(self._config)
        return _run_cli("ocr", *args, cwd=self.tmp, env={**variables, **(env or {})})


class TestStubOcr(OcrFixture):
    def test_output_shape_rounding_clipping_and_temporary_removal(self) -> None:
        image = self.tmp / "shot.png"
        _plain_png(image, 10, 8)
        self.configure(
            record=str(self.record),
            lines=[
                {
                    "text": "Search",
                    "confidence": 1.0,
                    "x": 2.2,
                    "y": 1.1,
                    "width": 4.5,
                    "height": 2.9,
                },
                {
                    "text": "Edge",
                    "confidence": 0.9,
                    "x": -1.5,
                    "y": -0.2,
                    "width": 20.0,
                    "height": 9.0,
                },
                {
                    "text": "Outside",
                    "confidence": 0.9,
                    "x": 20.0,
                    "y": 0.0,
                    "width": 2.0,
                    "height": 2.0,
                },
            ],
        )
        result = self.ocr(str(image))
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        payload = json.loads(result.stdout)
        self.assertEqual(payload["version"], 1)
        self.assertEqual(payload["engine"], "apple-vision")
        self.assertEqual(payload["image_size"], [10, 8])
        self.assertNotIn("truncated", payload)
        # Search: floor(2.2), floor(1.1), ceil(6.7), ceil(4.0).
        self.assertEqual(
            payload["targets"]["text-search"],
            {"x": 2, "y": 1, "width": 5, "height": 3, "label": "Search"},
        )
        # Edge: minimum edges clipped up to 0, maximum edges down to the image.
        self.assertEqual(
            payload["targets"]["text-edge"],
            {"x": 0, "y": 0, "width": 10, "height": 8, "label": "Edge"},
        )
        # Outside: no positive area after clipping, dropped.
        self.assertNotIn("text-outside", payload["targets"])
        self.assertEqual(len(payload["targets"]), 2)
        # The helper received one temporary PNG, removed by the time the
        # command returned.
        entries = [json.loads(line) for line in self.record.read_text().splitlines()]
        self.assertEqual(len(entries), 1)
        received = Path(entries[0]["image"])
        self.assertTrue(received.name.startswith("framecraft-ocr-"))
        self.assertTrue(received.name.endswith(".png"))
        self.assertFalse(received.exists())

    def test_ordering_is_top_to_bottom_then_left_to_right(self) -> None:
        image = self.tmp / "shot.png"
        _plain_png(image, 12, 10)
        self.configure(
            lines=[
                {
                    "text": "Third",
                    "confidence": 1.0,
                    "x": 1.0,
                    "y": 5.0,
                    "width": 3.0,
                    "height": 2.0,
                },
                {
                    "text": "Second",
                    "confidence": 1.0,
                    "x": 6.0,
                    "y": 2.0,
                    "width": 3.0,
                    "height": 2.0,
                },
                {
                    "text": "First",
                    "confidence": 1.0,
                    "x": 3.0,
                    "y": 2.0,
                    "width": 3.0,
                    "height": 2.0,
                },
            ]
        )
        result = self.ocr(str(image))
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        payload = json.loads(result.stdout)
        self.assertEqual(
            [entry["name"] for entry in payload["lines"]],
            ["text-first", "text-second", "text-third"],
        )
        self.assertEqual(list(payload["targets"]), ["text-first", "text-second", "text-third"])

    def test_slug_names_dedupe_and_cuts(self) -> None:
        image = self.tmp / "shot.png"
        _plain_png(image, 200, 20)
        self.configure(
            lines=[
                {
                    "text": "Save changes",
                    "confidence": 1.0,
                    "x": 0.0,
                    "y": 0.0,
                    "width": 3.0,
                    "height": 2.0,
                },
                {
                    "text": "Save  Changes!!",
                    "confidence": 1.0,
                    "x": 50.0,
                    "y": 0.0,
                    "width": 3.0,
                    "height": 2.0,
                },
                {
                    "text": "PyPI",
                    "confidence": 1.0,
                    "x": 100.0,
                    "y": 0.0,
                    "width": 3.0,
                    "height": 2.0,
                },
                {
                    "text": "A" * 60,
                    "confidence": 1.0,
                    "x": 150.0,
                    "y": 0.0,
                    "width": 3.0,
                    "height": 2.0,
                },
                {
                    "text": "X" * 250,
                    "confidence": 1.0,
                    "x": 0.0,
                    "y": 10.0,
                    "width": 3.0,
                    "height": 2.0,
                },
            ]
        )
        result = self.ocr(str(image))
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        targets = json.loads(result.stdout)["targets"]
        self.assertIn("text-save-changes", targets)
        self.assertIn("text-save-changes-2", targets)
        self.assertIn("text-pypi", targets)
        # The whole name cuts to 40 characters; the label cuts to 200.
        self.assertEqual(f"text-{'a' * 35}", f"text-{'a' * 60}"[:40])
        self.assertIn(f"text-{'a' * 35}", targets)
        long_entry = targets[f"text-{'x' * 250}"[:40]]
        self.assertEqual(long_entry["label"], "X" * 200)
        for name in targets:
            self.assertLessEqual(len(name), 40, name)

    def test_empty_slug_names_the_line_text_line(self) -> None:
        image = self.tmp / "shot.png"
        _plain_png(image, 20, 10)
        self.configure(
            lines=[
                {"text": "***", "confidence": 1.0, "x": 0.0, "y": 0.0, "width": 3.0, "height": 2.0},
                {"text": "###", "confidence": 1.0, "x": 8.0, "y": 4.0, "width": 3.0, "height": 2.0},
                {
                    "text": "line",
                    "confidence": 1.0,
                    "x": 8.0,
                    "y": 8.0,
                    "width": 3.0,
                    "height": 2.0,
                },
            ]
        )
        result = self.ocr(str(image))
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        payload = json.loads(result.stdout)
        # Two empty slugs take text-line then text-line-2; a line that
        # slugs to "line" itself collides with the fallback and is suffixed.
        self.assertEqual(
            [entry["name"] for entry in payload["lines"]],
            ["text-line", "text-line-2", "text-line-3"],
        )
        self.assertEqual(payload["targets"]["text-line"]["label"], "***")

    def test_confidence_filter_drops_weaker_lines(self) -> None:
        image = self.tmp / "shot.png"
        _plain_png(image, 20, 10)
        self.configure(
            lines=[
                {
                    "text": "weak",
                    "confidence": 0.29,
                    "x": 0.0,
                    "y": 0.0,
                    "width": 3.0,
                    "height": 2.0,
                },
                {
                    "text": "boundary",
                    "confidence": 0.3,
                    "x": 0.0,
                    "y": 4.0,
                    "width": 3.0,
                    "height": 2.0,
                },
                {
                    "text": "strong",
                    "confidence": 0.55,
                    "x": 0.0,
                    "y": 8.0,
                    "width": 3.0,
                    "height": 2.0,
                },
            ]
        )
        result = self.ocr(str(image))
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        payload = json.loads(result.stdout)
        self.assertEqual(list(payload["targets"]), ["text-boundary", "text-strong"])
        result = self.ocr(str(image), "--min-confidence", "0.4")
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        self.assertEqual(list(json.loads(result.stdout)["targets"]), ["text-strong"])

    def test_more_than_500_lines_truncate(self) -> None:
        image = self.tmp / "shot.png"
        _plain_png(image, 40, 600)
        self.configure(
            lines=[
                {
                    "text": f"word{index}",
                    "confidence": 1.0,
                    "x": 1.0,
                    "y": float(index),
                    "width": 3.0,
                    "height": 2.0,
                }
                for index in range(501)
            ]
        )
        result = self.ocr(str(image))
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        payload = json.loads(result.stdout)
        self.assertTrue(payload["truncated"])
        self.assertEqual(len(payload["targets"]), 500)
        self.assertEqual(len(payload["lines"]), 500)
        self.assertIn("text-word0", payload["targets"])
        self.assertIn("text-word499", payload["targets"])
        self.assertNotIn("text-word500", payload["targets"])

    def test_output_file_feeds_create_targets_and_refuses_overwrite(self) -> None:
        image = self.tmp / "shot.png"
        _plain_png(image, 20, 10)
        self.configure(
            lines=[
                {
                    "text": "Search",
                    "confidence": 1.0,
                    "x": 2.0,
                    "y": 2.0,
                    "width": 8.0,
                    "height": 4.0,
                },
            ]
        )
        output = self.tmp / "targets.json"
        result = self.ocr(str(image), "--output", str(output))
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        payload = json.loads(result.stdout)
        self.assertEqual(
            _read_json(output),
            {"version": 1, "targets": payload["targets"]},
        )
        project = self.tmp / "proj"
        created = _run_cli(
            "create",
            str(image),
            str(project),
            "--brief",
            "targets test",
            "--targets",
            str(output),
            cwd=self.tmp,
        )
        self.assertEqual(created.returncode, 0, msg=created.stderr)
        self.assertEqual(_read_json(project / "recipe.json")["targets"], payload["targets"])
        refused = self.ocr(str(image), "--output", str(output))
        self.assertEqual(refused.returncode, 2)
        self.assertEqual(refused.stdout, "")
        self.assertIn("already exists", refused.stderr)
        self.assertNotIn("Traceback", refused.stderr)

    def test_output_file_with_500_unicode_labels_feeds_create(self) -> None:
        # The handoff a reader actually makes: recognize a screen full of
        # short non-ASCII labels, export them, and create a project from
        # the export. The labels survive the file, the file fits the
        # recipe's byte ceiling, and the recipe keeps every target.
        image = self.tmp / "shot.png"
        _plain_png(image, 40, 600)
        labels = [f"ตัวอย่าง{index}" for index in range(500)]
        self.configure(
            lines=[
                {
                    "text": text,
                    "confidence": 1.0,
                    "x": 1.0,
                    "y": float(index),
                    "width": 3.0,
                    "height": 2.0,
                }
                for index, text in enumerate(labels)
            ]
        )
        output = self.tmp / "targets.json"
        result = self.ocr(str(image), "--output", str(output))
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        payload = json.loads(result.stdout)
        self.assertEqual(len(payload["targets"]), 500)
        self.assertTrue(output.is_file())
        # The export is compact UTF-8 JSON, so the labels are their own
        # bytes and not an escape for every character.
        raw = output.read_bytes()
        self.assertIn("ตัวอย่าง0".encode(), raw)
        self.assertLess(len(raw), 65536)
        self.assertEqual(json.loads(raw)["targets"], payload["targets"])
        project = self.tmp / "proj"
        created = _run_cli(
            "create",
            str(image),
            str(project),
            "--brief",
            "Test",
            "--targets",
            str(output),
            cwd=self.tmp,
        )
        self.assertEqual(created.returncode, 0, msg=created.stderr)
        recipe = _read_json(project / "recipe.json")
        self.assertEqual(len(recipe["targets"]), 500)
        self.assertEqual(recipe["targets"], payload["targets"])
        self.assertLessEqual((project / "recipe.json").stat().st_size, 65536)

    def test_empty_recognition_with_output_exits_two_without_a_file(self) -> None:
        image = self.tmp / "shot.png"
        _plain_png(image)
        self.configure(lines=[])
        output = self.tmp / "targets.json"
        result = self.ocr(str(image), "--output", str(output))
        self.assertEqual(result.returncode, 2)
        self.assertEqual(result.stdout, "")
        self.assertIn("nothing was recognized", result.stderr)
        self.assertIn("omit --output", result.stderr)
        self.assertNotIn("Traceback", result.stderr)
        self.assertFalse(output.exists())
        # Without --output the same empty result prints as usual.
        printed = self.ocr(str(image))
        self.assertEqual(printed.returncode, 0, msg=printed.stderr)
        self.assertEqual(json.loads(printed.stdout)["targets"], {})

    def test_oversized_export_exits_two_without_a_file(self) -> None:
        # Long labels: the export would not fit the recipe that holds it,
        # so the export is refused before the file is written.
        image = self.tmp / "shot.png"
        _plain_png(image, 40, 300)
        self.configure(
            lines=[
                {
                    "text": "x" * 200 + str(index),
                    "confidence": 1.0,
                    "x": 1.0,
                    "y": float(index),
                    "width": 3.0,
                    "height": 2.0,
                }
                for index in range(250)
            ]
        )
        output = self.tmp / "targets.json"
        result = self.ocr(str(image), "--output", str(output))
        self.assertEqual(result.returncode, 2)
        self.assertEqual(result.stdout, "")
        self.assertIn("too large", result.stderr)
        self.assertIn("omit --output", result.stderr)
        self.assertNotIn("Traceback", result.stderr)
        self.assertFalse(output.exists())
        # The same recognition still prints on stdout.
        printed = self.ocr(str(image))
        self.assertEqual(printed.returncode, 0, msg=printed.stderr)
        self.assertEqual(len(json.loads(printed.stdout)["targets"]), 250)

    def test_project_input_applies_redactions_and_reads_only(self) -> None:
        image = self.tmp / "secret.png"
        _make_secret_png(image)
        project = self.tmp / "proj"
        created = _run_cli(
            "create", str(image), str(project), "--brief", "ocr project", cwd=self.tmp
        )
        self.assertEqual(created.returncode, 0, msg=created.stderr)
        recipe = _read_json(project / "recipe.json")
        recipe["redactions"] = [
            {"x": 6, "y": 4, "width": 12, "height": 10, "mode": "fill", "color": FILL}
        ]
        (project / "recipe.json").write_text(json.dumps(recipe))
        before = {
            name: hashlib.sha256((project / name).read_bytes()).hexdigest()
            for name in ("recipe.json", "source")
        }
        self.configure(
            record=str(self.record),
            probe=[10, 8],
            lines=[
                {"text": "Safe", "confidence": 1.0, "x": 1.0, "y": 1.0, "width": 4.0, "height": 2.0}
            ],
        )
        result = self.ocr(str(project))
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        # The helper received the redacted source: the magenta block's
        # centre pixel is exactly the opaque fill colour.
        entry = json.loads(self.record.read_text().splitlines()[0])
        self.assertEqual(entry["pixel"], list(FILL_RGBA))
        payload = json.loads(result.stdout)
        self.assertEqual(payload["image_size"], [24, 18])
        self.assertEqual(list(payload["targets"]), ["text-safe"])
        # The project is untouched, and the temporary image is gone.
        after = {
            name: hashlib.sha256((project / name).read_bytes()).hexdigest()
            for name in ("recipe.json", "source")
        }
        self.assertEqual(after, before)
        self.assertEqual(
            sorted(entry.name for entry in project.iterdir()), ["recipe.json", "source"]
        )
        self.assertFalse(Path(entry["image"]).exists())

    def test_exif_oriented_image_reports_oriented_pixels(self) -> None:
        image = self.tmp / "oriented.jpg"
        _make_exif_oriented(image)
        self.configure(
            lines=[
                {
                    "text": "Turned",
                    "confidence": 1.0,
                    "x": 1.5,
                    "y": 1.0,
                    "width": 1.5,
                    "height": 2.0,
                },
            ]
        )
        result = self.ocr(str(image))
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        payload = json.loads(result.stdout)
        # The stored file is 8 wide, 4 tall, with orientation 6; the boxes
        # are in the EXIF-oriented 4x8 space, and the helper's own header
        # read of the temporary PNG agrees.
        self.assertEqual(payload["image_size"], [4, 8])
        self.assertEqual(
            payload["targets"]["text-turned"],
            {"x": 1, "y": 1, "width": 2, "height": 2, "label": "Turned"},
        )

    def test_helper_failures_exit_4(self) -> None:
        image = self.tmp / "shot.png"
        _plain_png(image)
        cases = (
            ("fail", (), "exited with status 1"),
            ("invalid", (), "invalid JSON"),
            ("hang", ("--timeout", "1"), "timed out"),
        )
        for mode, flags, word in cases:
            with self.subTest(mode=mode):
                self.configure(mode=mode)
                result = self.ocr(str(image), *flags)
                self.assertEqual(result.returncode, 4, msg=result.stderr)
                self.assertEqual(result.stdout, "")
                self.assertIn("framecraft:", result.stderr)
                self.assertIn(word, result.stderr)
                self.assertNotIn("Traceback", result.stderr)

    def test_no_helper_available_exits_4(self) -> None:
        image = self.tmp / "shot.png"
        _plain_png(image)
        empty_bin = self.tmp / "empty-bin"
        empty_bin.mkdir()
        result = self.ocr(str(image), stub=False, env={"PATH": str(empty_bin)})
        self.assertEqual(result.returncode, 4, msg=result.stderr)
        self.assertEqual(result.stdout, "")
        self.assertIn("no OCR helper available", result.stderr)
        self.assertNotIn("Traceback", result.stderr)

    def test_usage_errors_exit_2(self) -> None:
        image = self.tmp / "shot.png"
        _plain_png(image)
        text = self.tmp / "not-an-image.txt"
        text.write_text("plain text")
        cases = (
            (("--min-confidence", "1.5", str(image)), "--min-confidence"),
            (("--min-confidence", "nan", str(image)), "--min-confidence"),
            (("--timeout", "0", str(image)), "--timeout"),
            (("--timeout", "601", str(image)), "--timeout"),
            ((str(self.tmp / "missing.png"),), "does not exist"),
            ((str(text),), "cannot identify"),
        )
        for index, (args, word) in enumerate(cases):
            with self.subTest(index=index):
                result = self.ocr(*args)
                self.assertEqual(result.returncode, 2, msg=result.stderr)
                self.assertEqual(result.stdout, "")
                self.assertIn(word, result.stderr)
                self.assertNotIn("Traceback", result.stderr)

    def test_tampered_project_source_exits_2(self) -> None:
        image = self.tmp / "shot.png"
        _plain_png(image)
        project = self.tmp / "proj"
        created = _run_cli("create", str(image), str(project), "--brief", "b", cwd=self.tmp)
        self.assertEqual(created.returncode, 0, msg=created.stderr)
        with (project / "source").open("ab") as stream:
            stream.write(b"tamper")
        self.configure(lines=[])
        result = self.ocr(str(project))
        self.assertEqual(result.returncode, 2, msg=result.stderr)
        self.assertIn("integrity", result.stderr)
        self.assertNotIn("Traceback", result.stderr)


def _swiftc_works() -> bool:
    if sys.platform != "darwin":
        return False
    xcrun = shutil.which("xcrun")
    if xcrun is None:
        return False
    probe = subprocess.run([xcrun, "-f", "swiftc"], capture_output=True)
    return probe.returncode == 0


SWIFT_TOOLCHAIN = _swiftc_works()


@unittest.skipIf(not SWIFT_TOOLCHAIN, "macOS with a working xcrun swiftc required")
class TestRealHelperOcr(OcrFixture):
    """The real Vision helper: recognition accuracy and the compiled cache."""

    WORD = "Searchlight"

    @classmethod
    def setUpClass(cls) -> None:
        # One compiled helper per module: every real-helper test shares a
        # single temporary cache, so the first run compiles the bundled
        # helper and every later run reuses the cached binary.
        cls._shared_temp = tempfile.TemporaryDirectory(prefix="framecraft-ocr-real-")
        cls._shared_cache = Path(cls._shared_temp.name) / "cache"
        cls._shared_cache.mkdir()

    @classmethod
    def tearDownClass(cls) -> None:
        cls._shared_temp.cleanup()

    def setUp(self) -> None:
        super().setUp()
        # The class cache replaces the per-test cache for these tests only.
        self.cache = self._shared_cache

    def _word_image(self) -> Path:
        from framecraft.fonts import load_font

        font = load_font("sans", 96, 700)
        image = Image.new("RGB", (880, 200), (255, 255, 255))
        ImageDraw.Draw(image).text((40, 50), self.WORD, font=font, fill=(12, 12, 12))
        path = self.tmp / "word.png"
        image.save(path, "PNG")
        return path

    def test_recognized_label_and_box_hold_the_ink(self) -> None:
        path = self._word_image()
        result = self.ocr(str(path), stub=False)
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        payload = json.loads(result.stdout)
        self.assertEqual(payload["engine"], "apple-vision")
        self.assertEqual(payload["image_size"], [880, 200])
        matches = [
            entry for entry in payload["targets"].values() if entry.get("label") == self.WORD
        ]
        self.assertEqual(len(matches), 1, msg=result.stdout)
        box = matches[0]
        with Image.open(path) as opened:
            ink = opened.convert("L").point(lambda value: 255 if value < 128 else 0)
            bounds = ink.getbbox()
        self.assertIsNotNone(bounds)
        # Every ink pixel lies inside the box, allowing 6 pixels of slack
        # on each side.
        self.assertGreaterEqual(bounds[0], box["x"] - 6)
        self.assertGreaterEqual(bounds[1], box["y"] - 6)
        self.assertLessEqual(bounds[2], box["x"] + box["width"] + 6)
        self.assertLessEqual(bounds[3], box["y"] + box["height"] + 6)

    def test_compiled_helper_is_cached_and_reused(self) -> None:
        path = self._word_image()
        first = self.ocr(str(path), stub=False)
        self.assertEqual(first.returncode, 0, msg=first.stderr)
        binaries = sorted(self.cache.glob("framecraft/ocr/vision_ocr-*"))
        self.assertEqual(len(binaries), 1, msg=str(binaries))
        before = binaries[0].stat()
        second = self.ocr(str(path), stub=False)
        self.assertEqual(second.returncode, 0, msg=second.stderr)
        binaries_again = sorted(self.cache.glob("framecraft/ocr/vision_ocr-*"))
        self.assertEqual(binaries_again, binaries)
        after = binaries[0].stat()
        # The second run reused the cached binary: nothing recompiled, so
        # the file was neither rewritten nor joined by another. Under the
        # class-level cache this also proves the whole module kept one
        # binary from every run, whichever test compiled it.
        self.assertEqual(before.st_mtime_ns, after.st_mtime_ns)
        self.assertEqual(before.st_ino, after.st_ino)


if __name__ == "__main__":
    unittest.main()
