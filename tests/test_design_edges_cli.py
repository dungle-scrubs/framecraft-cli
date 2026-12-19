"""CLI tests for design-vocabulary geometry at the canvas edge.

A shape or badge cut by the canvas edge must show the same pixels as the
same geometry rendered with room around it and cropped back, so masks are
never filtered after clipping. Browser chrome must round the whole window
(bar plus pane) at the requested radius. Admitted shape geometry must never
overflow during rasterization.
"""

from __future__ import annotations

import unittest

from PIL import Image

from tests.test_spotlight_cli import SpotlightFixture


def _solid(width: int, height: int, color=(255, 255, 255)):
    def factory(path) -> None:
        Image.new("RGB", (width, height), color).save(path, "PNG")

    return factory


class TestEdgeSlices(SpotlightFixture):
    def _render_cropped(self, name: str, padding: int, **fields) -> Image.Image:
        self.edit(padding=padding, background="#FFFFFF", **fields)
        result, output = self.render(name)
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        with Image.open(output) as img:
            rgb = img.convert("RGB")
            return rgb.crop((padding, padding, padding + 40, padding + 30))

    def test_canvas_shape_cut_by_edge_matches_uncut_render(self) -> None:
        self.create(_solid(40, 30))
        shape = {
            "type": "ellipse",
            "x": -5,
            "y": 4,
            "width": 12,
            "height": 12,
            "fill": {"color": "#E4572E", "opacity": 1},
            "stroke": {"color": "#1E1A16", "width": 2},
            "layer": "canvas",
        }
        tight = self._render_cropped("tight.png", 0, shapes=[shape])
        roomy = self._render_cropped("roomy.png", 16, shapes=[shape])
        self.assertEqual(list(tight.get_flattened_data()), list(roomy.get_flattened_data()))

    def test_badge_cut_by_edge_matches_uncut_render(self) -> None:
        self.create(_solid(40, 30))
        badge = {
            "text": "1",
            "at": {"x": 0, "y": 15},
            "diameter": 20,
            "color": "#E4572E",
            "text_color": "#FFFFFF",
            "font": "sans",
            "weight": 700,
        }
        tight = self._render_cropped("tight.png", 0, badges=[badge])
        roomy = self._render_cropped("roomy.png", 16, badges=[badge])
        self.assertEqual(list(tight.get_flattened_data()), list(roomy.get_flattened_data()))


class TestChromeWindowRadius(SpotlightFixture):
    def test_short_bar_keeps_the_requested_window_radius(self) -> None:
        self.create(_solid(200, 200, (128, 128, 128)))
        self.edit(
            padding=16,
            background="#000000",
            frame={
                "corner_radius": 60,
                "chrome": {"style": "browser", "theme": "light", "height": 16},
            },
        )
        result, output = self.render()
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        with Image.open(output) as img:
            rgb = img.convert("RGB")
            # Bar top row, 20 px in from the window's left edge: outside a
            # 60 px corner, so the background shows.
            self.assertEqual(rgb.getpixel((16 + 20, 0)), (0, 0, 0))
            # The separator under the bar follows the window's rounding too.
            self.assertEqual(rgb.getpixel((16, 15)), (0, 0, 0))
            # Pane row 5 (window row 21), 2 px in: still outside the arc.
            self.assertEqual(rgb.getpixel((16 + 2, 16 + 5)), (0, 0, 0))
            # Well inside the window the pane shows.
            self.assertEqual(rgb.getpixel((16 + 100, 16 + 100)), (128, 128, 128))


class TestShapeBounds(SpotlightFixture):
    def test_enormous_shape_extent_rejects_without_traceback(self) -> None:
        self.create(_solid(40, 30))
        self.edit(
            shapes=[
                {
                    "type": "rect",
                    "x": 0,
                    "y": 0,
                    "width": 10**400,
                    "height": 10,
                    "fill": {"color": "#E4572E", "opacity": 1},
                }
            ]
        )
        result, output = self.render()
        self.assert_rejected(result, output, "shapes[0]")


if __name__ == "__main__":
    unittest.main()
