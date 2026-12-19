"""CLI subprocess tests for the optional image-overlay array.

An overlay names a bare asset file under PROJECT/assets, placed at an
authored corner with a painted width. The pixel oracles are literal: a
4x4 RGBA asset with known pixels pastes unchanged at native size, its own
alpha leaves the canvas exactly as it was, opacity scales that alpha
through the one documented quantization, and the paste clips to the canvas.
The admission oracle mirrors the source's: static PNG or JPEG only, EXIF
oriented, and no name may escape the assets directory.
"""

from __future__ import annotations

import hashlib
import json
import unittest

from PIL import Image

from tests.test_cli_subprocess import _read_json
from tests.test_spotlight_cli import SpotlightFixture

WHITE = (255, 255, 255)
RED = (255, 0, 0)
BLUE = (0, 0, 255)
GREEN = (0, 255, 0)


def _make_solid_png(path, width=40, height=30, color=WHITE):
    Image.new("RGB", (width, height), color).save(path, "PNG")


def _marker_asset(path) -> None:
    """4x4 RGBA: red at (0,0), blue at (1,1), alpha 0 elsewhere except a
    half-transparent green at (3,3)."""
    img = Image.new("RGBA", (4, 4), (0, 0, 0, 0))
    img.putpixel((0, 0), (*RED, 255))
    img.putpixel((1, 1), (*BLUE, 255))
    img.putpixel((3, 3), (*GREEN, 128))
    img.save(path, "PNG")


def _all_red_png(path, width: int = 8, height: int = 6) -> None:
    Image.new("RGBA", (width, height), (*RED, 255)).save(path, "PNG")


def _green_jpeg(path, width: int = 8, height: int = 6) -> None:
    Image.new("RGB", (width, height), (10, 200, 30)).save(path, "JPEG")


def _exif_oriented_jpeg(path) -> None:
    """A JPEG whose EXIF orientation 6 makes its oriented size 4x8."""
    img = Image.new("RGB", (4, 8), (50, 100, 150))
    img = img.transpose(Image.ROTATE_270)
    exif = img.getexif()
    exif[0x0112] = 6
    img.save(path, "JPEG", exif=exif.tobytes())


class ImageOverlayFixture(SpotlightFixture):
    def write_asset(self, name: str, factory) -> None:
        assets = self.project / "assets"
        assets.mkdir(exist_ok=True)
        factory(assets / name)

    def measure_json(self) -> dict:
        from tests.test_cli_subprocess import _run_cli

        result = _run_cli("measure", str(self.project), cwd=self.tmp)
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        return json.loads(result.stdout)


