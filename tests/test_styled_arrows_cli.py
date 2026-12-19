"""CLI subprocess tests for styled SVG arrows rendered from one packaged profile.

These tests drive the real CLI seam with independent oracles: exit codes,
stderr diagnostics, stdout JSON, file bytes, and pixel values hand-derived
from the settled profile contract (tail width 42% of shaft width, taper
exponent 1.5, head length = head size, head half width 42% of head size,
72% head/distance ceiling, 23.1% rounding ceiling, 84% head base). No
production geometry or profile module feeds the expected values.
"""

from __future__ import annotations

import hashlib
import json
import shutil
import time
import unittest
from pathlib import Path

from PIL import Image

from tests.test_arrows_cli import PUBLIC_SOURCE, ArrowFixture, _make_gray_png
from tests.test_cli_subprocess import REPO, _read_json, _run_cli
from tests.test_spotlight_cli import _make_gradient_png, _make_semi_rgba_png

ASSET = REPO / "framecraft" / "assets" / "tapered-v1.svg"

RED = (229, 72, 77)
BLUE = (46, 90, 172)
BLACK = (0, 0, 0)
WHITE = (255, 255, 255)
GR = (100, 150, 200)


def _style(**overrides) -> dict:
    style = {
        "template": "tapered-v1",
        "color": "#E5484D",
        "shaft_width": 20.0,
        "head_size": 80.0,
        "bend": 0.0,
        "rounding": 3.0,
        "border_width": 0.0,
        "glow_sigma": 0.0,
    }
    style.update(overrides)
    return style


def _resolved(**overrides) -> dict:
    """Report-side expectation: numbers normalized to floats, color upper."""
    expected = _style(**overrides)
    return {
        key: (
            value
            if key == "template"
            else value.upper()
            if key == "color" and isinstance(value, str)
            else float(value)
        )
        for key, value in expected.items()
    }


class StyledArrowFixture(ArrowFixture):
    def edit_styled(self, style: object, tail=(60, 110), tip=(370, 110), **recipe_updates):
        arrows = [
            {
                "tail": {"x": tail[0], "y": tail[1]},
                "tip": {"x": tip[0], "y": tip[1]},
                "style": style,
            }
        ]
        return self.edit(arrows=arrows, **recipe_updates)


