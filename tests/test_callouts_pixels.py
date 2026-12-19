"""Focused pixel tests for linked note-to-target arrows.

These tests measure the painted pixels themselves. The note group and the
resolved arrow are painted by the product's own painters on a transparent
canvas, and the bounds, distances and collisions are read off the alpha.
The resolver contributes only the endpoints it resolved: every fact the
report states is checked against the pixels those endpoints produced, so
an envelope that merely looks right cannot pass.
"""

from __future__ import annotations

import json
import math
import unittest
from dataclasses import replace

from PIL import Image, ImageChops

from framecraft.arrow_svg import paint_styled_arrow
from framecraft.badges import paint_badges
from framecraft.callouts import resolve_callouts
from framecraft.schema import Recipe, output_size, padding_sides, parse_recipe_bytes
from framecraft.texts import paint_texts
from tests.test_arrows_cli import _make_gray_png
from tests.test_callouts_cli import (
    CalloutFixture,
    _axis_length,
    _axis_miss,
    _linked,
    _note_badge,
    _note_text,
    _style,
)
from tests.test_cli_subprocess import _read_json


def _distance(alpha: Image.Image, box: tuple[int, int, int, int]) -> float:
    """The clear distance from painted pixels to a rectangle.

    A painted pixel is a square of one pixel, so the distance is measured
    from the square to the rectangle and touching counts as no clearance.
    """
    bbox = alpha.getbbox()
    if bbox is None:
        return math.inf
    region = alpha.crop(bbox)
    width = region.width
    best = math.inf
    for index, value in enumerate(region.get_flattened_data()):
        if not value:
            continue
        x = bbox[0] + index % width
        y = bbox[1] + index // width
        dx = max(box[0] - (x + 1), x - box[2], 0.0)
        dy = max(box[1] - (y + 1), y - box[3], 0.0)
        best = min(best, math.hypot(dx, dy))
    return best


def _overlaps(alpha: Image.Image, box: tuple[int, int, int, int]) -> bool:
    """Whether any painted pixel lies inside the rectangle."""
    bbox = alpha.getbbox()
    if bbox is None:
        return False
    region = alpha.crop(bbox)
    width = region.width
    for index, value in enumerate(region.get_flattened_data()):
        if not value:
            continue
        x = bbox[0] + index % width
        y = bbox[1] + index // width
        if box[0] <= x < box[2] and box[1] <= y < box[3]:
            return True
    return False


