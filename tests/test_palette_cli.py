"""CLI subprocess tests for the read-only target-aware palette-facts command.

These tests drive the real CLI seam with independent oracles: exit codes,
stderr diagnostics, stdout JSON, project-tree snapshots, and pixel colors
hand-derived from the documented composite rules (alpha composited once over
the background, opacity-1 spotlight dimming to black, padding never sampled)
and the documented arrow guide (legacy straight segment, styled derived shaft
ending at the rigid head base plus the head axis). Expected contrast values
come from a test-local sRGB luminance implementation, never from the palette
module. No production sampler feeds the expected positions: the straight-guide
expected columns are recomputed here from the documented algorithm.
"""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
import unittest
from pathlib import Path

from PIL import Image

from tests.test_arrows_cli import _make_gray_png
from tests.test_cli_subprocess import REPO, _read_json, _run_cli
from tests.test_styled_arrows_cli import StyledArrowFixture, _style

ASSET = REPO / "framecraft" / "assets" / "tapered-v1.svg"
GRAY = (100, 150, 200)
GRAY_HEX = "#6496C8"
BLUE = (46, 90, 172)
BLUE_HEX = "#2E5AAC"
RED = (229, 72, 77)


def _linear(channel: int) -> float:
    ratio = channel / 255.0
    if ratio <= 0.04045:
        return ratio / 12.92
    return ((ratio + 0.055) / 1.055) ** 2.4


def _luminance(rgb: tuple[int, int, int]) -> float:
    return 0.2126 * _linear(rgb[0]) + 0.7152 * _linear(rgb[1]) + 0.0722 * _linear(rgb[2])


def _contrast(a: tuple[int, int, int], b: tuple[int, int, int]) -> float:
    lighter = max(_luminance(a), _luminance(b))
    darker = min(_luminance(a), _luminance(b))
    return (lighter + 0.05) / (darker + 0.05)


def _hex(rgb: tuple[int, int, int]) -> str:
    return "#{:02X}{:02X}{:02X}".format(*rgb)


def _make_marker_png(
    path: Path,
    width: int,
    height: int,
    base: tuple[int, int, int],
    markers: list[tuple[int, int, int, int, tuple[int, int, int]]],
) -> None:
    """Solid base color plus axis-aligned marker rectangles (half-open boxes)."""
    img = Image.new("RGB", (width, height), base)
    for x0, y0, x1, y1, color in markers:
        for y in range(y0, y1):
            for x in range(x0, x1):
                img.putpixel((x, y), color)
    img.save(path, "PNG")


def _straight_sample_columns(tail_x: int, tip_x: int, steps: int = 64) -> list[int]:
    """Documented straight-guide sample columns, recomputed independently.

    Positions are tail + i/steps of the distance, rounded half up.
    """
    import math

    return [math.floor(tail_x + (tip_x - tail_x) * i / steps + 0.5) for i in range(steps + 1)]


class PaletteFixture(StyledArrowFixture):
    def palette(self, *args: str):
        return _run_cli("palette", str(self.project), *args, cwd=self.tmp)

    def palette_json(self, *args: str) -> dict:
        result = self.palette(*args)
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        self.assertEqual(result.stderr, "")
        return json.loads(result.stdout)

    def project_state(self) -> dict:
        return {
            entry.name: (entry.read_bytes() if entry.is_file() else b"<dir>")
            for entry in sorted(self.project.iterdir())
        }