class TestImagePixels(ImageOverlayFixture):
    def test_native_size_rgba_asset_pastes_with_own_alpha(self) -> None:
        self.create(_make_solid_png)
        self.write_asset("logo.png", _marker_asset)
        self.edit(images=[{"file": "logo.png", "at": {"x": 2, "y": 2}, "width": 4}])
        result, output = self.render()
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        with Image.open(output) as img:
            self.assertEqual(img.getpixel((2, 2)), RED)
            self.assertEqual(img.getpixel((3, 3)), BLUE)
            # The fully transparent cells leave the canvas exactly as it was.
            self.assertEqual(img.getpixel((4, 4)), WHITE)
            self.assertEqual(img.getpixel((8, 8)), WHITE)
            # The half-transparent green blends over white at alpha 128.
            pixel = img.getpixel((5, 5))
            for channel, value in zip(pixel, (127, 255, 127), strict=True):
                self.assertAlmostEqual(channel, value, delta=1)

    def test_opacity_scales_the_assets_own_alpha(self) -> None:
        self.create(_make_solid_png)
        self.write_asset("logo.png", _marker_asset)
        self.edit(images=[{"file": "logo.png", "at": {"x": 2, "y": 2}, "width": 4, "opacity": 0.5}])
        result, output = self.render()
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        with Image.open(output) as img:
            # int(0.5 * 255 + 0.5) = 128: the opaque red blends at 128.
            pixel = img.getpixel((2, 2))
            for channel, value in zip(pixel, (255, 127, 127), strict=True):
                self.assertAlmostEqual(channel, value, delta=1)
            # The already-transparent cells stay untouched.
            self.assertEqual(img.getpixel((4, 4)), WHITE)

    def test_zero_opacity_paints_nothing(self) -> None:
        self.create(_make_solid_png)
        self.write_asset("logo.png", _marker_asset)
        self.edit(images=[{"file": "logo.png", "at": {"x": 2, "y": 2}, "width": 4, "opacity": 0}])
        result, output = self.render()
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        with Image.open(output) as img:
            self.assertEqual(img.getpixel((2, 2)), WHITE)

    def test_wider_paint_resizes_once_and_reports_painted_size(self) -> None:
        self.create(_make_solid_png)
        self.write_asset("logo.png", _all_red_png)  # 8x6 native
        self.edit(images=[{"file": "logo.png", "at": {"x": 2, "y": 2}, "width": 4}])
        result, output = self.render()
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        report = _read_json(output.with_suffix(".report.json"))
        self.assertEqual(report["images"][0]["native_size"], [8, 6])
        self.assertEqual(report["images"][0]["painted_size"], [4, 3])
        with Image.open(output) as img:
            # The painted 4x3 block is red; the row below it stays white.
            for probe in ((3, 2), (3, 4), (5, 3)):
                pixel = img.getpixel(probe)
                self.assertGreater(pixel[0], 240, msg=probe)
                self.assertLess(pixel[1], 15, msg=probe)
            self.assertEqual(img.getpixel((3, 5)), WHITE)
            self.assertEqual(img.getpixel((7, 3)), WHITE)

    def test_jpeg_asset_pastes_opaque(self) -> None:
        self.create(_make_solid_png)
        self.write_asset("shot.jpg", _green_jpeg)
        self.edit(images=[{"file": "shot.jpg", "at": {"x": 4, "y": 4}, "width": 8}])
        result, output = self.render()
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        with Image.open(output) as img:
            # A JPEG has no alpha channel, so opacity 1 paints it solid
            # (the codec's own lossiness allows a small delta).
            pixel = img.getpixel((7, 6))
            for channel, value in zip(pixel, (10, 200, 30), strict=True):
                self.assertAlmostEqual(channel, value, delta=12)
            self.assertEqual(img.getpixel((3, 4)), WHITE)

    def test_canvas_clipping_slices_the_painted_block(self) -> None:
        self.create(_make_solid_png)
        red_corner = Image.new("RGBA", (4, 4), (*RED, 255))
        red_corner.putpixel((2, 2), (*BLUE, 255))
        self.write_asset("logo.png", lambda path: red_corner.save(path, "PNG"))
        self.edit(images=[{"file": "logo.png", "at": {"x": -2, "y": -2}, "width": 4}])
        result, output = self.render()
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        with Image.open(output) as img:
            # Output (0, 0) shows the asset's (2, 2): the top-left 2x2 of
            # the block is clipped away by the canvas edge.
            self.assertEqual(img.getpixel((0, 0)), BLUE)
            self.assertEqual(img.getpixel((1, 1)), RED)

    def test_image_render_is_deterministic(self) -> None:
        self.create(_make_solid_png)
        self.write_asset("logo.png", _marker_asset)
        self.edit(
            images=[
                {"file": "logo.png", "at": {"x": 2, "y": 2}, "width": 4, "opacity": 0.9},
                {"file": "logo.png", "at": {"x": 30, "y": 20}, "width": 8},
            ]
        )
        result, first = self.render("one.png")
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        result, second = self.render("two.png")
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        self.assertEqual(first.read_bytes(), second.read_bytes())