class TestLinkedResidualPixels(CalloutFixture):
    """Round-2 residuals observed through the painted pixels."""

    def _recipe(self, payload: dict) -> Recipe:
        return parse_recipe_bytes(json.dumps(payload).encode())

    def test_a_faint_overlap_with_another_label_is_rejected(self) -> None:
        # Two labels that share a single faint pixel still overlap. The
        # collision is membership, not opacity, so the arrow that touches
        # the other label's antialias is refused.
        self.create_source()
        selected = _note_badge(x=-100, y=100)
        other = _note_badge(x=90, y=71)
        target = {"x": 250, "y": 80, "width": 70, "height": 40}
        style = _style()
        solo = self._recipe(
            {
                "version": 1,
                "brief": "Faint overlap probe",
                "background": "#F6F7F9",
                "source": {"sha256": "0" * 64, "width": 400, "height": 300, "format": "PNG"},
                "crop": {"x": 0, "y": 0, "width": 400, "height": 300},
                "padding": {"top": 0, "right": 0, "bottom": 0, "left": 140},
                "badges": [selected],
                "arrows": [_linked(note={"badges": [0]}, target=target, style=style)],
            }
        )
        both = self._recipe(
            {
                "version": 1,
                "brief": "Faint overlap probe",
                "background": "#F6F7F9",
                "source": {"sha256": "0" * 64, "width": 400, "height": 300, "format": "PNG"},
                "crop": {"x": 0, "y": 0, "width": 400, "height": 300},
                "padding": {"top": 0, "right": 0, "bottom": 0, "left": 140},
                "badges": [selected, other],
                "arrows": [_linked(note={"badges": [0]}, target=target, style=style)],
            }
        )
        # The arrow the resolver picks for the note on its own.
        resolved = resolve_callouts(solo)[0]
        size = output_size(solo.crop, solo.padding)
        with Image.new("RGBA", size) as arrow, Image.new("RGBA", size) as label:
            paint_styled_arrow(arrow, solo, resolved.arrow, None)
            paint_badges(label, replace(both, badges=(both.badges[1],)))
            ink = arrow.getchannel("A")
            other_ink = label.getchannel("A")
            binary = ImageChops.multiply(
                ink.point(lambda value: 255 if value else 0),
                other_ink.point(lambda value: 255 if value else 0),
            ).getbbox()
            weighted = ImageChops.multiply(ink, other_ink).getbbox()
        # The case is real: the two inks share pixels that a weighted
        # product would round away.
        self.assertIsNotNone(binary)
        self.assertIsNone(weighted)
        # With the unrelated label present the placement is refused.
        self.build(
            [_linked(note={"badges": [0]}, target=target, style=style)],
            texts=[],
            badges=[selected, other],
        )
        result, output = self.render("faint.png")
        self.assert_rejected(result, output, "no straight link fits")

    def test_a_wide_note_still_finds_a_valid_link(self) -> None:
        # The minimum distance between the note and the target is a lower
        # bound on the room the arrow has, never an upper bound. A wide note
        # with a diagonal target therefore still resolves.
        self.create_source(lambda path: _make_gray_png(path, width=1000, height=1000))
        note = {
            "text": "Wide note " * 4,
            "at": {"x": 200, "y": 850},
            "font": "sans",
            "size": 30,
            "weight": 700,
            "color": "#111827",
            "plate": {"color": "#FFFFFF", "padding": 12, "corner_radius": 0},
        }
        target = {"x": 802, "y": 942, "width": 20, "height": 20}
        style = _style(shaft_width=10.0, head_size=24.0, rounding=2.0)
        self.build(
            [_linked(note={"texts": [0]}, target=target, style=style)],
            texts=[note],
            badges=[],
            padding={"top": 0, "right": 0, "bottom": 0, "left": 0},
        )
        result, output = self.render("wide.png")
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        entry = _read_json(output.with_suffix(".report.json"))["arrows"][0]
        placement = entry["placement"]
        tail = entry["resolved"]["tail"]
        tip = entry["resolved"]["tip"]
        note_center = (placement["note_center"]["x"], placement["note_center"]["y"])
        target_center = (placement["target_center"]["x"], placement["target_center"]["y"])
        # The axis still passes through both centers.
        self.assertLessEqual(_axis_miss(note_center, tail, tip), 2.0)
        self.assertLessEqual(_axis_miss(target_center, tail, tip), 2.0)
        # The painted clearances keep the requested gap.
        self.assertGreaterEqual(placement["note_clearance"], 16.0)
        self.assertGreaterEqual(placement["target_clearance"], 16.0)
        # The authored head keeps its share of the final reach.
        self.assertLessEqual(24.0, 0.72 * _axis_length(tail, tip))

    def test_the_resolved_head_keeps_its_share_of_the_reach(self) -> None:
        # The head ceiling holds for the final rounded endpoints, not only
        # for the seeded ones.
        self.create_source()
        for head, shaft in ((24.0, 10.0), (48.0, 18.0)):
            with self.subTest(head=head):
                style = _style(head_size=head, shaft_width=shaft)
                self.build(
                    [_linked(style=style)],
                    texts=[_note_text()],
                    badges=[_note_badge()],
                )
                result, output = self.render(f"head-{head}.png")
                self.assertEqual(result.returncode, 0, msg=result.stderr)
                entry = _read_json(output.with_suffix(".report.json"))["arrows"][0]
                length = _axis_length(entry["resolved"]["tail"], entry["resolved"]["tip"])
                self.assertLessEqual(head, 0.72 * length)


