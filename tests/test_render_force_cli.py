"""CLI subprocess tests for the render --force flag.

Without the flag a render refuses to overwrite anything. With it, an
existing output and its report are replaced, but never the project's own
source snapshot or recipe, and never a directory. A render that fails
leaves the files that are already there untouched.
"""

from __future__ import annotations

import unittest

from PIL import Image

from tests.test_cli_subprocess import _read_json, _run_cli
from tests.test_spotlight_cli import SpotlightFixture


def _make_solid_png(path, width=20, height=12, color=(240, 240, 240)):
    Image.new("RGB", (width, height), color).save(path, "PNG")


class ForceFixture(SpotlightFixture):
    def render_with(self, name: str, *extra: str):
        output = self.tmp / name
        result = _run_cli("render", str(self.project), str(output), *extra, cwd=self.tmp)
        return result, output

    def leftovers(self) -> list[str]:
        return sorted(
            entry.name for entry in self.tmp.iterdir() if entry.name.startswith(".framecraft-")
        )


class TestRenderForce(ForceFixture):
    def test_default_render_refuses_to_overwrite(self) -> None:
        self.create(_make_solid_png)
        result, output = self.render_with("out.png")
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        first = output.read_bytes()
        result, output = self.render_with("out.png")
        self.assertEqual(result.returncode, 2)
        self.assertIn("already exists (pass --force to replace it)", result.stderr)
        self.assertEqual(output.read_bytes(), first)

    def test_force_replaces_the_output_and_the_report(self) -> None:
        self.create(_make_solid_png)
        result, output = self.render_with("out.png")
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        first = output.read_bytes()
        first_report = output.with_suffix(".report.json").read_bytes()
        # Change the recipe so the second render differs from the first.
        self.edit(padding=4, background="#112233")
        result, output = self.render_with("out.png", "--force")
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        self.assertNotEqual(output.read_bytes(), first)
        self.assertNotEqual(output.with_suffix(".report.json").read_bytes(), first_report)
        report = _read_json(output.with_suffix(".report.json"))
        self.assertEqual(report["background"], "#112233")
        self.assertEqual(report["padding"], 4)
        self.assertEqual(self.leftovers(), [])

    def test_force_replaces_a_report_whose_output_was_removed(self) -> None:
        self.create(_make_solid_png)
        result, output = self.render_with("out.png")
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        output.unlink()
        result, output = self.render_with("out.png", "--force")
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        self.assertTrue(output.is_file())
        self.assertTrue(output.with_suffix(".report.json").is_file())
        self.assertEqual(self.leftovers(), [])

    def test_a_failing_render_leaves_the_files_untouched(self) -> None:
        self.create(_make_solid_png)
        result, output = self.render_with("out.png")
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        first = output.read_bytes()
        first_report = output.with_suffix(".report.json").read_bytes()
        # A recipe that fails to parse never reaches the writing step.
        self.edit(padding=-1)
        result, output = self.render_with("out.png", "--force")
        self.assertEqual(result.returncode, 2)
        self.assertEqual(output.read_bytes(), first)
        self.assertEqual(output.with_suffix(".report.json").read_bytes(), first_report)
        # A recipe that fails while rendering leaves them untouched too.
        self.edit(
            padding=0,
            crop={"x": 0, "y": 0, "width": 5, "height": 5},
            texts=[
                {
                    "text": "n",
                    "at": {"x": 1, "y": 1},
                    "font": "sans",
                    "size": 10,
                    "weight": 400,
                    "color": "#111827",
                }
            ],
            arrows=[
                {
                    "note": {"texts": [0]},
                    "target": {"x": 10, "y": 5, "width": 4, "height": 4},
                    "gap": 4,
                    "style": {
                        "template": "tapered-v1",
                        "color": "#E5484D",
                        "shaft_width": 2,
                        "head_size": 4,
                        "bend": 0,
                        "rounding": 0,
                        "border_width": 0,
                        "glow_sigma": 0,
                    },
                }
            ],
        )
        result, output = self.render_with("out.png", "--force")
        self.assertEqual(result.returncode, 2)
        self.assertEqual(output.read_bytes(), first)
        self.assertEqual(output.with_suffix(".report.json").read_bytes(), first_report)
        self.assertEqual(self.leftovers(), [])

    def test_force_refuses_the_project_source(self) -> None:
        self.create(_make_solid_png)
        output = self.tmp / "out.png"
        try:
            output.symlink_to(self.project / "source")
        except OSError:
            self.skipTest("symlinks not supported here")
        result, _ = self.render_with("out.png", "--force")
        self.assertEqual(result.returncode, 2)
        self.assertIn("cannot replace the project's source file", result.stderr)
        self.assertEqual((self.project / "source").read_bytes(), self.image.read_bytes())

    def test_force_refuses_the_project_recipe(self) -> None:
        self.create(_make_solid_png)
        output = self.tmp / "out.png"
        try:
            output.symlink_to(self.project / "recipe.json")
        except OSError:
            self.skipTest("symlinks not supported here")
        result, _ = self.render_with("out.png", "--force")
        self.assertEqual(result.returncode, 2)
        self.assertIn("cannot replace the project's recipe.json file", result.stderr)

    def test_force_refuses_a_report_path_that_aliases_the_project_source(self) -> None:
        self.create(_make_solid_png)
        report = self.tmp / "out.report.json"
        try:
            report.symlink_to(self.project / "source")
        except OSError:
            self.skipTest("symlinks not supported here")
        result, _ = self.render_with("out.png", "--force")
        self.assertEqual(result.returncode, 2)
        self.assertIn("cannot replace the project's source file", result.stderr)
        self.assertFalse((self.tmp / "out.png").exists())

    def test_force_refuses_an_existing_directory(self) -> None:
        self.create(_make_solid_png)
        directory = self.tmp / "out.png"
        directory.mkdir()
        result, _ = self.render_with("out.png", "--force")
        self.assertEqual(result.returncode, 2)
        self.assertIn("cannot replace an existing directory", result.stderr)
        self.assertTrue(directory.is_dir())

    def test_force_renders_the_same_bytes_as_a_new_render(self) -> None:
        self.create(_make_solid_png)
        result, first = self.render_with("first.png")
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        result, second = self.render_with("second.png")
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        self.assertEqual(first.read_bytes(), second.read_bytes())
        result, replaced = self.render_with("first.png", "--force")
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        self.assertEqual(replaced.read_bytes(), first.read_bytes())
        with Image.open(replaced) as image:
            self.assertEqual(image.size, (20, 12))


if __name__ == "__main__":
    unittest.main()
