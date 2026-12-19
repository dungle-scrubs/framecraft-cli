"""CLI subprocess tests for the read-only validate command.

Validate prints the resolved geometry a recipe produces: the source size,
the output canvas in source pixels (effective padding included), the crop
pane, and the final export size. The oracles are literal: hand-computed
rectangles on a small synthetic project, project-tree snapshots proving the
command writes nothing, and stderr equality with render on the failures
render itself reports before painting.
"""

from __future__ import annotations

import json
import unittest

from PIL import Image

from tests.test_cli_subprocess import _read_json, _run_cli
from tests.test_spotlight_cli import SpotlightFixture


def _make_solid_png(path, width=40, height=30, color=(120, 140, 160)):
    Image.new("RGB", (width, height), color).save(path, "PNG")


class ValidateFixture(SpotlightFixture):
    def validate(self, *args: str):
        return _run_cli("validate", str(self.project), *args, cwd=self.tmp)

    def validate_json(self) -> dict:
        result = self.validate()
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        self.assertEqual(result.stderr, "")
        return json.loads(result.stdout)

    def project_state(self) -> dict:
        return {
            entry.name: (entry.read_bytes() if entry.is_file() else b"<dir>")
            for entry in sorted(self.project.iterdir())
        }


class TestValidateCommand(ValidateFixture):
    def test_success_shape_with_literal_values(self) -> None:
        self.create(_make_solid_png)
        self.edit(
            crop={"x": 2, "y": 3, "width": 20, "height": 10},
            padding={"top": 2, "right": 4, "bottom": 6, "left": 8},
            export={"max_width": 16},
        )
        result = self.validate()
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        self.assertEqual(
            json.loads(result.stdout),
            {
                "valid": True,
                "source_size": [40, 30],
                # crop.x 2 - left 8, crop.y 3 - top 2, 20 + 8 + 4, 10 + 2 + 6.
                "canvas": {"x": -6, "y": 1, "width": 32, "height": 18},
                "pane": {"x": 2, "y": 3, "width": 20, "height": 10},
                # export.max_width 16 < native 32: 16 x round(18 * 16 / 32).
                "output_size": [16, 9],
            },
        )
        self.assertEqual(
            list(json.loads(result.stdout)),
            ["valid", "source_size", "canvas", "pane", "output_size"],
        )

    def test_output_size_stays_native_without_export(self) -> None:
        self.create(_make_solid_png)
        self.edit(
            crop={"x": 2, "y": 3, "width": 20, "height": 10},
            padding={"top": 2, "right": 4, "bottom": 6, "left": 8},
        )
        facts = self.validate_json()
        self.assertEqual(facts["output_size"], [32, 18])

    def test_aspect_padding_is_part_of_the_canvas(self) -> None:
        self.create(_make_solid_png)
        # A 20x10 crop with no padding grown to 1:1 adds ten bottom rows
        # (align_y center: five top, five bottom).
        self.edit(
            crop={"x": 2, "y": 3, "width": 20, "height": 10},
            padding=0,
            aspect={"width": 1, "height": 1},
        )
        facts = self.validate_json()
        self.assertEqual(facts["canvas"], {"x": 2, "y": -2, "width": 20, "height": 20})

    def test_export_scale_reports_the_scaled_output_size(self) -> None:
        self.create(_make_solid_png)
        self.edit(crop={"x": 0, "y": 0, "width": 40, "height": 30}, export={"scale": 0.5})
        facts = self.validate_json()
        self.assertEqual(facts["output_size"], [20, 15])

    def test_command_is_read_only_and_deterministic(self) -> None:
        self.create(_make_solid_png)
        self.edit(
            crop={"x": 2, "y": 3, "width": 20, "height": 10},
            padding={"top": 2, "right": 4, "bottom": 6, "left": 8},
        )
        before = self.project_state()
        tmp_before = sorted(entry.name for entry in self.tmp.iterdir())
        first = self.validate()
        second = self.validate()
        self.assertEqual(first.returncode, 0, msg=first.stderr)
        self.assertEqual(first.stdout, second.stdout)
        self.assertEqual(self.project_state(), before)
        self.assertEqual(sorted(entry.name for entry in self.tmp.iterdir()), tmp_before)

    def test_missing_project_rejects_concisely(self) -> None:
        result = _run_cli("validate", str(self.tmp / "no-such-project"), cwd=self.tmp)
        self.assertEqual(result.returncode, 2)
        self.assertEqual(result.stdout, "")
        self.assertIn("framecraft:", result.stderr)
        self.assertNotIn("Traceback", result.stderr)


