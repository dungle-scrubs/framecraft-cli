"""CLI subprocess tests for named targets and target references.

A recipe may name source rectangles once in its ``targets`` object and
reference them wherever a source rectangle or point is written. The tests
prove, at the real CLI seam, that every rectangle consumer (crop, spotlight
region, redaction, linked arrow target and avoid, rect and ellipse shapes)
and every point consumer (badge at, direct arrow tail and tip, line from
and to) resolves to hand-computed numbers and renders a byte-identical PNG
to the same recipe written with literal coordinates; that outset
arithmetic, clipping to the source and the shape exception hold; that all
nine anchors land on their exact pixels; and that every malformed form
rejects with exit 2. A retained pre-change baseline pair proves recipes
using none of the new fields stay byte-identical.
"""

from __future__ import annotations

import json
import shutil
import tempfile
import unittest
from pathlib import Path

from PIL import Image

from tests.test_cli_subprocess import REPO, _read_json, _run_cli

BASELINE_DIR = REPO / "tests" / "data" / "slice6-baseline"
TARGET_OUTLINE = (0, 194, 255)
PLATE = (30, 26, 22)
SOURCE_COLOR = (120, 140, 160)


def _make_solid_png(path: Path, width: int = 40, height: int = 30) -> None:
    Image.new("RGB", (width, height), SOURCE_COLOR).save(path, "PNG")


def _has_reference(value: object) -> bool:
    """Whether any dict in the expanded recipe still carries a reference.

    A resolved recipe holds only literals: no string ``target``, no
    ``outset``, no ``anchor``. A linked arrow's literal ``target`` is an
    object and does not count.
    """
    if isinstance(value, dict):
        if isinstance(value.get("target"), str) or "outset" in value or "anchor" in value:
            return True
        return any(_has_reference(item) for item in value.values())
    if isinstance(value, list):
        return any(_has_reference(item) for item in value)
    return False


class TargetsFixture(unittest.TestCase):
    def setUp(self) -> None:
        self._temp = tempfile.TemporaryDirectory(prefix="framecraft-targets-")
        self.addCleanup(self._temp.cleanup)
        self.tmp = Path(self._temp.name)
        self.image = self.tmp / "source.png"
        self.project = self.tmp / "proj"

    def create(self, image_factory=_make_solid_png, brief: str = "Targets test") -> Path:
        image_factory(self.image)
        result = _run_cli(
            "create", str(self.image), str(self.project), "--brief", brief, cwd=self.tmp
        )
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        return self.project

    def edit(self, **updates) -> dict:
        recipe = _read_json(self.project / "recipe.json")
        recipe.update(updates)
        (self.project / "recipe.json").write_text(json.dumps(recipe))
        return recipe

    def render(self, name: str = "out.png"):
        output = self.tmp / name
        result = _run_cli("render", str(self.project), str(output), cwd=self.tmp)
        return result, output

    def rendered(self, name: str, **updates) -> tuple[bytes, dict]:
        """Edit to the given layers, render, and return the PNG bytes plus
        the report without its recipe digest (authored bytes differ)."""
        self.edit(**updates)
        output = self.tmp / name
        result = _run_cli("render", str(self.project), str(output), cwd=self.tmp)
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        report = _read_json(output.with_suffix(".report.json"))
        report.pop("recipe_sha256")
        return output.read_bytes(), report

    def expanded_recipe(self) -> dict:
        result = _run_cli("validate", str(self.project), "--expanded", cwd=self.tmp)
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        return json.loads(result.stdout)["recipe"]

    def assert_rejected(self, result, output: Path, word: str) -> None:
        self.assertEqual(result.returncode, 2, msg=result.stderr)
        self.assertEqual(result.stdout, "")
        self.assertIn("framecraft:", result.stderr)
        self.assertNotIn("Traceback", result.stderr)
        self.assertIn(word, result.stderr)
        self.assertFalse(output.exists())
        self.assertFalse(output.with_suffix(".report.json").exists())

    def _rejects(self, word: str, **updates) -> None:
        if not self.project.exists():
            self.create()
        self.edit(**updates)
        result, output = self.render()
        self.assert_rejected(result, output, word)


