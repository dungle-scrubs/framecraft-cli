"""CLI subprocess tests for framecraft record, plus its overlay unit tests.

Three oracles. The stub Chrome (``tests/data/capture/stub_chrome.py``, now
also answering record's input, evaluate and screenshot calls from a small
scripted model and logging every protocol call it receives) proves the exact
call sequence for each step kind, the frame count and durations of a known
script, the report fields, the exit-4 failure paths and the cleanup. Overlay
unit tests assert literal pixels on synthetic frames: the pointer disc and
edge, the click ring at mid-animation, the caption plate geometry and its
ink. The real-Chrome tests are skipped when discovery finds no browser; they
record the static fixture page by file:// URL and decode the results with
Pillow (and ffprobe, when ffmpeg is present, for mp4).
"""

from __future__ import annotations

import hashlib
import json
import re
import subprocess
import tempfile
import unittest
from pathlib import Path

from PIL import Image, ImageChops

from tests.test_cli_subprocess import REPO, _read_json, _run_cli

STUB = REPO / "tests" / "data" / "capture" / "stub_chrome.py"
PAGE = REPO / "tests" / "data" / "record" / "page.html"
ISO_UTC = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")

GREEN = (52, 199, 89)  # #34C759, the fixture box before a click
BLUE = (10, 132, 255)  # #0A84FF, the fixture box after a click
POINTER = (228, 87, 46)  # #E4572E, the script's pointer colour
BUTTON_GREY = (51, 51, 51)  # #333333, the fixture button's flat colour
PLATE = (30, 26, 22)  # #1E1A16, the default caption plate

# The stub's scripted record model: a button that toggles colour, an input
# and a mirror that grows per typed character, all following the scroll.
STUB_RECORD = {
    "background": [255, 255, 255],
    "elements": [
        {
            "selector": "#button",
            "box": [40, 40, 120, 44],
            "kind": "button",
            "before": list(BUTTON_GREY),
            "after": [60, 160, 90],
        },
        {"selector": "#input", "box": [40, 250, 220, 28], "color": [200, 200, 200]},
        {"selector": "#mirror", "box": [40, 300, 0, 16], "color": list(BLUE), "per_char": 16},
    ],
}


def _near(actual, expected, tolerance: int = 8) -> bool:
    """A decoded pixel within a small lossy-codec tolerance."""
    return all(abs(a - e) <= tolerance for a, e in zip(actual, expected, strict=False))


def _blend(opacity: float, front: tuple, back: tuple) -> tuple:
    """The paste blend the overlay paints: the alpha quantized once."""
    alpha = int(opacity * 255 + 0.5)
    return tuple(
        round((f * alpha + b * (255 - alpha)) / 255) for f, b in zip(front, back, strict=True)
    )


class RecordFixture(unittest.TestCase):
    def setUp(self) -> None:
        self._temp = tempfile.TemporaryDirectory(prefix="framecraft-record-")
        self.addCleanup(self._temp.cleanup)
        self.tmp = Path(self._temp.name)

    def write_script(self, name: str, script: dict) -> Path:
        path = self.tmp / name
        path.write_text(json.dumps(script))
        return path

    def stub_config(self, **extra) -> Path:
        config = {"mode": "ok", "record": STUB_RECORD} | extra
        path = self.tmp / f"stub-{len(list(self.tmp.glob('stub-*.json')))}.json"
        path.write_text(json.dumps(config))
        return path

    def record(self, script: Path | str, output: str, *args: str, config: Path | None = None):
        env = {}
        if config is not None:
            env["FRAMECRAFT_CAPTURE_STUB_CONFIG"] = str(config)
        return _run_cli(
            "record",
            str(script),
            str(self.tmp / output),
            "--chrome",
            str(STUB),
            *args,
            cwd=self.tmp,
            env=env,
        )

    def default_script(self, output: str = "script.json", **fields) -> Path:
        script = {
            "version": 1,
            "url": "file:///fixture/page.html",
            "viewport": [400, 300],
            "scale": 1,
            "fps": 10,
            "pointer": {"color": "#E4572E", "diameter": 24},
            "steps": [{"click": "#button"}, {"wait": 200}],
        }
        script.update(fields)
        return self.write_script(output, script)

    def calls(self, config: Path) -> list[dict]:
        return [json.loads(line) for line in (self.tmp / "calls.jsonl").read_text().splitlines()]

    def methods(self, config: Path) -> list[str]:
        return [call["method"] for call in self.calls(config)]

    def profile_dirs(self) -> list[Path]:
        return sorted(Path(tempfile.gettempdir()).glob("framecraft-chrome-*"))

    def assert_no_leftovers(self, *outputs: str) -> None:
        for name in outputs:
            self.assertFalse((self.tmp / name).exists(), name)
        self.assertEqual(self.profile_dirs(), self._profiles_before)

    def assert_failure(self, result, code: int, word: str, *outputs: str) -> None:
        self.assertEqual(result.returncode, code, msg=result.stderr)
        self.assertEqual(result.stdout, "")
        self.assertIn("framecraft:", result.stderr)
        self.assertNotIn("Traceback", result.stderr)
        self.assertIn(word, result.stderr)
        self.assert_no_leftovers(*outputs)


