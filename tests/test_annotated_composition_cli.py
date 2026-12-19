"""End-to-end composition test: annotated article image through the real CLI.

One recipe exercises every new layer together - per-side padding, gradient
background, frame radius and shadow, two canvas arrows, and texts with
glow, plate and wave underline - and asserts the documented facts: output
geometry from the padding arithmetic, the pane anchoring from the
source-to-canvas mapping, the shadow darkening below the pane, canvas
arrow ink inside the margin, the plate color at its box, and glow color
around text. A legacy-only recipe from the same source renders
byte-identically to an independent plain project, proving the new layers
change nothing until asked for.
"""

from __future__ import annotations

import json
import unittest

from PIL import Image

from tests.test_cli_subprocess import _read_json, _run_cli
from tests.test_spotlight_cli import SpotlightFixture

GR = (110, 120, 130)
PLATE = (176, 24, 34)
SHADOW = (0, 0, 0)


def _make_feature_png(path, width=160, height=120):
    """Gray canvas with a white control band, so the pane is recognizable."""
    img = Image.new("RGB", (width, height), GR)
    for y in range(50, 70):
        for x in range(60, 110):
            img.putpixel((x, y), (255, 255, 255))
    img.save(path, "PNG")


class TestAnnotatedComposition(SpotlightFixture):
    def _annotated_recipe(self) -> dict:
        return {
            "crop": {"x": 10, "y": 10, "width": 140, "height": 100},
            "padding": {"top": 40, "right": 24, "bottom": 48, "left": 120},
            "background": {"type": "linear", "from": "#F6F7F9", "to": "#E4E8EF", "angle": 90},
            "frame": {
                "corner_radius": 12,
                "shadow": {
                    "offset_x": 0,
                    "offset_y": 6,
                    "blur": 8.0,
                    "color": "#000000",
                    "opacity": 0.35,
                },
            },
            "arrows": [
                {
                    "tail": {"x": -70, "y": 100},
                    "tip": {"x": 40, "y": 90},
                    "layer": "canvas",
                },
                {
                    "tail": {"x": -70, "y": 150},
                    "tip": {"x": 120, "y": 140},
                    "layer": "canvas",
                    "style": {
                        "template": "tapered-v1",
                        "color": "#E5484D",
                        "shaft_width": 8.0,
                        "head_size": 24.0,
                        "bend": 0.0,
                        "rounding": 2.0,
                        "border_width": 0.0,
                        "glow_sigma": 0.0,
                    },
                },
            ],
            "texts": [
                {
                    "text": "Fresh",
                    "at": {"x": -95, "y": 20},
                    "font": "hand",
                    "size": 40,
                    "weight": 700,
                    "color": "#1F1F28",
                    "glow": {"color": "#FFC440", "radius": 10},
                },
                {
                    "text": "Plan B",
                    "at": {"x": -95, "y": 128},
                    "font": "hand",
                    "size": 30,
                    "weight": 600,
                    "color": "#FFFFFF",
                    "plate": {"color": "#B01822", "padding": 12, "corner_radius": 8},
                    "underline": {"color": "#E5484D", "width": 3, "style": "wave"},
                },
            ],
        }

    def test_full_composition_renders_with_every_documented_fact(self) -> None:
        self.create(_make_feature_png)
        self.edit(**self._annotated_recipe())
        result, output = self.render("annotated.png")
        self.assertEqual(result.returncode, 0, msg=result.stderr)

        with Image.open(output) as img:
            # Per-side padding arithmetic: 140 + 120 + 24 by 100 + 40 + 48.
            self.assertEqual(img.size, (284, 188))
            # Pane anchors at (120, 40); the white band from source
            # (60..110, 50..70) lands at output (170..220, 80..100), and a
            # pane pixel clear of the rounded corners keeps its source color.
            self.assertEqual(img.getpixel((195, 90)), (255, 255, 255))
            self.assertEqual(img.getpixel((190, 45)), GR)
            # The gradient fills the margins; at angle 90 it runs left to
            # right from #F6F7F9 to #E4E8EF, so column 2 is lighter than
            # column 282.
            left = img.getpixel((2, 94))
            right = img.getpixel((282, 94))
            self.assertGreater(left[2], right[2])

            # The shadow darkens below the pane: same column, above the pane
            # (row 30, pure gradient) versus below it (row 148, shadow).
            above = img.getpixel((190, 30))
            below = img.getpixel((190, 148))
            for channel in range(3):
                self.assertLess(below[channel], above[channel] - 10, channel)

            # The legacy canvas arrow paints inside the left margin: its
            # shaft crosses output (80, 126) between tail (40, 130) and tip
            # (150, 120) - padding ink, near-black core, clear of the text
            # layers above it.
            shaft = img.getpixel((80, 126))
            self.assertLess(sum(shaft), 200, shaft)

            # The styled canvas arrow's red fill shows in the bottom margin.
            head = img.getpixel((220, 171))
            self.assertEqual(head, (229, 72, 77), head)

        # Pixel facts about the text layers, read from the same render.
        with Image.open(output) as img:
            plate_xs = [
                x for y in range(140, 188) for x in range(0, 120) if img.getpixel((x, y)) == PLATE
            ]
            ink_xs = [
                x
                for y in range(140, 188)
                for x in range(0, 120)
                if img.getpixel((x, y)) == (255, 255, 255)
            ]
            # The plate color appears at its box around the white note ink.
            self.assertTrue(plate_xs)
            self.assertTrue(ink_xs)
            self.assertLessEqual(min(plate_xs), min(ink_xs) - 10)
            self.assertGreaterEqual(max(plate_xs), max(ink_xs) + 10)

            # Glow color appears around the headline: a probe just right of
            # its ink is warm (blue channel pulled down from the near-white
            # gradient), while a far corner keeps the plain gradient.
            headline_right = max(
                x
                for y in range(45, 105)
                for x in range(0, 120)
                if img.getpixel((x, y)) == (31, 31, 40)
            )
            glow_probe = img.getpixel((min(headline_right + 4, 119), 70))
            self.assertLess(glow_probe[2], 225, glow_probe)
            self.assertGreater(glow_probe[0], 230, glow_probe)
            corner = img.getpixel((278, 4))
            self.assertGreater(corner[2], 228, corner)

        # Determinism: the same recipe renders byte-identically again.
        result, again = self.render("annotated-2.png")
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        self.assertEqual(again.read_bytes(), output.read_bytes())

        report = _read_json(output.with_suffix(".report.json"))
        self.assertEqual(report["output_size"], [284, 188])
        self.assertEqual(report["padding"], {"top": 40, "right": 24, "bottom": 48, "left": 120})
        self.assertEqual(len(report["arrows"]), 2)
        self.assertEqual(len(report["texts"]), 2)
        self.assertIn("font_sha256", report["texts"][0])

    def test_legacy_recipe_renders_byte_identically_to_a_plain_project(self) -> None:
        self.create(_make_feature_png)
        recipe = _read_json(self.project / "recipe.json")
        recipe.update(
            crop={"x": 10, "y": 10, "width": 140, "height": 100},
            padding=3,
            background="#EDF2F7",
        )
        (self.project / "recipe.json").write_text(json.dumps(recipe))
        result, from_edited = self.render("edited.png")
        self.assertEqual(result.returncode, 0, msg=result.stderr)

        fresh = self.tmp / "fresh"
        result = _run_cli("create", str(self.image), str(fresh), "--brief", "plain", cwd=self.tmp)
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        plain_recipe = _read_json(fresh / "recipe.json")
        plain_recipe.update(
            crop={"x": 10, "y": 10, "width": 140, "height": 100},
            padding=3,
            background="#EDF2F7",
        )
        (fresh / "recipe.json").write_text(json.dumps(plain_recipe))
        out = self.tmp / "fresh.png"
        result = _run_cli("render", str(fresh), str(out), cwd=self.tmp)
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        self.assertEqual(from_edited.read_bytes(), out.read_bytes())


if __name__ == "__main__":
    unittest.main()