class TestRectangleConsumers(TargetsFixture):
    """Each rectangle consumer resolves to literals and renders identically."""

    TARGETS = {"box": {"x": 4, "y": 3, "width": 11, "height": 9}}
    ARROW_STYLE = {
        "template": "tapered-v1",
        "color": "#E4572E",
        "shaft_width": 4,
        "head_size": 10,
        "bend": 0,
        "rounding": 0,
        "border_width": 0,
        "glow_sigma": 0,
    }

    def _note_layers(self) -> dict:
        return {
            "padding": {"top": 4, "right": 4, "bottom": 4, "left": 100},
            "texts": [
                {
                    "text": "Note",
                    "at": {"x": -90, "y": 12},
                    "font": "sans",
                    "size": 12,
                    "weight": 400,
                    "color": "#111827",
                }
            ],
            "badges": [
                {
                    "text": "1",
                    "at": {"x": -70, "y": 14},
                    "diameter": 12,
                    "color": "#E4572E",
                    "text_color": "#FFFFFF",
                    "font": "sans",
                    "weight": 700,
                }
            ],
        }

    def _consumer_cases(self) -> dict:
        notes = self._note_layers()
        return {
            "crop": (
                {"crop": {"target": "box", "outset": 2}, "padding": 4},
                {"crop": {"x": 2, "y": 1, "width": 15, "height": 13}, "padding": 4},
            ),
            "spotlight-region": (
                {
                    "spotlight": {
                        "opacity": 0.4,
                        "regions": [{"target": "box", "outset": 3, "corner_radius": 2}],
                    }
                },
                {
                    "spotlight": {
                        "opacity": 0.4,
                        "regions": [
                            {"x": 1, "y": 0, "width": 17, "height": 15, "corner_radius": 2}
                        ],
                    }
                },
            ),
            "redaction": (
                {
                    "redactions": [
                        {"target": "box", "outset": 1, "mode": "fill", "color": "#1E1A16"}
                    ]
                },
                {
                    "redactions": [
                        {
                            "x": 3,
                            "y": 2,
                            "width": 13,
                            "height": 11,
                            "mode": "fill",
                            "color": "#1E1A16",
                        }
                    ]
                },
            ),
            "linked-target-and-avoid": (
                {
                    **notes,
                    "arrows": [
                        {
                            "note": {"texts": [0], "badges": [0]},
                            "target": {"target": "box", "outset": 2},
                            "gap": 4,
                            "style": self.ARROW_STYLE,
                            "avoid": [{"target": "box"}],
                        }
                    ],
                },
                {
                    **notes,
                    "arrows": [
                        {
                            "note": {"texts": [0], "badges": [0]},
                            "target": {"x": 2, "y": 1, "width": 15, "height": 13},
                            "gap": 4,
                            "style": self.ARROW_STYLE,
                            "avoid": [{"x": 4, "y": 3, "width": 11, "height": 9}],
                        }
                    ],
                },
            ),
            "rect-shape": (
                {
                    "shapes": [
                        {
                            "type": "rect",
                            "target": "box",
                            "outset": 10,
                            "corner_radius": 4,
                            "stroke": {"color": "#E4572E", "width": 2},
                        }
                    ]
                },
                {
                    "shapes": [
                        {
                            "type": "rect",
                            "x": -6,
                            "y": -7,
                            "width": 31,
                            "height": 29,
                            "corner_radius": 4,
                            "stroke": {"color": "#E4572E", "width": 2},
                        }
                    ]
                },
            ),
            "ellipse-shape": (
                {
                    "shapes": [
                        {
                            "type": "ellipse",
                            "target": "box",
                            "fill": {"color": "#E4572E", "opacity": 0.3},
                        }
                    ]
                },
                {
                    "shapes": [
                        {
                            "type": "ellipse",
                            "x": 4,
                            "y": 3,
                            "width": 11,
                            "height": 9,
                            "fill": {"color": "#E4572E", "opacity": 0.3},
                        }
                    ]
                },
            ),
        }

    def test_every_consumer_resolves_and_renders_byte_identical(self) -> None:
        for name, (reference, literal) in self._consumer_cases().items():
            with self.subTest(consumer=name):
                self.setUp()
                self.create()
                reference_png, reference_report = self.rendered(
                    "reference.png", targets=self.TARGETS, **reference
                )
                expanded = self.expanded_recipe()
                self.assertFalse(_has_reference(expanded), json.dumps(expanded))
                literal_png, literal_report = self.rendered(
                    "literal.png", targets=self.TARGETS, **literal
                )
                self.assertEqual(reference_png, literal_png)
                self.assertEqual(reference_report, literal_report)

    def test_shape_references_are_not_clipped_to_the_source(self) -> None:
        # The corner target sits at the source's bottom-right edge; a wide
        # outset grows the shape rectangle past the source on two sides,
        # which a shape may do and every other consumer may not.
        self.create()
        self.edit(
            targets={"corner": {"x": 34, "y": 24, "width": 6, "height": 6}},
            shapes=[
                {
                    "type": "rect",
                    "target": "corner",
                    "outset": 10,
                    "stroke": {"color": "#E4572E", "width": 2},
                }
            ],
        )
        self.assertEqual(
            self.expanded_recipe()["shapes"][0],
            {
                "type": "rect",
                "x": 24,
                "y": 14,
                "width": 26,
                "height": 26,
                "stroke": {"color": "#E4572E", "width": 2},
            },
        )

    def test_shape_reference_takes_its_type_from_a_style_preset(self) -> None:
        # Target expansion runs before style expansion, so a shape whose
        # `type` comes from a preset has none yet when its reference
        # resolves. The reference is read from the fields, not the type.
        self.create()
        self.edit(
            style={"name": "studio", "scale": 0.25},
            targets={"box": {"x": 10, "y": 8, "width": 12, "height": 6}},
            shapes=[{"preset": "focus", "target": "box", "outset": 2, "corner_radius": 2}],
        )
        shape = self.expanded_recipe()["shapes"][0]
        self.assertEqual(shape["type"], "rect")
        self.assertEqual((shape["x"], shape["y"], shape["width"], shape["height"]), (8, 6, 16, 10))

    def test_non_shape_references_are_clipped_to_the_source(self) -> None:
        self.create()
        self.edit(
            targets={"corner": {"x": 34, "y": 24, "width": 6, "height": 6}},
            spotlight={"opacity": 0.4, "regions": [{"target": "corner", "outset": 10}]},
        )
        self.assertEqual(
            self.expanded_recipe()["spotlight"]["regions"],
            [{"x": 24, "y": 14, "width": 16, "height": 16}],
        )

    def test_negative_outset_shrinks_and_nonpositive_results_reject(self) -> None:
        self.create()
        self.edit(targets=self.TARGETS, crop={"target": "box", "outset": -2}, padding=2)
        self.assertEqual(self.expanded_recipe()["crop"], {"x": 6, "y": 5, "width": 7, "height": 5})
        self._rejects(
            "nonpositive",
            targets={"sliver": {"x": 10, "y": 10, "width": 6, "height": 3}},
            crop={"target": "sliver", "outset": -2},
        )


