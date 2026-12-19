"""CLI subprocess tests for the optional top-level paint order.

The five overlay layers - shapes, images, arrows, badges, texts - default
to that order, first at the bottom. An explicit ``order`` repaints the
same layers in the named sequence, so permuting two layers flips which
one wins wherever they overlap. The linked arrow's placement is resolved
before painting and never depends on the order.
"""

from __future__ import annotations

import json
import shutil
import unittest

from PIL import Image

from tests.test_cli_subprocess import REPO, _read_json
from tests.test_spotlight_cli import SpotlightFixture

BASELINE_DIR = REPO / "tests" / "data" / "slice4-baseline"
WHITE = (255, 255, 255)
RED = (255, 0, 0)
BLUE = (0, 0, 255)


def _make_solid_png(path, width=40, height=30, color=WHITE):
    Image.new("RGB", (width, height), color).save(path, "PNG")


def _blue_asset(path) -> None:
    Image.new("RGBA", (4, 4), (*BLUE, 255)).save(path, "PNG")


def _shape_and_image() -> dict:
    """A red shape and a blue image tile overlapping at (7, 5)."""
    return {
        "shapes": [
            {
                "type": "rect",
                "x": 2,
                "y": 2,
                "width": 12,
                "height": 8,
                "fill": {"color": "#FF0000", "opacity": 1},
            }
        ],
        "images": [{"file": "tile.png", "at": {"x": 6, "y": 4}, "width": 4}],
    }


def _shape_and_badge() -> dict:
    """A red shape and a green badge disc overlapping at (8, 6)."""
    return {
        "shapes": [
            {
                "type": "rect",
                "x": 2,
                "y": 2,
                "width": 12,
                "height": 8,
                "fill": {"color": "#FF0000", "opacity": 1},
            }
        ],
        "badges": [
            {
                "text": "1",
                "at": {"x": 8, "y": 6},
                "diameter": 12,
                "color": "#00FF00",
                "text_color": "#FFFFFF",
                "font": "sans",
                "weight": 700,
            }
        ],
    }


class OrderFixture(SpotlightFixture):
    def setUp(self) -> None:
        super().setUp()
        self.create(_make_solid_png)
        self.write_asset("tile.png", _blue_asset)

    def write_asset(self, name: str, factory) -> None:
        assets = self.project / "assets"
        assets.mkdir(exist_ok=True)
        factory(assets / name)


class TestOrderPainting(OrderFixture):
    def test_default_order_paints_the_image_above_the_shape(self) -> None:
        self.edit(**_shape_and_image())
        result, output = self.render()
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        with Image.open(output) as img:
            # The image (blue) and the shape (red) overlap at (7, 5);
            # the default paints images after shapes, so blue wins there
            # while the shape still shows clear of the image.
            self.assertEqual(img.getpixel((7, 5)), BLUE)
            self.assertEqual(img.getpixel((4, 5)), RED)

    def test_permuted_order_flips_the_winner_at_the_overlap(self) -> None:
        self.edit(order=["images", "shapes", "arrows", "badges", "texts"], **_shape_and_image())
        result, output = self.render()
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        with Image.open(output) as img:
            # Shapes now paint above images: red wins at the shared pixel.
            self.assertEqual(img.getpixel((7, 5)), RED)

    def test_badges_move_below_the_shape(self) -> None:
        self.edit(**_shape_and_badge())
        result, output = self.render("default.png")
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        with Image.open(output) as img:
            # By default the badge paints above the shape: green at its centre.
            pixel = img.getpixel((8, 6))
            self.assertGreater(pixel[1], 200)
        # Naming badges first puts them at the bottom: the red shape's fill
        # then covers the disc's centre.
        self.edit(order=["badges", "shapes", "images", "arrows", "texts"], **_shape_and_badge())
        result, output = self.render("badges-under.png")
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        with Image.open(output) as img:
            self.assertEqual(img.getpixel((8, 6)), RED)

    def test_explicit_default_order_matches_the_absent_order_bytes(self) -> None:
        self.edit(**_shape_and_image())
        result, absent = self.render("absent.png")
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        self.edit(order=["shapes", "images", "arrows", "badges", "texts"], **_shape_and_image())
        result, explicit = self.render("explicit.png")
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        self.assertEqual(absent.read_bytes(), explicit.read_bytes())

    def test_linked_arrow_resolution_is_independent_of_the_order(self) -> None:
        self.edit(
            padding={"top": 0, "right": 0, "bottom": 0, "left": 14},
            texts=[
                {
                    "text": "note",
                    "at": {"x": -12, "y": 4},
                    "font": "sans",
                    "size": 8,
                    "weight": 400,
                    "color": "#111111",
                }
            ],
            arrows=[
                {
                    "note": {"texts": [0]},
                    "target": {"x": 20, "y": 10, "width": 8, "height": 6},
                    "gap": 1,
                    "style": {
                        "template": "tapered-v1",
                        "color": "#E5484D",
                        "shaft_width": 2,
                        "head_size": 4,
                        "bend": 0,
                        "rounding": 0.5,
                        "border_width": 0,
                        "glow_sigma": 0,
                    },
                }
            ],
        )
        result, default = self.render("default.png")
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        self.edit(order=["arrows", "shapes", "images", "badges", "texts"])
        result, arrows_first = self.render("arrows-first.png")
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        first = _read_json(default.with_suffix(".report.json"))["arrows"][0]["resolved"]
        second = _read_json(arrows_first.with_suffix(".report.json"))["arrows"][0]["resolved"]
        self.assertEqual(first, second)
        self.assertEqual(first["layer"], "canvas")


