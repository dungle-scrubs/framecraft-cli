"""CLI subprocess tests for styles as data: named style files and presets.

A style is a JSON file a recipe names once; its values fill the recipe's
background, frame and spotlight treatment, and its named presets fill text
notes, arrows, badges and shapes. The oracles here are literal: hand-written
recipes that carry every expanded value by hand must render byte-identical
PNGs to preset-using recipes, a retained pre-change baseline must still
render byte-identical bytes, and every rejection names its own rule.
"""

from __future__ import annotations

import hashlib
import json
import shutil
import unittest

from PIL import Image

from tests.test_cli_subprocess import REPO, _read_json, _run_cli
from tests.test_spotlight_cli import SpotlightFixture

ASSETS = REPO / "framecraft" / "assets" / "styles"
BASELINE_DIR = REPO / "tests" / "data" / "slice3-baseline"

CROP = {"x": 0, "y": 0, "width": 400, "height": 300}
PADDING = {"top": 40, "right": 40, "bottom": 40, "left": 240}
REGIONS = [{"x": 60, "y": 40, "width": 120, "height": 90}]
# Every layer a style can influence, so a wrong merge shows up in pixels.
REPLACEABLE = ("background", "frame", "spotlight", "texts", "arrows", "badges", "shapes", "style")


def _make_solid_png(path, width=400, height=300, color=(120, 140, 160)):
    Image.new("RGB", (width, height), color).save(path, "PNG")


