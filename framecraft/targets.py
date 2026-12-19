"""Named source rectangles and references to them, as a pure expansion step.

A recipe may name up to 500 target rectangles once, in its optional
top-level ``targets`` object, and then reference them by name wherever a
source rectangle or point is written: a browser capture knows every
element's exact box, so the calling agent names boxes instead of typing
coordinates it read off pixels.

Expansion is a pure step on decoded JSON, strictly before the style
expansion and the existing recipe parser, exactly as style expansion is:
the decoded recipe goes in, a plain recipe object with every reference
replaced by literal integers comes out, and the parser then validates that
object exactly as it validates a hand-written one. A rectangle reference
(``target`` plus the optional ``outset``) resolves to the four integers;
a point reference (``target`` plus the optional ``anchor``) resolves to
``x`` and ``y``. The ``targets`` object itself stays in the recipe,
validated, for the parser to keep, the report to mirror and ``measure``
to print. The only rules enforced here are the ones the parser cannot
see because its input no longer carries them: reference resolution,
outset arithmetic, clipping to the source, anchor points and the targets
map's own shape against the source.
"""

from __future__ import annotations

import re

# The targets object's own bounds: at most 500 named rectangles, each name
# 1 through 40 characters of the preset name alphabet.
MAX_TARGETS = 500
MAX_LABEL = 200
TARGET_NAME = re.compile(r"^[a-z0-9_-]{1,40}$")
_NAME_RULE = "1 through 40 characters of a-z, 0-9, _ and -"

# A rectangle reference may outset every side of the named rectangle.
MIN_OUTSET = -2000
MAX_OUTSET = 2000

_RECT_FIELDS = ("x", "y", "width", "height")

# A point reference may name any of the nine anchor points; edge midpoints
# and centres use integer floor division, right and bottom anchors are the
# last covered pixel.
ANCHORS = (
    "center",
    "top",
    "bottom",
    "left",
    "right",
    "top-left",
    "top-right",
    "bottom-left",
    "bottom-right",
)


class TargetError(ValueError):
    """A targets map or a reference to one is malformed, unknown, or misused."""


def parse_targets_map(
    value: object, source_width: int, source_height: int
) -> dict[str, dict[str, object]]:
    """Validate one targets object and return it as plain stored dictionaries.

    Every entry follows the spotlight region rules (nonnegative ``x`` and
    ``y``, positive ``width`` and ``height``, no booleans, wholly inside the
    source) plus the optional ``label`` kept for the reader. The result is
    the object as stored, so the recipe, the report and ``measure`` mirror
    the same shape.
    """
    if not isinstance(value, dict) or not value:
        raise TargetError("targets must be a nonempty JSON object of named source rectangles")
    if len(value) > MAX_TARGETS:
        raise TargetError(f"targets holds more than {MAX_TARGETS} entries")
    stored: dict[str, dict[str, object]] = {}
    for name, entry in value.items():
        if not isinstance(name, str) or not TARGET_NAME.fullmatch(name):
            raise TargetError(f'target name "{name}" must be {_NAME_RULE}')
        if not isinstance(entry, dict):
            raise TargetError(f"targets.{name} must be a JSON object")
        extras = entry.keys() - {*_RECT_FIELDS, "label"}
        if extras:
            raise TargetError(f"targets.{name} has unknown fields: {sorted(extras)}")
        x = entry.get("x")
        y = entry.get("y")
        width = entry.get("width")
        height = entry.get("height")
        for field, number in (("x", x), ("y", y)):
            if type(number) is not int or number < 0:
                raise TargetError(
                    f"targets.{name}.{field} must be a nonnegative integer (not a boolean)"
                )
        for field, number in (("width", width), ("height", height)):
            if type(number) is not int or number < 1:
                raise TargetError(f"targets.{name}.{field} must be a positive integer")
        if x + width > source_width or y + height > source_height:
            raise TargetError(f"targets.{name} must lie fully inside source")
        item: dict[str, object] = {"x": x, "y": y, "width": width, "height": height}
        if "label" in entry:
            label = entry["label"]
            if not isinstance(label, str) or not 1 <= len(label) <= MAX_LABEL:
                raise TargetError(
                    f"targets.{name}.label must be a string of 1 through {MAX_LABEL} characters"
                )
            item["label"] = label
        stored[name] = item
    return stored


def _source_dimensions(value: dict) -> tuple[int, int]:
    """The decoded recipe's own source size, which bounds every target."""
    source = value.get("source")
    if not isinstance(source, dict):
        raise TargetError("targets requires the recipe's source object")
    width = source.get("width")
    height = source.get("height")
    if type(width) is not int or type(height) is not int or width < 1 or height < 1:
        raise TargetError("targets requires integer source width and height")
    return width, height


