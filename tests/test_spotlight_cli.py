"""CLI subprocess tests for the optional source-anchored spotlight layer.

These tests drive the real CLI seam: exit codes, stderr diagnostics, stdout
JSON, file bytes, independent hashes, and literal pixel oracles computed from
known source pixels and the documented quantization/compositing rules. They
cover C1-C5 of the editable-spotlight ticket.
"""

from __future__ import annotations

import hashlib
import json
import shutil
import tempfile
import unittest
from pathlib import Path

from PIL import Image

from tests.test_cli_subprocess import REPO, _read_json, _run_cli

BASELINE_DIR = REPO / ".evidence" / "spotlight-layer" / "baseline"
PUBLIC_SOURCE = REPO / "evidence" / "images" / "python-search-full.png"


def _make_gradient_png(path: Path, width: int = 8, height: int = 6) -> None:
    """RGB image where pixel (x, y) is (x*20, y*30, x + y)."""
    img = Image.new("RGB", (width, height))
    for y in range(height):
        for x in range(width):
            img.putpixel((x, y), (x * 20, y * 30, x + y))
    img.save(path, "PNG")


def _make_quadrant_png(path: Path) -> None:
    """4x4 RGB image: top-left red, top-right white, bottom-left blue, bottom-right black.

    Pure channels make the dimming arithmetic exact: a black overlay at alpha
    a maps channel 255 to 255 - a and channel 0 to 0.
    """
    img = Image.new("RGB", (4, 4))
    for y in range(4):
        for x in range(4):
            if y < 2:
                color = (255, 0, 0) if x < 2 else (255, 255, 255)
            else:
                color = (0, 0, 255) if x < 2 else (0, 0, 0)
            img.putpixel((x, y), color)
    img.save(path, "PNG")


def _make_semi_rgba_png(path: Path) -> None:
    """4x4 RGBA image uniformly (200, 100, 50, 128)."""
    img = Image.new("RGBA", (4, 4), (200, 100, 50, 128))
    img.save(path, "PNG")


class SpotlightFixture(unittest.TestCase):
    def setUp(self) -> None:
        self._temp = tempfile.TemporaryDirectory(prefix="framecraft-spotlight-")
        self.addCleanup(self._temp.cleanup)
        self.tmp = Path(self._temp.name)
        self.image = self.tmp / "source.png"
        self.project = self.tmp / "proj"

    def create(self, image_factory, brief: str = "Spotlight test") -> Path:
        image = self.tmp / "source.png"
        image_factory(image)
        self.image = image
        result = _run_cli("create", str(image), str(self.project), "--brief", brief, cwd=self.tmp)
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        return self.project

    def edit(self, **updates) -> dict:
        recipe = _read_json(self.project / "recipe.json")
        recipe.update(updates)
        (self.project / "recipe.json").write_text(json.dumps(recipe))
        return recipe

    def render(self, name: str = "out.png"):
        output = self.tmp / name
        result = _run_cli("render", str(self.project), str(output), cwd=self.tmp)
        return result, output

    def assert_rejected(self, result, output: Path, word: str) -> None:
        self.assertEqual(result.returncode, 2, msg=result.stderr)
        self.assertEqual(result.stdout, "")
        self.assertIn("framecraft:", result.stderr)
        self.assertNotIn("Traceback", result.stderr)
        self.assertIn(word, result.stderr)
        self.assertFalse(output.exists())
        self.assertFalse(output.with_suffix(".report.json").exists())


