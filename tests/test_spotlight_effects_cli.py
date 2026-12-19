"""CLI subprocess tests for optional spotlight blur and rounded focus windows.

These tests extend the real-CLI spotlight seam with the softer-treatment
contract: optional bounded ``blur_radius``, optional per-region
``corner_radius``, legacy pixel compatibility, blur-then-dim compositing,
rounded source-anchored geometry, and the no-visible-clear-pixel rejection.
Expected pixels come from the documented rules: exact source pixels inside
focus windows, the half-up quantized black overlay outside them, and
Gaussian-blur properties (a constant field is invariant under blur). Where a
blur kernel value is needed, the test recomputes the composition order
independently in-process and trusts only Pillow's kernel, never the render
path under test.
"""

from __future__ import annotations

import json
import unittest
from pathlib import Path

from PIL import Image, ImageFilter

from tests.test_arrows_cli import GR, _make_gray_png
from tests.test_cli_subprocess import _make_png, _read_json, _run_cli
from tests.test_spotlight_cli import (
    SpotlightFixture,
    _make_gradient_png,
    _make_quadrant_png,
    _make_semi_rgba_png,
)


def _make_uniform_png(path: Path, color=(200, 40, 90), width: int = 12, height: int = 8) -> None:
    """Uniform RGB image via the shared CLI-suite helper: any Gaussian blur
    of it is the same image."""
    _make_png(path, width, height, mode="RGB", color=color)


def _make_split_alpha_png(path: Path) -> None:
    """12x8 RGBA image: opaque red left half, fully transparent cyan right half.

    Nonuniform alpha is what distinguishes compositing before blur from
    blurring before compositing: the composited pane holds solid red beside
    the solid background color, so a blurred raw-alpha pane would differ.
    """
    img = Image.new("RGBA", (12, 8))
    for y in range(8):
        for x in range(12):
            img.putpixel((x, y), (240, 10, 20, 255) if x < 6 else (5, 220, 200, 0))
    img.save(path, "PNG")


def _make_gradient_png_16x12(path: Path) -> None:
    """16x12 RGB image where pixel (x, y) is (16 * x, 21 * y, x + y)."""
    img = Image.new("RGB", (16, 12))
    for y in range(12):
        for x in range(16):
            img.putpixel((x, y), (16 * x, 21 * y, x + y))
    img.save(path, "PNG")


def _muldiv255(a: int, b: int) -> int:
    """Pillow's exact 8-bit blend product: round-half-up a*b/255 in integers."""
    tmp = a * b + 128
    return ((tmp >> 8) + tmp) >> 8


def _dim(channel: int, alpha: int) -> int:
    return _muldiv255(channel, 255 - alpha)


class EffectsFixture(SpotlightFixture):
    pass


