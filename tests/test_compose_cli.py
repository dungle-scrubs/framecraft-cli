"""CLI subprocess tests for the compose command.

A composition joins finished images at native size onto a background, in
order, with a gap, a padding and a cross-axis align. The tests assert
literal pixel placements for row and column layouts with each align on
images of different sizes, that gap and padding carry the background,
alpha is respected, gradients and export scaling behave as in render, the
admission limit rejects, every documented rejection fires, inputs are
never replaced, and the report carries the exact field set.
"""

from __future__ import annotations

import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from PIL import Image

from tests.test_cli_subprocess import _run_cli

RED = (255, 0, 0)
BLUE = (0, 0, 255)
YELLOW = (255, 255, 0)
WHITE = (255, 255, 255)
GREEN_BG = (0, 255, 0)


def _solid(path: Path, width: int, height: int, color, mode: str = "RGB") -> None:
    Image.new(mode, (width, height), color).save(path, "PNG")


def _rgba_marks(path: Path) -> None:
    """4x2 RGBA: opaque red left, transparent middle, alpha-128 blue right."""
    image = Image.new("RGBA", (4, 2), (0, 0, 0, 0))
    for y in range(2):
        for x in range(4):
            if x == 0:
                image.putpixel((x, y), (*RED, 255))
            elif x == 1:
                image.putpixel((x, y), (0, 0, 0, 0))
            else:
                image.putpixel((x, y), (*BLUE, 128))
    image.save(path, "PNG")


class ComposeFixture(unittest.TestCase):
    def setUp(self) -> None:
        self._temp = tempfile.TemporaryDirectory(prefix="framecraft-compose-")
        self.addCleanup(self._temp.cleanup)
        self.tmp = Path(self._temp.name)

    def make(self, name: str, factory) -> Path:
        path = self.tmp / name
        factory(path)
        return path

    def compose(
        self,
        composition: dict | str | Path,
        output: str | Path = "pair.png",
        *extra: str,
        cwd: Path | None = None,
    ):
        if not isinstance(composition, Path):
            path = self.tmp / "pair.json"
            if isinstance(composition, str):
                path.write_text(composition)
            else:
                path.write_text(json.dumps(composition))
            composition = path
        output_path = Path(output)
        if not output_path.is_absolute():
            output_path = (cwd or self.tmp) / output_path
        return _run_cli("compose", str(composition), str(output_path), *extra, cwd=cwd or self.tmp)

    def leftovers(self) -> list[str]:
        return sorted(
            entry.name for entry in self.tmp.iterdir() if entry.name.startswith(".framecraft-")
        )


