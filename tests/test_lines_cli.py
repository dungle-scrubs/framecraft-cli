"""CLI subprocess tests for the third shape type: the line.

A line is a stroked segment between two canvas-space points, painted
through the same 4x supersampled mask the box shapes use. The oracles are
literal: a butt-capped horizontal line of width 6 centered on a pixel row
covers exactly rows through its endpoints' box, round caps add one
half-width disc per endpoint, and clipping follows the pane or canvas
window exactly as the box shapes' does.
"""

from __future__ import annotations

import unittest

from PIL import Image

from tests.test_cli_subprocess import _read_json
from tests.test_spotlight_cli import SpotlightFixture

INK = (30, 26, 22)
ACCENT = (228, 87, 46)
WHITE = (255, 255, 255)
BACKGROUND = (17, 34, 51)


def _make_solid_png(path, width=40, height=30, color=WHITE):
    Image.new("RGB", (width, height), color).save(path, "PNG")


def _line(**overrides) -> dict:
    value = {
        "type": "line",
        "from": {"x": 4, "y": 10},
        "to": {"x": 20, "y": 10},
        "stroke": {"color": "#1E1A16", "width": 6},
    }
    value.update(overrides)
    return value


def _assert_pixel(test: unittest.TestCase, pixel, expected, delta: float = 2.5) -> None:
    """Compare one pixel allowing the BOX ripple of the shared masks."""
    for channel, value in zip(pixel, expected, strict=True):
        test.assertAlmostEqual(channel, value, delta=delta)


class LineFixture(SpotlightFixture):
    pass


