"""CLI subprocess tests for the optional numbered-badge array.

Each badge renders a filled disc with optional inside-edge border ring and
up to three centred characters from any bundled font. Oracles check the
disc colour at its centre, the ring just inside the edge, glyph ink, the
canvas-space anchor, and clipping to the canvas.
"""

from __future__ import annotations

import hashlib
import unittest
from pathlib import Path

from PIL import Image

from tests.test_cli_subprocess import _read_json
from tests.test_spotlight_cli import SpotlightFixture

ACCENT = (228, 87, 46)
WHITE = (255, 255, 255)
INK = (30, 26, 22)

FONT_FILES = {
    "hand": "Caveat[wght].ttf",
    "sans": "Inter[opsz,wght].ttf",
    "serif": "Fraunces[SOFT,WONK,opsz,wght].ttf",
    "mono": "JetBrainsMono[wght].ttf",
}


def _make_solid_png(path, width=40, height=30, color=(240, 240, 240)):
    Image.new("RGB", (width, height), color).save(path, "PNG")


def _badge(**overrides) -> dict:
    value = {
        "text": "1",
        "at": {"x": 12, "y": 10},
        "diameter": 24,
        "color": "#E4572E",
        "text_color": "#FFFFFF",
        "font": "sans",
        "weight": 700,
    }
    value.update(overrides)
    return value


class BadgeFixture(SpotlightFixture):
    pass


class TestBadgeSchema(BadgeFixture):
    def test_valid_badge_renders_and_report_mirrors_with_font_hash(self) -> None:
        self.create(_make_solid_png)
        badge = _badge(border={"color": "#1e1a16", "width": 3})
        self.edit(badges=[badge])
        result, output = self.render()
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        report = _read_json(output.with_suffix(".report.json"))
        expected = dict(badge)
        expected["color"] = "#E4572E"
        expected["text_color"] = "#FFFFFF"
        expected["border"] = {"color": "#1E1A16", "width": 3}
        expected["font_sha256"] = hashlib.sha256(
            (Path("framecraft") / "assets" / "fonts" / FONT_FILES["sans"]).read_bytes()
        ).hexdigest()
        self.assertEqual(report["badges"], [expected])

    def test_every_bundled_font_admitted_with_its_weight_band(self) -> None:
        self.create(_make_solid_png)
        badges = [
            _badge(text="1", at={"x": 12, "y": 10}, font="hand", weight=700),
            _badge(text="2", at={"x": 30, "y": 10}, font="sans", weight=100),
            _badge(text="3", at={"x": 12, "y": 24}, font="serif", weight=100),
            _badge(text="4", at={"x": 30, "y": 24}, font="mono", weight=800),
        ]
        self.edit(badges=badges)
        result, _ = self.render()
        self.assertEqual(result.returncode, 0, msg=result.stderr)

    def test_absent_badges_report_has_no_key(self) -> None:
        self.create(_make_solid_png)
        result, output = self.render()
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        self.assertNotIn("badges", _read_json(output.with_suffix(".report.json")))

    def test_malformed_badges_rejected_with_specific_diagnostics(self) -> None:
        self.create(_make_solid_png)
        cases: list[tuple[object, str]] = [
            (None, "badges must be a nonempty array"),
            ([], "badges must be a nonempty array"),
            ("x", "badges must be a nonempty array"),
            (5, "badges must be a nonempty array"),
            ([None], "badges[0] must be a JSON object"),
            ([_badge(extra=1)], "badges[0] has unknown fields"),
            ([_badge(text="1234")], "badges[0].text must be a nonblank string"),
            ([_badge(text="  ")], "badges[0].text must be a nonblank string"),
            ([_badge(text=5)], "badges[0].text must be a nonblank string"),
            ([_badge(at={"x": 1.5, "y": 10})], "badges[0].at.x must be an integer"),
            (
                [_badge(at={"x": -1, "y": 10})],
                "badges[0].at.x must lie inside the output canvas",
            ),
            ([{"text": "1", "font": "sans"}], "badges[0].at must be a JSON object"),
            ([_badge(diameter=11)], "badges[0].diameter must be an integer from 12 through 400"),
            ([_badge(diameter=401)], "badges[0].diameter must be an integer from 12 through 400"),
            ([_badge(diameter=24.5)], "badges[0].diameter"),
            ([_badge(color="#12")], "badges[0].color must be a six-digit"),
            ([_badge(text_color="fff")], "badges[0].text_color must be a six-digit"),
            ([_badge(font="typewriter")], "badges[0].font must be one of"),
            ([_badge(font=5)], "badges[0].font must be one of"),
            ([_badge(font="hand", weight=399)], "badges[0].weight must be an integer from 400"),
            ([_badge(font="mono", weight=801)], "badges[0].weight must be an integer from 100"),
            ([_badge(border={"color": "#1E1A16"})], "badges[0].border.width"),
            ([_badge(border={"color": "#1E1A16", "width": 0})], "badges[0].border.width"),
            ([_badge(border={"color": "#1E1A16", "width": 21})], "badges[0].border.width"),
            ([_badge(border={"width": 2})], "badges[0].border.color"),
            (
                [_badge(border={"color": "#1E1A16", "width": 2, "extra": 1})],
                "badges[0].border has unknown fields",
            ),
        ]
        for index, (badges, word) in enumerate(cases):
            with self.subTest(index=index):
                self.edit(badges=badges)
                result, output = self.render(f"bad-{index}.png")
                self.assert_rejected(result, output, word)

    def test_badge_centre_may_sit_anywhere_inside_the_canvas(self) -> None:
        self.create(_make_solid_png)
        self.edit(padding=4, badges=[_badge(at={"x": -4, "y": -4}, diameter=12)])
        result, _ = self.render("corner.png")
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        # A centre exactly at the far corner is still inside the canvas.
        self.edit(badges=[_badge(at={"x": 43, "y": 33}, diameter=12)])
        result, _ = self.render("far.png")
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        # One past it rejects with the canvas rule.
        self.edit(badges=[_badge(at={"x": 44, "y": 33}, diameter=12)])
        result, output = self.render("past.png")
        self.assert_rejected(result, output, "badges[0].at.x must lie inside the output canvas")


