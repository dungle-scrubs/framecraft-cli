"""The arrow layer: direct tail/tip arrows, linked note arrows and styles."""

from __future__ import annotations

import math
from dataclasses import dataclass

from ..arrow_profile import PROFILES, profile_for
from .core import (
    MAX_PIXELS,
    CropBox,
    PaddingSides,
    Point,
    RecipeError,
    SourceInfo,
    _canvas_point,
    _finite_float,
    _integer,
    _nonnegative_number,
    _object,
    _positive_number,
    output_size,
    padding_sides,
    parse_hex_color,
)

# Styled arrows rasterize through fixed source-origin canonical cells with a
# conservative effect overscan on every side. The overscanned cell is the
# largest intermediate bitmap a styled arrow may allocate, so it shares the
# recipe's pixel budget and is rejected at the boundary, never clamped.
ARROW_CANONICAL_CELL = 1024
_GLOW_OVERSCAN_SIGMAS = 5.4
_EFFECT_INPUT_LIMIT = 1_000_000  # any effect dimension beyond this is over budget

# Geometric fit ceilings from the settled styled-arrow spec. The head share
# bounds the rigid head by the tail-tip distance; rounding and shaft width
# must fit the head base the packaged profile actually draws.
_HEAD_MAX_DISTANCE_SHARE = 0.72
_ROUNDING_MAX_HEAD_SHARE = 0.231


@dataclass(frozen=True)
class ArrowStyle:
    """Explicit per-arrow styling; every field is required and resolved as stored."""

    template: str
    color: str
    shaft_width: float
    head_size: float
    bend: float
    rounding: float
    border_width: float
    glow_sigma: float

    def as_dict(self) -> dict[str, object]:
        return {
            "template": self.template,
            "color": self.color,
            "shaft_width": self.shaft_width,
            "head_size": self.head_size,
            "bend": self.bend,
            "rounding": self.rounding,
            "border_width": self.border_width,
            "glow_sigma": self.glow_sigma,
        }


@dataclass(frozen=True)
class Arrow:
    tail: Point
    tip: Point
    style: ArrowStyle | None = None
    layer: str | None = None

    def as_dict(self) -> dict[str, object]:
        result: dict[str, object] = {"tail": self.tail.as_dict(), "tip": self.tip.as_dict()}
        if self.layer is not None:
            result["layer"] = self.layer
        if self.style is not None:
            result["style"] = self.style.as_dict()
        return result


@dataclass(frozen=True)
class NoteRef:
    """Explicit references to the text notes and badges forming one note group.

    A group never groups by meaning: the recipe names the exact entries,
    and the renderer measures them as one unit.
    """

    texts: tuple[int, ...] = ()
    badges: tuple[int, ...] = ()

    def as_dict(self) -> dict[str, list[int]]:
        result: dict[str, list[int]] = {}
        if self.texts:
            result["texts"] = list(self.texts)
        if self.badges:
            result["badges"] = list(self.badges)
        return result


@dataclass(frozen=True)
class LinkedArrow:
    """One straight arrow bound to a note group and a source target rectangle.

    The endpoints are not authored: they are resolved from the measured note
    group and the target on every render, so moving the note re-aims the
    arrow without touching the recipe's arrow entry.
    """

    note: NoteRef
    target: CropBox
    gap: int
    style: ArrowStyle
    avoid: tuple[CropBox, ...] = ()

    def as_dict(self) -> dict[str, object]:
        result: dict[str, object] = {
            "note": self.note.as_dict(),
            "target": self.target.as_dict(),
            "gap": self.gap,
            "style": self.style.as_dict(),
        }
        if self.avoid:
            result["avoid"] = [rect.as_dict() for rect in self.avoid]
        return result


def _source_point(value: object, path: str, source: SourceInfo) -> Point:
    """Parse an exact {x, y} pixel-center point inside the oriented source."""
    raw = _object(value, {"x", "y"}, path)
    x = _integer(raw.get("x"), f"{path}.x", 0)
    y = _integer(raw.get("y"), f"{path}.y", 0)
    if x >= source.width:
        raise RecipeError(f"{path}.x must lie inside the source")
    if y >= source.height:
        raise RecipeError(f"{path}.y must lie inside the source")
    return Point(x, y)


def arrow_window(
    crop: CropBox,
    padding: int | PaddingSides,
    layer: str | None,
) -> tuple[int, int, int, int]:
    """Source-coordinate half-open window an arrow's ink clips to.

    A pane arrow clips to the crop as ever; a canvas arrow may point from a
    margin note into the screenshot, so its window is the whole output
    canvas expressed in source coordinates, padding and all.
    """
    if layer == "canvas":
        sides = padding_sides(padding)
        return (
            crop.x - sides.left,
            crop.y - sides.top,
            crop.x + crop.width + sides.right,
            crop.y + crop.height + sides.bottom,
        )
    return (crop.x, crop.y, crop.x + crop.width, crop.y + crop.height)


