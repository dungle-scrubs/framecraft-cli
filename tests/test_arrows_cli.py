"""CLI subprocess tests for the optional source-anchored arrow layer.

These tests drive the real CLI seam with independent oracles: exit codes,
stderr diagnostics, stdout JSON, file bytes, and literal pixel values derived
from the documented fixed arrow style (black core, white halo, 4px shaft,
12px head length/base, 2px halo, scaled by length/24 below 24px). Expected
pixels are hand-derived from those documented dimensions; no production
geometry helper is imported.
"""

from __future__ import annotations

import hashlib
import json
import shutil
import unittest
from pathlib import Path

from PIL import Image, ImageChops

from tests.test_cli_subprocess import REPO, _make_png, _read_json, _run_cli
from tests.test_spotlight_cli import (
    SpotlightFixture,
    _make_gradient_png,
    _make_semi_rgba_png,
)

BASELINE_DIR = REPO / ".evidence" / "editable-arrows" / "baseline"
PUBLIC_SOURCE = REPO / "evidence" / "images" / "python-search-full.png"

BLACK = (0, 0, 0)
WHITE = (255, 255, 255)
GR = (100, 150, 200)


def _make_gray_png(path: Path, width: int = 48, height: int = 10) -> None:
    """Uniform mid-gray RGB image: arrow core/halo/untouched pixels are distinct."""
    _make_png(path, width, height, mode="RGB", color=GR)


def _make_exif_arrow_png(path: Path) -> None:
    """64x16 RGB PNG whose EXIF orientation 6 presents as 16x64 upright.

    Coordinates in recipes name the EXIF-oriented source, so an arrow written
    in oriented space must land in the oriented render.
    """
    img = Image.new("RGB", (64, 16), (100, 150, 200))
    exif = Image.Exif()
    exif[274] = 6  # Orientation: rotate 90 CW to display
    img.save(path, "PNG", exif=exif)


class ArrowFixture(SpotlightFixture):
    """Same real-CLI fixture as the spotlight suite, plus arrow helpers."""

    def edit_arrows(self, arrows: object) -> None:
        self.edit(arrows=arrows)

    def remove_arrows(self) -> None:
        """Drop the optional field entirely: the supported no-arrow form."""
        recipe = _read_json(self.project / "recipe.json")
        recipe.pop("arrows", None)
        (self.project / "recipe.json").write_text(json.dumps(recipe))

    def _diff_confined(self, with_arrows: Path, without_arrows: Path, box: tuple) -> int:
        """Differing pixels must be nonempty and inside the hand-computed box."""
        with Image.open(with_arrows) as a, Image.open(without_arrows) as b:
            self.assertEqual(a.size, b.size)
            differing = 0
            for y in range(a.height):
                for x in range(a.width):
                    if a.getpixel((x, y)) != b.getpixel((x, y)):
                        differing += 1
                        self.assertTrue(box[0] <= x < box[2] and box[1] <= y < box[3], (x, y))
            return differing


