"""CLI subprocess tests for the two backdrop background forms.

background may name a blurred copy of the cropped, redacted pane
(``type: "blur"``) or an image asset (``type: "image"``). The blur form
reads only redacted pixels, covers the canvas, blurs and dims once; the
image form covers and centre-crops its admitted asset and composites on
white. This suite pins both against hand-built references built with the
same Pillow operations, covers the rejections, and keeps the retained
pre-change baseline byte-identical for recipes without the new fields.
"""

from __future__ import annotations

import json
import shutil
import unittest
from pathlib import Path

from PIL import Image, ImageChops, ImageFilter

from tests.test_cli_subprocess import REPO, _read_json, _run_cli
from tests.test_spotlight_cli import SpotlightFixture

BASELINE_DIR = REPO / "tests" / "data" / "slice7-baseline"
MAGENTA = (255, 0, 255)
GRAY = (128, 128, 128)


def _make_sources_png(path: Path, width: int = 20, height: int = 16) -> None:
    """An RGB source whose pixel (x, y) is a distinguishable gradient."""
    img = Image.new("RGB", (width, height))
    for y in range(height):
        for x in range(width):
            img.putpixel((x, y), (20 + 5 * x, 10 + 6 * y, 180))
    img.save(path, "PNG")


def _make_secret_png(path: Path, width: int = 24, height: int = 18) -> None:
    """A gray source whose centre holds a distinctive magenta block."""
    img = Image.new("RGB", (width, height), GRAY)
    for y in range(6, 12):
        for x in range(8, 16):
            img.putpixel((x, y), MAGENTA)
    img.save(path, "PNG")


def _make_rgba_asset(path: Path, width: int = 40, height: int = 20) -> None:
    """A half-transparent red asset, so white compositing shows."""
    Image.new("RGBA", (width, height), (255, 0, 0, 128)).save(path, "PNG")


class BackdropFixture(SpotlightFixture):
    def add_asset(self, name: str, factory) -> None:
        assets = self.project / "assets"
        assets.mkdir(exist_ok=True)
        factory(assets / name)


def _cover_and_crop(image: Image.Image, width: int, height: int) -> Image.Image:
    """The spec's cover arithmetic, by hand: scale, resize, centre crop."""
    scale = max(width / image.width, height / image.height)
    resized = image.resize(
        (round(image.width * scale), round(image.height * scale)), Image.Resampling.LANCZOS
    )
    left = (resized.width - width) // 2
    top = (resized.height - height) // 2
    return resized.crop((left, top, left + width, top + height))