class TestStyledSchema(StyledArrowFixture):
    """C1: explicit opt-in style, strict shape, fit rules, no partial exports."""

    def test_valid_style_renders_and_report_mirrors_resolved_fields(self) -> None:
        self.create(lambda p: _make_gray_png(p, width=430, height=320))
        self.edit_styled(
            _style(color="#e5484d", shaft_width=20, head_size=60, bend=-5, rounding=1.5)
        )
        result, output = self.render()
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        report = _read_json(output.with_suffix(".report.json"))
        self.assertEqual(
            report["arrows"][0],
            {
                "tail": {"x": 60, "y": 110},
                "tip": {"x": 370, "y": 110},
                "style": {
                    **_resolved(
                        color="#e5484d", shaft_width=20, head_size=60, bend=-5, rounding=1.5
                    ),
                    "template_sha256": hashlib.sha256(ASSET.read_bytes()).hexdigest(),
                },
            },
        )
        self.assertEqual(json.loads(result.stdout)["arrows"], report["arrows"])

    def test_legacy_and_styled_arrows_coexist_with_exact_report_mirrors(self) -> None:
        self.create(_make_gradient_png)
        legacy = {"tail": {"x": 1, "y": 1}, "tip": {"x": 6, "y": 4}}
        styled = {
            "tail": {"x": 1, "y": 5},
            "tip": {"x": 7, "y": 3},
            "style": _style(head_size=4, shaft_width=2, rounding=0.5, bend=0),
        }
        self.edit(arrows=[legacy, styled])
        result, output = self.render()
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        report = _read_json(output.with_suffix(".report.json"))
        self.assertEqual(report["arrows"][0], legacy)
        self.assertEqual(
            report["arrows"][1]["style"],
            {
                **_resolved(head_size=4, shaft_width=2, rounding=0.5, bend=0),
                "template_sha256": hashlib.sha256(ASSET.read_bytes()).hexdigest(),
            },
        )

    def test_malformed_styles_rejected_with_specific_diagnostics(self) -> None:
        # Source 430x320 (diagonal 538.516...), anchors 310 apart: head_size
        # stays under 223.2 so the non-fit cases fail for their own reason.
        self.create(lambda p: _make_gray_png(p, width=430, height=320))
        good = _style(head_size=60)
        cases: list[tuple[object, str]] = [
            (None, "arrows[0].style must be a JSON object"),
            # A string is a style preset reference now, not a malformed
            # object; without a named recipe style it rejects as a preset
            # without a style.
            ("red", 'arrows[0].style "red" requires a recipe style'),
            ({}, "arrows[0].style.template must be"),
            ({k: v for k, v in good.items() if k != "glow_sigma"}, "glow_sigma"),
            ({**good, "glow": 1}, "unknown fields"),
            ({**good, "template": "tapered-v2"}, "template"),
            ({**good, "template": "sharp-v1"}, "template"),
            ({**good, "color": "#fff"}, "color"),
            ({**good, "color": "#GGGGGG"}, "color"),
            ({**good, "color": "red"}, "color"),
            ({**good, "color": "#E5484DD"}, "color"),
            ({**good, "shaft_width": True}, "shaft_width"),
            ({**good, "head_size": False}, "head_size"),
            ({**good, "bend": None}, "bend"),
            ({**good, "rounding": "3"}, "rounding"),
            ({**good, "border_width": [1]}, "border_width"),
            ({**good, "glow_sigma": float("nan")}, "not valid JSON"),
            ({**good, "shaft_width": 0}, "shaft_width must be a positive number"),
            ({**good, "head_size": 0}, "head_size must be a positive number"),
            ({**good, "shaft_width": -3}, "positive"),
            ({**good, "rounding": -0.1}, "nonnegative"),
            ({**good, "border_width": -1}, "nonnegative"),
            ({**good, "glow_sigma": -2}, "nonnegative"),
            ({**good, "head_size": 224}, "at most 72%"),
            ({**good, "head_size": 60, "rounding": 14}, "at most 23.1%"),
            ({**good, "head_size": 60, "shaft_width": 51}, "head base"),
            (_style(head_size=4, shaft_width=2, rounding=0.5, bend=1e6), "diagonal"),
        ]
        for index, (style, word) in enumerate(cases):
            with self.subTest(index=index):
                self.edit_styled(style)
                result, output = self.render(f"bad-{index}.png")
                self.assert_rejected(result, output, word)

    def test_fit_boundaries_admitted_at_exact_ceilings(self) -> None:
        self.create(lambda p: _make_gray_png(p, width=430, height=320))
        # Distance 310: 72% is 223.2. Head base 84% of 223 is 187.32, minus
        # twice rounding 5.1 leaves 177.12 for the shaft.
        self.edit_styled(_style(head_size=223, shaft_width=177.1, rounding=5.1, bend=0))
        result, _ = self.render("fit.png")
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        # Source diagonal 536.004: a bend just inside it is admitted.
        self.edit_styled(_style(head_size=100, shaft_width=78, rounding=3, bend=536.0))
        result, _ = self.render("fit-bend.png")
        self.assertEqual(result.returncode, 0, msg=result.stderr)

    def test_extreme_finite_values_reject_cleanly_before_resource_checks(self) -> None:
        self.create(lambda p: _make_gray_png(p, width=430, height=320))
        cases = [
            _style(head_size=1e308, shaft_width=1, rounding=0),
            _style(head_size=4, shaft_width=1e308, rounding=0),
            _style(head_size=4, shaft_width=1, rounding=1e308),
            _style(head_size=4, shaft_width=1, bend=1e308),
            _style(head_size=4, shaft_width=1, border_width=1e308),
            _style(head_size=4, shaft_width=1, glow_sigma=1e308),
        ]
        for index, style in enumerate(cases):
            with self.subTest(index=index):
                self.edit_styled(style)
                result, output = self.render(f"extreme-{index}.png")
                self.assert_rejected(result, output, "framecraft:")
                self.assertNotIn("Traceback", result.stderr)

    def test_overflowing_integer_style_rejects_as_nonfinite(self) -> None:
        self.create(lambda p: _make_gray_png(p, width=430, height=320))
        self.edit_styled(_style(head_size=60))
        raw = (self.project / "recipe.json").read_text()
        self.assertIn('"head_size": 60', raw)
        (self.project / "recipe.json").write_text(
            raw.replace('"head_size": 60', '"head_size": 1e400', 1)
        )
        result, output = self.render()
        self.assert_rejected(result, output, "head_size must be a finite number")

    def test_excessive_effects_reject_before_allocation(self) -> None:
        self.create(lambda p: _make_gray_png(p, width=430, height=320))
        # (1024 + 2*overscan)^2 <= 40M pins overscan at 2650: glow 500 needs
        # 5.4*500 + 2 = 2702 and border 2700 needs 2702 as well. Both reject
        # before any bitmap is allocated; glow 400 and border 2600 stay in.
        for index, (style, word) in enumerate(
            (
                (_style(head_size=60, glow_sigma=500), "styled-arrow budget"),
                (_style(head_size=60, border_width=2700), "styled-arrow budget"),
            )
        ):
            with self.subTest(index=index):
                self.edit_styled(style)
                result, output = self.render(f"effect-{index}.png")
                self.assert_rejected(result, output, word)
        self.edit_styled(_style(head_size=60, glow_sigma=400, border_width=0))
        result, _ = self.render("effect-ok-glow.png")
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        self.edit_styled(_style(head_size=60, glow_sigma=0, border_width=2600))
        result, _ = self.render("effect-ok-border.png")
        self.assertEqual(result.returncode, 0, msg=result.stderr)

    def test_duplicate_style_keys_rejected(self) -> None:
        self.create(_make_gradient_png)
        recipe_text = (self.project / "recipe.json").read_text()
        # Strip trailing whitespace before removing the closing brace, so any
        # trailing newline or spaces cannot leak into the injected fragment.
        # The raw duplicate "template" key must stay: a json.loads roundtrip
        # would erase the very duplicate this test requires to be diagnosed.
        stripped = recipe_text.rstrip()
        tampered = stripped[:-1] + (
            ', "arrows": [{"tail": {"x": 1, "y": 1}, "tip": {"x": 7, "y": 3}, '
            '"style": {"template": "tapered-v1", "template": "tapered-v1"}}]}'
        )
        (self.project / "recipe.json").write_text(tampered)
        result, output = self.render()
        self.assert_rejected(result, output, "duplicate")


