"""CLI subprocess tests for the read-only `framecraft colors` command.

`colors` prints colour facts of the cropped, redacted pane: the N most
common colours after quantizing each channel to its top 4 bits, the
reported hex being the bucket mean rounded per channel, plus the same
summary (top 4) over the outermost 4 pixel ring. Exact shares on a
synthetic source, bucketing of near colours, edge colours and read-only
behaviour, with no production summary code imported.
"""

from __future__ import annotations

import hashlib
import json
import unittest
from pathlib import Path

from PIL import Image

from tests.test_cli_subprocess import _run_cli
from tests.test_spotlight_cli import SpotlightFixture

RED = (255, 0, 0)
GREEN = (0, 128, 0)
BLUE = (0, 0, 255)
GRAY = (128, 128, 128)


def _make_three_colour_png(path: Path) -> None:
    """A 10x10 source: 50 red, 30 green and 20 blue pixels."""
    img = Image.new("RGB", (10, 10))
    for y in range(10):
        for x in range(10):
            index = y * 10 + x
            img.putpixel((x, y), RED if index < 50 else GREEN if index < 80 else BLUE)
    img.save(path, "PNG")


def _make_ring_png(path: Path) -> None:
    """A 14x14 source: a 4 px blue ring around a red centre."""
    img = Image.new("RGB", (14, 14), BLUE)
    for y in range(4, 10):
        for x in range(4, 10):
            img.putpixel((x, y), RED)
    img.save(path, "PNG")


def _make_near_colour_png(path: Path) -> None:
    """A 4x1 source of near colours that share one 4-bit bucket."""
    img = Image.new("RGB", (4, 1))
    img.putpixel((0, 0), (240, 0, 0))
    img.putpixel((1, 0), (240, 0, 0))
    img.putpixel((2, 0), (240, 0, 0))
    img.putpixel((3, 0), (255, 15, 10))
    img.save(path, "PNG")


def _channel_linear(value: int) -> float:
    """The sRGB channel linearization the command documents."""
    ratio = value / 255
    if ratio <= 0.04045:
        return ratio / 12.92
    return ((ratio + 0.055) / 1.055) ** 2.4


def _luminance(rgb: tuple[int, int, int]) -> float:
    return round(
        0.2126 * _channel_linear(rgb[0])
        + 0.7152 * _channel_linear(rgb[1])
        + 0.0722 * _channel_linear(rgb[2]),
        4,
    )