class TestArrowSchema(ArrowFixture):
    """C1/C2: optional opt-in field, exact shape, strict validation, no partials."""

    def test_identity_recipe_and_report_omit_arrows(self) -> None:
        self.create(_make_gradient_png)
        recipe = _read_json(self.project / "recipe.json")
        self.assertNotIn("arrows", recipe)
        result, output = self.render("plain.png")
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        report = _read_json(output.with_suffix(".report.json"))
        self.assertNotIn("arrows", report)
        self.assertEqual(report["version"], 1)

    def test_valid_arrows_accepted_and_report_mirrors_exactly(self) -> None:
        self.create(_make_gradient_png)
        arrows = [
            {"tail": {"x": 1, "y": 1}, "tip": {"x": 6, "y": 4}},
            {"tail": {"x": 7, "y": 5}, "tip": {"x": 0, "y": 0}},
        ]
        self.edit_arrows(arrows)
        result, output = self.render()
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        report = _read_json(output.with_suffix(".report.json"))
        self.assertEqual(report["arrows"], arrows)
        self.assertEqual(json.loads(result.stdout)["arrows"], arrows)

    def test_boundary_corner_points_are_valid(self) -> None:
        self.create(_make_gradient_png)
        self.edit_arrows([{"tail": {"x": 0, "y": 0}, "tip": {"x": 7, "y": 5}}])
        result, _ = self.render()
        self.assertEqual(result.returncode, 0, msg=result.stderr)

    def test_malformed_arrows_rejected_with_specific_diagnostics(self) -> None:
        self.create(_make_gradient_png)
        good_tip = {"x": 6, "y": 4}
        good_point = {"x": 1, "y": 1}
        huge = 10**400
        cases: list[tuple[object, str]] = [
            (None, "arrows must be a nonempty array"),
            ([], "arrows must be a nonempty array"),
            ("x", "arrows must be a nonempty array"),
            (5, "arrows must be a nonempty array"),
            ({}, "arrows must be a nonempty array"),
            ([None], "arrows[0] must be a JSON object"),
            ([5], "arrows[0] must be a JSON object"),
            ([{}], "arrows[0].tail must be a JSON object"),
            ([{"tail": good_point}], "arrows[0].tip must be a JSON object"),
            (
                [{"tail": good_point, "tip": good_tip, "extra": 1}],
                "arrows[0] has unknown fields",
            ),
            ([{"tail": {"x": 1}, "tip": good_tip}], "arrows[0].tail.y"),
            (
                [{"tail": {"x": 1, "y": 1, "z": 0}, "tip": good_tip}],
                "arrows[0].tail has unknown fields",
            ),
            ([{"tail": {"x": 1.5, "y": 1}, "tip": good_tip}], "arrows[0].tail.x"),
            ([{"tail": {"x": True, "y": 1}, "tip": good_tip}], "arrows[0].tail.x"),
            ([{"tail": {"x": "1", "y": 1}, "tip": good_tip}], "arrows[0].tail.x"),
            ([{"tail": {"x": -1, "y": 1}, "tip": good_tip}], "arrows[0].tail.x"),
            ([{"tail": {"x": 1, "y": 1}, "tip": {"x": 1.0, "y": 4}}], "arrows[0].tip.x"),
            (
                [{"tail": {"x": 8, "y": 1}, "tip": good_tip}],
                "arrows[0].tail.x must lie inside the source",
            ),
            (
                [{"tail": {"x": 1, "y": 6}, "tip": good_tip}],
                "arrows[0].tail.y must lie inside the source",
            ),
            (
                [{"tail": {"x": huge, "y": 1}, "tip": good_tip}],
                "arrows[0].tail.x must lie inside the source",
            ),
            (
                [{"tail": {"x": 1, "y": -huge}, "tip": good_tip}],
                "arrows[0].tail.y must be a nonnegative integer",
            ),
            (
                [{"tail": good_point, "tip": {"x": 6, "y": 4}}, {"tail": None, "tip": good_tip}],
                "arrows[1].tail must be a JSON object",
            ),
            ([{"tail": good_point, "tip": dict(good_point)}], "must have differing tail and tip"),
        ]
        for index, (arrows, word) in enumerate(cases):
            with self.subTest(index=index, arrows=arrows):
                self.edit_arrows(arrows)
                result, output = self.render(f"bad-{index}.png")
                self.assert_rejected(result, output, word)
                self.assertEqual(_read_json(self.project / "recipe.json")["arrows"], arrows)

    def test_overflow_coordinate_rejected_as_nonfinite_integer_form(self) -> None:
        self.create(_make_gradient_png)
        self.edit_arrows([{"tail": {"x": 1, "y": 1}, "tip": {"x": 6, "y": 4}}])
        raw = (self.project / "recipe.json").read_text()
        (self.project / "recipe.json").write_text(
            raw.replace('"x": 1, "y": 1', '"x": 1e400, "y": 1', 1)
        )
        result, output = self.render()
        self.assert_rejected(result, output, "arrows[0].tail.x must be a nonnegative integer")

    def test_duplicate_keys_inside_arrows_rejected(self) -> None:
        self.create(_make_gradient_png)
        recipe_text = (self.project / "recipe.json").read_text()
        tampered = recipe_text[:-2] + (
            ', "arrows": [{"tail": {"x": 1, "y": 1, "y": 2}, "tip": {"x": 6, "y": 4}}]}'
        )
        (self.project / "recipe.json").write_text(tampered)
        result, output = self.render()
        self.assert_rejected(result, output, "duplicate")


