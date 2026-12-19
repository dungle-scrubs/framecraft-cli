"""Real-CLI composition test: a Studio-style recipe using every new field.

Renders one recipe that exercises the spotlight colour wash, canvas-layer
stroke and pane-layer tint shapes, a numbered badge, browser chrome with a
title, serif, mono, tracked and upper-cased text, and a styled arrow, then
asserts the output size and literal pixel facts at each layer's documented
place.
"""

from __future__ import annotations

import unittest

from PIL import Image

from tests.test_cli_subprocess import _read_json
from tests.test_spotlight_cli import SpotlightFixture

ACCENT = (228, 87, 46)
BAR_LIGHT = (243, 242, 239)
PILL_LIGHT = (230, 228, 223)
INK = (30, 26, 22)
DOTS = ((255, 95, 87), (254, 188, 46), (40, 200, 64))


def _make_solid_png(path, width=300, height=200):
    Image.new("RGB", (width, height), (200, 200, 200)).save(path, "PNG")


# Canvas geometry this recipe builds (see the recipe dict below):
# output 500x360; pane x 40..340, y 120..320; chrome bar y 88..120.
PADDING = {"top": 120, "right": 160, "bottom": 40, "left": 40}


def _studio_recipe() -> dict:
    return {
        "crop": {"x": 0, "y": 0, "width": 300, "height": 200},
        "padding": dict(PADDING),
        "background": {"type": "linear", "from": "#F7F3EC", "to": "#EDE6DA", "angle": 0},
        "frame": {
            "corner_radius": 16,
            "shadow": {
                "offset_x": 0,
                "offset_y": 18,
                "blur": 40,
                "color": "#3B2F20",
                "opacity": 0.22,
            },
            "chrome": {
                "style": "browser",
                "theme": "light",
                "height": 32,
                "title": "app.example.com/tour",
            },
        },
        "spotlight": {
            "opacity": 0.55,
            "color": "#FFFFFF",
            "regions": [{"x": 60, "y": 60, "width": 80, "height": 60}],
        },
        "shapes": [
            {
                "type": "rect",
                "x": 50,
                "y": 50,
                "width": 100,
                "height": 80,
                "corner_radius": 14,
                "stroke": {"color": "#E4572E", "width": 4},
                "layer": "canvas",
            },
            {
                "type": "rect",
                "x": 60,
                "y": 60,
                "width": 80,
                "height": 60,
                "fill": {"color": "#E4572E", "opacity": 0.12},
            },
        ],
        "arrows": [
            {
                "tail": {"x": 200, "y": 160},
                "tip": {"x": 240, "y": 180},
                "style": {
                    "template": "tapered-v1",
                    "color": "#E4572E",
                    "shaft_width": 7,
                    "head_size": 24,
                    "bend": 0,
                    "rounding": 3,
                    "border_width": 0,
                    "glow_sigma": 0,
                },
            }
        ],
        "badges": [
            {
                "text": "1",
                "at": {"x": 110, "y": 80},
                "diameter": 24,
                "color": "#E4572E",
                "text_color": "#FFFFFF",
                "font": "sans",
                "weight": 700,
            }
        ],
        "texts": [
            {
                "text": "step by step",
                "at": {"x": 8, "y": -112},
                "font": "mono",
                "size": 16,
                "weight": 500,
                "color": "#E4572E",
                "transform": "upper",
                "tracking": 3,
            },
            {
                "text": "Ship with confidence",
                "at": {"x": 4, "y": -92},
                "font": "serif",
                "size": 40,
                "weight": 600,
                "color": "#1E1A16",
                "line_height": 1.1,
            },
            {
                "text": "The deploy panel in three moves",
                "at": {"x": 4, "y": -50},
                "font": "sans",
                "size": 18,
                "weight": 400,
                "color": "#5B544B",
            },
            {
                "text": "01 / trigger",
                "at": {"x": 316, "y": 20},
                "font": "mono",
                "size": 14,
                "weight": 500,
                "color": "#6B645A",
                "tracking": 2,
            },
            {
                "text": "Pick a branch",
                "at": {"x": 316, "y": 50},
                "font": "sans",
                "size": 22,
                "weight": 650,
                "color": "#1E1A16",
            },
        ],
    }


