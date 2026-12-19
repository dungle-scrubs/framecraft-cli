"""CLI subprocess tests for linked note-to-target arrows.

These tests drive the real CLI seam with independent oracles: exit codes,
stderr diagnostics, stdout JSON, file bytes, report facts and pixel
comparisons against a render of the same recipe without the arrow. The
expected geometry comes from the documented contract, never from the
production resolver: the axis through the reported endpoints must pass
within two pixels of both reported centers, the target's center must lie
ahead of the tip, and the painted ink must leave the requested clear space
around the note group.

The note group's own bounds are checked against a render oracle: the note
and the same project without it are rendered, and the box of the pixels
that differ is the note's visible ink.
"""

from __future__ import annotations

import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from PIL import Image, ImageChops

from framecraft.callouts import CalloutError, resolve_callouts
from framecraft.schema import MAX_PIXELS, parse_recipe_bytes
from tests.test_arrows_cli import ArrowFixture, _make_gray_png
from tests.test_cli_subprocess import REPO, _read_json, _run_cli
from tests.test_spotlight_cli import _make_gradient_png

ASSET = REPO / "framecraft" / "assets" / "tapered-v1.svg"

RED = (229, 72, 77)
GRAY = (100, 150, 200)

# The canvas of the default fixture: the whole 400x300 source with a
# 140-pixel left margin that holds the note group.
SOURCE_SIZE = (400, 300)
MARGIN = {"top": 0, "right": 0, "bottom": 0, "left": 140}


def _style(**overrides) -> dict:
    style = {
        "template": "tapered-v1",
        "color": "#E5484D",
        "shaft_width": 18.0,
        "head_size": 48.0,
        "bend": 0.0,
        "rounding": 3.0,
        "border_width": 0.0,
        "glow_sigma": 0.0,
    }
    style.update(overrides)
    return style


def _resolved_style(**overrides) -> dict:
    """Report-side expectation: numbers as floats, colour uppercased."""
    expected = _style(**overrides)
    return {
        key: (
            value
            if key == "template"
            else value.upper()
            if key == "color" and isinstance(value, str)
            else float(value)
        )
        for key, value in expected.items()
    }


def _linked(
    note: dict | None = None,
    target: dict | None = None,
    gap: int = 16,
    style: dict | None = None,
    avoid: list | None = None,
) -> dict:
    entry: dict = {
        "note": note if note is not None else {"texts": [0], "badges": [0]},
        "target": target if target is not None else {"x": 250, "y": 180, "width": 70, "height": 40},
        "gap": gap,
        "style": style if style is not None else _style(),
    }
    if avoid is not None:
        entry["avoid"] = avoid
    return entry


def _note_text(x: int = -110, y: int = 40, **overrides) -> dict:
    note = {
        "text": "Deploy\nthe build",
        "at": {"x": x, "y": y},
        "font": "sans",
        "size": 30,
        "weight": 700,
        "color": "#111827",
        "line_height": 1.2,
    }
    note.update(overrides)
    return note


def _note_badge(x: int = -100, y: int = 150, **overrides) -> dict:
    badge = {
        "text": "1",
        "at": {"x": x, "y": y},
        "diameter": 40,
        "color": "#E4572E",
        "text_color": "#FFFFFF",
        "font": "sans",
        "weight": 700,
    }
    badge.update(overrides)
    return badge


def _axis_miss(center: tuple[float, float], tail: dict, tip: dict) -> float:
    """Perpendicular distance from a center to the axis through two points."""
    axis_x = tip["x"] - tail["x"]
    axis_y = tip["y"] - tail["y"]
    length = (axis_x**2 + axis_y**2) ** 0.5
    cross = axis_x * (center[1] - tail["y"]) - axis_y * (center[0] - tail["x"])
    return abs(cross) / length


def _projection(center: tuple[float, float], tail: dict, tip: dict) -> float:
    """Signed distance from the tail to a center along the axis."""
    axis_x = tip["x"] - tail["x"]
    axis_y = tip["y"] - tail["y"]
    length = (axis_x**2 + axis_y**2) ** 0.5
    return ((center[0] - tail["x"]) * axis_x + (center[1] - tail["y"]) * axis_y) / length


def _axis_length(tail: dict, tip: dict) -> float:
    """The tail-tip distance of a resolved arrow."""
    return ((tip["x"] - tail["x"]) ** 2 + (tip["y"] - tail["y"]) ** 2) ** 0.5


def _visible_bounds(with_note: Path, without_note: Path) -> tuple[int, int, int, int]:
    """The box of the pixels two arrow-free renders differ in.

    This is the render oracle for a label's visible ink: it never reads
    the resolver's report, only the pixels the CLI actually painted.
    """
    with Image.open(with_note) as first, Image.open(without_note) as second:
        difference = ImageChops.difference(first.convert("RGB"), second.convert("RGB"))
    box = difference.convert("L").getbbox()
    assert box is not None
    return box


