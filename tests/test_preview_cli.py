"""CLI subprocess tests for the gridded preview working aid.

Preview writes one downscaled PNG with a labelled source-pixel grid on top.
The oracles are literal: hand-computed sizes, scales and automatic grid
steps for three widths; grid-line and label pixels checked at computed
positions (the 50 percent blend recomputed through Pillow's own alpha
compositing); redacted pixels in --source mode; and the overwrite, suffix,
flag-range and protected-path refusals. A preview never writes a report.
"""

from __future__ import annotations

import json
import unittest

from PIL import Image

from tests.test_cli_subprocess import _run_cli
from tests.test_spotlight_cli import SpotlightFixture

GRID = (255, 43, 214)
PLATE = (30, 26, 22)
MAGENTA = (255, 0, 255)


def _make_solid_png(path, width=40, height=30, color=(120, 140, 160)):
    Image.new("RGB", (width, height), color).save(path, "PNG")


def _make_marker_png(path, width=40, height=30):
    """Solid gray source with a magenta block at (4, 4) to (10, 10)."""
    image = Image.new("RGB", (width, height), (100, 100, 100))
    for y in range(4, 10):
        for x in range(4, 10):
            image.putpixel((x, y), MAGENTA)
    image.save(path, "PNG")


def _blend(background: tuple[int, int, int]) -> tuple[int, int, int]:
    """The documented 50 percent grid blend, recomputed through Pillow."""
    with Image.new("RGBA", (1, 1), (*background, 255)) as base:
        with Image.new("RGBA", (1, 1), (*GRID, int(0.5 * 255 + 0.5))) as line:
            base.alpha_composite(line)
            return base.getpixel((0, 0))[:3]


class PreviewFixture(SpotlightFixture):
    def preview(self, *args: str, output: str = "preview.png"):
        return _run_cli("preview", str(self.project), str(self.tmp / output), *args, cwd=self.tmp)

    def preview_json(self, *args: str, output: str = "preview.png") -> dict:
        result = self.preview(*args, output=output)
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        self.assertEqual(result.stderr, "")
        return json.loads(result.stdout)

    def project_state(self) -> dict:
        return {
            entry.name: (entry.read_bytes() if entry.is_file() else b"<dir>")
            for entry in sorted(self.project.iterdir())
        }


class TestPreviewGeometry(PreviewFixture):
    def test_composition_size_scale_and_automatic_step_for_three_widths(self) -> None:
        cases = [
            # (source width, height, max_width) -> (size, scale, step)
            ((160, 100, 200), ([160, 100], 1.0, 100)),  # 80/1.0 = 80 -> 100
            ((400, 260, 200), ([200, 130], 0.5, 200)),  # 80/0.5 = 160 -> 200
            ((1000, 500, 200), ([200, 100], 0.2, 500)),  # 80/0.2 = 400 -> 500
        ]
        for index, ((width, height, max_width), (size, scale, step)) in enumerate(cases):
            with self.subTest(index=index):
                self.setUp()
                self.create(lambda p, w=width, h=height: _make_solid_png(p, width=w, height=h))
                self.edit(background="#FFFFFF")
                facts = self.preview_json("--max-width", str(max_width))
                self.assertEqual(facts["mode"], "composition")
                self.assertEqual(facts["size"], size)
                self.assertEqual(facts["scale"], scale)
                self.assertEqual(facts["grid_step"], step)
                self.assertEqual(facts["shown"], {"x": 0, "y": 0, "width": width, "height": height})
                self.assertEqual(facts["output"], str(self.tmp / "preview.png"))
                with Image.open(self.tmp / "preview.png") as image:
                    self.assertEqual(image.size, tuple(size))
                    self.assertEqual(image.mode, "RGB")

    def test_never_upscales_beyond_max_width(self) -> None:
        self.create(_make_solid_png)
        facts = self.preview_json("--max-width", "8000")
        self.assertEqual(facts["size"], [40, 30])
        self.assertEqual(facts["scale"], 1.0)

    def test_shown_covers_padding_and_negative_coordinates(self) -> None:
        self.create(_make_solid_png)
        self.edit(
            crop={"x": 2, "y": 3, "width": 20, "height": 10},
            padding={"top": 2, "right": 4, "bottom": 6, "left": 8},
        )
        facts = self.preview_json("--max-width", "200")
        self.assertEqual(facts["shown"], {"x": -6, "y": 1, "width": 32, "height": 18})

    def test_source_mode_shows_the_whole_source(self) -> None:
        self.create(_make_solid_png)
        self.edit(
            crop={"x": 2, "y": 3, "width": 20, "height": 10},
            padding={"top": 2, "right": 4, "bottom": 6, "left": 8},
        )
        facts = self.preview_json("--source")
        self.assertEqual(facts["mode"], "source")
        self.assertEqual(facts["shown"], {"x": 0, "y": 0, "width": 40, "height": 30})
        with Image.open(self.tmp / "preview.png") as image:
            self.assertEqual(image.size, (40, 30))