class TestEffectSchema(EffectsFixture):
    """C1: optional bounded controls, strict rejection, truthful reporting."""

    def test_blur_and_corner_radius_accepted_and_reported(self) -> None:
        self.create(_make_gradient_png)
        spotlight = {
            "opacity": 0.25,
            "blur_radius": 8,
            "regions": [
                {"x": 1, "y": 1, "width": 4, "height": 4, "corner_radius": 2},
                {"x": 6, "y": 3, "width": 2, "height": 3},
            ],
        }
        self.edit(spotlight=spotlight)
        result, output = self.render()
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        report = _read_json(output.with_suffix(".report.json"))
        self.assertEqual(report["spotlight"], spotlight)
        self.assertEqual(json.loads(result.stdout)["spotlight"], spotlight)

    def test_explicit_zero_controls_reported_and_visible(self) -> None:
        self.create(_make_gradient_png)
        self.edit(
            spotlight={
                "opacity": 0.25,
                "blur_radius": 0,
                "regions": [{"x": 1, "y": 1, "width": 4, "height": 4, "corner_radius": 0}],
            }
        )
        result, output = self.render()
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        report = _read_json(output.with_suffix(".report.json"))
        self.assertEqual(report["spotlight"]["blur_radius"], 0)
        self.assertEqual(report["spotlight"]["regions"][0]["corner_radius"], 0)

    def test_boundary_values_accepted(self) -> None:
        self.create(_make_gradient_png)
        for index, (blur, radius) in enumerate(
            ((0.0, 0), (64, 2), (64.0, 2), (2.5, 1), (63.999, 0))
        ):
            with self.subTest(blur=blur, radius=radius):
                self.edit(
                    spotlight={
                        "opacity": 0.25,
                        "blur_radius": blur,
                        "regions": [
                            {"x": 1, "y": 1, "width": 4, "height": 4, "corner_radius": radius}
                        ],
                    }
                )
                result, _ = self.render(f"bound-{index}.png")
                self.assertEqual(result.returncode, 0, msg=result.stderr)

    def test_malformed_blur_radius_rejected(self) -> None:
        self.create(_make_gradient_png)
        good_region = {"x": 1, "y": 1, "width": 2, "height": 2}
        huge = 10**400
        cases: list[tuple[object, str]] = [
            (True, "spotlight.blur_radius must be a finite number"),
            (None, "spotlight.blur_radius must be a finite number"),
            ("8", "spotlight.blur_radius must be a finite number"),
            (-0.5, "spotlight.blur_radius must be a finite number between 0 and 64"),
            (64.5, "spotlight.blur_radius must be a finite number between 0 and 64"),
            (1e999, "spotlight.blur_radius must be a finite number"),
            (huge, "spotlight.blur_radius must be a finite number between 0 and 64"),
            (-huge, "spotlight.blur_radius must be a finite number between 0 and 64"),
        ]
        for index, (blur, word) in enumerate(cases):
            with self.subTest(index=index, blur=blur):
                self.edit(
                    spotlight={"opacity": 0.25, "blur_radius": blur, "regions": [good_region]}
                )
                if blur == 1e999:
                    # Write the non-JSON literal through raw text like the
                    # opacity overflow case: json.dumps cannot emit it.
                    raw = (self.project / "recipe.json").read_text()
                    (self.project / "recipe.json").write_text(
                        raw.replace('"blur_radius": Infinity', '"blur_radius": 1e400')
                    )
                result, output = self.render(f"blur-{index}.png")
                self.assert_rejected(result, output, word)

    def test_malformed_corner_radius_rejected(self) -> None:
        self.create(_make_gradient_png)
        huge = 10**400
        # Region is 4x4, so the corner limit is 2; the assertions require the
        # validator's own diagnostics so a base-revision unknown-field error
        # ("has unknown fields: ['corner_radius']") cannot satisfy them.
        type_cases: list[object] = [True, None, "2", 1.5, 1.0]
        range_cases: list[object] = [-1, 3, huge]
        for index, radius in enumerate(type_cases):
            with self.subTest(kind="type", index=index, radius=radius):
                region = {"x": 1, "y": 1, "width": 4, "height": 4, "corner_radius": radius}
                self.edit(spotlight={"opacity": 0.25, "regions": [region]})
                result, output = self.render(f"corner-t{index}.png")
                self.assert_rejected(
                    result, output, "corner_radius must be a nonnegative integer of at most 2"
                )
        for index, radius in enumerate(range_cases):
            with self.subTest(kind="range", index=index, radius=radius):
                region = {"x": 1, "y": 1, "width": 4, "height": 4, "corner_radius": radius}
                self.edit(spotlight={"opacity": 0.25, "regions": [region]})
                result, output = self.render(f"corner-r{index}.png")
                self.assert_rejected(
                    result, output, "corner_radius must be an integer from 0 through 2"
                )

    def test_unknown_new_keys_rejected_at_both_levels(self) -> None:
        self.create(_make_gradient_png)
        good_region = {"x": 1, "y": 1, "width": 2, "height": 2}
        cases: list[tuple[object, str]] = [
            (
                {"opacity": 0.25, "regions": [good_region], "corner_radius": 2},
                "spotlight has unknown fields",
            ),
            (
                {"opacity": 0.25, "blur": 8, "regions": [good_region]},
                "spotlight has unknown fields",
            ),
            (
                {"opacity": 0.25, "regions": [dict(good_region, corner=1)]},
                "spotlight.regions[0] has unknown fields",
            ),
            (
                {"opacity": 0.25, "regions": [dict(good_region, blur_radius=8)]},
                "spotlight.regions[0] has unknown fields",
            ),
            # The crop rectangle keeps exactly its four keys.
            (
                "CROP",
                "crop has unknown fields",
            ),
        ]
        for index, (spotlight, word) in enumerate(cases):
            with self.subTest(index=index, spotlight=spotlight):
                if spotlight == "CROP":
                    self.edit(crop={"x": 0, "y": 0, "width": 8, "height": 6, "corner_radius": 2})
                else:
                    self.edit(spotlight=spotlight)
                result, output = self.render(f"unknown-{index}.png")
                self.assert_rejected(result, output, word)


