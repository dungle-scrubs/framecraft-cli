"""CLI subprocess tests for the optional shape-overlay array.

Rectangles and ellipses with optional fill, centred stroke and pane or
canvas layer. Oracles respect the shared antialiasing convention (4x
supersampled masks downsampled with LANCZOS): the first and last row or
column of a shape blends to about 89 percent, one pixel outside carries a
slight bleed, and probes two or more pixels away from every edge are
exact.
"""

from __future__ import annotations

import unittest

from PIL import Image

from tests.test_cli_subprocess import _read_json
from tests.test_spotlight_cli import SpotlightFixture

ACCENT = (228, 87, 46)
WHITE = (255, 255, 255)


def _assert_pixel(test: unittest.TestCase, pixel, expected, delta: float = 2.5) -> None:
    """Compare one pixel allowing the LANCZOS ripple of the shared masks.

    Supersampled masks downsampled with LANCZOS carry a one-unit ripple
    inside large fills and a one-unit bleed just outside edges, so exact
    equality only holds for probes far from every ink boundary.
    """
    for channel, value in zip(pixel, expected, strict=True):
        test.assertAlmostEqual(channel, value, delta=delta)


def _make_solid_png(path, width=40, height=30, color=(240, 240, 240)):
    Image.new("RGB", (width, height), color).save(path, "PNG")


def _shape(**overrides) -> dict:
    value = {
        "type": "rect",
        "x": 4,
        "y": 4,
        "width": 12,
        "height": 8,
        "fill": {"color": "#E4572E", "opacity": 1},
    }
    value.update(overrides)
    return value


class ShapeFixture(SpotlightFixture):
    pass