class TestStyledPixels(StyledArrowFixture):
    """C2/C5: literal pixel oracles from the documented profile contract."""

    def test_reference_geometry_oracles(self) -> None:
        self.create(lambda p: _make_gray_png(p, width=430, height=220))
        self.edit_styled(_style(), tail=(60, 110), tip=(370, 110))
        result, output = self.render()
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        with Image.open(output) as img:
            y = 110
            # Rounded tail cap: radius 0.42*20/2 = 4.2, so ink at 4px behind
            # the tail and none at 7px behind it.
            self.assertEqual(img.getpixel((60, y)), RED)
            self.assertEqual(img.getpixel((56, y)), RED)
            self.assertEqual(img.getpixel((53, y)), GR)
            # Tapered shaft: half-width 4.22 near the tail (s=6 of the 236
            # sweep) and 9.42 near the head base (s=220). The fill edges sit
            # at y=105.77 and y=114.23, so full red reaches rows 106..113
            # and clean source starts at rows 104 and 115: probe rows inside
            # those on the wide side and one row further on the tight side.
            self.assertEqual(img.getpixel((66, y - 3)), RED)
            self.assertEqual(img.getpixel((66, y + 3)), RED)
            self.assertEqual(img.getpixel((66, y - 4)), RED)
            self.assertEqual(img.getpixel((66, y - 6)), GR)
            self.assertEqual(img.getpixel((280, y - 8)), RED)
            self.assertEqual(img.getpixel((280, y + 8)), RED)
            self.assertEqual(img.getpixel((280, y - 11)), GR)
            # Rigid head: the rounded apex reaches about x=368.6 on the axis
            # (corner rounding 3 pulls the vertex back), and the half-width
            # grows as 33.6*(depth/80) from the tip.
            self.assertEqual(img.getpixel((365, y)), RED)
            self.assertEqual(img.getpixel((371, y)), GR)
            self.assertEqual(img.getpixel((330, y - 15)), RED)
            self.assertEqual(img.getpixel((330, y + 15)), RED)
            self.assertEqual(img.getpixel((330, y - 19)), GR)
            self.assertEqual(img.getpixel((300, y - 28)), RED)
            self.assertEqual(img.getpixel((300, y + 28)), RED)
            self.assertEqual(img.getpixel((300, y - 31)), GR)
            self.assertEqual(img.getpixel((292, y - 32)), RED)
            self.assertEqual(img.getpixel((292, y + 31)), RED)

    def test_head_raster_identical_across_shorter_and_longer_reach(self) -> None:
        # Same tip, same tangent (bend 0), same head 94: the union outline
        # beyond the head base cannot depend on the shaft length, so every
        # pixel from the base line onward must be identical. The short case
        # is the admitted Home-style 160 reach with a 94 head.
        self.create(lambda p: _make_gray_png(p, width=520, height=260))
        outputs = []
        for name, tail_x in (("short", 326), ("long", 246)):
            self.edit_styled(
                _style(shaft_width=28.0, head_size=94.0, rounding=8.0),
                tail=(tail_x, 130),
                tip=(486, 130),
            )
            result, output = self.render(f"reach-{name}.png")
            self.assertEqual(result.returncode, 0, msg=result.stderr)
            outputs.append(output)
        base_x = 486 - 94  # head base line: everything beyond is head only
        with Image.open(outputs[0]) as short_img, Image.open(outputs[1]) as long_img:
            short_px = short_img.load()
            long_px = long_img.load()
            for x in range(base_x, 520):
                for yy in range(260):
                    self.assertEqual(short_px[x, yy], long_px[x, yy], (x, yy))

    def test_head_halfwidth_unchanged_by_reach(self) -> None:
        # Independent width measurement at half head depth: expected
        # half-width is 0.42*head_size*(1 - 0.5) = 19.74 for head 94.
        self.create(lambda p: _make_gray_png(p, width=520, height=260))
        for name, tail_x in (("short", 326), ("long", 246)):
            with self.subTest(reach=name):
                self.edit_styled(
                    _style(shaft_width=28.0, head_size=94.0, rounding=8.0),
                    tail=(tail_x, 130),
                    tip=(486, 130),
                )
                result, output = self.render(f"width-{name}.png")
                self.assertEqual(result.returncode, 0, msg=result.stderr)
                with Image.open(output) as img:
                    column = 486 - 47  # half head depth
                    top = next(yy for yy in range(260) if img.getpixel((column, yy)) != GR)
                    bottom = next(
                        yy for yy in range(259, -1, -1) if img.getpixel((column, yy)) != GR
                    )
                    measured_half = (bottom - top + 1) / 2
                    self.assertLess(abs(measured_half - 19.74), 1.6, measured_half)

    def test_bend_signs_mirror_exactly(self) -> None:
        self.create(lambda p: _make_gray_png(p, width=460, height=320))
        renders = {}
        for sign in (+1, -1):
            self.edit_styled(
                _style(bend=40.0 * sign, head_size=70.0), tail=(70, 160), tip=(390, 160)
            )
            result, output = self.render(f"mirror-{sign}.png")
            self.assertEqual(result.returncode, 0, msg=result.stderr)
            renders[sign] = output
        # The two poses are exact geometric mirrors about the chord axis, so
        # vertically flipping one render must reproduce the other. Every
        # pure-fill pixel mirrors exactly; the engine's scanline coverage
        # rounding can differ a few levels on mirrored antialiased edges, so
        # edge pixels are compared with a small tolerance and the difference
        # must stay inside the ink region.
        from PIL import ImageChops, ImageOps

        with Image.open(renders[+1]) as up, Image.open(renders[-1]) as down:
            up_px = up.load()
            down_px = down.load()
            fill_pixels = 0
            for x in range(up.width):
                for yy in range(up.height):
                    if up_px[x, yy] == RED:
                        fill_pixels += 1
                        self.assertEqual(down_px[x, 319 - yy], RED, (x, yy))
            self.assertGreater(fill_pixels, 1000)
            # Independent tests-lens review (01-tests-attachment recheck)
            # reproduced this pose's single flipped edge pixel with a direct
            # untiled resvg raster: same one pixel, same sixteen-level maximum,
            # so it is native rasterizer fringe, not geometry. Pin its exact
            # observed values, recorded in .evidence/styled-svg-arrows/
            # mirror-fringe-observation.json: comparison pixel (88,171) pairs
            # up's (88,148) with down's (88,171), diff (16,10,15).
            self.assertEqual(up.getpixel((88, 148)), (140, 126, 162))
            self.assertEqual(down.getpixel((88, 171)), (124, 136, 177))
            difference = ImageChops.difference(ImageOps.flip(up), down)
            self.assertEqual(difference.getpixel((88, 171)), (16, 10, 15))
        # Zero only that one demonstrated fringe pixel, then hold every other
        # pixel to the original bound: no channel difference above twelve
        # levels and no difference bbox anywhere in the image. A geometric
        # asymmetry (shear, offset, resized head) would break the exact fill
        # mirror above and push whole edges past the threshold; any new or
        # moved fringe, or asymmetric stray ink anywhere, fails here too.
        difference.putpixel((88, 171), (0, 0, 0))
        tolerance = difference.point(lambda v: 0 if v <= 12 else 255)
        self.assertIsNone(tolerance.getbbox())
        with Image.open(renders[+1]) as up:
            # Derived-shaft axis probe, hand-derived: with bend +40 the shaft
            # quadratic's t=0.5 point is the nominal guide midpoint (chord
            # midpoint plus bend/2 along the left-of-travel normal =
            # (230, 140)) pulled back by half the head vector (35 of heading
            # (0.9701, 0.2425) for head 70), giving (196.05, 131.51).
            self.assertEqual(up.getpixel((196, 132)), RED)

    def test_border_ring_and_glow_halo_layers(self) -> None:
        self.create(lambda p: _make_gray_png(p, width=430, height=220))
        # White border of width 2 beside the mid-shaft and behind the rounded
        # cap: fill stays red, the ring is pure white beyond the fill edge,
        # and clean source reappears past the ring.
        self.edit_styled(_style(border_width=2.0), tail=(60, 110), tip=(370, 110))
        result, output = self.render("border.png")
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        with Image.open(output) as img:
            self.assertEqual(img.getpixel((60, 110)), RED)
            self.assertEqual(img.getpixel((365, 110)), RED)
            self.assertEqual(img.getpixel((54, 110)), WHITE)
            self.assertEqual(img.getpixel((52, 110)), GR)
            # Mid-shaft at x=215 the fill half-width is 7.29, so the ring
            # spans y about 100.7..102.7: row 101 is pure white and row 99
            # is clean source.
            self.assertEqual(img.getpixel((215, 101)), WHITE)
            self.assertEqual(img.getpixel((215, 99)), GR)
            self.assertEqual(img.getpixel((374, 110)), GR)
        # Glow sigma 4 beneath the fill: fill stays pure red, the nearby halo
        # is brighter than the far halo, and ink ends before 5.4*sigma + 7.
        self.edit_styled(_style(glow_sigma=4.0), tail=(60, 110), tip=(370, 110))
        result, output = self.render("glow.png")
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        with Image.open(output) as img:
            self.assertEqual(img.getpixel((60, 110)), RED)
            near = img.getpixel((52, 110))
            far = img.getpixel((26, 110))
            self.assertNotEqual(near, GR)
            self.assertGreater(sum(near), sum(GR))
            self.assertGreater(sum(near), sum(far))
            self.assertEqual(far, GR)

    def test_styled_arrow_paints_above_spotlight_and_composites_once(self) -> None:
        self.create(lambda p: _make_gray_png(p, width=430, height=220))
        spotlight = {
            "opacity": 1.0,
            "regions": [{"x": 60, "y": 100, "width": 40, "height": 20}],
        }
        self.edit_styled(_style(head_size=60.0), spotlight=spotlight)
        result, with_arrow = self.render("spot-styled.png")
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        self.remove_arrows()
        result, bare = self.render("spot-bare.png")
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        with Image.open(with_arrow) as img:
            # Fill stays pure red over the black-dimmed surround.
            self.assertEqual(img.getpixel((250, 110)), RED)
            # The cleared region under the shaft also shows pure ink.
            self.assertEqual(img.getpixel((80, 110)), RED)
        with Image.open(bare) as img:
            self.assertEqual(img.getpixel((250, 110)), (0, 0, 0))
        # Outside the arrow ink the two renders agree exactly: the source and
        # spotlight composition happened once, before all arrows.
        differing = self._diff_confined(with_arrow, bare, (0, 0, 430, 220))
        self.assertGreater(differing, 0)
        with Image.open(with_arrow) as a, Image.open(bare) as b:
            self.assertEqual(a.getpixel((30, 30)), b.getpixel((30, 30)))
            self.assertEqual(a.getpixel((400, 200)), b.getpixel((400, 200)))

    def test_alpha_source_composites_once_under_styled_arrow(self) -> None:
        self.create(_make_semi_rgba_png)
        self.edit_styled(
            _style(head_size=2.0, shaft_width=1.2, rounding=0.1),
            tail=(0, 1),
            tip=(3, 2),
            padding=1,
            background="#14283C",
        )
        result, with_arrow = self.render("alpha-styled.png")
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        self.remove_arrows()
        result, bare = self.render("alpha-bare.png")
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        with Image.open(with_arrow) as img, Image.open(bare) as img_bare:
            self.assertEqual(img.getpixel((0, 0)), (20, 40, 60))
            self.assertEqual(img.getpixel((2, 4)), img_bare.getpixel((2, 4)))
            self.assertNotEqual(img.getpixel((1, 1)), img_bare.getpixel((1, 1)))

    def test_saved_order_wins_across_styled_and_legacy_arrows(self) -> None:
        self.create(lambda p: _make_gray_png(p, width=460, height=220))
        styled_red = {
            "tail": {"x": 40, "y": 110},
            "tip": {"x": 420, "y": 110},
            "style": _style(head_size=60.0),
        }
        styled_blue = {
            "tail": {"x": 40, "y": 110},
            "tip": {"x": 420, "y": 110},
            "style": _style(color="#2E5AAC", head_size=60.0),
        }
        legacy = {"tail": {"x": 40, "y": 110}, "tip": {"x": 420, "y": 110}}
        for name, arrows, expected in (
            ("legacy-last", [styled_red, legacy], BLACK),
            ("legacy-first", [legacy, styled_red], RED),
            ("blue-last", [styled_red, styled_blue], BLUE),
            ("blue-first", [styled_blue, styled_red], RED),
        ):
            with self.subTest(order=name):
                self.edit(arrows=arrows)
                result, output = self.render(f"order-{name}.png")
                self.assertEqual(result.returncode, 0, msg=result.stderr)
                with Image.open(output) as img:
                    self.assertEqual(img.getpixel((230, 110)), expected)

    def test_hidden_styled_arrow_paints_nothing_and_stays_reported(self) -> None:
        self.create(lambda p: _make_gray_png(p, width=430, height=220))
        hidden = [
            {
                "tail": {"x": 20, "y": 20},
                "tip": {"x": 400, "y": 20},
                "style": _style(glow_sigma=3.0),
            }
        ]
        self.edit(crop={"x": 0, "y": 120, "width": 430, "height": 100}, arrows=hidden)
        result, plain = self.render("hidden-plain.png")
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        self.remove_arrows()
        result, bare = self.render("hidden-bare.png")
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        self.assertEqual(plain.read_bytes(), bare.read_bytes())
        report = _read_json(plain.with_suffix(".report.json"))
        self.assertEqual(report["arrows"][0]["style"]["glow_sigma"], 3.0)

    def test_partial_head_clips_at_pane_edge_without_replacement_tip(self) -> None:
        self.create(lambda p: _make_gray_png(p, width=430, height=220))
        self.edit(
            crop={"x": 60, "y": 60, "width": 300, "height": 100},
            padding=4,
            background="#EDF2F7",
            arrows=[
                {
                    "tail": {"x": 80, "y": 110},
                    "tip": {"x": 420, "y": 110},
                    "style": _style(head_size=60.0),
                }
            ],
        )
        result, output = self.render()
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        bg = (237, 242, 247)
        with Image.open(output) as img:
            for yy in range(img.height):
                for x in range(img.width):
                    in_pane = 4 <= x < 304 and 4 <= yy < 104
                    if not in_pane:
                        self.assertEqual(img.getpixel((x, yy)), bg, (x, yy))
            # The pane-edge column shows a narrow shaft cross-section on the
            # arrow axis (output y = source 110 - 60 + 4), far below the
            # missing head's 50.4 base width: no manufactured tip.
            self.assertEqual(img.getpixel((303, 54)), RED)

    def test_public_source_example_render_is_exact_color(self) -> None:
        self.image = self.tmp / "python-search-full.png"
        shutil.copyfile(PUBLIC_SOURCE, self.image)
        result = _run_cli(
            "create", str(self.image), str(self.project), "--brief", "styled", cwd=self.tmp
        )
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        self.edit_styled(_style(), tail=(1370, 300), tip=(1690, 190))
        result, output = self.render("public.png")
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        with Image.open(output) as img:
            self.assertEqual(img.getpixel((1370, 300)), RED)