class TestPaletteCommand(PaletteFixture):
    """C1: both forms of the command, exact output shape, read-only, rejections."""

    def test_default_candidate_and_exact_output_shape(self) -> None:
        self.create(lambda p: _make_gray_png(p, width=430, height=220))
        self.edit_styled(_style(), tail=(60, 110), tip=(370, 110))
        facts = self.palette_json("--arrow", "0")
        self.assertEqual(
            list(facts),
            [
                "version",
                "source_sha256",
                "recipe_sha256",
                "template_sha256",
                "arrow_index",
                "candidate_color",
                "sampling",
                "path_palette",
                "other_path_sample_count",
                "target_palette",
                "path_min_contrast",
                "target_min_contrast",
            ],
        )
        self.assertEqual(facts["version"], 1)
        self.assertEqual(facts["arrow_index"], 0)
        self.assertEqual(facts["candidate_color"], "#E5484D")
        self.assertEqual(
            list(facts["sampling"]),
            [
                "scope",
                "path_steps",
                "path_geometry",
                "lateral_offset",
                "target_radius",
                "pixel_rounding",
                "path_sample_count",
                "target_sample_count",
                "target_visible",
            ],
        )
        self.assertEqual(
            facts["sampling"],
            {
                "scope": "visible_pre_arrow_composite",
                "path_steps": 64,
                "path_geometry": "renderer_centerline",
                "lateral_offset": 6,
                "target_radius": 4,
                "pixel_rounding": "nearest_half_up",
                "path_sample_count": facts["sampling"]["path_sample_count"],
                "target_sample_count": facts["sampling"]["target_sample_count"],
                "target_visible": True,
            },
        )
        self.assertGreater(facts["sampling"]["path_sample_count"], 0)
        self.assertEqual(facts["sampling"]["target_sample_count"], 81)
        self.assertEqual(
            facts["path_palette"],
            [{"color": GRAY_HEX, "count": facts["sampling"]["path_sample_count"]}],
        )
        self.assertEqual(facts["other_path_sample_count"], 0)
        self.assertEqual(facts["target_palette"], [{"color": GRAY_HEX, "count": 81}])
        self.assertAlmostEqual(facts["path_min_contrast"], _contrast(RED, GRAY), places=9)
        self.assertAlmostEqual(facts["target_min_contrast"], _contrast(RED, GRAY), places=9)

    def test_provenance_hashes_are_actual_bytes(self) -> None:
        self.create(lambda p: _make_gray_png(p, width=430, height=220))
        self.edit_styled(_style(), tail=(60, 110), tip=(370, 110))
        styled = self.palette_json("--arrow", "0")
        self.assertEqual(
            styled["source_sha256"],
            hashlib.sha256((self.project / "source").read_bytes()).hexdigest(),
        )
        self.assertEqual(
            styled["recipe_sha256"],
            hashlib.sha256((self.project / "recipe.json").read_bytes()).hexdigest(),
        )
        self.assertEqual(styled["template_sha256"], hashlib.sha256(ASSET.read_bytes()).hexdigest())
        # The same selected arrow without a style is legacy: no template fact.
        recipe = _read_json(self.project / "recipe.json")
        recipe["arrows"][0].pop("style")
        (self.project / "recipe.json").write_text(json.dumps(recipe))
        legacy = self.palette_json("--arrow", "0")
        self.assertIsNone(legacy["template_sha256"])
        self.assertEqual(legacy["source_sha256"], styled["source_sha256"])
        self.assertEqual(
            legacy["recipe_sha256"],
            hashlib.sha256((self.project / "recipe.json").read_bytes()).hexdigest(),
        )

    def test_candidate_normalization_uppercase(self) -> None:
        self.create(lambda p: _make_gray_png(p, width=430, height=220))
        self.edit_styled(_style(), tail=(60, 110), tip=(370, 110))
        facts = self.palette_json("--arrow", "0", "--color", "#2e5aac")
        self.assertEqual(facts["candidate_color"], BLUE_HEX)
        self.assertAlmostEqual(facts["target_min_contrast"], _contrast(BLUE, GRAY), places=9)

    def test_command_is_read_only_with_no_sidecar(self) -> None:
        self.create(lambda p: _make_gray_png(p, width=430, height=220))
        self.edit_styled(_style(), tail=(60, 110), tip=(370, 110))
        before = self.project_state()
        tmp_before = sorted(p.name for p in self.tmp.iterdir())
        first = self.palette("--arrow", "0")
        second = self.palette("--arrow", "0", "--color", "#008000")
        self.assertEqual(first.returncode, 0, msg=first.stderr)
        self.assertEqual(second.returncode, 0, msg=second.stderr)
        self.assertEqual(self.project_state(), before)
        self.assertEqual(sorted(p.name for p in self.tmp.iterdir()), tmp_before)
        # Deterministic: identical invocations print identical bytes.
        self.assertEqual(first.stdout, self.palette("--arrow", "0").stdout)

    def test_console_entry_point_prints_identical_facts(self) -> None:
        self.create(lambda p: _make_gray_png(p, width=430, height=220))
        self.edit_styled(_style(), tail=(60, 110), tip=(370, 110))
        console = Path(sys.executable).with_name("framecraft")
        module_result = self.palette("--arrow", "0")
        console_result = _run_cli_console(
            console, "palette", str(self.project), "--arrow", "0", cwd=self.tmp
        )
        self.assertEqual(console_result.returncode, 0, msg=console_result.stderr)
        self.assertEqual(console_result.stdout, module_result.stdout)

    def test_invalid_inputs_reject_concisely_without_traceback(self) -> None:
        self.create(lambda p: _make_gray_png(p, width=430, height=220))
        self.edit_styled(_style(), tail=(60, 110), tip=(370, 110))
        before = self.project_state()
        cases = [
            (("--arrow", "0", "--color", "red"), "color"),
            (("--arrow", "0", "--color", "#12345"), "color"),
            (("--arrow", "0", "--color", "#GGGGGG"), "color"),
            (("--arrow", "1"), "index"),
            (("--arrow", "-1"), "index"),
            (("--arrow", "0", "--color", "#12345Z"), "color"),
        ]
        for index, (args, word) in enumerate(cases):
            with self.subTest(index=index):
                result = self.palette(*args)
                self.assertEqual(result.returncode, 2, msg=result.stderr)
                self.assertEqual(result.stdout, "")
                self.assertIn("framecraft:", result.stderr)
                self.assertIn(word, result.stderr)
                self.assertNotIn("Traceback", result.stderr)
        self.assertEqual(self.project_state(), before)

    def test_missing_project_and_bad_recipe_reject(self) -> None:
        result = _run_cli(
            "palette", str(self.tmp / "no-such-project"), "--arrow", "0", cwd=self.tmp
        )
        self.assertEqual(result.returncode, 2)
        self.assertEqual(result.stdout, "")
        self.assertIn("framecraft:", result.stderr)
        self.assertNotIn("Traceback", result.stderr)
        self.create(lambda p: _make_gray_png(p, width=430, height=220))
        self.edit_styled(_style(), tail=(60, 110), tip=(370, 110))
        (self.project / "recipe.json").write_text("{not json")
        result = self.palette("--arrow", "0")
        self.assertEqual(result.returncode, 2)
        self.assertNotIn("Traceback", result.stderr)

    def test_recipe_without_arrows_rejects_any_index(self) -> None:
        self.create(lambda p: _make_gray_png(p, width=430, height=220))
        result = self.palette("--arrow", "0")
        self.assertEqual(result.returncode, 2)
        self.assertEqual(result.stdout, "")
        self.assertIn("arrows", result.stderr)
        self.assertNotIn("Traceback", result.stderr)

    def test_tampered_source_rejects_on_integrity(self) -> None:
        self.create(lambda p: _make_gray_png(p, width=430, height=220))
        self.edit_styled(_style(), tail=(60, 110), tip=(370, 110))
        (self.project / "source").write_bytes(b"tampered")
        result = self.palette("--arrow", "0")
        self.assertEqual(result.returncode, 2)
        self.assertIn("integrity", result.stderr.lower())
        self.assertNotIn("Traceback", result.stderr)


