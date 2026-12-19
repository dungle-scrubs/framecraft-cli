"""CLI subprocess tests for the optional text-note max_width wrapping.

Wrapping runs inside the shared layout, so the painter, note_extent, the
linked-arrow measurement and measure all see the same wrapped lines. The
oracles are independent: break points hand-computed from the bundled mono
font through Pillow's own measurement, painted-ink bands read off real
renders, report shapes compared key by key, and the byte-identity of
max_width-free recipes proven against digests captured from the pre-change
renderer (the same fixtures the slice-2 baseline evidence renders).
"""

from __future__ import annotations

import hashlib
import json
import math
import unittest
from pathlib import Path

from PIL import Image, ImageFont

from tests.test_cli_subprocess import REPO, _read_json, _run_cli
from tests.test_spotlight_cli import SpotlightFixture

MONO = REPO / "framecraft" / "assets" / "fonts" / "JetBrainsMono[wght].ttf"
WHITE = (255, 255, 255)
BLACK = (0, 0, 0)

# The baseline fixtures below were rendered by the pre-change renderer and
# their output digests recorded before the wrapping change landed; a
# max_width-free recipe must keep rendering these exact bytes.
BASELINE_PNG = {
    "rich": "1ae1940379f724dfc98110c0a497787fba9883d3b97e17bd5df520a4c293c5fe",
    "linked": "af6024df095eb919236fc7430c0f71ec7c040dad73d482628ee584b71114402b",
}
BASELINE_REPORT = {
    "rich": "235641068e5664a27d2cf6f45d3d31c8504e180bdc1ed127fe37a3c400850ecc",
    "linked": "9d572c04c2773e95585e62a9462556ef6971c301742dfc3f2cc62995f8c64390",
}

STYLE = {
    "template": "tapered-v1",
    "color": "#E5484D",
    "shaft_width": 8.0,
    "head_size": 24.0,
    "bend": 0.0,
    "rounding": 3.0,
    "border_width": 2.0,
    "glow_sigma": 0.0,
}

LINKED_STYLE = {
    "template": "tapered-v1",
    "color": "#E5484D",
    "shaft_width": 18.0,
    "head_size": 48.0,
    "bend": 0.0,
    "rounding": 3.0,
    "border_width": 2.0,
    "glow_sigma": 0.0,
}


def make_source_a(path: Path) -> None:
    """96x72 RGB gradient with a magenta marker block."""
    image = Image.new("RGB", (96, 72))
    for y in range(72):
        for x in range(96):
            image.putpixel((x, y), (40 + 2 * x, 20 + 2 * y, 90))
    for y in range(10, 20):
        for x in range(10, 40):
            image.putpixel((x, y), (255, 0, 255))
    image.save(path, "PNG")


def make_source_b(path: Path) -> None:
    """400x300 solid gray-blue."""
    Image.new("RGB", (400, 300), (100, 150, 200)).save(path, "PNG")