class TestShapeSchema(ShapeFixture):
    def test_valid_shape_renders_and_report_mirrors_resolved_fields(self) -> None:
        self.create(_make_solid_png)
        shape = _shape(
            corner_radius=3,
            fill={"color": "#e4572e", "opacity": 0.5},
            stroke={"color": "#1e1a16", "width": 4},
        )
        self.edit(shapes=[shape])
        result, output = self.render()
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        report = _read_json(output.with_suffix(".report.json"))
        expected = dict(shape)
        expected["fill"] = {"color": "#E4572E", "opacity": 0.5}
        expected["stroke"] = {"color": "#1E1A16", "width": 4}
        self.assertEqual(report["shapes"], [expected])

    def test_omitted_optionals_stay_absent_from_report(self) -> None:
        self.create(_make_solid_png)
        self.edit(shapes=[_shape()])
        result, output = self.render()
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        entry = _read_json(output.with_suffix(".report.json"))["shapes"][0]
        self.assertEqual(list(entry), ["type", "x", "y", "width", "height", "fill"])

    def test_stroke_only_shape_accepted(self) -> None:
        self.create(_make_solid_png)
        shape = _shape()
        del shape["fill"]
        shape["stroke"] = {"color": "#1E1A16", "width": 2}
        self.edit(shapes=[shape])
        result, _ = self.render()
        self.assertEqual(result.returncode, 0, msg=result.stderr)

    def test_ellipse_accepted(self) -> None:
        self.create(_make_solid_png)
        self.edit(shapes=[_shape(type="ellipse")])
        result, _ = self.render()
        self.assertEqual(result.returncode, 0, msg=result.stderr)

    def test_absent_shapes_report_has_no_key(self) -> None:
        self.create(_make_solid_png)
        result, output = self.render()
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        self.assertNotIn("shapes", _read_json(output.with_suffix(".report.json")))

    def test_malformed_shapes_rejected_with_specific_diagnostics(self) -> None:
        self.create(_make_solid_png)
        cases: list[tuple[object, str]] = [
            (None, "shapes must be a nonempty array"),
            ([], "shapes must be a nonempty array"),
            ("x", "shapes must be a nonempty array"),
            (5, "shapes must be a nonempty array"),
            ([None], "shapes[0] must be a JSON object"),
            ([{}], 'shapes[0].type must be "rect", "ellipse" or "line"'),
            ([_shape(extra=1)], "shapes[0] has unknown fields"),
            ([_shape(type="circle")], 'shapes[0].type must be "rect", "ellipse" or "line"'),
            ([_shape(type=5)], 'shapes[0].type must be "rect", "ellipse" or "line"'),
            ([_shape(x=1.5)], "shapes[0].x must be an integer"),
            ([_shape(x=True)], "shapes[0].x must be an integer"),
            ([_shape(y="4")], "shapes[0].y must be an integer"),
            ([{"type": "rect"}], "shapes[0].x must be an integer"),
            ([_shape(width=0)], "shapes[0].width"),
            ([_shape(height=0)], "shapes[0].height"),
            ([_shape(width=-3)], "shapes[0].width"),
            (
                [_shape(corner_radius=5)],  # half of min(12, 8) is 4
                "shapes[0].corner_radius must be an integer from 0 through 4",
            ),
            ([_shape(corner_radius=-1)], "shapes[0].corner_radius"),
            ([_shape(corner_radius=True)], "shapes[0].corner_radius"),
            ([_shape(type="ellipse", corner_radius=2)], "corner_radius is only valid for a rect"),
            ([{"type": "rect", "x": 0, "y": 0, "width": 4, "height": 4}], "at least one"),
            ([_shape(fill={"color": "#E4572E"})], "shapes[0].fill.opacity"),
            ([_shape(fill={"color": "#E4572E", "opacity": 1.5})], "between 0 and 1"),
            ([_shape(fill={"color": "#E4572E", "opacity": True})], "shapes[0].fill.opacity"),
            ([_shape(fill={"color": "red", "opacity": 0.5})], "shapes[0].fill.color"),
            (
                [_shape(fill={"color": "#E4572E", "opacity": 0.5, "extra": 1})],
                "shapes[0].fill has unknown fields",
            ),
            ([_shape(fill=None)], "shapes[0].fill must be a JSON object"),
            ([_shape(stroke={"color": "#1E1A16", "width": 0})], "shapes[0].stroke.width"),
            ([_shape(stroke={"color": "#1E1A16", "width": 41})], "shapes[0].stroke.width"),
            ([_shape(stroke={"color": "#1E1A16", "width": 2.5})], "shapes[0].stroke.width"),
            ([_shape(stroke={"width": 2})], "shapes[0].stroke.color"),
            ([_shape(layer="both")], 'shapes[0].layer must be "pane" or "canvas"'),
            ([_shape(layer=5)], 'shapes[0].layer must be "pane" or "canvas"'),
        ]
        for index, (shapes, word) in enumerate(cases):
            with self.subTest(index=index):
                self.edit(shapes=shapes)
                result, output = self.render(f"bad-{index}.png")
                self.assert_rejected(result, output, word)

    def test_shape_must_overlap_its_window(self) -> None:
        self.create(_make_solid_png)
        # Pane-layer: fully right of the 40x30 crop.
        self.edit(shapes=[_shape(x=40, y=0)])
        result, output = self.render("outside-crop.png")
        self.assert_rejected(result, output, "shapes[0] must overlap the crop")
        # Overlapping only an edge is not positive-area overlap.
        self.edit(shapes=[_shape(x=40, y=0, width=4, height=4)])
        result, output = self.render("touching-crop.png")
        self.assert_rejected(result, output, "must overlap the crop")
        # A pane shape extending outside the source but over the crop is
        # fine: shapes use the extended canvas space, clipped when pasted.
        self.edit(shapes=[_shape(x=-20, y=-20, width=40, height=40)])
        result, _ = self.render("overhanging.png")
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        # Canvas-layer without padding: the canvas equals the crop, so the
        # same rejection fires with the canvas wording.
        self.edit(shapes=[_shape(x=40, y=0, layer="canvas")])
        result, output = self.render("outside-canvas.png")
        self.assert_rejected(result, output, "shapes[0] must overlap the canvas")
        # With padding, a shape in the margin overlaps the canvas layer.
        self.edit(padding=4, shapes=[_shape(x=38, y=-4, layer="canvas")])
        result, _ = self.render("in-margin.png")
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        # But a pane-layer shape wholly in the margin misses the crop.
        self.edit(shapes=[_shape(x=38, y=-8, height=4)])
        result, output = self.render("misses-crop.png")
        self.assert_rejected(result, output, "shapes[0] must overlap the crop")


