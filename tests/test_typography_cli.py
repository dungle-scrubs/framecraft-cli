"""CLI subprocess tests for the widened type range: serif, mono, tracking, upper.

Two new bundled fonts and two new text fields exercise the type system:
any note may set font serif (Fraunces) or mono (JetBrains Mono) inside
their weight bands, tracking spaces characters by extra pixels after
every character but the last, and transform upper uppercases the note.
Tracked layout drives alignment, plates, glow and underline through the
same tracked line widths.
"""

from __future__ import annotations

import hashlib
import unittest
from pathlib import Path

from PIL import Image

from tests.test_cli_subprocess import _read_json
from tests.test_spotlight_cli import SpotlightFixture

BLACK = (0, 0, 0)
WHITE = (255, 255, 255)

FONT_FILES = {
    "serif": "Fraunces[SOFT,WONK,opsz,wght].ttf",
    "mono": "JetBrainsMono[wght].ttf",
    "sans": "Inter[opsz,wght].ttf",
}


def _make_solid_png(path, width=200, height=90, color=(255, 255, 255)):
    Image.new("RGB", (width, height), color).save(path, "PNG")


def _note(**overrides) -> dict:
    value = {
        "text": "Agile",
        "at": {"x": 8, "y": 8},
        "font": "serif",
        "size": 32,
        "weight": 600,
        "color": "#111111",
    }
    value.update(overrides)
    return value


class TypeFixture(SpotlightFixture):
    def _ink_bbox(self, output: Path, color_match):
        with Image.open(output) as img:
            pixels = img.load()
            xs, ys = [], []
            for y in range(img.height):
                for x in range(img.width):
                    if color_match(pixels[x, y]):
                        xs.append(x)
                        ys.append(y)
        if not xs:
            return None
        return (min(xs), min(ys), max(xs), max(ys))


class TestNewFontsSchema(TypeFixture):
    def test_serif_and_mono_notes_render_and_report_font_hashes(self) -> None:
        self.create(_make_solid_png)
        notes = [
            _note(at={"x": 8, "y": 8}),
            _note(text="Mono", font="mono", weight=500, at={"x": 8, "y": 50}),
        ]
        self.edit(texts=notes)
        result, output = self.render()
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        entries = _read_json(output.with_suffix(".report.json"))["texts"]
        for note, entry in zip(notes, entries, strict=True):
            self.assertEqual(entry["font"], note["font"])
            self.assertEqual(
                entry["font_sha256"],
                hashlib.sha256(
                    (
                        Path("framecraft") / "assets" / "fonts" / FONT_FILES[note["font"]]
                    ).read_bytes()
                ).hexdigest(),
            )

    def test_weight_band_boundaries(self) -> None:
        self.create(_make_solid_png)
        self.edit(
            texts=[
                _note(weight=100, at={"x": 8, "y": 8}),
                _note(weight=900, at={"x": 100, "y": 8}),
                _note(text="M", font="mono", weight=100, at={"x": 8, "y": 50}),
                _note(text="M", font="mono", weight=800, at={"x": 100, "y": 50}),
            ]
        )
        result, _ = self.render()
        self.assertEqual(result.returncode, 0, msg=result.stderr)

    def test_out_of_band_weights_rejected(self) -> None:
        self.create(_make_solid_png)
        for font, weight, band in (
            ("serif", 99, "100 through 900"),
            ("serif", 901, "100 through 900"),
            ("mono", 99, "100 through 800"),
            ("mono", 801, "100 through 800"),
        ):
            with self.subTest(font=font, weight=weight):
                self.edit(texts=[_note(font=font, weight=weight)])
                result, output = self.render()
                self.assert_rejected(result, output, f"must be an integer from {band}")

    def test_serif_mono_and_sans_produce_distinct_ink(self) -> None:
        self.create(_make_solid_png)
        outputs = {}
        for name, note in (
            ("serif", _note(color="#000000")),
            ("mono", _note(font="mono", weight=600, color="#000000")),
            ("sans", _note(font="sans", weight=600, color="#000000")),
        ):
            self.edit(texts=[note])
            result, output = self.render(f"{name}.png")
            self.assertEqual(result.returncode, 0, msg=result.stderr)
            outputs[name] = output.read_bytes()
        self.assertEqual(len(set(outputs.values())), 3)


class TestTrackingSchema(TypeFixture):
    def test_tracking_and_transform_mirror_in_report(self) -> None:
        self.create(_make_solid_png)
        self.edit(texts=[_note(tracking=3, transform="upper")])
        result, output = self.render()
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        entry = _read_json(output.with_suffix(".report.json"))["texts"][0]
        self.assertEqual(entry["tracking"], 3.0)
        self.assertEqual(entry["transform"], "upper")

    def test_omitted_optionals_stay_absent(self) -> None:
        self.create(_make_solid_png)
        self.edit(texts=[_note()])
        result, output = self.render()
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        entry = _read_json(output.with_suffix(".report.json"))["texts"][0]
        self.assertNotIn("tracking", entry)
        self.assertNotIn("transform", entry)

    def test_malformed_tracking_and_transform_rejected(self) -> None:
        self.create(_make_solid_png)
        cases: list[tuple[object, str]] = [
            (
                _note(tracking=-10.5),
                "texts[0].tracking must be a finite number between -10 and 100",
            ),
            (
                _note(tracking=100.5),
                "texts[0].tracking must be a finite number between -10 and 100",
            ),
            (_note(tracking=True), "texts[0].tracking must be a finite number"),
            (_note(tracking="3"), "texts[0].tracking must be a finite number"),
            (_note(transform="lower"), "texts[0].transform must be one of ['upper']"),
            (_note(transform=5), "texts[0].transform must be one of ['upper']"),
            (_note(transform=None), "texts[0].transform must be one of ['upper']"),
        ]
        for index, (note, word) in enumerate(cases):
            with self.subTest(index=index):
                self.edit(texts=[note])
                result, output = self.render(f"bad-{index}.png")
                self.assert_rejected(result, output, word)

    def test_boundary_tracking_values_admitted(self) -> None:
        self.create(_make_solid_png)
        self.edit(
            texts=[
                _note(tracking=-10, at={"x": 20, "y": 8}),
                _note(tracking=100, at={"x": 20, "y": 50}),
            ]
        )
        result, _ = self.render()
        self.assertEqual(result.returncode, 0, msg=result.stderr)


