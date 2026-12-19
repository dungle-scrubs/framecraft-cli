"""CLI subprocess tests for per-side padding and gradient backgrounds.

Both fields keep their legacy single-value forms byte-identical while adding
an explicit object form. Oracles here are hand-derived: output geometry from
the padding arithmetic, gradient rows/columns from the documented angle
convention (0 top to bottom, 90 left to right, 180 and 270 reversed) with
per-pixel half-up rounding, and pane anchoring from the source-coordinate
mapping.
"""

from __future__ import annotations

import unittest

from PIL import Image

from tests.test_cli_subprocess import _read_json
from tests.test_spotlight_cli import SpotlightFixture, _make_gradient_png

GR = (100, 150, 200)


def _make_solid_png(path, width=4, height=4, color=GR):
    Image.new("RGB", (width, height), color).save(path, "PNG")


def _gradient(**overrides) -> dict:
    value = {"type": "linear", "from": "#000000", "to": "#FFFFFF", "angle": 0}
    value.update(overrides)
    return value


class TestPaddingForms(SpotlightFixture):
    def test_per_side_padding_sizes_output_and_report_mirrors_object(self) -> None:
        self.create(_make_gradient_png)  # 8x6 source
        sides = {"top": 1, "right": 2, "bottom": 3, "left": 4}
        self.edit(crop={"x": 1, "y": 1, "width": 6, "height": 4}, padding=sides)
        result, output = self.render()
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        with Image.open(output) as img:
            # 6 + 4 + 2 wide, 4 + 1 + 3 high: asymmetric on both axes.
            self.assertEqual(img.size, (12, 8))
        report = _read_json(output.with_suffix(".report.json"))
        self.assertEqual(report["padding"], sides)

    def test_uniform_object_padding_renders_byte_identically_to_integer(self) -> None:
        self.create(_make_gradient_png)
        self.edit(padding=3)
        result, integer_png = self.render("int.png")
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        self.edit(padding={"top": 3, "right": 3, "bottom": 3, "left": 3})
        result, object_png = self.render("obj.png")
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        self.assertEqual(object_png.read_bytes(), integer_png.read_bytes())

    def test_pane_and_arrow_ink_anchors_with_asymmetric_padding(self) -> None:
        self.create(_make_gradient_png)
        arrows = [{"tail": {"x": 1, "y": 1}, "tip": {"x": 6, "y": 4}}]
        self.edit(padding={"top": 2, "right": 0, "bottom": 0, "left": 5}, arrows=arrows)
        result, shifted = self.render("shifted.png")
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        self.edit(padding=0)
        result, plain = self.render("plain.png")
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        with Image.open(shifted) as img, Image.open(plain) as base:
            self.assertEqual(img.size, (13, 8))
            # Source (0, 0) lands at output (5, 2): pane pixel exact.
            self.assertEqual(img.getpixel((5, 2)), base.getpixel((0, 0)))
        # The mapping oracle: cropping the shifted render's pane window must
        # reproduce the plain render exactly, arrow ink included.
        with Image.open(shifted) as img:
            pane = img.crop((5, 2, 13, 8))
        with Image.open(plain) as base:
            self.assertEqual(list(pane.get_flattened_data()), list(base.get_flattened_data()))

    def test_malformed_padding_rejected_with_specific_diagnostics(self) -> None:
        self.create(_make_gradient_png)
        good = {"top": 1, "right": 2, "bottom": 3, "left": 4}
        cases: list[tuple[object, str]] = [
            (None, "padding must be a nonnegative integer"),
            (-1, "padding must be a nonnegative integer"),
            (1.5, "padding must be a nonnegative integer"),
            (True, "padding must be a nonnegative integer"),
            ("2", "padding must be a nonnegative integer"),
            ([1, 2], "padding must be a nonnegative integer"),
            ({k: v for k, v in good.items() if k != "bottom"}, "padding.bottom"),
            ({**good, "left": -1}, "padding.left must be a nonnegative"),
            ({**good, "top": True}, "padding.top must be a nonnegative"),
            ({**good, "right": 2.5}, "padding.right must be a nonnegative"),
            ({**good, "middle": 1}, "unknown fields"),
        ]
        for index, (padding, word) in enumerate(cases):
            with self.subTest(index=index):
                self.edit(padding=padding)
                result, output = self.render(f"bad-{index}.png")
                self.assert_rejected(result, output, word)

    def test_per_side_padding_admission_limit_still_applies(self) -> None:
        self.create(_make_gradient_png)
        self.edit(padding={"top": 0, "right": 20_000_000, "bottom": 0, "left": 0})
        result, output = self.render()
        self.assert_rejected(result, output, "admission limit")