def _ink_components(output: Path, background=GR) -> list[dict]:
    """Independent 8-connected census of ink components against a flat background.

    Mirrors the coordinator's reproduction analysis: every pixel that differs
    from the background belongs to exactly one component, counted with the
    same diagonal adjacency, so a detached head appears as a second component.
    """
    with Image.open(output) as img:
        rgb = img.convert("RGB")
        width, height = rgb.size
        flat = list(rgb.get_flattened_data())
    mask = bytearray(1 if pixel != background else 0 for pixel in flat)
    components: list[dict] = []
    for start in range(width * height):
        if not mask[start]:
            continue
        mask[start] = 0
        stack = [start]
        count = 0
        x0 = x1 = start % width
        y0 = y1 = start // width
        while stack:
            index = stack.pop()
            x, y = index % width, index // width
            count += 1
            x0, x1 = min(x0, x), max(x1, x)
            y0, y1 = min(y0, y), max(y1, y)
            for dy in (-1, 0, 1):
                for dx in (-1, 0, 1):
                    if dx == 0 and dy == 0:
                        continue
                    xx, yy = x + dx, y + dy
                    if 0 <= xx < width and 0 <= yy < height:
                        neighbor = yy * width + xx
                        if mask[neighbor]:
                            mask[neighbor] = 0
                            stack.append(neighbor)
        components.append({"pixels": count, "box": [x0, y0, x1 + 1, y1 + 1]})
    return sorted(components, key=lambda component: -component["pixels"])