def _sha256_file(path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


# The Studio values every hand-written oracle below relies on, transcribed
# from the bundled asset itself so a drifted file fails the test, not the
# oracle.
STUDIO = json.loads((ASSETS / "studio.json").read_text())


def _studio_layers() -> dict:
    """One complete composition that exercises every Studio preset."""
    return {
        "crop": CROP,
        "padding": PADDING,
        "spotlight": {"regions": REGIONS},
        "texts": [
            {"text": "ONE VIEW", "at": {"x": -220, "y": 30}, "preset": "eyebrow"},
            {"text": "Ship the page", "at": {"x": -220, "y": 70}, "preset": "headline"},
            {"text": "one complete interaction", "at": {"x": -220, "y": 190}, "preset": "subhead"},
            {"text": "DEPLOY", "at": {"x": -220, "y": 240}, "preset": "note_label"},
        ],
        "arrows": [
            {"tail": {"x": 340, "y": 260}, "tip": {"x": 240, "y": 130}, "style": "default"},
            {
                "tail": {"x": 330, "y": 280},
                "tip": {"x": 220, "y": 150},
                "style": {"preset": "secondary", "bend": 40},
            },
        ],
        "badges": [{"text": "1", "at": {"x": -180, "y": 300}, "preset": "step"}],
        "shapes": [
            {"x": 60, "y": 40, "width": 120, "height": 90, "preset": "focus"},
            {"x": 90, "y": 60, "width": 60, "height": 40, "preset": "key"},
        ],
    }


def _hand_written_studio(scale: float = 1.0) -> dict:
    """The same composition with every Studio value written out by hand.

    Integer pixel fields carry the scaled integer (the expansion rounds
    half up before the parser ever sees them); float fields carry the
    exact product.
    """

    def ipx(value: int) -> int:
        return value if scale == 1 else int(value * scale + 0.5)

    def fpx(value: int | float) -> int | float:
        return value if scale == 1 else value * scale

    texts = STUDIO["texts"]
    arrows = STUDIO["arrows"]
    badges = STUDIO["badges"]
    shapes = STUDIO["shapes"]

    def scaled_style(preset: dict) -> dict:
        return {
            key: preset[key] if key in ("template", "color") else fpx(preset[key])
            for key in (
                "template",
                "color",
                "shaft_width",
                "head_size",
                "bend",
                "rounding",
                "border_width",
                "glow_sigma",
            )
        }

    return {
        "crop": CROP,
        "padding": PADDING,
        "background": STUDIO["background"],
        "frame": {
            "corner_radius": ipx(STUDIO["frame"]["corner_radius"]),
            "shadow": {
                "offset_x": STUDIO["frame"]["shadow"]["offset_x"],
                "offset_y": ipx(STUDIO["frame"]["shadow"]["offset_y"]),
                "blur": fpx(STUDIO["frame"]["shadow"]["blur"]),
                "color": STUDIO["frame"]["shadow"]["color"],
                "opacity": STUDIO["frame"]["shadow"]["opacity"],
            },
        },
        "spotlight": {
            "opacity": STUDIO["spotlight"]["opacity"],
            "color": STUDIO["spotlight"]["color"],
            "regions": REGIONS,
        },
        "texts": [
            {
                "text": "ONE VIEW",
                "at": {"x": -220, "y": 30},
                **{k: v for k, v in texts["eyebrow"].items() if k not in ("size", "tracking")},
                "size": ipx(texts["eyebrow"]["size"]),
                "tracking": fpx(texts["eyebrow"]["tracking"]),
            },
            {
                "text": "Ship the page",
                "at": {"x": -220, "y": 70},
                **{k: v for k, v in texts["headline"].items() if k != "size"},
                "size": ipx(texts["headline"]["size"]),
            },
            {
                "text": "one complete interaction",
                "at": {"x": -220, "y": 190},
                **{k: v for k, v in texts["subhead"].items() if k != "size"},
                "size": ipx(texts["subhead"]["size"]),
            },
            {
                "text": "DEPLOY",
                "at": {"x": -220, "y": 240},
                **{k: v for k, v in texts["note_label"].items() if k not in ("size", "tracking")},
                "size": ipx(texts["note_label"]["size"]),
                "tracking": fpx(texts["note_label"]["tracking"]),
            },
        ],
        "arrows": [
            {
                "tail": {"x": 340, "y": 260},
                "tip": {"x": 240, "y": 130},
                "style": scaled_style(arrows["default"]),
            },
            {
                "tail": {"x": 330, "y": 280},
                "tip": {"x": 220, "y": 150},
                "style": {**scaled_style(arrows["secondary"]), "bend": 40},
            },
        ],
        "badges": [
            {
                "text": "1",
                "at": {"x": -180, "y": 300},
                **{k: v for k, v in badges["step"].items() if k != "diameter"},
                "diameter": ipx(badges["step"]["diameter"]),
            }
        ],
        "shapes": [
            {
                "x": 60,
                "y": 40,
                "width": 120,
                "height": 90,
                **{k: v for k, v in shapes["focus"].items() if k != "corner_radius"},
                "corner_radius": ipx(shapes["focus"]["corner_radius"]),
                "stroke": {
                    "color": shapes["focus"]["stroke"]["color"],
                    "width": ipx(shapes["focus"]["stroke"]["width"]),
                },
            },
            {"x": 90, "y": 60, "width": 60, "height": 40, **shapes["key"]},
        ],
    }


# A custom project style whose values probe every rounding and clamp rule:
# at scale 0.25 each integer field lands on a half or below its minimum.
PROBES = {
    "version": 1,
    "name": "probes",
    "background": "#101418",
    "frame": {
        "corner_radius": 18,
        "shadow": {
            "offset_x": -3,
            "offset_y": 10,
            "blur": 12,
            "color": "#000000",
            "opacity": 0.5,
        },
    },
    "spotlight": {"opacity": 0.3, "blur_radius": 4},
    "texts": {
        "tiny": {
            "font": "hand",
            "size": 21,
            "weight": 400,
            "color": "#B01822",
            "line_height": 1.1,
            "tracking": 2,
            "glow": {"color": "#FFC440", "radius": 5},
            "plate": {"color": "#1E1A16", "padding": 3, "corner_radius": 3},
            "underline": {"color": "#E5484D", "width": 3, "style": "wave"},
        }
    },
    "arrows": {
        "default": {
            "template": "tapered-v1",
            "color": "#E5484D",
            "shaft_width": 9,
            "head_size": 27,
            "bend": 8,
            "rounding": 2,
            "border_width": 3,
            "glow_sigma": 2,
        }
    },
    "badges": {
        "step": {
            "diameter": 30,
            "color": "#E4572E",
            "text_color": "#FFFFFF",
            "font": "sans",
            "weight": 700,
            "border": {"color": "#1E1A16", "width": 4},
        }
    },
    "shapes": {
        "focus": {"type": "rect", "corner_radius": 10, "stroke": {"color": "#E4572E", "width": 3}}
    },
}

# The probes style at scale 0.25, computed by hand from the settled rules:
# integer fields round half up (floor of value + 0.5) and never fall below
# their recipe minimum; float fields scale unchanged.
PROBES_QUARTER = {
    "background": "#101418",
    "frame": {
        "corner_radius": 5,  # 4.5 rounds half up to 5
        "shadow": {
            "offset_x": -1,  # -0.75 rounds half up to -1
            "offset_y": 3,  # 2.5 rounds half up to 3
            "blur": 3.0,  # float: 12 * 0.25
            "color": "#000000",
            "opacity": 0.5,
        },
    },
    "spotlight": {"opacity": 0.3, "blur_radius": 1.0},
    "texts": {
        "tiny": {
            "font": "hand",
            "size": 6,  # 5.25 rounds to 5, clamped up to the minimum 6
            "weight": 400,
            "color": "#B01822",
            "line_height": 1.1,
            "tracking": 0.5,  # float: 2 * 0.25
            "glow": {"color": "#FFC440", "radius": 1.25},  # float: 5 * 0.25
            "plate": {"color": "#1E1A16", "padding": 1, "corner_radius": 1},  # 0.75 -> 1
            "underline": {"color": "#E5484D", "width": 1, "style": "wave"},  # 0.75 -> 1
        }
    },
    "arrows": {
        "default": {
            "template": "tapered-v1",
            "color": "#E5484D",
            "shaft_width": 2.25,
            "head_size": 6.75,
            "bend": 2.0,
            "rounding": 0.5,
            "border_width": 0.75,
            "glow_sigma": 0.5,
        }
    },
    "badges": {
        "step": {
            "diameter": 12,  # 7.5 rounds to 8, clamped up to the minimum 12
            "color": "#E4572E",
            "text_color": "#FFFFFF",
            "font": "sans",
            "weight": 700,
            "border": {"color": "#1E1A16", "width": 1},  # 1.0
        }
    },
    "shapes": {
        "focus": {
            "type": "rect",
            "corner_radius": 3,  # 2.5 rounds half up to 3
            "stroke": {"color": "#E4572E", "width": 1},  # 0.75 -> 1
        }
    },
}


class StylesFixture(SpotlightFixture):
    def apply_layers(self, style: object | None, **layers) -> None:
        """Replace every influenced layer wholesale, so a style may supply
        the background a create wrote and a hand-written recipe may drop
        the style line entirely."""

        recipe = _read_json(self.project / "recipe.json")
        for key in REPLACEABLE:
            recipe.pop(key, None)
        recipe.update(layers)
        if style is not None:
            recipe["style"] = style
        (self.project / "recipe.json").write_text(json.dumps(recipe))

    def assert_equivalent_render(self, styled: dict, plain: dict) -> None:
        """Two renders of the same expanded values share every report field
        except the ones that name the authored bytes: the style facts and
        the authored recipe's own hash."""

        self.assertIn("style", styled)
        self.assertNotIn("style", plain)
        self.assertNotEqual(styled["recipe_sha256"], plain["recipe_sha256"])
        styled.pop("style")
        styled.pop("recipe_sha256")
        plain.pop("recipe_sha256")
        self.assertEqual(styled, plain)

    def write_project_style(self, name: str, document: dict | str) -> None:
        (self.project / "styles").mkdir(exist_ok=True)
        body = document if isinstance(document, str) else json.dumps(document, indent=2) + "\n"
        (self.project / "styles" / f"{name}.json").write_text(body)

    def _reject(self, word: str) -> None:
        result, output = self.render()
        self.assert_rejected(result, output, word)


class TestBundledStylesExpandAndRender(StylesFixture):
    """Each bundled style's values reach every layer it defines."""

    def _style_layers(self, style: str) -> dict:
        text_preset = {
            "marker": "headline",
            "editorial": "headline",
            "midnight": "headline",
            "studio": "eyebrow",
        }[style]
        note_preset = {
            "marker": "note",
            "editorial": "note_body",
            "midnight": "note",
            "studio": "note_body",
        }[style]
        layers = {
            "crop": CROP,
            "padding": PADDING,
            "spotlight": {"regions": REGIONS},
            "texts": [
                {"text": "Headline", "at": {"x": -220, "y": 40}, "preset": text_preset},
                {"text": "A note", "at": {"x": -220, "y": 250}, "preset": note_preset},
            ],
            "arrows": [
                {"tail": {"x": 340, "y": 260}, "tip": {"x": 240, "y": 130}, "style": "default"}
            ],
        }
        if style == "studio":
            layers["badges"] = [{"text": "1", "at": {"x": -180, "y": 300}, "preset": "step"}]
            layers["shapes"] = [{"x": 60, "y": 40, "width": 120, "height": 90, "preset": "focus"}]
        return layers

    def test_each_bundled_style_expands_and_renders(self) -> None:
        self.create(_make_solid_png)
        for style in ("editorial", "marker", "midnight", "studio"):
            with self.subTest(style=style):
                self.apply_layers(style, **self._style_layers(style))
                result, output = self.render(f"{style}.png")
                self.assertEqual(result.returncode, 0, msg=result.stderr)
                report = _read_json(output.with_suffix(".report.json"))
                self.assertEqual(
                    report["style"],
                    {
                        "name": style,
                        "scale": 1,
                        "origin": "bundled",
                        "sha256": _sha256_file(ASSETS / f"{style}.json"),
                    },
                )
                # The style supplied the background, frame and spotlight
                # treatment the recipe omitted.
                document = json.loads((ASSETS / f"{style}.json").read_text())
                self.assertEqual(report["background"], document["background"])
                self.assertIn("frame", report)
                self.assertIn("opacity", report["spotlight"])

    def test_studio_presets_render_byte_identical_to_hand_written_values(self) -> None:
        self.create(_make_solid_png)
        self.apply_layers("studio", **_studio_layers())
        result, styled = self.render("styled.png")
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        self.apply_layers(None, **_hand_written_studio())
        result, hand = self.render("hand.png")
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        self.assertEqual(styled.read_bytes(), hand.read_bytes())
        self.assert_equivalent_render(
            _read_json(styled.with_suffix(".report.json")),
            _read_json(hand.with_suffix(".report.json")),
        )

    def test_recipe_fields_win_over_the_style(self) -> None:
        self.create(_make_solid_png)
        self.apply_layers(
            "studio",
            crop=CROP,
            padding=PADDING,
            background="#123456",
            frame={"corner_radius": 8},
            spotlight={"opacity": 0.1, "regions": REGIONS},
            texts=[
                {
                    "text": "ONE VIEW",
                    "at": {"x": -220, "y": 30},
                    "preset": "eyebrow",
                    "color": "#00AA33",
                    "size": 30,
                }
            ],
        )
        result, output = self.render()
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        report = _read_json(output.with_suffix(".report.json"))
        self.assertEqual(report["background"], "#123456")
        # Field-wise frame merge: the recipe's radius wins, the style's
        # shadow fills in what the recipe omitted.
        self.assertEqual(report["frame"]["corner_radius"], 8)
        self.assertEqual(report["frame"]["shadow"]["offset_y"], 18)
        self.assertEqual(report["spotlight"]["opacity"], 0.1)
        self.assertEqual(report["spotlight"]["color"], "#FFFFFF")
        entry = report["texts"][0]
        self.assertEqual(entry["size"], 30)
        self.assertEqual(entry["color"], "#00AA33")
        self.assertEqual(entry["font"], "mono")

    def test_spotlight_without_a_recipe_spotlight_gets_none(self) -> None:
        self.create(_make_solid_png)
        layers = _studio_layers()
        layers.pop("spotlight")
        self.apply_layers("studio", **layers)
        result, output = self.render()
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        report = _read_json(output.with_suffix(".report.json"))
        self.assertNotIn("spotlight", report)

    def test_entry_fields_override_preset_fields_shallowly(self) -> None:
        self.create(_make_solid_png)
        self.apply_layers(
            "studio",
            crop=CROP,
            padding=PADDING,
            texts=[
                {
                    "text": "Deep note",
                    "at": {"x": -220, "y": 40},
                    "preset": "note_body",
                    "color": "#0B7285",
                    # The entry's glow replaces the preset's glow wholly;
                    # fields inside it do not merge per key.
                    "glow": {"color": "#FFC440", "radius": 6},
                }
            ],
        )
        result, output = self.render()
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        entry = _read_json(output.with_suffix(".report.json"))["texts"][0]
        self.assertEqual(entry["color"], "#0B7285")
        self.assertEqual(entry["glow"], {"color": "#FFC440", "radius": 6.0})
        self.assertEqual(entry["font"], "sans")  # untouched preset default
        self.assertEqual(entry["size"], 24)  # untouched preset default

    def test_arrow_preset_string_and_preset_plus_overrides(self) -> None:
        self.create(_make_solid_png)
        self.apply_layers(
            "studio",
            crop=CROP,
            padding=PADDING,
            spotlight={"regions": REGIONS},
            arrows=[
                {
                    "tail": {"x": 340, "y": 260},
                    "tip": {"x": 240, "y": 130},
                    "style": "default",
                },
                {
                    "tail": {"x": 330, "y": 280},
                    "tip": {"x": 220, "y": 150},
                    "style": {"preset": "default", "bend": 60, "border_width": 2},
                },
            ],
        )
        result, output = self.render()
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        report = _read_json(output.with_suffix(".report.json"))
        self.assertEqual(
            {k: v for k, v in report["arrows"][0]["style"].items() if k != "template_sha256"},
            {
                "template": "tapered-v1",
                "color": "#E4572E",
                "shaft_width": 14.0,
                "head_size": 42.0,
                "bend": 0.0,
                "rounding": 3.0,
                "border_width": 0.0,
                "glow_sigma": 0.0,
            },
        )
        self.assertEqual(report["arrows"][1]["style"]["bend"], 60.0)
        self.assertEqual(report["arrows"][1]["style"]["border_width"], 2.0)
        self.assertEqual(report["arrows"][1]["style"]["color"], "#E4572E")

    def test_an_explicit_style_object_still_works_without_a_preset(self) -> None:
        self.create(_make_solid_png)
        self.apply_layers(
            "studio",
            crop=CROP,
            padding=PADDING,
            arrows=[
                {
                    "tail": {"x": 340, "y": 260},
                    "tip": {"x": 240, "y": 130},
                    "style": {
                        "template": "tapered-v1",
                        "color": "#2E5AAC",
                        "shaft_width": 10,
                        "head_size": 30,
                        "bend": 0,
                        "rounding": 2,
                        "border_width": 0,
                        "glow_sigma": 0,
                    },
                }
            ],
        )
        result, output = self.render()
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        entry = _read_json(output.with_suffix(".report.json"))["arrows"][0]
        self.assertEqual(entry["style"]["color"], "#2E5AAC")
        self.assertEqual(entry["style"]["head_size"], 30.0)


class TestStyleScale(StylesFixture):
    def test_half_scale_matches_the_hand_written_halves(self) -> None:
        self.create(_make_solid_png)
        self.apply_layers({"name": "studio", "scale": 0.5}, **_studio_layers())
        result, scaled = self.render("scaled.png")
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        self.apply_layers(None, **_hand_written_studio(scale=0.5))
        result, hand = self.render("hand.png")
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        self.assertEqual(scaled.read_bytes(), hand.read_bytes())
        scaled_report = _read_json(scaled.with_suffix(".report.json"))
        hand_report = _read_json(hand.with_suffix(".report.json"))
        self.assertEqual(scaled_report["style"]["scale"], 0.5)
        self.assert_equivalent_render(scaled_report, hand_report)
        self.assertEqual(scaled_report["texts"][0]["size"], 11)
        self.assertEqual(scaled_report["frame"]["corner_radius"], 8)

    def test_quarter_scale_rounds_half_up_and_clamps_at_minimums(self) -> None:
        self.create(_make_solid_png)
        self.write_project_style("probes", PROBES)
        self.apply_layers(
            {"name": "probes", "scale": 0.25},
            crop=CROP,
            padding=PADDING,
            spotlight={"regions": REGIONS},
            texts=[{"text": "tiny", "at": {"x": -220, "y": 40}, "preset": "tiny"}],
            arrows=[
                {"tail": {"x": 340, "y": 260}, "tip": {"x": 240, "y": 130}, "style": "default"}
            ],
            badges=[{"text": "1", "at": {"x": -180, "y": 300}, "preset": "step"}],
            shapes=[{"x": 60, "y": 40, "width": 120, "height": 90, "preset": "focus"}],
        )
        result, scaled = self.render("scaled.png")
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        # The same recipe hand-written with the quarter values renders
        # byte-identical bytes and an identical report (minus the style
        # facts, which only the naming recipe carries).
        self.apply_layers(
            None,
            crop=CROP,
            padding=PADDING,
            background=PROBES_QUARTER["background"],
            frame=PROBES_QUARTER["frame"],
            spotlight={**PROBES_QUARTER["spotlight"], "regions": REGIONS},
            texts=[{"text": "tiny", "at": {"x": -220, "y": 40}, **PROBES_QUARTER["texts"]["tiny"]}],
            arrows=[
                {
                    "tail": {"x": 340, "y": 260},
                    "tip": {"x": 240, "y": 130},
                    "style": PROBES_QUARTER["arrows"]["default"],
                }
            ],
            badges=[{"text": "1", "at": {"x": -180, "y": 300}, **PROBES_QUARTER["badges"]["step"]}],
            shapes=[
                {
                    "x": 60,
                    "y": 40,
                    "width": 120,
                    "height": 90,
                    **PROBES_QUARTER["shapes"]["focus"],
                }
            ],
        )
        result, hand = self.render("hand.png")
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        self.assertEqual(scaled.read_bytes(), hand.read_bytes())
        scaled_report = _read_json(scaled.with_suffix(".report.json"))
        self.assert_equivalent_render(scaled_report, _read_json(hand.with_suffix(".report.json")))
        self.assertEqual(scaled_report["texts"][0]["size"], 6)
        self.assertEqual(scaled_report["frame"]["shadow"]["offset_x"], -1)
        self.assertEqual(scaled_report["badges"][0]["diameter"], 12)

    def test_scale_of_four_is_admitted(self) -> None:
        self.create(_make_solid_png)
        self.write_project_style("probes", PROBES)
        self.apply_layers({"name": "probes", "scale": 4}, crop=CROP, padding=0)
        result, output = self.render()
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        report = _read_json(output.with_suffix(".report.json"))
        self.assertEqual(report["style"]["scale"], 4)
        self.assertEqual(report["frame"]["shadow"]["blur"], 48.0)


class TestProjectStyles(StylesFixture):
    def test_project_style_overrides_the_bundled_style_of_the_same_name(self) -> None:
        self.create(_make_solid_png)
        bundled = json.loads((ASSETS / "studio.json").read_text())
        bundled["frame"]["shadow"]["color"] = "#101010"
        self.write_project_style("studio", bundled)
        self.apply_layers("studio", crop=CROP, padding=PADDING)
        result, output = self.render()
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        report = _read_json(output.with_suffix(".report.json"))
        self.assertEqual(
            report["style"],
            {
                "name": "studio",
                "scale": 1,
                "origin": "project",
                "sha256": _sha256_file(self.project / "styles" / "studio.json"),
            },
        )
        self.assertEqual(report["frame"]["shadow"]["color"], "#101010")

    def test_a_new_project_style_name_resolves_from_the_project(self) -> None:
        self.create(_make_solid_png)
        self.write_project_style("probes", PROBES)
        self.apply_layers("probes", crop=CROP, padding=PADDING)
        result, output = self.render()
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        report = _read_json(output.with_suffix(".report.json"))
        self.assertEqual(report["style"]["origin"], "project")
        self.assertEqual(report["background"], "#101418")

    def test_a_broken_project_style_of_a_bundled_name_is_reported_not_bundled(self) -> None:
        self.create(_make_solid_png)
        self.write_project_style("studio", "{not json")
        self.apply_layers("studio", crop=CROP, padding=PADDING)
        result, output = self.render()
        self.assert_rejected(result, output, "style file is not valid JSON")


class TestStyleRejections(StylesFixture):
    def test_unknown_style_name_rejects_with_the_resolution_message(self) -> None:
        self.create(_make_solid_png)
        self.apply_layers("nope", **_studio_layers())
        self._reject('style "nope" not found in PROJECT/styles or the bundled styles')

    def test_style_name_must_match_the_preset_pattern(self) -> None:
        self.create(_make_solid_png)
        self.apply_layers("Bad Name", **_studio_layers())
        self._reject("style.name must be 1 through 40 characters")

    def test_style_reference_object_rules(self) -> None:
        self.create(_make_solid_png)
        cases = [
            ({}, "style.name must be"),
            ({"name": "studio", "scale_extra": 1}, "style has unknown fields"),
            ({"name": "studio", "scale": 0.2}, "style.scale must be a finite number"),
            ({"name": "studio", "scale": 4.5}, "style.scale must be a finite number"),
            ({"name": "studio", "scale": True}, "style.scale must be a finite number"),
            ({"name": "studio", "scale": "0.5"}, "style.scale must be a finite number"),
            (5, 'style must be a style name string or an object with "name"'),
            (["studio"], 'style must be a style name string or an object with "name"'),
        ]
        for style_value, word in cases:
            with self.subTest(style=style_value):
                self.apply_layers(style_value, **_studio_layers())
                self._reject(word)

    def test_unknown_preset_rejects_with_the_entry_path(self) -> None:
        self.create(_make_solid_png)
        layers = _studio_layers()
        layers["texts"] = [
            {"text": "A", "at": {"x": -220, "y": 40}, "preset": "note_body"},
            {"text": "B", "at": {"x": -220, "y": 120}, "preset": "note_title"},
            {"text": "C", "at": {"x": -220, "y": 200}, "preset": "no_such_preset"},
        ]
        self.apply_layers("studio", **layers)
        self._reject('texts[2].preset "no_such_preset" is not defined by style "studio"')

    def test_unknown_arrow_preset_rejects_in_both_forms(self) -> None:
        self.create(_make_solid_png)
        layers = _studio_layers()
        layers["arrows"] = [
            {
                "tail": {"x": 340, "y": 260},
                "tip": {"x": 240, "y": 130},
                "style": "no_such_preset",
            }
        ]
        self.apply_layers("studio", **layers)
        self._reject('arrows[0].style "no_such_preset" is not defined by style "studio"')
        layers["arrows"] = [
            {
                "tail": {"x": 340, "y": 260},
                "tip": {"x": 240, "y": 130},
                "style": {"preset": "no_such_preset"},
            }
        ]
        self.apply_layers("studio", **layers)
        self._reject('arrows[0].style.preset "no_such_preset" is not defined by style "studio"')

    def test_a_preset_without_a_style_rejects(self) -> None:
        self.create(_make_solid_png)
        self.apply_layers(None, **_studio_layers())
        self._reject('texts[0].preset "eyebrow" requires a recipe style')

    def test_an_arrow_preset_without_a_style_rejects(self) -> None:
        self.create(_make_solid_png)
        self.apply_layers(
            None,
            crop=CROP,
            padding=PADDING,
            arrows=[
                {
                    "tail": {"x": 340, "y": 260},
                    "tip": {"x": 240, "y": 130},
                    "style": {"preset": "default"},
                }
            ],
        )
        self._reject('arrows[0].style.preset "default" requires a recipe style')
        self.apply_layers(
            None,
            crop=CROP,
            padding=PADDING,
            arrows=[
                {
                    "tail": {"x": 340, "y": 260},
                    "tip": {"x": 240, "y": 130},
                    "style": "default",
                }
            ],
        )
        self._reject('arrows[0].style "default" requires a recipe style')

    def test_project_style_file_must_declare_its_own_name(self) -> None:
        self.create(_make_solid_png)
        document = dict(PROBES)
        document["name"] = "other"
        self.write_project_style("probes", document)
        self.apply_layers("probes", crop=CROP, padding=PADDING)
        self._reject('style "probes" is defined by a file declaring name "other"')


class TestStyleFileStructure(StylesFixture):
    def test_structural_rejections_of_a_style_file(self) -> None:
        self.create(_make_solid_png)
        cases = [
            ("{not json", "style file is not valid JSON"),
            ("[]", "style file must be a JSON object"),
            (
                json.dumps({"version": 1, "name": "probes", "extra": 1}),
                "style file has unknown fields",
            ),
            (
                json.dumps({"version": 2, "name": "probes"}),
                "style.version must be 1",
            ),
            (
                json.dumps({"version": 1, "name": 5}),
                "style.name must be a string",
            ),
            (
                json.dumps({"version": 1, "name": "probes", "texts": []}),
                "style.texts must be a JSON object of presets",
            ),
            (
                json.dumps(
                    {"version": 1, "name": "probes", "texts": {"Bad Name": {"font": "sans"}}}
                ),
                "style.texts preset name",
            ),
            (
                json.dumps({"version": 1, "name": "probes", "texts": {"note": 5}}),
                "style.texts.note must be a JSON object",
            ),
            (
                json.dumps(
                    {
                        "version": 1,
                        "name": "probes",
                        "frame": {"corner_radius": 4, "chrome": {"style": "browser"}},
                    }
                ),
                "style.frame has unknown fields",
            ),
            (
                json.dumps(
                    {"version": 1, "name": "probes", "spotlight": {"opacity": 0.3, "regions": []}}
                ),
                "style.spotlight has unknown fields",
            ),
        ]
        for document, word in cases:
            with self.subTest(document=document):
                self.write_project_style("probes", document)
                self.apply_layers("probes", crop=CROP, padding=PADDING)
                self._reject(word)

    def test_position_and_content_fields_reject_in_every_preset_layer(self) -> None:
        self.create(_make_solid_png)
        cases = [
            (
                "texts",
                {"font": "sans", "size": 20, "weight": 400, "color": "#111111", "text": "no"},
            ),
            (
                "texts",
                {
                    "font": "sans",
                    "size": 20,
                    "weight": 400,
                    "color": "#111111",
                    "at": {"x": 1, "y": 1},
                },
            ),
            ("arrows", {"template": "tapered-v1", "color": "#111111", "tail": {"x": 1, "y": 1}}),
            ("arrows", {"template": "tapered-v1", "color": "#111111", "tip": {"x": 1, "y": 1}}),
            ("badges", {"diameter": 20, "text": "1"}),
            ("shapes", {"type": "rect", "x": 1, "y": 1, "width": 4, "height": 4}),
            ("shapes", {"type": "rect", "width": 4, "height": 4, "tail": {"x": 1, "y": 1}}),
        ]
        for layer, entry in cases:
            with self.subTest(layer=layer, entry=entry):
                self.write_project_style(
                    "probes", json.dumps({"version": 1, "name": "probes", layer: {"probe": entry}})
                )
                self.apply_layers("probes", crop=CROP, padding=PADDING)
                self._reject("forbidden position or content fields")

    def test_an_oversized_style_file_rejects(self) -> None:
        self.create(_make_solid_png)
        self.write_project_style(
            "probes", json.dumps({"version": 1, "name": "probes", "background": "#" + "0" * 66000})
        )
        self.apply_layers("probes", crop=CROP, padding=PADDING)
        self._reject("style file exceeds")

    def test_a_style_value_the_parser_rejects_keeps_its_own_message(self) -> None:
        self.create(_make_solid_png)
        self.write_project_style(
            "probes",
            json.dumps(
                {
                    "version": 1,
                    "name": "probes",
                    "background": "#101418",
                    "texts": {"note": {"font": "sans", "size": 20, "weight": 400, "color": "blue"}},
                }
            ),
        )
        self.apply_layers(
            "probes",
            crop=CROP,
            padding=PADDING,
            texts=[{"text": "note", "at": {"x": -220, "y": 40}, "preset": "note"}],
        )
        self._reject("texts[0].color must be a six-digit #RRGGBB string")


class TestStylesCommand(StylesFixture):
    def test_styles_lists_every_bundled_style_sorted_by_name(self) -> None:
        result = _run_cli("styles", cwd=self.tmp)
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        self.assertEqual(
            json.loads(result.stdout),
            {
                "styles": [
                    {
                        "name": "editorial",
                        "presets": {
                            "texts": ["headline", "note_body", "note_title"],
                            "arrows": ["default"],
                            "badges": [],
                            "shapes": [],
                        },
                    },
                    {
                        "name": "marker",
                        "presets": {
                            "texts": ["headline", "note"],
                            "arrows": ["default"],
                            "badges": [],
                            "shapes": [],
                        },
                    },
                    {
                        "name": "midnight",
                        "presets": {
                            "texts": ["headline", "note"],
                            "arrows": ["default"],
                            "badges": [],
                            "shapes": [],
                        },
                    },
                    {
                        "name": "studio",
                        "presets": {
                            "texts": [
                                "eyebrow",
                                "headline",
                                "note_body",
                                "note_label",
                                "note_title",
                                "subhead",
                            ],
                            "arrows": ["default", "secondary"],
                            "badges": ["step"],
                            "shapes": ["focus", "key"],
                        },
                    },
                ]
            },
        )

    def test_styles_name_prints_the_bundled_object_unchanged(self) -> None:
        result = _run_cli("styles", "studio", cwd=self.tmp)
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        self.assertEqual(
            json.loads(result.stdout), json.loads((ASSETS / "studio.json").read_text())
        )
        # The printed object is a usable project style file as-is.
        self.create(_make_solid_png)
        self.write_project_style("studio", result.stdout)
        self.apply_layers("studio", crop=CROP, padding=PADDING)
        rendered, output = self.render()
        self.assertEqual(rendered.returncode, 0, msg=rendered.stderr)
        report = _read_json(output.with_suffix(".report.json"))
        self.assertEqual(report["style"]["origin"], "project")

    def test_styles_unknown_name_exits_two(self) -> None:
        result = _run_cli("styles", "nope", cwd=self.tmp)
        self.assertEqual(result.returncode, 2)
        self.assertEqual(result.stdout, "")
        self.assertIn("not found", result.stderr)
        self.assertNotIn("Traceback", result.stderr)


class TestValidateExpanded(StylesFixture):
    def test_expanded_adds_the_recipe_the_parser_accepted(self) -> None:
        self.create(_make_solid_png)
        self.apply_layers("studio", **_studio_layers())
        result = _run_cli("validate", str(self.project), "--expanded", cwd=self.tmp)
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        facts = json.loads(result.stdout)
        self.assertEqual(
            list(facts), ["valid", "source_size", "canvas", "pane", "output_size", "recipe"]
        )
        recipe = facts["recipe"]
        self.assertNotIn("style", recipe)
        self.assertNotIn("preset", json.dumps(recipe))
        self.assertEqual(recipe["background"], STUDIO["background"])
        self.assertEqual(recipe["texts"][0]["font"], "mono")
        self.assertEqual(
            recipe["arrows"][1]["style"],
            {**STUDIO["arrows"]["secondary"], "bend": 40},
        )

    def test_expanded_of_a_style_free_recipe_is_the_recipe_itself(self) -> None:
        self.create(_make_solid_png)
        self.apply_layers(None, **_hand_written_studio())
        result = _run_cli("validate", str(self.project), "--expanded", cwd=self.tmp)
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        facts = json.loads(result.stdout)
        self.assertEqual(facts["recipe"], _read_json(self.project / "recipe.json"))

    def test_validate_without_the_flag_keeps_its_shape(self) -> None:
        self.create(_make_solid_png)
        self.apply_layers("studio", **_studio_layers())
        result = _run_cli("validate", str(self.project), cwd=self.tmp)
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        self.assertNotIn("recipe", json.loads(result.stdout))


class TestCreateWithStyle(StylesFixture):
    def test_create_style_names_the_bundled_style_and_changes_nothing_else(self) -> None:
        image = self.tmp / "shot.png"
        _make_solid_png(image)
        result = _run_cli(
            "create",
            str(image),
            str(self.project),
            "--brief",
            "styled project",
            "--style",
            "studio",
            cwd=self.tmp,
        )
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        printed = json.loads(result.stdout)
        recipe = _read_json(self.project / "recipe.json")
        self.assertEqual(printed, recipe)
        self.assertEqual(recipe["style"], "studio")
        self.assertEqual(recipe["background"], "#FFFFFF")
        self.assertEqual(recipe["padding"], 0)
        self.assertEqual(recipe["crop"], {"x": 0, "y": 0, "width": 400, "height": 300})

    def test_created_recipe_renders_and_survives_removing_the_style_line(self) -> None:
        image = self.tmp / "shot.png"
        _make_solid_png(image)
        result = _run_cli(
            "create",
            str(image),
            str(self.project),
            "--brief",
            "styled project",
            "--style",
            "studio",
            cwd=self.tmp,
        )
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        rendered, output = self.render()
        self.assertEqual(rendered.returncode, 0, msg=rendered.stderr)
        self.assertEqual(
            _read_json(output.with_suffix(".report.json"))["style"]["origin"], "bundled"
        )
        recipe = _read_json(self.project / "recipe.json")
        recipe.pop("style")
        (self.project / "recipe.json").write_text(json.dumps(recipe))
        checked = _run_cli("validate", str(self.project), cwd=self.tmp)
        self.assertEqual(checked.returncode, 0, msg=checked.stderr)

    def test_create_with_unknown_style_exits_two_without_a_project(self) -> None:
        image = self.tmp / "shot.png"
        _make_solid_png(image)
        result = _run_cli(
            "create", str(image), str(self.project), "--brief", "x", "--style", "nope", cwd=self.tmp
        )
        self.assertEqual(result.returncode, 2)
        self.assertIn("not found", result.stderr)
        self.assertFalse(self.project.exists())


class TestStyleFreeBaseline(StylesFixture):
    """A recipe without style and without preset stays byte-identical."""

    def test_rich_style_free_recipe_matches_the_pre_change_baseline(self) -> None:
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
        recipe = _read_json(self.project / "recipe.json")
        self.assertNotIn("style", recipe)
        self.assertNotIn("preset", json.dumps(recipe))


if __name__ == "__main__":
    unittest.main()