class TestTrackedPixels(TypeFixture):
    def test_tracking_widens_the_ink_by_the_expected_pixels(self) -> None:
        self.create(_make_solid_png)

        def ink_width(tracking) -> int:
            self.edit(texts=[_note(text="HHHH", color="#000000", tracking=tracking)])
            result, output = self.render(f"w{tracking}.png")
            self.assertEqual(result.returncode, 0, msg=result.stderr)
            bbox = self._ink_bbox(output, lambda px: px == BLACK)
            assert bbox is not None
            return bbox[2] - bbox[0]

        tight = ink_width(0)
        wide = ink_width(20)
        # Three gaps of 20 px each between the four glyphs.
        self.assertAlmostEqual(wide - tight, 60, delta=4)

    def test_tracked_center_alignment_stays_centred(self) -> None:
        self.create(_make_solid_png)
        anchor_x = 100
        self.edit(
            texts=[
                _note(
                    text="HHHH",
                    color="#000000",
                    align="center",
                    tracking=15,
                    at={"x": anchor_x, "y": 10},
                )
            ]
        )
        result, output = self.render()
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        bbox = self._ink_bbox(output, lambda px: px == BLACK)
        assert bbox is not None
        self.assertAlmostEqual((bbox[0] + bbox[2]) / 2, anchor_x, delta=3)

    def test_transform_upper_changes_the_ink(self) -> None:
        self.create(_make_solid_png)
        self.edit(texts=[_note(text="gg jj", color="#000000")])
        result, lower = self.render("lower.png")
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        self.edit(texts=[_note(text="gg jj", color="#000000", transform="upper")])
        result, upper = self.render("upper.png")
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        self.assertNotEqual(lower.read_bytes(), upper.read_bytes())
        bbox = self._ink_bbox(upper, lambda px: px == BLACK)
        assert bbox is not None
        # Upper-case glyphs have no descenders: the ink ends well above
        # the lower-case render's deepest pixel row.
        lower_bbox = self._ink_bbox(lower, lambda px: px == BLACK)
        assert lower_bbox is not None
        self.assertLess(bbox[3], lower_bbox[3])

    def test_underline_spans_the_tracked_width(self) -> None:
        self.create(_make_solid_png)

        def red_span(tracking) -> int:
            self.edit(
                texts=[
                    _note(
                        text="HHHH",
                        color="#000000",
                        tracking=tracking,
                        underline={"color": "#E5484D", "width": 4, "style": "straight"},
                    )
                ]
            )
            result, output = self.render(f"u{tracking}.png")
            self.assertEqual(result.returncode, 0, msg=result.stderr)
            bbox = self._ink_bbox(output, lambda px: px[0] > 200 and px[1] < 120 and px[2] < 120)
            assert bbox is not None
            return bbox[2] - bbox[0]

        self.assertAlmostEqual(red_span(20) - red_span(0), 60, delta=4)

    def test_plate_grows_with_tracked_ink(self) -> None:
        self.create(_make_solid_png)
        self.edit(
            texts=[
                _note(
                    text="HHHH",
                    color="#000000",
                    tracking=25,
                    plate={"color": "#B01822", "padding": 8, "corner_radius": 4},
                )
            ]
        )
        result, output = self.render()
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        ink = self._ink_bbox(output, lambda px: px == BLACK)
        plate = self._ink_bbox(output, lambda px: px == (176, 24, 34))
        assert ink is not None and plate is not None
        # The plate extends about its padding beyond the tracked ink bounds.
        self.assertAlmostEqual(plate[2] - ink[2], 8, delta=3)
        self.assertAlmostEqual(ink[0] - plate[0], 8, delta=3)

    def test_multiline_tracking_applies_per_line(self) -> None:
        self.create(_make_solid_png)

        def heights(tracking) -> int:
            self.edit(
                texts=[
                    _note(
                        text="HH\nHHHH",
                        color="#000000",
                        tracking=tracking,
                        line_height=1.5,
                    )
                ]
            )
            result, output = self.render(f"m{tracking}.png")
            self.assertEqual(result.returncode, 0, msg=result.stderr)
            bbox = self._ink_bbox(output, lambda px: px == BLACK)
            assert bbox is not None
            return bbox[2] - bbox[0]

        # Tracking spaces the four-glyph line, not the two-glyph one, so the
        # widest line grows by exactly three tracking gaps.
        self.assertAlmostEqual(heights(20) - heights(0), 60, delta=4)

    def test_absent_fields_keep_todays_rendering_exactly(self) -> None:
        self.create(_make_solid_png)
        self.edit(texts=[_note(text="Plain", color="#000000")])
        result, first = self.render("p1.png")
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        result, second = self.render("p2.png")
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        self.assertEqual(first.read_bytes(), second.read_bytes())


if __name__ == "__main__":
    unittest.main()