class TestSpotlightSchema(SpotlightFixture):
    """C1: optional opt-in field, exact shape, strict validation, no partial exports."""

    def test_identity_recipe_and_report_omit_spotlight(self) -> None:
        self.create(_make_gradient_png)
        recipe = _read_json(self.project / "recipe.json")
        self.assertNotIn("spotlight", recipe)
        result, output = self.render("plain.png")
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        report = _read_json(output.with_suffix(".report.json"))
        self.assertNotIn("spotlight", report)
        self.assertEqual(report["version"], 1)

    def test_valid_spotlight_renders_and_reports_resolved_object(self) -> None:
        self.create(_make_gradient_png)
        self.edit(
            crop={"x": 0, "y": 0, "width": 8, "height": 6},
            spotlight={"opacity": 0.55, "regions": [{"x": 1, "y": 1, "width": 2, "height": 2}]},
        )
        result, output = self.render()
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        report = _read_json(output.with_suffix(".report.json"))
        self.assertEqual(
            report["spotlight"],
            {"opacity": 0.55, "regions": [{"x": 1, "y": 1, "width": 2, "height": 2}]},
        )

    def test_integer_and_extreme_opacities_accepted(self) -> None:
        self.create(_make_gradient_png)
        for index, opacity in enumerate((0, 1, 1.0, 0.0, 0.55)):
            with self.subTest(opacity=opacity):
                self.edit(
                    spotlight={
                        "opacity": opacity,
                        "regions": [{"x": 1, "y": 1, "width": 2, "height": 2}],
                    }
                )
                result, output = self.render(f"opacity-{index}.png")
                self.assertEqual(result.returncode, 0, msg=result.stderr)
                report = _read_json(output.with_suffix(".report.json"))
                self.assertEqual(report["spotlight"]["opacity"], opacity)

    def test_region_touching_source_edge_is_valid(self) -> None:
        self.create(_make_gradient_png)
        self.edit(
            spotlight={"opacity": 0.5, "regions": [{"x": 6, "y": 4, "width": 2, "height": 2}]}
        )
        result, _ = self.render()
        self.assertEqual(result.returncode, 0, msg=result.stderr)

    def test_malformed_spotlight_fields_rejected_with_specific_diagnostics(self) -> None:
        self.create(_make_gradient_png)
        self.edit(crop={"x": 2, "y": 1, "width": 4, "height": 3})
        good_region = {"x": 3, "y": 2, "width": 2, "height": 1}
        # A JSON number that overflows the parser to infinity is rejected by the
        # opacity finiteness rule, so write it as raw text rather than through
        # json.dumps (which would emit the non-JSON literal Infinity).
        overflow_case = ('"opacity": 1e400', "spotlight.opacity must be a finite number")
        # Arbitrary-precision JSON integers within the parser's digit limit are
        # finite but out of range; they must fail the range diagnostic, not
        # overflow the int-to-float conversion (lead repro: exit 1 traceback).
        huge = 10**400
        cases: list[tuple[object, str]] = [
            (None, "spotlight must be a JSON object"),
            ([], "spotlight must be a JSON object"),
            ("x", "spotlight must be a JSON object"),
            (5, "spotlight must be a JSON object"),
            ({}, "spotlight.opacity"),
            ({"regions": [good_region]}, "spotlight.opacity"),
            ({"opacity": 0.5}, "spotlight.regions"),
            ({"opacity": 0.5, "regions": [], "extra": 1}, "spotlight has unknown fields"),
            ({"opacity": 0.5, "regions": [good_region], "extra": 1}, "unknown fields"),
            ({"opacity": True, "regions": [good_region]}, "spotlight.opacity"),
            ({"opacity": "0.5", "regions": [good_region]}, "spotlight.opacity"),
            ({"opacity": -0.01, "regions": [good_region]}, "spotlight.opacity"),
            ({"opacity": 1.5, "regions": [good_region]}, "spotlight.opacity"),
            ("OVERFLOW", overflow_case[1]),
            (
                {"opacity": huge, "regions": [good_region]},
                "spotlight.opacity must be a finite number between 0 and 1",
            ),
            (
                {"opacity": -huge, "regions": [good_region]},
                "spotlight.opacity must be a finite number between 0 and 1",
            ),
            ({"opacity": 0.5, "regions": {}}, "spotlight.regions"),
            ({"opacity": 0.5, "regions": "r"}, "spotlight.regions"),
            ({"opacity": 0.5, "regions": []}, "spotlight.regions"),
            ({"opacity": 0.5, "regions": [5]}, "spotlight.regions[0] must be a JSON object"),
            (
                {"opacity": 0.5, "regions": [{"x": 0, "y": 0, "width": 1}]},
                "spotlight.regions[0].height",
            ),
            (
                {"opacity": 0.5, "regions": [{"x": 0, "y": 0, "width": 1, "height": 1, "z": 1}]},
                "spotlight.regions[0] has unknown fields",
            ),
            (
                {"opacity": 0.5, "regions": [{"x": True, "y": 0, "width": 1, "height": 1}]},
                "spotlight.regions[0].x",
            ),
            (
                {"opacity": 0.5, "regions": [{"x": 0, "y": 0, "width": 0, "height": 1}]},
                "spotlight.regions[0].width",
            ),
            (
                {"opacity": 0.5, "regions": [{"x": -1, "y": 0, "width": 1, "height": 1}]},
                "spotlight.regions[0].x",
            ),
            (
                {"opacity": 0.5, "regions": [{"x": 7, "y": 0, "width": 2, "height": 1}]},
                "spotlight.regions[0] must lie fully inside source",
            ),
            (
                {"opacity": 0.5, "regions": [{"x": 0, "y": 5, "width": 1, "height": 2}]},
                "spotlight.regions[0] must lie fully inside source",
            ),
        ]
        for index, (spotlight, word) in enumerate(cases):
            with self.subTest(index=index, spotlight=spotlight):
                if spotlight == "OVERFLOW":
                    self.edit(spotlight={"opacity": 0.5, "regions": [good_region]})
                    raw = (self.project / "recipe.json").read_text()
                    (self.project / "recipe.json").write_text(
                        raw.replace('"opacity": 0.5', '"opacity": 1e400')
                    )
                    result, output = self.render()
                    self.assert_rejected(result, output, word)
                    continue
                self.edit(spotlight=spotlight)
                result, output = self.render()
                self.assert_rejected(result, output, word)
                self.assertEqual(_read_json(self.project / "recipe.json")["spotlight"], spotlight)

    def test_duplicate_keys_inside_spotlight_rejected(self) -> None:
        self.create(_make_gradient_png)
        recipe_text = (self.project / "recipe.json").read_text()
        tampered = recipe_text[:-2] + (
            ', "spotlight": {"opacity": 0.5, "opacity": 0.6, '
            '"regions": [{"x": 1, "y": 1, "width": 2, "height": 2}]}}'
        )
        (self.project / "recipe.json").write_text(tampered)
        result, output = self.render()
        self.assert_rejected(result, output, "duplicate")

    def test_all_regions_hidden_by_crop_rejected(self) -> None:
        self.create(_make_gradient_png)
        self.edit(crop={"x": 2, "y": 1, "width": 4, "height": 3})
        cases = [
            # Sharing only an edge with the crop is not a positive-area overlap.
            [{"x": 6, "y": 0, "width": 2, "height": 2}],
            [{"x": 0, "y": 4, "width": 2, "height": 2}],
            # Wholly outside the crop but inside the source.
            [{"x": 0, "y": 0, "width": 1, "height": 1}],
            # Two hidden regions still fail; one visible region elsewhere passes.
            [{"x": 0, "y": 0, "width": 1, "height": 1}, {"x": 7, "y": 5, "width": 1, "height": 1}],
        ]
        for index, regions in enumerate(cases):
            with self.subTest(index=index, regions=regions):
                self.edit(spotlight={"opacity": 0.5, "regions": regions})
                result, output = self.render()
                self.assert_rejected(result, output, "intersect")
        self.edit(
            spotlight={
                "opacity": 0.5,
                "regions": [
                    {"x": 0, "y": 0, "width": 1, "height": 1},
                    {"x": 3, "y": 2, "width": 1, "height": 1},
                ],
            }
        )
        result, _ = self.render()
        self.assertEqual(result.returncode, 0, msg=result.stderr)