def rich_recipe(sha: str) -> dict:
    """One recipe touching every layer except linked arrows and export."""
    return {
        "version": 1,
        "source": {"sha256": sha, "width": 96, "height": 72, "format": "PNG"},
        "brief": "Slice 2 baseline: every layer, no new fields.",
        "crop": {"x": 8, "y": 6, "width": 80, "height": 60},
        "padding": {"top": 20, "right": 12, "bottom": 16, "left": 64},
        "background": {"type": "linear", "from": "#F6F7F9", "to": "#E4E8EF", "angle": 0},
        "spotlight": {
            "opacity": 0.45,
            "blur_radius": 3,
            "color": "#FFFFFF",
            "regions": [{"x": 20, "y": 20, "width": 30, "height": 24, "corner_radius": 6}],
        },
        "arrows": [
            {"tail": {"x": 20, "y": 50}, "tip": {"x": 60, "y": 30}},
            {
                "tail": {"x": 20, "y": 56},
                "tip": {"x": 62, "y": 44},
                "style": STYLE,
                "layer": "canvas",
            },
        ],
        "shapes": [
            {
                "type": "rect",
                "x": 24,
                "y": 22,
                "width": 24,
                "height": 20,
                "corner_radius": 5,
                "stroke": {"color": "#E4572E", "width": 3},
                "layer": "canvas",
            },
            {
                "type": "ellipse",
                "x": 40,
                "y": 40,
                "width": 28,
                "height": 16,
                "fill": {"color": "#2E5AAC", "opacity": 0.2},
            },
        ],
        "badges": [
            {
                "text": "1",
                "at": {"x": -40, "y": 30},
                "diameter": 24,
                "color": "#E4572E",
                "text_color": "#FFFFFF",
                "font": "sans",
                "weight": 700,
                "border": {"color": "#1E1A16", "width": 2},
            },
            {
                "text": "2",
                "at": {"x": 60, "y": 16},
                "diameter": 18,
                "color": "#2E5AAC",
                "text_color": "#FFFFFF",
                "font": "mono",
                "weight": 600,
            },
        ],
        "frame": {
            "corner_radius": 8,
            "shadow": {
                "offset_x": 0,
                "offset_y": 6,
                "blur": 10,
                "color": "#000000",
                "opacity": 0.3,
            },
            "chrome": {
                "style": "browser",
                "theme": "light",
                "height": 20,
                "title": "example.com/docs",
            },
        },
        "texts": [
            {
                "text": "Frame it\nwith notes",
                "at": {"x": -50, "y": 48},
                "font": "sans",
                "size": 20,
                "weight": 700,
                "color": "#111827",
                "align": "center",
                "line_height": 1.5,
                "glow": {"color": "#FFC440", "radius": 6},
                "plate": {"color": "#B01822", "padding": 6, "corner_radius": 4},
                "underline": {"color": "#E5484D", "width": 3, "style": "wave"},
                "tracking": 1.5,
                "transform": "upper",
            },
            {
                "text": "plain body text",
                "at": {"x": -50, "y": 88},
                "font": "hand",
                "size": 18,
                "weight": 600,
                "color": "#B01822",
            },
        ],
        "redactions": [
            {"x": 10, "y": 10, "width": 30, "height": 10, "mode": "fill", "color": "#1E1A16"},
            {"x": 60, "y": 40, "width": 20, "height": 16, "mode": "pixelate", "block": 8},
        ],
        "aspect": {"width": 4, "height": 3, "align_x": "center", "align_y": "top"},
    }


def linked_recipe(sha: str) -> dict:
    """The margin-note project the callouts suite uses, with a linked arrow."""
    return {
        "version": 1,
        "source": {"sha256": sha, "width": 400, "height": 300, "format": "PNG"},
        "brief": "Slice 2 baseline: linked arrow, no new fields.",
        "crop": {"x": 0, "y": 0, "width": 400, "height": 300},
        "padding": {"top": 0, "right": 0, "bottom": 0, "left": 140},
        "background": "#FFFFFF",
        "texts": [
            {
                "text": "Deploy\nthe build",
                "at": {"x": -110, "y": 40},
                "font": "sans",
                "size": 30,
                "weight": 700,
                "color": "#111827",
                "line_height": 1.2,
            }
        ],
        "badges": [
            {
                "text": "1",
                "at": {"x": -100, "y": 150},
                "diameter": 40,
                "color": "#E4572E",
                "text_color": "#FFFFFF",
                "font": "sans",
                "weight": 700,
            }
        ],
        "arrows": [
            {
                "note": {"texts": [0], "badges": [0]},
                "target": {"x": 250, "y": 180, "width": 70, "height": 40},
                "gap": 16,
                "style": LINKED_STYLE,
            }
        ],
    }


def _mono(size: int, weight: float = 500.0) -> ImageFont.FreeTypeFont:
    """The bundled mono font loaded exactly as the renderer loads it."""
    font = ImageFont.truetype(str(MONO), size)
    font.set_variation_by_axes([weight])
    return font


def _note(**overrides) -> dict:
    value = {
        "text": "one two three",
        "at": {"x": 4, "y": 4},
        "font": "mono",
        "size": 24,
        "weight": 500,
        "color": "#000000",
    }
    value.update(overrides)
    return value


class TextWrapFixture(SpotlightFixture):
    pass


