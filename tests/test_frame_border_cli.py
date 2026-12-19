"""CLI subprocess tests for the frame border ring.

frame.border draws a solid ring of the given width just outside the window
shape - the pane, or the bar plus the pane with chrome - following the
frame's corner radius (outer radius is the radius plus the width),
antialiased like the pane's own corners, above the shadow and below the
pane. The shadow follows the bordered outer shape, and each side's padding
must give the ring room.
"""

from __future__ import annotations

import unittest

from PIL import Image

from tests.test_chrome_cli import BAR_LIGHT, ChromeFixture, _chrome, _make_solid_png
from tests.test_cli_subprocess import _read_json

RED = (255, 0, 0)
BLUE = (18, 52, 86)
WHITE = (255, 255, 255)
SOURCE = (100, 150, 200)
PADDING = {"top": 20, "right": 10, "bottom": 10, "left": 10}


def _border(**overrides) -> dict:
    value = {"color": "#123456", "width": 4}
    value.update(overrides)
    return value


def _frame(**overrides) -> dict:
    value = {"corner_radius": 0, "border": _border()}
    value.update(overrides)
    return value


class BorderFixture(ChromeFixture):
    def make_border_project(self, width=60, height=40, **frame_overrides) -> None:
        self.create(lambda p: _make_solid_png(p, width=width, height=height))
        self.edit(padding=dict(PADDING), frame=_frame(**frame_overrides))


class TestFrameBorderSchema(BorderFixture):
    def test_border_renders_and_report_mirrors_it(self) -> None:
        self.make_border_project()
        result, output = self.render()
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        report = _read_json(output.with_suffix(".report.json"))
        self.assertEqual(
            report["frame"],
            {
                "corner_radius": 0,
                "border": {"color": "#123456", "width": 4},
            },
        )

    def test_malformed_border_rejected_with_specific_diagnostics(self) -> None:
        cases: list[tuple[object, str]] = [
            (None, "frame.border must be a JSON object"),
            (5, "frame.border must be a JSON object"),
            ([], "frame.border must be a JSON object"),
            ({}, "frame.border.color"),
            ({"color": "#123456"}, "frame.border.width"),
            ({"width": 4}, "frame.border.color"),
            (
                {"color": "#123456", "width": 0},
                "frame.border.width must be an integer from 1 through 64",
            ),
            (
                {"color": "#123456", "width": 65},
                "frame.border.width must be an integer from 1 through 64",
            ),
            ({"color": "#123456", "width": 4.5}, "frame.border.width must be an integer"),
            ({"color": "#123456", "width": True}, "frame.border.width must be an integer"),
            (
                {"color": "blue", "width": 4},
                "frame.border.color must be a six-digit #RRGGBB string",
            ),
            ({"color": "#123456", "width": 4, "extra": 1}, "frame.border has unknown fields"),
        ]
        self.create(_make_solid_png)
        for index, (border, word) in enumerate(cases):
            with self.subTest(index=index):
                self.edit(padding=dict(PADDING), frame={"corner_radius": 0, "border": border})
                result, output = self.render(f"bad-{index}.png")
                self.assert_rejected(result, output, word)

    def test_each_side_padding_must_fit_the_ring(self) -> None:
        self.create(_make_solid_png)
        for side, padding in (
            ("left", {"top": 20, "right": 10, "bottom": 10, "left": 3}),
            ("right", {"top": 20, "right": 3, "bottom": 10, "left": 10}),
            ("bottom", {"top": 20, "right": 10, "bottom": 3, "left": 10}),
        ):
            with self.subTest(side=side):
                self.edit(padding=padding, frame=_frame())
                result, output = self.render(f"side-{side}.png")
                self.assert_rejected(
                    result, output, f"frame.border.width requires padding.{side} of at least 4"
                )
        # Uniform integer padding below the width rejects too.
        self.edit(padding=3, frame=_frame())
        result, output = self.render("uniform.png")
        self.assert_rejected(result, output, "frame.border.width requires padding")

    def test_top_padding_needs_the_chrome_height_plus_the_width(self) -> None:
        self.create(_make_solid_png)
        # Chrome height 24 needs 24; the ring adds its own 4 on top.
        self.edit(
            padding={"top": 27, "right": 10, "bottom": 10, "left": 10},
            frame=_frame(chrome=_chrome(height=24)),
        )
        result, output = self.render()
        self.assert_rejected(
            result, output, "frame.border.width requires padding.top of at least 28"
        )
        self.edit(padding={"top": 28, "right": 10, "bottom": 10, "left": 10})
        result, output = self.render("fits.png")
        self.assertEqual(result.returncode, 0, msg=result.stderr)

    def test_border_check_uses_the_aspect_grown_padding(self) -> None:
        self.create(_make_solid_png)
        # Authored left padding 2 is too small for the ring, but the aspect
        # growth adds its columns on the sides, and the ring fits the grown
        # canvas the render actually paints.
        self.edit(
            padding={"top": 20, "right": 2, "bottom": 10, "left": 2},
            aspect={"width": 4, "height": 1},
            frame=_frame(),
        )
        result, output = self.render()
        self.assertEqual(result.returncode, 0, msg=result.stderr)


