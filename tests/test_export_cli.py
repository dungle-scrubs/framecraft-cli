"""CLI subprocess tests for the optional export controls and output formats.

The export object scales the finished canvas down, or caps its width, and
the output path's suffix picks the file format. The oracles here are
literal: the final pixel size, the report's scale and native size, the
format the written file decodes as, and the rejection messages.
"""

from __future__ import annotations

import shutil
import unittest

from PIL import Image

from tests.test_cli_subprocess import REPO, _read_json, _run_cli
from tests.test_spotlight_cli import SpotlightFixture

BASELINE_DIR = REPO / "tests" / "data" / "slice1-baseline"


def _make_solid_png(path, width=41, height=31, color=(240, 240, 240)):
    Image.new("RGB", (width, height), color).save(path, "PNG")


class ExportFixture(SpotlightFixture):
    pass


class TestExportSchema(ExportFixture):
    def test_a_recipe_without_the_new_fields_matches_the_retained_baseline(self) -> None:
        image = self.tmp / "source.png"
        shutil.copyfile(BASELINE_DIR / "source.png", image)
        created = _run_cli(
            "create", str(image), str(self.project), "--brief", "baseline", cwd=self.tmp
        )
        self.assertEqual(created.returncode, 0, msg=created.stderr)
        (self.project / "recipe.json").write_bytes((BASELINE_DIR / "recipe.json").read_bytes())
        result, output = self.render("baseline-fresh.png")
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        self.assertEqual(output.read_bytes(), (BASELINE_DIR / "baseline.png").read_bytes())
        self.assertEqual(
            output.with_suffix(".report.json").read_bytes(),
            (BASELINE_DIR / "baseline.report.json").read_bytes(),
        )

    def test_export_scale_reports_the_final_size(self) -> None:
        self.create(_make_solid_png)
        self.edit(export={"scale": 0.5})
        result, output = self.render()
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        with Image.open(output) as image:
            # 41 * 0.5 = 20.5 rounds to 20 and 31 * 0.5 = 15.5 rounds to 16.
            self.assertEqual(image.size, (20, 16))
        report = _read_json(output.with_suffix(".report.json"))
        self.assertEqual(report["export"], {"scale": 0.5})
        self.assertEqual(report["native_size"], [41, 31])
        self.assertEqual(report["output_size"], [20, 16])
        self.assertEqual(report["scale"], 20 / 41)
        self.assertEqual(report["format"], "PNG")

    def test_export_max_width_caps_the_width(self) -> None:
        self.create(_make_solid_png)
        self.edit(export={"max_width": 20})
        result, output = self.render()
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        with Image.open(output) as image:
            # 31 * 20 / 41 = 15.12 rounds to 15.
            self.assertEqual(image.size, (20, 15))
        report = _read_json(output.with_suffix(".report.json"))
        self.assertEqual(report["export"], {"max_width": 20})
        self.assertEqual(report["native_size"], [41, 31])
        self.assertEqual(report["scale"], 20 / 41)

    def test_export_max_width_never_upscales(self) -> None:
        self.create(_make_solid_png)
        self.edit(export={"max_width": 100})
        result, output = self.render()
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        with Image.open(output) as image:
            self.assertEqual(image.size, (41, 31))
        report = _read_json(output.with_suffix(".report.json"))
        self.assertEqual(report["output_size"], [41, 31])
        self.assertEqual(report["scale"], 1)

    def test_export_scale_of_one_keeps_the_native_size(self) -> None:
        self.create(_make_solid_png)
        self.edit(export={"scale": 1})
        result, output = self.render()
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        with Image.open(output) as image:
            self.assertEqual(image.size, (41, 31))
        report = _read_json(output.with_suffix(".report.json"))
        self.assertEqual(report["scale"], 1)
        self.assertEqual(report["native_size"], [41, 31])

    def test_absent_export_report_has_no_export_keys(self) -> None:
        self.create(_make_solid_png)
        result, output = self.render()
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        report = _read_json(output.with_suffix(".report.json"))
        self.assertNotIn("export", report)
        self.assertNotIn("native_size", report)
        self.assertNotIn("format", report)
        self.assertEqual(report["scale"], 1)

    def test_malformed_export_rejected_with_specific_diagnostics(self) -> None:
        self.create(_make_solid_png)
        cases: list[tuple[object, str]] = [
            (None, "export must be a JSON object"),
            ({}, "export needs at least one of scale, max_width and quality"),
            (5, "export must be a JSON object"),
            ({"unknown": 1}, "export has unknown fields"),
            (
                {"scale": 0.5, "max_width": 20},
                "export must not set both scale and max_width",
            ),
            ({"scale": 0}, "export.scale must be a finite number greater than 0 and at most 1"),
            ({"scale": 1.5}, "export.scale must be a finite number greater than 0 and at most 1"),
            ({"scale": -0.5}, "export.scale must be a finite number greater than 0 and at most 1"),
            ({"scale": True}, "export.scale must be a finite number"),
            ({"scale": "0.5"}, "export.scale must be a finite number"),
            ({"max_width": 15}, "export.max_width must be an integer from 16 through 100000"),
            ({"max_width": 100_001}, "export.max_width must be an integer from 16 through 100000"),
            (
                {"max_width": 100.5},
                "export.max_width must be an integer from 16 through 100000 (not a boolean)",
            ),
            ({"max_width": True}, "export.max_width must be an integer from 16 through 100000"),
            ({"quality": 0}, "export.quality must be an integer from 1 through 100"),
            ({"quality": 101}, "export.quality must be an integer from 1 through 100"),
            (
                {"quality": 50.5},
                "export.quality must be an integer from 1 through 100 (not a boolean)",
            ),
        ]
        for index, (export, word) in enumerate(cases):
            with self.subTest(index=index):
                self.edit(export=export)
                result, output = self.render(f"bad-{index}.png")
                self.assert_rejected(result, output, word)


