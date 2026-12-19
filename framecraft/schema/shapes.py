"""The shape layer: rect, ellipse and line overlays with fill and stroke."""

from __future__ import annotations

import math
from dataclasses import dataclass

from .core import (
    CropBox,
    PaddingSides,
    Point,
    RecipeError,
    _any_integer,
    _bounded_integer,
    _corner_radius,
    _intersects,
    _number_in_unit_interval,
    _object,
    canvas_box,
    parse_hex_color,
)


@dataclass(frozen=True)
class ShapeFill:
    """Filled shape interior at a fractional opacity, normal or multiply."""

    color: str
    opacity: float
    blend: str | None = None

    def as_dict(self) -> dict[str, object]:
        result: dict[str, object] = {"color": self.color, "opacity": self.opacity}
        if self.blend is not None:
            result["blend"] = self.blend
        return result


@dataclass(frozen=True)
class ShapeStroke:
    """Centred outline on a shape's edge."""

    color: str
    width: int

    def as_dict(self) -> dict[str, object]:
        return {"color": self.color, "width": self.width}


@dataclass(frozen=True)
class RectShape:
    """One rectangle overlay; corner_radius is optional."""

    x: int
    y: int
    width: int
    height: int
    corner_radius: int | None = None
    fill: ShapeFill | None = None
    stroke: ShapeStroke | None = None
    layer: str | None = None

    def as_dict(self) -> dict[str, object]:
        result: dict[str, object] = {
            "type": "rect",
            "x": self.x,
            "y": self.y,
            "width": self.width,
            "height": self.height,
        }
        if self.corner_radius is not None:
            result["corner_radius"] = self.corner_radius
        if self.fill is not None:
            result["fill"] = self.fill.as_dict()
        if self.stroke is not None:
            result["stroke"] = self.stroke.as_dict()
        if self.layer is not None:
            result["layer"] = self.layer
        return result


@dataclass(frozen=True)
class EllipseShape:
    """One ellipse overlay in its bounding box."""

    x: int
    y: int
    width: int
    height: int
    fill: ShapeFill | None = None
    stroke: ShapeStroke | None = None
    layer: str | None = None

    def as_dict(self) -> dict[str, object]:
        result: dict[str, object] = {
            "type": "ellipse",
            "x": self.x,
            "y": self.y,
            "width": self.width,
            "height": self.height,
        }
        if self.fill is not None:
            result["fill"] = self.fill.as_dict()
        if self.stroke is not None:
            result["stroke"] = self.stroke.as_dict()
        if self.layer is not None:
            result["layer"] = self.layer
        return result


@dataclass(frozen=True)
class LineShape:
    """One stroked segment between two canvas-space points."""

    from_: Point
    to: Point
    stroke: ShapeStroke
    cap: str | None = None
    layer: str | None = None

    def as_dict(self) -> dict[str, object]:
        result: dict[str, object] = {
            "type": "line",
            "from": self.from_.as_dict(),
            "to": self.to.as_dict(),
            "stroke": self.stroke.as_dict(),
        }
        if self.cap is not None:
            result["cap"] = self.cap
        if self.layer is not None:
            result["layer"] = self.layer
        return result


# The three shape variants one shapes array may mix, as explicit types
# rather than optional fields of a single class.
Shape = RectShape | EllipseShape | LineShape


_SHAPE_FIELDS = {"type", "x", "y", "width", "height", "corner_radius", "fill", "stroke", "layer"}
_LINE_FIELDS = {"type", "from", "to", "stroke", "cap", "layer"}
_MAX_SHAPE_STROKE_WIDTH = 40


_SHAPE_FILL_BLENDS = ("normal", "multiply")


def _shape_fill(value: object, path: str) -> ShapeFill:
    raw = _object(value, {"color", "opacity", "blend"}, path)
    blend = None
    if "blend" in raw:
        blend = raw["blend"]
        if not isinstance(blend, str) or blend not in _SHAPE_FILL_BLENDS:
            raise RecipeError(f'{path}.blend must be "normal" or "multiply"')
    return ShapeFill(
        color=parse_hex_color(raw.get("color"), f"{path}.color"),
        opacity=_number_in_unit_interval(raw.get("opacity"), f"{path}.opacity"),
        blend=blend,
    )


def _shape_stroke(value: object, path: str) -> ShapeStroke:
    raw = _object(value, {"color", "width"}, path)
    return ShapeStroke(
        color=parse_hex_color(raw.get("color"), f"{path}.color"),
        width=_bounded_integer(raw.get("width"), f"{path}.width", 1, _MAX_SHAPE_STROKE_WIDTH),
    )


# Shape geometry stays far inside float range so rasterization arithmetic
# can never overflow; real canvases are bounded by the 40M-pixel admission.
MAX_SHAPE_EXTENT = 1_000_000