class TestStyledConnectedInk(StyledArrowFixture):
    """Blocking attachment correction: an admitted arrow is one ink component.

    The rigid head sits on the exact tip-minus-control tangent, so cutting a
    curved shaft off by straight arc length can end it far outside the rigid
    base (the reproduced detached pose). Connectivity is asserted through the
    real CLI on that exact pose, its mirror, and short large-head poses.
    """

    def _render_components(
        self,
        tag: str,
        source_size: tuple[int, int],
        tail: tuple[int, int],
        tip: tuple[int, int],
        style: dict,
    ) -> list[dict]:
        image = self.tmp / f"source-{tag}.png"
        _make_gray_png(image, width=source_size[0], height=source_size[1])
        project = self.tmp / f"proj-{tag}"
        created = _run_cli(
            "create", str(image), str(project), "--brief", "Connected curved arrow", cwd=self.tmp
        )
        self.assertEqual(created.returncode, 0, msg=created.stderr)
        recipe = _read_json(project / "recipe.json")
        recipe["padding"] = 0
        recipe["arrows"] = [
            {
                "tail": {"x": tail[0], "y": tail[1]},
                "tip": {"x": tip[0], "y": tip[1]},
                "style": style,
            }
        ]
        (project / "recipe.json").write_text(json.dumps(recipe))
        output = self.tmp / f"connected-{tag}.png"
        rendered = _run_cli("render", str(project), str(output), cwd=self.tmp)
        self.assertEqual(rendered.returncode, 0, msg=rendered.stderr)
        return _ink_components(output)

    def test_reproduced_detached_pose_is_one_component(self) -> None:
        # The exact reproduced admission: 1400x1600 source, reach 1000, head
        # 720 (72% of reach), shaft 20, bend 500 rendered TWO ink components
        # (218605 and 5970 pixels) before the derived-shaft attachment fix.
        components = self._render_components(
            "original",
            (1400, 1600),
            (100, 1000),
            (1100, 1000),
            _style(head_size=720.0, shaft_width=20.0, bend=500.0, rounding=0.0),
        )
        self.assertEqual(len(components), 1, components)
        self.assertGreater(components[0]["pixels"], 100000)

    def test_reproduced_pose_mirrored_is_one_component(self) -> None:
        components = self._render_components(
            "mirror",
            (1400, 1600),
            (100, 1000),
            (1100, 1000),
            _style(head_size=720.0, shaft_width=20.0, bend=-500.0, rounding=0.0),
        )
        self.assertEqual(len(components), 1, components)

    def test_straight_control_pose_is_one_component(self) -> None:
        # One-variable control for the reproduced pose: bend 0 stayed one
        # component even before the fix and must remain so after it.
        components = self._render_components(
            "straight",
            (1400, 1600),
            (100, 1000),
            (1100, 1000),
            _style(head_size=720.0, shaft_width=20.0, bend=0.0, rounding=0.0),
        )
        self.assertEqual(len(components), 1, components)

    def test_short_large_head_poses_are_one_component(self) -> None:
        # Short reach 94.07 (the documented example geometry) with a
        # near-ceiling head 67 of the 67.73 limit, both bend signs: short
        # admitted arrows connect through the same derived shaft, not a
        # large-head branch.
        for name, bend in (("left", 40.0), ("right", -40.0)):
            with self.subTest(bend=name):
                components = self._render_components(
                    f"short-{name}",
                    (2000, 800),
                    (1745, 322),
                    (1810, 254),
                    _style(head_size=67.0, shaft_width=20.0, bend=bend, rounding=3.0),
                )
                self.assertEqual(len(components), 1, components)