def arrow_effect_overscan(border_width: float, glow_sigma: float, path: str) -> int:
    """Conservative effect ink reach beyond the fill, in native pixels per side.

    The styled renderer rasterizes each canonical cell with this overscan on
    every side, so the overscanned cell is the intermediate bitmap an arrow
    may allocate. Effects that would push it past the shared pixel budget are
    rejected here, at the recipe boundary, instead of being clamped or
    allocated. Dimensions beyond every admissible overscan are rejected before
    any multiplication so extreme finite inputs cannot overflow.
    """
    if border_width > _EFFECT_INPUT_LIMIT or glow_sigma > _EFFECT_INPUT_LIMIT:
        raise RecipeError(f"{path} effects exceed the {MAX_PIXELS} pixel styled-arrow budget")
    reach = max(border_width, glow_sigma * _GLOW_OVERSCAN_SIGMAS)
    overscan = math.ceil(reach + 2.0)
    side = ARROW_CANONICAL_CELL + 2 * overscan
    if side * side > MAX_PIXELS:
        raise RecipeError(f"{path} effects exceed the {MAX_PIXELS} pixel styled-arrow budget")
    return overscan


_STYLE_FIELDS = {
    "template",
    "color",
    "shaft_width",
    "head_size",
    "bend",
    "rounding",
    "border_width",
    "glow_sigma",
}


_TEMPLATE_RULE = " or ".join(f'"{name}"' for name in PROFILES)


def _style(value: object, path: str, distance: float, diagonal: float) -> ArrowStyle:
    """Parse one explicit style object against its template's fit rules."""
    raw = _object(value, _STYLE_FIELDS, path)
    template = raw.get("template")
    if not isinstance(template, str) or template not in PROFILES:
        raise RecipeError(f"{path}.template must be one of {_TEMPLATE_RULE}")
    profile = profile_for(template)
    color = parse_hex_color(raw.get("color"), f"{path}.color")
    shaft_width = _positive_number(raw.get("shaft_width"), f"{path}.shaft_width")
    head_size = _positive_number(raw.get("head_size"), f"{path}.head_size")
    bend = _finite_float(raw.get("bend"), f"{path}.bend")
    rounding = _nonnegative_number(raw.get("rounding"), f"{path}.rounding")
    border_width = _nonnegative_number(raw.get("border_width"), f"{path}.border_width")
    glow_sigma = _nonnegative_number(raw.get("glow_sigma"), f"{path}.glow_sigma")
    # Order matters: head_size is bounded by the endpoint distance first, so
    # every later share of head_size stays small and no product can overflow.
    if head_size > _HEAD_MAX_DISTANCE_SHARE * distance:
        raise RecipeError(f"{path}.head_size must be at most 72% of the tail-tip distance")
    if rounding > _ROUNDING_MAX_HEAD_SHARE * head_size:
        raise RecipeError(f"{path}.rounding must be at most 23.1% of head_size")
    if shaft_width > profile.head_width_ratio * head_size - 2 * rounding:
        raise RecipeError(
            f"{path}.shaft_width must fit the head base "
            f"({profile.head_width_ratio:.0%} of head_size minus twice rounding)"
        )
    if abs(bend) > diagonal:
        raise RecipeError(f"{path}.bend magnitude must not exceed the oriented source diagonal")
    arrow_effect_overscan(border_width, glow_sigma, path)
    return ArrowStyle(
        template=template,
        color=color,
        shaft_width=shaft_width,
        head_size=head_size,
        bend=bend,
        rounding=rounding,
        border_width=border_width,
        glow_sigma=glow_sigma,
    )


def _arrows(
    value: object, source: SourceInfo, crop: CropBox, padding: int | PaddingSides
) -> tuple[Arrow | LinkedArrow, ...]:
    if not isinstance(value, list) or not value:
        raise RecipeError("arrows must be a nonempty array of direct or linked arrow objects")
    diagonal = math.hypot(source.width, source.height)
    out_w, out_h = output_size(crop, padding)
    # A linked arrow's endpoints are resolved on every render, so its reach
    # is unknown while the recipe is parsed. The output canvas diagonal is
    # the only upper bound available here; the real reach is checked when
    # the arrow is placed.
    canvas_diagonal = math.hypot(out_w, out_h)
    arrows: list[Arrow | LinkedArrow] = []
    for index, item in enumerate(value):
        path = f"arrows[{index}]"
        if not isinstance(item, dict):
            raise RecipeError(f"{path} must be a JSON object")
        keys = set(item)
        direct = bool(keys & {"tail", "tip"})
        linked = bool(keys & {"note", "target", "gap", "avoid"})
        if direct and linked:
            raise RecipeError(f"{path} mixes the direct and linked arrow forms")
        if linked:
            arrows.append(_linked_arrow(item, path, source, diagonal, canvas_diagonal))
        else:
            # An entry naming neither form is reported against the direct
            # form, which is where its missing fields are.
            arrows.append(_direct_arrow(item, path, source, crop, padding, diagonal))
    return tuple(arrows)