class TestImageReport(ImageOverlayFixture):
    def test_report_mirrors_the_entry_and_adds_resolved_facts(self) -> None:
        self.create(_make_solid_png)
        self.write_asset("logo.png", _marker_asset)
        self.edit(images=[{"file": "logo.png", "at": {"x": 2, "y": 2}, "width": 4}])
        result, output = self.render()
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        entry = _read_json(output.with_suffix(".report.json"))["images"][0]
        self.assertEqual(
            entry,
            {
                "file": "logo.png",
                "at": {"x": 2, "y": 2},
                "width": 4,
                "sha256": hashlib.sha256(
                    (self.project / "assets" / "logo.png").read_bytes()
                ).hexdigest(),
                "native_size": [4, 4],
                "painted_size": [4, 4],
            },
        )

    def test_report_mirrors_opacity_only_when_given(self) -> None:
        self.create(_make_solid_png)
        self.write_asset("logo.png", _marker_asset)
        self.edit(images=[{"file": "logo.png", "at": {"x": 2, "y": 2}, "width": 4, "opacity": 1}])
        result, output = self.render()
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        entry = _read_json(output.with_suffix(".report.json"))["images"][0]
        self.assertIn("opacity", entry)
        self.assertEqual(entry["opacity"], 1)

    def test_exif_oriented_asset_reports_oriented_native_size(self) -> None:
        self.create(_make_solid_png)
        self.write_asset("portrait.jpg", _exif_oriented_jpeg)
        self.edit(images=[{"file": "portrait.jpg", "at": {"x": 2, "y": 2}, "width": 4}])
        result, output = self.render()
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        entry = _read_json(output.with_suffix(".report.json"))["images"][0]
        self.assertEqual(entry["native_size"], [4, 8])
        self.assertEqual(entry["painted_size"], [4, 8])

    def test_measure_reports_image_bounds_and_overlaps(self) -> None:
        self.create(_make_solid_png)
        self.write_asset("logo.png", _marker_asset)
        self.edit(
            images=[{"file": "logo.png", "at": {"x": 2, "y": 4}, "width": 4}],
            texts=[
                {
                    "text": "hi",
                    "at": {"x": 3, "y": 3},
                    "font": "sans",
                    "size": 12,
                    "weight": 400,
                    "color": "#111111",
                }
            ],
        )
        facts = self.measure_json()
        self.assertEqual(
            facts["images"],
            [
                {
                    "index": 0,
                    "bounds": {"x": 2, "y": 4, "width": 4, "height": 4},
                    "inside_canvas": True,
                    "overlaps_pane": True,
                }
            ],
        )
        self.assertIn({"a": "texts[0]", "b": "images[0]"}, facts["overlaps"])