class TestBadgePixels(BadgeFixture):
    def test_disc_fill_edge_and_background_corner(self) -> None:
        self.create(lambda p: _make_solid_png(p, color=WHITE))
        self.edit(badges=[_badge(text="1", at={"x": 20, "y": 15})])
        result, output = self.render()
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        with Image.open(output) as img:
            # A point well inside the disc, clear of the centred glyph.
            self.assertEqual(img.getpixel((14, 9)), ACCENT)
            # The disc's bounding-box corner stays background.
            corner = img.getpixel((7, 2))
            self.assertGreater(corner[0], 250)
            # The first pixel inside the top edge is the antialiased blend.
            edge = img.getpixel((20, 3))
            self.assertNotEqual(edge, WHITE)
            self.assertNotEqual(edge, ACCENT)

    def test_border_ring_inside_the_edge(self) -> None:
        self.create(lambda p: _make_solid_png(p, color=WHITE))
        self.edit(
            badges=[
                _badge(text="1", at={"x": 20, "y": 15}, border={"color": "#1E1A16", "width": 3})
            ]
        )
        result, output = self.render()
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        with Image.open(output) as img:
            # One pixel inside the top edge (radius 12, width 3): ring ink,
            # far darker than either the disc or the white background.
            ring = img.getpixel((20, 4))
            self.assertLess(ring[0], 120)
            # Inside the ring the disc colour still shows clear of the glyph.
            self.assertEqual(img.getpixel((15, 10)), ACCENT)

    def test_glyph_ink_renders_over_the_disc(self) -> None:
        self.create(lambda p: _make_solid_png(p, color=WHITE))
        self.edit(badges=[_badge(text="7", at={"x": 20, "y": 15}, font="mono", weight=800)])
        result, output = self.render()
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        with Image.open(output) as img:
            # Pure glyph pixels are the text colour over the accent disc.
            whites = sum(
                1 for x in range(14, 27) for y in range(9, 22) if img.getpixel((x, y)) == WHITE
            )
            self.assertGreater(whites, 3)

    def test_badge_paints_above_arrows_and_below_texts(self) -> None:
        self.create(lambda p: _make_solid_png(p, color=WHITE))
        self.edit(
            badges=[_badge(at={"x": 20, "y": 15})],
            arrows=[{"tail": {"x": 4, "y": 15}, "tip": {"x": 30, "y": 15}}],
            texts=[
                {
                    "text": "X",
                    "at": {"x": 19, "y": 12},
                    "font": "sans",
                    "size": 12,
                    "weight": 400,
                    "color": "#0000FF",
                }
            ],
        )
        result, output = self.render()
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        with Image.open(output) as img:
            # The badge disc covers the arrow where they overlap: a run of
            # accent pixels across the arrow line at the badge centre row.
            accent_run = sum(1 for x in range(10, 31) if img.getpixel((x, 15)) == ACCENT)
            self.assertGreater(accent_run, 10)
            # The text note paints above the badge: blue ink exists.
            blues = sum(
                1
                for x in range(14, 27)
                for y in range(9, 22)
                if img.getpixel((x, y))[2] > 200 and img.getpixel((x, y))[0] < 100
            )
            self.assertGreater(blues, 2)

    def test_badge_ink_clips_to_the_canvas(self) -> None:
        self.create(_make_solid_png)
        self.edit(padding=4, badges=[_badge(at={"x": -4, "y": -4}, diameter=40)])
        result, output = self.render()
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        with Image.open(output) as img:
            self.assertEqual(img.size, (48, 38))
            # The disc's centre is the canvas corner; a quarter disc shows
            # clear of the white "1" glyph that covers the corner itself.
            self.assertEqual(img.getpixel((16, 4)), ACCENT)
            self.assertEqual(img.getpixel((4, 4)), ACCENT)
            # Beyond the quarter disc the pane pixel shows.
            self.assertEqual(img.getpixel((20, 20)), (240, 240, 240))

    def test_badges_paint_in_array_order(self) -> None:
        self.create(lambda p: _make_solid_png(p, color=WHITE))
        self.edit(
            badges=[
                _badge(text="1", at={"x": 12, "y": 10}, color="#FF0000"),
                _badge(text="2", at={"x": 14, "y": 12}, diameter=12, color="#0000FF"),
            ]
        )
        result, output = self.render()
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        with Image.open(output) as img:
            # The later badge's disc covers the earlier one where they meet.
            self.assertEqual(img.getpixel((16, 14)), (0, 0, 255))
            self.assertEqual(img.getpixel((6, 5)), (255, 0, 0))

    def test_badge_render_is_deterministic(self) -> None:
        self.create(_make_solid_png)
        self.edit(badges=[_badge(text="12", font="serif", weight=600)])
        result, first = self.render("b1.png")
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        result, second = self.render("b2.png")
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        self.assertEqual(first.read_bytes(), second.read_bytes())


if __name__ == "__main__":
    unittest.main()