class CalloutFixture(ArrowFixture):
    """A project whose margin holds a text note and a numbered badge."""

    def create_source(self, image_factory=None) -> Path:
        factory = image_factory or (lambda p: _make_gray_png(p, width=400, height=300))
        self.create(factory, brief="Linked note-to-target arrow")
        return self.project

    def write_recipe(self, **updates) -> dict:
        recipe = _read_json(self.project / "recipe.json")
        recipe.update(updates)
        (self.project / "recipe.json").write_text(json.dumps(recipe, indent=2))
        return recipe

    def build(
        self,
        arrows: list,
        texts: list | None = None,
        badges: list | None = None,
        padding: dict | None = None,
        crop: dict | None = None,
        **updates,
    ) -> dict:
        payload: dict = {"padding": MARGIN if padding is None else padding}
        if crop is not None:
            payload["crop"] = crop
        if texts:
            payload["texts"] = texts
        if badges:
            payload["badges"] = badges
        payload["arrows"] = arrows
        payload.update(updates)
        return self.write_recipe(**payload)

    def remove_arrows(self) -> None:
        recipe = _read_json(self.project / "recipe.json")
        recipe.pop("arrows", None)
        (self.project / "recipe.json").write_text(json.dumps(recipe))

    def set_labels(self, texts: list, badges: list) -> None:
        """Write the recipe's labels, dropping the ones that are absent."""
        recipe = _read_json(self.project / "recipe.json")
        recipe["padding"] = MARGIN
        if texts:
            recipe["texts"] = texts
        else:
            recipe.pop("texts", None)
        if badges:
            recipe["badges"] = badges
        else:
            recipe.pop("badges", None)
        (self.project / "recipe.json").write_text(json.dumps(recipe))

    def visible_note_bounds(
        self, texts: list, badges: list, name: str
    ) -> tuple[int, int, int, int]:
        """The visible ink of the given labels, in source coordinates.

        The oracle renders the labels and the same project without them,
        both without arrows, and takes the box of the pixels that differ.
        """
        self.set_labels(texts, badges)
        self.remove_arrows()
        result, with_note = self.render(f"{name}-note.png")
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        self.set_labels([], [])
        self.remove_arrows()
        result, without = self.render(f"{name}-bare.png")
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        left, top, right, bottom = _visible_bounds(with_note, without)
        # The canvas carries the source offset by the margin.
        return (left - MARGIN["left"], top, right - MARGIN["left"], bottom)