class TestColorsCli(SpotlightFixture):
    def colors(self, *args: str):
        return _run_cli("colors", str(self.project), *args, cwd=self.tmp)

    def test_three_colour_source_reports_exact_shares_and_luminances(self) -> None:
        self.create(_make_three_colour_png)
        result = self.colors()
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        facts = json.loads(result.stdout)
        self.assertEqual(facts["scope"], "redacted_crop")
        self.assertEqual(facts["pixel_count"], 100)
        self.assertEqual(
            facts["colors"],
            [
                {"hex": "#FF0000", "share": 0.5, "luminance": 0.2126},
                {"hex": "#008000", "share": 0.3, "luminance": _luminance((0, 128, 0))},
                {"hex": "#0000FF", "share": 0.2, "luminance": 0.0722},
            ],
        )
        self.assertEqual(
            facts["source_sha256"], hashlib.sha256(self.image.read_bytes()).hexdigest()
        )
        self.assertEqual(
            facts["recipe_sha256"],
            hashlib.sha256((self.project / "recipe.json").read_bytes()).hexdigest(),
        )

    def test_equal_shares_sort_by_hex_ascending(self) -> None:
        # A 2x1 source: one blue and one red pixel share a 0.5 share, so
        # the tie sorts by hex ascending.
        img = Image.new("RGB", (2, 1))
        img.putpixel((0, 0), RED)
        img.putpixel((1, 0), BLUE)
        img.save(self.tmp / "tie.png")
        result = _run_cli(
            "create", str(self.tmp / "tie.png"), str(self.project), "--brief", "b", cwd=self.tmp
        )
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        facts = json.loads(self.colors().stdout)
        self.assertEqual([entry["hex"] for entry in facts["colors"]], ["#0000FF", "#FF0000"])

    def test_near_colours_share_one_bucket_and_the_hex_is_the_mean(self) -> None:
        self.create(_make_near_colour_png)
        facts = json.loads(self.colors().stdout)
        # All four pixels quantize to bucket (15, 0, 0); the mean channels
        # are (243.75, 3.75, 2.5), rounded half up to (244, 4, 3).
        self.assertEqual(
            facts["colors"],
            [{"hex": "#F40403", "share": 1.0, "luminance": _luminance((244, 4, 3))}],
        )

    def test_edge_colours_summarize_the_outermost_four_pixel_ring(self) -> None:
        self.create(_make_ring_png)
        facts = json.loads(self.colors().stdout)
        # The 14x14 crop has 196 pixels: 36 red and 160 blue. The ring of
        # the outermost 4 px covers every blue pixel and no red one.
        self.assertEqual(facts["pixel_count"], 196)
        self.assertEqual(facts["colors"][0]["hex"], "#0000FF")
        self.assertEqual(facts["colors"][0]["share"], round(160 / 196, 4))
        self.assertEqual(
            facts["edge_colors"], [{"hex": "#0000FF", "share": 1.0, "luminance": 0.0722}]
        )

    def test_edge_ring_of_a_small_crop_is_the_whole_crop(self) -> None:
        self.create(_make_near_colour_png)
        facts = json.loads(self.colors().stdout)
        self.assertEqual(len(facts["edge_colors"]), 1)
        self.assertEqual(facts["edge_colors"][0]["share"], 1.0)

    def test_count_limits_colors_and_the_default_is_eight(self) -> None:
        # A 3x3 grid of nine distinct colours: the default reports eight,
        # and --count 1 reports only the most common.
        img = Image.new("RGB", (3, 3))
        for y in range(3):
            for x in range(3):
                img.putpixel((x, y), (x * 40, y * 40, 10))
        img.save(self.tmp / "many.png")
        result = _run_cli(
            "create", str(self.tmp / "many.png"), str(self.project), "--brief", "b", cwd=self.tmp
        )
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        self.assertEqual(len(json.loads(self.colors().stdout)["colors"]), 8)
        self.assertEqual(len(json.loads(self.colors("--count", "1").stdout)["colors"]), 1)

    def test_count_bounds_and_types_reject(self) -> None:
        self.create(_make_three_colour_png)
        for bad in ("0", "33", "-1"):
            with self.subTest(count=bad):
                result = self.colors("--count", bad)
                self.assertEqual(result.returncode, 2)
                self.assertIn("count must be an integer from 1 through 32", result.stderr)
                self.assertNotIn("Traceback", result.stderr)
        result = self.colors("--count", "x")
        self.assertEqual(result.returncode, 2)

    def test_crop_scopes_the_summary_and_redaction_replaces_pixels(self) -> None:
        # A 20x10 source: the right half red, the left half gray with a
        # magenta block the recipe redacts away before the summary reads.
        img = Image.new("RGB", (20, 10), GRAY)
        for y in range(10):
            for x in range(10, 20):
                img.putpixel((x, y), RED)
        for y in range(4, 6):
            for x in range(2, 5):
                img.putpixel((x, y), (255, 0, 255))
        img.save(self.tmp / "mixed.png")
        result = _run_cli(
            "create", str(self.tmp / "mixed.png"), str(self.project), "--brief", "b", cwd=self.tmp
        )
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        self.edit(
            crop={"x": 0, "y": 0, "width": 20, "height": 10},
            redactions=[
                {"x": 2, "y": 4, "width": 3, "height": 2, "mode": "fill", "color": "#1E1A16"}
            ],
        )
        facts = json.loads(self.colors().stdout)
        self.assertEqual(facts["pixel_count"], 200)
        hexes = [entry["hex"] for entry in facts["colors"]]
        self.assertIn("#FF0000", hexes)
        self.assertIn("#808080", hexes)
        self.assertIn("#1E1A16", hexes)  # the redaction fill shows
        self.assertNotIn("#FF00FF", hexes)  # the replaced magenta never does
        self.assertNotIn((255, 0, 255), [tuple(entry.values()) for entry in facts["colors"]])
        # A crop of only the red half reports red alone.
        self.edit(crop={"x": 10, "y": 0, "width": 10, "height": 10})
        facts = json.loads(self.colors().stdout)
        self.assertEqual(facts["pixel_count"], 100)
        self.assertEqual(facts["colors"][0], {"hex": "#FF0000", "share": 1.0, "luminance": 0.2126})

    def test_command_is_read_only_and_verifies_the_source(self) -> None:
        self.create(_make_three_colour_png)
        recipe_bytes = (self.project / "recipe.json").read_bytes()
        source_bytes = self.image.read_bytes()
        result = self.colors()
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        self.assertEqual((self.project / "recipe.json").read_bytes(), recipe_bytes)
        self.assertEqual((self.project / "source").read_bytes(), source_bytes)
        self.assertEqual(sorted(p.name for p in self.tmp.iterdir() if "out" in p.name), [])
        # A tampered source refuses exactly like render.
        (self.project / "source").write_bytes(b"tampered")
        result = self.colors()
        self.assertEqual(result.returncode, 2)
        self.assertIn("integrity", result.stderr.lower())

    def test_missing_project_rejects_with_one_line(self) -> None:
        result = _run_cli("colors", str(self.tmp / "absent"), cwd=self.tmp)
        self.assertEqual(result.returncode, 2)
        self.assertIn("framecraft:", result.stderr)
        self.assertNotIn("Traceback", result.stderr)


if __name__ == "__main__":
    unittest.main()
