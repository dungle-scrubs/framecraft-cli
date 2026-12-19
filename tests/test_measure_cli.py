"""CLI subprocess tests for the read-only measure command.

Measure prints where every text note and badge paints, in source pixels,
from the same layout the painters use. The oracles are independent: the
canvas and pane rectangles hand-computed, the plain-note bounds recomputed
from the bundled font through Pillow's own textbbox with the documented
floor/ceil rounding, painted-ink containment from real renders, and stderr
equality with render on the failures render reports before painting.
"""

from __future__ import annotations

import json
import math
import unittest
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from tests.test_cli_subprocess import REPO, _run_cli
from tests.test_spotlight_cli import SpotlightFixture

MONO = REPO / "framecraft" / "assets" / "fonts" / "JetBrainsMono[wght].ttf"
BACKGROUND = (240, 240, 240)
SOURCE_COLOR = (120, 140, 160)
NOTE_COLOR = "#111111"
BADGE_COLOR = "#E4572E"
# The shared geometry: crop (2, 3, 20, 10) with a 40-pixel left margin and
# 2/4/6 on the other sides, so the canvas is [-38, 26) x [1, 19) in source
# pixels and the pane is [2, 22) x [3, 13).
GEOMETRY = {
    "crop": {"x": 2, "y": 3, "width": 20, "height": 10},
    "padding": {"top": 2, "right": 4, "bottom": 6, "left": 40},
}


def _make_solid_png(path, width=40, height=30, color=BACKGROUND):
    Image.new("RGB", (width, height), color).save(path, "PNG")


def _mono(size: int, weight: float = 500.0) -> ImageFont.FreeTypeFont:
    """The bundled mono font loaded exactly as the renderer loads it."""
    font = ImageFont.truetype(str(MONO), size)
    font.set_variation_by_axes([weight])
    return font


def _note(**overrides) -> dict:
    value = {
        "text": "note",
        "at": {"x": 4, "y": 4},
        "font": "mono",
        "size": 16,
        "weight": 500,
        "color": NOTE_COLOR,
    }
    value.update(overrides)
    return value


def _badge(at: dict, diameter: int = 14) -> dict:
    return {
        "text": "1",
        "at": at,
        "diameter": diameter,
        "color": BADGE_COLOR,
        "text_color": "#FFFFFF",
        "font": "mono",
        "weight": 500,
    }


class MeasureFixture(SpotlightFixture):
    def measure(self):
        return _run_cli("measure", str(self.project), cwd=self.tmp)

    def measure_json(self) -> dict:
        result = self.measure()
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        self.assertEqual(result.stderr, "")
        return json.loads(result.stdout)

    def project_state(self) -> dict:
        return {
            entry.name: (entry.read_bytes() if entry.is_file() else b"<dir>")
            for entry in sorted(self.project.iterdir())
        }