class TestLinkedMeasurement(CalloutFixture):
    """C2: the measured note group follows the real painted treatments."""

    def _bounds(self, note: dict, name: str) -> dict:
        self.build([_linked(note={"texts": [0]})], texts=[note])
        result, output = self.render(name)
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        return _read_json(output.with_suffix(".report.json"))["arrows"][0]["placement"][
            "note_bounds"
        ]

    def _measured_edges(self, bounds: dict) -> tuple[float, float, float, float]:
        """The measured group's four edges, as (left, top, right, bottom)."""
        return (
            bounds["x"],
            bounds["y"],
            bounds["x"] + bounds["width"],
            bounds["y"] + bounds["height"],
        )

    def test_the_measured_group_is_the_note_s_own_painted_pixels(self) -> None:
        # The resolver measures the ink the painters really paint, so the
        # reported group is the note's visible pixels, not a text advance
        # box or a disc envelope.
        self.create_source()
        note = _note_text()
        visible = self.visible_note_bounds([note], [], "plain")
        measured = self._measured_edges(self._bounds(note, "plain.png"))
        for edge, pixel in zip(measured, visible, strict=True):
            # The faintest antialias pixels do not change the rendered RGB.
            self.assertLessEqual(abs(edge - pixel), 1.0, (measured, visible))

    def test_a_plate_widens_the_measured_group_by_its_padding(self) -> None:
        self.create_source()
        plain = self._bounds(_note_text(), "plain.png")
        plated = self._bounds(
            _note_text(plate={"color": "#FFFFFF", "padding": 12, "corner_radius": 6}),
            "plated.png",
        )
        # The plate widens the painted group by its padding on every side.
        # Its own antialiased edge may carry one pixel further.
        self.assertLessEqual(plated["x"], plain["x"] - 12)
        self.assertGreaterEqual(plated["x"] + plated["width"], plain["x"] + plain["width"] + 12)

    def test_tracking_widens_the_measured_group(self) -> None:
        self.create_source()
        plain = self._bounds(_note_text(), "plain.png")
        tracked = self._bounds(_note_text(tracking=8.0), "tracked.png")
        self.assertGreater(tracked["width"], plain["width"])

    def test_trailing_whitespace_does_not_move_the_measured_group(self) -> None:
        # Trailing spaces paint nothing, so they must not move the group
        # or the arrow that aims at it.
        self.create_source()
        plain = _note_text()
        spaced = _note_text(text=plain["text"] + " " * 15)
        self.build([_linked(note={"texts": [0]})], texts=[plain])
        result, first = self.render("plain.png")
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        before = _read_json(first.with_suffix(".report.json"))["arrows"][0]
        self.build([_linked(note={"texts": [0]})], texts=[spaced])
        result, second = self.render("spaced.png")
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        after = _read_json(second.with_suffix(".report.json"))["arrows"][0]
        self.assertEqual(before["placement"]["note_bounds"], after["placement"]["note_bounds"])
        self.assertEqual(before["placement"]["note_center"], after["placement"]["note_center"])
        # The painted note and the arrow it aims at are unchanged.
        self.assertEqual(first.read_bytes(), second.read_bytes())

    def test_the_source_pixels_of_the_target_stay_unchanged(self) -> None:
        # A marked control in the screenshot: the arrow's ink never paints
        # over the target it points at.
        target = {"x": 250, "y": 180, "width": 70, "height": 40}

        def marked(path: Path) -> None:
            image = Image.new("RGB", (400, 300), GRAY)
            for y in range(target["y"], target["y"] + target["height"]):
                for x in range(target["x"], target["x"] + target["width"]):
                    image.putpixel((x, y), (30, 90, 200))
            image.save(path)

        self.create_source(marked)
        self.build(
            [_linked(note={"badges": [0]}, target=target)],
            badges=[_note_badge(x=-100, y=100)],
        )
        result, output = self.render()
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        with Image.open(output) as img:
            for y in range(target["y"], target["y"] + target["height"]):
                for x in range(target["x"], target["x"] + target["width"]):
                    # The canvas carries the source offset by the margin.
                    self.assertEqual(img.getpixel((x + MARGIN["left"], y)), (30, 90, 200), (x, y))


class TestLinkedReport(CalloutFixture):
    """C1: the linked form resolves, renders and reports its placement."""

    def test_linked_arrow_resolves_and_mirrors_its_recipe_fields(self) -> None:
        self.create_source()
        self.build([_linked()], texts=[_note_text()], badges=[_note_badge()])
        result, output = self.render()
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        report = _read_json(output.with_suffix(".report.json"))
        entry = report["arrows"][0]
        self.assertEqual(entry["note"], {"texts": [0], "badges": [0]})
        self.assertEqual(entry["target"], {"x": 250, "y": 180, "width": 70, "height": 40})
        self.assertEqual(entry["gap"], 16)
        self.assertEqual(
            entry["style"],
            {
                **_resolved_style(),
                "template_sha256": hashlib.sha256(ASSET.read_bytes()).hexdigest(),
            },
        )
        self.assertEqual(entry["resolved"]["layer"], "canvas")
        self.assertNotIn("tail", entry)
        self.assertNotIn("tip", entry)
        self.assertNotIn("layer", entry)
        placement = entry["placement"]
        self.assertLessEqual(placement["source_perpendicular_miss"], 2.0)
        self.assertLessEqual(placement["target_perpendicular_miss"], 2.0)
        self.assertGreaterEqual(placement["note_clearance"], 16.0)
        self.assertGreaterEqual(placement["target_clearance"], 16.0)
        self.assertEqual(json.loads(result.stdout)["arrows"], report["arrows"])

    def test_resolved_axis_passes_through_both_centers(self) -> None:
        self.create_source()
        self.build([_linked()], texts=[_note_text()], badges=[_note_badge()])
        result, output = self.render()
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        entry = _read_json(output.with_suffix(".report.json"))["arrows"][0]
        placement = entry["placement"]
        tail = entry["resolved"]["tail"]
        tip = entry["resolved"]["tip"]
        note_center = (placement["note_center"]["x"], placement["note_center"]["y"])
        target_center = (placement["target_center"]["x"], placement["target_center"]["y"])
        self.assertLessEqual(_axis_miss(note_center, tail, tip), 2.0)
        self.assertLessEqual(_axis_miss(target_center, tail, tip), 2.0)
        # The note's centre lies behind the tail and the target's centre
        # lies ahead of the tip: the arrow points at the target.
        self.assertLessEqual(_projection(note_center, tail, tip), 0.0)
        self.assertGreaterEqual(_projection(target_center, tail, tip), _axis_length(tail, tip))

    def test_arrow_ink_paints_on_the_canvas_and_reaches_the_margin(self) -> None:
        # A wide margin holds the whole note group, so the tail starts in
        # the margin: a linked arrow is a canvas arrow, not a pane arrow.
        margin = {"top": 0, "right": 0, "bottom": 0, "left": 300}
        self.create_source()
        self.build(
            [_linked()],
            texts=[_note_text(x=-260)],
            badges=[_note_badge(x=-250)],
            padding=margin,
        )
        result, output = self.render()
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        with Image.open(output) as img:
            red_in_margin = 0
            red_total = 0
            for x in range(img.width):
                for y in range(img.height):
                    if img.getpixel((x, y)) == RED:
                        red_total += 1
                        if x < margin["left"]:
                            red_in_margin += 1
            self.assertGreater(red_total, 500)
            # The tail starts beside the margin note, so the ink reaches the
            # margin: a linked arrow is a canvas arrow, not a pane arrow.
            self.assertGreater(red_in_margin, 100)

    def test_a_note_group_clipped_by_the_canvas_is_rejected(self) -> None:
        # A note the canvas cuts is measured whole, never as the truncated
        # fragment that survives on it, so the render is refused.
        self.create_source()
        self.build(
            [_linked(note={"texts": [0]})],
            texts=[_note_text(x=395, y=40, align="center", text="Deploy")],
            badges=[],
        )
        result, output = self.render()
        self.assert_rejected(result, output, "clipped")


