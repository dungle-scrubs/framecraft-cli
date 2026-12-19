"""CLI subprocess tests for the second arrow template `straight-v1`.

`straight-v1` is a uniform-width shaft under the same rigid head as
`tapered-v1`: tail width ratio 1, taper exponent 1, head length ratio 1,
head half ratio 0.42. Oracles are hand-derived from that contract: the
shaft measures the same width near the tail and near the head base, the
head is pixel-identical to the tapered template for the same parameters,
both templates mix in one recipe, linked arrows accept it, and the report
and palette name the template asset the arrow used.
"""

from __future__ import annotations

import hashlib
import json
import unittest

from PIL import Image, ImageChops

from tests.test_arrows_cli import ArrowFixture, _make_gray_png
from tests.test_cli_subprocess import REPO, _read_json, _run_cli

TAPERED_ASSET = REPO / "framecraft" / "assets" / "tapered-v1.svg"
STRAIGHT_ASSET = REPO / "framecraft" / "assets" / "straight-v1.svg"
# The pre-change bytes of the tapered asset: its hash is recorded in the
# retained baseline report and must never move.
TAPERED_SHA256 = "7a73bd1fa715ccfe9b3a0128eb3bb5a23e4e02913ab15f6e028318001d8b71d0"
RED = (229, 72, 77)
GRAY = (128, 128, 128)
TAIL = (20, 80)
TIP = (360, 80)
HEAD_SIZE = 60
SHAFT_WIDTH = 20


def _style(template: str, **overrides) -> dict:
    style = {
        "template": template,
        "color": "#E5484D",
        "shaft_width": SHAFT_WIDTH,
        "head_size": HEAD_SIZE,
        "bend": 0.0,
        "rounding": 3.0,
        "border_width": 0.0,
        "glow_sigma": 0.0,
    }
    style.update(overrides)
    return style


def _arrow(template: str, tail=TAIL, tip=TIP, **style_overrides) -> dict:
    return {
        "tail": {"x": tail[0], "y": tail[1]},
        "tip": {"x": tip[0], "y": tip[1]},
        "style": _style(template, **style_overrides),
    }


def _ink_width(img: Image.Image, x: int) -> int:
    """Count near-red pixels in one column: the arrow's ink width there."""
    return sum(
        1
        for y in range(img.height)
        if all(abs(a - b) < 40 for a, b in zip(img.getpixel((x, y)), RED, strict=False))
    )


class StraightFixture(ArrowFixture):
    def make_arrow_project(self, template: str, name: str = "out.png", **style_overrides):
        self.create(lambda p: _make_gray_png(p, width=400, height=160))
        self.edit(arrows=[_arrow(template, **style_overrides)])
        return self.render(name)

    def render_template(self, template: str, name: str, **style_overrides):
        """Edit the existing project to one arrow of the template, render."""
        self.edit(arrows=[_arrow(template, **style_overrides)])
        return self.render(name)


class TestStraightArrowSchema(StraightFixture):
    def test_straight_template_renders_and_report_names_its_own_asset(self) -> None:
        result, output = self.make_arrow_project("straight-v1")
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        report = _read_json(output.with_suffix(".report.json"))
        entry = report["arrows"][0]
        self.assertEqual(entry["style"]["template"], "straight-v1")
        self.assertEqual(
            entry["style"]["template_sha256"],
            hashlib.sha256(STRAIGHT_ASSET.read_bytes()).hexdigest(),
        )

    def test_unknown_template_rejected_naming_both(self) -> None:
        result, output = self.make_arrow_project("curved-v9", "bad.png")
        self.assert_rejected(
            result, output, 'template must be one of "straight-v1" or "tapered-v1"'
        )

    def test_shaft_must_fit_the_head_base_under_either_template(self) -> None:
        # head_size 30 with no rounding fits a base of 84% (25.2): shaft 20
        # fits, 26 rejects.
        result, output = self.make_arrow_project(
            "straight-v1", "fits.png", head_size=30, shaft_width=20, rounding=0
        )
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        self.edit(arrows=[_arrow("straight-v1", head_size=30, shaft_width=26, rounding=0)])
        result, output = self.render("misfit.png")
        self.assert_rejected(result, output, "shaft_width must fit the head base")

    def test_tapered_asset_bytes_are_unchanged(self) -> None:
        data = TAPERED_ASSET.read_bytes()
        self.assertEqual(hashlib.sha256(data).hexdigest(), TAPERED_SHA256)
        # The registry parses both packaged templates.
        from framecraft.arrow_profile import PROFILES, profile_for

        for asset in (STRAIGHT_ASSET, TAPERED_ASSET):
            self.assertEqual(
                hashlib.sha256(asset.read_bytes()).hexdigest(),
                PROFILES[asset.stem].sha256,
            )
        straight = profile_for("straight-v1")
        self.assertEqual(straight.template, "straight-v1")
        self.assertEqual(straight.tail_width_ratio, 1.0)
        self.assertEqual(straight.taper_exponent, 1.0)
        self.assertEqual(straight.head_length_ratio, 1.0)
        self.assertEqual(straight.head_half_ratio, 0.42)