class TestPointConsumers(TargetsFixture):
    """Each point consumer resolves to its anchored pixel and renders identically."""

    def test_all_nine_anchors_resolve_to_hand_computed_points(self) -> None:
        # Target rectangle (5, 4, 11, 7): mid x = 5 + 11 // 2 = 10,
        # mid y = 4 + 7 // 2 = 7, right = 5 + 11 - 1 = 15, bottom = 4 + 7 - 1 = 10.
        expected = {
            "center": (10, 7),
            "top": (10, 4),
            "bottom": (10, 10),
            "left": (5, 7),
            "right": (15, 7),
            "top-left": (5, 4),
            "top-right": (15, 4),
            "bottom-left": (5, 10),
            "bottom-right": (15, 10),
        }
        for anchor, point in expected.items():
            with self.subTest(anchor=anchor):
                self.setUp()
                self.create()
                at = (
                    {"target": "box"} if anchor == "center" else {"target": "box", "anchor": anchor}
                )
                self.edit(
                    targets={"box": {"x": 5, "y": 4, "width": 11, "height": 7}},
                    padding=8,
                    badges=[
                        {
                            "text": "1",
                            "at": at,
                            "diameter": 12,
                            "color": "#E4572E",
                            "text_color": "#FFFFFF",
                            "font": "sans",
                            "weight": 700,
                        }
                    ],
                )
                expanded = self.expanded_recipe()
                self.assertEqual(expanded["badges"][0]["at"], {"x": point[0], "y": point[1]})

    def test_arrow_and_line_point_consumers_render_byte_identical(self) -> None:
        targets = {"box": {"x": 4, "y": 3, "width": 11, "height": 9}}
        reference_layers = {
            "padding": 6,
            "arrows": [
                {
                    "tail": {"target": "box", "anchor": "center"},
                    "tip": {"target": "box", "anchor": "bottom-right"},
                }
            ],
            "shapes": [
                {
                    "type": "line",
                    "from": {"target": "box", "anchor": "top-left"},
                    "to": {"x": 30, "y": 26},
                    "stroke": {"color": "#E4572E", "width": 2},
                }
            ],
        }
        literal_layers = {
            "padding": 6,
            "arrows": [{"tail": {"x": 9, "y": 7}, "tip": {"x": 14, "y": 11}}],
            "shapes": [
                {
                    "type": "line",
                    "from": {"x": 4, "y": 3},
                    "to": {"x": 30, "y": 26},
                    "stroke": {"color": "#E4572E", "width": 2},
                }
            ],
        }
        self.create()
        reference_png, reference_report = self.rendered(
            "reference.png", targets=targets, **reference_layers
        )
        literal_png, literal_report = self.rendered(
            "literal.png", targets=targets, **literal_layers
        )
        self.assertEqual(reference_png, literal_png)
        self.assertEqual(reference_report, literal_report)