class TestLinkedNoteMove(CalloutFixture):
    """C1: a moved note re-aims the arrow; the binding stays fixed."""

    def test_moving_the_note_changes_the_endpoints_and_keeps_the_binding(self) -> None:
        self.create_source()
        self.build([_linked()], texts=[_note_text()], badges=[_note_badge()])
        result, first = self.render("first.png")
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        before = _read_json(first.with_suffix(".report.json"))["arrows"][0]
        self.build([_linked()], texts=[_note_text(y=10)], badges=[_note_badge(y=220)])
        result, second = self.render("second.png")
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        after = _read_json(second.with_suffix(".report.json"))["arrows"][0]
        # The endpoints follow the note.
        self.assertNotEqual(before["resolved"], after["resolved"])
        # The binding, the target, the gap and the style stay fixed.
        for key in ("note", "target", "gap", "style"):
            self.assertEqual(before[key], after[key])
        self.assertEqual(before["resolved"]["layer"], after["resolved"]["layer"])
        # Both centres stay on the axis, and the clearances hold.
        for report in (before, after):
            placement = report["placement"]
            self.assertLessEqual(placement["source_perpendicular_miss"], 2.0)
            self.assertLessEqual(placement["target_perpendicular_miss"], 2.0)
            self.assertGreaterEqual(placement["note_clearance"], 16.0)
            self.assertGreaterEqual(placement["target_clearance"], 16.0)
        # The two renders differ: the arrow moved with the note.
        self.assertNotEqual(first.read_bytes(), second.read_bytes())

    def test_painted_ink_keeps_the_requested_gap_around_the_note(self) -> None:
        self.create_source()
        for name, style in (
            ("plain", _style()),
            ("border", _style(border_width=3.0)),
        ):
            with self.subTest(style=name):
                self.build([_linked(style=style)], texts=[_note_text()], badges=[_note_badge()])
                result, with_arrow = self.render(f"gap-{name}.png")
                self.assertEqual(result.returncode, 0, msg=result.stderr)
                report = _read_json(with_arrow.with_suffix(".report.json"))["arrows"][0]
                bounds = report["placement"]["note_bounds"]
                self.remove_arrows()
                result, without = self.render(f"gap-{name}-bare.png")
                self.assertEqual(result.returncode, 0, msg=result.stderr)
                # Every pixel in the requested clear band around the note
                # group is untouched by the arrow: the ink never enters it.
                left = int(bounds["x"]) - 16
                top = int(bounds["y"]) - 16
                right = int(bounds["x"] + bounds["width"]) + 16
                bottom = int(bounds["y"] + bounds["height"]) + 16
                with Image.open(with_arrow) as painted, Image.open(without) as bare:
                    for x in range(max(0, left), min(painted.width, right)):
                        for y in range(max(0, top), min(painted.height, bottom)):
                            self.assertEqual(
                                painted.getpixel((x, y)),
                                bare.getpixel((x, y)),
                                (name, x, y),
                            )

    def test_crop_and_padding_revisions_keep_the_arrow_anchored(self) -> None:
        self.create_source()
        self.build([_linked()], texts=[_note_text()], badges=[_note_badge()])
        result, first = self.render("anchored-1.png")
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        before = _read_json(first.with_suffix(".report.json"))["arrows"][0]["resolved"]
        # A wider margin and a tighter crop keep both the note and the
        # target visible; the source-anchored endpoints do not move.
        self.build(
            [_linked()],
            texts=[_note_text()],
            badges=[_note_badge()],
            padding={"top": 0, "right": 0, "bottom": 0, "left": 200},
            crop={"x": 0, "y": 0, "width": 400, "height": 250},
        )
        result, second = self.render("anchored-2.png")
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        after = _read_json(second.with_suffix(".report.json"))["arrows"][0]["resolved"]
        self.assertEqual(before, after)


