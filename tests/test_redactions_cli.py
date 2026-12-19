"""CLI subprocess tests for the optional redaction array.

A redaction replaces source pixels before anything else reads them, so the
crop, the spotlight dim and blur, the palette facts and every overlay see
only redacted pixels. The oracles here are literal: the fill colour in
every pixel of the rectangle, a hand-computed block mean for the pixelate
grid, and the absence of a distinctive source colour from the whole output.
"""

from __future__ import annotations

import json
import unittest

from PIL import Image

from tests.test_cli_subprocess import _read_json, _run_cli
from tests.test_spotlight_cli import SpotlightFixture

FILL = "#1E1A16"
FILL_RGB = (30, 26, 22)
MAGENTA = (255, 0, 255)


def _make_solid_png(path, width=20, height=12, color=(240, 240, 240)):
    Image.new("RGB", (width, height), color).save(path, "PNG")


def _make_gradient_png(path, width=20, height=12):
    """RGB image where pixel (x, y) is (x*10, y*20, 0)."""
    image = Image.new("RGB", (width, height))
    for y in range(height):
        for x in range(width):
            image.putpixel((x, y), (x * 10, y * 20, 0))
    image.save(path, "PNG")


def _make_marker_png(path, width=20, height=12, color=MAGENTA):
    """RGB image with a distinctive block at (2, 2, 4, 4) and neutral grey around."""
    image = Image.new("RGB", (width, height), (100, 100, 100))
    for y in range(2, 6):
        for x in range(2, 6):
            image.putpixel((x, y), color)
    image.save(path, "PNG")