class TestArrowPixels(ArrowFixture):
    """C3: literal pixel oracles for the fixed style, direction, and scaling.

    Expected pixels are hand-derived here from the documented style (shaft
    half-width 2, head length 12, head base half-width 6, halo 2, all scaled by
    length/24 below 24px) on uniform sources so core, halo, and untouched
    pixels are exactly black, white, and source-colored.
    """

    def _pixels(self, output: Path) -> Image.Image:
        result, _ = self.render()
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        return Image.open(output)

    def test_horizontal_arrow_full_geometry_oracle(self) -> None:
        self.create(_make_gray_png)
        self.edit_arrows([{"tail": {"x": 2, "y": 4}, "tip": {"x": 42, "y": 4}}])
        result, output = self.render()
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        # Deterministic edge rasterization: the shaft quads have integer
        # vertices, so their only partial pixels are the single subpixel-row
        # the Pillow polygon rasterizer adds past each max-end edge: 25% ink
        # into the adjacent pixel (64/255 alpha).
        quarter_white = (139, 176, 214)  # 25% white over the gray source
        quarter_black_over_white = (191, 191, 191)  # 25% black over halo
        with Image.open(output) as img:
            self.assertEqual(img.size, (48, 10))
            # Shaft cross-section at x=10: core rows 2-5, halo rows 0-7, one
            # partial row on each side, then gray.
            for y, expected in (
                (0, WHITE),
                (1, WHITE),
                (2, BLACK),
                (3, BLACK),
                (4, BLACK),
                (5, BLACK),
                (6, quarter_black_over_white),
                (7, WHITE),
                (8, quarter_white),
                (9, GR),
            ):
                self.assertEqual(img.getpixel((10, y)), expected, (10, y))
            # Halo extends two pixels behind the tail and past the head base.
            self.assertEqual(img.getpixel((0, 4)), WHITE)
            self.assertEqual(img.getpixel((1, 3)), WHITE)
            self.assertEqual(img.getpixel((0, 8)), quarter_white)
            # Head widens toward its base: at x=30 rows 0-8 are core black;
            # at x=32 row 0 is still core; at x=36 rows 2-5 are core.
            for y in range(9):
                self.assertEqual(img.getpixel((30, y)), BLACK, (30, y))
            self.assertNotEqual(img.getpixel((30, 9)), GR)
            self.assertEqual(img.getpixel((32, 0)), BLACK)
            self.assertNotEqual(img.getpixel((32, 9)), GR)
            for y in range(2, 6):
                self.assertEqual(img.getpixel((36, y)), BLACK, (36, y))
            self.assertNotEqual(img.getpixel((36, 0)), GR)
            self.assertNotEqual(img.getpixel((36, 7)), GR)
            self.assertEqual(img.getpixel((36, 9)), GR)
            # The apex sits at the requested tip: column 42 carries full halo
            # white beside the axis, fading ink continues to column 46, and
            # column 47 is untouched.
            self.assertEqual(img.getpixel((42, 3)), WHITE)
            self.assertNotEqual(img.getpixel((42, 4)), GR)
            self.assertNotEqual(img.getpixel((46, 4)), GR)
            self.assertEqual(img.getpixel((47, 4)), GR)
            self.assertEqual(img.getpixel((47, 9)), GR)

    def test_reversed_arrow_mirrors_geometry(self) -> None:
        self.create(_make_gray_png)
        self.edit_arrows([{"tail": {"x": 42, "y": 4}, "tip": {"x": 2, "y": 4}}])
        result, output = self.render()
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        quarter_black_over_white = (191, 191, 191)
        with Image.open(output) as img:
            # Shaft cross-section mirrors: core rows 2-5 mid-shaft.
            for y, expected in ((2, BLACK), (3, BLACK), (4, BLACK), (5, BLACK)):
                self.assertEqual(img.getpixel((20, y)), expected, (20, y))
            self.assertEqual(img.getpixel((20, 0)), WHITE)
            self.assertEqual(img.getpixel((20, 7)), WHITE)
            # Halo extends two pixels behind the tail: full white at x=43,
            # core bleed at x=42, and x=44 is untouched (the rasterization
            # box ends at the halo edge).
            self.assertEqual(img.getpixel((43, 4)), WHITE)
            self.assertEqual(img.getpixel((42, 4)), quarter_black_over_white)
            self.assertEqual(img.getpixel((44, 4)), GR)
            self.assertEqual(img.getpixel((46, 4)), GR)
            # Apex at the requested left tip: halo white at columns 1-2.
            self.assertEqual(img.getpixel((1, 4)), WHITE)
            self.assertNotEqual(img.getpixel((0, 4)), GR)
            self.assertNotEqual(img.getpixel((2, 4)), GR)

    def test_vertical_arrow_geometry(self) -> None:
        self.create(lambda p: _make_gray_png(p, width=10, height=24))
        self.edit_arrows([{"tail": {"x": 4, "y": 2}, "tip": {"x": 4, "y": 20}}])
        result, output = self.render()
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        # Length 18 < 24: dimensions scale by 18/24 = 0.75. Shaft core spans
        # columns 3-4 (half-width 1.5), halo columns 1-6 (half-width 3).
        quarter_white = (139, 176, 214)  # 25% white over the gray source
        with Image.open(output) as img:
            self.assertEqual(img.size, (10, 24))
            self.assertEqual(img.getpixel((4, 8)), BLACK)
            self.assertEqual(img.getpixel((3, 8)), BLACK)
            self.assertEqual(img.getpixel((1, 8)), WHITE)
            self.assertEqual(img.getpixel((6, 8)), WHITE)
            self.assertEqual(img.getpixel((0, 8)), GR)
            self.assertEqual(img.getpixel((7, 8)), quarter_white)  # bleed
            self.assertEqual(img.getpixel((4, 1)), WHITE)  # halo behind tail
            self.assertNotEqual(img.getpixel((4, 0)), GR)
            # Head widens below the shaft: pure-black columns 3-4 at y=16
            # with partial core ink beside them over the white halo.
            self.assertEqual(img.getpixel((3, 16)), BLACK)
            self.assertEqual(img.getpixel((4, 16)), BLACK)
            self.assertEqual(img.getpixel((2, 16)), (64, 64, 64))  # 75% core
            self.assertEqual(img.getpixel((5, 16)), (16, 16, 16))  # 94% core
            # Halo-only white beside the apex, then fading ink.
            self.assertEqual(img.getpixel((3, 20)), WHITE)
            self.assertNotEqual(img.getpixel((4, 20)), GR)
            self.assertNotEqual(img.getpixel((3, 21)), GR)
            self.assertNotEqual(img.getpixel((4, 21)), GR)
            self.assertNotEqual(img.getpixel((4, 22)), GR)

    def test_short_arrow_scales_head_and_shaft(self) -> None:
        self.create(lambda p: _make_gray_png(p, width=20, height=8))
        self.edit_arrows([{"tail": {"x": 2, "y": 3}, "tip": {"x": 14, "y": 3}}])
        result, output = self.render()
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        # Length 12 < 24: scale 0.5, shaft core rows 2-3, halo rows 1-4, head
        # base at x=8 with half-width 3. Nothing is drawn behind the tail:
        # column 0 stays source gray.
        quarter_white = (139, 176, 214)
        quarter_black_over_white = (191, 191, 191)
        with Image.open(output) as img:
            self.assertEqual(img.size, (20, 8))
            self.assertEqual(img.getpixel((5, 2)), BLACK)
            self.assertEqual(img.getpixel((5, 3)), BLACK)
            self.assertEqual(img.getpixel((5, 1)), WHITE)
            self.assertEqual(img.getpixel((5, 0)), GR)
            self.assertEqual(img.getpixel((5, 4)), quarter_black_over_white)
            self.assertEqual(img.getpixel((5, 5)), quarter_white)
            for y in range(8):
                self.assertEqual(img.getpixel((0, y)), GR, (0, y))
            self.assertEqual(img.getpixel((1, 3)), WHITE)
            # Head interior at x=10: pure black rows 2-3, partial core ink
            # over halo at rows 1 and 4, halo beyond.
            self.assertEqual(img.getpixel((10, 2)), BLACK)
            self.assertEqual(img.getpixel((10, 3)), BLACK)
            self.assertNotEqual(img.getpixel((10, 1)), GR)
            self.assertNotEqual(img.getpixel((10, 4)), GR)
            self.assertNotEqual(img.getpixel((10, 0)), GR)
            self.assertNotEqual(img.getpixel((10, 5)), GR)
            # Apex ink fades out by column 17; the head never runs behind the
            # tail (column 0 untouched, checked above).
            self.assertNotEqual(img.getpixel((14, 3)), GR)
            self.assertNotEqual(img.getpixel((15, 3)), GR)
            self.assertEqual(img.getpixel((17, 3)), GR)
            self.assertEqual(img.getpixel((19, 7)), GR)

    def test_diagonal_arrow_core_and_halo_bands(self) -> None:
        self.create(lambda p: _make_gray_png(p, width=32, height=32))
        self.edit_arrows([{"tail": {"x": 2, "y": 2}, "tip": {"x": 26, "y": 26}}])
        result, output = self.render()
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        with Image.open(output) as img:
            # Axis pixel mid-shaft and inside the head are core black.
            self.assertEqual(img.getpixel((14, 14)), BLACK)
            self.assertEqual(img.getpixel((20, 20)), BLACK)
            # Pixels whose centers sit 4*sqrt(2)/2 from the axis are halo
            # white; 8*sqrt(2)/2 is outside the halo and stays gray.
            self.assertEqual(img.getpixel((14, 18)), WHITE)
            self.assertEqual(img.getpixel((18, 14)), WHITE)
            self.assertEqual(img.getpixel((4, 12)), GR)
            self.assertEqual(img.getpixel((12, 4)), GR)
            # Beyond the apex: halo ink at 27, untouched from 30 on.
            self.assertNotEqual(img.getpixel((27, 27)), GR)
            self.assertEqual(img.getpixel((30, 30)), GR)

    def test_arrow_coordinates_are_exif_oriented(self) -> None:
        self.create(_make_exif_arrow_png)
        recipe = _read_json(self.project / "recipe.json")
        self.assertEqual((recipe["source"]["width"], recipe["source"]["height"]), (16, 64))
        self.edit_arrows([{"tail": {"x": 2, "y": 4}, "tip": {"x": 12, "y": 58}}])
        result, output = self.render()
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        with Image.open(output) as img:
            self.assertEqual(img.size, (16, 64))
            self.assertEqual(img.getpixel((7, 31)), BLACK)  # axis mid-shaft
            self.assertNotEqual(img.getpixel((4, 32)), GR)  # halo band ink
            self.assertEqual(img.getpixel((2, 40)), GR)  # far off-axis