class TestWrapping(TextWrapFixture):
    def test_breaks_at_the_hand_computed_word(self) -> None:
        # With mono 24 every word has a fixed advance, so the break point is
        # hand-computable: pick max_width between the width of "one two"
        # and the width of "one two three"; the third word must wrap.
        font = _mono(24)
        two_words = font.getlength("one two")
        three_words = font.getlength("one two three")
        max_width = math.floor((two_words + three_words) / 2)
        self.assertGreater(max_width, two_words)
        self.assertLess(max_width, three_words)
        self.create(lambda p: Image.new("RGB", (200, 120), WHITE).save(p, "PNG"))
        self.edit(
            background="#FFFFFF",
            texts=[_note(at={"x": 4, "y": 4}, max_width=max_width)],
        )
        measured = _run_cli("measure", str(self.project), cwd=self.tmp)
        self.assertEqual(measured.returncode, 0, msg=measured.stderr)
        facts = json.loads(measured.stdout)
        self.assertEqual(facts["texts"][0]["line_count"], 2)
        result, output = self.render()
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        with Image.open(output) as image:
            rows = [
                y
                for y in range(image.height)
                if any(image.getpixel((x, y)) != WHITE for x in range(image.width))
            ]
        bands = []
        for y in rows:
            if not bands or y - bands[-1][-1] > 2:
                bands.append([y])
            else:
                bands[-1].append(y)
        self.assertEqual(len(bands), 2)
        # One inter-line gap at spacing 1.2 * 24; ascender differences
        # between the wrapped words allow a small slack.
        self.assertAlmostEqual(bands[1][0] - bands[0][0], round(1.2 * 24), delta=6)

    def test_a_single_word_wider_than_max_width_stays_whole(self) -> None:
        font = _mono(24)
        word = "m" * 20
        self.assertGreater(font.getlength(word), 100)
        self.create(lambda p: Image.new("RGB", (200, 60), WHITE).save(p, "PNG"))
        self.edit(
            background="#FFFFFF",
            texts=[_note(text=word, at={"x": 2, "y": 4}, max_width=100)],
        )
        measured = _run_cli("measure", str(self.project), cwd=self.tmp)
        self.assertEqual(measured.returncode, 0, msg=measured.stderr)
        facts = json.loads(measured.stdout)
        entry = facts["texts"][0]
        self.assertEqual(entry["line_count"], 1)
        self.assertGreater(entry["bounds"]["width"], 100)

    def test_newline_paragraphs_still_break_lines(self) -> None:
        self.create(lambda p: Image.new("RGB", (200, 60), WHITE).save(p, "PNG"))
        self.edit(
            background="#FFFFFF",
            texts=[_note(text="alpha\nbeta", at={"x": 4, "y": 4}, max_width=20000)],
        )
        measured = _run_cli("measure", str(self.project), cwd=self.tmp)
        self.assertEqual(measured.returncode, 0, msg=measured.stderr)
        self.assertEqual(json.loads(measured.stdout)["texts"][0]["line_count"], 2)

    def test_an_empty_paragraph_stays_one_empty_line(self) -> None:
        self.create(lambda p: Image.new("RGB", (200, 60), WHITE).save(p, "PNG"))
        self.edit(
            background="#FFFFFF",
            texts=[_note(text="alpha\n\nbeta", at={"x": 4, "y": 4}, max_width=20000)],
        )
        measured = _run_cli("measure", str(self.project), cwd=self.tmp)
        self.assertEqual(measured.returncode, 0, msg=measured.stderr)
        self.assertEqual(json.loads(measured.stdout)["texts"][0]["line_count"], 3)

    def test_tracked_widths_drive_the_break_too(self) -> None:
        # With tracking 5 the tracked width of "one two" grows past the
        # plain advance, so a max_width that fits the untracked line still
        # wraps the tracked one.
        font = _mono(24)
        plain = font.getlength("one two")
        tracked = sum(font.getlength(c) for c in "one two") + 5 * (len("one two") - 1)
        self.assertGreater(tracked, plain)
        self.create(lambda p: Image.new("RGB", (200, 120), WHITE).save(p, "PNG"))
        self.edit(
            background="#FFFFFF",
            texts=[
                _note(at={"x": 4, "y": 4}, max_width=math.floor((plain + tracked) / 2), tracking=5)
            ],
        )
        measured = _run_cli("measure", str(self.project), cwd=self.tmp)
        self.assertEqual(measured.returncode, 0, msg=measured.stderr)
        self.assertGreaterEqual(json.loads(measured.stdout)["texts"][0]["line_count"], 2)


