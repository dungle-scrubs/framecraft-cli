"""CLI subprocess tests for the window-style chrome bar.

frame.chrome.style "window" draws the same bar as "browser" - theme
colours, traffic lights, hairline, corner rounding, shadow - but carries
no address pill: a present title renders centred in the bar itself, in
sans 600, clipped to the bar. The browser style is unchanged.
"""

from __future__ import annotations

import hashlib
import unittest
from pathlib import Path

from PIL import Image

from tests.test_chrome_cli import (
    BAR_DARK,
    BAR_LIGHT,
    DOTS,
    LINE_LIGHT,
    ChromeFixture,
    _frame,
    _make_solid_png,
)
from tests.test_cli_subprocess import _read_json

PADDING = {"top": 40, "right": 8, "bottom": 8, "left": 8}
TITLE_DARK = (201, 202, 208)
TITLE_LIGHT = (85, 82, 76)


def _window(**overrides) -> dict:
    value = {"style": "window", "theme": "dark", "height": 36}
    value.update(overrides)
    return value


class TestWindowChromeSchema(ChromeFixture):
    def test_window_style_renders_and_report_mirrors_with_font_hash(self) -> None:
        self.create(_make_solid_png)
        self.edit(
            padding=dict(PADDING),
            frame=_frame(chrome=_window(theme="light", title="Notes - Preferences")),
        )
        result, output = self.render()
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        report = _read_json(output.with_suffix(".report.json"))
        self.assertEqual(
            report["frame"]["chrome"],
            {
                "style": "window",
                "theme": "light",
                "height": 36,
                "title": "Notes - Preferences",
                "font_sha256": hashlib.sha256(
                    (Path("framecraft") / "assets" / "fonts" / "Inter[opsz,wght].ttf").read_bytes()
                ).hexdigest(),
            },
        )

    def test_window_style_without_title_has_no_font_hash(self) -> None:
        self.create_with_chrome(chrome=_window())
        result, output = self.render()
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        chrome = _read_json(output.with_suffix(".report.json"))["frame"]["chrome"]
        self.assertEqual(chrome, {"style": "window", "theme": "dark", "height": 36})

    def test_style_other_than_browser_or_window_rejected(self) -> None:
        self.create(_make_solid_png)
        for bad in ("mac", "windows", 5, None):
            with self.subTest(style=bad):
                self.edit(padding=dict(PADDING), frame=_frame(chrome=_window(style=bad)))
                result, output = self.render(f"bad-{bad}.png")
                self.assert_rejected(
                    result, output, 'frame.chrome.style must be "browser" or "window"'
                )

    def test_height_still_requires_top_padding(self) -> None:
        self.create(_make_solid_png)
        self.edit(padding=dict(PADDING), frame=_frame(chrome=_window(height=41)))
        result, output = self.render()
        self.assert_rejected(
            result, output, "frame.chrome.height requires padding.top of at least 41"
        )


class TestWindowChromePixels(ChromeFixture):
    BAR_TOP = 4  # padding.top 40 minus the 36 px bar

    def _title_ink(self, img: Image.Image, colour: tuple[int, int, int]) -> list[tuple[int, int]]:
        """Pixels of the bar close to the title colour, other bar parts apart."""
        bar_left = PADDING["left"]
        bar_right = bar_left + img.width - PADDING["left"] - PADDING["right"]
        return [
            (x, y)
            for y in range(self.BAR_TOP, PADDING["top"])
            for x in range(bar_left, bar_right)
            if all(abs(a - b) < 50 for a, b in zip(img.getpixel((x, y)), colour, strict=False))
        ]

    def _make_window_project(self, **chrome_overrides) -> None:
        self.create(lambda p: _make_solid_png(p, width=140))
        self.edit(padding=dict(PADDING), frame=_frame(chrome=_window(**chrome_overrides)))

    def test_dark_window_bar_dots_line_and_centred_title(self) -> None:
        self._make_window_project(title="Week 42")
        result, output = self.render()
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        with Image.open(output) as img:
            # The bar body, hairline and traffic lights match the browser bar.
            self.assertEqual(img.getpixel((100, 20)), BAR_DARK)
            self.assertEqual(img.getpixel((60, 39)), (28, 29, 33))
            # A 36 px bar: d = 9, first centre 18, spacing 14, centred at y 22.
            for dot, center_x in zip(DOTS, (26, 40, 54), strict=True):
                pixel = img.getpixel((center_x, 22))
                for channel, value in zip(pixel, dot, strict=True):
                    self.assertAlmostEqual(channel, value, delta=40)
            # The title ink is present and centred: its bounding box centre
            # is the bar's centre pixel column and the bar's centre row.
            ink = self._title_ink(img, TITLE_DARK)
            self.assertGreater(len(ink), 10)
            xs = [x for x, _ in ink]
            ys = [y for _, y in ink]
            bar_centre_x = PADDING["left"] + 140 / 2
            self.assertAlmostEqual((min(xs) + max(xs)) / 2, bar_centre_x, delta=2.0)
            self.assertAlmostEqual((min(ys) + max(ys)) / 2, self.BAR_TOP + 36 / 2, delta=2.0)

    def test_no_address_pill_in_the_window_bar(self) -> None:
        self._make_window_project(theme="light", title="example.com/engineering")
        result, output = self.render()
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        with Image.open(output) as img:
            colours = {
                img.getpixel((x, y)) for x in range(16, 140) for y in range(self.BAR_TOP, 40)
            }
            # The browser bar's pill colour never appears: the light window
            # bar holds bar, dots, hairline and title ink only.
            self.assertNotIn((230, 228, 223), colours)
            self.assertIn(BAR_LIGHT, colours)
            self.assertTrue(
                any(
                    all(abs(a - b) < 50 for a, b in zip(pixel, TITLE_LIGHT, strict=False))
                    for pixel in colours
                ),
                "no title ink in the bar",
            )

    def test_window_bar_differs_from_browser_bar_and_browser_is_stable(self) -> None:
        self.create(lambda p: _make_solid_png(p, width=140))
        self.edit(
            padding=dict(PADDING),
            frame=_frame(
                chrome={"style": "browser", "theme": "light", "height": 36, "title": "example.com"}
            ),
        )
        result, browser_one = self.render("browser-1.png")
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        result, browser_two = self.render("browser-2.png")
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        self.assertEqual(browser_one.read_bytes(), browser_two.read_bytes())
        self.edit(frame=_frame(chrome=_window(theme="light", title="example.com")))
        result, window = self.render("window.png")
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        self.assertNotEqual(window.read_bytes(), browser_one.read_bytes())

    def test_window_bar_top_corners_rounded_by_the_frame_radius(self) -> None:
        self._make_window_project()
        self.edit(frame=_frame(corner_radius=8, chrome=_window()))
        result, output = self.render()
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        with Image.open(output) as img:
            self.assertEqual(img.getpixel((8, self.BAR_TOP)), (255, 255, 255))
            self.assertAlmostEqual(
                sum(img.getpixel((13, self.BAR_TOP + 2))), sum(BAR_DARK), delta=60
            )

    def test_line_colour_matches_browser_light_theme(self) -> None:
        self._make_window_project(theme="light")
        result, output = self.render()
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        with Image.open(output) as img:
            self.assertEqual(img.getpixel((60, 39)), LINE_LIGHT)


if __name__ == "__main__":
    unittest.main()