class TestMeasureShape(MeasureFixture):
    def test_empty_arrays_when_the_recipe_has_no_labels(self) -> None:
        self.create(_make_solid_png)
        self.edit(**GEOMETRY)
        facts = self.measure_json()
        self.assertEqual(list(facts), ["canvas", "pane", "texts", "badges", "images", "overlaps"])
        self.assertEqual(facts["images"], [])
        self.assertEqual(facts["canvas"], {"x": -38, "y": 1, "width": 64, "height": 18})
        self.assertEqual(facts["pane"], {"x": 2, "y": 3, "width": 20, "height": 10})
        self.assertEqual(facts["texts"], [])
        self.assertEqual(facts["badges"], [])
        self.assertEqual(facts["overlaps"], [])

    def test_plain_note_bounds_match_the_documented_ink_rule(self) -> None:
        # A plain note (no plate, glow, underline or tracking) has exactly
        # the glyphs' ink as its extent, so the documented rule - Pillow's
        # textbbox at the anchor, floored and ceiled into source space -
        # predicts the reported bounds exactly.
        self.create(_make_solid_png)
        note = _note(text="ink", at={"x": -10, "y": 2}, size=12)
        self.edit(**GEOMETRY, background="#F0F0F0", texts=[note])
        facts = self.measure_json()
        font = _mono(12)
        with Image.new("L", (1, 1)) as scratch:
            measure = ImageDraw.Draw(scratch)
            origin_x = -10 - 2 + 40
            origin_y = 2 - 3 + 2
            box = measure.textbbox((origin_x, origin_y), "ink", anchor="la", font=font)
        shift_x, shift_y = 2 - 40, 3 - 2
        expected = {
            "x": math.floor(shift_x + box[0]),
            "y": math.floor(shift_y + box[1]),
            "width": math.ceil(shift_x + box[2]) - math.floor(shift_x + box[0]),
            "height": math.ceil(shift_y + box[3]) - math.floor(shift_y + box[1]),
        }
        entry = facts["texts"][0]
        self.assertEqual(entry["index"], 0)
        self.assertEqual(entry["bounds"], expected)
        self.assertEqual(entry["line_count"], 1)
        self.assertTrue(entry["inside_canvas"])
        self.assertTrue(entry["overlaps_pane"])

    def test_badge_bounds_are_the_disc_with_its_ink_margin(self) -> None:
        # The badge's extent is its disc grown by the documented 3-pixel ink
        # margin, unioned with the glyph box; for a one-character badge the
        # disc box dominates, so the bounds are the disc box rounded outward.
        self.create(_make_solid_png)
        self.edit(**GEOMETRY, badges=[_badge({"x": 6, "y": 6}, diameter=12)])
        facts = self.measure_json()
        entry = facts["badges"][0]
        self.assertEqual(entry["index"], 0)
        # Disc center source (6, 6), radius 6, ink margin 3: [-3, 15).
        self.assertEqual(entry["bounds"], {"x": -3, "y": -3, "width": 18, "height": 18})
        self.assertFalse(entry["inside_canvas"])  # the canvas starts at y 1
        self.assertTrue(entry["overlaps_pane"])

    def test_wrapped_note_reports_the_wrapped_line_count(self) -> None:
        self.create(_make_solid_png)
        self.edit(
            crop={"x": 0, "y": 0, "width": 40, "height": 30},
            padding=0,
            texts=[_note(text="one two three", at={"x": 2, "y": 2}, max_width=48)],
        )
        facts = self.measure_json()
        self.assertEqual(facts["texts"][0]["line_count"], 3)


class TestMeasureGeometryFlags(MeasureFixture):
    def _measure_labels(self, texts=None, badges=None) -> dict:
        self.create(_make_solid_png)
        extra = dict(GEOMETRY)
        if texts is not None:
            extra["texts"] = texts
        if badges is not None:
            extra["badges"] = badges
        self.edit(**extra)
        return self.measure_json()

    def test_note_wholly_in_padding_overlaps_no_pane(self) -> None:
        facts = self._measure_labels(texts=[_note(at={"x": -36, "y": 2}, size=12)])
        entry = facts["texts"][0]
        self.assertTrue(entry["inside_canvas"])
        self.assertFalse(entry["overlaps_pane"])
        self.assertLessEqual(entry["bounds"]["x"] + entry["bounds"]["width"], 2)

    def test_note_ink_past_the_canvas_edge_is_not_inside(self) -> None:
        # The anchor sits inside the canvas (the schema enforces that), but
        # a long line of ink runs past the right edge and is clipped there.
        facts = self._measure_labels(texts=[_note(text="m" * 10, at={"x": 20, "y": 1}, size=24)])
        entry = facts["texts"][0]
        self.assertFalse(entry["inside_canvas"])
        self.assertTrue(entry["overlaps_pane"])

    def test_overlaps_pairs_in_index_order_texts_before_badges(self) -> None:
        facts = self._measure_labels(
            texts=[
                _note(text="one", at={"x": 6, "y": 4}, size=16),
                _note(text="two", at={"x": 8, "y": 9}, size=16),
            ],
            badges=[_badge({"x": 14, "y": 8})],
        )
        self.assertEqual(
            facts["overlaps"],
            [
                {"a": "texts[0]", "b": "texts[1]"},
                {"a": "texts[0]", "b": "badges[0]"},
                {"a": "texts[1]", "b": "badges[0]"},
            ],
        )

    def test_separate_labels_report_no_overlap(self) -> None:
        facts = self._measure_labels(
            texts=[
                _note(text="n", at={"x": -36, "y": 2}, size=12),
                _note(text="two", at={"x": 12, "y": 5}, size=12),
            ]
        )
        self.assertEqual(facts["overlaps"], [])
        self.assertFalse(facts["texts"][0]["overlaps_pane"])
        self.assertTrue(facts["texts"][1]["overlaps_pane"])


