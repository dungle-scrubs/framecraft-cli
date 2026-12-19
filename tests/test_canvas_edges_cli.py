"""CLI tests for frame and text effects at the canvas edge.

Each case places geometry partly or wholly outside the output canvas and
checks that blur, glow and rounding are computed on the unclipped geometry
and only then clipped, so what remains visible is a slice of the full
effect. Also covers non-string `font` and `align` values, which must reject
cleanly instead of raising.
"""

from __future__ import annotations

import unittest

from PIL import Image

from tests.test_spotlight_cli import SpotlightFixture

BACKGROUND = (240, 240, 240)
PLATE = (176, 24, 34)


def _solid(width: int, height: int, color=BACKGROUND):
    def factory(path) -> None:
        Image.new("RGB", (width, height), color).save(path, "PNG")

    return factory


def _note(**overrides) -> dict:
    value = {
        "text": "H",
        "at": {"x": 8, "y": 8},
        "font": "sans",
        "size": 40,
        "weight": 400,
        "color": "#111111",
    }
    value.update(overrides)
    return value


class TestTextFieldTypes(SpotlightFixture):
    def test_non_string_font_or_align_rejects_without_traceback(self) -> None:
        self.create(_solid(120, 90))
        cases = [
            {"font": []},
            {"font": {}},
            {"align": []},
            {"align": {}},
            {"align": None},
        ]
        for index, override in enumerate(cases):
            with self.subTest(override=override):
                self.edit(texts=[_note(**override)])
                result, output = self.render(f"bad-{index}.png")
                field = next(iter(override))
                self.assert_rejected(result, output, field)


class TestEffectsBeyondCanvas(SpotlightFixture):
    def test_glow_from_offcanvas_glyph_reaches_visible_pixels(self) -> None:
        self.create(_solid(200, 120))
        note = _note(
            at={"x": 0, "y": 20},
            align="right",
            glow={"color": "#ffc440", "radius": 20},
        )
        self.edit(texts=[note])
        result, output = self.render()
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        with Image.open(output) as img:
            column = [img.getpixel((0, y)) for y in range(20, 70)]
        self.assertTrue(
            any(pixel[2] < BACKGROUND[2] - 10 for pixel in column),
            msg="glow of a glyph left of the canvas should tint the left edge",
        )

    def test_partly_offcanvas_plate_keeps_its_straight_edge(self) -> None:
        self.create(_solid(200, 120))
        note = _note(
            text="MMMM",
            at={"x": 0, "y": 30},
            align="center",
            size=32,
            plate={"color": "#b01822", "padding": 10, "corner_radius": 8},
        )
        self.edit(texts=[note])
        result, output = self.render()
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        with Image.open(output) as img:
            rgb = img.convert("RGB")
            plate_rows = [y for y in range(rgb.height) if rgb.getpixel((20, y)) == PLATE]
            self.assertTrue(plate_rows, msg="plate should be visible at x=20")
            top, bottom = min(plate_rows), max(plate_rows)
            self.assertEqual(rgb.getpixel((0, top + 1)), PLATE)
            self.assertEqual(rgb.getpixel((0, bottom - 1)), PLATE)

    def test_offcanvas_shadow_shape_still_casts_its_blur(self) -> None:
        self.create(_solid(10, 10, (255, 255, 255)))
        self.edit(
            padding=8,
            background="#FFFFFF",
            frame={
                "corner_radius": 0,
                "shadow": {
                    "offset_x": 20,
                    "offset_y": 0,
                    "blur": 10,
                    "color": "#000000",
                    "opacity": 1,
                },
            },
        )
        result, output = self.render()
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        with Image.open(output) as img:
            self.assertEqual(img.size, (26, 26))
            pixel = img.convert("RGB").getpixel((24, 13))
        self.assertLess(pixel[0], 255, msg="shadow blur should darken the right margin")


if __name__ == "__main__":
    unittest.main()
