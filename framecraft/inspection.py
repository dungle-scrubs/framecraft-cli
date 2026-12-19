"""Read-only inspection: the geometry facts a calling agent cannot see.

Two narrow commands serve coordinate work. ``validate`` prints the canvas
and pane rectangles a recipe resolves to, so a quick check needs no render.
``measure`` prints where every text note, badge and image overlay paints,
in source pixels, from the same layout the painters use (``note_extent``
and ``badge_extent``), so the agent can place notes, check overlaps against
the pane and each other, and size linked-arrow note groups before writing
arrows.

Both commands verify the project exactly as render does before painting:
the recipe is loaded and parsed, linked arrows are resolved, and the source
is opened and checked against the recipe's digest and oriented size. Any
failure render would report before painting exits 2 with the same message
render prints. Neither command writes anything: recipe, source and exports
stay byte-identical.

The bounds are bounding-box facts, not a verdict: no threshold, no advice.
"""

from __future__ import annotations

import math
from pathlib import Path

from .badges import badge_extent
from .callouts import CalloutError, resolve_callouts
from .project import SOURCE_FILENAME, LoadedRecipe, load_recipe
from .render import final_size, pre_arrow_canvas
from .schema import Recipe, output_size, padding_sides
from .texts import layout, note_extent

# Half-open boxes in source-pixel space, as x, y, width, height.
_Box = tuple[int, int, int, int]


class InspectionError(RuntimeError):
    """An inspection request failed for a user-visible reason."""


def _verified_load(project_dir: Path) -> LoadedRecipe:
    """Load and verify a project exactly as render does before painting."""
    loaded = load_recipe(project_dir)
    recipe = loaded.recipe
    try:
        resolve_callouts(recipe)
    except CalloutError as exc:
        raise InspectionError(str(exc)) from exc
    # Opening the composite verifies the source bytes, format and oriented
    # size, and runs the spotlight admission the render path runs; the
    # canvas itself is discarded unread.
    with pre_arrow_canvas(project_dir / SOURCE_FILENAME, recipe):
        pass
    return loaded


def _canvas_box(recipe: Recipe) -> _Box:
    """The output canvas as a source-space half-open box, padding included."""
    sides = padding_sides(recipe.padding)
    width, height = output_size(recipe.crop, recipe.padding)
    return (recipe.crop.x - sides.left, recipe.crop.y - sides.top, width, height)


def _pane_box(recipe: Recipe) -> _Box:
    return (recipe.crop.x, recipe.crop.y, recipe.crop.width, recipe.crop.height)


def _box_dict(box: _Box) -> dict[str, int]:
    return {"x": box[0], "y": box[1], "width": box[2], "height": box[3]}


def _source_bounds(extent: tuple[float, float, float, float], recipe: Recipe) -> _Box:
    """A canvas-space extent as a source-space box, rounded outward.

    The extent comes from the same layout the painters use; the minimum
    edges floor and the maximum edges ceil, so the box holds every pixel
    the label can paint.
    """
    sides = padding_sides(recipe.padding)
    shift_x = recipe.crop.x - sides.left
    shift_y = recipe.crop.y - sides.top
    x0 = math.floor(shift_x + extent[0])
    y0 = math.floor(shift_y + extent[1])
    x1 = math.ceil(shift_x + extent[2])
    y1 = math.ceil(shift_y + extent[3])
    return (x0, y0, x1 - x0, y1 - y0)


def _inside(box: _Box, outer: _Box) -> bool:
    """Whether one half-open x/y/width/height box lies wholly inside another."""
    return (
        box[0] >= outer[0]
        and box[1] >= outer[1]
        and box[0] + box[2] <= outer[0] + outer[2]
        and box[1] + box[3] <= outer[1] + outer[3]
    )


def _positive_overlap(first: _Box, second: _Box) -> bool:
    """Whether two half-open x/y/width/height boxes share positive area."""
    return (
        first[0] < second[0] + second[2]
        and second[0] < first[0] + first[2]
        and first[1] < second[1] + second[3]
        and second[1] < first[1] + first[3]
    )


def validate_project(project_dir: Path, expanded: bool = False) -> dict:
    """Print the resolved geometry of a verified project; read-only.

    With ``expanded``, the output also carries the expanded recipe object
    the parser accepted: the recipe with its style's values merged in and
    the style references themselves removed.
    """
    loaded = _verified_load(project_dir)
    recipe = loaded.recipe
    native = output_size(recipe.crop, recipe.padding)
    final = final_size(native, recipe.export)
    result = {
        "valid": True,
        "source_size": [recipe.source.width, recipe.source.height],
        "canvas": _box_dict(_canvas_box(recipe)),
        "pane": _box_dict(_pane_box(recipe)),
        "output_size": [final[0], final[1]],
    }
    if expanded:
        result["recipe"] = loaded.expanded
    return result


def measure_project(project_dir: Path) -> dict:
    """Print where every label paints, in source pixels; read-only."""
    recipe = _verified_load(project_dir).recipe
    sides = padding_sides(recipe.padding)
    canvas = _canvas_box(recipe)
    pane = _pane_box(recipe)
    labels: list[tuple[str, _Box]] = []
    texts: list[dict[str, object]] = []
    for index, note in enumerate(recipe.texts or ()):
        box = _source_bounds(note_extent(note, recipe.crop, sides), recipe)
        texts.append(
            {
                "index": index,
                "bounds": _box_dict(box),
                "line_count": len(layout(note, recipe.crop, sides).lines),
                "inside_canvas": _inside(box, canvas),
                "overlaps_pane": _positive_overlap(box, pane),
            }
        )
        labels.append((f"texts[{index}]", box))
    badges: list[dict[str, object]] = []
    for index, badge in enumerate(recipe.badges or ()):
        box = _source_bounds(badge_extent(badge, recipe.crop, sides), recipe)
        badges.append(
            {
                "index": index,
                "bounds": _box_dict(box),
                "inside_canvas": _inside(box, canvas),
                "overlaps_pane": _positive_overlap(box, pane),
            }
        )
        labels.append((f"badges[{index}]", box))
    # An image overlay paints an exact integer rectangle - its authored
    # corner and its painted size - so its bounds need no rounding.
    images: list[dict[str, object]] = []
    for index, overlay in enumerate(recipe.images or ()):
        painted_width, painted_height = overlay.painted_size
        box = (overlay.at.x, overlay.at.y, painted_width, painted_height)
        images.append(
            {
                "index": index,
                "bounds": _box_dict(box),
                "inside_canvas": _inside(box, canvas),
                "overlaps_pane": _positive_overlap(box, pane),
            }
        )
        labels.append((f"images[{index}]", box))
    overlaps: list[dict[str, str]] = []
    for position, (name, box) in enumerate(labels):
        for other_name, other_box in labels[position + 1 :]:
            if _positive_overlap(box, other_box):
                overlaps.append({"a": name, "b": other_name})
    result = {
        "canvas": _box_dict(canvas),
        "pane": _box_dict(pane),
        "texts": texts,
        "badges": badges,
        "images": images,
        "overlaps": overlaps,
    }
    if recipe.targets is not None:
        result["targets"] = recipe.targets
    return result