def _shapes(value: object, crop: CropBox, padding: int | PaddingSides) -> tuple[Shape, ...]:
    """Parse the optional shape-overlay array against its overlap rule."""
    if not isinstance(value, list) or not value:
        raise RecipeError("shapes must be a nonempty array of shape objects")
    canvas = canvas_box(crop, padding)
    shapes: list[Shape] = []
    for index, item in enumerate(value):
        path = f"shapes[{index}]"
        if not isinstance(item, dict):
            raise RecipeError(f"{path} must be a JSON object")
        shape_type = item.get("type")
        if shape_type == "line":
            shapes.append(_line_shape(item, path, canvas, crop))
            continue
        if not isinstance(shape_type, str) or shape_type not in ("rect", "ellipse"):
            raise RecipeError(f'{path}.type must be "rect", "ellipse" or "line"')
        shapes.append(_box_shape(item, path, canvas, crop, shape_type))
    return tuple(shapes)


def _box_shape(
    item: dict,
    path: str,
    canvas: CropBox,
    crop: CropBox,
    shape_type: str,
) -> RectShape | EllipseShape:
    """Parse one rect or ellipse with its exact existing fields."""
    raw = _object(item, _SHAPE_FIELDS, path)
    if shape_type == "ellipse" and "corner_radius" in raw:
        raise RecipeError(f"{path}.corner_radius is only valid for a rect")
    x = _any_integer(raw.get("x"), f"{path}.x")
    y = _any_integer(raw.get("y"), f"{path}.y")
    if abs(x) > MAX_SHAPE_EXTENT or abs(y) > MAX_SHAPE_EXTENT:
        raise RecipeError(f"{path}.x and .y must lie within {MAX_SHAPE_EXTENT} of the origin")
    width = _bounded_integer(raw.get("width"), f"{path}.width", 1, MAX_SHAPE_EXTENT)
    height = _bounded_integer(raw.get("height"), f"{path}.height", 1, MAX_SHAPE_EXTENT)
    corner = None
    if "corner_radius" in raw:
        corner = _corner_radius(raw["corner_radius"], f"{path}.corner_radius", width, height)
    fill = _shape_fill(raw["fill"], f"{path}.fill") if "fill" in raw else None
    stroke = _shape_stroke(raw["stroke"], f"{path}.stroke") if "stroke" in raw else None
    if fill is None and stroke is None:
        raise RecipeError(f"{path} needs at least one of fill and stroke")
    layer = _shape_layer(raw, path)
    # A shape anchored entirely outside its clipping window paints
    # nothing, so it is rejected at the boundary instead of accepted as
    # permanently invisible ink.
    window = crop if layer in (None, "pane") else canvas
    if not _intersects(CropBox(x, y, width, height), window):
        scope = "crop" if window is crop else "canvas"
        raise RecipeError(f"{path} must overlap the {scope}")
    if shape_type == "ellipse":
        return EllipseShape(x, y, width, height, fill, stroke, layer)
    return RectShape(x, y, width, height, corner, fill, stroke, layer)


def _line_shape(item: dict, path: str, canvas: CropBox, crop: CropBox) -> LineShape:
    """Parse one line segment with its exact fields; the stroke is required."""
    raw = _object(item, _LINE_FIELDS, path)
    start = _line_point(raw.get("from"), f"{path}.from")
    end = _line_point(raw.get("to"), f"{path}.to")
    if start == end:
        raise RecipeError(f"{path} must have differing from and to")
    stroke = _shape_stroke(raw["stroke"], f"{path}.stroke") if "stroke" in raw else None
    if stroke is None:
        raise RecipeError(f"{path}.stroke is required for a line")
    cap = None
    if "cap" in raw:
        cap = raw["cap"]
        if not isinstance(cap, str) or cap not in ("round", "butt"):
            raise RecipeError(f'{path}.cap must be "round" or "butt"')
    layer = _shape_layer(raw, path)
    # The segment's ink extent is its endpoints' box inflated by half the
    # stroke width, and it must overlap the clipping window with positive
    # area exactly as the box shapes must.
    reach = math.ceil(stroke.width / 2)
    extent = CropBox(
        min(start.x, end.x) - reach,
        min(start.y, end.y) - reach,
        max(start.x, end.x) - min(start.x, end.x) + 2 * reach,
        max(start.y, end.y) - min(start.y, end.y) + 2 * reach,
    )
    window = crop if layer in (None, "pane") else canvas
    if not _intersects(extent, window):
        scope = "crop" if window is crop else "canvas"
        raise RecipeError(f"{path} must overlap the {scope}")
    return LineShape(from_=start, to=end, stroke=stroke, cap=cap, layer=layer)


def _line_point(value: object, path: str) -> Point:
    """Parse one {x, y} endpoint in the extended canvas space."""
    raw = _object(value, {"x", "y"}, path)
    x = _any_integer(raw.get("x"), f"{path}.x")
    y = _any_integer(raw.get("y"), f"{path}.y")
    if abs(x) > MAX_SHAPE_EXTENT or abs(y) > MAX_SHAPE_EXTENT:
        raise RecipeError(f"{path}.x and .y must lie within {MAX_SHAPE_EXTENT} of the origin")
    return Point(x, y)


def _shape_layer(raw: dict, path: str) -> str | None:
    """Parse the optional pane-or-canvas layer every shape type shares."""
    if "layer" not in raw:
        return None
    layer = raw["layer"]
    if not isinstance(layer, str) or layer not in ("pane", "canvas"):
        raise RecipeError(f'{path}.layer must be "pane" or "canvas"')
    return layer