class TestLinkedDirections(CalloutFixture):
    """C2: horizontal, vertical and diagonal links aim as written."""

    def _badge_only(self, badge_at: dict, target: dict, padding: dict | None = None) -> dict:
        # A badge's ink is a disc centred on its anchor, so the note
        # group's centre is exactly that anchor.
        self.create_source()
        self.build(
            [_linked(note={"badges": [0]}, target=target)],
            texts=[],
            badges=[_note_badge(**badge_at)],
            padding=padding,
        )
        result, output = self.render()
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        return _read_json(output.with_suffix(".report.json"))["arrows"][0]

    def test_horizontal_link_keeps_both_centers_on_one_axis(self) -> None:
        entry = self._badge_only(
            {"x": -100, "y": 100}, {"x": 250, "y": 80, "width": 70, "height": 40}
        )
        placement = entry["placement"]
        self.assertEqual(placement["note_center"]["y"], placement["target_center"]["y"])
        self.assertEqual(placement["note_center"]["y"], 100.0)
        self.assertEqual(placement["target_center"]["y"], 100.0)
        self.assertLessEqual(placement["source_perpendicular_miss"], 2.0)
        self.assertLessEqual(placement["target_perpendicular_miss"], 2.0)

    def test_vertical_link_keeps_both_centers_on_one_axis(self) -> None:
        entry = self._badge_only(
            {"x": 200, "y": -100},
            {"x": 180, "y": 150, "width": 40, "height": 40},
            padding={"top": 140, "right": 0, "bottom": 0, "left": 0},
        )
        placement = entry["placement"]
        self.assertEqual(placement["note_center"]["x"], placement["target_center"]["x"])
        self.assertEqual(placement["note_center"]["x"], 200.0)
        self.assertEqual(placement["target_center"]["x"], 200.0)
        self.assertLessEqual(placement["source_perpendicular_miss"], 2.0)
        self.assertLessEqual(placement["target_perpendicular_miss"], 2.0)

    def test_diagonal_link_aims_between_both_centers(self) -> None:
        entry = self._badge_only(
            {"x": -100, "y": 100}, {"x": 250, "y": 180, "width": 70, "height": 40}
        )
        placement = entry["placement"]
        self.assertNotEqual(placement["note_center"]["x"], placement["target_center"]["x"])
        self.assertNotEqual(placement["note_center"]["y"], placement["target_center"]["y"])
        self.assertLessEqual(placement["source_perpendicular_miss"], 2.0)
        self.assertLessEqual(placement["target_perpendicular_miss"], 2.0)


class TestLinkedOrdering(CalloutFixture):
    """C3: direct and linked arrows keep their array order and their forms."""

    def test_mixed_direct_and_linked_arrows_keep_their_order_and_forms(self) -> None:
        self.create_source()
        direct_first = {"tail": {"x": 20, "y": 280}, "tip": {"x": 60, "y": 250}}
        direct_last = {"tail": {"x": 340, "y": 40}, "tip": {"x": 380, "y": 20}}
        self.build(
            [direct_first, _linked(), direct_last],
            texts=[_note_text()],
            badges=[_note_badge()],
        )
        result, output = self.render()
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        arrows = _read_json(output.with_suffix(".report.json"))["arrows"]
        self.assertEqual(len(arrows), 3)
        # A direct entry is byte-for-byte the authored shape.
        self.assertEqual(arrows[0], direct_first)
        self.assertEqual(arrows[2], direct_last)
        self.assertIn("resolved", arrows[1])
        self.assertIn("placement", arrows[1])

    def test_direct_only_recipes_keep_their_report_shape(self) -> None:
        self.create_source()
        direct = {"tail": {"x": 20, "y": 280}, "tip": {"x": 60, "y": 250}}
        self.build([direct], texts=[], badges=[])
        result, output = self.render()
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        arrows = _read_json(output.with_suffix(".report.json"))["arrows"]
        self.assertEqual(arrows, [direct])