def _arrow_extent(arrows: list[dict]) -> tuple[int, int, int, int]:
    """Hand-computed bounding box (with margin) of all arrow ink.

    Independent of production geometry: the widest arrow extent from the
    documented style is the head base plus halo (8 native px at full scale),
    so expand the segment's own bbox by 8 plus 2 for rasterization edges.
    """
    xs = [p["x"] for arrow in arrows for p in (arrow["tail"], arrow["tip"])]
    ys = [p["y"] for arrow in arrows for p in (arrow["tail"], arrow["tip"])]
    margin = 10
    return (min(xs) - margin, min(ys) - margin, max(xs) + margin, max(ys) + margin)


class TestArrowClipping(ArrowFixture):
    """C4: crop/padding translation, pane clipping, hidden arrows."""

    def test_translation_under_crop_and_padding_shift(self) -> None:
        self.create(_make_gray_png)
        # Shifting both the crop origin and the arrow anchors by one keeps
        # the same window content: the render must be byte-identical.
        self.edit(
            crop={"x": 4, "y": 0, "width": 24, "height": 10},
            padding=1,
            arrows=[{"tail": {"x": 12, "y": 4}, "tip": {"x": 40, "y": 4}}],
        )
        result, first = self.render("t1.png")
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        self.edit(
            crop={"x": 5, "y": 0, "width": 24, "height": 10},
            padding=1,
            arrows=[{"tail": {"x": 13, "y": 4}, "tip": {"x": 41, "y": 4}}],
        )
        result, second = self.render("t2.png")
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        self.assertEqual(first.read_bytes(), second.read_bytes())

    def test_partial_head_clips_to_pane_without_replacement_tip(self) -> None:
        self.create(_make_gray_png)
        # Tip at source x=40 lies beyond the crop's right edge at x=28: the
        # whole head is clipped; only shaft ink reaches the pane edge.
        self.edit(
            crop={"x": 8, "y": 0, "width": 20, "height": 10},
            padding=4,
            background="#EDF2F7",
            arrows=[{"tail": {"x": 10, "y": 4}, "tip": {"x": 40, "y": 4}}],
        )
        result, output = self.render()
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        bg = (237, 242, 247)
        with Image.open(output) as img:
            self.assertEqual(img.size, (28, 18))
            for y in range(img.height):
                for x in range(img.width):
                    in_pane = 4 <= x < 24 and 4 <= y < 14
                    if not in_pane:
                        # Annotation ink never enters the padding ring.
                        self.assertEqual(img.getpixel((x, y)), bg, (x, y))
            # The pane-edge column shows the plain shaft cross-section, the
            # same as mid-shaft: no manufactured tip at the crop boundary.
            # Output y = source y + 4: core rows 6-9, halo rows 4-11.
            for x in (10, 23):
                self.assertEqual(img.getpixel((x, 4)), WHITE, (x, 4))
                self.assertEqual(img.getpixel((x, 5)), WHITE, (x, 5))
                for y in (6, 7, 8, 9):
                    self.assertEqual(img.getpixel((x, y)), BLACK, (x, y))
                self.assertEqual(img.getpixel((x, 10)), (191, 191, 191), (x, 10))
                self.assertEqual(img.getpixel((x, 11)), WHITE, (x, 11))

    def test_fully_hidden_arrow_renders_and_reappears_after_crop_revision(self) -> None:
        self.create(_make_gray_png)
        hidden = [{"tail": {"x": 32, "y": 2}, "tip": {"x": 46, "y": 8}}]
        self.edit(crop={"x": 0, "y": 0, "width": 20, "height": 10}, arrows=hidden)
        result, plain = self.render("hidden-plain.png")
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        # A no-arrows render of the same crop: identical PNG bytes, since the
        # hidden arrow paints nothing. The report still records the geometry.
        self.remove_arrows()
        result, bare = self.render("hidden-bare.png")
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        self.assertEqual(plain.read_bytes(), bare.read_bytes())
        report = _read_json(plain.with_suffix(".report.json"))
        self.assertEqual(report["arrows"], hidden)
        self.assertNotIn("arrows", _read_json(bare.with_suffix(".report.json")))
        # A later crop reveals the anchored arrow at its translated position.
        self.edit(
            crop={"x": 28, "y": 0, "width": 20, "height": 10},
            padding=2,
            arrows=hidden,
        )
        result, shown = self.render("hidden-shown.png")
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        with Image.open(shown) as img:
            self.assertNotEqual(img.getpixel((8, 6)), GR)  # ink present
        self.remove_arrows()
        result, shown_bare = self.render("hidden-shown-bare.png")
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        differing = self._diff_confined(shown, shown_bare, (0, 0, 24, 14))
        self.assertGreater(differing, 0)


