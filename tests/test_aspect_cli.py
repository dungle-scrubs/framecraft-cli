"""CLI subprocess tests for the optional aspect ratio.

The aspect ratio grows the canvas with extra padding until it reaches the
target ratio. It never crops and never moves anything: every position
stays source-anchored, so the pane keeps its place inside the grown
canvas. The oracles here are literal: the padding arithmetic of the
nine alignments on a wide and a tall canvas, the report's resolved
padding, and the admission limit.
"""

from __future__ import annotations

import unittest

from PIL import Image

from tests.test_cli_subprocess import _read_json
from tests.test_spotlight_cli import SpotlightFixture

# A canvas that is too narrow for 16:9: 20x20 grows to 36x20, so 16
# columns are added.
WIDE_CANVAS = {"x": 0, "y": 0, "width": 20, "height": 20}
WIDE_SIDES = {
    "left": {"top": 0, "right": 16, "bottom": 0, "left": 0},
    "center": {"top": 0, "right": 8, "bottom": 0, "left": 8},
    "right": {"top": 0, "right": 0, "bottom": 0, "left": 16},
}
# A canvas that is too wide for 16:9: 40x20 grows to 40x23, so 3 rows
# are added.
TALL_CANVAS = {"x": 0, "y": 0, "width": 40, "height": 20}
TALL_SIDES = {
    "top": {"top": 0, "right": 0, "bottom": 3, "left": 0},
    "center": {"top": 1, "right": 0, "bottom": 2, "left": 0},
    "bottom": {"top": 3, "right": 0, "bottom": 0, "left": 0},
}
ALIGN_X = ("left", "center", "right")
ALIGN_Y = ("top", "center", "bottom")


def _make_solid_png(path, width=40, height=20, color=(240, 240, 240)):
    Image.new("RGB", (width, height), color).save(path, "PNG")


class AspectFixture(SpotlightFixture):
    pass