class TestComposePlacement(ComposeFixture):
    """Literal pixels for row and column layouts with each align."""

    A = (4, 2, RED)  # wide and short
    B = (2, 4, BLUE)  # narrow and tall

    def _run_layout(self, layout: str, align: str | None):
        self.make("a.png", lambda p: _solid(p, *self.A))
        self.make("b.png", lambda p: _solid(p, *self.B))
        composition = {
            "version": 1,
            "layout": layout,
            "gap": 1,
            "padding": 2,
            "background": "#00FF00",
            "images": ["a.png", "b.png"],
        }
        if align is not None:
            composition["align"] = align
        result = self.compose(composition)
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        return _read_json_file(self.tmp / "pair.report.json")

    def test_row_center_places_free_half_before_each_image(self) -> None:
        report = self._run_layout("row", None)
        self.assertEqual(report["align"], "center")
        self.assertEqual(report["images"][0]["placed_at"], {"x": 2, "y": 3})
        self.assertEqual(report["images"][1]["placed_at"], {"x": 7, "y": 2})
        self.assertEqual(report["output_size"], [11, 8])
        with Image.open(self.tmp / "pair.png") as image:
            self.assertEqual(image.getpixel((2, 3)), RED)
            self.assertEqual(image.getpixel((5, 4)), RED)
            self.assertEqual(image.getpixel((7, 2)), BLUE)
            self.assertEqual(image.getpixel((8, 5)), BLUE)

    def test_row_start_keeps_the_padding_edge(self) -> None:
        self._run_layout("row", "start")
        with Image.open(self.tmp / "pair.png") as image:
            self.assertEqual(image.getpixel((2, 2)), RED)
            self.assertEqual(image.getpixel((2, 3)), RED)
            self.assertEqual(image.getpixel((2, 4)), GREEN_BG)
            self.assertEqual(image.getpixel((7, 2)), BLUE)

    def test_row_end_pushes_against_the_far_edge(self) -> None:
        self._run_layout("row", "end")
        with Image.open(self.tmp / "pair.png") as image:
            self.assertEqual(image.getpixel((2, 4)), RED)
            self.assertEqual(image.getpixel((2, 5)), RED)
            self.assertEqual(image.getpixel((2, 3)), GREEN_BG)
            self.assertEqual(image.getpixel((7, 2)), BLUE)

    def test_column_center_places_free_half_before_each_image(self) -> None:
        report = self._run_layout("column", "center")
        self.assertEqual(report["images"][0]["placed_at"], {"x": 2, "y": 2})
        self.assertEqual(report["images"][1]["placed_at"], {"x": 3, "y": 5})
        self.assertEqual(report["output_size"], [8, 11])
        with Image.open(self.tmp / "pair.png") as image:
            self.assertEqual(image.getpixel((2, 2)), RED)
            self.assertEqual(image.getpixel((5, 3)), RED)
            self.assertEqual(image.getpixel((3, 5)), BLUE)
            self.assertEqual(image.getpixel((4, 8)), BLUE)

    def test_column_start_keeps_the_padding_edge(self) -> None:
        self._run_layout("column", "start")
        with Image.open(self.tmp / "pair.png") as image:
            self.assertEqual(image.getpixel((2, 2)), RED)
            self.assertEqual(image.getpixel((2, 5)), BLUE)

    def test_column_end_pushes_against_the_far_edge(self) -> None:
        self._run_layout("column", "end")
        with Image.open(self.tmp / "pair.png") as image:
            self.assertEqual(image.getpixel((2, 2)), RED)
            self.assertEqual(image.getpixel((4, 5)), BLUE)

    def test_gap_and_padding_areas_equal_the_background(self) -> None:
        self.make("a.png", lambda p: _solid(p, *self.A))
        self.make("b.png", lambda p: _solid(p, *self.B))
        self.compose(
            {
                "version": 1,
                "layout": "row",
                "gap": 1,
                "padding": 2,
                "background": "#123456",
                "images": ["a.png", "b.png"],
            }
        )
        with Image.open(self.tmp / "pair.png") as image:
            self.assertEqual(image.size, (11, 8))
            # Padding: every corner ring pixel and the outer frame.
            for x, y in ((0, 0), (10, 0), (0, 7), (10, 7), (1, 1), (6, 6)):
                self.assertEqual(image.getpixel((x, y)), (0x12, 0x34, 0x56))
            # Gap column between the two images (a ends at x=5, b starts x=7).
            for y in range(8):
                self.assertEqual(image.getpixel((6, y)), (0x12, 0x34, 0x56))
            # The cross-axis strip above and below the short first image.
            for x in (2, 3, 4, 5):
                self.assertEqual(image.getpixel((x, 2)), (0x12, 0x34, 0x56))
                self.assertEqual(image.getpixel((x, 5)), (0x12, 0x34, 0x56))

    def test_three_images_keep_order_with_accumulating_gaps(self) -> None:
        self.make("a.png", lambda p: _solid(p, 2, 2, RED))
        self.make("b.png", lambda p: _solid(p, 1, 2, BLUE))
        self.make("c.png", lambda p: _solid(p, 3, 2, YELLOW))
        result = self.compose(
            {
                "version": 1,
                "layout": "row",
                "gap": 2,
                "padding": 0,
                "background": "#FFFFFF",
                "images": ["a.png", "b.png", "c.png"],
            }
        )
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        with Image.open(self.tmp / "pair.png") as image:
            self.assertEqual(image.size, (10, 2))
            self.assertEqual(image.getpixel((0, 0)), RED)
            self.assertEqual(image.getpixel((1, 1)), RED)
            self.assertEqual(image.getpixel((2, 0)), WHITE)
            self.assertEqual(image.getpixel((4, 0)), BLUE)
            self.assertEqual(image.getpixel((6, 0)), WHITE)
            self.assertEqual(image.getpixel((7, 0)), YELLOW)
            self.assertEqual(image.getpixel((9, 1)), YELLOW)
        report = _read_json_file(self.tmp / "pair.report.json")
        self.assertEqual(
            [entry["placed_at"] for entry in report["images"]],
            [{"x": 0, "y": 0}, {"x": 4, "y": 0}, {"x": 7, "y": 0}],
        )

    def test_column_orders_top_to_bottom(self) -> None:
        self.make("a.png", lambda p: _solid(p, 2, 2, RED))
        self.make("b.png", lambda p: _solid(p, 1, 2, BLUE))
        self.make("c.png", lambda p: _solid(p, 3, 2, YELLOW))
        result = self.compose(
            {
                "version": 1,
                "layout": "column",
                "gap": 2,
                "padding": 0,
                "background": "#FFFFFF",
                "images": ["a.png", "b.png", "c.png"],
            }
        )
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        with Image.open(self.tmp / "pair.png") as image:
            self.assertEqual(image.size, (3, 10))
            self.assertEqual(image.getpixel((0, 0)), RED)
            self.assertEqual(image.getpixel((1, 4)), BLUE)
            self.assertEqual(image.getpixel((0, 8)), YELLOW)
            self.assertEqual(image.getpixel((0, 2)), WHITE)