class TestStyledCropStability(StyledArrowFixture):
    """C4: aligned source pixels stable across crop and padding revisions."""

    def _render_with(self, crop: dict, padding: int, name: str) -> Path:
        self.edit(crop=crop, padding=padding)
        result, output = self.render(name)
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        return output

    def test_curve_with_glow_and_border_stable_across_cells(self) -> None:
        self.create(lambda p: _make_gray_png(p, width=2400, height=2000))
        self.edit(
            arrows=[
                {
                    "tail": {"x": 150, "y": 1800},
                    "tip": {"x": 2250, "y": 150},
                    "style": _style(bend=300.0, border_width=3.0, glow_sigma=5.0),
                }
            ]
        )
        full = self._render_with({"x": 0, "y": 0, "width": 2400, "height": 2000}, 0, "s1.png")
        revised = self._render_with(
            {"x": 400, "y": 300, "width": 1800, "height": 1500}, 9, "s2.png"
        )
        with Image.open(full) as a, Image.open(revised) as b:
            a_px = a.load()
            b_px = b.load()
            for yy in range(b.height):
                for x in range(b.width):
                    in_pane = 9 <= x < 9 + 1800 and 9 <= yy < 9 + 1500
                    if not in_pane:
                        self.assertEqual(b_px[x, yy], (255, 255, 255), (x, yy))
                        continue
                    self.assertEqual(a_px[400 + x - 9, 300 + yy - 9], b_px[x, yy], (x, yy))

    def test_hidden_then_revealed_styled_arrow_reappears_anchored(self) -> None:
        self.create(lambda p: _make_gray_png(p, width=430, height=220))
        arrows = [
            {
                "tail": {"x": 250, "y": 180},
                "tip": {"x": 420, "y": 30},
                "style": _style(head_size=60.0),
            }
        ]
        self.edit(crop={"x": 0, "y": 0, "width": 200, "height": 220}, arrows=arrows)
        result, hidden = self.render("h1.png")
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        self.remove_arrows()
        result, bare = self.render("h1-bare.png")
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        self.assertEqual(hidden.read_bytes(), bare.read_bytes())
        self.edit(crop={"x": 0, "y": 0, "width": 430, "height": 220}, arrows=arrows)
        result, shown = self.render("h2.png")
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        with Image.open(shown) as img:
            self.assertEqual(img.getpixel((250, 180)), RED)

    def test_long_thin_source_one_pixel_output_is_bounded(self) -> None:
        # 30000x2 source (60000 pixels, admitted). A styled arrow spans
        # nearly the whole width with glow; the one-pixel-wide crop must
        # render by rasterizing only the canonical cells that intersect it,
        # never a full-span mask.
        self.create(lambda p: _make_gray_png(p, width=30000, height=2))
        self.edit(
            arrows=[
                {
                    "tail": {"x": 10, "y": 1},
                    "tip": {"x": 29990, "y": 1},
                    "style": _style(head_size=60.0, shaft_width=10.0, glow_sigma=2.0),
                }
            ],
        )
        self.edit(crop={"x": 15000, "y": 0, "width": 1, "height": 2})
        started = time.monotonic()
        result, output = self.render("thin.png")
        elapsed = time.monotonic() - started
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        self.assertLess(elapsed, 30.0, f"one-pixel render took {elapsed:.1f}s")
        with Image.open(output) as img:
            self.assertEqual(img.size, (1, 2))
            self.assertNotEqual(img.getpixel((0, 1)), GR)
        # Re-rendering the exact same crop is byte-identical: the canonical
        # cell frames do not depend on anything but the arrow itself.
        result, again = self.render("thin3.png")
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        self.assertEqual(output.read_bytes(), again.read_bytes())

    # The same styled geometry, rendered near the source origin and again at
    # a huge admitted origin (40,000,000 x 1 is exactly the pixel budget),
    # must produce exactly identical aligned crop pixels. The tile SVG the
    # renderer hands to the native rasterizer has to carry local path
    # floats (tile origin already subtracted) with no group translation:
    # global path data loses sub-pixel position at large coordinates.
    FAR_SHIFT = 39_999_000

    def _render_large_origin_pair(self, style: dict, tag: str) -> tuple[Path, Path]:
        outputs = []
        for name, width, shift in (("near", 1000, 0), ("far", 40_000_000, self.FAR_SHIFT)):
            image = self.tmp / f"{tag}-{name}-source.png"
            _make_gray_png(image, width=width, height=1)
            project = self.tmp / f"{tag}-{name}-project"
            result = _run_cli(
                "create",
                str(image),
                str(project),
                "--brief",
                "Point to the last source pixel of the arrow without resizing.",
                cwd=self.tmp,
            )
            self.assertEqual(result.returncode, 0, msg=result.stderr)
            recipe = _read_json(project / "recipe.json")
            # The crop and arrow geometry are the same window moved by `shift`:
            # tip lands on the final crop column, head base near column 22.
            recipe["crop"] = {"x": 702 + shift, "y": 0, "width": 101, "height": 1}
            recipe["padding"] = 0
            recipe["arrows"] = [
                {
                    "tail": {"x": 202 + shift, "y": 0},
                    "tip": {"x": 802 + shift, "y": 0},
                    "style": style,
                }
            ]
            (project / "recipe.json").write_text(json.dumps(recipe))
            output = self.tmp / f"{tag}-{name}.png"
            result = _run_cli("render", str(project), str(output), cwd=self.tmp)
            self.assertEqual(result.returncode, 0, msg=result.stderr)
            outputs.append(output)
        return outputs[0], outputs[1]

    def _assert_aligned_pixels_identical(self, near: Path, far: Path) -> None:
        with Image.open(near) as a, Image.open(far) as b:
            self.assertEqual(a.size, b.size)
            a_pixels = list(a.get_flattened_data())
            b_pixels = list(b.get_flattened_data())
        differing = [i for i, (x, y) in enumerate(zip(a_pixels, b_pixels, strict=True)) if x != y]
        self.assertEqual(
            differing,
            [],
            f"{len(differing)} differing aligned pixels at columns {differing}: "
            f"near {a_pixels[differing[0]] if differing else None} vs "
            f"far {b_pixels[differing[0]] if differing else None}",
        )
        self.assertEqual(near.read_bytes(), far.read_bytes())

    def test_plain_arrow_at_large_source_origin_matches_near_render(self) -> None:
        near, far = self._render_large_origin_pair(_style(), "plain")
        self._assert_aligned_pixels_identical(near, far)

    def test_border_and_glow_arrow_at_large_source_origin_matches_near_render(self) -> None:
        near, far = self._render_large_origin_pair(
            _style(border_width=2.0, glow_sigma=1.5), "effects"
        )
        self._assert_aligned_pixels_identical(near, far)


