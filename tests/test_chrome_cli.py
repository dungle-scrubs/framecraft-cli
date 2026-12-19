"""CLI subprocess tests for the optional browser-chrome title bar.

frame.chrome draws a browser window bar directly above the pane in the top
padding: theme colours, three traffic-light dots, an optional centred
address pill with the title, a 1 px hairline under the bar, top corners
rounded by the frame radius (the pane then rounds only its bottom corners)
and a shadow that follows the whole bar-plus-pane shape.
"""

from __future__ import annotations

import hashlib
import unittest
from pathlib import Path

from PIL import Image

from tests.test_cli_subprocess import _read_json
from tests.test_spotlight_cli import SpotlightFixture

BAR_LIGHT = (243, 242, 239)
PILL_LIGHT = (230, 228, 223)
LINE_LIGHT = (221, 218, 211)
BAR_DARK = (42, 43, 48)
DOTS = ((255, 95, 87), (254, 188, 46), (40, 200, 64))
RED = (255, 0, 0)
WHITE = (255, 255, 255)


def _make_solid_png(path, width=40, height=30, color=(100, 150, 200)):
    Image.new("RGB", (width, height), color).save(path, "PNG")


def _chrome(**overrides) -> dict:
    value = {"style": "browser", "theme": "light", "height": 24}
    value.update(overrides)
    return value


def _frame(**overrides) -> dict:
    value = {"corner_radius": 0, "chrome": _chrome()}
    value.update(overrides)
    return value


PADDING = {"top": 40, "right": 8, "bottom": 8, "left": 8}


class ChromeFixture(SpotlightFixture):
    def create_with_chrome(self, spotlight=None, **frame_overrides) -> None:
        self.create(_make_solid_png)
        updates = {"padding": dict(PADDING), "frame": _frame(**frame_overrides)}
        if spotlight is not None:
            updates["spotlight"] = spotlight
        self.edit(**updates)


class TestChromeSchema(ChromeFixture):
    def test_valid_chrome_renders_and_report_mirrors_with_font_hash(self) -> None:
        self.create_with_chrome(chrome=_chrome(title="example.com/engineering"))
        result, output = self.render()
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        report = _read_json(output.with_suffix(".report.json"))
        self.assertEqual(
            report["frame"]["chrome"],
            {
                "style": "browser",
                "theme": "light",
                "height": 24,
                "title": "example.com/engineering",
                "font_sha256": hashlib.sha256(
                    (Path("framecraft") / "assets" / "fonts" / "Inter[opsz,wght].ttf").read_bytes()
                ).hexdigest(),
            },
        )

    def test_chrome_without_title_has_no_font_hash(self) -> None:
        self.create_with_chrome()
        result, output = self.render()
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        chrome = _read_json(output.with_suffix(".report.json"))["frame"]["chrome"]
        self.assertEqual(chrome, {"style": "browser", "theme": "light", "height": 24})

    def test_dark_theme_accepted(self) -> None:
        self.create_with_chrome(chrome=_chrome(theme="dark"))
        result, _ = self.render()
        self.assertEqual(result.returncode, 0, msg=result.stderr)

    def test_height_equal_to_top_padding_is_admitted(self) -> None:
        self.create(_make_solid_png)
        self.edit(
            padding=dict(PADDING),
            frame=_frame(chrome=_chrome(height=40)),
        )
        result, _ = self.render()
        self.assertEqual(result.returncode, 0, msg=result.stderr)

    def test_malformed_chrome_rejected_with_specific_diagnostics(self) -> None:
        self.create(_make_solid_png)
        cases: list[tuple[object, str]] = [
            (None, "frame.chrome must be a JSON object"),
            (5, "frame.chrome must be a JSON object"),
            ([], "frame.chrome must be a JSON object"),
            (_chrome(extra=1), "frame.chrome has unknown fields"),
            (_chrome(style="mac"), 'frame.chrome.style must be "browser" or "window"'),
            (_chrome(style=5), 'frame.chrome.style must be "browser" or "window"'),
            (_chrome(theme="sepia"), 'frame.chrome.theme must be "light" or "dark"'),
            (_chrome(theme=None), 'frame.chrome.theme must be "light" or "dark"'),
            (_chrome(height=15), "frame.chrome.height must be an integer from 16 through 200"),
            (_chrome(height=201), "frame.chrome.height must be an integer from 16 through 200"),
            (_chrome(height=24.5), "frame.chrome.height must be an integer"),
            (_chrome(height=True), "frame.chrome.height must be an integer"),
            ({"theme": "light", "height": 24}, 'frame.chrome.style must be "browser" or "window"'),
            ({"style": "browser", "theme": "light"}, "frame.chrome.height"),
            (_chrome(title="x" * 121), "frame.chrome.title"),
            (_chrome(title=5), "frame.chrome.title"),
        ]
        for index, (chrome, word) in enumerate(cases):
            with self.subTest(index=index):
                self.edit(padding=dict(PADDING), frame={"corner_radius": 0, "chrome": chrome})
                result, output = self.render(f"bad-{index}.png")
                self.assert_rejected(result, output, word)

    def test_chrome_taller_than_top_padding_rejected(self) -> None:
        self.create(_make_solid_png)
        self.edit(padding=dict(PADDING), frame=_frame(chrome=_chrome(height=41)))
        result, output = self.render()
        self.assert_rejected(
            result, output, "frame.chrome.height requires padding.top of at least 41"
        )
        # Uniform integer padding cannot fit any chrome height.
        self.edit(padding=8, frame=_frame())
        result, output = self.render("uniform.png")
        self.assert_rejected(result, output, "requires padding.top of at least 24")

    def test_chrome_requires_frame_corner_radius(self) -> None:
        self.create(_make_solid_png)
        self.edit(padding=dict(PADDING), frame={"chrome": _chrome()})
        result, output = self.render()
        self.assert_rejected(result, output, "frame.corner_radius")