class TestArrowLayering(ArrowFixture):
    """C5: recipe order and painting above the spotlight, alpha once."""

    def test_later_arrow_paints_above_earlier_arrow(self) -> None:
        self.create(lambda p: _make_gray_png(p, width=40, height=28))
        horizontal = {"tail": {"x": 4, "y": 12}, "tip": {"x": 36, "y": 12}}
        vertical = {"tail": {"x": 20, "y": 3}, "tip": {"x": 20, "y": 27}}
        for order, name, expected in (
            ([horizontal, vertical], "v-over-h", BLACK),
            ([vertical, horizontal], "h-over-v", WHITE),
        ):
            with self.subTest(order=name):
                self.edit_arrows(order)
                result, output = self.render(f"{name}.png")
                self.assertEqual(result.returncode, 0, msg=result.stderr)
                with Image.open(output) as img:
                    # At (19, 8) the vertical arrow's core crosses the
                    # horizontal arrow's halo-only band: the later arrow wins.
                    self.assertEqual(img.getpixel((19, 8)), expected, (19, 8))
                    # At (17, 12) the vertical arrow's halo-only band crosses
                    # the horizontal arrow's core: the later arrow wins there
                    # too (white when vertical is later, black otherwise).
                    self.assertEqual(img.getpixel((17, 12)), WHITE if name == "v-over-h" else BLACK)
                    # Away from the crossing both arrows keep their own ink.
                    self.assertEqual(img.getpixel((26, 12)), BLACK)
                    self.assertEqual(img.getpixel((10, 8)), WHITE)

    def test_arrows_paint_above_spotlight_dimming_and_clear_regions(self) -> None:
        self.create(lambda p: _make_gray_png(p, width=48, height=24))
        # One clear region under the arrow band, one below it.
        spotlight = {
            "opacity": 0.55,
            "regions": [
                {"x": 20, "y": 8, "width": 8, "height": 8},
                {"x": 20, "y": 16, "width": 8, "height": 6},
            ],
        }
        self.edit(
            spotlight=spotlight,
            arrows=[{"tail": {"x": 4, "y": 12}, "tip": {"x": 44, "y": 12}}],
        )
        result, with_arrows = self.render("spot-arrows.png")
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        self.remove_arrows()
        result, bare = self.render("spot-bare.png")
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        # Outside the arrow's hand-computed extent, pixels equal the plain
        # spotlight render exactly (alpha composited once, no double blend).
        box = _arrow_extent([{"tail": {"x": 4, "y": 12}, "tip": {"x": 44, "y": 12}}])
        differing = self._diff_confined(with_arrows, bare, box)
        self.assertGreater(differing, 0)
        with Image.open(with_arrows) as img, Image.open(bare) as img_bare:
            # The arrow halo stays pure white over the dimmed pane; the row
            # past the halo band carries 25% white over dimming, proving the
            # ink was painted after the spotlight pass.
            self.assertEqual(img.getpixel((10, 8)), WHITE)
            self.assertEqual(img.getpixel((10, 16)), (98, 115, 131))
            self.assertNotEqual(img_bare.getpixel((10, 8)), WHITE)
            # Core stays pure black over the dimmed and the cleared pane.
            self.assertEqual(img.getpixel((10, 12)), BLACK)
            self.assertEqual(img.getpixel((24, 12)), BLACK)
            # A clear region outside annotation coverage stays source-exact.
            self.assertEqual(img.getpixel((24, 18)), GR)
            self.assertEqual(img.getpixel((24, 18)), img_bare.getpixel((24, 18)))

    def test_half_transparent_source_composites_once_under_arrows(self) -> None:
        self.create(_make_semi_rgba_png)
        self.edit(
            padding=1,
            background="#14283C",
            arrows=[{"tail": {"x": 0, "y": 1}, "tip": {"x": 3, "y": 2}}],
        )
        result, with_arrows = self.render("alpha-arrows.png")
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        self.remove_arrows()
        result, bare = self.render("alpha-bare.png")
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        box = _arrow_extent([{"tail": {"x": 0, "y": 1}, "tip": {"x": 3, "y": 2}}])
        differing = self._diff_confined(with_arrows, bare, box)
        self.assertGreater(differing, 0)
        # (200,100,50,128) over #14283C composites once to (110,70,55); the
        # arrow paints pure ink over that, never a second source blend.
        composited = (110, 70, 55)
        with Image.open(with_arrows) as img:
            self.assertEqual(img.getpixel((0, 0)), (20, 40, 60))  # padding
            self.assertNotEqual(img.getpixel((2, 2)), composited)  # arrow ink
            self.assertEqual(img.getpixel((2, 4)), composited)  # below arrow
            self.assertEqual(img.getpixel((4, 1)), composited)  # right of tip