def _direct_arrow(
    value: dict,
    path: str,
    source: SourceInfo,
    crop: CropBox,
    padding: int | PaddingSides,
    diagonal: float,
) -> Arrow:
    """Parse one authored tail/tip arrow with its exact existing fields."""
    raw = _object(value, {"tail", "tip", "style", "layer"}, path)
    layer = None
    if "layer" in raw:
        layer = raw["layer"]
        if layer not in ("pane", "canvas"):
            raise RecipeError(f'{path}.layer must be "pane" or "canvas"')
    if layer == "canvas":
        tail = _canvas_point(raw.get("tail"), f"{path}.tail", crop, padding)
        tip = _canvas_point(raw.get("tip"), f"{path}.tip", crop, padding)
    else:
        tail = _source_point(raw.get("tail"), f"{path}.tail", source)
        tip = _source_point(raw.get("tip"), f"{path}.tip", source)
    if tail == tip:
        raise RecipeError(f"{path} must have differing tail and tip")
    style = None
    if "style" in raw:
        style = _style(
            raw["style"],
            f"{path}.style",
            math.hypot(tip.x - tail.x, tip.y - tail.y),
            diagonal,
        )
    return Arrow(tail=tail, tip=tip, style=style, layer=layer)


def _source_rect_inside(value: object, path: str, source: SourceInfo) -> CropBox:
    """Parse a positive-area source rectangle that lies fully inside the source."""
    raw = _object(value, {"x", "y", "width", "height"}, path)
    rect = CropBox(
        _integer(raw.get("x"), f"{path}.x", 0),
        _integer(raw.get("y"), f"{path}.y", 0),
        _integer(raw.get("width"), f"{path}.width", 1),
        _integer(raw.get("height"), f"{path}.height", 1),
    )
    if rect.x + rect.width > source.width or rect.y + rect.height > source.height:
        raise RecipeError(f"{path} must lie fully inside source")
    return rect


def _index_list(value: object, path: str) -> tuple[int, ...]:
    """Parse a nonempty array of unique nonnegative note indices."""
    if not isinstance(value, list) or not value:
        raise RecipeError(f"{path} must be a nonempty array of indices")
    indices: list[int] = []
    for position, item in enumerate(value):
        if type(item) is not int or item < 0:
            raise RecipeError(f"{path}[{position}] must be a nonnegative integer (not a boolean)")
        if item in indices:
            raise RecipeError(f"{path} must not repeat index {item}")
        indices.append(item)
    return tuple(indices)


def _note_ref(value: object, path: str) -> NoteRef:
    """Parse the note group's explicit text and badge references."""
    raw = _object(value, {"texts", "badges"}, path)
    texts = _index_list(raw["texts"], f"{path}.texts") if "texts" in raw else ()
    badges = _index_list(raw["badges"], f"{path}.badges") if "badges" in raw else ()
    if not texts and not badges:
        raise RecipeError(f"{path} must reference at least one text note or badge")
    return NoteRef(texts=texts, badges=badges)


def _linked_arrow(
    value: dict,
    path: str,
    source: SourceInfo,
    diagonal: float,
    canvas_diagonal: float,
) -> LinkedArrow:
    """Parse one note-to-target arrow with its required fields."""
    raw = _object(value, {"note", "target", "gap", "style", "avoid"}, path)
    for required in ("note", "target", "gap", "style"):
        if required not in raw or raw[required] is None:
            raise RecipeError(f"{path}.{required} is required")
    note = _note_ref(raw["note"], f"{path}.note")
    target = _source_rect_inside(raw["target"], f"{path}.target", source)
    gap = _integer(raw["gap"], f"{path}.gap", 0)
    style = _style(raw["style"], f"{path}.style", canvas_diagonal, diagonal)
    if style.bend != 0.0:
        raise RecipeError(f"{path}.style.bend must be 0 for a linked arrow")
    avoid: list[CropBox] = []
    if "avoid" in raw:
        raw_avoid = raw["avoid"]
        if not isinstance(raw_avoid, list) or not raw_avoid:
            raise RecipeError(f"{path}.avoid must be a nonempty array of rectangles")
        for position, item in enumerate(raw_avoid):
            avoid.append(_source_rect_inside(item, f"{path}.avoid[{position}]", source))
    return LinkedArrow(note=note, target=target, gap=gap, style=style, avoid=tuple(avoid))
