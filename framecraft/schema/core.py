"""The recipe boundary's shared core: limits, primitives and parsers.

Every schema layer builds on the names here: the admission limits, the
error type, the padding and background forms, the source, rectangle and
point dataclasses, and the object, integer, number, colour and rectangle
helpers each layer's parser calls.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    # Annotation-only: this module is imported by spotlight at runtime.
    from .spotlight import FocusRegion


MAX_RECIPE_BYTES = 64 * 1024
MAX_PIXELS = 40_000_000
SUPPORTED_FORMATS = {"PNG", "JPEG"}
SUPPORTED_SOURCE_MODES = {"RGB", "RGBA", "L", "LA", "P"}


class RecipeError(ValueError):
    """A recipe is malformed, unsupported, or fails a structural rule."""


@dataclass(frozen=True)
class PaddingSides:
    """Per-side padding in native pixels; an integer recipe means all four."""

    top: int
    right: int
    bottom: int
    left: int

    def as_dict(self) -> dict[str, int]:
        return {
            "top": self.top,
            "right": self.right,
            "bottom": self.bottom,
            "left": self.left,
        }


@dataclass(frozen=True)
class BackgroundGradient:
    """Two-stop linear gradient over the whole output canvas."""

    from_color: str
    to_color: str
    angle: float

    def as_dict(self) -> dict[str, object]:
        return {
            "type": "linear",
            "from": self.from_color,
            "to": self.to_color,
            "angle": self.angle,
        }


@dataclass(frozen=True)
class BlurBackdrop:
    """Whole-canvas backdrop built from the cropped, redacted pane."""

    radius: float
    dim: float | None = None
    color: str | None = None

    def as_dict(self) -> dict[str, object]:
        result: dict[str, object] = {"type": "blur", "radius": self.radius}
        if self.dim is not None:
            result["dim"] = self.dim
        if self.color is not None:
            result["color"] = self.color
        return result


@dataclass(frozen=True)
class ImageBackdrop:
    """Whole-canvas backdrop from one admitted asset under PROJECT/assets.

    The resolved facts (the asset bytes' digest and its EXIF-oriented
    native size) are admitted once, at parse time, exactly as an image
    overlay's are, so the painter, the report and any later render share
    the same geometry.
    """

    file: str
    sha256: str = ""
    native_size: tuple[int, int] = (0, 0)

    def as_dict(self) -> dict[str, object]:
        return {"type": "image", "file": self.file}


# Every accepted form of the recipe's background.
Background = str | BackgroundGradient | BlurBackdrop | ImageBackdrop


# A bare asset file name under PROJECT/assets: no path separators, no
# leading dot, at most 80 characters in total.
ASSET_FILE_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,79}$")


@dataclass(frozen=True)
class CropBox:
    x: int
    y: int
    width: int
    height: int

    def as_dict(self) -> dict[str, int]:
        return {"x": self.x, "y": self.y, "width": self.width, "height": self.height}


@dataclass(frozen=True)
class Point:
    x: int
    y: int

    def as_dict(self) -> dict[str, int]:
        return {"x": self.x, "y": self.y}


@dataclass(frozen=True)
class SourceInfo:
    sha256: str
    width: int
    height: int
    format: str

    def as_dict(self) -> dict[str, object]:
        return {
            "sha256": self.sha256,
            "width": self.width,
            "height": self.height,
            "format": self.format,
        }


def _object(value: object, fields: set[str], path: str) -> dict:
    if not isinstance(value, dict):
        raise RecipeError(f"{path} must be a JSON object")
    extras = value.keys() - fields
    if extras:
        raise RecipeError(f"{path} has unknown fields: {sorted(extras)}")
    return value


def _integer(value: object, path: str, minimum: int) -> int:
    if type(value) is not int or value < minimum:
        bound = "positive" if minimum == 1 else "nonnegative"
        raise RecipeError(f"{path} must be a {bound} integer (not a boolean)")
    return value


def _bounded_integer(value: object, path: str, low: int, high: int) -> int:
    """Integer within an inclusive signed range; booleans reject as ever."""
    if type(value) is not int:
        raise RecipeError(f"{path} must be an integer from {low} through {high} (not a boolean)")
    if not low <= value <= high:
        raise RecipeError(f"{path} must be an integer from {low} through {high}")
    return value


def _any_integer(value: object, path: str) -> int:
    """Integer of either sign, as canvas-space coordinates allow; no booleans."""
    if type(value) is not int:
        raise RecipeError(f"{path} must be an integer (not a boolean)")
    return value


def _source_rect(box: dict, path: str) -> CropBox:
    """Parse an {x, y, width, height} rectangle shared by crop and spotlights."""
    return CropBox(
        _integer(box.get("x"), f"{path}.x", 0),
        _integer(box.get("y"), f"{path}.y", 0),
        _integer(box.get("width"), f"{path}.width", 1),
        _integer(box.get("height"), f"{path}.height", 1),
    )


def _source(value: object) -> SourceInfo:
    raw = _object(value, {"sha256", "width", "height", "format"}, "source")
    sha = raw.get("sha256")
    if (
        not isinstance(sha, str)
        or len(sha) != 64
        or any(c not in "0123456789abcdefABCDEF" for c in sha)
    ):
        raise RecipeError("source.sha256 must be a 64-character hex string")
    width = _integer(raw.get("width"), "source.width", 1)
    height = _integer(raw.get("height"), "source.height", 1)
    fmt = raw.get("format")
    if not isinstance(fmt, str) or fmt not in SUPPORTED_FORMATS:
        raise RecipeError("source.format must be PNG or JPEG")
    if width * height > MAX_PIXELS:
        raise RecipeError(f"source exceeds {MAX_PIXELS} pixel admission limit")
    return SourceInfo(sha.lower(), width, height, fmt)


def parse_hex_color(value: object, path: str) -> str:
    """Parse one six-digit #RRGGBB string into its uppercase normalized form."""
    if (
        not isinstance(value, str)
        or len(value) != 7
        or not value.startswith("#")
        or any(c not in "0123456789abcdefABCDEF" for c in value[1:])
    ):
        raise RecipeError(f"{path} must be a six-digit #RRGGBB string")
    return value.upper()