class TestComposeInputs(ComposeFixture):
    def test_rgba_alpha_is_respected(self) -> None:
        self.make("a.png", _rgba_marks)
        self.make("b.png", lambda p: _solid(p, 4, 2, WHITE))
        result = self.compose(
            {
                "version": 1,
                "layout": "row",
                "gap": 0,
                "padding": 0,
                "background": "#FFFFFF",
                "images": ["a.png", "b.png"],
            }
        )
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        with Image.open(self.tmp / "pair.png") as image:
            self.assertEqual(image.size, (8, 2))
            # Opaque red stays red; transparent shows the background; the
            # alpha-128 blue blends onto white.
            self.assertEqual(image.getpixel((0, 0)), RED)
            self.assertEqual(image.getpixel((1, 0)), WHITE)
            blended = image.getpixel((2, 0))
            self.assertGreater(blended[0], 100)
            self.assertLess(blended[0], 200)
            self.assertEqual(blended[2], 255)
            self.assertEqual(image.getpixel((4, 0)), WHITE)

    def test_gradient_background_covers_the_canvas(self) -> None:
        self.make("a.png", lambda p: _solid(p, 4, 2, WHITE))
        self.make("b.png", lambda p: _solid(p, 4, 2, WHITE))
        result = self.compose(
            {
                "version": 1,
                "layout": "row",
                "gap": 2,
                "padding": 5,
                "background": {
                    "type": "linear",
                    "from": "#000000",
                    "to": "#FFFFFF",
                    "angle": 90,
                },
                "images": ["a.png", "b.png"],
            }
        )
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        with Image.open(self.tmp / "pair.png") as image:
            self.assertEqual(image.size, (20, 12))
            self.assertEqual(image.getpixel((0, 0)), (0, 0, 0))
            self.assertEqual(image.getpixel((0, 11)), (0, 0, 0))
            self.assertEqual(image.getpixel((19, 0)), (255, 255, 255))
            self.assertEqual(image.getpixel((19, 11)), (255, 255, 255))
            # The gap column shows the gradient, not the images: strictly
            # between the two stops at x=9 (share 9/19).
            gap_pixel = image.getpixel((9, 0))
            for channel in gap_pixel:
                self.assertGreater(channel, 100)
                self.assertLess(channel, 200)

    def test_images_resolve_against_the_composition_directory(self) -> None:
        nested = self.tmp / "nested"
        nested.mkdir()
        _solid(nested / "a.png", 4, 2, RED)
        _solid(nested / "b.png", 4, 2, BLUE)
        composition = {
            "version": 1,
            "layout": "row",
            "gap": 0,
            "padding": 0,
            "background": "#FFFFFF",
            "images": ["a.png", "b.png"],
        }
        (nested / "pair.json").write_text(json.dumps(composition))
        elsewhere = self.tmp / "elsewhere"
        elsewhere.mkdir()
        result = self.compose(nested / "pair.json", "out.png", cwd=elsewhere)
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        self.assertTrue((elsewhere / "out.png").is_file())
        with Image.open(elsewhere / "out.png") as image:
            self.assertEqual(image.getpixel((0, 0)), RED)
            self.assertEqual(image.getpixel((7, 1)), BLUE)