class TestWrappedTreatments(TextWrapFixture):
    def test_plate_and_underline_follow_the_wrapped_lines(self) -> None:
        font = _mono(24)
        two_words = font.getlength("one two")
        three_words = font.getlength("one two three")
        max_width = math.floor((two_words + three_words) / 2)
        self.create(lambda p: Image.new("RGB", (200, 140), WHITE).save(p, "PNG"))
        self.edit(
            background="#FFFFFF",
            texts=[
                _note(
                    at={"x": 4, "y": 6},
                    max_width=max_width,
                    plate={"color": "#B01822", "padding": 5, "corner_radius": 3},
                    underline={"color": "#E5484D", "width": 4, "style": "straight"},
                )
            ],
        )
        measured = _run_cli("measure", str(self.project), cwd=self.tmp)
        self.assertEqual(measured.returncode, 0, msg=measured.stderr)
        entry = json.loads(measured.stdout)["texts"][0]
        self.assertEqual(entry["line_count"], 2)
        # The plate wraps both lines: the bounds are at least two lines and
        # their spacing tall, padding notwithstanding.
        self.assertGreaterEqual(entry["bounds"]["height"], round(1.2 * 24))
        result, output = self.render()
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        with Image.open(output) as image:
            black_rows = [
                y
                for y in range(image.height)
                if any(image.getpixel((x, y)) == BLACK for x in range(image.width))
            ]
            underline = [
                (x, y)
                for y in range(image.height)
                for x in range(image.width)
                if image.getpixel((x, y)) == (229, 72, 77)
            ]
        bands = []
        for y in black_rows:
            if not bands or y - bands[-1][-1] > 2:
                bands.append([y])
            else:
                bands[-1].append(y)
        self.assertEqual(len(bands), 2)
        # The underline sits below the second line's ink, and spans the
        # second line's width, not the first line's wider one.
        self.assertGreater(min(y for _, y in underline), bands[1][-1])
        underline_width = max(x for x, _ in underline) - min(x for x, _ in underline)
        self.assertLess(underline_width, three_words)

    def test_wrapped_note_feeds_the_linked_arrow_measurement(self) -> None:
        self.create(make_source_b)
        self.edit(
            crop={"x": 0, "y": 0, "width": 400, "height": 300},
            padding={"top": 0, "right": 0, "bottom": 0, "left": 160},
            texts=[
                {
                    "text": "Deploy the build now",
                    "at": {"x": -150, "y": 40},
                    "font": "sans",
                    "size": 30,
                    "weight": 700,
                    "color": "#111827",
                    "max_width": 120,
                }
            ],
            arrows=[
                {
                    "note": {"texts": [0]},
                    "target": {"x": 250, "y": 180, "width": 70, "height": 40},
                    "gap": 16,
                    "style": LINKED_STYLE,
                }
            ],
        )
        result, output = self.render()
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        measured = _run_cli("measure", str(self.project), cwd=self.tmp)
        self.assertEqual(measured.returncode, 0, msg=measured.stderr)
        facts = json.loads(measured.stdout)
        line_count = facts["texts"][0]["line_count"]
        self.assertGreaterEqual(line_count, 2)
        report = _read_json(output.with_suffix(".report.json"))
        bounds = report["arrows"][0]["placement"]["note_bounds"]
        # The group the arrow measured spans every wrapped line: at least
        # the line count minus one inter-line gap at 1.2 * 30 spacing.
        self.assertGreaterEqual(bounds["height"], (line_count - 1) * round(1.2 * 30))