class TestOrderSchema(OrderFixture):
    def test_report_mirrors_order_only_when_given(self) -> None:
        self.edit(**_shape_and_image())
        result, output = self.render()
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        self.assertNotIn("order", _read_json(output.with_suffix(".report.json")))
        self.edit(order=["texts", "badges", "arrows", "images", "shapes"], **_shape_and_image())
        result, output = self.render("reordered.png")
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        report = _read_json(output.with_suffix(".report.json"))
        self.assertEqual(report["order"], ["texts", "badges", "arrows", "images", "shapes"])

    def test_invalid_orders_reject(self) -> None:
        layers = _shape_and_image()
        cases: list[tuple[object, str]] = [
            ("shapes", "order must be an array of layer names"),
            (5, "order must be an array of layer names"),
            ({"a": 1}, "order must be an array of layer names"),
            ([], "exactly once"),
            (["shapes"], "exactly once"),
            (["shapes", "images", "arrows", "badges"], "exactly once"),
            (["shapes", "shapes", "images", "arrows", "badges", "texts"], "exactly once"),
            (["shapes", "images", "arrows", "badges", "texts", "texts"], "exactly once"),
            (["shapes", "images", "arrows", "badges", "overlay"], "order[4] must be one of"),
            ([5, "images", "arrows", "badges", "texts"], "order[0] must be one of"),
            ([None, "images", "arrows", "badges", "texts"], "order[0] must be one of"),
        ]
        for index, (order, word) in enumerate(cases):
            with self.subTest(index=index):
                self.edit(order=order, **layers)
                result, output = self.render(f"bad-{index}.png")
                self.assert_rejected(result, output, word)


class TestStyleFreeBaseline(SpotlightFixture):
    """A recipe using none of the new fields stays byte-identical.

    The retained pair was rendered by the pre-change tree (slices 1 to 3
    merged) from this exact recipe and source fixture, so any drift the
    slice-4 change introduces in an old-field render shows here first.
    """

    def test_rich_recipe_without_new_fields_matches_the_pre_change_baseline(self) -> None:
        image = self.tmp / "source.png"
        shutil.copyfile(BASELINE_DIR / "source.png", image)
        created = self._run_create(image)
        self.assertEqual(created.returncode, 0, msg=created.stderr)
        (self.project / "recipe.json").write_bytes((BASELINE_DIR / "recipe.json").read_bytes())
        result, output = self.render("baseline-fresh.png")
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        self.assertEqual(output.read_bytes(), (BASELINE_DIR / "baseline.png").read_bytes())
        self.assertEqual(
            output.with_suffix(".report.json").read_bytes(),
            (BASELINE_DIR / "baseline.report.json").read_bytes(),
        )
        recipe = _read_json(self.project / "recipe.json")
        for new_field in ("images", "order"):
            self.assertNotIn(new_field, recipe)
            self.assertNotIn('"blend"', json.dumps(recipe))

    def _run_create(self, image):
        from tests.test_cli_subprocess import _run_cli

        return _run_cli(
            "create", str(image), str(self.project), "--brief", "baseline", cwd=self.tmp
        )


if __name__ == "__main__":
    unittest.main()