class TestAspectSchema(AspectFixture):
    def test_each_alignment_grows_a_wide_canvas_by_columns(self) -> None:
        self.create(lambda p: _make_solid_png(p, 20, 20))
        for align_x in ALIGN_X:
            for align_y in ALIGN_Y:
                with self.subTest(align_x=align_x, align_y=align_y):
                    self.edit(
                        crop=WIDE_CANVAS,
                        aspect={"width": 16, "height": 9, "align_x": align_x, "align_y": align_y},
                    )
                    result, output = self.render(f"wide-{align_x}-{align_y}.png")
                    self.assertEqual(result.returncode, 0, msg=result.stderr)
                    with Image.open(output) as image:
                        self.assertEqual(image.size, (36, 20))
                    report = _read_json(output.with_suffix(".report.json"))
                    self.assertEqual(report["resolved_padding"], WIDE_SIDES[align_x])

    def test_each_alignment_grows_a_tall_canvas_by_rows(self) -> None:
        self.create(lambda p: _make_solid_png(p, 40, 20))
        for align_x in ALIGN_X:
            for align_y in ALIGN_Y:
                with self.subTest(align_x=align_x, align_y=align_y):
                    self.edit(
                        crop=TALL_CANVAS,
                        aspect={"width": 16, "height": 9, "align_x": align_x, "align_y": align_y},
                    )
                    result, output = self.render(f"tall-{align_x}-{align_y}.png")
                    self.assertEqual(result.returncode, 0, msg=result.stderr)
                    with Image.open(output) as image:
                        self.assertEqual(image.size, (40, 23))
                    report = _read_json(output.with_suffix(".report.json"))
                    self.assertEqual(report["resolved_padding"], TALL_SIDES[align_y])

    def test_a_matching_ratio_adds_nothing(self) -> None:
        self.create(lambda p: _make_solid_png(p, 32, 18))
        self.edit(
            crop={"x": 0, "y": 0, "width": 32, "height": 18}, aspect={"width": 16, "height": 9}
        )
        result, output = self.render()
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        with Image.open(output) as image:
            self.assertEqual(image.size, (32, 18))
        report = _read_json(output.with_suffix(".report.json"))
        self.assertEqual(report["resolved_padding"], {"top": 0, "right": 0, "bottom": 0, "left": 0})
        self.assertEqual(report["padding"], 0)

    def test_the_aspect_never_moves_the_source_anchored_pane(self) -> None:
        self.create(lambda p: _make_solid_png(p, 20, 20))
        # The extra columns go to the right, so the pane keeps its origin.
        self.edit(
            crop=WIDE_CANVAS,
            background="#112233",
            aspect={"width": 16, "height": 9, "align_x": "left"},
        )
        result, output = self.render()
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        with Image.open(output) as image:
            self.assertEqual(image.getpixel((0, 0)), (240, 240, 240))
            self.assertEqual(image.getpixel((35, 0)), (17, 34, 51))
        # The extra columns go to the left, so the pane shifts right by the
        # grown margin while the canvas still starts at the same place.
        self.edit(
            crop=WIDE_CANVAS,
            background="#112233",
            aspect={"width": 16, "height": 9, "align_x": "right"},
        )
        result, output = self.render("right.png")
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        with Image.open(output) as image:
            self.assertEqual(image.getpixel((0, 0)), (17, 34, 51))
            self.assertEqual(image.getpixel((16, 0)), (240, 240, 240))

    def test_a_note_in_the_grown_area_is_admitted(self) -> None:
        self.create(lambda p: _make_solid_png(p, 20, 20))
        note = {
            "text": "x",
            "at": {"x": 22, "y": 2},
            "font": "sans",
            "size": 12,
            "weight": 400,
            "color": "#111827",
        }
        # Without the aspect the canvas ends at x = 20, so the note is out.
        self.edit(crop=WIDE_CANVAS, texts=[note])
        result, output = self.render("outside.png")
        self.assertEqual(result.returncode, 2)
        self.assertIn("must lie inside the output canvas", result.stderr)
        # The grown canvas reaches x = 36, so the same note is admitted.
        self.edit(crop=WIDE_CANVAS, aspect={"width": 16, "height": 9, "align_x": "left"})
        self.edit(texts=[note])
        result, output = self.render("inside.png")
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        with Image.open(output) as image:
            ink = [image.getpixel((x, y)) for x in range(20, 36) for y in range(0, 20)]
        self.assertNotIn((240, 240, 240), ink)

    def test_the_admission_limit_rejects_an_oversized_aspect(self) -> None:
        # A 100x700 crop at a 100:1 ratio needs a 70000x700 canvas, which
        # is 49 million pixels.
        self.create(lambda p: _make_solid_png(p, 100, 700))
        self.edit(aspect={"width": 100, "height": 1})
        result, output = self.render()
        self.assertEqual(result.returncode, 2)
        self.assertIn("output exceeds 40000000 pixel admission limit", result.stderr)
        self.assertFalse(output.exists())

    def test_the_report_keeps_the_authored_padding_and_the_resolved_one(self) -> None:
        self.create(lambda p: _make_solid_png(p, 40, 20))
        self.edit(
            crop=TALL_CANVAS,
            padding={"top": 1, "right": 2, "bottom": 3, "left": 4},
            aspect={"width": 16, "height": 9, "align_y": "bottom"},
        )
        result, output = self.render()
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        report = _read_json(output.with_suffix(".report.json"))
        self.assertEqual(report["padding"], {"top": 1, "right": 2, "bottom": 3, "left": 4})
        self.assertEqual(
            report["aspect"],
            {"width": 16, "height": 9, "align_x": "center", "align_y": "bottom"},
        )
        # The authored padding keeps its own sides and the grown rows are
        # added above the pane: the canvas is 46x24 and needs 26 rows.
        self.assertEqual(report["resolved_padding"], {"top": 3, "right": 2, "bottom": 3, "left": 4})
        with Image.open(output) as image:
            self.assertEqual(image.size, (46, 26))

    def test_malformed_aspect_rejected_with_specific_diagnostics(self) -> None:
        self.create(lambda p: _make_solid_png(p, 40, 20))
        cases: list[tuple[object, str]] = [
            (None, "aspect must be a JSON object"),
            (5, "aspect must be a JSON object"),
            ({}, "aspect.width must be an integer from 1 through 100"),
            ({"width": 16}, "aspect.height must be an integer from 1 through 100"),
            ({"width": 16, "height": 9, "extra": 1}, "aspect has unknown fields"),
            ({"width": 0, "height": 9}, "aspect.width must be an integer from 1 through 100"),
            ({"width": 101, "height": 9}, "aspect.width must be an integer from 1 through 100"),
            (
                {"width": 16.5, "height": 9},
                "aspect.width must be an integer from 1 through 100 (not a boolean)",
            ),
            ({"width": 16, "height": 0}, "aspect.height must be an integer from 1 through 100"),
            ({"width": 16, "height": 101}, "aspect.height must be an integer from 1 through 100"),
            (
                {"width": 16, "height": 9, "align_x": "middle"},
                'aspect.align_x must be "left", "center" or "right"',
            ),
            (
                {"width": 16, "height": 9, "align_x": 5},
                'aspect.align_x must be "left", "center" or "right"',
            ),
            (
                {"width": 16, "height": 9, "align_y": "left"},
                'aspect.align_y must be "top", "center" or "bottom"',
            ),
        ]
        for index, (aspect, word) in enumerate(cases):
            with self.subTest(index=index):
                self.edit(aspect=aspect)
                result, output = self.render(f"bad-{index}.png")
                self.assert_rejected(result, output, word)


if __name__ == "__main__":
    unittest.main()