class TestStubRecord(RecordFixture):
    def test_click_call_sequence_report_and_output(self) -> None:
        config = self.stub_config(log=str(self.tmp / "calls.jsonl"))
        self._profiles_before = self.profile_dirs()
        script = self.default_script()
        result = self.record(script, "out.webp", config=config)
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        # The exact protocol sequence: setup, the selector resolve at t=0,
        # four screenshots during travel, the press pair at t=400, then a
        # screenshot per remaining frame (t=400..1500), then close.
        shot = "Page.captureScreenshot"
        expected = [
            "Browser.getVersion",
            "Target.createTarget",
            "Target.attachToTarget",
            "Page.enable",
            "Emulation.setDeviceMetricsOverride",
            "Page.navigate",
            "Runtime.evaluate",
            shot,
            shot,
            shot,
            shot,
            "Input.dispatchMouseEvent",
            "Input.dispatchMouseEvent",
            *([shot] * 12),
            "Browser.close",
        ]
        self.assertEqual(self.methods(config), expected)
        calls = self.calls(config)
        evaluate = next(c for c in calls if c["method"] == "Runtime.evaluate")
        self.assertIn("framecraft-record-select", evaluate["params"]["expression"])
        self.assertIn('"#button"', evaluate["params"]["expression"])
        press = next(
            c
            for c in calls
            if c["method"] == "Input.dispatchMouseEvent" and c["params"]["type"] == "mousePressed"
        )
        self.assertEqual(press["params"]["x"], 100.0)
        self.assertEqual(press["params"]["y"], 62.0)
        # The report on stdout is the report on disk, with every field.
        report = _read_json(self.tmp / "out.report.json")
        self.assertEqual(json.loads(result.stdout), report)
        self.assertEqual(report["version"], 1)
        self.assertEqual(report["script_sha256"], hashlib.sha256(script.read_bytes()).hexdigest())
        self.assertEqual(
            report["output_sha256"],
            hashlib.sha256((self.tmp / "out.webp").read_bytes()).hexdigest(),
        )
        self.assertEqual(report["url"], "file:///fixture/page.html")
        self.assertEqual(report["viewport"], [400, 300])
        self.assertEqual(report["scale"], 1)
        self.assertEqual(report["fps"], 10)
        self.assertEqual(report["frame_count"], 16)
        self.assertEqual(report["duration_ms"], 1500)
        self.assertEqual(report["output_size"], [400, 300])
        self.assertEqual(report["format"], "webp")
        self.assertIn("stub", report["chrome_version"])
        self.assertRegex(report["captured_at"], ISO_UTC)
        self.assertEqual(
            report["steps"],
            [
                {
                    "click": "#button",
                    "start_ms": 0,
                    "end_ms": 800,
                    "box": {"x": 40, "y": 40, "width": 120, "height": 44},
                },
                {"wait": 200, "start_ms": 800, "end_ms": 1000},
            ],
        )
        with Image.open(self.tmp / "out.webp") as animation:
            self.assertEqual(animation.size, (400, 300))
            self.assertGreaterEqual(animation.n_frames, 2)
            self.assertLessEqual(animation.n_frames, 16)
            self.assertEqual(animation.info.get("loop"), 0)
        self.assertEqual(self.profile_dirs(), self._profiles_before)

    def test_click_changes_the_page_and_overlays_paint(self) -> None:
        config = self.stub_config()
        script = self.default_script()
        result = self.record(script, "out.webp", config=config)
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        with Image.open(self.tmp / "out.webp") as animation:
            animation.seek(0)
            first = animation.convert("RGB")
            # The stub's button is grey before the click, green after, and
            # the pointer blends over it at 85 percent opacity. WebP is
            # lossy, so flat colours assert within a small tolerance.
            self.assertTrue(_near(first.getpixel((90, 50)), BUTTON_GREY))
            animation.seek(animation.n_frames - 1)
            last = animation.convert("RGB")
            self.assertTrue(_near(last.getpixel((90, 50)), (60, 160, 90)))
            animation.seek(4)
            at_click = animation.convert("RGB")
            self.assertTrue(
                _near(at_click.getpixel((100, 62)), _blend(0.85, POINTER, (60, 160, 90)))
            )

    def test_type_call_sequence(self) -> None:
        config = self.stub_config(log=str(self.tmp / "calls.jsonl"))
        script = self.default_script(steps=[{"type": {"selector": "#input", "text": "AB"}}])
        result = self.record(script, "out.webp", config=config)
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        shot = "Page.captureScreenshot"
        expected = [
            "Runtime.evaluate",
            *([shot] * 4),
            "Input.dispatchMouseEvent",
            "Input.dispatchMouseEvent",
            *([shot] * 5),  # t=400..800: the ring animates
            "Input.insertText",
            shot,  # t=900: the first character landed
            "Input.insertText",
            *([shot] * 5),  # t=1000: the last character, then the tail
            "Browser.close",
        ]
        self.assertEqual(self.methods(config)[6:], expected)
        typed = [
            c["params"]["text"] for c in self.calls(config) if c["method"] == "Input.insertText"
        ]
        self.assertEqual(typed, ["A", "B"])
        report = _read_json(self.tmp / "out.report.json")
        self.assertEqual(report["steps"][0]["end_ms"], 920)
        self.assertEqual(report["frame_count"], 15)

    def test_scroll_call_sequence(self) -> None:
        config = self.stub_config(log=str(self.tmp / "calls.jsonl"))
        script = self.default_script(steps=[{"scroll": {"y": 200}}, {"wait": 300}])
        result = self.record(script, "out.webp", config=config)
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        calls = self.calls(config)
        scrolls = [
            c
            for c in calls
            if c["method"] == "Runtime.evaluate"
            if c["params"]["expression"].startswith("window.scrollBy")
        ]
        # Equal per-frame increments: five scrollBy calls of 40 each between
        # t=100 and t=500, none at t=0 where the delta is zero.
        self.assertEqual(len(scrolls), 5)
        deltas = [
            float(re.search(r"scrollBy\(0, ([-0-9.eE+]+)\)", c["params"]["expression"]).group(1))
            for c in scrolls
        ]
        for delta in deltas:
            self.assertAlmostEqual(delta, 40.0, places=6)
        self.assertEqual(len([c for c in calls if c["method"] == "Page.captureScreenshot"]), 14)
        report = _read_json(self.tmp / "out.report.json")
        self.assertEqual(report["frame_count"], 14)
        self.assertEqual(report["duration_ms"], 1300)

    def test_press_call_sequence(self) -> None:
        config = self.stub_config(log=str(self.tmp / "calls.jsonl"))
        script = self.default_script(steps=[{"press": "Enter"}, {"press": "Space"}, {"wait": 300}])
        result = self.record(script, "out.webp", config=config)
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        keys = [c for c in self.calls(config) if c["method"] == "Input.dispatchKeyEvent"]
        self.assertEqual([k["params"]["type"] for k in keys[:2]], ["keyDown", "keyUp"])
        self.assertEqual(keys[0]["params"]["key"], "Enter")
        self.assertEqual(keys[0]["params"]["windowsVirtualKeyCode"], 13)
        self.assertEqual([k["params"]["type"] for k in keys[2:]], ["keyDown", "keyUp"])
        self.assertEqual(keys[2]["params"]["key"], " ")
        self.assertEqual(keys[2]["params"]["code"], "Space")
        self.assertEqual(keys[2]["params"]["windowsVirtualKeyCode"], 32)
        inserted = [
            c["params"]["text"] for c in self.calls(config) if c["method"] == "Input.insertText"
        ]
        self.assertEqual(inserted, [" "])

    def test_hover_sends_no_input_events(self) -> None:
        config = self.stub_config(log=str(self.tmp / "calls.jsonl"))
        script = self.default_script(steps=[{"hover": "#button"}, {"wait": 100}])
        result = self.record(script, "out.webp", config=config)
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        methods = self.methods(config)
        self.assertIn("Runtime.evaluate", methods)
        self.assertNotIn("Input.dispatchMouseEvent", methods)
        self.assertNotIn("Input.insertText", methods)
        self.assertEqual(methods.count("Page.captureScreenshot"), 11)

    def test_gif_frames_and_durations(self) -> None:
        config = self.stub_config()
        script = self.default_script()
        result = self.record(script, "out.gif", config=config)
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        report = _read_json(self.tmp / "out.report.json")
        self.assertEqual(report["format"], "gif")
        self.assertEqual(report["frame_count"], 16)
        with Image.open(self.tmp / "out.gif") as animation:
            self.assertEqual(animation.size, (400, 300))
            self.assertEqual(animation.info.get("loop"), 0)
            # Identical consecutive frames coalesce into one held frame, so
            # every remaining duration is whole frames and their sum is the
            # timeline's full length: 16 frames of 100 ms.
            total = 0
            for index in range(animation.n_frames):
                animation.seek(index)
                duration = animation.info.get("duration")
                self.assertGreater(duration, 0)
                self.assertEqual(duration % 100, 0, duration)
                total += duration
            self.assertEqual(total, 1600)

    def test_selector_that_never_appears_exits_4_naming_the_step(self) -> None:
        self._profiles_before = self.profile_dirs()
        config = self.stub_config()
        script = self.default_script(steps=[{"click": "#ghost"}, {"wait": 100}])
        result = self.record(script, "out.webp", config=config)
        self.assert_failure(result, 4, 'step 0: selector "#ghost"', "out.webp", "out.report.json")

    def test_chrome_exiting_early_exits_4(self) -> None:
        self._profiles_before = self.profile_dirs()
        config = self.stub_config(mode="die")
        script = self.default_script()
        result = self.record(script, "out.webp", config=config)
        self.assert_failure(result, 4, "Chrome", "out.webp", "out.report.json")

    def test_deadline_exits_4_and_leaves_nothing_behind(self) -> None:
        # The unit seam the lead settled: the same record path with a short
        # deadline against a hanging stub, instead of a 60 second CLI run.
        import os

        from framecraft.record.recorder import RecordEnvironmentError, record_media

        self._profiles_before = self.profile_dirs()
        config = self.stub_config(mode="hang")
        script = self.default_script()
        previous = os.environ.get("FRAMECRAFT_CAPTURE_STUB_CONFIG")
        os.environ["FRAMECRAFT_CAPTURE_STUB_CONFIG"] = str(config)
        try:
            with self.assertRaises(RecordEnvironmentError) as caught:
                record_media(
                    script, self.tmp / "out.webp", chrome_path=str(STUB), deadline_seconds=2
                )
        finally:
            if previous is None:
                os.environ.pop("FRAMECRAFT_CAPTURE_STUB_CONFIG", None)
            else:
                os.environ["FRAMECRAFT_CAPTURE_STUB_CONFIG"] = previous
        self.assertIn("timed out", str(caught.exception))
        self.assert_no_leftovers("out.webp", "out.report.json")

    def test_missing_chrome_executable_exits_4(self) -> None:
        self._profiles_before = self.profile_dirs()
        script = self.default_script()
        result = _run_cli(
            "record",
            str(script),
            str(self.tmp / "out.webp"),
            "--chrome",
            str(self.tmp / "no-such-chrome"),
            cwd=self.tmp,
        )
        self.assert_failure(result, 4, "Chrome was not found", "out.webp", "out.report.json")

    def test_mp4_without_ffmpeg_exits_4_before_chrome(self) -> None:
        self._profiles_before = self.profile_dirs()
        script = self.default_script()
        result = _run_cli(
            "record",
            str(script),
            str(self.tmp / "out.mp4"),
            "--chrome",
            str(STUB),
            cwd=self.tmp,
            env={"FRAMECRAFT_FFMPEG": str(self.tmp / "no-ffmpeg")},
        )
        self.assert_failure(result, 4, "ffmpeg was not found", "out.mp4", "out.report.json")

    def test_bad_output_suffix_exits_2(self) -> None:
        self._profiles_before = self.profile_dirs()
        config = self.stub_config()
        script = self.default_script()
        result = self.record(script, "out.png", config=config)
        self.assert_failure(result, 2, "must end in .webp, .gif or .mp4", "out.png")

    def test_invalid_script_exits_2(self) -> None:
        self._profiles_before = self.profile_dirs()
        config = self.stub_config()
        broken = self.tmp / "broken.json"
        broken.write_text("{not json")
        result = self.record(broken, "out.webp", config=config)
        self.assert_failure(result, 2, "is not valid JSON", "out.webp", "out.report.json")

    def test_missing_script_exits_2(self) -> None:
        self._profiles_before = self.profile_dirs()
        result = self.record(self.tmp / "absent.json", "out.webp")
        self.assert_failure(result, 2, "cannot read", "out.webp", "out.report.json")

    def test_refusal_to_overwrite_and_force(self) -> None:
        config = self.stub_config()
        script = self.default_script()
        first = self.record(script, "out.webp", config=config)
        self.assertEqual(first.returncode, 0, msg=first.stderr)
        original = (self.tmp / "out.webp").read_bytes()
        second = self.record(script, "out.webp", config=config)
        self.assertEqual(second.returncode, 2, msg=second.stderr)
        self.assertIn("pass --force", second.stderr)
        self.assertEqual((self.tmp / "out.webp").read_bytes(), original)
        forced = self.record(script, "out.webp", "--force", config=config)
        self.assertEqual(forced.returncode, 0, msg=forced.stderr)
        # A pre-existing output alone also refuses, before Chrome launches.
        (self.tmp / "fresh.webp").write_bytes(b"pre-existing")
        refused = self.record(script, "fresh.webp", config=config)
        self.assertEqual(refused.returncode, 2, msg=refused.stderr)
        self.assertEqual((self.tmp / "fresh.webp").read_bytes(), b"pre-existing")
        self.assertFalse((self.tmp / "fresh.report.json").exists())

    def test_output_refusing_to_replace_the_script(self) -> None:
        config = self.stub_config()
        script = self.default_script("script.webp")
        # Recording whose report path would be the script itself.
        result = self.record(script, "script.webp", "--force", config=config)
        self.assertEqual(result.returncode, 2, msg=result.stderr)
        self.assertIn("cannot replace the script file", result.stderr)