class TestSpotlightPixels(SpotlightFixture):
    """C2: literal pixel oracles for clear union, dimming, clipping, and padding."""

    def _assert_grid(self, output: Path, expected: list[list[tuple[int, int, int]]]) -> None:
        with Image.open(output) as img:
            self.assertEqual(img.mode, "RGB")
            self.assertEqual(img.size, (len(expected[0]), len(expected)))
            for y, row in enumerate(expected):
                for x, pixel in enumerate(row):
                    self.assertEqual(img.getpixel((x, y)), pixel, (x, y))

    def test_single_region_clear_union_and_exact_dimming(self) -> None:
        self.create(_make_quadrant_png)
        self.edit(
            padding=2,
            background="#112233",
            spotlight={"opacity": 0.5, "regions": [{"x": 2, "y": 0, "width": 2, "height": 2}]},
        )
        result, output = self.render()
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        bg = (17, 34, 51)
        clear_white = (255, 255, 255)
        dim_red = (127, 0, 0)
        dim_blue = (0, 0, 127)
        dim_black = (0, 0, 0)
        grid = []
        for y in range(8):
            row = []
            for x in range(8):
                in_pane = 2 <= x < 6 and 2 <= y < 6
                if not in_pane:
                    row.append(bg)
                elif x >= 4 and y < 4:
                    row.append(clear_white)  # cleared region: top-right quadrant
                elif y < 4:
                    row.append(dim_red)  # top-left quadrant dimmed
                elif x < 4:
                    row.append(dim_blue)  # bottom-left quadrant dimmed
                else:
                    row.append(dim_black)  # bottom-right quadrant dimmed
            grid.append(row)
        self._assert_grid(output, grid)

    def test_opacity_quantized_once_with_half_up_rounding(self) -> None:
        self.create(_make_quadrant_png)
        self.edit(
            spotlight={"opacity": 0.55, "regions": [{"x": 0, "y": 0, "width": 1, "height": 1}]}
        )
        result, output = self.render()
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        # alpha = int(0.55 * 255 + 0.5) = int(140.25 + 0.5) = 140; 255 -> 115.
        # Truncation instead of half-up rounding would give alpha 140 anyway;
        # opacity 0.5 in the single-region test pins alpha 128 vs a truncated 127.
        with Image.open(output) as img:
            self.assertEqual(img.getpixel((1, 0)), (115, 0, 0))  # dimmed red
            self.assertEqual(img.getpixel((2, 0)), (115, 115, 115))  # dimmed white
            self.assertEqual(img.getpixel((0, 0)), (255, 0, 0))  # cleared

    def test_overlapping_regions_clear_union_of_half_open_rectangles(self) -> None:
        self.create(_make_gradient_png)
        self.edit(
            spotlight={
                "opacity": 1.0,
                "regions": [
                    {"x": 1, "y": 1, "width": 3, "height": 2},
                    {"x": 3, "y": 2, "width": 3, "height": 2},
                ],
            }
        )
        result, output = self.render()
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        with Image.open(self.image) as source:
            with Image.open(output) as img:
                for y in range(6):
                    for x in range(8):
                        in_a = 1 <= x < 4 and 1 <= y < 3
                        in_b = 3 <= x < 6 and 2 <= y < 4
                        if in_a or in_b:
                            self.assertEqual(img.getpixel((x, y)), source.getpixel((x, y)), (x, y))
                        else:
                            self.assertEqual(img.getpixel((x, y)), (0, 0, 0), (x, y))

    def test_one_pixel_region_clears_exactly_one_pixel(self) -> None:
        self.create(_make_gradient_png)
        self.edit(
            spotlight={"opacity": 1.0, "regions": [{"x": 4, "y": 2, "width": 1, "height": 1}]}
        )
        result, output = self.render()
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        with Image.open(output) as img:
            for y in range(6):
                for x in range(8):
                    if (x, y) == (4, 2):
                        self.assertEqual(img.getpixel((x, y)), (80, 60, 6))
                    else:
                        self.assertEqual(img.getpixel((x, y)), (0, 0, 0), (x, y))

    def test_nonzero_crop_origin_translates_source_coordinates(self) -> None:
        self.create(_make_gradient_png)
        self.edit(
            crop={"x": 2, "y": 1, "width": 4, "height": 3},
            padding=1,
            background="#FFFFFF",
            spotlight={"opacity": 1.0, "regions": [{"x": 3, "y": 2, "width": 2, "height": 1}]},
        )
        result, output = self.render()
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        white = (255, 255, 255)
        black = (0, 0, 0)
        grid = []
        for y in range(5):
            row = []
            for x in range(6):
                if not (1 <= x < 5 and 1 <= y < 4):
                    row.append(white)
                elif (x, y) == (2, 2):
                    row.append((60, 60, 5))  # source (3, 2), cleared
                elif (x, y) == (3, 2):
                    row.append((80, 60, 6))  # source (4, 2), cleared
                else:
                    row.append(black)
            grid.append(row)
        self._assert_grid(output, grid)

    def test_partially_clipped_region_clips_to_crop(self) -> None:
        self.create(_make_gradient_png)
        self.edit(
            crop={"x": 2, "y": 1, "width": 4, "height": 3},
            spotlight={
                "opacity": 1.0,
                "regions": [
                    {"x": 1, "y": 2, "width": 2, "height": 1},  # extends left of crop
                    {"x": 5, "y": 1, "width": 2, "height": 1},  # extends right of crop
                ],
            },
        )
        result, output = self.render()
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        with Image.open(output) as img:
            self.assertEqual(img.getpixel((0, 1)), (40, 60, 4))  # source (2, 2)
            self.assertEqual(img.getpixel((1, 1)), (0, 0, 0))
            self.assertEqual(img.getpixel((3, 0)), (100, 30, 6))  # source (5, 1)
            self.assertEqual(img.getpixel((2, 0)), (0, 0, 0))
        # Same clipped regions with padding=1 and the default white background:
        # a literal full-grid oracle pins the clipped clear rectangles inside
        # the pane and the untouched white padding ring around them.
        self.edit(padding=1)
        result, padded = self.render("clipped-padded.png")
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        white = (255, 255, 255)
        black = (0, 0, 0)
        self._assert_grid(
            padded,
            [
                [white] * 6,
                [white, black, black, black, (100, 30, 6), white],
                [white, (40, 60, 4), black, black, black, white],
                [white, black, black, black, black, white],
                [white] * 6,
            ],
        )

    def test_hidden_region_stays_anchored_until_crop_revision_reveals_it(self) -> None:
        self.create(_make_gradient_png)
        self.edit(
            crop={"x": 2, "y": 1, "width": 4, "height": 3},
            spotlight={
                "opacity": 1.0,
                "regions": [
                    {"x": 3, "y": 2, "width": 2, "height": 1},
                    {"x": 6, "y": 4, "width": 2, "height": 2},
                ],
            },
        )
        result, first = self.render("anchored-1.png")
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        with Image.open(first) as img:
            self.assertEqual(img.size, (4, 3))
            self.assertEqual(img.getpixel((1, 1)), (60, 60, 5))  # visible region
            self.assertEqual(img.getpixel((3, 2)), (0, 0, 0))  # hidden region absent
        self.edit(
            crop={"x": 4, "y": 2, "width": 4, "height": 4},
            padding=2,
            background="#EDF2F7",
            spotlight={
                "opacity": 1.0,
                "regions": [
                    {"x": 3, "y": 2, "width": 2, "height": 1},  # now clipped by new crop
                    {"x": 6, "y": 4, "width": 2, "height": 2},
                ],
            },
        )
        result, second = self.render("anchored-2.png")
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        with Image.open(second) as img:
            self.assertEqual(img.size, (8, 8))
            # Region {3,2,2,1} intersects crop [4,8)x[2,6) at source x=4 only.
            self.assertEqual(img.getpixel((2, 2)), (80, 60, 6))  # source (4, 2)
            self.assertEqual(img.getpixel((3, 2)), (0, 0, 0))  # source (5, 2) dimmed
            # Anchored region now fully visible at padding + (6-4, 4-2).
            self.assertEqual(img.getpixel((4, 4)), (120, 120, 10))  # source (6, 4)
            self.assertEqual(img.getpixel((5, 5)), (140, 150, 12))  # source (7, 5)
            self.assertEqual(img.getpixel((3, 3)), (0, 0, 0))  # source (5, 3) dimmed
            self.assertEqual(img.getpixel((0, 0)), (237, 242, 247))  # padding untouched

    def test_opacity_zero_preserves_every_pixel(self) -> None:
        self.create(_make_gradient_png)
        self.edit(crop={"x": 2, "y": 1, "width": 4, "height": 3}, padding=2)
        result, plain = self.render("zero-plain.png")
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        self.edit(
            spotlight={
                "opacity": 0,
                "regions": [{"x": 3, "y": 2, "width": 2, "height": 1}],
            }
        )
        result, dimmed = self.render("zero-spot.png")
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        self.assertEqual(dimmed.read_bytes(), plain.read_bytes())
        report = _read_json(dimmed.with_suffix(".report.json"))
        self.assertEqual(report["spotlight"]["opacity"], 0)

    def test_opacity_one_blacks_only_the_surround(self) -> None:
        self.create(_make_quadrant_png)
        self.edit(
            padding=2,
            background="#112233",
            spotlight={"opacity": 1, "regions": [{"x": 0, "y": 0, "width": 4, "height": 2}]},
        )
        result, output = self.render()
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        with Image.open(output) as img:
            for y in range(8):
                for x in range(8):
                    in_pane = 2 <= x < 6 and 2 <= y < 6
                    if not in_pane:
                        self.assertEqual(img.getpixel((x, y)), (17, 34, 51), (x, y))
                    elif y < 4:
                        source = (255, 0, 0) if x < 4 else (255, 255, 255)
                        self.assertEqual(img.getpixel((x, y)), source, (x, y))
                    else:
                        self.assertEqual(img.getpixel((x, y)), (0, 0, 0), (x, y))

    def test_rgba_source_composites_once_before_dimming(self) -> None:
        self.create(_make_semi_rgba_png)
        self.edit(
            padding=1,
            background="#14283C",
            spotlight={"opacity": 0.5, "regions": [{"x": 0, "y": 0, "width": 2, "height": 4}]},
        )
        result, output = self.render()
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        # (200,100,50,128) over #14283C composites once to (110,70,55).
        # Dimming at alpha 128 maps each channel c to round(c * 127 / 255).
        composited = (110, 70, 55)
        dimmed = (55, 35, 27)
        with Image.open(output) as img:
            for y in range(6):
                for x in range(6):
                    if not (1 <= x < 5 and 1 <= y < 5):
                        self.assertEqual(img.getpixel((x, y)), (20, 40, 60), (x, y))
                    elif x < 3:
                        self.assertEqual(img.getpixel((x, y)), composited, (x, y))
                    else:
                        self.assertEqual(img.getpixel((x, y)), dimmed, (x, y))