class TestValidateMatchesRenderFailures(ValidateFixture):
    """Validate fails exactly where render fails, with the same message."""

    def _assert_same_failure_as_render(self, word: str) -> None:
        output = self.tmp / "probe.png"
        rendered = _run_cli("render", str(self.project), str(output), cwd=self.tmp)
        checked = self.validate()
        self.assertEqual(rendered.returncode, 2, msg=rendered.stderr)
        self.assertEqual(checked.returncode, 2, msg=checked.stderr)
        self.assertEqual(checked.stdout, "")
        # One stderr line, identical to render's, with no traceback.
        self.assertEqual(checked.stderr, rendered.stderr)
        self.assertEqual(len(checked.stderr.strip().splitlines()), 1)
        self.assertNotIn("Traceback", checked.stderr)
        self.assertIn(word, checked.stderr)
        self.assertFalse(output.exists())
        self.assertFalse(output.with_suffix(".report.json").exists())

    def test_bad_recipe_rejects_like_render(self) -> None:
        self.create(_make_solid_png)
        (self.project / "recipe.json").write_text("{not json")
        self._assert_same_failure_as_render("not valid JSON")

    def test_tampered_source_rejects_like_render(self) -> None:
        self.create(_make_solid_png)
        (self.project / "source").write_bytes(b"tampered")
        self._assert_same_failure_as_render("integrity")

    def test_unplaceable_linked_arrow_rejects_like_render(self) -> None:
        self.create(lambda p: _make_solid_png(p, width=400, height=300))
        self.edit(
            crop={"x": 0, "y": 0, "width": 400, "height": 300},
            padding={"top": 0, "right": 0, "bottom": 0, "left": 140},
            texts=[
                {
                    "text": "Deploy\nthe build",
                    "at": {"x": -110, "y": 40},
                    "font": "sans",
                    "size": 30,
                    "weight": 700,
                    "color": "#111827",
                }
            ],
            badges=[
                {
                    "text": "1",
                    "at": {"x": -100, "y": 150},
                    "diameter": 40,
                    "color": "#E4572E",
                    "text_color": "#FFFFFF",
                    "font": "sans",
                    "weight": 700,
                }
            ],
            # The avoid rectangle covers the whole corridor, so no straight
            # link fits and render refuses before painting.
            arrows=[
                {
                    "note": {"texts": [0], "badges": [0]},
                    "target": {"x": 250, "y": 180, "width": 70, "height": 40},
                    "gap": 16,
                    "style": {
                        "template": "tapered-v1",
                        "color": "#E5484D",
                        "shaft_width": 18.0,
                        "head_size": 48.0,
                        "bend": 0.0,
                        "rounding": 3.0,
                        "border_width": 2.0,
                        "glow_sigma": 0.0,
                    },
                    "avoid": [{"x": 0, "y": 0, "width": 400, "height": 300}],
                }
            ],
        )
        self._assert_same_failure_as_render("no straight link fits")

    def test_validate_matches_a_recipe_render_accepts(self) -> None:
        # The same linked-arrow project without the blocking avoid rectangle
        # validates where render renders.
        self.create(lambda p: _make_solid_png(p, width=400, height=300))
        recipe = _read_json(self.project / "recipe.json")
        recipe["crop"] = {"x": 0, "y": 0, "width": 400, "height": 300}
        recipe["padding"] = {"top": 0, "right": 0, "bottom": 0, "left": 140}
        recipe["texts"] = [
            {
                "text": "Deploy\nthe build",
                "at": {"x": -110, "y": 40},
                "font": "sans",
                "size": 30,
                "weight": 700,
                "color": "#111827",
            }
        ]
        recipe["badges"] = [
            {
                "text": "1",
                "at": {"x": -100, "y": 150},
                "diameter": 40,
                "color": "#E4572E",
                "text_color": "#FFFFFF",
                "font": "sans",
                "weight": 700,
            }
        ]
        recipe["arrows"] = [
            {
                "note": {"texts": [0], "badges": [0]},
                "target": {"x": 250, "y": 180, "width": 70, "height": 40},
                "gap": 16,
                "style": {
                    "template": "tapered-v1",
                    "color": "#E5484D",
                    "shaft_width": 18.0,
                    "head_size": 48.0,
                    "bend": 0.0,
                    "rounding": 3.0,
                    "border_width": 2.0,
                    "glow_sigma": 0.0,
                },
            }
        ]
        (self.project / "recipe.json").write_text(json.dumps(recipe))
        facts = self.validate_json()
        self.assertTrue(facts["valid"])
        self.assertEqual(facts["canvas"], {"x": -140, "y": 0, "width": 540, "height": 300})


if __name__ == "__main__":
    unittest.main()