class TestComposeExport(ComposeFixture):
    def _two_images(self) -> None:
        self.make("a.png", lambda p: _solid(p, 10, 8, RED))
        self.make("b.png", lambda p: _solid(p, 10, 8, BLUE))

    def test_scale_halves_the_canvas_once(self) -> None:
        self._two_images()
        result = self.compose(
            {
                "version": 1,
                "layout": "row",
                "gap": 0,
                "padding": 0,
                "background": "#FFFFFF",
                "images": ["a.png", "b.png"],
                "export": {"scale": 0.5},
            }
        )
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        report = _read_json_file(self.tmp / "pair.report.json")
        self.assertEqual(report["output_size"], [10, 4])
        self.assertEqual(report["native_size"], [20, 8])
        self.assertEqual(report["export"], {"scale": 0.5})
        self.assertEqual(report["scale"], 0.5)
        self.assertEqual(report["format"], "PNG")
        with Image.open(self.tmp / "pair.png") as image:
            self.assertEqual(image.size, (10, 4))

    def test_max_width_shrinks_proportionally(self) -> None:
        self._two_images()
        result = self.compose(
            {
                "version": 1,
                "layout": "row",
                "gap": 0,
                "padding": 0,
                "background": "#FFFFFF",
                "images": ["a.png", "b.png"],
                "export": {"max_width": 16},
            }
        )
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        report = _read_json_file(self.tmp / "pair.report.json")
        self.assertEqual(report["output_size"], [16, 6])
        with Image.open(self.tmp / "pair.png") as image:
            self.assertEqual(image.size, (16, 6))

    def test_jpeg_output_format(self) -> None:
        self._two_images()
        result = self.compose(
            {
                "version": 1,
                "layout": "row",
                "gap": 0,
                "padding": 0,
                "background": "#FFFFFF",
                "images": ["a.png", "b.png"],
                "export": {"quality": 80},
            },
            "pair.jpg",
        )
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        report = _read_json_file(self.tmp / "pair.report.json")
        self.assertEqual(report["format"], "JPEG")
        self.assertEqual(report["export"], {"quality": 80})
        with Image.open(self.tmp / "pair.jpg") as image:
            self.assertEqual(image.format, "JPEG")
            self.assertEqual(image.size, (20, 8))

    def test_webp_output_format_without_export(self) -> None:
        self._two_images()
        result = self.compose(
            {
                "version": 1,
                "layout": "row",
                "gap": 0,
                "padding": 0,
                "background": "#FFFFFF",
                "images": ["a.png", "b.png"],
            },
            "pair.webp",
        )
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        report = _read_json_file(self.tmp / "pair.report.json")
        self.assertEqual(report["format"], "WEBP")
        self.assertNotIn("export", report)
        self.assertNotIn("native_size", report)
        self.assertEqual(report["scale"], 1)
        with Image.open(self.tmp / "pair.webp") as image:
            self.assertEqual(image.format, "WEBP")


class TestComposeAdmission(ComposeFixture):
    def test_a_canvas_past_the_ceiling_rejects(self) -> None:
        self.make("a.png", lambda p: _solid(p, 5000, 5000, RED))
        self.make("b.png", lambda p: _solid(p, 5000, 5000, BLUE))
        result = self.compose(
            {
                "version": 1,
                "layout": "row",
                "gap": 0,
                "padding": 0,
                "background": "#FFFFFF",
                "images": ["a.png", "b.png"],
            }
        )
        self.assertEqual(result.returncode, 2)
        self.assertIn("composition exceeds 40000000 pixel admission limit", result.stderr)
        self.assertFalse((self.tmp / "pair.png").exists())

    def test_one_image_past_the_ceiling_rejects(self) -> None:
        self.make("a.png", lambda p: _solid(p, 7000, 6000, RED))
        self.make("b.png", lambda p: _solid(p, 2, 2, BLUE))
        result = self.compose(
            {
                "version": 1,
                "layout": "row",
                "gap": 0,
                "padding": 0,
                "background": "#FFFFFF",
                "images": ["a.png", "b.png"],
            }
        )
        self.assertEqual(result.returncode, 2)
        self.assertIn("image a.png exceeds 40000000 pixel admission limit", result.stderr)