def _lookup(
    name: object, path: str, boxes: dict[str, tuple[int, int, int, int]], has_targets: bool
) -> tuple[int, int, int, int]:
    """One named rectangle, with the reference's path named in every failure."""
    if not isinstance(name, str):
        raise TargetError(f"{path}.target must be a target name string")
    if not has_targets:
        raise TargetError(f'{path}.target "{name}" requires a recipe targets map')
    if name not in boxes:
        raise TargetError(f'{path}.target "{name}" is not defined by the recipe targets')
    return boxes[name]


def _anchor_point(anchor: str, x: int, y: int, width: int, height: int) -> tuple[int, int]:
    """The anchor's exact pixel: floor-division midpoints, inclusive edges."""
    mid_x = x + width // 2
    mid_y = y + height // 2
    right = x + width - 1
    bottom = y + height - 1
    return {
        "center": (mid_x, mid_y),
        "top": (mid_x, y),
        "bottom": (mid_x, bottom),
        "left": (x, mid_y),
        "right": (right, mid_y),
        "top-left": (x, y),
        "top-right": (right, y),
        "bottom-left": (x, bottom),
        "bottom-right": (right, bottom),
    }[anchor]


def _clip_to_source(
    x: int, y: int, width: int, height: int, source: tuple[int, int]
) -> tuple[int, int, int, int]:
    """Half-open clip of one rectangle to the source, keeping the overlap."""
    x0 = max(0, x)
    y0 = max(0, y)
    x1 = min(source[0], x + width)
    y1 = min(source[1], y + height)
    return x0, y0, x1 - x0, y1 - y0


def _resolve_rect(
    entry: object,
    path: str,
    boxes: dict[str, tuple[int, int, int, int]],
    has_targets: bool,
    source: tuple[int, int],
    clip: bool,
) -> object:
    """Replace one rectangle reference with its four resolved integers.

    Shapes keep their extended canvas space, so they alone skip the clip to
    the source; every other consumer is clipped so the parser's
    wholly-inside-source rules hold for the resolved values.
    """
    if not isinstance(entry, dict) or "target" not in entry:
        return entry
    if any(field in entry for field in _RECT_FIELDS):
        raise TargetError(f"{path} must not mix target with x, y, width and height")
    x, y, width, height = _lookup(entry["target"], path, boxes, has_targets)
    outset = entry.get("outset", 0)
    if type(outset) is not int or not MIN_OUTSET <= outset <= MAX_OUTSET:
        raise TargetError(
            f"{path}.outset must be an integer from {MIN_OUTSET} through {MAX_OUTSET}"
        )
    x -= outset
    y -= outset
    width += 2 * outset
    height += 2 * outset
    if width <= 0 or height <= 0:
        raise TargetError(f"{path} resolves to a nonpositive width or height")
    if clip:
        x, y, width, height = _clip_to_source(x, y, width, height, source)
        if width <= 0 or height <= 0:
            raise TargetError(f"{path} resolves to a nonpositive width or height")
    resolved: dict[str, object] = {"x": x, "y": y, "width": width, "height": height}
    for key, item in entry.items():
        if key not in ("target", "outset"):
            resolved[key] = item
    return resolved


def _resolve_point(
    entry: object,
    path: str,
    boxes: dict[str, tuple[int, int, int, int]],
    has_targets: bool,
) -> object:
    """Replace one point reference with its anchored x and y."""
    if not isinstance(entry, dict) or "target" not in entry:
        return entry
    if "x" in entry or "y" in entry:
        raise TargetError(f"{path} must not mix target with x and y")
    extras = entry.keys() - {"target", "anchor"}
    if extras:
        raise TargetError(f"{path} has unknown fields: {sorted(extras)}")
    x, y, width, height = _lookup(entry["target"], path, boxes, has_targets)
    anchor = entry.get("anchor", "center")
    if anchor not in ANCHORS:
        raise TargetError(f"{path}.anchor must be one of {', '.join(sorted(ANCHORS))}")
    point_x, point_y = _anchor_point(anchor, x, y, width, height)
    return {"x": point_x, "y": point_y}


def _resolve_entries(
    entries: object,
    path: str,
    resolver,  # type: Callable[[object, str], object]
) -> object:
    """Resolve each entry of one array, reusing the list when nothing moved."""
    if not isinstance(entries, list):
        return entries
    resolved: list[object] = []
    changed = False
    for index, entry in enumerate(entries):
        item = resolver(entry, f"{path}[{index}]")
        changed = changed or item is not entry
        resolved.append(item)
    return resolved if changed else entries


def _expand_spotlight(
    value: object,
    boxes: dict[str, tuple[int, int, int, int]],
    has_targets: bool,
    source: tuple[int, int],
) -> object:
    """Resolve each spotlight region reference, corner_radius and all."""
    if not isinstance(value, dict) or not isinstance(value.get("regions"), list):
        return value
    regions = _resolve_entries(
        value["regions"],
        "spotlight.regions",
        lambda entry, path: _resolve_rect(entry, path, boxes, has_targets, source, clip=True),
    )
    if regions is value["regions"]:
        return value
    return {**value, "regions": regions}