class TestTargetsRejections(TargetsFixture):
    """Every malformed targets map or reference rejects with exit 2."""

    def test_targets_object_rejections(self) -> None:
        cases = [
            ({"targets": {}}, "nonempty"),
            ({"targets": []}, "nonempty"),
            (
                {"targets": {"box": {"x": 1, "y": 1, "width": 4, "height": 4}, "extra": 1}},
                "must be a JSON object",
            ),
            ({"targets": {"Bad!": {"x": 1, "y": 1, "width": 4, "height": 4}}}, "target name"),
            ({"targets": {"box": 3}}, "must be a JSON object"),
            (
                {"targets": {"box": {"x": 1, "y": 1, "width": 4, "height": 4, "nope": 1}}},
                "unknown fields",
            ),
            (
                {"targets": {"box": {"x": True, "y": 1, "width": 4, "height": 4}}},
                "nonnegative integer",
            ),
            ({"targets": {"box": {"x": 1, "y": 1, "width": 0, "height": 4}}}, "positive integer"),
            (
                {"targets": {"box": {"x": 36, "y": 1, "width": 8, "height": 4}}},
                "fully inside source",
            ),
            ({"targets": {"box": {"x": 1, "y": 1, "width": 4, "height": 4, "label": ""}}}, "label"),
            (
                {"targets": {"box": {"x": 1, "y": 1, "width": 4, "height": 4, "label": "x" * 201}}},
                "label",
            ),
        ]
        for index, (updates, word) in enumerate(cases):
            with self.subTest(index=index):
                self.setUp()
                self._rejects(word, **updates)

    def test_more_than_five_hundred_targets_reject(self) -> None:
        wide = self.tmp / "wide.png"
        _make_solid_png(wide, width=600, height=4)
        project = self.tmp / "wide-proj"
        created = _run_cli("create", str(wide), str(project), "--brief", "wide", cwd=self.tmp)
        self.assertEqual(created.returncode, 0, msg=created.stderr)
        recipe = _read_json(project / "recipe.json")
        recipe["targets"] = {
            f"t{index}": {"x": index, "y": 0, "width": 1, "height": 4} for index in range(501)
        }
        (project / "recipe.json").write_text(json.dumps(recipe))
        output = self.tmp / "wide-out.png"
        result = _run_cli("render", str(project), str(output), cwd=self.tmp)
        self.assert_rejected(result, output, "more than 500")

    def test_reference_rejections(self) -> None:
        good = {"box": {"x": 4, "y": 3, "width": 11, "height": 9}}
        badge_layers = {
            "padding": 6,
            "badges": [
                {
                    "text": "1",
                    "at": None,
                    "diameter": 12,
                    "color": "#E4572E",
                    "text_color": "#FFFFFF",
                    "font": "sans",
                    "weight": 700,
                }
            ],
        }
        cases = [
            ({"targets": good, "crop": {"target": "box", "x": 1}}, "must not mix target"),
            ({"targets": good, "crop": {"target": "nope"}}, 'crop.target "nope"'),
            ({"crop": {"target": "box"}}, "requires a recipe targets map"),
            ({"targets": good, "crop": {"target": "box", "outset": 2001}}, "outset"),
            ({"targets": good, "crop": {"target": "box", "outset": True}}, "outset"),
            ({"targets": good, "crop": {"target": 4}}, "target name string"),
            (
                {
                    **badge_layers,
                    "targets": good,
                    "badges": [
                        {**badge_layers["badges"][0], "at": {"target": "box", "anchor": "middle"}}
                    ],
                },
                "anchor must be one of",
            ),
            (
                {
                    **badge_layers,
                    "targets": good,
                    "badges": [{**badge_layers["badges"][0], "at": {"target": "box", "x": 1}}],
                },
                "must not mix target",
            ),
            (
                {
                    **badge_layers,
                    "targets": good,
                    "badges": [{**badge_layers["badges"][0], "at": {"target": "box", "outset": 2}}],
                },
                "unknown fields",
            ),
            (
                {"targets": good, "spotlight": {"opacity": 0.4, "regions": [{"target": "nope"}]}},
                'spotlight.regions[0].target "nope"',
            ),
        ]
        for index, (updates, word) in enumerate(cases):
            with self.subTest(index=index):
                self.setUp()
                self._rejects(word, **updates)

    def test_unknown_name_message_names_path_and_name(self) -> None:
        self.create()
        self.edit(
            targets={"box": {"x": 4, "y": 3, "width": 11, "height": 9}},
            padding=6,
            texts=[
                {
                    "text": "hi",
                    "at": {"x": 4, "y": 4},
                    "font": "sans",
                    "size": 12,
                    "weight": 400,
                    "color": "#111827",
                }
            ],
            badges=[
                {
                    "text": "1",
                    "at": {"x": 4, "y": 4},
                    "diameter": 12,
                    "color": "#E4572E",
                    "text_color": "#FFFFFF",
                    "font": "sans",
                    "weight": 700,
                }
            ],
            arrows=[
                {
                    "note": {"texts": [0], "badges": [0]},
                    "target": {"target": "ghost"},
                    "gap": 4,
                    "style": TestRectangleConsumers.ARROW_STYLE,
                }
            ],
        )
        result, output = self.render()
        self.assert_rejected(result, output, 'arrows[0].target.target "ghost"')