class TestWrapReportAndSchema(TextWrapFixture):
    def test_report_mirrors_max_width_and_adds_line_count(self) -> None:
        self.create(lambda p: Image.new("RGB", (200, 120), WHITE).save(p, "PNG"))
        self.edit(
            background="#FFFFFF",
            texts=[
                _note(at={"x": 4, "y": 4}, max_width=90),
                _note(text="plain", at={"x": 4, "y": 80}, size=16),
            ],
        )
        result, output = self.render()
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        entries = _read_json(output.with_suffix(".report.json"))["texts"]
        self.assertEqual(entries[0]["max_width"], 90)
        self.assertEqual(entries[0]["line_count"], 3)
        self.assertEqual(list(entries[0])[-1], "line_count")
        self.assertNotIn("max_width", entries[1])
        self.assertNotIn("line_count", entries[1])
        self.assertEqual(
            list(entries[1]),
            ["text", "at", "font", "size", "weight", "color", "font_sha256"],
        )

    def test_max_width_boundaries_admitted(self) -> None:
        self.create(lambda p: Image.new("RGB", (200, 60), WHITE).save(p, "PNG"))
        self.edit(
            background="#FFFFFF",
            texts=[_note(text="x", at={"x": 4, "y": 4}, max_width=16)],
        )
        result, _ = self.render("low.png")
        self.assertEqual(result.returncode, 0, msg=result.stderr)

    def test_malformed_max_width_rejected_with_path_named_messages(self) -> None:
        self.create(lambda p: Image.new("RGB", (200, 60), WHITE).save(p, "PNG"))
        cases: list[tuple[object, str]] = [
            (None, "texts[0].max_width must be an integer from 16 through 20000"),
            (True, "texts[0].max_width must be an integer from 16 through 20000"),
            (15, "texts[0].max_width must be an integer from 16 through 20000"),
            (20001, "texts[0].max_width must be an integer from 16 through 20000"),
            (16.5, "texts[0].max_width must be an integer from 16 through 20000"),
            ("100", "texts[0].max_width must be an integer from 16 through 20000"),
        ]
        for index, (max_width, word) in enumerate(cases):
            with self.subTest(index=index):
                self.edit(background="#FFFFFF", texts=[_note(max_width=max_width)])
                result, output = self.render(f"bad-{index}.png")
                self.assert_rejected(result, output, word)


class TestMaxWidthFreeByteIdentity(TextWrapFixture):
    """A recipe that uses none of the new fields renders its old bytes."""

    def _baseline_project(self, name: str, source_factory, recipe_factory) -> Path:
        image = self.tmp / f"{name}-source.png"
        source_factory(image)
        project = self.tmp / name
        created = _run_cli("create", str(image), str(project), "--brief", "baseline", cwd=self.tmp)
        self.assertEqual(created.returncode, 0, msg=created.stderr)
        recipe = recipe_factory(hashlib.sha256(image.read_bytes()).hexdigest())
        (project / "recipe.json").write_text(json.dumps(recipe, indent=2) + "\n")
        return project

    def test_rich_recipe_renders_the_retained_baseline_bytes(self) -> None:
        project = self._baseline_project("rich", make_source_a, rich_recipe)
        output = self.tmp / "rich.png"
        result = _run_cli("render", str(project), str(output), cwd=self.tmp)
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        self.assertEqual(hashlib.sha256(output.read_bytes()).hexdigest(), BASELINE_PNG["rich"])
        self.assertEqual(
            hashlib.sha256(output.with_suffix(".report.json").read_bytes()).hexdigest(),
            BASELINE_REPORT["rich"],
        )

    def test_linked_recipe_renders_the_retained_baseline_bytes(self) -> None:
        project = self._baseline_project("linked", make_source_b, linked_recipe)
        output = self.tmp / "linked.png"
        result = _run_cli("render", str(project), str(output), cwd=self.tmp)
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        self.assertEqual(hashlib.sha256(output.read_bytes()).hexdigest(), BASELINE_PNG["linked"])
        self.assertEqual(
            hashlib.sha256(output.with_suffix(".report.json").read_bytes()).hexdigest(),
            BASELINE_REPORT["linked"],
        )


if __name__ == "__main__":
    unittest.main()