class TestBlurAndDimPixels(EffectsFixture):
    """C2: exact focus pixels, processed surround, untouched padding, arrows last."""

    def test_explicit_zero_controls_render_legacy_bytes(self) -> None:
        self.create(_make_quadrant_png)
        self.edit(
            spotlight={"opacity": 0.55, "regions": [{"x": 2, "y": 0, "width": 2, "height": 2}]}
        )
        result, legacy = self.render("legacy.png")
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        self.edit(
            spotlight={
                "opacity": 0.55,
                "blur_radius": 0,
                "regions": [{"x": 2, "y": 0, "width": 2, "height": 2, "corner_radius": 0}],
            }
        )
        result, zeros = self.render("zeros.png")
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        self.assertEqual(zeros.read_bytes(), legacy.read_bytes())

    def test_uniform_pane_with_max_blur_and_opacity_zero_is_byte_identical(self) -> None:
        """A Gaussian blur of a constant field is that constant, so a uniform
        pane at opacity 0 must equal the plain render byte for byte - including
        every padding pixel of the contrasting background."""
        self.create(_make_uniform_png)
        self.edit(padding=2, background="#00FF00")
        result, plain = self.render("plain.png")
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        self.edit(
            spotlight={
                "opacity": 0,
                "blur_radius": 64,
                "regions": [{"x": 4, "y": 2, "width": 4, "height": 4}],
            }
        )
        result, blurred = self.render("blurred.png")
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        self.assertEqual(blurred.read_bytes(), plain.read_bytes())

    def test_blur_only_spreads_a_marker_and_preserves_focus_and_padding(self) -> None:
        """One bright marker on a dark pane: the surround next to the focus
        window gains blurred values while focus pixels, every padding pixel,
        and the far pane corner keep their exact plain-render values."""
        img = Image.new("RGB", (30, 20), (0, 0, 0))
        for y in range(8, 12):
            for x in range(13, 17):
                img.putpixel((x, y), (255, 255, 255))
        img.save(self.tmp / "marker.png")
        self.image = self.tmp / "marker.png"
        result = _run_cli(
            "create", str(self.image), str(self.project), "--brief", "b", cwd=self.tmp
        )
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        self.edit(padding=1, background="#336699")
        result, plain = self.render("plain.png")
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        spotlight = {
            "opacity": 0,
            "blur_radius": 2,
            "regions": [{"x": 12, "y": 7, "width": 6, "height": 6}],
        }
        self.edit(spotlight=spotlight)
        result, blurred = self.render("blurred.png")
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        result, again = self.render("blurred-2.png")
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        self.assertEqual(again.read_bytes(), blurred.read_bytes())
        with Image.open(plain) as p, Image.open(blurred) as b:
            self.assertEqual(b.size, (32, 22))
            changed = 0
            for y in range(22):
                for x in range(32):
                    in_pane = 1 <= x < 31 and 1 <= y < 21
                    in_focus = 13 <= x < 19 and 8 <= y < 14
                    if not in_pane or in_focus:
                        self.assertEqual(b.getpixel((x, y)), p.getpixel((x, y)), (x, y))
                    elif b.getpixel((x, y)) != p.getpixel((x, y)):
                        changed += 1
            self.assertGreater(changed, 0)
            # The far pane corner sits far outside the small kernel's reach.
            self.assertEqual(b.getpixel((1, 1)), (0, 0, 0))
            self.assertEqual(b.getpixel((0, 0)), (51, 102, 153))

    def test_blur_then_dim_matches_independent_recomposition(self) -> None:
        """Full-grid oracle for the documented order: blur the pane, then blend
        the quantized black overlay. The test recomputes the composition with
        Pillow's kernel and the exact 8-bit blend product; only the kernel
        itself is trusted library output, never the render path under test."""
        self.create(_make_quadrant_png)
        self.edit(padding=1, background="#202020")
        opacity = 0.55
        blur = 2.0
        alpha = int(opacity * 255 + 0.5)
        self.edit(
            spotlight={
                "opacity": opacity,
                "blur_radius": blur,
                "regions": [{"x": 0, "y": 0, "width": 2, "height": 2}],
            }
        )
        result, output = self.render()
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        with Image.open(self.image) as source:
            # Independent composition: source -> composited pane -> Gaussian
            # blur -> black overlay blended at the quantized alpha.
            pane = source.convert("RGBA").filter(ImageFilter.GaussianBlur(blur))
            expected = Image.new("RGB", (6, 6), (32, 32, 32))
            for y in range(4):
                for x in range(4):
                    r, g, bb = pane.getpixel((x, y))[:3]
                    cleared = x < 2 and y < 2
                    if cleared:
                        # Cleared pixels stay exactly the plain composited render.
                        r, g, bb = source.getpixel((x, y))
                    else:
                        r, g, bb = _dim(r, alpha), _dim(g, alpha), _dim(bb, alpha)
                    expected.putpixel((x + 1, y + 1), (r, g, bb))
        with Image.open(output) as img:
            for y in range(6):
                for x in range(6):
                    self.assertEqual(img.getpixel((x, y)), expected.getpixel((x, y)), (x, y))

    def test_rgba_source_blurs_after_single_composite(self) -> None:
        self.create(_make_semi_rgba_png)
        self.edit(
            padding=1,
            background="#14283C",
            spotlight={
                "opacity": 0.5,
                "blur_radius": 64,
                "regions": [{"x": 0, "y": 0, "width": 2, "height": 4}],
            },
        )
        result, output = self.render()
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        # The uniform semi-alpha pane composites once to (110, 70, 55); a
        # Gaussian blur of that constant field is unchanged; dimming at
        # alpha 128 then maps each channel by the exact blend product.
        composited = (110, 70, 55)
        dimmed = tuple(_dim(c, 128) for c in composited)
        with Image.open(output) as img:
            for y in range(6):
                for x in range(6):
                    if not (1 <= x < 5 and 1 <= y < 5):
                        self.assertEqual(img.getpixel((x, y)), (20, 40, 60), (x, y))
                    elif x < 3:
                        self.assertEqual(img.getpixel((x, y)), composited, (x, y))
                    else:
                        self.assertEqual(img.getpixel((x, y)), dimmed, (x, y))

    def test_arrows_paint_after_blur_and_dim(self) -> None:
        self.create(_make_gray_png)
        self.edit(
            spotlight={
                "opacity": 0.5,
                "blur_radius": 8,
                "regions": [{"x": 0, "y": 2, "width": 48, "height": 4}],
            },
            arrows=[{"tail": {"x": 2, "y": 4}, "tip": {"x": 42, "y": 4}}],
        )
        result, output = self.render()
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        with Image.open(output) as img:
            # Arrow ink sits above both layers: core black over the cleared
            # focus rows, halo white over the blurred and dimmed surround.
            self.assertEqual(img.getpixel((10, 3)), (0, 0, 0))
            self.assertEqual(img.getpixel((10, 0)), (255, 255, 255))
            # Untouched by arrow ink: cleared focus keeps the exact source
            # pixel; the processed surround keeps the blurred (constant, so
            # unchanged) and dimmed gray.
            self.assertEqual(img.getpixel((47, 4)), GR)
            self.assertEqual(img.getpixel((47, 9)), tuple(_dim(c, 128) for c in GR))