class TestReportAndInspection(TargetsFixture):
    def test_report_mirrors_targets_when_present(self) -> None:
        self.create()
        result, output = self.render()
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        self.assertNotIn("targets", _read_json(output.with_suffix(".report.json")))
        targets = {"box": {"x": 4, "y": 3, "width": 11, "height": 9, "label": "the box"}}
        self.edit(targets=targets, padding=4)
        result, output = self.render("with.png")
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        report = _read_json(output.with_suffix(".report.json"))
        self.assertEqual(report["targets"], targets)

    def test_validate_expanded_shows_references_resolved_and_targets_kept(self) -> None:
        self.create()
        self.edit(
            targets={"box": {"x": 4, "y": 3, "width": 11, "height": 9}},
            crop={"target": "box", "outset": 2},
            padding=4,
        )
        expanded = self.expanded_recipe()
        self.assertEqual(expanded["crop"], {"x": 2, "y": 1, "width": 15, "height": 13})
        self.assertEqual(expanded["targets"], {"box": {"x": 4, "y": 3, "width": 11, "height": 9}})
        self.assertNotIn("target", json.dumps(expanded["crop"]))

    def test_measure_reports_the_targets_as_stored(self) -> None:
        self.create()
        result = _run_cli("measure", str(self.project), cwd=self.tmp)
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        self.assertNotIn("targets", json.loads(result.stdout))
        targets = {"box": {"x": 4, "y": 3, "width": 11, "height": 9, "label": "kept"}}
        self.edit(targets=targets)
        result = _run_cli("measure", str(self.project), cwd=self.tmp)
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        self.assertEqual(json.loads(result.stdout)["targets"], targets)