def _finite_number(value: object, path: str, upper: int) -> float:
    """Finite JSON number from 0 through upper, shared by bounded fields."""
    if type(value) is bool or not isinstance(value, (int, float)):
        raise RecipeError(f"{path} must be a finite number")
    if isinstance(value, float):
        if not math.isfinite(value):
            raise RecipeError(f"{path} must be a finite number")
        if not 0.0 <= value <= upper:
            raise RecipeError(f"{path} must be a finite number between 0 and {upper}")
        return value
    # Arbitrary-precision JSON integers can exceed every float; range-check in
    # exact integer arithmetic before converting so no OverflowError escapes.
    if not 0 <= value <= upper:
        raise RecipeError(f"{path} must be a finite number between 0 and {upper}")
    return float(value)


def _number_in_unit_interval(value: object, path: str) -> float:
    return _finite_number(value, path, 1)


def _corner_radius(value: object, path: str, width: int, height: int) -> int:
    """Integer pixel radius bounded by half the region's smaller side."""
    limit = min(width, height) // 2
    if type(value) is not int:
        raise RecipeError(
            f"{path} must be a nonnegative integer of at most {limit} (not a boolean)"
        )
    if not 0 <= value <= limit:
        raise RecipeError(f"{path} must be an integer from 0 through {limit}")
    return value


def _intersects(a: CropBox | FocusRegion, b: CropBox) -> bool:
    """Positive-area overlap of two half-open rectangles; touching edges do not count."""
    return min(a.x + a.width, b.x + b.width) > max(a.x, b.x) and min(
        a.y + a.height, b.y + b.height
    ) > max(a.y, b.y)


def _canvas_point(value: object, path: str, crop: CropBox, padding: int | PaddingSides) -> Point:
    """Parse an exact {x, y} point inside the output canvas, source-anchored.

    Canvas positions stay in EXIF-oriented source pixels; they may be
    negative or beyond the source whenever the current crop and padding
    still cover them on the output canvas.
    """
    raw = _object(value, {"x", "y"}, path)
    sides = padding_sides(padding)
    x = _canvas_coordinate(
        raw.get("x"),
        f"{path}.x",
        crop.x - sides.left,
        crop.x + crop.width + sides.right,
    )
    y = _canvas_coordinate(
        raw.get("y"),
        f"{path}.y",
        crop.y - sides.top,
        crop.y + crop.height + sides.bottom,
    )
    return Point(x, y)


def _canvas_coordinate(value: object, path: str, low: int, high: int) -> int:
    """One integer canvas coordinate inside the half-open [low, high) range."""
    if type(value) is not int:
        raise RecipeError(f"{path} must be an integer (not a boolean)")
    if not low <= value < high:
        raise RecipeError(f"{path} must lie inside the output canvas")
    return value


def _finite_float(value: object, path: str) -> float:
    """Resolve a JSON number to a finite float; booleans and nonfinite forms reject."""
    if type(value) is bool or not isinstance(value, (int, float)):
        raise RecipeError(f"{path} must be a finite number")
    try:
        number = float(value)
    except OverflowError as exc:
        # Arbitrary-precision JSON integers can exceed every float; report the
        # boundary rule instead of leaking the conversion error.
        raise RecipeError(f"{path} must be a finite number") from exc
    if not math.isfinite(number):
        raise RecipeError(f"{path} must be a finite number")
    return number


def _positive_number(value: object, path: str) -> float:
    number = _finite_float(value, path)
    if not number > 0.0:
        raise RecipeError(f"{path} must be a positive number")
    return number