class TestStyledProvenance(StyledArrowFixture):
    """C3/C6: report provenance, determinism, and the packaged resource."""

    def test_deterministic_repeat_and_move(self) -> None:
        self.create(lambda p: _make_gray_png(p, width=430, height=220))
        self.edit_styled(_style(bend=25.0, glow_sigma=2.0))
        result, first = self.render("p1.png")
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        result, second = self.render("p2.png")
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
        result, third = self.render("p3.png")
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        self.assertEqual(third.read_bytes(), first.read_bytes())

    def test_report_template_hash_is_the_actual_bundled_asset(self) -> None:
        self.create(_make_gradient_png)
        self.edit_styled(_style(head_size=4, shaft_width=2, rounding=0.5), tail=(1, 1), tip=(7, 3))
        result, output = self.render()
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        report = _read_json(output.with_suffix(".report.json"))
        with ASSET.open("rb") as stream:
            expected = hashlib.file_digest(stream, "sha256").hexdigest()
        self.assertEqual(report["arrows"][0]["style"]["template_sha256"], expected)


def _documented_fragment(text: str, field: str) -> object:
    """Parse one optional-field JSON snippet out of docs/recipe.md as written."""
    for block in text.split("```json\n")[1:]:
        fragment = block.split("```", 1)[0]
        if fragment.startswith(f'"{field}"'):
            return json.loads("{" + fragment + "}")[field]
    raise AssertionError(f"docs/recipe.md has no {field!r} JSON snippet")