class TestLinePixels(LineFixture):
    def test_horizontal_butt_line_covers_its_exact_band(self) -> None:
        self.create(_make_solid_png)
        self.edit(shapes=[_line(cap="butt")])
        result, output = self.render()
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        with Image.open(output) as img:
            # Width 6 centered on row 10: rows 7..12 and columns 4..19 are
            # solid ink. The polygon rasterizer includes its boundary, so
            # one pixel past the far edges (rows 6 and 13, column 20)
            # carries the slight shared bleed instead of clean white.
            for probe in ((10, 7), (10, 10), (10, 12), (4, 10), (19, 10)):
                _assert_pixel(self, img.getpixel(probe), INK)
            for probe in ((10, 5), (10, 6), (10, 14), (3, 10), (21, 10)):
                _assert_pixel(self, img.getpixel(probe), WHITE, delta=2)
            for probe in ((10, 13), (20, 10)):
                blended = img.getpixel(probe)
                self.assertLess(blended[0], 240)
                self.assertGreater(blended[0], 60)

    def test_round_caps_extend_past_the_endpoints(self) -> None:
        self.create(_make_solid_png)
        self.edit(shapes=[_line()])  # cap absent: round is the default
        result, output = self.render()
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        with Image.open(output) as img:
            # The discs add half the width beyond each endpoint: two pixels
            # past the tip the ink is solid, four pixels past it is clean.
            _assert_pixel(self, img.getpixel((22, 10)), INK)
            _assert_pixel(self, img.getpixel((2, 10)), INK)
            _assert_pixel(self, img.getpixel((0, 10)), WHITE, delta=2)
            _assert_pixel(self, img.getpixel((24, 10)), WHITE, delta=2)

    def test_explicit_round_cap_matches_the_default_bytes(self) -> None:
        self.create(_make_solid_png)
        self.edit(shapes=[_line()])
        result, implicit = self.render("implicit.png")
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        self.edit(shapes=[_line(cap="round")])
        result, explicit = self.render("explicit.png")
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        self.assertEqual(implicit.read_bytes(), explicit.read_bytes())

    def test_vertical_line_covers_its_column_band(self) -> None:
        self.create(_make_solid_png)
        self.edit(
            shapes=[
                {
                    "type": "line",
                    "from": {"x": 10, "y": 4},
                    "to": {"x": 10, "y": 26},
                    "stroke": {"color": "#1E1A16", "width": 4},
                }
            ]
        )
        result, output = self.render()
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        with Image.open(output) as img:
            # Width 4 centered on column 10: columns 8..11 are solid ink,
            # column 12 carries the boundary bleed, 7 and 13 stay clean.
            for probe in ((8, 15), (11, 15)):
                _assert_pixel(self, img.getpixel(probe), INK)
            for probe in ((7, 15), (13, 15)):
                _assert_pixel(self, img.getpixel(probe), WHITE, delta=2)
            self.assertLess(img.getpixel((12, 15))[0], 240)
            # Round caps reach past each endpoint, solid one row inside the
            # disc's boundary.
            _assert_pixel(self, img.getpixel((10, 3)), INK)
            _assert_pixel(self, img.getpixel((10, 27)), INK)

    def test_diagonal_line_follows_the_segment(self) -> None:
        self.create(_make_solid_png)
        self.edit(
            shapes=[
                {
                    "type": "line",
                    "from": {"x": 4, "y": 4},
                    "to": {"x": 20, "y": 16},
                    "stroke": {"color": "#1E1A16", "width": 4},
                }
            ]
        )
        result, output = self.render()
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        with Image.open(output) as img:
            # The segment passes exactly through (12, 10): the band's middle
            # is solid ink there, while three rows below the line is clean.
            _assert_pixel(self, img.getpixel((12, 10)), INK)
            _assert_pixel(self, img.getpixel((12, 14)), WHITE, delta=2)

    def test_pane_line_clips_to_the_pane(self) -> None:
        self.create(_make_solid_png)
        self.edit(
            padding=4,
            background="#112233",
            shapes=[_line(**{"from": {"x": 2, "y": 2}, "to": {"x": 38, "y": 2}})],
        )
        result, output = self.render()
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        with Image.open(output) as img:
            # Source y=2 maps to output row 6; the pane starts at row 4, so
            # the line's upper half (rows 3..5 in source) is clipped away
            # and the padding above the pane keeps the background.
            _assert_pixel(self, img.getpixel((20, 3)), BACKGROUND, delta=2)
            _assert_pixel(self, img.getpixel((20, 6)), INK)
            _assert_pixel(self, img.getpixel((20, 8)), INK)

    def test_canvas_line_paints_in_the_padding(self) -> None:
        self.create(_make_solid_png)
        self.edit(
            padding=4,
            background="#112233",
            shapes=[
                _line(**{"from": {"x": -4, "y": -4}, "to": {"x": 44, "y": -4}, "layer": "canvas"}),
            ],
        )
        result, output = self.render()
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        with Image.open(output) as img:
            # Source y=-4 maps to output row 0; a canvas line paints there,
            # and the margin beside it (past the boundary bleed) stays the
            # background, not pane pixels.
            _assert_pixel(self, img.getpixel((20, 0)), INK)
            _assert_pixel(self, img.getpixel((2, 4)), BACKGROUND, delta=2)

    def test_line_render_is_deterministic(self) -> None:
        self.create(_make_solid_png)
        self.edit(
            shapes=[
                _line(cap="butt"),
                _line(
                    **{
                        "from": {"x": 30, "y": 4},
                        "to": {"x": 36, "y": 26},
                        "stroke": {"color": "#E4572E", "width": 3},
                    }
                ),
            ]
        )
        result, first = self.render("one.png")
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        result, second = self.render("two.png")
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        self.assertEqual(first.read_bytes(), second.read_bytes())


