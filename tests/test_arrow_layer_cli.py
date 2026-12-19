"""CLI subprocess tests for the arrow layer: pane (default) or canvas.

Canvas arrows are the margin-note gesture: a tail outside the screenshot
that reaches into it. Orcles check hand-derived output pixels from the
documented source-to-canvas mapping (output = source - crop origin +
padding), pane rejection for out-of-source points, canvas rejection for
points off the output canvas, and the saved-order paint pipeline.
"""

from __future__ import annotations

import unittest

from PIL import Image

from tests.test_cli_subprocess import _read_json
from tests.test_spotlight_cli import SpotlightFixture

BLACK = (0, 0, 0)
RED = (229, 72, 77)
GR = (100, 150, 200)
WHITE = (255, 255, 255)


def _make_solid_png(path, width=40, height=30, color=GR):
    Image.new("RGB", (width, height), color).save(path, "PNG")


def _styled(**overrides) -> dict:
    style = {
        "template": "tapered-v1",
        "color": "#E5484D",
        "shaft_width": 10.0,
        "head_size": 16.0,
        "bend": 0.0,
        "rounding": 1.0,
        "border_width": 0.0,
        "glow_sigma": 0.0,
    }
    style.update(overrides)
    return style


class TestArrowLayerSchema(SpotlightFixture):
    def test_canvas_arrow_reports_layer_and_absent_layer_stays_absent(self) -> None:
        self.create(_make_solid_png)
        self.edit(
            padding=10,
            arrows=[
                {"tail": {"x": 30, "y": 15}, "tip": {"x": -5, "y": 15}, "layer": "canvas"},
                {"tail": {"x": 5, "y": 5}, "tip": {"x": 20, "y": 20}, "layer": "pane"},
                {"tail": {"x": 2, "y": 2}, "tip": {"x": 30, "y": 27}},
            ],
        )
        result, output = self.render()
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        report = _read_json(output.with_suffix(".report.json"))
        self.assertEqual(report["arrows"][0]["layer"], "canvas")
        self.assertEqual(report["arrows"][1]["layer"], "pane")
        self.assertNotIn("layer", report["arrows"][2])
        self.assertEqual(
            [list(entry) for entry in report["arrows"]],
            [["tail", "tip", "layer"], ["tail", "tip", "layer"], ["tail", "tip"]],
        )

    def test_canvas_bounds_follow_the_current_crop_and_padding(self) -> None:
        self.create(_make_solid_png)
        # Crop (5, 5, 10, 10) with zero padding covers source 5..14 x 5..14.
        self.edit(crop={"x": 5, "y": 5, "width": 10, "height": 10})
        self.edit(arrows=[{"tail": {"x": 0, "y": 0}, "tip": {"x": 10, "y": 10}, "layer": "canvas"}])
        result, output = self.render()
        self.assert_rejected(result, output, "must lie inside the output canvas")
        # The same arrow is admitted once the padding covers it.
        self.edit(padding=6)
        result, output = self.render()
        self.assertEqual(result.returncode, 0, msg=result.stderr)

    def test_malformed_layers_rejected_with_specific_diagnostics(self) -> None:
        self.create(_make_solid_png)
        cases: list[tuple[object, str]] = [
            ("margin", 'arrows[0].layer must be "pane" or "canvas"'),
            ("CANVAS", 'arrows[0].layer must be "pane" or "canvas"'),
            (None, 'arrows[0].layer must be "pane" or "canvas"'),
            (True, 'arrows[0].layer must be "pane" or "canvas"'),
            (1, 'arrows[0].layer must be "pane" or "canvas"'),
        ]
        for index, (layer, word) in enumerate(cases):
            with self.subTest(index=index):
                self.edit(
                    arrows=[
                        {
                            "tail": {"x": 5, "y": 5},
                            "tip": {"x": 20, "y": 20},
                            "layer": layer,
                        }
                    ]
                )
                result, output = self.render(f"bad-{index}.png")
                self.assert_rejected(result, output, word)

    def test_canvas_point_type_rules_match_pane_rules(self) -> None:
        self.create(_make_solid_png)
        self.edit(padding=10)
        cases: list[tuple[object, str]] = [
            ({"x": 1.5, "y": 15}, "arrows[0].tail.x must be an integer"),
            ({"x": True, "y": 15}, "arrows[0].tail.x must be an integer"),
            ({"x": "5", "y": 15}, "arrows[0].tail.x must be an integer"),
            ({"x": 5}, "arrows[0].tail.y must be an integer"),
            ({"x": 5, "y": 15, "z": 0}, "arrows[0].tail has unknown fields"),
        ]
        for index, (tail, word) in enumerate(cases):
            with self.subTest(index=index):
                self.edit(arrows=[{"tail": tail, "tip": {"x": 20, "y": 20}, "layer": "canvas"}])
                result, output = self.render(f"type-{index}.png")
                self.assert_rejected(result, output, word)

    def test_canvas_coincident_points_still_rejected(self) -> None:
        self.create(_make_solid_png)
        self.edit(arrows=[{"tail": {"x": 5, "y": 5}, "tip": {"x": 5, "y": 5}, "layer": "canvas"}])
        result, output = self.render()
        self.assert_rejected(result, output, "differing tail and tip")

    def test_pane_arrow_outside_source_rejected_even_inside_canvas(self) -> None:
        self.create(_make_solid_png)
        self.edit(padding=10)
        self.edit(arrows=[{"tail": {"x": 30, "y": 15}, "tip": {"x": -5, "y": 15}}])
        result, output = self.render()
        self.assert_rejected(result, output, "must be a nonnegative integer")