class TestStraightArrowPixels(StraightFixture):
    def test_shaft_is_the_same_width_at_the_tail_and_the_head_base(self) -> None:
        result, output = self.make_arrow_project("straight-v1")
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        with Image.open(output) as img:
            # Past the rounded tail cap (cap radius is shaft_width / 2 = 10)
            # and just before the rigid head base at x = 300.
            near_tail = _ink_width(img, TAIL[0] + 15)
            near_head = _ink_width(img, TIP[0] - HEAD_SIZE - 5)
            self.assertEqual(near_tail, SHAFT_WIDTH)
            self.assertEqual(near_head, SHAFT_WIDTH)
            # The tapered template tapers: its tail measures well under the
            # straight shaft's uniform width (42% of shaft_width = 8.4).
            result, tapered = self.render_template("tapered-v1", "tapered.png")
            self.assertEqual(result.returncode, 0, msg=result.stderr)
            with Image.open(tapered) as img:
                tapered_tail = _ink_width(img, TAIL[0] + 15)
            self.assertLess(tapered_tail, near_tail)
            self.assertAlmostEqual(tapered_tail, round(0.42 * SHAFT_WIDTH), delta=1)

    def test_head_is_identical_to_the_tapered_template(self) -> None:
        result, straight = self.make_arrow_project("straight-v1", "straight.png")
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        result, tapered = self.render_template("tapered-v1", "tapered.png")
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        # From the head base (tip.x - head_size) to past the tip, the two
        # templates paint identical pixels; the shaft region differs.
        head_box = (TIP[0] - HEAD_SIZE, 20, TIP[0] + 10, 140)
        shaft_box = (TAIL[0] + 10, 20, TAIL[0] + 40, 140)
        with Image.open(straight) as one, Image.open(tapered) as two:
            heads = ImageChops.difference(one.crop(head_box), two.crop(head_box))
            self.assertIsNone(heads.getbbox())
            shafts = ImageChops.difference(one.crop(shaft_box), two.crop(shaft_box))
            self.assertIsNotNone(shafts.getbbox())

    def test_both_templates_mix_in_one_recipe_with_distinct_report_hashes(self) -> None:
        self.create(lambda p: _make_gray_png(p, width=400, height=160))
        self.edit(
            arrows=[_arrow("straight-v1"), _arrow("tapered-v1", tail=(20, 130), tip=(360, 130))]
        )
        result, output = self.render()
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        report = _read_json(output.with_suffix(".report.json"))
        straight_hash = hashlib.sha256(STRAIGHT_ASSET.read_bytes()).hexdigest()
        tapered_hash = hashlib.sha256(TAPERED_ASSET.read_bytes()).hexdigest()
        self.assertNotEqual(straight_hash, tapered_hash)
        self.assertEqual(report["arrows"][0]["style"]["template"], "straight-v1")
        self.assertEqual(report["arrows"][0]["style"]["template_sha256"], straight_hash)
        self.assertEqual(report["arrows"][1]["style"]["template"], "tapered-v1")
        self.assertEqual(report["arrows"][1]["style"]["template_sha256"], tapered_hash)

    def test_linked_arrow_accepts_the_straight_template(self) -> None:
        self.create(lambda p: _make_gray_png(p, width=400, height=160))
        self.edit(
            padding={"top": 20, "right": 20, "bottom": 20, "left": 260},
            texts=[
                {
                    "text": "Deploy it",
                    "at": {"x": -220, "y": 40},
                    "font": "sans",
                    "size": 28,
                    "weight": 700,
                    "color": "#111827",
                }
            ],
            arrows=[
                {
                    "note": {"texts": [0]},
                    "target": {"x": 60, "y": 20, "width": 120, "height": 60},
                    "gap": 16,
                    "style": _style("straight-v1", shaft_width=14, head_size=36, border_width=2),
                }
            ],
        )
        result, output = self.render()
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        report = _read_json(output.with_suffix(".report.json"))
        entry = report["arrows"][0]
        self.assertEqual(entry["style"]["template"], "straight-v1")
        self.assertEqual(
            entry["style"]["template_sha256"],
            hashlib.sha256(STRAIGHT_ASSET.read_bytes()).hexdigest(),
        )
        self.assertIn("resolved", entry)

    def test_palette_reports_the_template_the_arrow_used(self) -> None:
        self.create(lambda p: _make_gray_png(p, width=400, height=160))
        self.edit(arrows=[_arrow("straight-v1")])
        result = _run_cli("palette", str(self.project), "--arrow", "0", cwd=self.tmp)
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        facts = json.loads(result.stdout)
        self.assertEqual(
            facts["template_sha256"], hashlib.sha256(STRAIGHT_ASSET.read_bytes()).hexdigest()
        )
        self.edit(arrows=[_arrow("tapered-v1")])
        result = _run_cli("palette", str(self.project), "--arrow", "0", cwd=self.tmp)
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        facts = json.loads(result.stdout)
        self.assertEqual(
            facts["template_sha256"], hashlib.sha256(TAPERED_ASSET.read_bytes()).hexdigest()
        )

    def test_straight_arrow_render_is_deterministic(self) -> None:
        result, first = self.make_arrow_project("straight-v1", "s1.png")
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        result, second = self.render("s2.png")
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        self.assertEqual(first.read_bytes(), second.read_bytes())


if __name__ == "__main__":
    unittest.main()