class TestPreviewGridPixels(PreviewFixture):
    def _gridded(self, **recipe_extra) -> tuple[dict, Image.Image]:
        self.create(lambda p: _make_solid_png(p, width=120, height=70, color=(120, 140, 160)))
        # Canvas: crop (10, 6, 100, 50) with 10 padding everywhere, so the
        # shown rectangle is (0, -4, 120, 70): source x maps 1:1, source y
        # maps to canvas row y + 4.
        self.edit(
            crop={"x": 10, "y": 6, "width": 100, "height": 50},
            padding=10,
            background="#FFFFFF",
            **recipe_extra,
        )
        facts = self.preview_json("--max-width", "200", "--grid", "40")
        return facts, Image.open(self.tmp / "preview.png")

    def test_grid_lines_at_computed_positions(self) -> None:
        _facts, image = self._gridded()
        try:
            # Vertical lines at source x 0, 40, 80 -> columns 0, 40, 80.
            # Horizontal lines at source y 0, 40 -> rows 4, 44.
            # The origin lines are opaque; every other line is the 50
            # percent blend over what lies beneath.
            self.assertEqual(image.getpixel((0, 20)), GRID)
            self.assertEqual(image.getpixel((30, 4)), GRID)
            # x=40 and x=80 sit over the pane's (120, 140, 160) source
            # pixels; y=44 crosses the pane rows too.
            self.assertEqual(image.getpixel((40, 30)), _blend((120, 140, 160)))
            self.assertEqual(image.getpixel((80, 50)), _blend((120, 140, 160)))
            self.assertEqual(image.getpixel((60, 44)), _blend((120, 140, 160)))
            # Row 44 left of the pane: the 50 percent blend over the white
            # padding. (Column 0 and row 4 carry the opaque origin lines and
            # are covered by the dedicated test below.)
            self.assertEqual(image.getpixel((5, 44)), _blend((255, 255, 255)))
        finally:
            image.close()

    def test_origin_lines_are_opaque(self) -> None:
        _facts, image = self._gridded()
        try:
            for y in (0, 10, 60):
                self.assertEqual(image.getpixel((0, y)), GRID)
            for x in (0, 30, 110):
                self.assertEqual(image.getpixel((x, 4)), GRID)
        finally:
            image.close()

    def test_labels_on_plates_at_the_documented_offsets(self) -> None:
        _facts, image = self._gridded()
        try:
            # Vertical line x=40's label plate starts at (42, 2); horizontal
            # line y=40's at (2, 46). The plates carry white mono digits.
            self.assertEqual(image.getpixel((42, 2)), PLATE)
            self.assertEqual(image.getpixel((2, 46)), PLATE)
            plate_columns = [x for x in range(image.width) if image.getpixel((x, 8)) == PLATE]
            self.assertTrue(plate_columns)
            digit_white = any(
                image.getpixel((x, y)) == (255, 255, 255)
                for x in range(min(plate_columns) + 2, max(plate_columns) - 1)
                for y in range(4, 16)
            )
            self.assertTrue(digit_white)
        finally:
            image.close()

    def test_labels_that_run_past_the_image_edge_are_skipped(self) -> None:
        self.create(lambda p: _make_solid_png(p, width=201, height=40))
        self.edit(background="#FFFFFF")
        facts = self.preview_json("--max-width", "200", "--grid", "100")
        self.assertEqual(facts["grid_step"], 100)
        with Image.open(self.tmp / "preview.png") as image:
            # The line at source x=200 paints at column 200, but its label
            # plate would start at 202, past the 201-pixel image, so no
            # plate pixel exists right of the line.
            self.assertEqual(image.size, (200, 40))
            self.assertEqual(image.getpixel((199, 6)), _blend((120, 140, 160)))
            plates = [
                (x, y)
                for y in range(image.height)
                for x in range(image.width)
                if image.getpixel((x, y)) == PLATE
            ]
            self.assertTrue(plates)
            self.assertTrue(all(x <= 200 - 2 for x, _ in plates))


class TestPreviewSourceMode(PreviewFixture):
    def test_source_mode_shows_redacted_pixels_never_the_original(self) -> None:
        self.create(_make_marker_png)
        self.edit(
            crop={"x": 0, "y": 0, "width": 10, "height": 10},
            redactions=[
                {"x": 4, "y": 4, "width": 6, "height": 6, "mode": "fill", "color": "#1E1A16"}
            ],
        )
        self.preview_json("--source", "--grid", "10")
        with Image.open(self.tmp / "preview.png") as image:
            pixels = {
                image.getpixel((x, y)) for x in range(image.width) for y in range(image.height)
            }
        self.assertNotIn(MAGENTA, pixels)
        self.assertIn((30, 26, 22), pixels)

    def test_composition_mode_applies_redactions_too(self) -> None:
        self.create(_make_marker_png)
        self.edit(
            redactions=[
                {"x": 4, "y": 4, "width": 6, "height": 6, "mode": "fill", "color": "#1E1A16"}
            ],
        )
        self.preview_json("--grid", "20")
        with Image.open(self.tmp / "preview.png") as image:
            pixels = {
                image.getpixel((x, y)) for x in range(image.width) for y in range(image.height)
            }
        self.assertNotIn(MAGENTA, pixels)


