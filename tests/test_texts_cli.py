"""CLI subprocess tests for canvas text notes: fonts, plate, glow, underline.

Orcles are structural rather than glyph-exact: anchored ink bounding boxes
read off the rendered pixels, hand/sans and weight bands producing distinct
ink, plate and glow colors appearing at their documented places, and
straight versus wave underline vertical spans derived from the documented
amplitude (0.06 x size) rule.
"""

from __future__ import annotations

import hashlib
import unittest
from pathlib import Path

from PIL import Image

from tests.test_cli_subprocess import _read_json
from tests.test_spotlight_cli import SpotlightFixture

WHITE = (255, 255, 255)
BLACK = (0, 0, 0)
RED = (176, 24, 34)
GOLD = (255, 196, 64)

FONT_FILES = {
    "hand": "Caveat[wght].ttf",
    "sans": "Inter[opsz,wght].ttf",
}


def _make_solid_png(path, width=120, height=90, color=(240, 240, 240)):
    Image.new("RGB", (width, height), color).save(path, "PNG")


def _note(**overrides) -> dict:
    value = {
        "text": "Hand",
        "at": {"x": 8, "y": 8},
        "font": "hand",
        "size": 32,
        "weight": 600,
        "color": "#111111",
    }
    value.update(overrides)
    return value


class TextFixture(SpotlightFixture):
    def _ink_bbox(self, output: Path, color_match) -> tuple[int, int, int, int] | None:
        with Image.open(output) as img:
            width, height = img.size
            pixels = img.load()
            xs: list[int] = []
            ys: list[int] = []
            for y in range(height):
                for x in range(width):
                    if color_match(pixels[x, y]):
                        xs.append(x)
                        ys.append(y)
        if not xs:
            return None
        return (min(xs), min(ys), max(xs), max(ys))