class TestScaledRecord(RecordFixture):
    """A recording's boxes are measured in the exported raster's pixels.

    The stub's element sits off-centre, at CSS (280, 150, 80, 40) in a
    400x300 viewport, so a scaled recording proves the mapping per axis
    rather than a whole-frame factor.
    """

    RECORD = {
        "background": [255, 255, 255],
        "elements": [
            {
                "selector": "#button",
                "box": [280, 150, 80, 40],
                "kind": "button",
                "before": list(BUTTON_GREY),
                "after": [60, 160, 90],
            }
        ],
    }

    def scaled_script(self, width: int, scale: int = 1, action: str = "click") -> Path:
        return self.write_script(
            "steps.json",
            {
                "version": 1,
                "url": "file:///fixture/page.html",
                "viewport": [400, 300],
                "scale": scale,
                "fps": 5,
                "steps": [{action: "#button"}],
                "export": {"max_width": width},
            },
        )

    def test_a_scaled_gif_reports_the_box_in_the_exported_pixels(self) -> None:
        config = self.stub_config(record=self.RECORD)
        script = self.scaled_script(200)
        result = self.record(script, "out.gif", config=config)
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        report = _read_json(self.tmp / "out.report.json")
        # The frames were scaled to 200 wide, so the exported raster is
        # 200x150 and the CSS box (280, 150, 80, 40) maps to half of it.
        self.assertEqual(report["output_size"], [200, 150])
        self.assertEqual(
            report["steps"][0]["box"],
            {"x": 140, "y": 75, "width": 40, "height": 20},
        )
        with Image.open(self.tmp / "out.gif") as animation:
            self.assertEqual(animation.size, (200, 150))

    def test_a_scaled_recording_at_device_scale_two_maps_the_same_way(self) -> None:
        config = self.stub_config(record=self.RECORD)
        script = self.scaled_script(200, scale=2, action="hover")
        result = self.record(script, "out.gif", config=config)
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        report = _read_json(self.tmp / "out.report.json")
        self.assertEqual(report["output_size"], [200, 150])
        self.assertEqual(
            report["steps"][0]["box"],
            {"x": 140, "y": 75, "width": 40, "height": 20},
        )

    def test_a_native_recording_keeps_the_captured_box(self) -> None:
        # Without a resize the exported raster is the captured one, so the
        # box keeps the captured pixels.
        config = self.stub_config(record=self.RECORD)
        script = self.scaled_script(400)
        result = self.record(script, "out.gif", config=config)
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        report = _read_json(self.tmp / "out.report.json")
        self.assertEqual(report["output_size"], [400, 300])
        self.assertEqual(
            report["steps"][0]["box"],
            {"x": 280, "y": 150, "width": 80, "height": 40},
        )

    def test_an_offscreen_element_keeps_its_coordinates(self) -> None:
        # The element sits above the viewport: the box keeps its negative
        # coordinates instead of being clipped to the frame.
        record = {
            "background": [255, 255, 255],
            "elements": [
                {
                    "selector": "#button",
                    "box": [-40, -20, 80, 40],
                    "kind": "button",
                    "before": list(BUTTON_GREY),
                    "after": [60, 160, 90],
                }
            ],
        }
        config = self.stub_config(record=record)
        script = self.scaled_script(200)
        result = self.record(script, "out.gif", config=config)
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        report = _read_json(self.tmp / "out.report.json")
        self.assertEqual(
            report["steps"][0]["box"],
            {"x": -20, "y": -10, "width": 40, "height": 20},
        )