class TestCreateTargetsFile(TargetsFixture):
    def _targets_file(self, payload) -> Path:
        path = self.tmp / "targets.json"
        path.write_text(payload if isinstance(payload, str) else json.dumps(payload))
        return path

    def test_create_with_targets_file_writes_them_into_the_recipe(self) -> None:
        _make_solid_png(self.image)
        targets = {
            "version": 1,
            "targets": {"hero": {"x": 2, "y": 2, "width": 20, "height": 10, "label": "hero"}},
        }
        result = _run_cli(
            "create",
            str(self.image),
            str(self.project),
            "--brief",
            "with targets",
            "--targets",
            str(self._targets_file(targets)),
            cwd=self.tmp,
        )
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        recipe = _read_json(self.project / "recipe.json")
        self.assertEqual(recipe["targets"], targets["targets"])
        self.assertEqual(json.loads(result.stdout)["targets"], targets["targets"])

    def test_targets_file_rejections_leave_no_project(self) -> None:
        cases = [
            (
                {"version": 2, "targets": {"a": {"x": 1, "y": 1, "width": 2, "height": 2}}},
                "version",
            ),
            ({"targets": {"a": {"x": 1, "y": 1, "width": 2, "height": 2}}}, "version"),
            (
                {
                    "version": 1,
                    "targets": {"a": {"x": 1, "y": 1, "width": 2, "height": 2}},
                    "x": 1,
                },
                "unknown",
            ),
            ({"version": 1, "targets": {}}, "nonempty"),
            ({"version": 1}, "targets"),
            (
                {"version": 1, "targets": {"a": {"x": 30, "y": 1, "width": 40, "height": 2}}},
                "fully inside",
            ),
            ("{not json", "not valid JSON"),
        ]
        for index, (payload, word) in enumerate(cases):
            with self.subTest(index=index):
                self.setUp()
                _make_solid_png(self.image)
                project = self.tmp / f"proj-{index}"
                result = _run_cli(
                    "create",
                    str(self.image),
                    str(project),
                    "--brief",
                    "b",
                    "--targets",
                    str(self._targets_file(payload)),
                    cwd=self.tmp,
                )
                self.assertEqual(result.returncode, 2, msg=result.stderr)
                self.assertIn(word, result.stderr)
                self.assertFalse(project.exists())

    def test_missing_targets_file_rejects_without_a_project(self) -> None:
        _make_solid_png(self.image)
        result = _run_cli(
            "create",
            str(self.image),
            str(self.project),
            "--brief",
            "b",
            "--targets",
            str(self.tmp / "absent.json"),
            cwd=self.tmp,
        )
        self.assertEqual(result.returncode, 2)
        self.assertIn("cannot read targets file", result.stderr)
        self.assertFalse(self.project.exists())