class TestExportFormats(ExportFixture):
    def test_jpeg_output_decodes_as_jpeg(self) -> None:
        self.create(_make_solid_png)
        result, output = self.render("out.jpg")
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        with Image.open(output) as image:
            self.assertEqual(image.format, "JPEG")
            self.assertEqual(image.size, (41, 31))
        report = _read_json(output.with_suffix(".report.json"))
        self.assertEqual(report["format"], "JPEG")
        self.assertNotIn("export", report)
        self.assertNotIn("native_size", report)
        self.assertEqual(report["scale"], 1)

    def test_jpeg_output_with_a_quality(self) -> None:
        self.create(_make_solid_png)
        self.edit(export={"quality": 20})
        result, output = self.render("out.jpeg")
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        with Image.open(output) as image:
            self.assertEqual(image.format, "JPEG")
        report = _read_json(output.with_suffix(".report.json"))
        self.assertEqual(report["export"], {"quality": 20})
        self.assertEqual(report["format"], "JPEG")

    def test_webp_output_decodes_as_webp(self) -> None:
        self.create(_make_solid_png)
        self.edit(export={"max_width": 20, "quality": 80})
        result, output = self.render("out.webp")
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        with Image.open(output) as image:
            self.assertEqual(image.format, "WEBP")
            self.assertEqual(image.size, (20, 15))
        report = _read_json(output.with_suffix(".report.json"))
        self.assertEqual(report["export"], {"max_width": 20, "quality": 80})
        self.assertEqual(report["format"], "WEBP")
        self.assertEqual(report["native_size"], [41, 31])

    def test_quality_on_a_png_output_is_rejected(self) -> None:
        self.create(_make_solid_png)
        self.edit(export={"quality": 88})
        result, output = self.render()
        self.assertEqual(result.returncode, 2)
        self.assertIn("export.quality applies only to .jpg, .jpeg and .webp outputs", result.stderr)
        self.assertFalse(output.exists())
        self.assertFalse(output.with_suffix(".report.json").exists())

    def test_unknown_output_suffix_is_rejected(self) -> None:
        self.create(_make_solid_png)
        output = self.tmp / "out.gif"
        result = _run_cli("render", str(self.project), str(output), cwd=self.tmp)
        self.assertEqual(result.returncode, 2)
        self.assertIn(".png, .jpg, .jpeg or .webp", result.stderr)
        self.assertFalse(output.exists())

    def test_export_keeps_the_annotations_at_the_scaled_size(self) -> None:
        self.create(_make_solid_png)
        self.edit(
            export={"scale": 0.5},
            shapes=[
                {
                    "type": "rect",
                    "x": 8,
                    "y": 8,
                    "width": 20,
                    "height": 16,
                    "fill": {"color": "#E4572E", "opacity": 1},
                }
            ],
        )
        result, output = self.render()
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        with Image.open(output) as image:
            self.assertEqual(image.size, (20, 16))
            # The shape was painted at native size and the whole canvas was
            # scaled once at the end, so the shape's interior keeps its
            # colour and its edges carry the resampler's own ripple.
            self.assertEqual(image.getpixel((9, 8)), (228, 87, 46))
            self.assertEqual(image.getpixel((0, 0)), (240, 240, 240))


if __name__ == "__main__":
    unittest.main()