class TestLinkedSchema(CalloutFixture):
    """C4: strict parsing of the linked form, with no partial exports."""

    def test_malformed_linked_entries_are_rejected_with_specific_diagnostics(self) -> None:
        self.create_source()
        good = _linked()
        cases: list[tuple[object, str]] = [
            (None, "arrows[0] must be a JSON object"),
            ({}, "arrows[0].tail must be a JSON object"),
            ({**good, "target": None}, "arrows[0].target is required"),
            ({**good, "gap": None}, "arrows[0].gap is required"),
            ({**good, "style": None}, "arrows[0].style is required"),
            ({**good, "note": None}, "arrows[0].note is required"),
            ({**good, "note": {}}, "arrows[0].note must reference at least one"),
            ({**good, "note": {"texts": []}}, "arrows[0].note.texts must be a nonempty array"),
            ({**good, "note": {"texts": None}}, "arrows[0].note.texts must be a nonempty array"),
            ({**good, "note": {"texts": [True]}}, "must be a nonnegative integer"),
            ({**good, "note": {"texts": [-1]}}, "must be a nonnegative integer"),
            ({**good, "note": {"texts": [0, 0]}}, "must not repeat index 0"),
            ({**good, "note": {"texts": [7]}}, "has no matching text note"),
            ({**good, "note": {"badges": [7]}}, "has no matching badge"),
            ({**good, "note": {"texts": [0], "extra": 1}}, "unknown fields"),
            ({**good, "gap": True}, "arrows[0].gap must be a nonnegative integer"),
            ({**good, "gap": -1}, "arrows[0].gap must be a nonnegative integer"),
            ({**good, "gap": 1.5}, "arrows[0].gap must be a nonnegative integer"),
            ({**good, "style": _style(bend=5.0)}, "arrows[0].style.bend must be 0"),
            ({**good, "target": {"x": 380, "y": 180, "width": 40, "height": 40}}, "inside source"),
            ({**good, "target": {"x": 0, "y": 0, "width": 0, "height": 10}}, "width must be"),
            ({**good, "avoid": []}, "arrows[0].avoid must be a nonempty array"),
            ({**good, "avoid": [{"x": 390, "y": 290, "width": 40, "height": 40}]}, "inside source"),
            ({**good, "tail": {"x": 1, "y": 1}}, "mixes the direct and linked arrow forms"),
            ({**good, "extra": 1}, "unknown fields"),
        ]
        for index, (entry, word) in enumerate(cases):
            with self.subTest(index=index):
                self.build([entry], texts=[_note_text()], badges=[_note_badge()])
                result, output = self.render(f"bad-{index}.png")
                self.assert_rejected(result, output, word)

    def test_a_direct_entry_without_its_points_is_rejected(self) -> None:
        self.create_source()
        self.build([{"tail": {"x": 1, "y": 1}}], texts=[], badges=[])
        result, output = self.render()
        self.assert_rejected(result, output, "arrows[0].tip")


class TestLinkedPlacementFailures(CalloutFixture):
    """C4: placement failures are expected errors with no output pair."""

    def test_target_outside_the_current_crop_is_rejected(self) -> None:
        self.create_source()
        self.build(
            [_linked()],
            texts=[_note_text()],
            badges=[_note_badge()],
            crop={"x": 0, "y": 0, "width": 200, "height": 300},
        )
        result, output = self.render()
        self.assert_rejected(result, output, "must lie fully inside the current crop")

    def test_note_group_overlapping_the_target_is_rejected(self) -> None:
        self.create_source()
        self.build(
            [_linked(note={"badges": [0]}, target={"x": 40, "y": 120, "width": 60, "height": 40})],
            badges=[_note_badge(x=60, y=140)],
        )
        result, output = self.render()
        self.assert_rejected(result, output, "overlaps the target")

    def test_a_head_that_cannot_reach_is_rejected(self) -> None:
        self.create_source()
        self.build(
            [_linked(style=_style(head_size=400.0, shaft_width=20.0))],
            texts=[_note_text()],
            badges=[_note_badge()],
        )
        result, output = self.render()
        self.assert_rejected(result, output, "leave no room for the arrow head")

    def test_an_avoid_rectangle_on_the_path_is_rejected(self) -> None:
        self.create_source()
        self.build(
            [
                _linked(
                    note={"badges": [0]},
                    target={"x": 250, "y": 80, "width": 70, "height": 40},
                    avoid=[{"x": 100, "y": 80, "width": 60, "height": 40}],
                )
            ],
            badges=[_note_badge(x=-100, y=100)],
        )
        result, output = self.render()
        self.assert_rejected(result, output, "no straight link fits")

    def test_an_unrelated_annotation_on_the_path_is_rejected(self) -> None:
        self.create_source()
        self.build(
            [_linked(note={"badges": [0]}, target={"x": 250, "y": 80, "width": 70, "height": 40})],
            texts=[_note_text(x=100, y=92, text="Blocked", size=20)],
            badges=[_note_badge(x=-100, y=100)],
        )
        result, output = self.render()
        self.assert_rejected(result, output, "no straight link fits")

    def test_an_impossible_gap_is_rejected_without_a_traceback(self) -> None:
        # A gap wider than the room between the note and the target can
        # never fit, and an enormous integer must not reach a float.
        self.create_source()
        self.build(
            [_linked(gap=10**400)],
            texts=[_note_text()],
            badges=[_note_badge()],
        )
        recipe_bytes = (self.project / "recipe.json").read_bytes()
        source_bytes = (self.project / "source").read_bytes()
        result, output = self.render("huge-gap.png")
        self.assert_rejected(result, output, "gap")
        self.assertNotIn("Traceback", result.stderr)
        self.assertEqual((self.project / "recipe.json").read_bytes(), recipe_bytes)
        self.assertEqual((self.project / "source").read_bytes(), source_bytes)

    def test_a_failed_render_keeps_the_project_and_writes_no_output(self) -> None:
        self.create_source()
        self.build(
            [
                _linked(
                    note={"badges": [0]},
                    target={"x": 250, "y": 80, "width": 70, "height": 40},
                    avoid=[{"x": 100, "y": 80, "width": 60, "height": 40}],
                )
            ],
            badges=[_note_badge(x=-100, y=100)],
        )
        recipe_bytes = (self.project / "recipe.json").read_bytes()
        source_bytes = (self.project / "source").read_bytes()
        result, output = self.render("blocked.png")
        self.assert_rejected(result, output, "framecraft:")
        self.assertEqual((self.project / "recipe.json").read_bytes(), recipe_bytes)
        self.assertEqual((self.project / "source").read_bytes(), source_bytes)
        self.assertFalse(output.exists())
        self.assertFalse(output.with_suffix(".report.json").exists())