class TestArrowLayerPixels(SpotlightFixture):
    def test_legacy_canvas_arrow_paints_into_the_padding(self) -> None:
        self.create(_make_solid_png)
        self.edit(
            padding=10,
            arrows=[{"tail": {"x": 30, "y": 15}, "tip": {"x": -5, "y": 15}, "layer": "canvas"}],
        )
        result, output = self.render()
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        with Image.open(output) as img:
            self.assertEqual(img.size, (60, 50))
            # Source x=-5 is the left padding, output x=5: the arrow head's
            # base sits at output x=17 and its apex at x=5, so x=8 is solid
            # black core inside the head, in the padding.
            self.assertEqual(img.getpixel((8, 25)), BLACK)
            self.assertEqual(img.getpixel((20, 25)), BLACK)
            # Off the arrow's row, the surrounding padding stays background.
            self.assertEqual(img.getpixel((5, 18)), WHITE)
            self.assertEqual(img.getpixel((5, 32)), WHITE)

    def test_styled_canvas_arrow_paints_into_the_padding(self) -> None:
        self.create(_make_solid_png)
        self.edit(
            padding=10,
            arrows=[
                {
                    "tail": {"x": 30, "y": 15},
                    "tip": {"x": 2, "y": 15},
                    "layer": "canvas",
                    "style": _styled(),
                }
            ],
        )
        result, output = self.render()
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        with Image.open(output) as img:
            # Shaft core at output x=25 is pure fill red in the pane; the
            # head reaches into the padding toward the tip at x=12.
            self.assertEqual(img.getpixel((25, 25)), RED)
            self.assertNotEqual(img.getpixel((15, 25)), GR)

    def test_canvas_arrow_ink_clips_at_the_canvas_edge(self) -> None:
        self.create(_make_solid_png)
        self.edit(
            padding=10,
            arrows=[{"tail": {"x": 30, "y": 15}, "tip": {"x": -10, "y": 15}, "layer": "canvas"}],
        )
        result, output = self.render()
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        with Image.open(output) as img:
            # The apex lands on the canvas's leftmost column: ink appears
            # there (clipped) and the pane off the arrow's row keeps its
            # source pixels.
            self.assertNotEqual(img.getpixel((0, 25)), WHITE)
            self.assertEqual(img.getpixel((30, 20)), GR)

    def test_canvas_arrow_maps_through_asymmetric_padding(self) -> None:
        self.create(_make_solid_png)
        self.edit(
            padding={"top": 5, "right": 1, "bottom": 1, "left": 20},
            arrows=[{"tail": {"x": -18, "y": 3}, "tip": {"x": 12, "y": 3}, "layer": "canvas"}],
        )
        result, output = self.render()
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        with Image.open(output) as img:
            self.assertEqual(img.size, (61, 36))
            # Source x=-18 lands at output x=2; the shaft core is solid a
            # little inside the tail anchor and mid-head (output y = 8).
            self.assertEqual(img.getpixel((5, 8)), BLACK)
            self.assertEqual(img.getpixel((25, 8)), BLACK)

    def test_canvas_arrow_paints_above_the_shadow_and_pane(self) -> None:
        self.create(_make_solid_png)
        self.edit(
            padding=10,
            frame={
                "corner_radius": 8,
                "shadow": {
                    "offset_x": 0,
                    "offset_y": 4,
                    "blur": 6.0,
                    "color": "#000000",
                    "opacity": 0.5,
                },
            },
            arrows=[{"tail": {"x": -5, "y": 15}, "tip": {"x": 30, "y": 15}, "layer": "canvas"}],
        )
        result, output = self.render()
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        with Image.open(output) as img:
            # The canvas arrow's ink shows over pane, rounded corners, and
            # shadow alike along output row 25 (source y=15).
            self.assertEqual(img.getpixel((8, 25)), BLACK)
            self.assertEqual(img.getpixel((30, 25)), BLACK)


if __name__ == "__main__":
    unittest.main()
