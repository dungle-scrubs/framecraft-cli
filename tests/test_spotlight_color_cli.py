"""CLI subprocess tests for the optional spotlight colour wash.

The surround overlay may blend toward any six-digit colour instead of
black; absent colour keeps today's bytes. Oracles reuse the quadrant source
whose pure channels make the blend arithmetic exact.
"""

from __future__ import annotations

import unittest

from PIL import Image

from tests.test_cli_subprocess import _read_json
from tests.test_spotlight_cli import SpotlightFixture, _make_quadrant_png


class TestSpotlightColorSchema(SpotlightFixture):
    def test_color_renders_and_report_mirrors_uppercased(self) -> None:
        self.create(_make_quadrant_png)
        self.edit(
            spotlight={
                "opacity": 0.5,
                "color": "#ffeedd",
                "regions": [{"x": 0, "y": 0, "width": 4, "height": 2}],
            }
        )
        result, output = self.render()
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        report = _read_json(output.with_suffix(".report.json"))
        self.assertEqual(report["spotlight"]["color"], "#FFEEDD")

    def test_absent_color_report_stays_without_the_key(self) -> None:
        self.create(_make_quadrant_png)
        self.edit(
            spotlight={"opacity": 0.5, "regions": [{"x": 0, "y": 0, "width": 4, "height": 2}]}
        )
        result, output = self.render()
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        report = _read_json(output.with_suffix(".report.json"))
        self.assertNotIn("color", report["spotlight"])

    def test_absent_color_matches_explicit_black_bytes(self) -> None:
        self.create(_make_quadrant_png)
        self.edit(
            spotlight={
                "opacity": 0.5,
                "regions": [{"x": 0, "y": 0, "width": 4, "height": 2}],
            }
        )
        result, first = self.render("implicit.png")
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        self.edit(
            spotlight={
                "opacity": 0.5,
                "color": "#000000",
                "regions": [{"x": 0, "y": 0, "width": 4, "height": 2}],
            }
        )
        result, second = self.render("explicit.png")
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        self.assertEqual(first.read_bytes(), second.read_bytes())

    def test_malformed_color_rejected_with_specific_diagnostics(self) -> None:
        self.create(_make_quadrant_png)
        good = {"x": 0, "y": 0, "width": 4, "height": 2}
        cases: list[tuple[object, str]] = [
            (5, "spotlight.color must be a six-digit #RRGGBB string"),
            ("#FFF", "spotlight.color must be a six-digit #RRGGBB string"),
            ("FFEEDD", "spotlight.color must be a six-digit #RRGGBB string"),
            ("#FFEED", "spotlight.color must be a six-digit #RRGGBB string"),
            ("#FFEEDX", "spotlight.color must be a six-digit #RRGGBB string"),
            (True, "spotlight.color must be a six-digit #RRGGBB string"),
        ]
        for index, (color, word) in enumerate(cases):
            with self.subTest(index=index, color=color):
                self.edit(spotlight={"opacity": 0.5, "color": color, "regions": [good]})
                result, output = self.render(f"bad-{index}.png")
                self.assert_rejected(result, output, word)
        self.edit(spotlight={"opacity": 0.5, "color": "#FFEEDD", "regions": [good], "extra": 1})
        result, output = self.render()
        self.assert_rejected(result, output, "spotlight has unknown fields")


class TestSpotlightColorPixels(SpotlightFixture):
    def test_white_wash_blends_surround_toward_white(self) -> None:
        self.create(_make_quadrant_png)
        self.edit(
            spotlight={
                "opacity": 0.5,
                "color": "#FFFFFF",
                "regions": [{"x": 0, "y": 0, "width": 4, "height": 2}],
            }
        )
        result, output = self.render()
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        with Image.open(output) as img:
            # Clear row: untouched source pixels.
            self.assertEqual(img.getpixel((0, 0)), (255, 0, 0))
            self.assertEqual(img.getpixel((3, 1)), (255, 255, 255))
            # Dimmed bottom half blended toward white at alpha 128:
            # the blue quadrant keeps B at 255 with R and G lifted to 128.
            self.assertEqual(img.getpixel((0, 2)), (128, 128, 255))
            # Bottom-right black quadrant becomes a light grey wash.
            self.assertEqual(img.getpixel((3, 3)), (128, 128, 128))
            self.assertEqual(img.getpixel((2, 2)), (128, 128, 128))

    def test_white_wash_lightens_where_black_dim_darkens(self) -> None:
        self.create(_make_quadrant_png)
        self.edit(
            spotlight={"opacity": 0.55, "regions": [{"x": 0, "y": 0, "width": 1, "height": 1}]}
        )
        result, dark = self.render("dark.png")
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        self.edit(
            spotlight={
                "opacity": 0.55,
                "color": "#FFFFFF",
                "regions": [{"x": 0, "y": 0, "width": 1, "height": 1}],
            }
        )
        result, wash = self.render("wash.png")
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        with Image.open(dark) as dark_img, Image.open(wash) as wash_img:
            dark_px = dark_img.getpixel((1, 0))  # dimmed white quadrant
            wash_px = wash_img.getpixel((1, 0))
            self.assertLess(sum(dark_px), 3 * 255 // 2)
            self.assertGreater(sum(wash_px), 3 * 255 // 2)

    def test_wash_color_works_with_blur(self) -> None:
        self.create(_make_quadrant_png)
        self.edit(
            spotlight={
                "opacity": 0.5,
                "color": "#3366CC",
                "blur_radius": 1.0,
                "regions": [{"x": 0, "y": 0, "width": 2, "height": 2}],
            }
        )
        result, output = self.render()
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        with Image.open(output) as img:
            # Far surround: blurred then blended toward the wash colour; the
            # blue overlay leaves B above R and G everywhere it applies.
            pixel = img.getpixel((3, 3))
            self.assertGreater(pixel[2], pixel[0])
            self.assertGreater(pixel[2], pixel[1])
            # Cleared region keeps the exact source pixel.
            self.assertEqual(img.getpixel((0, 0)), (255, 0, 0))

    def test_full_wash_at_full_opacity_fills_surround_with_colour(self) -> None:
        self.create(_make_quadrant_png)
        self.edit(
            spotlight={
                "opacity": 1,
                "color": "#112233",
                "regions": [{"x": 0, "y": 0, "width": 4, "height": 2}],
            }
        )
        result, output = self.render()
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        with Image.open(output) as img:
            self.assertEqual(img.getpixel((3, 3)), (17, 34, 51))
            self.assertEqual(img.getpixel((0, 0)), (255, 0, 0))


if __name__ == "__main__":
    unittest.main()