class TestBackdropSchema(BackdropFixture):
    def test_blur_form_renders_and_report_mirrors_resolved_values(self) -> None:
        self.create(_make_sources_png)
        self.edit(
            padding=6,
            background={"type": "blur", "radius": 8, "dim": 0.25, "color": "#001133"},
        )
        result, output = self.render()
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        report = _read_json(output.with_suffix(".report.json"))
        self.assertEqual(
            report["background"],
            {"type": "blur", "radius": 8.0, "dim": 0.25, "color": "#001133"},
        )

    def test_blur_optional_fields_stay_absent_when_omitted(self) -> None:
        self.create(_make_sources_png)
        self.edit(padding=6, background={"type": "blur", "radius": 8})
        result, output = self.render()
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        report = _read_json(output.with_suffix(".report.json"))
        self.assertEqual(report["background"], {"type": "blur", "radius": 8.0})

    def test_image_form_report_adds_hash_and_native_size(self) -> None:
        self.create(_make_sources_png)
        self.add_asset("wall.png", _make_rgba_asset)
        self.edit(padding=4, background={"type": "image", "file": "wall.png"})
        result, output = self.render()
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        report = _read_json(output.with_suffix(".report.json"))
        entry = report["background"]
        self.assertEqual(entry["type"], "image")
        self.assertEqual(entry["file"], "wall.png")
        self.assertEqual(entry["native_size"], [40, 20])
        import hashlib

        self.assertEqual(
            entry["sha256"],
            hashlib.sha256((self.project / "assets" / "wall.png").read_bytes()).hexdigest(),
        )

    def test_blur_rejections(self) -> None:
        self.create(_make_sources_png)
        cases: list[tuple[object, str]] = [
            ({"type": "blur"}, "background.radius"),
            ({"type": "blur", "radius": 0.5}, "between 1 and 200"),
            ({"type": "blur", "radius": 201}, "between 1 and 200"),
            ({"type": "blur", "radius": True}, "background.radius must be a finite number"),
            ({"type": "blur", "radius": 8, "dim": -0.01}, "background.dim"),
            ({"type": "blur", "radius": 8, "dim": 1.01}, "background.dim"),
            ({"type": "blur", "radius": 8, "color": "blue"}, "background.color"),
            ({"type": "blur", "radius": 8, "extra": 1}, "background has unknown fields"),
            (
                {"type": "radial", "from": "#000000", "to": "#FFFFFF", "angle": 0},
                'background.type must be "linear", "blur" or "image"',
            ),
        ]
        for index, (background, word) in enumerate(cases):
            with self.subTest(index=index):
                self.edit(background=background)
                result, output = self.render(f"bad-{index}.png")
                self.assert_rejected(result, output, word)

    def test_image_rejections(self) -> None:
        self.create(_make_sources_png)
        self.add_asset("wall.png", _make_rgba_asset)
        cases: list[tuple[object, str]] = [
            ({"type": "image"}, "background.file"),
            (
                {"type": "image", "file": "../secret.png"},
                "background.file must be a bare file name",
            ),
            ({"type": "image", "file": "missing.png"}, "cannot be read from PROJECT/assets"),
            ({"type": "image", "file": "notes.txt"}, "cannot be read from PROJECT/assets"),
            ({"type": "image", "file": "wall.png", "extra": 1}, "background has unknown fields"),
        ]
        for index, (background, word) in enumerate(cases):
            with self.subTest(index=index):
                self.edit(background=background)
                result, output = self.render(f"bad-{index}.png")
                self.assert_rejected(result, output, word)
        # A text asset admitted as a file still rejects as an image.
        (self.project / "assets" / "notes.txt").write_text("not an image")
        self.edit(background={"type": "image", "file": "notes.txt"})
        result, output = self.render("text.png")
        self.assert_rejected(result, output, "cannot identify")

    def test_a_composition_rejects_a_backdrop_background(self) -> None:
        self.create(_make_sources_png)
        result, _ = self.render("piece.png")
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        for background in (
            {"type": "blur", "radius": 8},
            {"type": "image", "file": "wall.png"},
        ):
            with self.subTest(background=background):
                composition = self.tmp / "pair.json"
                composition.write_text(
                    json.dumps(
                        {
                            "version": 1,
                            "layout": "row",
                            "gap": 8,
                            "padding": 4,
                            "background": background,
                            "images": ["piece.png", "piece.png"],
                        }
                    )
                )
                result = _run_cli(
                    "compose", str(composition), str(self.tmp / "joined.png"), cwd=self.tmp
                )
                self.assertEqual(result.returncode, 2)
                self.assertIn("framecraft:", result.stderr)
                self.assertIn("background", result.stderr)
                self.assertNotIn("Traceback", result.stderr)


class TestBlurBackdropPixels(BackdropFixture):
    def test_blur_equals_the_hand_built_reference(self) -> None:
        self.create(_make_sources_png)
        self.edit(
            padding=6,
            background={"type": "blur", "radius": 5, "dim": 0.25, "color": "#001133"},
        )
        result, output = self.render()
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        # Hand-built reference with the same Pillow operations: the whole
        # 20x16 source cropped, resized with LANCZOS to cover the 32x28
        # canvas, centre-cropped, Gaussian-blurred, dimmed once.
        with Image.open(self.image) as source:
            crop = source.convert("RGBA").crop((0, 0, 20, 16))
        backdrop = _cover_and_crop(crop, 32, 28).filter(ImageFilter.GaussianBlur(5))
        alpha = int(0.25 * 255 + 0.5)
        backdrop.paste(
            Image.new("RGBA", (32, 28), (0, 17, 51, 255)), (0, 0), Image.new("L", (32, 28), alpha)
        )
        expected = backdrop.convert("RGBA")
        expected.alpha_composite(crop, (6, 6))
        with Image.open(output) as rendered:
            self.assertEqual(rendered.size, (32, 28))
            difference = ImageChops.difference(rendered.convert("RGB"), expected.convert("RGB"))
            self.assertIsNone(difference.getbbox())

    def test_dim_default_zero_and_dim_one_arithmetic(self) -> None:
        self.create(_make_sources_png)
        self.edit(padding=6, background={"type": "blur", "radius": 4})
        result, omitted = self.render("dim-omitted.png")
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        self.edit(background={"type": "blur", "radius": 4, "dim": 0})
        result, zero = self.render("dim-zero.png")
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        self.assertEqual(omitted.read_bytes(), zero.read_bytes())
        # dim 1 quantizes to a fully opaque overlay: the whole backdrop is
        # the dim colour, inside the pane the source still shows.
        self.edit(background={"type": "blur", "radius": 4, "dim": 1, "color": "#336699"})
        result, opaque = self.render("dim-one.png")
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        with Image.open(opaque) as img:
            self.assertEqual(img.getpixel((2, 2)), (51, 102, 153))
            self.assertEqual(img.getpixel((15, 15)), (20 + 5 * 9, 10 + 6 * 9, 180))

    def test_redacted_source_colour_never_reaches_the_backdrop(self) -> None:
        self.create(_make_secret_png)
        self.edit(
            padding=6,
            background={"type": "blur", "radius": 6, "dim": 0.2, "color": "#000000"},
            redactions=[
                {"x": 6, "y": 5, "width": 12, "height": 8, "mode": "fill", "color": "#1E1A16"}
            ],
        )
        result, output = self.render()
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        with Image.open(output) as img:
            # Every padding pixel comes from the blurred redacted crop; the
            # distinctive magenta never appears anywhere on the canvas.
            colours = {img.getpixel((x, y)) for x in range(img.width) for y in range(img.height)}
            for pixel in colours:
                for channel, _value in zip(pixel, MAGENTA, strict=True):
                    self.assertLess(channel, 250, f"magenta leaked into {pixel}")