class TestArrowCropStability(ArrowFixture):
    """C4 (reopened): fixed endpoints across crop and padding revisions.

    The documented native contract: arrow ink is anchored to source pixels,
    so two renders that show the same source pixel through different crops
    or padding must give it exactly the same color. The comparisons map
    aligned overlapping source pixels between the two renders; only the
    crop/padding edit differs, never the arrow endpoints.
    """

    def _render_with(self, arrows: list, crop: dict, padding: int, name: str) -> Path:
        self.edit(arrows=arrows, crop=crop, padding=padding)
        result, output = self.render(name)
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        return output

    def test_arrow_crossing_pane_edge_stable_across_crop_and_padding(self) -> None:
        # Small arrow, factor unchanged by any threshold: pins phase and
        # clip-boundary stability. The revised crop plus new padding put the
        # tail outside the pane, so part of the geometry rasterizes from
        # negative transformed coordinates.
        self.create(lambda p: _make_gray_png(p, width=400, height=380))
        arrows = [{"tail": {"x": 20, "y": 20}, "tip": {"x": 320, "y": 300}}]
        full = self._render_with(arrows, {"x": 0, "y": 0, "width": 400, "height": 380}, 0, "s1.png")
        revised = self._render_with(
            arrows, {"x": 60, "y": 50, "width": 300, "height": 300}, 7, "s2.png"
        )
        with Image.open(full) as a, Image.open(revised) as b:
            for y in range(b.height):
                for x in range(b.width):
                    in_pane = 7 <= x < 7 + 300 and 7 <= y < 7 + 300
                    if not in_pane:
                        # Padding ring: exactly the recipe background.
                        self.assertEqual(b.getpixel((x, y)), (255, 255, 255), (x, y))
                        continue
                    source_x = 60 + x - 7
                    source_y = 50 + y - 7
                    self.assertEqual(
                        a.getpixel((source_x, source_y)), b.getpixel((x, y)), (source_x, source_y)
                    )

    def test_arrow_past_first_sampling_threshold_stable_across_crop(self) -> None:
        # The arrow's own extent (about 4.7M px) crosses the internal 4M
        # supersampling threshold; the revised crop's visible window (3.61M)
        # must not change how the arrow rasterizes.
        self.create(lambda p: _make_gray_png(p, width=2200, height=2200))
        arrows = [{"tail": {"x": 20, "y": 20}, "tip": {"x": 2150, "y": 2150}}]
        full = self._render_with(
            arrows, {"x": 0, "y": 0, "width": 2200, "height": 2200}, 0, "t1.png"
        )
        revised = self._render_with(
            arrows, {"x": 150, "y": 150, "width": 1900, "height": 1900}, 0, "t2.png"
        )
        with Image.open(full) as a, Image.open(revised) as b:
            window = a.crop((150, 150, 2050, 2050))
            self.assertIsNone(ImageChops.difference(window, b).getbbox())

    def test_arrow_past_high_sampling_threshold_stable_across_crop(self) -> None:
        # Same invariant at the 16M threshold: the arrow's own extent
        # (about 16.9M px) selects the lowest sampling factor, and the
        # cropped render must still match the aligned full render exactly.
        self.create(lambda p: _make_gray_png(p, width=4300, height=4000))
        arrows = [{"tail": {"x": 20, "y": 20}, "tip": {"x": 4250, "y": 3950}}]
        full = self._render_with(
            arrows, {"x": 0, "y": 0, "width": 4300, "height": 4000}, 0, "u1.png"
        )
        revised = self._render_with(
            arrows, {"x": 200, "y": 200, "width": 1900, "height": 1900}, 0, "u2.png"
        )
        with Image.open(full) as a, Image.open(revised) as b:
            window = a.crop((200, 200, 2100, 2100))
            self.assertIsNone(ImageChops.difference(window, b).getbbox())