class TestPreviewFileRules(PreviewFixture):
    def test_refuses_overwrite_without_force_and_never_writes_a_report(self) -> None:
        self.create(_make_solid_png)
        first = self.preview()
        self.assertEqual(first.returncode, 0, msg=first.stderr)
        before = (self.tmp / "preview.png").read_bytes()
        second = self.preview()
        self.assertEqual(second.returncode, 2, msg=second.stderr)
        self.assertIn("already exists", second.stderr)
        self.assertIn("--force", second.stderr)
        self.assertEqual((self.tmp / "preview.png").read_bytes(), before)
        self.assertFalse((self.tmp / "preview.report.json").exists())
        forced = self.preview("--force")
        self.assertEqual(forced.returncode, 0, msg=forced.stderr)
        self.assertEqual((self.tmp / "preview.png").read_bytes(), before)
        self.assertFalse((self.tmp / "preview.report.json").exists())

    def test_output_suffix_must_be_png(self) -> None:
        self.create(_make_solid_png)
        result = self.preview(output="preview.jpg")
        self.assertEqual(result.returncode, 2)
        self.assertIn("must end in .png", result.stderr)
        self.assertFalse((self.tmp / "preview.jpg").exists())

    def test_flag_ranges_reject(self) -> None:
        self.create(_make_solid_png)
        cases = [
            (("--max-width", "199"), "--max-width"),
            (("--max-width", "8001"), "--max-width"),
            (("--grid", "0"), "--grid"),
            (("--grid", "100001"), "--grid"),
        ]
        for index, (args, word) in enumerate(cases):
            with self.subTest(index=index):
                result = self.preview(*args, output=f"bad-{index}.png")
                self.assertEqual(result.returncode, 2, msg=result.stderr)
                self.assertIn("framecraft:", result.stderr)
                self.assertIn(word, result.stderr)
                self.assertIn("must be an integer from", result.stderr)
                self.assertNotIn("Traceback", result.stderr)
                self.assertFalse((self.tmp / f"bad-{index}.png").exists())

    def test_refuses_the_project_source_and_recipe_paths(self) -> None:
        self.create(_make_solid_png)
        # A direct path to a project artifact has no .png suffix, so the
        # suffix rule refuses it; an alias that does end in .png is refused
        # by the protected-path rule exactly as a forced render refuses it.
        direct = _run_cli(
            "preview", str(self.project), str(self.project / "source"), "--force", cwd=self.tmp
        )
        self.assertEqual(direct.returncode, 2)
        self.assertIn("must end in .png", direct.stderr)
        alias = self.tmp / "alias.png"
        try:
            alias.symlink_to(self.project / "source")
        except OSError:
            self.skipTest("symlinks not supported here")
        aliased = _run_cli("preview", str(self.project), str(alias), "--force", cwd=self.tmp)
        self.assertEqual(aliased.returncode, 2)
        self.assertIn("cannot replace the project's source file", aliased.stderr)
        self.assertEqual(
            (self.project / "source").read_bytes(),
            (self.tmp / "source.png").read_bytes(),
        )

    def test_project_stays_byte_identical(self) -> None:
        self.create(_make_solid_png)
        self.edit(padding=4)
        before = self.project_state()
        self.preview_json()
        self.preview_json("--source", output="src.png")
        self.assertEqual(self.project_state(), before)


class TestPreviewFailuresMatchRender(PreviewFixture):
    def test_bad_recipe_rejects_without_an_output(self) -> None:
        self.create(_make_solid_png)
        (self.project / "recipe.json").write_text("{not json")
        result = self.preview()
        self.assertEqual(result.returncode, 2)
        self.assertEqual(result.stdout, "")
        self.assertIn("framecraft:", result.stderr)
        self.assertNotIn("Traceback", result.stderr)
        self.assertFalse((self.tmp / "preview.png").exists())

    def test_tampered_source_rejects(self) -> None:
        self.create(_make_solid_png)
        (self.project / "source").write_bytes(b"tampered")
        for mode in ([], ["--source"]):
            with self.subTest(mode=mode or "composition"):
                result = self.preview(*mode, output=f"p-{'src' if mode else 'comp'}.png")
                self.assertEqual(result.returncode, 2)
                self.assertIn("integrity", result.stderr.lower())

    def test_missing_project_rejects(self) -> None:
        result = _run_cli(
            "preview", str(self.tmp / "no-such-project"), str(self.tmp / "x.png"), cwd=self.tmp
        )
        self.assertEqual(result.returncode, 2)
        self.assertIn("framecraft:", result.stderr)
        self.assertNotIn("Traceback", result.stderr)


if __name__ == "__main__":
    unittest.main()