class TestImageBackdropPixels(BackdropFixture):
    def test_image_covers_and_centre_crops_on_two_aspect_ratios(self) -> None:
        self.create(lambda p: _make_sources_png(p, 24, 24))
        self.add_asset("wall.png", _make_rgba_asset)
        # A wide canvas: the asset scales by the width ratio; a tall one:
        # by the height ratio. Both compare against the hand-built cover.
        for name, padding in (("wide", (40, 6)), ("tall", (30, 6))):
            with self.subTest(shape=name):
                top, side = padding
                self.edit(
                    padding={"top": top, "right": side, "bottom": side, "left": side},
                    background={"type": "image", "file": "wall.png"},
                )
                result, output = self.render(f"{name}.png")
                self.assertEqual(result.returncode, 0, msg=result.stderr)
                width = 24 + 2 * side
                height = 24 + top + side
                with Image.open(self.project / "assets" / "wall.png") as asset:
                    rgba = asset.convert("RGBA")
                cover = _cover_and_crop(rgba, width, height)
                expected = Image.new("RGBA", (width, height), (255, 255, 255, 255))
                expected.alpha_composite(cover)
                with Image.open(self.image) as source:
                    expected.alpha_composite(source.convert("RGBA"), (side, top))
                with Image.open(output) as rendered:
                    difference = ImageChops.difference(
                        rendered.convert("RGB"), expected.convert("RGB")
                    )
                    self.assertIsNone(difference.getbbox())

    def test_alpha_asset_composites_on_white(self) -> None:
        self.create(lambda p: _make_sources_png(p, 12, 12))
        self.add_asset("veil.png", _make_rgba_asset)
        self.edit(
            padding={"top": 4, "right": 4, "bottom": 4, "left": 4},
            background={"type": "image", "file": "veil.png"},
        )
        result, output = self.render()
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        # The 40x20 asset covers a 20x20 canvas at scale 1 with the right
        # half cropped away; red at alpha 128 over white is (255, 127, 127).
        with Image.open(output) as img:
            self.assertEqual(img.getpixel((2, 10)), (255, 127, 127))

    def test_changed_asset_bytes_reject_at_parse(self) -> None:
        self.create(_make_sources_png)
        self.add_asset("wall.png", _make_rgba_asset)
        self.edit(padding=4, background={"type": "image", "file": "wall.png"})
        result, _ = self.render("first.png")
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        # The digest was admitted at parse time; a changed asset on a later
        # render re-admits the new bytes, so the render succeeds with the
        # new pixels - but a broken asset rejects.
        (self.project / "assets" / "wall.png").write_bytes(b"not a png")
        result, output = self.render("second.png")
        self.assert_rejected(result, output, "cannot identify")


class TestPreChangeBaseline(BackdropFixture):
    def test_recipe_without_new_fields_matches_pre_change_baseline(self) -> None:
        # Recreate the retained baseline project exactly: source, recipe,
        # asset; the recipe predates window chrome styles, frame borders,
        # backdrops and the straight arrow template.
        self.image = self.tmp / "slice7-source.png"
        shutil.copyfile(BASELINE_DIR / "source.png", self.image)
        result = _run_cli(
            "create", str(self.image), str(self.project), "--brief", "baseline", cwd=self.tmp
        )
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        shutil.copyfile(BASELINE_DIR / "recipe.json", self.project / "recipe.json")
        assets = self.project / "assets"
        assets.mkdir(exist_ok=True)
        shutil.copyfile(BASELINE_DIR / "assets" / "badge.png", assets / "badge.png")
        result, output = self.render("baseline-fresh.png")
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        self.assertEqual(output.read_bytes(), (BASELINE_DIR / "baseline.png").read_bytes())
        self.assertEqual(
            output.with_suffix(".report.json").read_bytes(),
            (BASELINE_DIR / "baseline.report.json").read_bytes(),
        )
        result = _run_cli(
            "preview", str(self.project), str(self.tmp / "preview-fresh.png"), cwd=self.tmp
        )
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        self.assertEqual(
            (self.tmp / "preview-fresh.png").read_bytes(),
            (BASELINE_DIR / "preview.png").read_bytes(),
        )


if __name__ == "__main__":
    unittest.main()