class TestTextSchema(TextFixture):
    def test_valid_note_renders_and_report_mirrors_with_font_hash(self) -> None:
        self.create(_make_solid_png)
        note = _note(
            align="center",
            line_height=1.5,
            glow={"color": "#ffc440", "radius": 8},
            plate={"color": "#b01822", "padding": 6, "corner_radius": 5},
            underline={"color": "#e5484d", "width": 3, "style": "wave"},
        )
        self.edit(texts=[note])
        result, output = self.render()
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        report = _read_json(output.with_suffix(".report.json"))
        expected = dict(note)
        expected["color"] = "#111111"
        expected["glow"] = {"color": "#FFC440", "radius": 8.0}
        expected["plate"] = {"color": "#B01822", "padding": 6, "corner_radius": 5}
        expected["underline"] = {"color": "#E5484D", "width": 3, "style": "wave"}
        expected["line_height"] = 1.5
        expected["font_sha256"] = hashlib.sha256(
            (Path("framecraft") / "assets" / "fonts" / FONT_FILES["hand"]).read_bytes()
        ).hexdigest()
        self.assertEqual(report["texts"], [expected])

    def test_omitted_optionals_stay_absent_from_report(self) -> None:
        self.create(_make_solid_png)
        self.edit(texts=[_note()])
        result, output = self.render()
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        entry = _read_json(output.with_suffix(".report.json"))["texts"][0]
        self.assertEqual(
            list(entry),
            ["text", "at", "font", "size", "weight", "color", "font_sha256"],
        )

    def test_malformed_texts_rejected_with_specific_diagnostics(self) -> None:
        self.create(_make_solid_png)
        good = _note()
        cases: list[tuple[object, str]] = [
            (None, "texts must be a nonempty array"),
            ([], "texts must be a nonempty array"),
            ("x", "texts must be a nonempty array"),
            (5, "texts must be a nonempty array"),
            ([None], "texts[0] must be a JSON object"),
            ([{**good, "extra": 1}], "unknown fields"),
            ([{k: v for k, v in good.items() if k != "text"}], "texts[0].text"),
            ([_note(text="   ")], "texts[0].text"),
            ([_note(text=" \n\t ")], "texts[0].text"),
            ([_note(text="x" * 501)], "texts[0].text"),
            ([_note(text=5)], "texts[0].text"),
            ([_note(at={"x": 1.5, "y": 8})], "texts[0].at.x must be an integer"),
            ([_note(at={"x": -1, "y": 8})], "must lie inside the output canvas"),
            ([_note(at={"x": 8})], "texts[0].at.y must be an integer"),
            ([_note(font="typewriter")], "texts[0].font must be one of"),
            ([_note(size=5)], "texts[0].size must be an integer from 6 through 400"),
            ([_note(size=401)], "texts[0].size must be an integer from 6 through 400"),
            ([_note(size=32.5)], "texts[0].size must be an integer"),
            ([_note(size=True)], "texts[0].size must be an integer"),
            ([_note(weight=399)], "texts[0].weight must be an integer from 400 through 700"),
            ([_note(weight=701)], "texts[0].weight must be an integer from 400 through 700"),
            (
                [_note(font="sans", weight=99)],
                "texts[0].weight must be an integer from 100 through 900",
            ),
            ([_note(color="#12")], "texts[0].color must be a six-digit"),
            ([_note(align="middle")], "texts[0].align must be one of"),
            ([_note(line_height=0.7)], "texts[0].line_height must be a finite number"),
            ([_note(line_height=3.1)], "texts[0].line_height must be a finite number"),
            ([_note(line_height=True)], "texts[0].line_height must be a finite number"),
            (
                [_note(glow={"color": "#FFC440"})],
                "texts[0].glow.radius",
            ),
            ([_note(glow={"color": "#FFC440", "radius": 64.5})], "between 0 and 64"),
            (
                [_note(plate={"color": "#B01822", "padding": 201, "corner_radius": 5})],
                "texts[0].plate.padding must be an integer from 0 through 200",
            ),
            (
                [_note(plate={"color": "#B01822", "padding": 5, "corner_radius": -1})],
                "texts[0].plate.corner_radius must be an integer from 0 through 200",
            ),
            (
                [_note(underline={"color": "#E5484D", "width": 0, "style": "wave"})],
                "texts[0].underline.width must be an integer from 1 through 40",
            ),
            (
                [_note(underline={"color": "#E5484D", "width": 3, "style": "dotted"})],
                'texts[0].underline.style must be "straight" or "wave"',
            ),
        ]
        for index, (texts, word) in enumerate(cases):
            with self.subTest(index=index):
                self.edit(texts=texts)
                result, output = self.render(f"bad-{index}.png")
                self.assert_rejected(result, output, word)

    def test_weight_band_boundaries_admitted(self) -> None:
        self.create(_make_solid_png)
        self.edit(
            texts=[
                _note(weight=400),
                _note(text="Sans", font="sans", weight=100, at={"x": 8, "y": 50}),
                _note(text="Sans9", font="sans", weight=900, at={"x": 60, "y": 50}),
            ]
        )
        result, _ = self.render("bounds.png")
        self.assertEqual(result.returncode, 0, msg=result.stderr)

    def test_integer_optionals_normalize_to_floats(self) -> None:
        self.create(_make_solid_png)
        self.edit(texts=[_note(line_height=2, glow={"color": "#FFC440", "radius": 8})])
        result, output = self.render()
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        entry = _read_json(output.with_suffix(".report.json"))["texts"][0]
        self.assertEqual(entry["line_height"], 2.0)
        self.assertEqual(entry["glow"]["radius"], 8.0)