class TestGradientBackground(SpotlightFixture):
    def _render_gradient(self, name: str, **overrides):
        self.edit(background=_gradient(**overrides))
        return self.render(name)

    def test_angle_zero_runs_top_to_bottom(self) -> None:
        self.create(_make_solid_png)  # 4x4 pane
        self.edit(padding={"top": 2, "right": 0, "bottom": 2, "left": 0})
        result, output = self._render_gradient("v.png", angle=0)
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        with Image.open(output) as img:
            self.assertEqual(img.size, (4, 8))
            # Canvas rows 0,1 and 6,7 are padding: t = y / 7 gives 0 and 36
            # at the visible top, 219 and 255 at the visible bottom.
            self.assertEqual(img.getpixel((0, 0)), (0, 0, 0))
            self.assertEqual(img.getpixel((3, 1)), (36, 36, 36))
            self.assertEqual(img.getpixel((0, 6)), (219, 219, 219))
            self.assertEqual(img.getpixel((3, 7)), (255, 255, 255))

    def test_angle_90_runs_left_to_right_and_covers_padding(self) -> None:
        self.create(_make_solid_png)  # 4x4 pane
        self.edit(padding={"top": 1, "right": 4, "bottom": 1, "left": 0})
        result, output = self._render_gradient("h.png", angle=90)
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        with Image.open(output) as img:
            # Canvas 8x6; the gradient spans the whole canvas: t = x / 7.
            self.assertEqual(img.size, (8, 6))
            self.assertEqual(img.getpixel((0, 0)), (0, 0, 0))
            self.assertEqual(img.getpixel((0, 5)), (0, 0, 0))
            self.assertEqual(img.getpixel((7, 0)), (255, 255, 255))
            # Column 3 sits under the pane edge but x=3 t=3/7 -> 109 past the
            # pane; column 2 is padding: t = round(2*255/7) = 73.
            self.assertEqual(img.getpixel((2, 0)), (73, 73, 73))

    def test_angle_180_and_270_reverse_the_run(self) -> None:
        self.create(_make_solid_png)
        self.edit(padding={"top": 1, "right": 0, "bottom": 1, "left": 0})
        result, output = self._render_gradient("r180.png", angle=180)
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        with Image.open(output) as img:
            self.assertEqual(img.getpixel((0, 0)), (255, 255, 255))
            self.assertEqual(img.getpixel((0, 5)), (0, 0, 0))
        self.edit(padding={"top": 0, "right": 1, "bottom": 0, "left": 1})
        result, output = self._render_gradient("r270.png", angle=270)
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        with Image.open(output) as img:
            self.assertEqual(img.getpixel((0, 0)), (255, 255, 255))
            self.assertEqual(img.getpixel((5, 0)), (0, 0, 0))

    def test_diagonal_angle_is_deterministic_with_exact_corners(self) -> None:
        self.create(_make_solid_png)
        self.edit(padding=1)
        self.edit(background=_gradient(angle=45.0, **{"from": "#050505", "to": "#FAFAFA"}))
        result, first = self.render("d1.png")
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        result, second = self.render("d2.png")
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        self.assertEqual(first.read_bytes(), second.read_bytes())
        with Image.open(first) as img:
            # Canvas 6x6; the gradient corners at (0,0) and (5,5) are
            # visible padding and carry the exact end colors.
            self.assertEqual(img.getpixel((0, 0)), (5, 5, 5))
            self.assertEqual(img.getpixel((5, 5)), (250, 250, 250))

    def test_report_mirrors_resolved_gradient(self) -> None:
        self.create(_make_solid_png)
        self.edit(background=_gradient(**{"from": "#f6f7f9", "to": "#e4e8ef", "angle": 90}))
        result, output = self.render()
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        report = _read_json(output.with_suffix(".report.json"))
        self.assertEqual(
            report["background"],
            {"type": "linear", "from": "#F6F7F9", "to": "#E4E8EF", "angle": 90.0},
        )

    def test_solid_background_still_reports_uppercased_string(self) -> None:
        self.create(_make_solid_png)
        self.edit(background="#ab12cd")
        result, output = self.render()
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        self.assertEqual(_read_json(output.with_suffix(".report.json"))["background"], "#AB12CD")

    def test_malformed_gradients_rejected_with_specific_diagnostics(self) -> None:
        self.create(_make_solid_png)
        cases: list[tuple[object, str]] = [
            (None, "background must be a six-digit #RRGGBB string"),
            (5, "background must be a six-digit #RRGGBB string"),
            ({"type": "linear", "from": "#000000", "to": "#FFFFFF"}, "background.angle"),
            (
                {"type": "linear", "from": "#000000", "to": "#FFFFFF", "angle": 0, "stop": 1},
                "unknown fields",
            ),
            (
                {"type": "radial", "from": "#000000", "to": "#FFFFFF", "angle": 0},
                'background.type must be "linear"',
            ),
            (
                {"type": "linear", "from": "black", "to": "#FFFFFF", "angle": 0},
                "background.from must be a six-digit",
            ),
            (
                {"type": "linear", "from": "#000000", "to": "#GGGGGG", "angle": 0},
                "background.to must be a six-digit",
            ),
            (
                {"type": "linear", "from": "#000000", "to": "#FFFFFF", "angle": -0.5},
                "between 0 and 360",
            ),
            (
                {"type": "linear", "from": "#000000", "to": "#FFFFFF", "angle": 360.5},
                "between 0 and 360",
            ),
            (
                {"type": "linear", "from": "#000000", "to": "#FFFFFF", "angle": True},
                "background.angle must be a finite number",
            ),
            (
                {"type": "linear", "from": "#000000", "to": "#FFFFFF", "angle": "90"},
                "background.angle must be a finite number",
            ),
        ]
        for index, (background, word) in enumerate(cases):
            with self.subTest(index=index):
                self.edit(background=background)
                result, output = self.render(f"bad-{index}.png")
                self.assert_rejected(result, output, word)

    def test_angle_360_is_admitted_and_matches_angle_zero(self) -> None:
        self.create(_make_solid_png)
        self.edit(background=_gradient(angle=360))
        result, full = self.render("a360.png")
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        self.edit(background=_gradient(angle=0))
        result, zero = self.render("a0.png")
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        self.assertEqual(full.read_bytes(), zero.read_bytes())


if __name__ == "__main__":
    unittest.main()