class TestPreviewTargets(TargetsFixture):
    """The --targets preview outlines and counts drawn targets."""

    def test_outlines_and_names_paint_at_computed_positions(self) -> None:
        # Source 40x60 with padding 4: shown is (-4, -4, 48, 68) at scale
        # 1.0, so preview pixel = source + 4. Target (4, 20, 30, 34) maps
        # to the inclusive box (8, 24) to (37, 57); the 2 pixel outline
        # paints the border ring, the interior stays source pixels, and the
        # name's label plate starts at the outline's top-left corner. All
        # three targets intersect the canvas, so all three are drawn.
        self.create(lambda path: _make_solid_png(path, width=40, height=60))
        self.edit(
            targets={
                "tall": {"x": 4, "y": 20, "width": 30, "height": 34},
                "away": {"x": 2, "y": 2, "width": 4, "height": 4},
                "far": {"x": 34, "y": 50, "width": 4, "height": 4},
            },
            padding=4,
        )
        output = self.tmp / "preview.png"
        result = _run_cli(
            "preview",
            str(self.project),
            str(output),
            "--max-width",
            "200",
            "--grid",
            "100000",
            "--targets",
            cwd=self.tmp,
        )
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        self.assertEqual(json.loads(result.stdout)["targets"], 3)
        with Image.open(output) as image:
            self.assertEqual(image.size, (48, 68))
            self.assertEqual(image.getpixel((8, 24)), PLATE)
            self.assertEqual(image.getpixel((8, 57)), TARGET_OUTLINE)
            self.assertEqual(image.getpixel((37, 57)), TARGET_OUTLINE)
            self.assertEqual(image.getpixel((15, 40)), SOURCE_COLOR)

    def test_a_target_on_the_shown_edge_keeps_its_ink_at_half_size(self) -> None:
        # Source 800x800 cropped to (100, 100, 600, 600): the shown area
        # ends at source pixel 699, so a one-pixel target at (699, 699)
        # sits on the crop's right and bottom edge. Half-size preview:
        # the target maps onto the preview's last column and last row, and
        # the outline keeps a visible footprint there instead of rounding
        # off the edge.
        self.create(lambda path: _make_solid_png(path, width=800, height=800))
        self.edit(
            crop={"x": 100, "y": 100, "width": 600, "height": 600},
            targets={"edge": {"x": 699, "y": 699, "width": 1, "height": 1}},
        )
        output = self.tmp / "edge.png"
        result = _run_cli(
            "preview",
            str(self.project),
            str(output),
            "--max-width",
            "300",
            "--grid",
            "100000",
            "--targets",
            cwd=self.tmp,
        )
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        self.assertEqual(json.loads(result.stdout)["targets"], 1)
        with Image.open(output) as image:
            self.assertEqual(image.size, (300, 300))
            rgb = image.convert("RGB")
            self.assertIn(
                TARGET_OUTLINE,
                [rgb.getpixel((299, y)) for y in range(300)],
                "the outline must reach the preview's last column",
            )
            self.assertIn(
                TARGET_OUTLINE,
                [rgb.getpixel((x, 299)) for x in range(300)],
                "the outline must reach the preview's last row",
            )

    def test_a_target_on_the_shown_edge_keeps_its_ink_at_full_size(self) -> None:
        # The same target in a full-size preview: the outline lands on the
        # preview's last column and row, still visible.
        self.create(lambda path: _make_solid_png(path, width=800, height=800))
        self.edit(
            crop={"x": 100, "y": 100, "width": 600, "height": 600},
            targets={"edge": {"x": 699, "y": 699, "width": 1, "height": 1}},
        )
        output = self.tmp / "edge-full.png"
        result = _run_cli(
            "preview",
            str(self.project),
            str(output),
            "--max-width",
            "600",
            "--grid",
            "100000",
            "--targets",
            cwd=self.tmp,
        )
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        self.assertEqual(json.loads(result.stdout)["targets"], 1)
        with Image.open(output) as image:
            self.assertEqual(image.size, (600, 600))
            rgb = image.convert("RGB")
            self.assertIn(TARGET_OUTLINE, [rgb.getpixel((599, y)) for y in range(600)])
            self.assertIn(TARGET_OUTLINE, [rgb.getpixel((x, 599)) for x in range(600)])

    def test_a_disjoint_target_leaves_no_ink(self) -> None:
        self.create(lambda path: _make_solid_png(path, width=800, height=800))
        self.edit(
            crop={"x": 100, "y": 100, "width": 600, "height": 600},
            targets={"away": {"x": 750, "y": 750, "width": 10, "height": 10}},
        )
        output = self.tmp / "away.png"
        result = _run_cli(
            "preview",
            str(self.project),
            str(output),
            "--max-width",
            "300",
            "--grid",
            "100000",
            "--targets",
            cwd=self.tmp,
        )
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        self.assertEqual(json.loads(result.stdout)["targets"], 0)
        with Image.open(output) as image:
            rgb = image.convert("RGB")
            colors = {color for _, color in rgb.getcolors(maxcolors=rgb.width * rgb.height)}
            self.assertNotIn(TARGET_OUTLINE, colors)

    def test_without_the_flag_no_targets_key_and_no_outline(self) -> None:
        self.create(lambda path: _make_solid_png(path, width=40, height=60))
        self.edit(targets={"tall": {"x": 4, "y": 20, "width": 30, "height": 34}}, padding=4)
        output = self.tmp / "preview.png"
        result = _run_cli(
            "preview",
            str(self.project),
            str(output),
            "--max-width",
            "200",
            "--grid",
            "100000",
            cwd=self.tmp,
        )
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        self.assertNotIn("targets", json.loads(result.stdout))
        with Image.open(output) as image:
            self.assertEqual(image.getpixel((8, 57)), SOURCE_COLOR)

    def test_composition_mode_skips_targets_outside_the_canvas(self) -> None:
        self.create()
        self.edit(
            targets={
                "in": {"x": 10, "y": 8, "width": 10, "height": 6},
                "beyond-crop": {"x": 34, "y": 26, "width": 6, "height": 4},
            },
            crop={"x": 0, "y": 0, "width": 20, "height": 15},
        )
        output = self.tmp / "composition.png"
        result = _run_cli(
            "preview",
            str(self.project),
            str(output),
            "--grid",
            "100000",
            "--targets",
            cwd=self.tmp,
        )
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        self.assertEqual(json.loads(result.stdout)["targets"], 1)
        source = self.tmp / "source-mode.png"
        result = _run_cli(
            "preview",
            str(self.project),
            str(source),
            "--source",
            "--grid",
            "100000",
            "--targets",
            cwd=self.tmp,
        )
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        self.assertEqual(json.loads(result.stdout)["targets"], 2)