class TestShapePixels(ShapeFixture):
    def test_rect_fill_lands_inside_and_blends_at_opacity(self) -> None:
        self.create(lambda p: _make_solid_png(p, color=WHITE))
        self.edit(shapes=[_shape(fill={"color": "#E4572E", "opacity": 0.5})])
        result, output = self.render()
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        # alpha = int(0.5 * 255 + 0.5) = 128; one masked paste of the accent
        # onto the white pane at exactly that alpha, exact two pixels in
        # along one axis (rounding may differ by one from a float mirror).
        expected = tuple(255 + (c - 255) * 128 / 255 for c in ACCENT)
        with Image.open(output) as img:
            for probe in ((6, 6), (14, 10)):
                for channel, value in zip(img.getpixel(probe), expected, strict=True):
                    self.assertAlmostEqual(channel, value, delta=1.5)
            # Two pixels outside the shape stays the untouched pane.
            self.assertEqual(img.getpixel((1, 1)), WHITE)
            self.assertEqual(img.getpixel((18, 8)), WHITE)

    def test_full_opacity_fill_covers_the_interior_exactly(self) -> None:
        self.create(lambda p: _make_solid_png(p, color=WHITE))
        self.edit(shapes=[_shape(fill={"color": "#123456", "opacity": 1})])
        result, output = self.render()
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        with Image.open(output) as img:
            # Shape spans x 4..15, y 4..11; probe three pixels inside every
            # edge so the antialiased boundary cannot reach the probe.
            _assert_pixel(self, img.getpixel((7, 7)), (18, 52, 86))
            _assert_pixel(self, img.getpixel((13, 9)), (18, 52, 86))
            # Edges sit on whole pixels, so the first shape column is fully
            # covered: BOX downsampling of the 4x mask leaves no fringe.
            _assert_pixel(self, img.getpixel((4, 7)), (18, 52, 86))
            self.assertEqual(img.getpixel((3, 7)), WHITE)
            # Two pixels outside every edge stays background.
            self.assertEqual(img.getpixel((1, 4)), WHITE)
            self.assertEqual(img.getpixel((18, 4)), WHITE)

    def test_zero_opacity_fill_paints_nothing(self) -> None:
        self.create(lambda p: _make_solid_png(p, color=WHITE))
        self.edit(shapes=[_shape(fill={"color": "#123456", "opacity": 0})])
        result, output = self.render()
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        with Image.open(output) as img:
            self.assertEqual(img.getpixel((6, 6)), WHITE)

    def test_stroke_band_centres_on_the_edge(self) -> None:
        self.create(lambda p: _make_solid_png(p, color=WHITE))
        shape = _shape()
        del shape["fill"]
        shape["stroke"] = {"color": "#1E1A16", "width": 4}
        self.edit(shapes=[shape])
        result, output = self.render()
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        ink = (30, 26, 22)
        with Image.open(output) as img:
            # The rect edge sits at x=4; a centred width-4 stroke covers
            # columns 2..5, so the band's middle columns are exact and the
            # interior of the shape is hollow.
            _assert_pixel(self, img.getpixel((3, 7)), ink)
            _assert_pixel(self, img.getpixel((4, 7)), ink)
            _assert_pixel(self, img.getpixel((9, 7)), WHITE, delta=2)
            # The band's outer column sits on a whole pixel, so it is exact.
            _assert_pixel(self, img.getpixel((2, 7)), ink)
            self.assertEqual(img.getpixel((1, 7)), WHITE)
            # Two pixels beyond the band stays clean.
            _assert_pixel(self, img.getpixel((0, 7)), WHITE, delta=2)

    def test_ellipse_fill_covers_centre_not_corners(self) -> None:
        self.create(lambda p: _make_solid_png(p, color=WHITE))
        self.edit(shapes=[_shape(type="ellipse")])
        result, output = self.render()
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        with Image.open(output) as img:
            _assert_pixel(self, img.getpixel((9, 7)), ACCENT)
            # The ellipse's bounding-box corners stay clean background.
            for corner in ((4, 4), (15, 11)):
                pixel = img.getpixel(corner)
                self.assertGreater(pixel[0], 245)
                self.assertGreater(pixel[1], 245)

    def test_pane_layer_shape_clipped_to_the_pane(self) -> None:
        self.create(_make_solid_png)
        self.edit(
            padding=4,
            background="#112233",
            shapes=[_shape(x=-2, y=-2, width=20, height=20)],
        )
        result, output = self.render()
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        with Image.open(output) as img:
            # The pane is the inner 40x30 at offset (4, 4); a pane-layer
            # shape never paints into the padding even where it extends there.
            _assert_pixel(self, img.getpixel((6, 6)), ACCENT)
            _assert_pixel(self, img.getpixel((3, 4)), (17, 34, 51), delta=2)
            self.assertEqual(img.getpixel((2, 2)), (17, 34, 51))

    def test_pane_layer_shape_respects_rounded_corners(self) -> None:
        self.create(_make_solid_png)
        self.edit(
            padding=4,
            frame={
                "corner_radius": 8,
                "shadow": {
                    "offset_x": 0,
                    "offset_y": 4,
                    "blur": 0,
                    "color": "#000000",
                    "opacity": 0.0,
                },
            },
            shapes=[_shape(x=-4, y=-4, width=48, height=38)],
        )
        result, output = self.render()
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        with Image.open(output) as img:
            # The shape covers the whole pane box, but the pane's rounded
            # top-left corner keeps the white background.
            self.assertEqual(img.getpixel((4, 4)), WHITE)
            # Well inside the pane the shape fills exactly.
            _assert_pixel(self, img.getpixel((12, 12)), ACCENT)

    def test_canvas_layer_shape_paints_in_the_padding(self) -> None:
        self.create(_make_solid_png)
        self.edit(
            padding=4,
            background="#112233",
            shapes=[_shape(x=-4, y=-4, width=20, height=20, layer="canvas")],
        )
        result, output = self.render()
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        with Image.open(output) as img:
            # Source x=-4 maps to output column 0; the shape spans the
            # output range [0, 20) including the padding margin.
            _assert_pixel(self, img.getpixel((2, 2)), ACCENT)
            _assert_pixel(self, img.getpixel((15, 15)), ACCENT)
            # In the padding beyond the shape the background is untouched.
            self.assertEqual(img.getpixel((23, 0)), (17, 34, 51))
            # Inside the pane beyond the shape the source pixel shows.
            _assert_pixel(self, img.getpixel((22, 22)), (240, 240, 240), delta=2)

    def test_shapes_paint_in_array_order_fill_before_stroke(self) -> None:
        self.create(lambda p: _make_solid_png(p, color=WHITE))
        earlier = _shape(fill={"color": "#FF0000", "opacity": 1})
        later = _shape(x=10, y=6, width=12, height=8, fill={"color": "#0000FF", "opacity": 1})
        self.edit(shapes=[earlier, later])
        result, output = self.render()
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        with Image.open(output) as img:
            # The overlap region shows the later shape.
            _assert_pixel(self, img.getpixel((13, 9)), (0, 0, 255))
            # The earlier shape still shows clear of the later one.
            _assert_pixel(self, img.getpixel((7, 7)), (255, 0, 0))
        # A stroke on the same shape paints over its own fill.
        self.edit(
            shapes=[
                {
                    "type": "rect",
                    "x": 4,
                    "y": 4,
                    "width": 12,
                    "height": 8,
                    "fill": {"color": "#FF0000", "opacity": 1},
                    "stroke": {"color": "#00FF00", "width": 4},
                }
            ]
        )
        result, output = self.render("strokes.png")
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        with Image.open(output) as img:
            _assert_pixel(self, img.getpixel((3, 7)), (0, 255, 0))
            _assert_pixel(self, img.getpixel((9, 7)), (255, 0, 0))

    def test_shapes_paint_above_spotlight_and_below_arrows(self) -> None:
        self.create(_make_solid_png)
        self.edit(
            padding=2,
            spotlight={"opacity": 0.5, "regions": [{"x": 0, "y": 0, "width": 10, "height": 10}]},
            shapes=[_shape(fill={"color": "#E4572E", "opacity": 0.5})],
            arrows=[{"tail": {"x": 6, "y": 8}, "tip": {"x": 8, "y": 8}}],
        )
        result, output = self.render()
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        dimmed = 120  # 240 dimmed by half-up alpha 128 toward black
        with Image.open(output) as img:
            # Source (10, 10) is outside the clear region, so the pane is
            # dimmed first and the half-opacity shape blends over that.
            for channel, value in zip(img.getpixel((12, 12)), ACCENT, strict=True):
                blended = dimmed + (value - dimmed) * 128 / 255
                self.assertAlmostEqual(channel, blended, delta=1.5)
            # The arrow's black core paints above the shape: the darkest
            # pixel near the tip is far darker than any shape color there.
            darkest = min(sum(img.getpixel((x, y))) for x in range(8, 13) for y in range(8, 13))
            self.assertLess(darkest, 400)

    def test_crop_revision_translates_the_window_not_the_geometry(self) -> None:
        self.create(_make_solid_png)
        self.edit(
            crop={"x": 4, "y": 4, "width": 32, "height": 22},
            shapes=[_shape(x=8, y=8, width=12, height=8)],
        )
        result, output = self.render()
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        with Image.open(output) as img:
            # Source (8, 8) lands at output (4, 4) after the crop shift.
            _assert_pixel(self, img.getpixel((7, 7)), ACCENT)
            _assert_pixel(self, img.getpixel((2, 2)), (240, 240, 240), delta=2)

    def test_shape_render_is_deterministic(self) -> None:
        self.create(_make_solid_png)
        outlined = _shape()
        del outlined["fill"]
        outlined["stroke"] = {"color": "#1E1A16", "width": 3}
        self.edit(shapes=[_shape(corner_radius=2), _shape(type="ellipse", x=20, y=16), outlined])
        result, first = self.render("s1.png")
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        result, second = self.render("s2.png")
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        self.assertEqual(first.read_bytes(), second.read_bytes())


if __name__ == "__main__":
    unittest.main()
