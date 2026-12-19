"""CLI subprocess tests for the optional pane frame: corners and shadow.

Oracles are hand-derived from the documented contract: the pane's corners
round at corner_radius with the background showing outside the rounding,
the shadow is the pane's rounded shape painted under the pane, dimming
stays inside the rounded pane, and pane arrows never paint over the exposed
corners. All assertions read rendered pixels through the real CLI.
"""

from __future__ import annotations

import unittest

from PIL import Image

from tests.test_cli_subprocess import _read_json
from tests.test_spotlight_cli import SpotlightFixture

WHITE = (255, 255, 255)
GR = (100, 150, 200)


def _make_solid_png(path, width=40, height=30, color=GR):
    Image.new("RGB", (width, height), color).save(path, "PNG")


class FrameFixture(SpotlightFixture):
    def edit_frame(self, **frame) -> None:
        self.edit(frame=frame)


class TestFrameSchema(FrameFixture):
    def test_frame_renders_and_report_mirrors_resolved_fields(self) -> None:
        self.create(_make_solid_png)
        frame = {
            "corner_radius": 6,
            "shadow": {
                "offset_x": 2,
                "offset_y": 3,
                "blur": 5.0,
                "color": "#102030",
                "opacity": 0.5,
            },
        }
        self.edit_frame(**frame)
        result, output = self.render()
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        report = _read_json(output.with_suffix(".report.json"))
        self.assertEqual(report["frame"], frame)

    def test_frame_without_shadow_reports_no_shadow_key(self) -> None:
        self.create(_make_solid_png)
        self.edit_frame(corner_radius=4)
        result, output = self.render()
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        self.assertEqual(
            _read_json(output.with_suffix(".report.json"))["frame"], {"corner_radius": 4}
        )

    def test_malformed_frames_rejected_with_specific_diagnostics(self) -> None:
        self.create(_make_solid_png)  # 40x30 crop; half smaller side is 15
        good_shadow = {
            "offset_x": 0,
            "offset_y": 0,
            "blur": 0.0,
            "color": "#000000",
            "opacity": 0.5,
        }
        cases: list[tuple[object, str]] = [
            (None, "frame must be a JSON object"),
            ("rounded", "frame must be a JSON object"),
            ({}, "frame.corner_radius"),
            ({"corner_radius": 4, "radius": 1}, "unknown fields"),
            ({"corner_radius": True}, "frame.corner_radius"),
            ({"corner_radius": 2.5}, "frame.corner_radius"),
            ({"corner_radius": -1}, "frame.corner_radius"),
            ({"corner_radius": 16}, "frame.corner_radius"),
            ({"corner_radius": 4, "shadow": None}, "frame.shadow must be a JSON object"),
            (
                {"corner_radius": 4, "shadow": {**good_shadow, "offset_x": 513}},
                "frame.shadow.offset_x must be an integer from -512 through 512",
            ),
            (
                {"corner_radius": 4, "shadow": {**good_shadow, "offset_y": -513}},
                "frame.shadow.offset_y must be an integer from -512 through 512",
            ),
            (
                {"corner_radius": 4, "shadow": {**good_shadow, "offset_x": 1.5}},
                "frame.shadow.offset_x",
            ),
            (
                {"corner_radius": 4, "shadow": {**good_shadow, "offset_y": True}},
                "frame.shadow.offset_y",
            ),
            (
                {"corner_radius": 4, "shadow": {**good_shadow, "blur": 128.5}},
                "frame.shadow.blur must be a finite number between 0 and 128",
            ),
            (
                {"corner_radius": 4, "shadow": {**good_shadow, "blur": -1}},
                "frame.shadow.blur must be a finite number between 0 and 128",
            ),
            (
                {
                    "corner_radius": 4,
                    "shadow": {k: v for k, v in good_shadow.items() if k != "color"},
                },
                "frame.shadow.color must be a six-digit",
            ),
            (
                {"corner_radius": 4, "shadow": {**good_shadow, "color": "#XYZ123"}},
                "frame.shadow.color must be a six-digit",
            ),
            (
                {"corner_radius": 4, "shadow": {**good_shadow, "opacity": 1.1}},
                "frame.shadow.opacity must be a finite number between 0 and 1",
            ),
            (
                {"corner_radius": 4, "shadow": {**good_shadow, "opacity": True}},
                "frame.shadow.opacity must be a finite number",
            ),
            (
                {"corner_radius": 4, "shadow": {**good_shadow, "softness": 1}},
                "unknown fields",
            ),
        ]
        for index, (frame, word) in enumerate(cases):
            with self.subTest(index=index):
                self.edit(frame=frame)
                result, output = self.render(f"bad-{index}.png")
                self.assert_rejected(result, output, word)

    def test_corner_radius_ceiling_admitted(self) -> None:
        self.create(_make_solid_png)  # 40x30: ceiling 15
        self.edit_frame(corner_radius=15)
        result, output = self.render("max.png")
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        with Image.open(output) as img:
            # A full-radius pane: the exact center pixel stays pane, the
            # four extreme corners are background.
            self.assertEqual(img.getpixel((20, 15)), GR)
            for corner in ((0, 0), (39, 0), (0, 29), (39, 29)):
                self.assertEqual(img.getpixel(corner), WHITE)