class TestFrameBorderPixels(BorderFixture):
    def test_square_frame_ring_at_computed_positions(self) -> None:
        self.make_border_project(width=60, height=40, border=_border(color="#FF0000", width=3))
        result, output = self.render()
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        with Image.open(output) as img:
            # Pane occupies (10, 20)-(70, 60); the ring spans the 3 px band
            # around it: x in [7, 10) left, [70, 73) right, y in [17, 20)
            # top and [60, 63) bottom.
            self.assertEqual(img.getpixel((8, 40)), RED)  # left band
            self.assertEqual(img.getpixel((71, 40)), RED)  # right band
            self.assertEqual(img.getpixel((40, 18)), RED)  # top band
            self.assertEqual(img.getpixel((40, 61)), RED)  # bottom band
            # Inside the band the pane shows the source; outside it the
            # white background does.
            self.assertEqual(img.getpixel((10, 40)), SOURCE)
            self.assertEqual(img.getpixel((40, 20)), SOURCE)
            self.assertEqual(img.getpixel((6, 40)), WHITE)
            self.assertEqual(img.getpixel((73, 40)), WHITE)
            self.assertEqual(img.getpixel((40, 15)), WHITE)
            self.assertEqual(img.getpixel((40, 64)), WHITE)

    def test_rounded_frame_ring_follows_the_outer_radius(self) -> None:
        self.make_border_project(
            width=60, height=40, corner_radius=8, border=_border(color="#FF0000", width=3)
        )
        result, output = self.render()
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        with Image.open(output) as img:
            # Inner corner arc centre (18, 28), radius 8; outer radius 11.
            self.assertEqual(img.getpixel((8, 40)), RED)  # straight band
            # The square-corner pixel of the outer bounding box lies outside
            # the outer arc, so the background shows there.
            self.assertEqual(img.getpixel((7, 19)), WHITE)
            # A pixel on the corner diagonal at distance ~9.9 from the arc
            # centre (between radius 8 and 11) is inside the ring band.
            pixel = img.getpixel((11, 21))
            for channel, value in zip(pixel, RED, strict=True):
                self.assertAlmostEqual(channel, value, delta=80)
            # Inside the inner arc the pane's rounded corner shows source.
            self.assertEqual(img.getpixel((12, 30)), SOURCE)

    def test_ring_surrounds_the_bar_plus_pane_with_chrome(self) -> None:
        self.create(lambda p: _make_solid_png(p, width=60, height=40))
        self.edit(
            padding=dict(PADDING),
            frame=_frame(chrome={"style": "browser", "theme": "light", "height": 16}),
        )
        result, output = self.render()
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        with Image.open(output) as img:
            # The window is the bar plus the pane: the bar occupies y in
            # [4, 20), so the ring holds y in [0, 4) above it, y in [60, 64)
            # below the pane, and x in [6, 10) beside both.
            pixel = img.getpixel((40, 2))
            for channel, value in zip(pixel, BLUE, strict=True):
                self.assertAlmostEqual(channel, value, delta=8)
            self.assertEqual(img.getpixel((40, 13)), BAR_LIGHT)
            self.assertEqual(img.getpixel((40, 61)), BLUE)  # below the pane
            pixel = img.getpixel((8, 40))  # left of the pane
            for channel, value in zip(pixel, BLUE, strict=True):
                self.assertAlmostEqual(channel, value, delta=8)
            self.assertEqual(img.getpixel((5, 40)), WHITE)  # outside the ring

    def test_shadow_follows_the_bordered_outer_shape(self) -> None:
        shadow = {
            "offset_x": 0,
            "offset_y": -6,
            "blur": 0,
            "color": "#FF0000",
            "opacity": 1,
        }
        self.create(_make_solid_png)
        # Without a border the shifted shadow starts 6 rows above the pane.
        self.edit(
            padding=dict(PADDING),
            frame={"corner_radius": 0, "shadow": shadow},
        )
        result, plain = self.render("plain.png")
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        with Image.open(plain) as img:
            self.assertEqual(img.getpixel((40, 13)), WHITE)
            self.assertEqual(img.getpixel((40, 14)), RED)
        # With the ring the shadow follows the outer shape: it starts 6 rows
        # above the ring's outer top edge (y 10 - 4 - 6 = 0), and beside the
        # pane the shadowed band widens by the ring.
        self.edit(frame={"corner_radius": 0, "shadow": shadow, "border": _border()})
        result, bordered = self.render("bordered.png")
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        with Image.open(bordered) as img:
            # The shadow now starts 6 rows above the ring's outer top edge
            # (y 16 - 6 = 10), and the ring still covers its own band over
            # the shadow beneath it.
            self.assertEqual(img.getpixel((40, 9)), WHITE)
            self.assertEqual(img.getpixel((40, 10)), RED)
            pixel = img.getpixel((7, 40))  # the ring still covers its band
            for channel, value in zip(pixel, BLUE, strict=True):
                self.assertAlmostEqual(channel, value, delta=8)

    def test_border_render_is_deterministic(self) -> None:
        self.make_border_project(corner_radius=10)
        result, first = self.render("b1.png")
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        result, second = self.render("b2.png")
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        self.assertEqual(first.read_bytes(), second.read_bytes())


if __name__ == "__main__":
    unittest.main()
