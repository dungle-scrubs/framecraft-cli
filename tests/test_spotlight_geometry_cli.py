"""Exact pixel-center focus geometry through the real CLI, not a drawing backend."""

from __future__ import annotations

import unittest

from PIL import Image

from tests.test_spotlight_cli import SpotlightFixture
from tests.test_spotlight_effects_cli import _make_uniform_png

WHITE = (255, 255, 255)
BLACK = (0, 0, 0)


def contains(region: dict, sx: int, sy: int) -> bool:
    """Independent point-in-shape oracle using distances, never scanline spans."""
    x, y = sx - region["x"], sy - region["y"]
    w, h = region["width"], region["height"]
    if not (0 <= x < w and 0 <= y < h):
        return False
    r = region.get("corner_radius", 0)
    dx = max(2 * r - (2 * x + 1), 0, 2 * x + 1 - 2 * (w - r))
    dy = max(2 * r - (2 * y + 1), 0, 2 * y + 1 - 2 * (h - r))
    return dx * dx + dy * dy <= 4 * r * r


class TestExactRoundedGeometry(SpotlightFixture):
    def assert_oracle(self, image, regions, crop, padding=0):
        for y in range(image.height):
            for x in range(image.width):
                sx, sy = x - padding + crop["x"], y - padding + crop["y"]
                in_pane = (
                    padding <= x < image.width - padding and padding <= y < image.height - padding
                )
                expected = (
                    WHITE
                    if not in_pane or any(contains(region, sx, sy) for region in regions)
                    else BLACK
                )
                self.assertEqual(image.getpixel((x, y)), expected, (sx, sy))

    def check_near_limit(self, width, height, low, high, sample_x):
        self.create(lambda p: _make_uniform_png(p, WHITE, width, height))
        crop = {"x": 0, "y": 0, "width": width, "height": height}
        pixels = []
        for radius in (low, high):
            region = dict(crop, corner_radius=radius)
            self.edit(spotlight={"opacity": 1, "regions": [region]})
            result, output = self.render(f"radius-{radius}.png")
            self.assertEqual(result.returncode, 0, result.stderr)
            with Image.open(output) as image:
                # These literal pixels distinguish adjacent accepted radii.
                self.assertEqual(image.getpixel((sample_x, 0)), WHITE if radius == low else BLACK)
                self.assertEqual(image.getpixel((0, 0)), BLACK)
                self.assertEqual(image.getpixel((width // 2, height // 2)), WHITE)
                self.assert_oracle(image, [region], crop)
                pixels.append(image.tobytes())
        self.assertNotEqual(*pixels)

    def test_10_square_radii_4_and_5_are_distinct(self):
        self.check_near_limit(10, 10, 4, 5, 2)

    def test_406_by_40_radii_19_and_20_are_distinct(self):
        self.check_near_limit(406, 40, 19, 20, 15)

    def test_odd_tiny_and_zero_match_point_oracle(self):
        self.create(lambda p: _make_uniform_png(p, WHITE, 11, 9))
        crop = {"x": 0, "y": 0, "width": 11, "height": 9}
        for index, (w, h, r) in enumerate(((9, 7, 3), (3, 3, 1), (2, 2, 1), (1, 1, 0), (7, 5, 0))):
            with self.subTest(size=(w, h), radius=r):
                region = {"x": 1, "y": 1, "width": w, "height": h, "corner_radius": r}
                self.edit(spotlight={"opacity": 1, "regions": [region]})
                result, output = self.render(f"tiny-{index}.png")
                self.assertEqual(result.returncode, 0, result.stderr)
                with Image.open(output) as image:
                    self.assert_oracle(image, [region], crop)

    def test_clipped_union_and_padding_match_point_oracle(self):
        self.create(lambda p: _make_uniform_png(p, WHITE, 20, 18))
        regions = [
            {"x": 2, "y": 2, "width": 10, "height": 10, "corner_radius": 4},
            {"x": 8, "y": 6, "width": 9, "height": 9, "corner_radius": 4},
        ]
        for index, crop in enumerate(
            (
                {"x": 4, "y": 3, "width": 14, "height": 13},
                {"x": 1, "y": 8, "width": 17, "height": 8},
            )
        ):
            self.edit(crop=crop, padding=2, spotlight={"opacity": 1, "regions": regions})
            result, output = self.render(f"clipped-{index}.png")
            self.assertEqual(result.returncode, 0, result.stderr)
            with Image.open(output) as image:
                self.assert_oracle(image, regions, crop, padding=2)


if __name__ == "__main__":
    unittest.main()
