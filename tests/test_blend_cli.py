"""CLI subprocess tests for the multiply blend on a shape fill.

The oracle is the settled arithmetic itself: each covered channel becomes
``dst * (255 - a + a * c / 255) / 255`` with both divisions rounded to
nearest, where ``a`` is the mask coverage times the quantized opacity and
``c`` the fill colour channel. Probes sit at least two pixels inside every
edge, where the supersampled mask is fully covered; edge probes assert the
in-between monotonicity instead of an exact value.
"""

from __future__ import annotations

import unittest

from PIL import Image

from tests.test_cli_subprocess import _read_json
from tests.test_spotlight_cli import SpotlightFixture

# A three-band source: white, black and mid grey, ten rows each.
WHITE = (255, 255, 255)
BLACK = (0, 0, 0)
GREY = (128, 128, 128)
YELLOW = (255, 255, 0)


def _make_banded_png(path, width: int = 32, height: int = 30) -> None:
    img = Image.new("RGB", (width, height), WHITE)
    for y in range(10, 20):
        for x in range(width):
            img.putpixel((x, y), BLACK)
    for y in range(20, height):
        for x in range(width):
            img.putpixel((x, y), GREY)
    img.save(path, "PNG")


def _quantized(opacity: float) -> int:
    return int(opacity * 255 + 0.5)


def _multiply(dst: int, value: int, alpha: int) -> int:
    """The documented integer arithmetic: both divisions rounded to nearest."""
    factor = 255 - alpha + (alpha * value + 127) // 255
    return (dst * factor + 127) // 255


def _expected(source: tuple[int, int, int], opacity: float) -> tuple[int, ...]:
    alpha = _quantized(opacity)
    return tuple(_multiply(source[i], YELLOW[i], alpha) for i in range(3))


def _highlighter(shape: dict | None = None, **fill_extra) -> dict:
    fill = {"color": "#FFFF00", "opacity": 0.5}
    fill.update(fill_extra)
    value = {"type": "rect", "x": 4, "y": 2, "width": 24, "height": 26, "fill": fill}
    if shape is not None:
        value.update(shape)
    return value


class TestBlendArithmetic(SpotlightFixture):
    def test_multiply_hand_computed_pixels_at_two_opacities(self) -> None:
        self.create(_make_banded_png)
        # One shape per opacity, side by side: half opacity left over the
        # same three bands, full opacity right.
        half = _highlighter({"x": 2, "width": 14}, opacity=0.5, blend="multiply")
        full = _highlighter({"x": 17, "width": 14}, opacity=1, blend="multiply")
        self.edit(shapes=[half, full])
        result, output = self.render()
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        bands = (("white", 5, WHITE), ("black", 15, BLACK), ("grey", 25, GREY))
        with Image.open(output) as img:
            for name, y, source in bands:
                for x, opacity in ((8, 0.5), (23, 1.0)):
                    pixel = img.getpixel((x, y))
                    for channel, value in zip(pixel, _expected(source, opacity), strict=True):
                        self.assertAlmostEqual(channel, value, delta=1, msg=f"{name} at {x},{y}")
            # The clean extremes are exact: black stays black at every
            # opacity, and white under full-opacity yellow takes the colour.
            self.assertEqual(img.getpixel((8, 15)), BLACK)
            self.assertEqual(img.getpixel((23, 5)), (255, 255, 0))
            self.assertEqual(img.getpixel((23, 15)), BLACK)
            # Dark ink under the highlighter stays dark: the black band's
            # green channel under half-opacity yellow is far darker than the
            # normal blend's mid grey would be.
            self.assertLessEqual(img.getpixel((8, 15))[1], 0)

    def test_multiply_antialiased_edge_stays_between_source_and_full_effect(self) -> None:
        self.create(_make_banded_png)
        # A rect's edges sit on whole pixels, so its first row is already
        # fully covered; an ellipse's curved boundary is where the mask
        # carries partial coverage.
        self.edit(
            shapes=[
                {
                    "type": "ellipse",
                    "x": 4,
                    "y": 1,
                    "width": 24,
                    "height": 16,
                    "fill": {"color": "#FFFF00", "opacity": 0.8, "blend": "multiply"},
                }
            ]
        )
        result, output = self.render()
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        full = _expected(WHITE, 0.8)
        with Image.open(output) as img:
            # Walk a row above the ellipse's center (still the white band) from
            # beyond the bounding box leftward: the first inked pixel is the
            # antialiased curved edge and must sit strictly between the
            # untouched source and the full effect, while a probe well
            # inside the ellipse holds the full effect exactly.
            edge_x = next(x for x in range(30, 3, -1) if img.getpixel((x, 7)) != WHITE)
            edge = img.getpixel((edge_x, 7))
            self.assertLess(edge[2], 255 - 10)
            self.assertGreater(edge[2], full[2] + 10)
            self.assertEqual(img.getpixel((30, 7)), WHITE)
            self.assertAlmostEqual(img.getpixel((16, 7))[2], full[2], delta=1)


class TestBlendSchema(SpotlightFixture):
    def test_report_mirrors_blend_only_when_the_recipe_gave_it(self) -> None:
        self.create(_make_banded_png)
        self.edit(shapes=[_highlighter(blend="multiply")])
        result, output = self.render()
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        entry = _read_json(output.with_suffix(".report.json"))["shapes"][0]
        self.assertEqual(entry["fill"], {"color": "#FFFF00", "opacity": 0.5, "blend": "multiply"})
        # An explicit normal blend mirrors too; an absent one stays absent.
        self.edit(shapes=[_highlighter(blend="normal")])
        result, output = self.render("normal.png")
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        entry = _read_json(output.with_suffix(".report.json"))["shapes"][0]
        self.assertEqual(entry["fill"], {"color": "#FFFF00", "opacity": 0.5, "blend": "normal"})
        self.edit(shapes=[_highlighter()])
        result, output = self.render("absent.png")
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        entry = _read_json(output.with_suffix(".report.json"))["shapes"][0]
        self.assertEqual(entry["fill"], {"color": "#FFFF00", "opacity": 0.5})

    def test_explicit_normal_blend_keeps_todays_bytes(self) -> None:
        self.create(_make_banded_png)
        self.edit(shapes=[_highlighter()])
        result, plain = self.render("plain.png")
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        self.edit(shapes=[_highlighter(blend="normal")])
        result, normal = self.render("normal.png")
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        self.assertEqual(plain.read_bytes(), normal.read_bytes())

    def test_unknown_blend_rejects(self) -> None:
        self.create(_make_banded_png)
        for index, blend in enumerate(("screen", "multiply ", 5, None, True)):
            with self.subTest(blend=blend):
                self.edit(shapes=[_highlighter(blend=blend)])
                result, output = self.render(f"bad-{index}.png")
                self.assert_rejected(result, output, 'blend must be "normal" or "multiply"')


if __name__ == "__main__":
    unittest.main()