class TestComposeRejections(ComposeFixture):
    def setUp(self) -> None:
        super().setUp()
        self.make("a.png", lambda p: _solid(p, 4, 2, RED))
        self.make("b.png", lambda p: _solid(p, 2, 4, BLUE))

    def _composition(self, **updates) -> dict:
        composition = {
            "version": 1,
            "layout": "row",
            "gap": 1,
            "padding": 1,
            "background": "#FFFFFF",
            "images": ["a.png", "b.png"],
        }
        composition.update(updates)
        return composition

    def assert_rejected(self, composition: dict | str, needle: str, *extra: str) -> None:
        result = self.compose(composition, "pair.png", *extra)
        self.assertEqual(result.returncode, 2, msg=result.stderr)
        self.assertIn(needle, result.stderr)
        self.assertFalse((self.tmp / "pair.png").exists())

    def test_not_valid_json(self) -> None:
        self.assert_rejected("{oops", "is not valid JSON")

    def test_nonfinite_number(self) -> None:
        self.assert_rejected('{"version": 1, "gap": NaN, "renders": 1}', "not a JSON number")

    def test_duplicate_keys(self) -> None:
        self.assert_rejected(
            '{"version": 1, "gap": 1, "gap": 2, "layout": "row"}', "has duplicate key"
        )

    def test_unknown_field(self) -> None:
        self.assert_rejected(self._composition(title="x"), "composition has unknown fields")

    def test_version_two(self) -> None:
        self.assert_rejected(self._composition(version=2), "version must be 1")

    def test_layout_unknown(self) -> None:
        self.assert_rejected(self._composition(layout="diagonal"), 'layout must be "row"')

    def test_layout_missing(self) -> None:
        composition = self._composition()
        del composition["layout"]
        self.assert_rejected(composition, 'layout must be "row"')

    def test_gap_bounds_and_types(self) -> None:
        for gap in (-1, 2001, True, 1.5, "4"):
            with self.subTest(gap=gap):
                self.assert_rejected(
                    self._composition(gap=gap), "gap must be an integer from 0 through 2000"
                )

    def test_padding_bounds_and_types(self) -> None:
        for padding in (-1, 2001, False):
            with self.subTest(padding=padding):
                self.assert_rejected(
                    self._composition(padding=padding),
                    "padding must be an integer from 0 through 2000",
                )

    def test_background_solid_form(self) -> None:
        self.assert_rejected(self._composition(background="white"), "six-digit #RRGGBB")

    def test_background_gradient_form(self) -> None:
        self.assert_rejected(
            self._composition(background={"type": "radial"}),
            'background.type must be "linear"',
        )

    def test_images_too_few(self) -> None:
        self.assert_rejected(self._composition(images=["a.png"]), "2 through 12")

    def test_images_too_many(self) -> None:
        self.make("c.png", lambda p: _solid(p, 2, 2, RED))
        self.assert_rejected(
            self._composition(images=["c.png"] * 13),
            "images must be an array of 2 through 12 nonempty strings",
        )

    def test_images_entry_not_a_string(self) -> None:
        self.assert_rejected(self._composition(images=["a.png", 5]), "images[1]")

    def test_images_entry_empty(self) -> None:
        self.assert_rejected(self._composition(images=["a.png", ""]), "images[1]")

    def test_align_unknown(self) -> None:
        self.assert_rejected(self._composition(align="middle"), 'align must be "start"')

    def test_export_scale_with_max_width(self) -> None:
        self.assert_rejected(
            self._composition(export={"scale": 0.5, "max_width": 100}),
            "export must not set both scale and max_width",
        )

    def test_export_quality_on_png(self) -> None:
        self.assert_rejected(
            self._composition(export={"quality": 90}),
            "export.quality applies only to .jpg, .jpeg and .webp outputs",
        )

    def test_output_suffix_unknown(self) -> None:
        result = self.compose(self._composition(), "pair.gif")
        self.assertEqual(result.returncode, 2)
        self.assertIn("output path must end in", result.stderr)

    def test_missing_image(self) -> None:
        self.assert_rejected(
            self._composition(images=["absent.png", "b.png"]), "cannot read image absent.png"
        )

    def test_unidentifiable_image(self) -> None:
        (self.tmp / "text.png").write_text("not an image")
        self.assert_rejected(
            self._composition(images=["text.png", "b.png"]),
            "cannot identify image text.png",
        )

    def test_unsupported_format(self) -> None:
        Image.new("P", (4, 2)).save(self.tmp / "a.gif", "GIF")
        self.assert_rejected(
            self._composition(images=["a.gif", "b.png"]),
            "unsupported image format for a.gif",
        )

    def test_animated_image(self) -> None:
        first = Image.new("RGBA", (4, 2), (255, 0, 0, 255))
        second = Image.new("RGBA", (4, 2), (0, 0, 255, 255))
        first.save(self.tmp / "anim.png", "PNG", append_images=[second])
        self.assert_rejected(
            self._composition(images=["anim.png", "b.png"]), "multiple frames (animation)"
        )

    def test_missing_composition_file(self) -> None:
        result = self.compose(self.tmp / "absent.json")
        self.assertEqual(result.returncode, 2)
        self.assertIn("cannot read absent.json", result.stderr)

    def test_composition_over_sixty_four_kib(self) -> None:
        self.assert_rejected("0" * 70000, "exceeds 65536 bytes")

    def test_composition_not_utf8(self) -> None:
        path = self.tmp / "pair.json"
        path.write_bytes(b"\xff\xfe\x00")
        result = self.compose(path)
        self.assertEqual(result.returncode, 2)
        self.assertIn("not valid UTF-8", result.stderr)