class TestChromePixels(ChromeFixture):
    def test_light_bar_pill_dots_line_and_title(self) -> None:
        # A 120 px pane keeps the centred pill clear of the left-hand dots.
        self.create(lambda p: _make_solid_png(p, width=120))
        self.edit(padding=dict(PADDING), frame=_frame(chrome=_chrome(title="ab.io")))
        result, output = self.render()
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        with Image.open(output) as img:
            self.assertEqual(img.size, (136, 78))
            # The bar fills its rows across the pane width.
            self.assertEqual(img.getpixel((60, 20)), BAR_LIGHT)
            self.assertEqual(img.getpixel((9, 30)), BAR_LIGHT)
            # The hairline sits on the bar's bottom row.
            self.assertEqual(img.getpixel((60, 39)), LINE_LIGHT)
            # Three traffic-light dots at their documented centres for a
            # 24 px bar: d=6, first centre 12 from the left, spacing 10.
            for dot, center_x in zip(DOTS, (20, 30, 40), strict=True):
                pixel = img.getpixel((center_x, 28))
                for channel, value in zip(pixel, dot, strict=True):
                    self.assertAlmostEqual(channel, value, delta=30)
            # The pill and the dark title ink both appear in the bar.
            colors = {img.getpixel((x, y)) for x in range(10, 128) for y in range(20, 34)}
            self.assertIn(PILL_LIGHT, colors)
            self.assertTrue(
                any(sum(pixel) < 330 for pixel in colors), f"no dark title ink in {sorted(colors)}"
            )

    def test_dark_theme_colors(self) -> None:
        self.create_with_chrome(chrome=_chrome(theme="dark"))
        result, output = self.render()
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        with Image.open(output) as img:
            self.assertEqual(img.getpixel((28, 20)), BAR_DARK)
            self.assertEqual(img.getpixel((28, 39)), (28, 29, 33))

    def test_bar_top_corners_rounded_and_pane_bottom_corners(self) -> None:
        self.create_with_chrome(corner_radius=8)
        result, output = self.render()
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        with Image.open(output) as img:
            # Bar top-left corner stays background; the bar body fills.
            self.assertEqual(img.getpixel((8, 16)), WHITE)
            self.assertEqual(img.getpixel((13, 18)), BAR_LIGHT)
            # The pane's top corners stay square: the source pixel shows at
            # the pane's top-left corner (pane starts at (8, 40)).
            self.assertEqual(img.getpixel((8, 40)), (100, 150, 200))
            # The pane's bottom corners are rounded by the same radius.
            self.assertEqual(img.getpixel((8, 69)), WHITE)
            self.assertEqual(img.getpixel((13, 66)), (100, 150, 200))

    def test_shadow_follows_the_bar_plus_pane_shape(self) -> None:
        shadow = {
            "offset_x": 0,
            "offset_y": -4,
            "blur": 0,
            "color": "#FF0000",
            "opacity": 1,
        }
        self.create_with_chrome(chrome=_chrome(), shadow=shadow)
        result, output = self.render()
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        with Image.open(output) as img:
            # Two rows above the bar's top edge the shifted shadow shape shows.
            self.assertEqual(img.getpixel((28, 14)), RED)

    def test_shadow_without_chrome_starts_at_the_pane(self) -> None:
        self.create(_make_solid_png)
        self.edit(
            padding=dict(PADDING),
            frame={
                "corner_radius": 0,
                "shadow": {
                    "offset_x": 0,
                    "offset_y": -4,
                    "blur": 0,
                    "color": "#FF0000",
                    "opacity": 1,
                },
            },
        )
        result, plain = self.render()
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        with Image.open(plain) as img:
            # Without chrome the shadow starts at the pane's top edge: the
            # shifted shadow covers the four rows above the pane only.
            self.assertEqual(img.getpixel((28, 35)), WHITE)
            self.assertEqual(img.getpixel((28, 36)), RED)
            self.assertEqual(img.getpixel((28, 41)), (100, 150, 200))  # pane itself

    def test_spotlight_stays_inside_the_pane_with_chrome(self) -> None:
        self.create_with_chrome(
            chrome=_chrome(),
            spotlight={"opacity": 0.5, "regions": [{"x": 0, "y": 0, "width": 10, "height": 10}]},
        )
        result, output = self.render()
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        with Image.open(output) as img:
            # Dimmed pane pixel: 100 -> 50, and the bar row stays bar colour.
            self.assertEqual(img.getpixel((30, 50)), (50, 75, 100))
            self.assertEqual(img.getpixel((30, 20)), BAR_LIGHT)

    def test_chrome_render_is_deterministic(self) -> None:
        self.create_with_chrome(corner_radius=6, chrome=_chrome(title="docs.example.com/path"))
        result, first = self.render("c1.png")
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        result, second = self.render("c2.png")
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        self.assertEqual(first.read_bytes(), second.read_bytes())


if __name__ == "__main__":
    unittest.main()