class TestTextPixels(TextFixture):
    def test_note_renders_visible_ink_at_anchor(self) -> None:
        self.create(_make_solid_png)
        self.edit(texts=[_note(color="#000000")])
        result, output = self.render()
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        bbox = self._ink_bbox(output, lambda px: px == BLACK)
        self.assertIsNotNone(bbox)
        # Left-aligned at x=8: ink starts at or just after the anchor.
        self.assertGreaterEqual(bbox[0], 8)
        self.assertLess(bbox[0], 20)
        # Anchor y=8 is the first line's top: the first ink row sits below
        # it by (ascent - cap height), well inside one em.
        self.assertGreaterEqual(bbox[1], 7)
        self.assertLess(bbox[1], 8 + 32)

    def test_align_right_anchors_the_right_edge(self) -> None:
        self.create(_make_solid_png)
        self.edit(padding=2, background="#FFFFFF")
        self.edit(
            texts=[
                _note(
                    font="sans",
                    color="#000000",
                    align="right",
                    at={"x": 100, "y": 10},
                )
            ]
        )
        result, output = self.render()
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        bbox = self._ink_bbox(output, lambda px: px == BLACK)
        self.assertIsNotNone(bbox)
        self.assertLess(bbox[2], 104)
        self.assertGreater(bbox[2], 70)

    def test_line_height_sets_baseline_spacing(self) -> None:
        self.create(lambda p: _make_solid_png(p, width=60, height=200, color=(255, 255, 255)))
        note = _note(text="H\nH", size=40, at={"x": 8, "y": 10}, color="#000000")

        def band_rows(output) -> list[int]:
            rows = []
            with Image.open(output) as img:
                for y in range(img.height):
                    if any(img.getpixel((x, y)) == BLACK for x in range(8, 40)):
                        rows.append(y)
            # Split the row list into consecutive bands.
            bands = []
            for y in rows:
                if not bands or y - bands[-1][-1] > 2:
                    bands.append([y])
                else:
                    bands[-1].append(y)
            return [band[0] for band in bands]

        self.edit(texts=[dict(note, line_height=1.0)])
        result, tight = self.render("lh1.png")
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        self.edit(texts=[dict(note, line_height=2.0)])
        result, loose = self.render("lh2.png")
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        tight_rows = band_rows(tight)
        loose_rows = band_rows(loose)
        self.assertEqual(len(tight_rows), 2)
        self.assertEqual(len(loose_rows), 2)
        self.assertAlmostEqual(loose_rows[1] - loose_rows[0] - (tight_rows[1] - tight_rows[0]), 40)

    def test_hand_and_sans_and_weight_produce_distinct_ink(self) -> None:
        self.create(_make_solid_png)
        outputs = {}
        for name, note in (
            ("hand400", _note(weight=400)),
            ("hand700", _note(weight=700)),
            ("sans", _note(font="sans", weight=400)),
        ):
            self.edit(texts=[note])
            result, output = self.render(f"{name}.png")
            self.assertEqual(result.returncode, 0, msg=result.stderr)
            outputs[name] = output.read_bytes()
        self.assertEqual(len(set(outputs.values())), 3)

    def test_plate_color_appears_at_its_box(self) -> None:
        self.create(lambda p: _make_solid_png(p, color=(255, 255, 255)))
        self.edit(
            texts=[
                _note(
                    color="#000000",
                    plate={"color": "#B01822", "padding": 8, "corner_radius": 4},
                )
            ]
        )
        result, output = self.render()
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        bbox = self._ink_bbox(output, lambda px: px == BLACK)
        self.assertIsNotNone(bbox)
        with Image.open(output) as img:
            # A plate pixel left of the ink and above it: plate red, and the
            # plate extends about its padding beyond the ink bounds.
            self.assertEqual(img.getpixel((max(bbox[0] - 4, 0), (bbox[1] + bbox[3]) // 2)), RED)
            self.assertEqual(img.getpixel(((bbox[0] + bbox[2]) // 2, max(bbox[1] - 4, 0))), RED)
            # Far outside the plate the background is untouched.
            self.assertEqual(img.getpixel((2, 86)), WHITE)

    def test_glow_color_appears_around_text(self) -> None:
        self.create(lambda p: _make_solid_png(p, color=(255, 255, 255)))
        self.edit(
            texts=[
                _note(
                    color="#000000",
                    at={"x": 30, "y": 20},
                    glow={"color": "#FFC440", "radius": 12},
                )
            ]
        )
        result, with_glow = self.render("glow.png")
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        self.edit(texts=[_note(color="#000000", at={"x": 30, "y": 20})])
        result, bare = self.render("bare.png")
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        bbox = self._ink_bbox(bare, lambda px: px == BLACK)
        self.assertIsNotNone(bbox)
        with Image.open(with_glow) as glow_img, Image.open(bare) as bare_img:
            # Between the ink edge and the glow reach: not text, not
            # background, and warmer than the pure-white no-glow pixel.
            probe = (min(bbox[2] + 4, 119), (bbox[1] + bbox[3]) // 2)
            pixel = glow_img.getpixel(probe)
            self.assertNotEqual(pixel, WHITE)
            self.assertNotEqual(pixel, BLACK)
            self.assertEqual(bare_img.getpixel(probe), WHITE)
            self.assertGreater(pixel[0], pixel[2])
            # A far corner keeps the plain background.
            self.assertEqual(glow_img.getpixel((2, 86)), WHITE)

    def test_straight_underline_spans_the_line(self) -> None:
        self.create(lambda p: _make_solid_png(p, color=(255, 255, 255)))
        self.edit(
            texts=[
                _note(
                    color="#000000",
                    at={"x": 10, "y": 15},
                    underline={"color": "#E5484D", "width": 4, "style": "straight"},
                )
            ]
        )
        result, output = self.render()
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        bbox = self._ink_bbox(output, lambda px: px[0] > 200 and px[1] < 120 and px[2] < 120)
        self.assertIsNotNone(bbox)
        text_bbox = self._ink_bbox(output, lambda px: px == BLACK)
        self.assertIsNotNone(text_bbox)
        # The stroke starts at the text's left edge and spans at least most
        # of the line width, drawn below the ink.
        self.assertLessEqual(bbox[0], text_bbox[0] + 2)
        self.assertGreater(bbox[2], text_bbox[0] + (text_bbox[2] - text_bbox[0]) * 0.6)
        self.assertGreater(bbox[1], text_bbox[1])

    def test_wave_underline_sweeps_wider_than_straight(self) -> None:
        self.create(lambda p: _make_solid_png(p, color=(255, 255, 255)))

        def red_span(style: str) -> int:
            self.edit(
                texts=[
                    _note(
                        color="#000000",
                        at={"x": 10, "y": 15},
                        size=48,
                        underline={"color": "#E5484D", "width": 4, "style": style},
                    )
                ]
            )
            result, output = self.render(f"{style}.png")
            self.assertEqual(result.returncode, 0, msg=result.stderr)
            bbox = self._ink_bbox(output, lambda px: px[0] > 200 and px[1] < 120 and px[2] < 120)
            self.assertIsNotNone(bbox)
            return bbox[3] - bbox[1]

        straight = red_span("straight")
        wave = red_span("wave")
        # Amplitude 0.06 x 48 = 2.88px each way on top of the stroke width:
        # the wave spans clearly more rows than the straight stroke.
        self.assertGreater(wave, straight + 3)

    def test_paint_order_note_layers_and_across_entries(self) -> None:
        self.create(lambda p: _make_solid_png(p, color=(255, 255, 255)))
        self.edit(
            texts=[
                _note(
                    text="AAA",
                    color="#000000",
                    at={"x": 10, "y": 30},
                    plate={"color": "#B01822", "padding": 10, "corner_radius": 0},
                ),
                _note(
                    text="BBB",
                    color="#000000",
                    at={"x": 14, "y": 34},
                    plate={"color": "#2E5AAC", "padding": 10, "corner_radius": 0},
                ),
            ]
        )
        result, output = self.render()
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        with Image.open(output) as img:
            pixels = {img.getpixel((x, y)) for x in range(6) for y in range(26, 90)}
            # Both plates show; the later blue plate overlaps the red one.
            self.assertIn(RED, pixels)
            self.assertIn((46, 90, 172), pixels)

    def test_text_paints_above_pane_and_arrow_ink(self) -> None:
        self.create(lambda p: _make_solid_png(p, color=(100, 150, 200)))
        self.edit(
            padding=4,
            arrows=[{"tail": {"x": 5, "y": 45}, "tip": {"x": 115, "y": 45}}],
            texts=[_note(text="Wide", color="#FFFFFF", at={"x": 40, "y": 40}, size=40)],
        )
        result, output = self.render()
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        bbox = self._ink_bbox(output, lambda px: px == WHITE)
        self.assertIsNotNone(bbox)
        # White glyph ink exists above the pane and the arrow's black core.
        self.assertGreater(bbox[3] - bbox[1], 8)

    def test_ink_beyond_the_canvas_is_clipped(self) -> None:
        self.create(_make_solid_png)
        self.edit(
            texts=[
                _note(
                    text="Overflowing line",
                    font="sans",
                    at={"x": 112, "y": 40},
                    color="#000000",
                )
            ]
        )
        result, output = self.render()
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        bbox = self._ink_bbox(output, lambda px: sum(px) < 400)
        self.assertIsNotNone(bbox)
        self.assertEqual(bbox[2], 119)
        with Image.open(output) as img:
            self.assertEqual(img.size, (120, 90))

    def test_render_is_deterministic(self) -> None:
        self.create(_make_solid_png)
        self.edit(
            texts=[
                _note(
                    glow={"color": "#FFC440", "radius": 10},
                    underline={"color": "#E5484D", "width": 3, "style": "wave"},
                )
            ]
        )
        result, first = self.render("t1.png")
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        result, second = self.render("t2.png")
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        self.assertEqual(first.read_bytes(), second.read_bytes())


if __name__ == "__main__":
    unittest.main()