def _expand_arrows(
    value: object,
    boxes: dict[str, tuple[int, int, int, int]],
    has_targets: bool,
    source: tuple[int, int],
) -> object:
    """Resolve a linked arrow's target and avoid rectangles and a direct
    arrow's tail and tip points."""

    def resolve_arrow(entry: object, path: str) -> object:
        if not isinstance(entry, dict):
            return entry
        out = entry
        if "target" in entry:
            resolved = _resolve_rect(
                entry["target"], f"{path}.target", boxes, has_targets, source, clip=True
            )
            if resolved is not entry["target"]:
                out = {**entry, "target": resolved}
        if "avoid" in out:
            avoid = _resolve_entries(
                out["avoid"],
                f"{path}.avoid",
                lambda item, avoid_path: _resolve_rect(
                    item, avoid_path, boxes, has_targets, source, clip=True
                ),
            )
            if avoid is not out["avoid"]:
                out = {**out, "avoid": avoid}
        for point in ("tail", "tip"):
            if point in out:
                resolved = _resolve_point(out[point], f"{path}.{point}", boxes, has_targets)
                if resolved is not out[point]:
                    out = {**out, point: resolved}
        return out

    return _resolve_entries(value, "arrows", resolve_arrow)


def _expand_shapes(
    value: object,
    boxes: dict[str, tuple[int, int, int, int]],
    has_targets: bool,
    source: tuple[int, int],
) -> object:
    """Resolve box-shape rectangles and line endpoints.

    A rect or ellipse shape lives in the extended canvas space, so its
    resolved rectangle is never clipped to the source; a line's endpoints
    are anchored points of the named rectangle.
    """

    def resolve_shape(entry: object, path: str) -> object:
        if not isinstance(entry, dict):
            return entry
        # The form is read from the fields, not from `type`: a shape that
        # takes its type from a style preset has none yet, because target
        # expansion runs before style expansion.
        out = entry
        for point in ("from", "to"):
            if point in out:
                resolved = _resolve_point(out[point], f"{path}.{point}", boxes, has_targets)
                if resolved is not out[point]:
                    out = {**out, point: resolved}
        if "target" in out and out.get("type") != "line":
            return _resolve_rect(out, path, boxes, has_targets, source, clip=False)
        return out

    return _resolve_entries(value, "shapes", resolve_shape)


def _expand_badges(
    value: object,
    boxes: dict[str, tuple[int, int, int, int]],
    has_targets: bool,
) -> object:
    """Resolve each badge's at point."""

    def resolve_badge(entry: object, path: str) -> object:
        if not isinstance(entry, dict) or "at" not in entry:
            return entry
        resolved = _resolve_point(entry["at"], f"{path}.at", boxes, has_targets)
        if resolved is entry["at"]:
            return entry
        return {**entry, "at": resolved}

    return _resolve_entries(value, "badges", resolve_badge)


def expand_targets(value: object) -> object:
    """Expand one decoded recipe object's target references, purely.

    Every reference is replaced by literal integers and the ``targets``
    object stays as stored; a decoded object without references is returned
    unchanged, so recipes that use none of the new fields pass through
    byte-for-byte to the style expansion.
    """
    if not isinstance(value, dict):
        return value
    has_targets = "targets" in value
    boxes: dict[str, tuple[int, int, int, int]] = {}
    source = (0, 0)
    if has_targets:
        source = _source_dimensions(value)
        boxes = {
            name: (entry["x"], entry["y"], entry["width"], entry["height"])
            for name, entry in parse_targets_map(value["targets"], *source).items()
        }
    out: dict[str, object] = {}
    for key, item in value.items():
        if key == "crop":
            out[key] = _resolve_rect(item, "crop", boxes, has_targets, source, clip=True)
        elif key == "spotlight":
            out[key] = _expand_spotlight(item, boxes, has_targets, source)
        elif key == "redactions":
            out[key] = _resolve_entries(
                item,
                "redactions",
                lambda entry, path: _resolve_rect(
                    entry, path, boxes, has_targets, source, clip=True
                ),
            )
        elif key == "arrows":
            out[key] = _expand_arrows(item, boxes, has_targets, source)
        elif key == "shapes":
            out[key] = _expand_shapes(item, boxes, has_targets, source)
        elif key == "badges":
            out[key] = _expand_badges(item, boxes, has_targets)
        else:
            out[key] = item
    return out


__all__ = [
    "ANCHORS",
    "MAX_LABEL",
    "MAX_TARGETS",
    "MAX_OUTSET",
    "MIN_OUTSET",
    "TARGET_NAME",
    "TargetError",
    "expand_targets",
    "parse_targets_map",
]