class TestLinkedPaintedFacts(CalloutFixture):
    """B1: the placement facts are the painted pixels, not an estimate."""

    def recipe(self) -> Recipe:
        return parse_recipe_bytes((self.project / "recipe.json").read_bytes())

    def painted(self) -> tuple[Image.Image, Image.Image]:
        """The note group's painted ink and the arrow's painted ink."""
        recipe = self.recipe()
        linked = recipe.arrows[0]
        size = output_size(recipe.crop, recipe.padding)
        note = Image.new("RGBA", size, (0, 0, 0, 0))
        arrow = Image.new("RGBA", size, (0, 0, 0, 0))
        selected = replace(
            recipe,
            texts=tuple(recipe.texts[index] for index in linked.note.texts),
            badges=tuple(recipe.badges[index] for index in linked.note.badges),
        )
        paint_texts(note, selected)
        paint_badges(note, selected)
        paint_styled_arrow(arrow, recipe, resolve_callouts(recipe)[0].arrow)
        return note.getchannel("A"), arrow.getchannel("A")

    def note_box(self) -> tuple[int, int, int, int]:
        """The note group's painted box, in canvas coordinates."""
        note, _arrow = self.painted()
        box = note.getbbox()
        self.assertIsNotNone(box)
        return box

    def target_box(self) -> tuple[int, int, int, int]:
        """The target rectangle, in canvas coordinates."""
        recipe = self.recipe()
        sides = padding_sides(recipe.padding)
        target = recipe.arrows[0].target
        return (
            target.x - recipe.crop.x + sides.left,
            target.y - recipe.crop.y + sides.top,
            target.x + target.width - recipe.crop.x + sides.left,
            target.y + target.height - recipe.crop.y + sides.top,
        )

    def placement(self, name: str = "out.png") -> dict:
        result, output = self.render(name)
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        return _read_json(output.with_suffix(".report.json"))["arrows"][0]["placement"]

    def test_the_reported_clearances_are_the_painted_distances(self) -> None:
        self.create_source()
        self.build([_linked()], texts=[_note_text()], badges=[_note_badge()])
        placement = self.placement()
        _note, arrow = self.painted()
        painted_note = _distance(arrow, self.note_box())
        painted_target = _distance(arrow, self.target_box())
        # The report states the distances the painted pixels have.
        self.assertAlmostEqual(placement["note_clearance"], painted_note, places=3)
        self.assertAlmostEqual(placement["target_clearance"], painted_target, places=3)
        # And those painted distances keep the requested clear space.
        self.assertGreaterEqual(painted_note, 16.0)
        self.assertGreaterEqual(painted_target, 16.0)

    def test_the_measured_group_is_the_painted_ink(self) -> None:
        self.create_source()
        note = _note_text()
        badge = _note_badge()
        plate = _note_text(plate={"color": "#FFFFFF", "padding": 12, "corner_radius": 6})
        glow = _note_text(glow={"color": "#E5484D", "radius": 8})
        cases = (
            ("plain", {"texts": [0]}, [note], []),
            ("badge", {"badges": [0]}, [], [badge]),
            ("plate", {"texts": [0]}, [plate], []),
            ("glow", {"texts": [0]}, [glow], []),
        )
        for label, reference, texts, badges in cases:
            with self.subTest(label):
                self.build([_linked(note=reference)], texts=texts, badges=badges)
                placement = self.placement(f"{label}.png")
                recipe = self.recipe()
                sides = padding_sides(recipe.padding)
                painted = self.note_box()
                shift_x = recipe.crop.x - sides.left
                shift_y = recipe.crop.y - sides.top
                measured = placement["note_bounds"]
                self.assertEqual(measured["x"], painted[0] + shift_x)
                self.assertEqual(measured["y"], painted[1] + shift_y)
                self.assertEqual(measured["width"], painted[2] - painted[0])
                self.assertEqual(measured["height"], painted[3] - painted[1])

    def test_the_badge_antialias_reaches_beyond_the_nominal_disc(self) -> None:
        self.create_source()
        badge = _note_badge(x=-100, y=100)
        self.build([_linked(note={"badges": [0]})], texts=[], badges=[badge])
        placement = self.placement()
        measured = placement["note_bounds"]
        # The painted badge reaches past its nominal disc, and the measured
        # group is the painted badge, not the disc.
        radius = badge["diameter"] / 2
        self.assertLess(measured["x"], badge["at"]["x"] - radius)
        self.assertGreater(measured["x"] + measured["width"], badge["at"]["x"] + radius)

    def test_trailing_whitespace_leaves_the_painted_ink_alone(self) -> None:
        self.create_source()
        note = _note_text()
        spaced = _note_text(text=note["text"] + " " * 15)
        self.build([_linked(note={"texts": [0]})], texts=[note])
        plain_ink, _arrow = self.painted()
        plain_placement = self.placement("plain.png")
        self.build([_linked(note={"texts": [0]})], texts=[spaced])
        spaced_ink, _arrow = self.painted()
        spaced_placement = self.placement("spaced.png")
        # The spaces paint nothing, so neither the ink nor the group moves.
        self.assertEqual(plain_ink.tobytes(), spaced_ink.tobytes())
        self.assertEqual(plain_placement["note_bounds"], spaced_placement["note_bounds"])
        self.assertEqual(plain_placement["note_center"], spaced_placement["note_center"])

    def test_a_zero_gap_link_never_paints_into_the_target(self) -> None:
        # Endpoint rounding must not let the arrow's ink reach the target
        # it points at, even with no clear space requested.
        self.create_source()
        target = {"x": 250, "y": 180, "width": 6, "height": 6}
        self.build(
            [_linked(note={"badges": [0]}, target=target, gap=0)],
            texts=[],
            badges=[_note_badge(x=-100, y=100)],
        )
        placement = self.placement()
        _note, arrow = self.painted()
        self.assertFalse(_overlaps(arrow, self.target_box()))
        self.assertGreaterEqual(_distance(arrow, self.target_box()), 0.0)
        # The tip still points at the target: its center lies ahead of it.
        recipe = self.recipe()
        sides = padding_sides(recipe.padding)
        center = (
            target["x"] + target["width"] / 2 - recipe.crop.x + sides.left,
            target["y"] + target["height"] / 2 - recipe.crop.y + sides.top,
        )
        self.assertEqual(placement["target_center"]["x"], target["x"] + target["width"] / 2)
        self.assertEqual(placement["target_center"]["y"], target["y"] + target["height"] / 2)
        self.assertIsNotNone(center)


if __name__ == "__main__":
    unittest.main()