class TestOverlayPixels(unittest.TestCase):
    """Literal pixels on synthetic frames: disc, edge, ring, plate and ink."""

    def canvas(self, colour=(51, 51, 51)) -> Image.Image:
        return Image.new("RGBA", (200, 150), (*colour, 255))

    def test_pointer_disc_and_edge(self) -> None:
        from framecraft.record import overlay
        from framecraft.record.script import PointerSpec

        spec = PointerSpec(color="#E4572E", diameter=24)
        canvas = self.canvas()
        overlay.draw_pointer(canvas, (100, 62), spec, 1)
        rgb = canvas.convert("RGB")
        # The disc centre: the pointer colour at 85 percent over grey.
        self.assertEqual(rgb.getpixel((100, 62)), _blend(0.85, POINTER, BUTTON_GREY))
        # The white edge sits just outside the 12 px radius, 2 px thick;
        # its inner boundary blends with the disc, its middle is white.
        self.assertEqual(rgb.getpixel((113, 62)), (255, 255, 255))
        self.assertGreater(min(rgb.getpixel((112, 62))), 190)
        self.assertTrue(_near(rgb.getpixel((116, 62)), BUTTON_GREY))
        # Inside the disc the fill holds a little off-centre too.
        self.assertEqual(rgb.getpixel((104, 66)), _blend(0.85, POINTER, BUTTON_GREY))

    def test_pointer_scales_with_the_recording(self) -> None:
        from framecraft.record import overlay
        from framecraft.record.script import PointerSpec

        spec = PointerSpec(color="#E4572E", diameter=24)
        canvas = Image.new("RGBA", (400, 300), (*BUTTON_GREY, 255))
        overlay.draw_pointer(canvas, (100, 62), spec, 2)
        rgb = canvas.convert("RGB")
        # At scale 2 the CSS centre (100, 62) lands at device (200, 124),
        # the disc radius doubles to 24 and the edge to 4 pixels.
        self.assertEqual(rgb.getpixel((200, 124)), _blend(0.85, POINTER, BUTTON_GREY))
        self.assertEqual(rgb.getpixel((220, 124)), _blend(0.85, POINTER, BUTTON_GREY))
        self.assertGreater(min(rgb.getpixel((226, 124))), 240)
        self.assertEqual(rgb.getpixel((232, 124)), BUTTON_GREY)

    def test_ring_at_mid_animation(self) -> None:
        from framecraft.record import overlay
        from framecraft.record.script import PointerSpec

        spec = PointerSpec(color="#E4572E", diameter=24)
        canvas = self.canvas()
        overlay.draw_ring(canvas, (100, 62), spec, 1, 0.5)
        rgb = canvas.convert("RGB")
        # Halfway: diameter 36, so radius 18 with an 8 percent stroke, the
        # pointer colour fading at half opacity over the grey page.
        centre = rgb.getpixel((100, 62))
        self.assertEqual(centre, BUTTON_GREY)  # the ring never fills the middle
        ink = rgb.getpixel((118, 62))
        self.assertGreater(ink[0], BUTTON_GREY[0], "the ring's red must show")
        self.assertLess(ink[0], 200, "the ring fades at half progress")
        self.assertEqual(rgb.getpixel((121, 62)), BUTTON_GREY)
        # A complete ring paints nothing.
        complete = self.canvas()
        overlay.draw_ring(complete, (100, 62), spec, 1, 1.0)
        self.assertEqual(complete.convert("RGB").getpixel((118, 62)), BUTTON_GREY)

    def test_caption_plate_geometry_and_ink(self) -> None:
        from framecraft.fonts import load_font
        from framecraft.record import overlay
        from framecraft.record.script import CaptionsSpec

        spec = CaptionsSpec(font="sans", size=26, color="#FFFFFF", plate="#1E1A16")
        canvas = Image.new("RGBA", (800, 600), (255, 255, 255, 255))
        overlay.draw_caption(canvas, "Click the button", spec, 1)
        rgb = canvas.convert("RGB")
        # The plate's geometry, re-derived from the shared rules.
        font = load_font("sans", 26, 400)
        ascent, descent = font.getmetrics()
        plate_h = ascent + descent + 2 * 0.35 * 26
        plate_w = font.getlength("Click the button") + 2 * 0.6 * 26
        bottom = 600 * 0.95
        top = bottom - plate_h
        left = (800 - plate_w) / 2
        self.assertAlmostEqual(bottom - top, plate_h, delta=2)
        # Padding zone just inside the plate's top-left is plate colour.
        self.assertEqual(rgb.getpixel((round(left) + 4, round(top) + 3)), PLATE)
        # Just outside the plate on every side stays the page.
        self.assertEqual(rgb.getpixel((round(left) - 3, round(top) + 10)), (255, 255, 255))
        self.assertEqual(rgb.getpixel((400, round(bottom) + 2)), (255, 255, 255))
        self.assertEqual(rgb.getpixel((400, round(top) - 2)), (255, 255, 255))
        # White ink exists inside the plate.
        ink = [
            rgb.getpixel((x, y))
            for x in range(round(left), round(left + plate_w))
            for y in range(round(top + 6), round(bottom - 6))
            if min(rgb.getpixel((x, y))) > 128
        ]
        self.assertGreater(len(ink), 100, "the caption's glyphs must paint")