class TestArrowProvenance(ArrowFixture):
    """C6/C7: report values, hashes, determinism, move, and the edit journey."""

    def test_full_report_with_independent_hashes_and_hidden_geometry(self) -> None:
        self.create(_make_gradient_png)
        arrows = [
            {"tail": {"x": 2, "y": 2}, "tip": {"x": 6, "y": 4}},
            {"tail": {"x": 7, "y": 5}, "tip": {"x": 0, "y": 4}},  # hidden by crop
        ]
        recipe = self.edit(
            crop={"x": 2, "y": 1, "width": 4, "height": 3},
            padding=2,
            background="#aabbcc",
            arrows=arrows,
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
            "arrows": arrows,
        }
        report = _read_json(output.with_suffix(".report.json"))
        self.assertEqual(report, expected)
        self.assertEqual(json.loads(result.stdout), expected)
        self.assertNotIn("brief", report)
        self.assertNotIn("path", json.dumps(report))
        self.assertEqual((self.project / "source").read_bytes(), self.image.read_bytes())

    def test_edit_render_revise_move_remove_journey(self) -> None:
        self.create(lambda p: _make_gray_png(p, width=60, height=40))
        source_bytes = self.image.read_bytes()
        first_arrows = [{"tail": {"x": 8, "y": 30}, "tip": {"x": 30, "y": 12}}]
        self.edit(
            crop={"x": 4, "y": 4, "width": 40, "height": 24},
            padding=2,
            arrows=first_arrows,
        )
        result, r1 = self.render("j1.png")
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        # Revise: shift the tail, add a second reversed arrow, keep order.
        revised_arrows = [
            {"tail": {"x": 14, "y": 32}, "tip": {"x": 30, "y": 12}},
            {"tail": {"x": 38, "y": 20}, "tip": {"x": 10, "y": 8}},
        ]
        self.edit(arrows=revised_arrows)
        result, r2 = self.render("j2.png")
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        self.assertNotEqual(r1.read_bytes(), r2.read_bytes())
        result, r2b = self.render("j2b.png")
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        self.assertEqual(r2.read_bytes(), r2b.read_bytes())
        self.assertEqual(
            r2.with_suffix(".report.json").read_bytes(),
            r2b.with_suffix(".report.json").read_bytes(),
        )
        moved = self.tmp / "elsewhere" / "proj"
        moved.parent.mkdir()
        shutil.move(str(self.project), str(moved))
        self.project = moved
        result, r3 = self.render("j3.png")
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        self.assertEqual(r3.read_bytes(), r2.read_bytes())
        self.assertEqual(
            r3.with_suffix(".report.json").read_bytes(),
            r2.with_suffix(".report.json").read_bytes(),
        )
        # Removing the optional field for the last arrow restores the plain
        # render exactly: field removal is the supported no-arrow form.
        self.remove_arrows()
        recipe_text = (self.project / "recipe.json").read_text()
        self.assertNotIn("arrows", recipe_text)
        result, r4 = self.render("j4.png")
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        result, bare = self.render("j4-bare.png")
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        self.assertEqual(r4.read_bytes(), bare.read_bytes())
        self.assertNotIn("arrows", _read_json(r4.with_suffix(".report.json")))
        # The original source never changed through the whole journey.
        self.assertEqual((self.project / "source").read_bytes(), source_bytes)

    def test_no_arrow_spotlight_recipe_matches_retained_prechange_bytes(self) -> None:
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
        self.assertEqual(output.read_bytes(), (BASELINE_DIR / "baseline.png").read_bytes())
        self.assertEqual(
            output.with_suffix(".report.json").read_bytes(),
            (BASELINE_DIR / "baseline.report.json").read_bytes(),
        )
        report = _read_json(output.with_suffix(".report.json"))
        self.assertNotIn("arrows", report)
        self.assertNotIn("arrows", _read_json(self.project / "recipe.json"))


if __name__ == "__main__":
    unittest.main()
