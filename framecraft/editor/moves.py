"""The authored-JSON position edit behind the editor's moves.

``framecraft edit`` adds an integer delta to one item's authored position -
a text note, badge or image overlay's ``at`` point, a rect or ellipse
shape's rectangle, a direct arrow's ``tail`` or ``tip`` point, a spotlight
region's or a redaction's rectangle - and writes nothing else: a decoded
recipe object goes in and a decoded recipe object with exactly those two
numbers changed comes out. The function is pure, so the server can
validate the result exactly as ``validate`` does before writing, and the
tests can drive every item kind without a server.

Item ids name the authored position the way ``measure`` names labels:
``texts[0]``, ``badges[1]``, ``images[0]``, ``shapes[0]``,
``arrows[0].tail``, ``arrows[0].tip``, ``spotlight.regions[0]`` and
``redactions[0]``. A position written as a target reference is not an
authored position, so it refuses the move; a linked arrow has no authored
endpoints at all, and a line shape has no ``x``/``y`` rectangle, so they
refuse it too.
"""

from __future__ import annotations

import re


class MoveError(ValueError):
    """A move names no movable authored position, or the position is malformed."""


_LAYER_ITEM = re.compile(r"^(texts|badges|images|shapes|redactions)\[(\d+)\]$")
_ARROW_POINT = re.compile(r"^arrows\[(\d+)\]\.(tail|tip)$")
_REGION = re.compile(r"^spotlight\.regions\[(\d+)\]$")


def _position_path(item_id: str) -> tuple[object, ...] | None:
    """The decoded-recipe path of the object holding the item's ``x`` and ``y``."""
    match = _LAYER_ITEM.match(item_id)
    if match is not None:
        layer, index = match.group(1), int(match.group(2))
        if layer in ("texts", "badges", "images"):
            return (layer, index, "at")
        return (layer, index)
    match = _ARROW_POINT.match(item_id)
    if match is not None:
        return ("arrows", int(match.group(1)), match.group(2))
    match = _REGION.match(item_id)
    if match is not None:
        return ("spotlight", "regions", int(match.group(1)))
    return None


def _child(node: object, key: object) -> tuple[bool, object]:
    """One child of a decoded node by string key or integer index."""
    if isinstance(key, int):
        if isinstance(node, list) and 0 <= key < len(node):
            return True, node[key]
        return False, None
    if isinstance(node, dict) and key in node:
        return True, node[key]
    return False, None


def _at_path(value: object, path: tuple[object, ...]) -> object:
    """The object at one decoded-recipe path, or None when the recipe lacks it."""
    node = value
    for key in path:
        found, node = _child(node, key)
        if not found:
            return None
    return node


def _with_number(value: object, path: tuple[object, ...], number: int) -> object:
    """A new decoded recipe with one number replaced at the given path."""
    if not path:
        return number
    key = path[0]
    found, child = _child(value, key)
    if not found:
        raise MoveError("the recipe no longer carries the item's position")
    replaced = _with_number(child, path[1:], number)
    if isinstance(key, int):
        return [*value[:key], replaced, *value[key + 1 :]]
    return {**value, key: replaced}


def move_item(value: object, item_id: str, dx: int, dy: int) -> object:
    """One item's authored position moved by whole source pixels; pure.

    The decoded authored recipe goes in and a new decoded recipe comes out
    with exactly the item's ``x`` and ``y`` changed; every other key, value
    and ordering is carried over untouched. Every failure is a
    :class:`MoveError` naming the item.
    """
    if not isinstance(value, dict):
        raise MoveError("the recipe must be a decoded JSON object")
    if type(dx) is not int or type(dy) is not int:
        raise MoveError("dx and dy must be integers in source pixels")
    path = _position_path(item_id)
    if path is None:
        raise MoveError(f'unknown item id: "{item_id}"')
    position = _at_path(value, path)
    if isinstance(position, dict) and "target" in position:
        raise MoveError(f"{item_id} is fixed: its position is a target reference")
    if not isinstance(position, dict) or "x" not in position or "y" not in position:
        raise MoveError(f"{item_id} has no authored x and y position to move")
    for field in ("x", "y"):
        if type(position[field]) is not int:
            raise MoveError(f"{item_id}.{field} is not an integer")
    moved = _with_number(value, (*path, "x"), position["x"] + dx)
    return _with_number(moved, (*path, "y"), position["y"] + dy)


__all__ = ["MoveError", "move_item"]