class TestLinkedResidualBounds(CalloutFixture):
    """Round-2 residuals: a complete note, a bounded window, a real room."""

    def test_a_line_beyond_the_canvas_is_not_a_complete_note(self) -> None:
        # The selected note's second line lies far beyond the visible
        # canvas. The first line is fully visible, so a measurement that
        # only looks at the canvas would call the note complete; the note
        # is clipped and the render is refused.
        self.create_source()
        far = _note_text(text="A\nB", size=200, line_height=3.0)
        self.build([_linked(note={"texts": [0]})], texts=[far], badges=[])
        result, output = self.render("far-line.png")
        self.assert_rejected(result, output, "clipped")
        # The same two lines inside the canvas are a complete note.
        near = _note_text(text="A\nB", size=100, line_height=1.2)
        self.build([_linked(note={"texts": [0]})], texts=[near], badges=[])
        result, output = self.render("near-line.png")
        self.assertEqual(result.returncode, 0, msg=result.stderr)

    def test_a_note_group_too_large_to_measure_is_refused_without_allocating(self) -> None:
        # A note whose complete ink cannot fit in a local window within the
        # shared pixel budget is refused, and the over-budget intermediate
        # is never allocated.
        self.create_source()
        note = _note_text(text="A\n" * 199 + "A", size=400, line_height=3.0)
        self.build([_linked(note={"texts": [0]})], texts=[note], badges=[])
        recipe = parse_recipe_bytes((self.project / "recipe.json").read_bytes())
        allocated: list[tuple[int, int]] = []
        original_new = Image.new

        def recording_new(mode, size, *args, **kwargs):
            allocated.append(size)
            return original_new(mode, size, *args, **kwargs)

        with mock.patch.object(Image, "new", recording_new):
            with self.assertRaises(CalloutError) as caught:
                resolve_callouts(recipe)
        self.assertIn("too large to measure", str(caught.exception))
        for width, height in allocated:
            self.assertLessEqual(width * height, MAX_PIXELS)
        # The same refusal reaches the CLI as an expected error.
        result, output = self.render("huge-note.png")
        self.assert_rejected(result, output, "too large to measure")