def _real_chrome() -> str | None:
    try:
        from framecraft.capture import CaptureEnvironmentError, discover_chrome

        return discover_chrome(None)
    except CaptureEnvironmentError:
        return None


CHROME = _real_chrome()


@unittest.skipIf(CHROME is None, "no Chrome discovered for the real-browser tests")
class TestRealChromeRecord(RecordFixture):
    """The real browser: the fixture page recorded and decoded."""

    URL = PAGE.resolve().as_uri()

    def script_file(self, name: str, steps: list, **fields) -> Path:
        script = {
            "version": 1,
            "url": self.URL,
            "viewport": [800, 600],
            "scale": 1,
            "fps": 10,
            "pointer": {"color": "#E4572E", "diameter": 24},
            "steps": steps,
        }
        script.update(fields)
        return self.write_script(name, script)

    def record_real(self, script: Path, output: str, *args: str):
        return _run_cli(
            "record",
            str(script),
            str(self.tmp / output),
            "--chrome",
            CHROME,
            *args,
            cwd=self.tmp,
        )

    def test_webp_before_after_pointer_and_caption(self) -> None:
        script = self.script_file(
            "webp.json",
            [{"caption": "Click the button"}, {"click": "#button"}, {"wait": 400}],
        )
        result = self.record_real(script, "out.webp")
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        report = _read_json(self.tmp / "out.report.json")
        self.assertEqual(report["frame_count"], 18)
        self.assertEqual(report["duration_ms"], 1700)
        self.assertEqual(report["output_size"], [800, 600])
        self.assertIn("Chrome/", report["chrome_version"])
        box = report["steps"][1]["box"]
        self.assertEqual(box["x"], 40)
        self.assertEqual(box["y"], 40)
        self.assertEqual(box["width"], 120)
        self.assertEqual(box["height"], 44)
        with Image.open(self.tmp / "out.webp") as animation:
            self.assertEqual(animation.size, (800, 600))
            self.assertGreaterEqual(animation.n_frames, 2)
            self.assertLessEqual(animation.n_frames, 18)
            animation.seek(0)
            self.assertTrue(_near(animation.getpixel((120, 165)), GREEN), "before colour")
            animation.seek(animation.n_frames - 1)
            self.assertTrue(_near(animation.getpixel((120, 165)), BLUE), "after colour")
            animation.seek(4)
            at_click = animation.getpixel((100, 62))
            self.assertTrue(
                _near(at_click, _blend(0.85, POINTER, BUTTON_GREY), 25),
                f"pointer at click time: {at_click}",
            )
            # The caption plate sits at the bottom fifth.
            self.assertTrue(_near(animation.getpixel((400, 528)), PLATE, 8), "caption plate")

    def test_gif_scroll_changes_the_frame(self) -> None:
        script = self.script_file(
            "gif.json",
            [{"click": "#button"}, {"wait": 100}, {"scroll": {"y": 400}}, {"wait": 0}],
        )
        result = self.record_real(script, "scroll.gif")
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        report = _read_json(self.tmp / "scroll.report.json")
        self.assertEqual(report["frame_count"], 20)
        self.assertEqual(report["duration_ms"], 1900)
        with Image.open(self.tmp / "scroll.gif") as animation:
            self.assertEqual(animation.size, (800, 600))
            self.assertEqual(animation.info.get("loop"), 0)
            animation.seek(0)
            self.assertEqual(animation.info.get("duration"), 100)
            first = animation.convert("RGB")
            self.assertTrue(_near(first.getpixel((120, 165)), GREEN))
            animation.seek(animation.n_frames - 1)
            last = animation.convert("RGB")
            difference = ImageChops.difference(first, last).getbbox()
            self.assertIsNotNone(difference, "scrolling must change the frame")

    @unittest.skipIf(
        subprocess.run(["sh", "-c", "command -v ffmpeg"], capture_output=True).returncode != 0,
        "no ffmpeg on PATH for the mp4 test",
    )
    def test_mp4_size_rate_duration_and_even_dimensions(self) -> None:
        # An odd viewport (801x601) exercises the one-pixel even crop.
        script = self.script_file(
            "mp4.json",
            [{"caption": "Click the button"}, {"click": "#button"}, {"wait": 400}],
            viewport=[801, 601],
        )
        result = self.record_real(script, "out.mp4")
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        report = _read_json(self.tmp / "out.report.json")
        self.assertEqual(report["format"], "mp4")
        self.assertEqual(report["frame_count"], 18)
        self.assertEqual(report["output_size"], [800, 600])
        probe = subprocess.run(
            [
                "ffprobe",
                "-v",
                "error",
                "-select_streams",
                "v:0",
                "-show_entries",
                "stream=width,height,r_frame_rate,duration,nb_frames",
                "-of",
                "json",
                str(self.tmp / "out.mp4"),
            ],
            capture_output=True,
            text=True,
        )
        self.assertEqual(probe.returncode, 0, msg=probe.stderr)
        stream = json.loads(probe.stdout)["streams"][0]
        self.assertEqual((stream["width"], stream["height"]), (800, 600))
        self.assertEqual(stream["r_frame_rate"], "10/1")
        self.assertEqual(int(stream["nb_frames"]), 18)
        self.assertLessEqual(abs(float(stream["duration"]) - 1.7), 0.1 + 1e-9)


if __name__ == "__main__":
    unittest.main()