class TestComposeProtection(ComposeFixture):
    def setUp(self) -> None:
        super().setUp()
        self.make("a.png", lambda p: _solid(p, 4, 2, RED))
        self.make("b.png", lambda p: _solid(p, 2, 4, BLUE))
        self.composition = {
            "version": 1,
            "layout": "row",
            "gap": 0,
            "padding": 0,
            "background": "#FFFFFF",
            "images": ["a.png", "b.png"],
        }

    def test_existing_output_refuses_without_force(self) -> None:
        (self.tmp / "pair.png").write_bytes(b"pre-existing")
        result = self.compose(self.composition)
        self.assertEqual(result.returncode, 2)
        self.assertIn("already exists (pass --force to replace it)", result.stderr)
        self.assertEqual((self.tmp / "pair.png").read_bytes(), b"pre-existing")

    def test_existing_report_refuses_without_force(self) -> None:
        (self.tmp / "pair.report.json").write_text("{}")
        result = self.compose(self.composition)
        self.assertEqual(result.returncode, 2)
        self.assertIn("already exists (pass --force to replace it)", result.stderr)
        self.assertEqual((self.tmp / "pair.report.json").read_text(), "{}")
        self.assertFalse((self.tmp / "pair.png").exists())

    def test_output_colliding_with_an_input_refuses_even_with_force(self) -> None:
        result = self.compose(self.composition, "a.png", "--force")
        self.assertEqual(result.returncode, 2)
        self.assertIn("cannot replace an input image: ", result.stderr)
        with Image.open(self.tmp / "a.png") as image:
            self.assertEqual(image.getpixel((0, 0)), RED)

    def test_report_colliding_with_an_input_refuses_even_with_force(self) -> None:
        report = self.tmp / "pair.report.json"
        try:
            report.symlink_to(self.tmp / "a.png")
        except OSError:
            self.skipTest("symlinks not supported here")
        result = self.compose(self.composition, "pair.png", "--force")
        self.assertEqual(result.returncode, 2)
        self.assertIn("cannot replace an input image", result.stderr)
        self.assertFalse((self.tmp / "pair.png").exists())

    def test_output_aliasing_an_input_refuses(self) -> None:
        alias = self.tmp / "alias.png"
        try:
            alias.symlink_to(self.tmp / "a.png")
        except OSError:
            self.skipTest("symlinks not supported here")
        result = self.compose(self.composition, alias, "--force")
        self.assertEqual(result.returncode, 2)
        self.assertIn("cannot replace an input image", result.stderr)

    def test_output_aliasing_the_composition_file_refuses(self) -> None:
        alias = self.tmp / "alias.png"
        try:
            alias.symlink_to(self.tmp / "pair.json")
        except OSError:
            self.skipTest("symlinks not supported here")
        result = self.compose(self.composition, alias, "--force")
        self.assertEqual(result.returncode, 2)
        self.assertIn("cannot replace the composition file", result.stderr)

    def test_output_directly_naming_the_composition_file_refuses(self) -> None:
        # A composition file may carry any name, so name it .png: writing
        # the output over it must refuse even with --force.
        (self.tmp / "comp.png").write_text(json.dumps(self.composition))
        result = self.compose(self.tmp / "comp.png", "comp.png", "--force")
        self.assertEqual(result.returncode, 2)
        self.assertIn("cannot replace the composition file", result.stderr)
        self.assertIn("layout", (self.tmp / "comp.png").read_text())

    def test_output_being_a_directory_refuses(self) -> None:
        (self.tmp / "pair.png").mkdir()
        result = self.compose(self.composition, "pair.png", "--force")
        self.assertEqual(result.returncode, 2)
        self.assertIn("cannot replace an existing directory", result.stderr)
        self.assertTrue((self.tmp / "pair.png").is_dir())

    def test_force_replaces_both_files_and_leaves_no_temporaries(self) -> None:
        result = self.compose(self.composition)
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        first = (self.tmp / "pair.png").read_bytes()
        self.composition["gap"] = 3
        result = self.compose(self.composition, "pair.png", "--force")
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        self.assertNotEqual((self.tmp / "pair.png").read_bytes(), first)
        self.assertEqual(self.leftovers(), [])