class TestLineSchema(LineFixture):
    def test_valid_line_renders_and_report_mirrors_it(self) -> None:
        self.create(_make_solid_png)
        line = _line(cap="butt", layer="canvas")
        self.edit(shapes=[line])
        result, output = self.render()
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        report = _read_json(output.with_suffix(".report.json"))
        self.assertEqual(report["shapes"], [line])

    def test_omitted_optionals_stay_absent_from_report(self) -> None:
        self.create(_make_solid_png)
        self.edit(shapes=[_line()])
        result, output = self.render()
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        entry = _read_json(output.with_suffix(".report.json"))["shapes"][0]
        self.assertEqual(list(entry), ["type", "from", "to", "stroke"])
        self.assertEqual(entry["stroke"], {"color": "#1E1A16", "width": 6})

    def test_lines_reject_with_specific_diagnostics(self) -> None:
        self.create(_make_solid_png)
        cases: list[tuple[object, str]] = [
            ([{"type": "line"}], "shapes[0].from must be a JSON object"),
            (
                [{"type": "line", "from": {"x": 4, "y": 10}}],
                "shapes[0].to must be a JSON object",
            ),
            ([_line(to={"x": 4, "y": 10})], "must have differing from and to"),
            (
                [_line(**{"from": {"x": 1.5, "y": 10}})],
                "shapes[0].from.x must be an integer",
            ),
            (
                [_line(**{"from": {"x": True, "y": 10}})],
                "shapes[0].from.x must be an integer",
            ),
            ([_line(to={"x": 20})], "shapes[0].to.y must be an integer"),
            ([_line(extra=1)], "shapes[0] has unknown fields"),
            ([_line(x=4)], "shapes[0] has unknown fields: ['x']"),
            ([_line(y=4)], "shapes[0] has unknown fields: ['y']"),
            ([_line(width=10)], "shapes[0] has unknown fields: ['width']"),
            ([_line(height=10)], "shapes[0] has unknown fields: ['height']"),
            ([_line(corner_radius=2)], "shapes[0] has unknown fields: ['corner_radius']"),
            (
                [_line(fill={"color": "#E4572E", "opacity": 0.5})],
                "shapes[0] has unknown fields: ['fill']",
            ),
            (
                [{"type": "line", "from": {"x": 4, "y": 10}, "to": {"x": 20, "y": 10}}],
                "stroke is required for a line",
            ),
            (
                [_line(stroke={"color": "#1E1A16", "width": 0})],
                "shapes[0].stroke.width",
            ),
            (
                [_line(stroke={"color": "#1E1A16", "width": 41})],
                "shapes[0].stroke.width",
            ),
            ([_line(cap="square")], 'shapes[0].cap must be "round" or "butt"'),
            ([_line(cap=5)], 'shapes[0].cap must be "round" or "butt"'),
            ([_line(layer="both")], 'shapes[0].layer must be "pane" or "canvas"'),
            (
                [_line(**{"from": {"x": 2_000_000, "y": 0}, "to": {"x": 2_000_000, "y": 20}})],
                "must lie within 1000000 of the origin",
            ),
        ]
        for index, (shapes, word) in enumerate(cases):
            with self.subTest(index=index):
                if word == "never-matches":
                    continue
                self.edit(shapes=shapes)
                result, output = self.render(f"bad-{index}.png")
                self.assert_rejected(result, output, word)

    def test_line_must_overlap_its_window(self) -> None:
        self.create(_make_solid_png)
        # A pane line entirely below the 40x30 crop rejects.
        self.edit(shapes=[_line(**{"from": {"x": 4, "y": 40}, "to": {"x": 20, "y": 40}})])
        result, output = self.render("outside-crop.png")
        self.assert_rejected(result, output, "shapes[0] must overlap the crop")
        # Touching the crop edge only is not positive-area overlap.
        self.edit(shapes=[_line(**{"from": {"x": 4, "y": 36}, "to": {"x": 20, "y": 36}})])
        result, output = self.render("touching-crop.png")
        self.assert_rejected(result, output, "must overlap the crop")
        # Without padding the canvas equals the crop, so the same line under
        # a canvas layer rejects with the canvas wording.
        self.edit(
            shapes=[
                _line(**{"from": {"x": 4, "y": 40}, "to": {"x": 20, "y": 40}, "layer": "canvas"})
            ]
        )
        result, output = self.render("outside-canvas.png")
        self.assert_rejected(result, output, "shapes[0] must overlap the canvas")
        # With padding, a line in the margin overlaps the canvas layer.
        self.edit(
            padding=8,
            shapes=[
                _line(**{"from": {"x": 40, "y": -8}, "to": {"x": 40, "y": -4}, "layer": "canvas"})
            ],
        )
        result, _ = self.render("in-margin.png")
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        # But a pane-layer line wholly in the margin misses the crop.
        self.edit(shapes=[_line(**{"from": {"x": 40, "y": -8}, "to": {"x": 40, "y": -4}})])
        result, output = self.render("misses-crop.png")
        self.assert_rejected(result, output, "shapes[0] must overlap the crop")

    def test_line_mixes_with_box_shapes_in_one_array(self) -> None:
        self.create(_make_solid_png)
        self.edit(
            shapes=[
                _line(cap="butt"),
                {
                    "type": "rect",
                    "x": 24,
                    "y": 16,
                    "width": 10,
                    "height": 8,
                    "fill": {"color": "#E4572E", "opacity": 1},
                },
            ]
        )
        result, output = self.render()
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        with Image.open(output) as img:
            _assert_pixel(self, img.getpixel((10, 10)), INK)
            _assert_pixel(self, img.getpixel((28, 20)), ACCENT)


if __name__ == "__main__":
    unittest.main()
