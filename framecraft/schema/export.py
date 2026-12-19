"""The export and aspect layers: output size controls and canvas growth."""

from __future__ import annotations

from dataclasses import dataclass

from .core import (
    CropBox,
    PaddingSides,
    RecipeError,
    _bounded_integer,
    _finite_float,
    _object,
    padding_sides,
)


@dataclass(frozen=True)
class Export:
    """Output size and lossy-quality controls for the rendered file."""

    scale: float | None = None
    max_width: int | None = None
    quality: int | None = None

    def as_dict(self) -> dict[str, object]:
        result: dict[str, object] = {}
        if self.scale is not None:
            result["scale"] = self.scale
        if self.max_width is not None:
            result["max_width"] = self.max_width
        if self.quality is not None:
            result["quality"] = self.quality
        return result


@dataclass(frozen=True)
class Aspect:
    """A target aspect ratio the canvas grows to reach, without cropping."""

    width: int
    height: int
    align_x: str = "center"
    align_y: str = "center"

    def as_dict(self) -> dict[str, object]:
        return {
            "width": self.width,
            "height": self.height,
            "align_x": self.align_x,
            "align_y": self.align_y,
        }


def _export_scale(value: object, path: str) -> float:
    """A finite scale above zero and at most one; booleans reject."""
    number = _finite_float(value, path)
    if not 0.0 < number <= 1.0:
        raise RecipeError(f"{path} must be a finite number greater than 0 and at most 1")
    return number


def parse_export(value: object) -> Export:
    """Parse an export object; scale and max_width are exclusive.

    A composition shares these rules with a recipe, so the parser lives
    here once and both readers call it.
    """
    raw = _object(value, {"scale", "max_width", "quality"}, "export")
    if not raw:
        raise RecipeError("export needs at least one of scale, max_width and quality")
    if "scale" in raw and "max_width" in raw:
        raise RecipeError("export must not set both scale and max_width")
    scale = _export_scale(raw["scale"], "export.scale") if "scale" in raw else None
    max_width = (
        _bounded_integer(raw["max_width"], "export.max_width", 16, 100_000)
        if "max_width" in raw
        else None
    )
    quality = (
        _bounded_integer(raw["quality"], "export.quality", 1, 100) if "quality" in raw else None
    )
    return Export(scale=scale, max_width=max_width, quality=quality)


_ASPECT_ALIGN_X = ("left", "center", "right")


_ASPECT_ALIGN_Y = ("top", "center", "bottom")


def _aspect(value: object) -> Aspect:
    """Parse the optional target aspect ratio with its alignment defaults."""
    raw = _object(value, {"width", "height", "align_x", "align_y"}, "aspect")
    width = _bounded_integer(raw.get("width"), "aspect.width", 1, 100)
    height = _bounded_integer(raw.get("height"), "aspect.height", 1, 100)
    align_x = "center"
    if "align_x" in raw:
        align_x = raw["align_x"]
        if not isinstance(align_x, str) or align_x not in _ASPECT_ALIGN_X:
            raise RecipeError('aspect.align_x must be "left", "center" or "right"')
    align_y = "center"
    if "align_y" in raw:
        align_y = raw["align_y"]
        if not isinstance(align_y, str) or align_y not in _ASPECT_ALIGN_Y:
            raise RecipeError('aspect.align_y must be "top", "center" or "bottom"')
    return Aspect(width=width, height=height, align_x=align_x, align_y=align_y)


def _ceil_div(numerator: int, denominator: int) -> int:
    """The ceiling of an exact integer division."""
    return -(-numerator // denominator)


def aspect_padding(aspect: Aspect, crop: CropBox, padding: int | PaddingSides) -> PaddingSides:
    """The padding that grows the authored canvas to the target aspect ratio.

    The canvas never crops and never moves: the extra columns or rows are
    added to the sides the alignment names, so every source-anchored
    position keeps its place. A canvas that already matches the ratio is
    returned unchanged.
    """
    sides = padding_sides(padding)
    width = crop.width + sides.left + sides.right
    height = crop.height + sides.top + sides.bottom
    if width * aspect.height < height * aspect.width:
        extra = _ceil_div(height * aspect.width, aspect.height) - width
        if aspect.align_x == "left":
            left, right = 0, extra
        elif aspect.align_x == "right":
            left, right = extra, 0
        else:
            left = extra // 2
            right = extra - left
        return PaddingSides(sides.top, sides.right + right, sides.bottom, sides.left + left)
    if width * aspect.height > height * aspect.width:
        extra = _ceil_div(width * aspect.height, aspect.width) - height
        if aspect.align_y == "top":
            top, bottom = 0, extra
        elif aspect.align_y == "bottom":
            top, bottom = extra, 0
        else:
            top = extra // 2
            bottom = extra - top
        return PaddingSides(sides.top + top, sides.right, sides.bottom + bottom, sides.left)
    return sides