class TestMeasureAgainstPaintedInk(MeasureFixture):
    """The bounds hold every pixel a render of one label paints."""

    def _painted_bbox_in_source(self, output: Path) -> tuple[int, int, int, int]:
        """The bounding box of label pixels, in source pixels."""
        with Image.open(output) as image:
            pixels = image.load()
            xs, ys = [], []
            for y in range(image.height):
                for x in range(image.width):
                    if pixels[x, y] not in (BACKGROUND, SOURCE_COLOR):
                        xs.append(x)
                        ys.append(y)
        left, top, right, bottom = min(xs), min(ys), max(xs) + 1, max(ys) + 1
        # The crop sits at (2, 3) with padding (top 2, right 4, bottom 6,
        # left 40): source = canvas + (crop.x - left, crop.y - top).
        return (left - 38, top + 1, right - 38, bottom + 1)

    def _label_project(self, **recipe_extra) -> None:
        self.create(lambda p: _make_solid_png(p, color=SOURCE_COLOR))
        self.edit(**GEOMETRY, background="#F0F0F0", **recipe_extra)

    def test_note_bounds_contain_and_are_tight_to_the_painted_ink(self) -> None:
        self._label_project(texts=[_note(text="ink", at={"x": -36, "y": 3}, size=10)])
        facts = self.measure_json()
        bounds = facts["texts"][0]["bounds"]
        result, output = self.render("ink.png")
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        box = self._painted_bbox_in_source(output)
        # Containment: every painted pixel lies inside the bounds.
        self.assertLessEqual(bounds["x"], box[0])
        self.assertLessEqual(bounds["y"], box[1])
        self.assertGreaterEqual(bounds["x"] + bounds["width"], box[2])
        self.assertGreaterEqual(bounds["y"] + bounds["height"], box[3])
        # Tightness: the painted box starts no more than one rounding
        # pixel inside each bound.
        self.assertLessEqual(box[0] - bounds["x"], 1)
        self.assertLessEqual(box[1] - bounds["y"], 1)
        self.assertLessEqual(bounds["x"] + bounds["width"] - box[2], 1)
        self.assertLessEqual(bounds["y"] + bounds["height"] - box[3], 1)

    def test_wrapped_note_bounds_span_every_wrapped_line(self) -> None:
        self._label_project(
            texts=[_note(text="one two three", at={"x": 2, "y": 4}, size=12, max_width=48)]
        )
        facts = self.measure_json()
        entry = facts["texts"][0]
        self.assertEqual(entry["line_count"], 3)
        # Three wrapped lines at spacing 1.2 * 12: the bounds cannot be
        # shorter than two inter-line gaps.
        self.assertGreaterEqual(entry["bounds"]["height"], 2 * round(1.2 * 12))

    def test_badge_bounds_contain_the_painted_disc(self) -> None:
        self._label_project(badges=[_badge({"x": 10, "y": 8}, diameter=14)])
        facts = self.measure_json()
        bounds = facts["badges"][0]["bounds"]
        result, output = self.render("badge.png")
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        box = self._painted_bbox_in_source(output)
        self.assertLessEqual(bounds["x"], box[0])
        self.assertLessEqual(bounds["y"], box[1])
        self.assertGreaterEqual(bounds["x"] + bounds["width"], box[2])
        self.assertGreaterEqual(bounds["y"] + bounds["height"], box[3])
        # The documented badge extent keeps a 3-pixel ink margin, so the
        # painted disc sits at most that margin plus rounding inside.
        self.assertLessEqual(box[0] - bounds["x"], 4)
        self.assertLessEqual(box[1] - bounds["y"], 4)
        self.assertLessEqual(bounds["x"] + bounds["width"] - box[2], 4)
        self.assertLessEqual(bounds["y"] + bounds["height"] - box[3], 4)