class TestImageSchema(ImageOverlayFixture):
    def test_images_reject_with_specific_diagnostics(self) -> None:
        self.create(_make_solid_png)
        self.write_asset("logo.png", _marker_asset)
        good = {"file": "logo.png", "at": {"x": 2, "y": 2}, "width": 4}
        cases: list[tuple[object, str]] = [
            (None, "images must be a nonempty array"),
            ([], "images must be a nonempty array"),
            ("x", "images must be a nonempty array"),
            (5, "images must be a nonempty array"),
            ([None], "images[0] must be a JSON object"),
            ([{}], "images[0].file must be a bare file name"),
            ([{**good, "file": 5}], "images[0].file must be a bare file name"),
            ([{**good, "file": "../escape.png"}], "images[0].file must be a bare file name"),
            ([{**good, "file": "sub/logo.png"}], "images[0].file must be a bare file name"),
            ([{**good, "file": ".hidden.png"}], "images[0].file must be a bare file name"),
            ([{**good, "file": "logo.png "}], "images[0].file must be a bare file name"),
            (
                [{**good, "file": "a" * 81 + ".png"}],
                "images[0].file must be a bare file name",
            ),
            ([{**good, "file": "missing.png"}], "cannot be read from PROJECT/assets"),
            ([{**good, "at": {"x": 1.5, "y": 2}}], "images[0].at.x must be an integer"),
            ([{**good, "at": {"x": True, "y": 2}}], "images[0].at.x must be an integer"),
            ([{**good, "at": {"x": 2}}], "images[0].at.y must be an integer"),
            ([{**good, "width": 0}], "images[0].width must be an integer from 1 through 20000"),
            ([{**good, "width": 20001}], "images[0].width must be an integer from 1 through 20000"),
            ([{**good, "width": 4.5}], "images[0].width must be an integer from 1 through 20000"),
            ([{**good, "opacity": 1.5}], "between 0 and 1"),
            ([{**good, "opacity": -0.1}], "between 0 and 1"),
            ([{**good, "opacity": True}], "images[0].opacity must be a finite number"),
            ([{**good, "extra": 1}], "images[0] has unknown fields"),
            ([{**good, "at": {"x": 40, "y": 2}}], "images[0] must overlap the canvas"),
            ([{**good, "at": {"x": 2, "y": 30}}], "images[0] must overlap the canvas"),
        ]
        for index, (images, word) in enumerate(cases):
            with self.subTest(index=index):
                self.edit(images=images)
                result, output = self.render(f"bad-{index}.png")
                self.assert_rejected(result, output, word)

    def test_assets_directory_missing_rejects(self) -> None:
        self.create(_make_solid_png)
        self.edit(images=[{"file": "logo.png", "at": {"x": 2, "y": 2}, "width": 4}])
        result, output = self.render()
        self.assert_rejected(result, output, "cannot be read from PROJECT/assets")

    def test_unsupported_and_animated_assets_reject(self) -> None:
        self.create(_make_solid_png)
        self.write_asset("fake.png", lambda path: path.write_bytes(b"not an image"))
        self.edit(images=[{"file": "fake.png", "at": {"x": 2, "y": 2}, "width": 4}])
        result, output = self.render("fake.png")
        self.assert_rejected(result, output, "cannot identify images[0] as a PNG or JPEG image")
        self.write_asset("anim.png", self._animated_png)
        self.edit(images=[{"file": "anim.png", "at": {"x": 2, "y": 2}, "width": 4}])
        result, output = self.render("anim.png")
        self.assert_rejected(result, output, "multiple frames")

    @staticmethod
    def _animated_png(path) -> None:
        a = Image.new("RGBA", (4, 4), (255, 0, 0, 255))
        b = Image.new("RGBA", (4, 4), (0, 0, 255, 255))
        a.save(path, "PNG", save_all=True, append_images=[b])

    def test_symlink_escaping_assets_rejects(self) -> None:
        self.create(_make_solid_png)
        outside = self.tmp / "outside.png"
        _marker_asset(outside)
        assets = self.project / "assets"
        assets.mkdir(exist_ok=True)
        try:
            (assets / "escape.png").symlink_to(outside)
        except OSError:
            self.skipTest("symlinks not supported here")
        self.edit(images=[{"file": "escape.png", "at": {"x": 2, "y": 2}, "width": 4}])
        result, output = self.render()
        self.assert_rejected(result, output, "must resolve inside PROJECT/assets")

    def test_symlink_staying_inside_assets_is_admitted(self) -> None:
        self.create(_make_solid_png)
        self.write_asset("logo.png", _marker_asset)
        assets = self.project / "assets"
        try:
            (assets / "alias.png").symlink_to(assets / "logo.png")
        except OSError:
            self.skipTest("symlinks not supported here")
        self.edit(images=[{"file": "alias.png", "at": {"x": 2, "y": 2}, "width": 4}])
        result, output = self.render()
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        with Image.open(output) as img:
            self.assertEqual(img.getpixel((2, 2)), RED)

    def test_images_parsed_without_a_project_directory_reject(self) -> None:
        from framecraft.schema import RecipeError, parse_recipe_bytes

        self.create(_make_solid_png)
        self.write_asset("logo.png", _marker_asset)
        recipe = _read_json(self.project / "recipe.json")
        recipe["images"] = [{"file": "logo.png", "at": {"x": 2, "y": 2}, "width": 4}]
        with self.assertRaises(RecipeError) as raised:
            parse_recipe_bytes((json.dumps(recipe) + "\n").encode())
        self.assertIn("unknown fields", str(raised.exception))
        self.assertIn("images", str(raised.exception))


if __name__ == "__main__":
    unittest.main()