class TestLinkedPalette(CalloutFixture):
    """C5: the palette samples the resolved geometry and stays read-only."""

    def test_palette_samples_the_resolved_linked_geometry(self) -> None:
        self.create_source(lambda p: _make_gradient_png(p, width=400, height=300))
        self.build([_linked(note={"badges": [0]})], texts=[], badges=[_note_badge(x=-100, y=100)])
        recipe_bytes = (self.project / "recipe.json").read_bytes()
        source_bytes = (self.project / "source").read_bytes()
        result = _run_cli("palette", str(self.project), "--arrow", "0", cwd=self.tmp)
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        facts = json.loads(result.stdout)
        self.assertIsNotNone(facts["template_sha256"])
        self.assertTrue(facts["sampling"]["target_visible"])
        self.assertGreater(facts["sampling"]["path_sample_count"], 0)
        # Read-only: the project is untouched.
        self.assertEqual((self.project / "recipe.json").read_bytes(), recipe_bytes)
        self.assertEqual((self.project / "source").read_bytes(), source_bytes)
        # Moving the note moves the sampled path, so the facts change.
        self.build([_linked(note={"badges": [0]})], texts=[], badges=[_note_badge(x=-100, y=160)])
        moved = _run_cli("palette", str(self.project), "--arrow", "0", cwd=self.tmp)
        self.assertEqual(moved.returncode, 0, msg=moved.stderr)
        self.assertNotEqual(json.loads(moved.stdout)["path_palette"], facts["path_palette"])

    def test_palette_rejects_the_same_placement_failures(self) -> None:
        self.create_source()
        self.build(
            [
                _linked(
                    note={"badges": [0]},
                    target={"x": 250, "y": 80, "width": 70, "height": 40},
                    avoid=[{"x": 100, "y": 80, "width": 60, "height": 40}],
                )
            ],
            badges=[_note_badge(x=-100, y=100)],
        )
        result = _run_cli("palette", str(self.project), "--arrow", "0", cwd=self.tmp)
        self.assertEqual(result.returncode, 2)
        self.assertIn("framecraft:", result.stderr)
        self.assertNotIn("Traceback", result.stderr)
        self.assertIn("no straight link fits", result.stderr)
        self.assertEqual(result.stdout, "")


class TestLinkedDeterminism(CalloutFixture):
    """C6: identical recipes render identically and report the real hashes."""

    def test_repeat_render_is_byte_identical_and_hashes_match_the_files(self) -> None:
        self.create_source()
        self.build([_linked()], texts=[_note_text()], badges=[_note_badge()])
        result, first = self.render("det-1.png")
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        result, second = self.render("det-2.png")
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        self.assertEqual(first.read_bytes(), second.read_bytes())
        self.assertEqual(
            first.with_suffix(".report.json").read_bytes(),
            second.with_suffix(".report.json").read_bytes(),
        )
        report = _read_json(first.with_suffix(".report.json"))
        self.assertEqual(report["output_sha256"], hashlib.sha256(first.read_bytes()).hexdigest())
        self.assertEqual(
            report["recipe_sha256"],
            hashlib.sha256((self.project / "recipe.json").read_bytes()).hexdigest(),
        )
        self.assertEqual(
            report["source_sha256"],
            hashlib.sha256((self.project / "source").read_bytes()).hexdigest(),
        )
        self.assertEqual(report["content_review"], "not_performed")
        self.assertEqual(report["purpose_review"], "not_performed")


class TestDocumentedLinkedExample(unittest.TestCase):
    """C6: the recipe reference's linked example is admitted as documented."""

    def test_documented_linked_example_renders(self) -> None:
        text = (REPO / "docs" / "recipe.md").read_text()
        example = _documented_example(text)
        with tempfile.TemporaryDirectory(prefix="framecraft-callout-") as directory:
            tmp = Path(directory)
            source = tmp / "source.png"
            Image.new("RGB", (1280, 800), GRAY).save(source)
            project = tmp / "proj"
            created = _run_cli(
                "create", str(source), str(project), "--brief", "Documented linked example", cwd=tmp
            )
            self.assertEqual(created.returncode, 0, msg=created.stderr)
            recipe = _read_json(project / "recipe.json")
            # The documented example carries its own source metadata; the
            # real snapshot's digest and size replace the placeholder.
            example["source"] = recipe["source"]
            (project / "recipe.json").write_text(json.dumps(example))
            output = tmp / "documented.png"
            rendered = _run_cli("render", str(project), str(output), cwd=tmp)
            self.assertEqual(rendered.returncode, 0, msg=rendered.stderr)
            report = _read_json(output.with_suffix(".report.json"))
            self.assertEqual(report["arrows"][0]["note"], {"texts": [0], "badges": [0]})
            self.assertEqual(report["arrows"][0]["gap"], 16)
            self.assertEqual(report["arrows"][0]["resolved"]["layer"], "canvas")
            self.assertEqual(report["arrows"][0]["target"], example["arrows"][0]["target"])


def _documented_example(text: str) -> dict:
    """Parse the complete linked example out of docs/recipe.md as written."""
    for block in text.split("```json\n")[1:]:
        fragment = block.split("```", 1)[0]
        if "Linked arrow example" in fragment:
            return json.loads(fragment)
    raise AssertionError("docs/recipe.md has no complete linked example")


if __name__ == "__main__":
    unittest.main()