class TestDocumentedRecipeExample(StyledArrowFixture):
    """C6: the recipe reference's optional snippets are admitted as documented."""

    def test_documented_example_snippets_render(self) -> None:
        # A real 1280x800 source (the documented example's shape) carrying the
        # recipe reference's actual hash and brief, plus both optional
        # snippets exactly as the document shows them, must render. This is
        # the executable check that keeps the documented example admitted:
        # head_size 80 at this 94.07 reach used to reject with the 72%
        # diagnostic while the document claimed it rendered.
        self.create(
            lambda p: _make_gray_png(p, width=1280, height=800),
            brief="Documented example brief",
        )
        text = (REPO / "docs" / "recipe.md").read_text()
        spotlight = _documented_fragment(text, "spotlight")
        arrows = _documented_fragment(text, "arrows")
        recipe = _read_json(self.project / "recipe.json")
        self.assertEqual((recipe["source"]["width"], recipe["source"]["height"]), (1280, 800))
        recipe.update(spotlight=spotlight, arrows=arrows)
        (self.project / "recipe.json").write_text(json.dumps(recipe))
        result, output = self.render("documented.png")
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        report = _read_json(output.with_suffix(".report.json"))
        self.assertEqual(report["spotlight"], spotlight)
        self.assertEqual(report["arrows"][0], arrows[0])
        self.assertEqual(
            report["arrows"][1],
            {
                "tail": arrows[1]["tail"],
                "tip": arrows[1]["tip"],
                "style": {
                    **{
                        key: value.upper()
                        if key == "color"
                        else value
                        if key == "template"
                        else float(value)
                        for key, value in arrows[1]["style"].items()
                    },
                    "template_sha256": hashlib.sha256(ASSET.read_bytes()).hexdigest(),
                },
            },
        )
        # The styled example draws real ink: its tail anchor is exact fill
        # red (the spotlight dims beneath, arrows paint above it, and the
        # legacy arrow passes 21.6px clear of this point).
        with Image.open(output) as img:
            self.assertEqual(img.getpixel((745, 322)), RED)


class TestPackagedProfileResource(unittest.TestCase):
    """Narrow internal check: the packaged asset is the profile's source."""

    def test_asset_constants_and_hash_come_from_the_bundled_file(self) -> None:
        from framecraft import arrow_profile

        with ASSET.open("rb") as stream:
            data = stream.read()
        self.assertEqual(arrow_profile.ASSET_BYTES, data)
        self.assertEqual(arrow_profile.TEMPLATE_SHA256, hashlib.sha256(data).hexdigest())
        # The settled contract of the approved prototype profile.
        self.assertEqual(arrow_profile.PROFILE.template, "tapered-v1")
        self.assertEqual(arrow_profile.PROFILE.tail_width_ratio, 0.42)
        self.assertEqual(arrow_profile.PROFILE.taper_exponent, 1.5)
        self.assertEqual(arrow_profile.PROFILE.head_length_ratio, 1.0)
        self.assertEqual(arrow_profile.PROFILE.head_half_ratio, 0.42)
        # The asset also carries an actual rendered canonical instance.
        self.assertIn(b"<path d=", data)


if __name__ == "__main__":
    unittest.main()