class TestMeasureReadOnlyAndFailures(MeasureFixture):
    def test_command_is_read_only_and_deterministic(self) -> None:
        self.create(_make_solid_png)
        self.edit(padding=4, texts=[_note()])
        before = self.project_state()
        tmp_before = sorted(entry.name for entry in self.tmp.iterdir())
        first = self.measure()
        second = self.measure()
        self.assertEqual(first.returncode, 0, msg=first.stderr)
        self.assertEqual(first.stdout, second.stdout)
        self.assertEqual(self.project_state(), before)
        self.assertEqual(sorted(entry.name for entry in self.tmp.iterdir()), tmp_before)

    def test_missing_project_rejects_concisely(self) -> None:
        result = _run_cli("measure", str(self.tmp / "no-such-project"), cwd=self.tmp)
        self.assertEqual(result.returncode, 2)
        self.assertEqual(result.stdout, "")
        self.assertIn("framecraft:", result.stderr)
        self.assertNotIn("Traceback", result.stderr)

    def _assert_same_failure_as_render(self, word: str) -> None:
        output = self.tmp / "probe.png"
        rendered = _run_cli("render", str(self.project), str(output), cwd=self.tmp)
        checked = self.measure()
        self.assertEqual(rendered.returncode, 2, msg=rendered.stderr)
        self.assertEqual(checked.returncode, 2, msg=checked.stderr)
        self.assertEqual(checked.stdout, "")
        self.assertEqual(checked.stderr, rendered.stderr)
        self.assertEqual(len(checked.stderr.strip().splitlines()), 1)
        self.assertNotIn("Traceback", checked.stderr)
        self.assertIn(word, checked.stderr)

    def test_bad_recipe_rejects_like_render(self) -> None:
        self.create(_make_solid_png)
        (self.project / "recipe.json").write_text("{not json")
        self._assert_same_failure_as_render("not valid JSON")

    def test_tampered_source_rejects_like_render(self) -> None:
        self.create(_make_solid_png)
        (self.project / "source").write_bytes(b"tampered")
        self._assert_same_failure_as_render("integrity")

    def test_unplaceable_linked_arrow_rejects_like_render(self) -> None:
        self.create(lambda p: _make_solid_png(p, width=400, height=300))
        self.edit(
            crop={"x": 0, "y": 0, "width": 400, "height": 300},
            padding={"top": 0, "right": 0, "bottom": 0, "left": 140},
            texts=[
                {
                    "text": "Deploy\nthe build",
                    "at": {"x": -110, "y": 40},
                    "font": "sans",
                    "size": 30,
                    "weight": 700,
                    "color": "#111827",
                }
            ],
            arrows=[
                {
                    "note": {"texts": [0]},
                    "target": {"x": 250, "y": 180, "width": 70, "height": 40},
                    "gap": 16,
                    "style": {
                        "template": "tapered-v1",
                        "color": "#E5484D",
                        "shaft_width": 18.0,
                        "head_size": 48.0,
                        "bend": 0.0,
                        "rounding": 3.0,
                        "border_width": 2.0,
                        "glow_sigma": 0.0,
                    },
                    # The avoid rectangle covers the whole corridor, so no
                    # straight link fits and render refuses before painting.
                    "avoid": [{"x": 0, "y": 0, "width": 400, "height": 300}],
                }
            ],
        )
        self._assert_same_failure_as_render("no straight link fits")


if __name__ == "__main__":
    unittest.main()