class TestSpotlightProvenance(SpotlightFixture):
    """C3: report values, independent hashes, determinism, move, and the baseline oracle."""

    def test_full_report_with_independent_hashes_and_no_path_or_brief(self) -> None:
        self.create(_make_gradient_png)
        recipe = self.edit(
            crop={"x": 2, "y": 1, "width": 4, "height": 3},
            padding=2,
            background="#aabbcc",
            spotlight={
                "opacity": 0.55,
                "regions": [
                    {"x": 3, "y": 2, "width": 2, "height": 1},
                    {"x": 6, "y": 4, "width": 2, "height": 2},
                ],
            },
        )
        recipe_bytes = (self.project / "recipe.json").read_bytes()
        result, output = self.render()
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        expected = {
            "version": 1,
            "source_sha256": hashlib.sha256(self.image.read_bytes()).hexdigest(),
            "recipe_sha256": hashlib.sha256(recipe_bytes).hexdigest(),
            "output_sha256": hashlib.sha256(output.read_bytes()).hexdigest(),
            "source_size": [8, 6],
            "crop": recipe["crop"],
            "padding": 2,
            "background": "#AABBCC",
            "output_size": [8, 7],
            "scale": 1,
            "content_review": "not_performed",
            "purpose_review": "not_performed",
            "spotlight": {
                "opacity": 0.55,
                "regions": [
                    {"x": 3, "y": 2, "width": 2, "height": 1},
                    {"x": 6, "y": 4, "width": 2, "height": 2},
                ],
            },
        }
        report = _read_json(output.with_suffix(".report.json"))
        self.assertEqual(report, expected)
        self.assertEqual(json.loads(result.stdout), expected)
        self.assertNotIn("brief", report)
        self.assertNotIn("path", json.dumps(report))
        self.assertEqual((self.project / "recipe.json").read_bytes(), recipe_bytes)
        self.assertEqual((self.project / "source").read_bytes(), self.image.read_bytes())

    def test_repeat_render_and_project_move_are_identical(self) -> None:
        self.create(_make_gradient_png)
        self.edit(
            spotlight={"opacity": 0.55, "regions": [{"x": 2, "y": 2, "width": 3, "height": 2}]}
        )
        result, first = self.render("r1.png")
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        result, second = self.render("r2.png")
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        self.assertEqual(first.read_bytes(), second.read_bytes())
        self.assertEqual(
            first.with_suffix(".report.json").read_bytes(),
            second.with_suffix(".report.json").read_bytes(),
        )
        moved = self.tmp / "elsewhere" / "proj"
        moved.parent.mkdir()
        shutil.move(str(self.project), str(moved))
        self.project = moved
        result, third = self.render("r3.png")
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        self.assertEqual(third.read_bytes(), first.read_bytes())
        self.assertEqual(
            third.with_suffix(".report.json").read_bytes(),
            first.with_suffix(".report.json").read_bytes(),
        )

    def test_no_effect_render_matches_retained_baseline_bytes(self) -> None:
        self.image = self.tmp / "python-search-full.png"
        shutil.copyfile(PUBLIC_SOURCE, self.image)
        result = _run_cli(
            "create", str(self.image), str(self.project), "--brief", "baseline", cwd=self.tmp
        )
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        recipe_bytes = (BASELINE_DIR / "baseline.recipe.json").read_bytes()
        (self.project / "recipe.json").write_bytes(recipe_bytes)
        result, output = self.render("baseline-fresh.png")
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        baseline_png = (BASELINE_DIR / "baseline.png").read_bytes()
        self.assertEqual(output.read_bytes(), baseline_png)
        report = _read_json(output.with_suffix(".report.json"))
        self.assertEqual(report["output_sha256"], hashlib.sha256(baseline_png).hexdigest())
        self.assertNotIn("spotlight", report)


if __name__ == "__main__":
    unittest.main()