class TestRoundedFocusPixels(EffectsFixture):
    """C3: rounded windows anchored to the source, unioned once, never re-rounded."""

    def test_rounded_window_clears_arc_and_cuts_corners(self) -> None:
        """A rounded window is a rectangle with quarter-circle corners of the
        given radius; expected pixels are hand-derived from that geometry."""
        self.create(_make_gradient_png_16x12)
        self.edit(
            spotlight={
                "opacity": 1.0,
                "regions": [{"x": 4, "y": 3, "width": 8, "height": 6, "corner_radius": 3}],
            }
        )
        result, output = self.render()
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        with Image.open(self.image) as source, Image.open(output) as img:
            # The window spans source x 4..11, y 3..8 with corner circles of
            # radius 3 centered at (7, 6) and (9, 6); top/bottom centers meet.
            # Pixel centers (5.5, 3.5) and (4.5, 4.5) are inside the arc.
            for pixel in (
                (7, 3),
                (8, 3),
                (7, 6),
                (8, 5),
                (5, 4),
                (10, 4),
                (7, 8),
                (8, 8),
                (5, 3),
                (4, 4),
            ):
                # Top/bottom straight band, interior, and pixels strictly
                # inside a corner circle (distance < 3): cleared.
                self.assertEqual(img.getpixel(pixel), source.getpixel(pixel), pixel)
            for pixel in ((4, 3), (11, 3), (4, 8), (11, 8), (3, 3), (12, 9)):
                # Corner pixels and points strictly outside every corner
                # circle (distance > 3): dimmed at opacity 1.
                self.assertEqual(img.getpixel(pixel), (0, 0, 0), pixel)

    def test_rounded_geometry_stays_source_anchored_across_revisions(self) -> None:
        """Every source pixel must render identically under two different
        crop/padding views; a renderer that rounds the clipped rectangle
        instead of the source-anchored window breaks this equality."""
        self.create(_make_gradient_png_16x12)
        spotlight = {
            "opacity": 0.5,
            "regions": [{"x": 4, "y": 3, "width": 8, "height": 6, "corner_radius": 3}],
        }
        self.edit(
            crop={"x": 2, "y": 1, "width": 8, "height": 7},
            padding=0,
            spotlight=spotlight,
        )
        result, tight = self.render("tight.png")
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        self.edit(
            crop={"x": 0, "y": 0, "width": 16, "height": 12},
            padding=2,
            spotlight=spotlight,
        )
        result, wide = self.render("wide.png")
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        with Image.open(tight) as a, Image.open(wide) as b:
            self.assertEqual(a.size, (8, 7))
            self.assertEqual(b.size, (20, 16))
            for sy in range(1, 8):
                for sx in range(2, 10):
                    # tight: padding 0, crop origin (2, 1); wide: padding 2,
                    # crop origin (0, 0).
                    self.assertEqual(
                        a.getpixel((sx - 2, sy - 1)), b.getpixel((sx + 2, sy + 2)), (sx, sy)
                    )

    def test_overlapping_rounded_regions_clear_union_exactly(self) -> None:
        self.create(_make_gradient_png_16x12)
        self.edit(padding=1, background="#5C5C5C")
        result, plain = self.render("plain.png")
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        self.edit(
            spotlight={
                "opacity": 0.5,
                "blur_radius": 2,
                "regions": [
                    {"x": 3, "y": 3, "width": 6, "height": 6, "corner_radius": 2},
                    {"x": 6, "y": 3, "width": 6, "height": 6, "corner_radius": 2},
                ],
            }
        )
        result, output = self.render()
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        with Image.open(plain) as p, Image.open(output) as img:
            cleared = 0
            for y in range(14):
                for x in range(18):
                    # Map output back to source. A 6x6 window with radius 2
                    # keeps its straight bands uncut: the vertical band covers
                    # x 5..6 across the full height and the horizontal band
                    # covers y 5..6 across the full width, for each window.
                    sx, sy = x - 1, y - 1
                    in_first = 3 <= sx < 9 and 3 <= sy < 9
                    in_second = 6 <= sx < 12 and 3 <= sy < 9
                    in_band = (
                        (5 <= sx <= 6 or 5 <= sy <= 6)
                        if in_first
                        else (8 <= sx <= 9 or 5 <= sy <= 6)
                        if in_second
                        else False
                    )
                    if in_band:
                        # Union pixels equal the plain render exactly,
                        # including the overlap, however much windows overlap.
                        self.assertEqual(img.getpixel((x, y)), p.getpixel((x, y)), (x, y))
                        cleared += 1
                    elif not in_first and not in_second and 3 <= sy < 9 and 2 <= sx < 13:
                        # Between and beside the windows the pane is processed.
                        self.assertNotEqual(img.getpixel((x, y)), p.getpixel((x, y)), (x, y))
            self.assertGreater(cleared, 0)

    def test_rounded_window_with_no_visible_clear_pixel_rejects(self) -> None:
        self.create(_make_gradient_png_16x12)
        self.edit(
            crop={"x": 11, "y": 0, "width": 1, "height": 1},
            spotlight={
                "opacity": 0.5,
                "regions": [{"x": 0, "y": 0, "width": 12, "height": 12, "corner_radius": 5}],
            },
        )
        result, output = self.render()
        self.assert_rejected(result, output, "no visible clear pixel")
        self.assertEqual(
            _read_json(self.project / "recipe.json")["spotlight"]["regions"][0]["corner_radius"],
            5,
        )

    def test_rounded_window_visible_through_a_larger_crop_renders(self) -> None:
        """The same recipe from the rejection test renders once the crop sees
        the window body, so the rejection is geometric, not a parse ban."""
        self.create(_make_gradient_png_16x12)
        self.edit(
            spotlight={
                "opacity": 0.5,
                "regions": [{"x": 0, "y": 0, "width": 12, "height": 12, "corner_radius": 5}],
            }
        )
        result, output = self.render()
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        with Image.open(self.image) as source, Image.open(output) as img:
            self.assertEqual(img.getpixel((6, 6)), source.getpixel((6, 6)))