def _make_transparent_png(path, width=20, height=12):
    """RGBA image whose left half is fully transparent."""
    image = Image.new("RGBA", (width, height), (200, 100, 50, 0))
    for y in range(height):
        for x in range(width // 2, width):
            image.putpixel((x, y), (200, 100, 50, 255))
    image.save(path, "PNG")


def _redaction(**overrides) -> dict:
    value = {
        "x": 4,
        "y": 3,
        "width": 6,
        "height": 4,
        "mode": "fill",
        "color": FILL,
    }
    given = dict(overrides)
    if given.get("mode") == "pixelate" and "color" not in given:
        # A pixelate entry carries no colour at all.
        del value["color"]
    value.update(given)
    if value.get("color", False) is None:
        # An explicit None drops the key: the entry carries exactly the
        # fields its mode allows.
        del value["color"]
    return value


class RedactionFixture(SpotlightFixture):
    pass


class TestRedactionSchema(RedactionFixture):
    def test_valid_redaction_renders_and_report_mirrors_resolved_fields(self) -> None:
        self.create(_make_solid_png)
        redaction = _redaction(color="#1e1a16")
        self.edit(redactions=[redaction])
        result, output = self.render()
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        report = _read_json(output.with_suffix(".report.json"))
        self.assertEqual(
            report["redactions"],
            [
                {
                    "x": 4,
                    "y": 3,
                    "width": 6,
                    "height": 4,
                    "mode": "fill",
                    "color": FILL,
                }
            ],
        )
        self.assertEqual(report["content_review"], "not_performed")

    def test_pixelate_redaction_mirrors_its_block(self) -> None:
        self.create(_make_solid_png)
        self.edit(redactions=[_redaction(mode="pixelate", block=24, color=None)])
        result, output = self.render()
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        report = _read_json(output.with_suffix(".report.json"))
        entry = report["redactions"][0]
        self.assertEqual(entry["mode"], "pixelate")
        self.assertEqual(entry["block"], 24)
        self.assertNotIn("color", entry)

    def test_absent_redactions_report_has_no_key(self) -> None:
        self.create(_make_solid_png)
        result, output = self.render()
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        self.assertNotIn("redactions", _read_json(output.with_suffix(".report.json")))

    def test_malformed_redactions_rejected_with_specific_diagnostics(self) -> None:
        self.create(_make_solid_png)
        cases: list[tuple[object, str]] = [
            (None, "redactions must be a nonempty array of redaction objects"),
            ([], "redactions must be a nonempty array of redaction objects"),
            ("x", "redactions must be a nonempty array of redaction objects"),
            (5, "redactions must be a nonempty array of redaction objects"),
            ([None], "redactions[0] must be a JSON object"),
            ([{}], 'redactions[0].mode must be "fill" or "pixelate"'),
            ([_redaction(extra=1)], "redactions[0] has unknown fields"),
            ([_redaction(mode="blur")], 'redactions[0].mode must be "fill" or "pixelate"'),
            ([_redaction(mode=5)], 'redactions[0].mode must be "fill" or "pixelate"'),
            ([_redaction(mode=None)], 'redactions[0].mode must be "fill" or "pixelate"'),
            (
                [_redaction(block=24)],
                'redactions[0].block is not valid when mode is "fill"',
            ),
            (
                [_redaction(mode="pixelate", color=FILL, block=24)],
                'redactions[0].color is not valid when mode is "pixelate"',
            ),
            (
                [_redaction(color=None)],
                'redactions[0].color is required when mode is "fill"',
            ),
            (
                [_redaction(mode="pixelate", color=None)],
                'redactions[0].block is required when mode is "pixelate"',
            ),
            ([_redaction(x=-1)], "redactions[0].x must be a nonnegative integer"),
            ([_redaction(x=True)], "redactions[0].x must be a nonnegative integer"),
            ([_redaction(x=1.5)], "redactions[0].x must be a nonnegative integer"),
            ([_redaction(y="0")], "redactions[0].y must be a nonnegative integer"),
            ([_redaction(width=0)], "redactions[0].width must be a positive integer"),
            ([_redaction(height=-2)], "redactions[0].height must be a positive integer"),
            ([_redaction(width=4, height=4, x=18)], "redactions[0] must lie fully inside source"),
            ([_redaction(color="red")], "redactions[0].color must be a six-digit #RRGGBB string"),
            (
                [_redaction(color="#12345")],
                "redactions[0].color must be a six-digit #RRGGBB string",
            ),
            (
                [_redaction(mode="pixelate", color=None, block=7)],
                "redactions[0].block must be an integer from 8 through 256",
            ),
            (
                [_redaction(mode="pixelate", color=None, block=257)],
                "redactions[0].block must be an integer from 8 through 256",
            ),
            (
                [_redaction(mode="pixelate", color=None, block=8.5)],
                "redactions[0].block must be an integer from 8 through 256 (not a boolean)",
            ),
        ]
        for index, (redactions, word) in enumerate(cases):
            with self.subTest(index=index):
                self.edit(redactions=redactions)
                result, output = self.render(f"bad-{index}.png")
                self.assert_rejected(result, output, word)

    def test_redaction_outside_the_crop_renders_and_reports(self) -> None:
        self.create(_make_solid_png)
        self.edit(crop={"x": 0, "y": 0, "width": 6, "height": 6})
        outside = {"x": 10, "y": 8, "width": 4, "height": 3, "mode": "fill", "color": FILL}
        self.edit(redactions=[outside])
        result, output = self.render()
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        report = _read_json(output.with_suffix(".report.json"))
        self.assertEqual(report["redactions"][0]["x"], 10)
        # The rectangle is outside the crop, so the visible pixels are the
        # plain render's pixels.
        with Image.open(output) as image:
            self.assertEqual(image.getpixel((2, 2)), (240, 240, 240))


class TestRedactionPixels(RedactionFixture):
    def test_fill_paints_every_pixel_of_the_rectangle(self) -> None:
        self.create(lambda p: _make_solid_png(p, color=(240, 240, 240)))
        self.edit(redactions=[_redaction()])
        result, output = self.render()
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        with Image.open(output) as image:
            # Every pixel of the rectangle (4, 3) to (9, 6) is the fill colour.
            for y in range(3, 7):
                for x in range(4, 10):
                    self.assertEqual(image.getpixel((x, y)), FILL_RGB, msg=f"{x},{y}")
            # The pixels just outside the rectangle are untouched.
            for probe in ((3, 3), (10, 3), (4, 2), (4, 7), (9, 7)):
                self.assertEqual(image.getpixel(probe), (240, 240, 240), msg=str(probe))

    def test_fill_makes_a_transparent_source_opaque(self) -> None:
        self.create(_make_transparent_png)
        self.edit(background="#FFFFFF", redactions=[_redaction()])
        result, output = self.render()
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        with Image.open(output) as image:
            # The redacted rectangle carries the fill colour at full opacity.
            self.assertEqual(image.getpixel((6, 4)), FILL_RGB)
            # The transparent source outside the rectangle still composites
            # to the background, so the fill really did add the alpha.
            self.assertEqual(image.getpixel((2, 4)), (255, 255, 255))
            # The opaque half of the source is unchanged.
            self.assertEqual(image.getpixel((15, 4)), (200, 100, 50))

    def test_pixelate_replaces_the_rectangle_with_flat_blocks(self) -> None:
        self.create(_make_gradient_png)
        self.edit(redactions=[_redaction(x=0, y=0, width=16, height=4, mode="pixelate", block=8)])
        result, output = self.render()
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        with Image.open(output) as image:
            # The 16x4 rectangle shrinks to a 2x1 block grid: each block is the
            # BOX average of its eight columns and four rows.
            #   block 0: R = (0+10+...+70)/8 = 35, G = (0+20+40+60)/4 = 30
            #   block 1: R = (80+10*8+...+150)/8 = 115, G = 30
            for y in range(0, 4):
                for x in range(0, 8):
                    self.assertEqual(image.getpixel((x, y)), (35, 30, 0), msg=f"{x},{y}")
                for x in range(8, 16):
                    self.assertEqual(image.getpixel((x, y)), (115, 30, 0), msg=f"{x},{y}")
            # A pixel outside the rectangle keeps its source value.
            self.assertEqual(image.getpixel((17, 5)), (170, 100, 0))

    def test_pixelate_block_grid_is_flat_across_one_block(self) -> None:
        self.create(_make_gradient_png)
        self.edit(redactions=[_redaction(x=0, y=0, width=8, height=4, mode="pixelate", block=8)])
        result, output = self.render()
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        with Image.open(output) as image:
            # The rectangle is shorter than one block, so it averages over
            # itself: R = (0+10+...+70)/8 = 35, G = 30.
            for y in range(0, 4):
                for x in range(0, 8):
                    self.assertEqual(image.getpixel((x, y)), (35, 30, 0), msg=f"{x},{y}")

    def test_redaction_is_painted_before_the_spotlight_blur(self) -> None:
        self.create(_make_marker_png)
        self.edit(
            redactions=[_redaction(x=2, y=2, width=4, height=4, color="#101010")],
            spotlight={
                "opacity": 0.5,
                "blur_radius": 4,
                "regions": [{"x": 12, "y": 6, "width": 4, "height": 4}],
            },
        )
        result, output = self.render()
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        with Image.open(output) as image:
            rgb = image.convert("RGB")
            pixels = {rgb.getpixel((x, y)) for x in range(rgb.width) for y in range(rgb.height)}
        # The distinctive source colour was replaced before the blur could
        # spread it, so it survives nowhere in the output.
        self.assertNotIn(MAGENTA, pixels)
        with Image.open(output) as image:
            # Inside the redacted rectangle the blur mixes the fill colour
            # with the grey surround, so every pixel stays at or below the
            # surround's own grey and the centre is strictly darker.
            for y in range(2, 6):
                for x in range(2, 6):
                    pixel = image.getpixel((x, y))
                    self.assertLessEqual(max(pixel), 100, msg=f"{x},{y}")
            self.assertLess(max(image.getpixel((3, 3))), 100)

    def test_redaction_is_painted_before_the_palette_samples(self) -> None:
        self.create(lambda p: _make_solid_png(p, width=40, height=20))
        self.edit(
            redactions=[_redaction(x=8, y=2, width=26, height=16, color="#123456")],
            arrows=[{"tail": {"x": 12, "y": 10}, "tip": {"x": 30, "y": 10}}],
        )
        result, output = self.render()
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        facts = _run_cli("palette", str(self.project), "--arrow", "0", cwd=self.tmp)
        self.assertEqual(facts.returncode, 0, msg=facts.stderr)
        payload = json.loads(facts.stdout)
        sampled = {entry["color"] for entry in payload["path_palette"]}
        # The arrow's corridor lies inside the redacted rectangle, so the
        # sampled path colours are the redaction colour and nothing else.
        self.assertIn("#123456", sampled)
        self.assertNotIn("#F0F0F0", sampled)

    def test_redactions_paint_in_array_order(self) -> None:
        self.create(lambda p: _make_solid_png(p, color=(240, 240, 240)))
        self.edit(
            redactions=[
                _redaction(x=2, y=2, width=8, height=8, color="#FF0000"),
                _redaction(x=4, y=4, width=8, height=8, color="#0000FF"),
            ]
        )
        result, output = self.render()
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        with Image.open(output) as image:
            # The later rectangle paints over the earlier one.
            self.assertEqual(image.getpixel((3, 3)), (255, 0, 0))
            self.assertEqual(image.getpixel((5, 5)), (0, 0, 255))

    def test_redaction_render_is_deterministic(self) -> None:
        self.create(_make_gradient_png)
        self.edit(redactions=[_redaction(x=0, y=0, width=16, height=4, mode="pixelate", block=8)])
        result, first = self.render("r1.png")
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        result, second = self.render("r2.png")
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        self.assertEqual(first.read_bytes(), second.read_bytes())


if __name__ == "__main__":
    unittest.main()