class TestStudioComposition(SpotlightFixture):
    def test_studio_recipe_renders_every_new_layer(self) -> None:
        self.create(_make_solid_png)
        recipe = _studio_recipe()
        self.edit(**recipe)
        result, output = self.render()
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        with Image.open(output) as img:
            self.assertEqual(img.size, (500, 360))
            pixels = img.load()

            # Light wash: the pane surround outside the focus window blends
            # the 200-grey source toward white, far lighter than the source
            # and nothing like a black dim.
            washed = pixels[300, 300]
            for channel in washed:
                self.assertGreater(channel, 220)
                self.assertLess(channel, 250)

            # Tint: inside the pane-layer fill shape the accent at opacity
            # 0.12 reddens the grey (R above G above B by a clear margin).
            tinted = pixels[130, 230]
            self.assertGreater(tinted[0], tinted[1] + 10)
            self.assertGreater(tinted[1], tinted[2] + 2)
            self.assertGreater(tinted[0], 195)

            # Outline: the canvas-layer stroke band sits on the focus group's
            # left edge, canvas x 88..92.
            stroke = pixels[90, 220]
            self.assertGreater(stroke[0], 160)
            self.assertLess(stroke[2], 130)

            # Badge disc clear of its glyph.
            for channel, value in zip(pixels[144, 200], ACCENT, strict=True):
                self.assertAlmostEqual(channel, value, delta=4)

            # Chrome: bar fill between the dots and the pill, pill, title.
            for channel, value in zip(pixels[110, 100], BAR_LIGHT, strict=True):
                self.assertAlmostEqual(channel, value, delta=3)
            for channel, value in zip(pixels[132, 104], PILL_LIGHT, strict=True):
                self.assertAlmostEqual(channel, value, delta=3)
            bar_pixels = [pixels[x, y] for x in range(129, 252) for y in range(95, 115)]
            self.assertTrue(
                any(sum(pixel) < 330 for pixel in bar_pixels), "no title ink in the pill"
            )

            # Traffic lights at d=8, first centre 16 from the left, spacing 13.
            for dot, center_x in zip(DOTS, (56, 69, 82), strict=True):
                pixel = pixels[center_x, 104]
                for channel, value in zip(pixel, dot, strict=True):
                    self.assertAlmostEqual(channel, value, delta=25)

            # Serif headline ink above the bar.
            dark = sum(
                1 for x in range(44, 340, 3) for y in range(28, 74) if sum(pixels[x, y]) < 240
            )
            self.assertGreater(dark, 30)

            # Tracked upper mono eyebrow in the accent colour.
            eyebrow = sum(
                1
                for x in range(48, 260, 2)
                for y in range(6, 28)
                if pixels[x, y][0] > 170 and pixels[x, y][1] < 140
            )
            self.assertGreater(eyebrow, 5)

            # Right-margin notes: tracked mono label and sans title ink.
            label = sum(
                1 for x in range(356, 480, 2) for y in range(140, 168) if sum(pixels[x, y]) < 500
            )
            self.assertGreater(label, 3)
            title = sum(
                1 for x in range(356, 480, 2) for y in range(170, 200) if sum(pixels[x, y]) < 240
            )
            self.assertGreater(title, 5)

            # The styled arrow's accent ink crosses its path.
            arrow = sum(
                1 for x in range(250, 288) for y in range(282, 308) if pixels[x, y] == ACCENT
            )
            self.assertGreater(arrow, 2)

        report = _read_json(output.with_suffix(".report.json"))
        self.assertEqual(report["spotlight"]["color"], "#FFFFFF")
        self.assertEqual(len(report["shapes"]), 2)
        self.assertEqual(report["shapes"][0]["layer"], "canvas")
        self.assertEqual(report["shapes"][1]["fill"], {"color": "#E4572E", "opacity": 0.12})
        badge_entry = report["badges"][0]
        self.assertEqual(badge_entry["text"], "1")
        self.assertIn("font_sha256", badge_entry)
        chrome_report = report["frame"]["chrome"]
        self.assertEqual(chrome_report["title"], "app.example.com/tour")
        self.assertIn("font_sha256", chrome_report)
        texts = report["texts"]
        self.assertEqual(texts[0]["transform"], "upper")
        self.assertEqual(texts[0]["tracking"], 3.0)
        self.assertEqual(texts[3]["tracking"], 2.0)
        self.assertEqual(texts[1]["font"], "serif")


if __name__ == "__main__":
    unittest.main()