class TestEffectProvenance(EffectsFixture):
    """C4: source/recipe immutability and failure cleanup with the new controls."""

    def test_render_with_effects_never_touches_source_or_recipe(self) -> None:
        self.create(_make_gradient_png_16x12)
        self.edit(
            padding=1,
            background="#aabbcc",
            spotlight={
                "opacity": 0.25,
                "blur_radius": 3.5,
                "regions": [
                    {"x": 4, "y": 3, "width": 6, "height": 5, "corner_radius": 2},
                    {"x": 10, "y": 2, "width": 4, "height": 4},
                ],
            },
        )
        recipe_bytes = (self.project / "recipe.json").read_bytes()
        source_bytes = (self.project / "source").read_bytes()
        result, output = self.render()
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        self.assertEqual((self.project / "recipe.json").read_bytes(), recipe_bytes)
        self.assertEqual((self.project / "source").read_bytes(), source_bytes)
        report = _read_json(output.with_suffix(".report.json"))
        self.assertEqual(report["spotlight"]["blur_radius"], 3.5)
        self.assertEqual(report["spotlight"]["regions"][0]["corner_radius"], 2)
        self.assertNotIn("corner_radius", report["spotlight"]["regions"][1])


class TestEffectEdges(EffectsFixture):
    """Edge checks kept from the independent review: alpha/blur ordering,
    crop-boundary blur sampling, zero-effect no-clear rejection, artifact
    collision ownership, and extreme hidden rounded geometry."""

    def _assert_collision_sentinels_kept(self, name: str, sentinel_on: str) -> None:
        """Pre-existing output or report entries stay owned by their writer."""
        output = self.tmp / name
        if sentinel_on == "png":
            sentinel_path, sibling = output, output.with_suffix(".report.json")
        else:
            sentinel_path, sibling = output.with_suffix(".report.json"), output
        sentinel_path.write_bytes(b"owned by another caller")
        result, _ = self.render(name)
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertNotIn("Traceback", result.stderr)
        self.assertEqual(sentinel_path.read_bytes(), b"owned by another caller")
        self.assertFalse(sibling.exists())

    def test_nonuniform_rgba_composites_before_blur(self) -> None:
        """The pane handed to Gaussian blur is the already-composited opaque
        pane: solid red beside the solid background color. Blurring the raw
        RGBA before compositing would mix red with transparent cyan instead
        and every surround pixel would differ. The blur kernel is trusted
        library output; the composited pane and the comparison order are
        derived independently of the render path under test."""
        self.create(_make_split_alpha_png)
        self.edit(background="#14283C", padding=2)
        result, plain = self.render("plain.png")
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        self.edit(
            spotlight={
                "opacity": 0,
                "blur_radius": 2.5,
                "regions": [{"x": 4, "y": 2, "width": 4, "height": 4}],
            }
        )
        result, output = self.render()
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        expected = Image.new("RGB", (12, 8), (20, 40, 60))
        for y in range(8):
            for x in range(6):
                expected.putpixel((x, y), (240, 10, 20))
        blurred = expected.filter(ImageFilter.GaussianBlur(2.5))
        with Image.open(output) as img, Image.open(plain) as original:
            for y in range(12):
                for x in range(16):
                    sx, sy = x - 2, y - 2
                    in_pane = 0 <= sx < 12 and 0 <= sy < 8
                    in_focus = in_pane and 4 <= sx < 8 and 2 <= sy < 6
                    value = (
                        original.getpixel((x, y))
                        if not in_pane or in_focus
                        else blurred.getpixel((sx, sy))
                    )
                    self.assertEqual(img.getpixel((x, y)), value, (x, y))

    def test_blur_sampling_stops_at_crop_boundary(self) -> None:
        """The crop equals a black rectangle exactly, so the cropped pane is
        uniform: if blur sampled one pixel past the crop into the white
        source, the pane edges would go gray and differ from the plain render."""
        img = Image.new("RGB", (24, 20), (255, 255, 255))
        for y in range(5, 15):
            for x in range(6, 18):
                img.putpixel((x, y), (0, 0, 0))
        img.save(self.tmp / "block.png")
        self.image = self.tmp / "block.png"
        result = _run_cli(
            "create", str(self.image), str(self.project), "--brief", "b", cwd=self.tmp
        )
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        self.edit(
            crop={"x": 6, "y": 5, "width": 12, "height": 10},
            padding=3,
            background="#12AB34",
        )
        result, plain = self.render("plain.png")
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        self.edit(
            spotlight={
                "opacity": 0,
                "blur_radius": 4,
                "regions": [{"x": 10, "y": 8, "width": 4, "height": 4, "corner_radius": 2}],
            }
        )
        result, output = self.render()
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        self.assertEqual(output.read_bytes(), plain.read_bytes())

    def test_no_clear_rejects_even_when_effects_are_zero_and_owns_collisions(self) -> None:
        """The geometric no-clear rejection fires at opacity 0 with no blur,
        and it never disturbs artifacts another writer already owns."""
        self.create(lambda p: _make_uniform_png(p, color=(110, 160, 210), width=16, height=12))
        self.edit(
            crop={"x": 11, "y": 0, "width": 1, "height": 1},
            spotlight={
                "opacity": 0,
                "blur_radius": 0,
                "regions": [{"x": 0, "y": 0, "width": 12, "height": 12, "corner_radius": 5}],
            },
        )
        recipe = (self.project / "recipe.json").read_bytes()
        source = (self.project / "source").read_bytes()
        result, output = self.render()
        self.assert_rejected(result, output, "no visible clear pixel")
        self._assert_collision_sentinels_kept("existing.png", "png")
        self._assert_collision_sentinels_kept("existing-report.png", "report")
        self.assertEqual((self.project / "recipe.json").read_bytes(), recipe)
        self.assertEqual((self.project / "source").read_bytes(), source)

    def test_new_controls_keep_output_and_report_collision_ownership(self) -> None:
        """A recipe using the new controls renders, then refuses collisions
        without touching the owned entries, the recipe, or the source."""
        self.create(lambda p: _make_uniform_png(p, color=(110, 160, 210), width=16, height=12))
        self.edit(
            spotlight={
                "opacity": 0.25,
                "blur_radius": 2.5,
                "regions": [{"x": 4, "y": 3, "width": 6, "height": 6, "corner_radius": 3}],
            }
        )
        result, _ = self.render("admitted-before-collision.png")
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        recipe = (self.project / "recipe.json").read_bytes()
        source = (self.project / "source").read_bytes()
        self._assert_collision_sentinels_kept("collision-output.png", "png")
        self._assert_collision_sentinels_kept("collision-report.png", "report")
        self.assertEqual((self.project / "recipe.json").read_bytes(), recipe)
        self.assertEqual((self.project / "source").read_bytes(), source)

    def test_hidden_rounded_windows_at_extreme_source_coordinates(self) -> None:
        """A rounded window anchored far outside a small crop stays hidden
        without shifting or corrupting the visible window's geometry."""
        self.create(lambda p: _make_uniform_png(p, color=(110, 160, 210), width=4000, height=2000))
        self.edit(
            crop={"x": 1, "y": 1, "width": 12, "height": 10},
            padding=2,
            spotlight={
                "opacity": 1,
                "blur_radius": 2.5,
                "regions": [
                    {"x": 3, "y": 3, "width": 6, "height": 6, "corner_radius": 3},
                    {"x": 3990, "y": 1990, "width": 10, "height": 10, "corner_radius": 5},
                ],
            },
        )
        result, output = self.render()
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        with Image.open(output) as img:
            self.assertEqual(img.size, (16, 14))
            self.assertEqual(img.getpixel((0, 0)), (255, 255, 255))  # padding
            self.assertEqual(img.getpixel((7, 7)), (110, 160, 210))  # cleared window
            self.assertEqual(img.getpixel((2, 2)), (0, 0, 0))  # dimmed surround


if __name__ == "__main__":
    unittest.main()