class TestTargetsFreeBaseline(TargetsFixture):
    """A recipe using none of the new fields stays byte-identical.

    The retained pair and preview were rendered by the pre-change tree
    (slices 1 to 5 merged) from this exact recipe and source fixture, so
    any drift the targets and capture change introduces in an old-field
    render or preview shows here first.
    """

    def test_rich_recipe_without_targets_matches_the_pre_change_baseline(self) -> None:
        image = self.tmp / "source.png"
        shutil.copyfile(BASELINE_DIR / "source.png", image)
        created = _run_cli(
            "create", str(image), str(self.project), "--brief", "baseline", cwd=self.tmp
        )
        self.assertEqual(created.returncode, 0, msg=created.stderr)
        (self.project / "recipe.json").write_bytes((BASELINE_DIR / "recipe.json").read_bytes())
        output = self.tmp / "baseline-fresh.png"
        result = _run_cli("render", str(self.project), str(output), cwd=self.tmp)
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        self.assertEqual(output.read_bytes(), (BASELINE_DIR / "baseline.png").read_bytes())
        self.assertEqual(
            output.with_suffix(".report.json").read_bytes(),
            (BASELINE_DIR / "baseline.report.json").read_bytes(),
        )
        preview = self.tmp / "preview-fresh.png"
        result = _run_cli(
            "preview", str(self.project), str(preview), "--max-width", "300", cwd=self.tmp
        )
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        self.assertEqual(preview.read_bytes(), (BASELINE_DIR / "preview.png").read_bytes())
        recipe = _read_json(self.project / "recipe.json")
        self.assertNotIn("targets", recipe)


if __name__ == "__main__":
    unittest.main()