class TestComposeReport(ComposeFixture):
    def test_field_set_and_values(self) -> None:
        self.make("a.png", lambda p: _solid(p, 4, 2, RED))
        self.make("b.png", lambda p: _solid(p, 2, 4, BLUE))
        composition = {
            "version": 1,
            "layout": "row",
            "gap": 2,
            "padding": 3,
            "align": "end",
            "background": {"type": "linear", "from": "#000000", "to": "#FFFFFF", "angle": 90},
            "images": ["a.png", "b.png"],
            "export": {"scale": 0.5},
        }
        (self.tmp / "pair.json").write_text(json.dumps(composition))
        result = self.compose(self.tmp / "pair.json")
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        report = _read_json_file(self.tmp / "pair.report.json")
        self.assertEqual(
            set(report),
            {
                "version",
                "composition_sha256",
                "output_sha256",
                "layout",
                "gap",
                "padding",
                "align",
                "background",
                "images",
                "output_size",
                "scale",
                "export",
                "native_size",
                "format",
            },
        )
        self.assertEqual(report["version"], 1)
        self.assertEqual(report["layout"], "row")
        self.assertEqual(report["gap"], 2)
        self.assertEqual(report["padding"], 3)
        self.assertEqual(report["align"], "end")
        self.assertEqual(
            report["background"],
            {"type": "linear", "from": "#000000", "to": "#FFFFFF", "angle": 90},
        )
        self.assertEqual(
            report["composition_sha256"],
            hashlib.sha256((self.tmp / "pair.json").read_bytes()).hexdigest(),
        )
        self.assertEqual(
            report["output_sha256"],
            hashlib.sha256((self.tmp / "pair.png").read_bytes()).hexdigest(),
        )
        first, second = report["images"]
        self.assertEqual(first["path"], "a.png")
        self.assertEqual(
            first["sha256"], hashlib.sha256((self.tmp / "a.png").read_bytes()).hexdigest()
        )
        self.assertEqual(first["size"], [4, 2])
        self.assertEqual(first["placed_at"], {"x": 3, "y": 5})
        self.assertEqual(second["path"], "b.png")
        self.assertEqual(second["size"], [2, 4])
        self.assertEqual(second["placed_at"], {"x": 9, "y": 3})
        self.assertEqual(report["native_size"], [14, 10])
        self.assertEqual(report["output_size"], [7, 5])
        self.assertEqual(report["export"], {"scale": 0.5})
        self.assertEqual(report["scale"], 0.5)

    def test_png_without_export_has_no_format_export_or_native_size(self) -> None:
        self.make("a.png", lambda p: _solid(p, 4, 2, RED))
        self.make("b.png", lambda p: _solid(p, 2, 4, BLUE))
        result = self.compose(self._basic())
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        report = _read_json_file(self.tmp / "pair.report.json")
        self.assertNotIn("format", report)
        self.assertNotIn("export", report)
        self.assertNotIn("native_size", report)
        self.assertEqual(report["scale"], 1)
        self.assertEqual(report["background"], "#FFFFFF")

    def _basic(self) -> dict:
        return {
            "version": 1,
            "layout": "row",
            "gap": 0,
            "padding": 0,
            "background": "#FFFFFF",
            "images": ["a.png", "b.png"],
        }


def _read_json_file(path: Path) -> dict:
    return json.loads(path.read_text())


if __name__ == "__main__":
    unittest.main()