class TestPaletteFacts(PaletteFixture):
    """C2/C3: rare-target retention, composite oracles, guides, counts, nulls."""

    def test_rare_blue_target_retained_with_matching_candidate_contrast_one(self) -> None:
        # 100x100 gray source with a 6x6 blue patch: 36 of 10000 pixels, a
        # 0.36% global share, far below the old prototype's 8% cutoff.
        _make_marker_png(
            self.image,
            100,
            100,
            GRAY,
            [(50, 50, 56, 56, BLUE)],
        )
        result = _run_cli(
            "create", str(self.image), str(self.project), "--brief", "rare blue", cwd=self.tmp
        )
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        self.edit_styled(
            _style(head_size=30.0, shaft_width=20.0, rounding=0.0),
            tail=(10, 53),
            tip=(53, 53),
        )
        facts = self.palette_json("--arrow", "0")
        self.assertLess(36, 800)  # the fixture really is below an 8% share
        target = {entry["color"]: entry["count"] for entry in facts["target_palette"]}
        self.assertEqual(target.get(BLUE_HEX), 36)
        self.assertEqual(target.get(GRAY_HEX), 45)
        self.assertEqual(facts["sampling"]["target_sample_count"], 81)
        self.assertEqual(sum(entry["count"] for entry in facts["target_palette"]), 81)
        path_colors = {entry["color"] for entry in facts["path_palette"]}
        self.assertIn(BLUE_HEX, path_colors)
        # The matching-blue candidate keeps every retained color in the
        # minimum: identical colors give exactly 1, gray gives its own ratio.
        blue_facts = self.palette_json("--arrow", "0", "--color", "#2e5aac")
        self.assertEqual(blue_facts["candidate_color"], BLUE_HEX)
        expected = min(_contrast(BLUE, BLUE), _contrast(BLUE, GRAY))
        self.assertAlmostEqual(blue_facts["target_min_contrast"], expected, places=9)

    def test_facts_exclude_all_arrows_and_match_pre_arrow_pixels(self) -> None:
        self.create(lambda p: _make_gray_png(p, width=430, height=220))
        arrows = [
            {
                "tail": {"x": 60, "y": 110},
                "tip": {"x": 370, "y": 110},
                "style": _style(),
            },
            {
                "tail": {"x": 215, "y": 20},
                "tip": {"x": 215, "y": 200},
                "style": _style(color="#2E5AAC"),
            },
        ]
        self.edit(arrows=arrows)
        facts = self.palette_json("--arrow", "0")
        total = facts["sampling"]["path_sample_count"]
        self.assertGreater(total, 0)
        # Neither the selected arrow's own red ink nor the crossing blue
        # arrow appears: facts describe the pre-arrow composite only.
        self.assertEqual(facts["path_palette"], [{"color": GRAY_HEX, "count": total}])
        self.assertEqual(facts["other_path_sample_count"], 0)
        self.assertEqual(facts["target_palette"], [{"color": GRAY_HEX, "count": 81}])
        # The full render really paints both arrows across the sampled
        # corridor: head-axis samples near x=351 carry +/-6 offsets well
        # inside the head ink, and the crossing arrow covers (215, 110).
        result, output = self.render("with-arrows.png")
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        with Image.open(output) as img:
            self.assertEqual(img.getpixel((351, 104)), RED)
            self.assertEqual(img.getpixel((351, 116)), RED)
            self.assertEqual(img.getpixel((215, 110)), BLUE)
        # The same pixels in a no-arrow probe render are exactly the colors
        # the palette reported.
        recipe = _read_json(self.project / "recipe.json")
        recipe.pop("arrows")
        (self.project / "recipe.json").write_text(json.dumps(recipe))
        result, bare = self.render("bare.png")
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        with Image.open(bare) as img:
            for pixel in ((351, 104), (351, 116), (215, 110), (366, 106)):
                self.assertEqual(img.getpixel(pixel), GRAY, pixel)

    def test_alpha_background_and_padding_literals(self) -> None:
        # Uniform half-alpha RGBA over background #102030: every in-crop
        # pixel composites to (108, 66, 49), hand-computed once.
        img = Image.new("RGBA", (4, 4), (200, 100, 50, 128))
        img.save(self.image, "PNG")
        result = _run_cli(
            "create", str(self.image), str(self.project), "--brief", "alpha", cwd=self.tmp
        )
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        self.edit(
            background="#102030",
            padding=1,
            arrows=[
                {
                    "tail": {"x": 0, "y": 1},
                    "tip": {"x": 3, "y": 2},
                    "style": _style(head_size=2.0, shaft_width=1.2, rounding=0.1),
                }
            ],
        )
        facts = self.palette_json("--arrow", "0")
        composite_hex = _hex((108, 66, 49))
        self.assertEqual(
            facts["path_palette"],
            [{"color": composite_hex, "count": facts["sampling"]["path_sample_count"]}],
        )
        # The 9x9 target neighborhood clips to the 4x4 crop: 16 pixels.
        self.assertEqual(facts["target_palette"], [{"color": composite_hex, "count": 16}])
        self.assertEqual(facts["sampling"]["target_sample_count"], 16)
        # The padding ring shows the raw background; it is never sampled.
        self.assertNotIn("#102030", [e["color"] for e in facts["path_palette"]])
        self.assertAlmostEqual(
            facts["target_min_contrast"],
            _contrast(RED, (108, 66, 49)),
            places=9,
        )

    def test_spotlight_dimming_and_cleared_literals(self) -> None:
        self.create(lambda p: _make_gray_png(p, width=430, height=220))
        self.edit_styled(
            _style(head_size=60.0),
            tail=(60, 110),
            tip=(320, 110),
            spotlight={
                "opacity": 1.0,
                "regions": [{"x": 0, "y": 90, "width": 320, "height": 40}],
            },
        )
        # Clear x in [0, 320): the tip's 9x9 window (316..324) straddles the
        # region edge, so 4 columns stay clear gray and 5 are dimmed black.
        facts = self.palette_json("--arrow", "0")
        self.assertEqual(
            facts["target_palette"],
            [{"color": "#000000", "count": 45}, {"color": GRAY_HEX, "count": 36}],
        )
        self.assertAlmostEqual(
            facts["target_min_contrast"],
            min(_contrast(RED, (0, 0, 0)), _contrast(RED, GRAY)),
            places=9,
        )
        path_colors = [entry["color"] for entry in facts["path_palette"]]
        self.assertIn("#000000", path_colors)
        self.assertIn(GRAY_HEX, path_colors)

    def test_samples_clip_to_visible_crop_and_exclude_padding(self) -> None:
        # Left of the crop is magenta, right of it orange: an unclipped
        # sampler would report both; padding shows the background color.
        _make_marker_png(
            self.image,
            60,
            20,
            GRAY,
            [(0, 0, 10, 20, (255, 0, 255)), (50, 0, 60, 20, (255, 165, 0))],
        )
        result = _run_cli(
            "create", str(self.image), str(self.project), "--brief", "clip", cwd=self.tmp
        )
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        self.edit(
            crop={"x": 10, "y": 0, "width": 40, "height": 20},
            padding=3,
            background="#010101",
            arrows=[{"tail": {"x": 2, "y": 10}, "tip": {"x": 56, "y": 10}}],
        )
        facts = self.palette_json("--arrow", "0")
        colors = [entry["color"] for entry in facts["path_palette"]]
        self.assertEqual(colors, [GRAY_HEX])
        self.assertNotIn("#010101", colors)
        self.assertNotIn("#FF00FF", colors)
        self.assertNotIn("#FFA500", colors)
        total = facts["sampling"]["path_sample_count"]
        self.assertGreater(total, 0)
        self.assertLess(total, 195)  # the unclipped straight band would be 195
        # The tip sits outside the crop: no target evidence is invented.
        self.assertFalse(facts["sampling"]["target_visible"])
        self.assertEqual(facts["target_palette"], [])
        self.assertEqual(facts["sampling"]["target_sample_count"], 0)
        self.assertIsNone(facts["target_min_contrast"])

    def test_styled_curve_sampled_along_derived_shaft_not_chord(self) -> None:
        # Hand-derived from the documented guide: tail (70,160), tip (390,160),
        # bend +40 gives nominal control (230,120); the derived shaft's
        # t=0.5 midpoint is about (196,132) with head length 70, while the
        # chord midpoint (230,160) lies about 29px below the curve there.
        _make_marker_png(
            self.image,
            460,
            320,
            GRAY,
            [
                (184, 124, 200, 140, (255, 255, 0)),
                (219, 152, 231, 168, (255, 0, 255)),
            ],
        )
        result = _run_cli(
            "create", str(self.image), str(self.project), "--brief", "curve", cwd=self.tmp
        )
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        self.edit_styled(_style(bend=40.0, head_size=70.0), tail=(70, 160), tip=(390, 160))
        facts = self.palette_json("--arrow", "0")
        path_colors = [entry["color"] for entry in facts["path_palette"]]
        self.assertIn("#FFFF00", path_colors)
        self.assertNotIn("#FF00FF", path_colors)
        self.assertIn(GRAY_HEX, path_colors)

    def test_legacy_guide_samples_the_straight_segment(self) -> None:
        # Green marks the sampled row 50 between x 20..80; red and blue sit
        # 10+ rows off the +/-6 band and must never be sampled.
        _make_marker_png(
            self.image,
            100,
            100,
            GRAY,
            [
                (20, 50, 81, 51, (0, 128, 0)),
                (20, 60, 81, 71, (255, 0, 0)),
                (20, 30, 81, 40, (0, 0, 255)),
            ],
        )
        result = _run_cli(
            "create", str(self.image), str(self.project), "--brief", "legacy", cwd=self.tmp
        )
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        self.edit(arrows=[{"tail": {"x": 5, "y": 50}, "tip": {"x": 95, "y": 50}}])
        facts = self.palette_json("--arrow", "0")
        columns = _straight_sample_columns(5, 95)
        self.assertEqual(len(set(columns)), 65)  # step 90/64 > 1: no collisions
        green = sum(1 for column in columns if 20 <= column <= 80)
        expected_total = 3 * len(set(columns))
        self.assertEqual(facts["sampling"]["path_sample_count"], expected_total)
        self.assertEqual(
            facts["path_palette"],
            [
                {"color": GRAY_HEX, "count": expected_total - green},
                {"color": "#008000", "count": green},
            ]
            if green < expected_total - green
            else [
                {"color": "#008000", "count": green},
                {"color": GRAY_HEX, "count": expected_total - green},
            ],
        )
        self.assertEqual(facts["other_path_sample_count"], 0)

    def test_path_summary_ties_omitted_count_and_all_sample_contrast(self) -> None:
        # The first ten sampled columns each carry a unique color (count 3
        # each); every other sampled pixel is gray. Eleven distinct colors
        # force an eight-entry summary with exact tie ordering by hex.
        unique = [
            "#301B2C",
            "#4A5D23",
            "#5C1027",
            "#6B2D5B",
            "#7E6B1F",
            "#8839A0",
            "#9F2044",
            "#B7A518",
            "#C24E3F",
            "#D18E71",
        ]
        columns = _straight_sample_columns(5, 95)
        colored = {}
        img = Image.new("RGB", (100, 100), GRAY)
        for column, hexcolor in zip(columns[:10], unique, strict=True):
            colored[column] = hexcolor
        for x in range(100):
            if x in colored:
                for y in range(100):
                    img.putpixel((x, y), tuple(int(colored[x][i : i + 2], 16) for i in (1, 3, 5)))
        img.save(self.image, "PNG")
        result = _run_cli(
            "create", str(self.image), str(self.project), "--brief", "ties", cwd=self.tmp
        )
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        self.edit(arrows=[{"tail": {"x": 5, "y": 50}, "tip": {"x": 95, "y": 50}}])
        facts = self.palette_json("--arrow", "0")
        gray_count = 3 * (len(set(columns)) - 10)
        entries = [{"color": GRAY_HEX, "count": gray_count}] + [
            {"color": color, "count": 3} for color in sorted(unique)
        ]
        expected_summary = sorted(entries, key=lambda entry: (-entry["count"], entry["color"]))[:8]
        self.assertEqual(facts["path_palette"], expected_summary)
        self.assertEqual(
            facts["other_path_sample_count"],
            3 * len(set(columns)) - sum(entry["count"] for entry in expected_summary),
        )
        # The minimum covers the omitted tied colors too, not just the summary.
        all_rgbs = [GRAY] + [
            tuple(int(color[i : i + 2], 16) for i in (1, 3, 5)) for color in unique
        ]
        self.assertAlmostEqual(
            facts["path_min_contrast"],
            min(_contrast(RED, rgb) for rgb in all_rgbs),
            places=9,
        )
        # The tip neighborhood is entirely gray here.
        self.assertEqual(facts["target_palette"], [{"color": GRAY_HEX, "count": 81}])

    def test_hidden_tip_nulls_target_but_keeps_visible_path(self) -> None:
        self.create(lambda p: _make_gray_png(p, width=430, height=220))
        self.edit_styled(
            _style(),
            tail=(60, 110),
            tip=(370, 110),
            crop={"x": 0, "y": 0, "width": 200, "height": 220},
        )
        facts = self.palette_json("--arrow", "0")
        self.assertFalse(facts["sampling"]["target_visible"])
        self.assertEqual(facts["target_palette"], [])
        self.assertEqual(facts["sampling"]["target_sample_count"], 0)
        self.assertIsNone(facts["target_min_contrast"])
        self.assertGreater(facts["sampling"]["path_sample_count"], 0)
        self.assertIsNotNone(facts["path_min_contrast"])

    def test_fully_hidden_arrow_nulls_both_populations(self) -> None:
        self.create(lambda p: _make_gray_png(p, width=430, height=220))
        self.edit_styled(
            _style(),
            tail=(60, 110),
            tip=(370, 110),
            crop={"x": 0, "y": 160, "width": 430, "height": 60},
        )
        facts = self.palette_json("--arrow", "0")
        self.assertEqual(facts["sampling"]["path_sample_count"], 0)
        self.assertEqual(facts["path_palette"], [])
        self.assertEqual(facts["other_path_sample_count"], 0)
        self.assertIsNone(facts["path_min_contrast"])
        self.assertFalse(facts["sampling"]["target_visible"])
        self.assertEqual(facts["target_palette"], [])
        self.assertIsNone(facts["target_min_contrast"])

    def test_contrast_oracles_identical_one_and_black_white_twenty_one(self) -> None:
        # Pure black path and target on a white-background project: the
        # white candidate's contrast is exactly 21 against black, and a
        # black candidate against itself is exactly 1.
        img = Image.new("RGB", (100, 100), (0, 0, 0))
        img.save(self.image, "PNG")
        result = _run_cli(
            "create", str(self.image), str(self.project), "--brief", "bw", cwd=self.tmp
        )
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        self.edit(arrows=[{"tail": {"x": 5, "y": 50}, "tip": {"x": 95, "y": 50}}])
        white = self.palette_json("--arrow", "0", "--color", "#FFFFFF")
        self.assertEqual(white["path_min_contrast"], 21.0)
        self.assertEqual(white["target_min_contrast"], 21.0)
        black = self.palette_json("--arrow", "0", "--color", "#000000")
        self.assertEqual(black["path_min_contrast"], 1.0)
        self.assertEqual(black["target_min_contrast"], 1.0)


def _run_cli_console(console: Path, *args: str, cwd: Path | None = None):
    """Run the installed console script with no injected import path."""
    env = {key: value for key, value in os.environ.items() if key != "PYTHONPATH"}
    return subprocess.run(
        [str(console), *args],
        cwd=str(cwd) if cwd else None,
        capture_output=True,
        text=True,
        env=env,
    )


if __name__ == "__main__":
    unittest.main()