class TestFramePixels(FrameFixture):
    def test_rounded_corners_show_background_outside_rounding(self) -> None:
        self.create(_make_solid_png)
        self.edit_frame(corner_radius=8)
        result, output = self.render()
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        with Image.open(output) as img:
            self.assertEqual(img.size, (40, 30))
            # Inside the pane, far from corners: source pixels exact.
            self.assertEqual(img.getpixel((20, 15)), GR)
            self.assertEqual(img.getpixel((8, 8)), GR)
            # The extreme corner pixel is background; a pixel one radius in
            # along the diagonal (6, 6) is inside the rounding.
            self.assertEqual(img.getpixel((0, 0)), WHITE)
            self.assertEqual(img.getpixel((39, 29)), WHITE)
            self.assertEqual(img.getpixel((5, 5)), GR)

    def test_shadow_darkens_below_the_pane_and_not_above_it(self) -> None:
        self.create(_make_solid_png)
        self.edit(padding=8, background="#FFFFFF")
        self.edit_frame(
            corner_radius=0,
            shadow={"offset_x": 0, "offset_y": 4, "blur": 0.0, "color": "#000000", "opacity": 0.5},
        )
        result, output = self.render()
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        with Image.open(output) as img:
            # Sharp shadow (blur 0) shifted 4px down: it shows only in the
            # 4px band below the pane's bottom edge (rows 38..41). Opacity
            # 0.5 quantizes to alpha 128, and the masked paste leaves
            # 255 - 128 = 127 of the white background.
            self.assertEqual(img.size, (56, 46))
            self.assertEqual(img.getpixel((24, 39)), (127, 127, 127))
            self.assertEqual(img.getpixel((24, 41)), (127, 127, 127))
            self.assertEqual(img.getpixel((24, 36)), GR)
            self.assertEqual(img.getpixel((24, 2)), WHITE)
            self.assertEqual(img.getpixel((24, 42)), WHITE)

    def test_shadow_uses_its_color_and_offset(self) -> None:
        self.create(_make_solid_png)
        self.edit(padding=8, background="#FFFFFF")
        self.edit_frame(
            corner_radius=0,
            shadow={
                "offset_x": 5,
                "offset_y": 0,
                "blur": 0.0,
                "color": "#3366CC",
                "opacity": 1.0,
            },
        )
        result, output = self.render()
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        with Image.open(output) as img:
            # Shadow band columns 48..52 right of the pane carry the pure
            # shadow color at full opacity; column 44 is still pane.
            self.assertEqual(img.getpixel((50, 15)), (51, 102, 204))
            self.assertEqual(img.getpixel((44, 15)), GR)

    def test_spotlight_dimming_stays_inside_the_rounded_pane(self) -> None:
        self.create(_make_solid_png)
        self.edit_frame(corner_radius=10)
        self.edit(
            spotlight={
                "opacity": 1.0,
                "regions": [{"x": 15, "y": 12, "width": 10, "height": 6}],
            }
        )
        result, output = self.render()
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        with Image.open(output) as img:
            # The pane is dimmed to black except the focus window, but the
            # exposed corners stay pure background, never dimmed (the
            # rounded edge's own antialiased fringe is the only partial
            # pixel and sits nearer the curve than (1, 1)).
            self.assertEqual(img.getpixel((0, 0)), WHITE)
            self.assertEqual(img.getpixel((1, 1)), WHITE)
            self.assertEqual(img.getpixel((0, 29)), WHITE)
            self.assertEqual(img.getpixel((20, 15)), GR)
            self.assertEqual(img.getpixel((20, 25)), (0, 0, 0))
            self.assertEqual(img.getpixel((33, 25)), (0, 0, 0))

    def test_pane_arrow_clips_to_the_rounded_pane(self) -> None:
        self.create(_make_solid_png)
        self.edit_frame(corner_radius=12)
        self.edit(
            arrows=[{"tail": {"x": 2, "y": 2}, "tip": {"x": 38, "y": 28}}],
        )
        result, output = self.render()
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        with Image.open(output) as img:
            # The legacy arrow runs corner to corner through the pane center
            # (its centerline passes exactly through (20, 15)): black core
            # ink there, while the exposed rounded corners stay background.
            self.assertEqual(img.getpixel((20, 15)), (0, 0, 0))
            self.assertEqual(img.getpixel((0, 0)), WHITE)
            self.assertEqual(img.getpixel((1, 1)), WHITE)
            self.assertEqual(img.getpixel((39, 29)), WHITE)

    def test_zero_radius_frame_renders_like_no_frame(self) -> None:
        self.create(_make_solid_png)
        result, framed_none = self.render("plain.png")
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        self.edit_frame(corner_radius=0)
        result, framed_zero = self.render("zero.png")
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        self.assertEqual(framed_zero.read_bytes(), framed_none.read_bytes())


if __name__ == "__main__":
    unittest.main()