def _nonnegative_number(value: object, path: str) -> float:
    number = _finite_float(value, path)
    if not number >= 0.0:
        raise RecipeError(f"{path} must be a nonnegative number")
    return number


def canvas_box(crop: CropBox, padding: int | PaddingSides) -> CropBox:
    """The output canvas as a source-space half-open box, padding included."""
    sides = padding_sides(padding)
    return CropBox(
        crop.x - sides.left,
        crop.y - sides.top,
        crop.width + sides.left + sides.right,
        crop.height + sides.top + sides.bottom,
    )


def _padding(value: object) -> int | PaddingSides:
    """Uniform integer or per-side object; an integer n means all four sides n."""
    if isinstance(value, dict):
        raw = _object(value, {"top", "right", "bottom", "left"}, "padding")
        return PaddingSides(
            top=_integer(raw.get("top"), "padding.top", 0),
            right=_integer(raw.get("right"), "padding.right", 0),
            bottom=_integer(raw.get("bottom"), "padding.bottom", 0),
            left=_integer(raw.get("left"), "padding.left", 0),
        )
    return _integer(value, "padding", 0)


def parse_background(value: object, project_dir: Path | None = None) -> Background:
    """Solid hex color, an exact two-stop linear gradient, or a backdrop.

    A composition shares these forms with a recipe, so the parser lives
    here once and both readers call it. The two backdrop forms are render
    backgrounds: a blurred copy of the cropped redacted pane, or an image
    asset. The image form admits its asset exactly as an image overlay
    does, which needs the project directory.
    """
    if isinstance(value, dict):
        kind = value.get("type")
        if kind == "blur":
            return _blur_backdrop(value)
        if kind == "image":
            return _image_backdrop(value, project_dir)
        raw = _object(value, {"type", "from", "to", "angle"}, "background")
        if raw.get("type") != "linear":
            raise RecipeError('background.type must be "linear", "blur" or "image"')
        return BackgroundGradient(
            from_color=parse_hex_color(raw.get("from"), "background.from"),
            to_color=parse_hex_color(raw.get("to"), "background.to"),
            angle=_degrees(raw.get("angle"), "background.angle"),
        )
    return parse_hex_color(value, "background")


def _blur_backdrop(value: object) -> BlurBackdrop:
    """The blurred backdrop form: exactly radius plus optional dim and color."""
    raw = _object(value, {"type", "radius", "dim", "color"}, "background")
    radius = _finite_float(raw.get("radius"), "background.radius")
    if not 1.0 <= radius <= 200.0:
        raise RecipeError("background.radius must be a finite number between 1 and 200")
    dim = _number_in_unit_interval(raw["dim"], "background.dim") if "dim" in raw else None
    color = parse_hex_color(raw["color"], "background.color") if "color" in raw else None
    return BlurBackdrop(radius=radius, dim=dim, color=color)


def _image_backdrop(value: object, project_dir: Path | None) -> ImageBackdrop:
    """The image backdrop form: exactly one admitted bare asset name."""
    raw = _object(value, {"type", "file"}, "background")
    name = raw.get("file")
    if not isinstance(name, str) or not ASSET_FILE_NAME.fullmatch(name):
        raise RecipeError(
            "background.file must be a bare file name of at most 80 characters "
            "(letters, digits, dot, underscore or hyphen; no path separators)"
        )
    if project_dir is None:
        raise RecipeError('background of type "image" requires the project directory')
    # Imported here rather than at the top: the product images.py owns
    # the asset loading, and it imports names from this package, so the
    # two modules cannot import each other at module scope.
    from ..images import load_asset_facts

    facts = load_asset_facts(project_dir, name, "background")
    return ImageBackdrop(file=name, sha256=facts.sha256, native_size=(facts.width, facts.height))


def _degrees(value: object, path: str) -> float:
    """Finite degrees from 0 through 360; integers normalize to floats."""
    number = _finite_float(value, path)
    if not 0.0 <= number <= 360.0:
        raise RecipeError(f"{path} must be a finite number between 0 and 360")
    return number


def padding_sides(padding: int | PaddingSides) -> PaddingSides:
    """Resolve either padding form to its four sides."""
    if isinstance(padding, PaddingSides):
        return padding
    return PaddingSides(padding, padding, padding, padding)


def output_size(crop: CropBox, padding: int | PaddingSides) -> tuple[int, int]:
    sides = padding_sides(padding)
    return crop.width + sides.left + sides.right, crop.height + sides.top + sides.bottom


def crop_inside(crop: CropBox | FocusRegion, source: SourceInfo) -> bool:
    return (
        crop.x >= 0
        and crop.y >= 0
        and crop.x + crop.width <= source.width
        and crop.y + crop.height <= source.height
    )


def output_within_admission_limit(crop: CropBox, padding: int | PaddingSides) -> bool:
    width, height = output_size(crop, padding)
    return width > 0 and height > 0 and width * height <= MAX_PIXELS
