"""The text layer: canvas-anchored notes with glow, plate and underline."""

from __future__ import annotations

from dataclasses import dataclass

from ..fonts import FONTS
from .core import (
    CropBox,
    PaddingSides,
    Point,
    RecipeError,
    _bounded_integer,
    _canvas_point,
    _finite_float,
    _finite_number,
    _object,
    parse_hex_color,
)


@dataclass(frozen=True)
class TextGlow:
    """Soft halo painted through the dilated, blurred text mask."""

    color: str
    radius: float

    def as_dict(self) -> dict[str, object]:
        return {"color": self.color, "radius": self.radius}


@dataclass(frozen=True)
class TextPlate:
    """Filled rounded rectangle behind one text note."""

    color: str
    padding: int
    corner_radius: int

    def as_dict(self) -> dict[str, object]:
        return {
            "color": self.color,
            "padding": self.padding,
            "corner_radius": self.corner_radius,
        }


@dataclass(frozen=True)
class TextUnderline:
    """Stroke under the last line, straight or as a sine wave."""

    color: str
    width: int
    style: str

    def as_dict(self) -> dict[str, object]:
        return {"color": self.color, "width": self.width, "style": self.style}


@dataclass(frozen=True)
class TextNote:
    """One canvas-anchored text note rendered from a bundled variable font."""

    text: str
    at: Point
    font: str
    size: int
    weight: int
    color: str
    align: str | None = None
    line_height: float | None = None
    glow: TextGlow | None = None
    plate: TextPlate | None = None
    underline: TextUnderline | None = None
    tracking: float | None = None
    transform: str | None = None
    max_width: int | None = None

    def as_dict(self) -> dict[str, object]:
        result: dict[str, object] = {
            "text": self.text,
            "at": self.at.as_dict(),
            "font": self.font,
            "size": self.size,
            "weight": self.weight,
            "color": self.color,
        }
        if self.align is not None:
            result["align"] = self.align
        if self.line_height is not None:
            result["line_height"] = self.line_height
        if self.glow is not None:
            result["glow"] = self.glow.as_dict()
        if self.plate is not None:
            result["plate"] = self.plate.as_dict()
        if self.underline is not None:
            result["underline"] = self.underline.as_dict()
        if self.tracking is not None:
            result["tracking"] = self.tracking
        if self.transform is not None:
            result["transform"] = self.transform
        if self.max_width is not None:
            result["max_width"] = self.max_width
        return result


_TEXT_FIELDS = {
    "text",
    "at",
    "font",
    "size",
    "weight",
    "color",
    "align",
    "line_height",
    "glow",
    "plate",
    "underline",
    "tracking",
    "transform",
    "max_width",
}


MAX_TEXT_LENGTH = 500
_MIN_TEXT_SIZE = 6
_MAX_TEXT_SIZE = 400
_MIN_LINE_HEIGHT = 0.8
_MAX_LINE_HEIGHT = 3.0
_MAX_GLOW_RADIUS = 64
_MAX_PLATE_INSET = 200
_MAX_UNDERLINE_WIDTH = 40
_MIN_TRACKING = -10.0
_MAX_TRACKING = 100.0
_MIN_TEXT_MAX_WIDTH = 16
_MAX_TEXT_MAX_WIDTH = 20_000
TEXT_ALIGNS = frozenset({"left", "center", "right"})
TEXT_TRANSFORMS = frozenset({"upper"})


def _texts(value: object, crop: CropBox, padding: int | PaddingSides) -> tuple[TextNote, ...]:
    """Parse the optional nonempty text-notes array against canvas bounds."""
    if not isinstance(value, list) or not value:
        raise RecipeError("texts must be a nonempty array of text objects")
    notes: list[TextNote] = []
    for index, item in enumerate(value):
        path = f"texts[{index}]"
        raw = _object(item, _TEXT_FIELDS, path)
        text = raw.get("text")
        if not isinstance(text, str) or not 1 <= len(text) <= MAX_TEXT_LENGTH or not text.strip():
            raise RecipeError(
                f"{path}.text must be a nonblank string of at most {MAX_TEXT_LENGTH} characters"
            )
        font = raw.get("font")
        if not isinstance(font, str) or font not in FONTS:
            raise RecipeError(f"{path}.font must be one of {sorted(FONTS)}")
        spec = FONTS[font]
        align = raw["align"] if "align" in raw else None
        if "align" in raw and (not isinstance(align, str) or align not in TEXT_ALIGNS):
            raise RecipeError(f"{path}.align must be one of {sorted(TEXT_ALIGNS)}")
        line_height = (
            _line_height(raw["line_height"], f"{path}.line_height")
            if "line_height" in raw
            else None
        )
        glow = _text_glow(raw["glow"], f"{path}.glow") if "glow" in raw else None
        plate = _text_plate(raw["plate"], f"{path}.plate") if "plate" in raw else None
        underline = (
            _text_underline(raw["underline"], f"{path}.underline") if "underline" in raw else None
        )
        tracking = None
        if "tracking" in raw:
            tracking = _finite_float(raw["tracking"], f"{path}.tracking")
            if not _MIN_TRACKING <= tracking <= _MAX_TRACKING:
                raise RecipeError(
                    f"{path}.tracking must be a finite number between "
                    f"{_MIN_TRACKING:g} and {_MAX_TRACKING:g}"
                )
        transform = raw["transform"] if "transform" in raw else None
        if "transform" in raw and (
            not isinstance(transform, str) or transform not in TEXT_TRANSFORMS
        ):
            raise RecipeError(f"{path}.transform must be one of {sorted(TEXT_TRANSFORMS)}")
        max_width = (
            _bounded_integer(
                raw["max_width"], f"{path}.max_width", _MIN_TEXT_MAX_WIDTH, _MAX_TEXT_MAX_WIDTH
            )
            if "max_width" in raw
            else None
        )
        notes.append(
            TextNote(
                text=text,
                at=_canvas_point(raw.get("at"), f"{path}.at", crop, padding),
                font=font,
                size=_bounded_integer(
                    raw.get("size"), f"{path}.size", _MIN_TEXT_SIZE, _MAX_TEXT_SIZE
                ),
                weight=_bounded_integer(
                    raw.get("weight"), f"{path}.weight", spec.min_weight, spec.max_weight
                ),
                color=parse_hex_color(raw.get("color"), f"{path}.color"),
                align=align,
                line_height=line_height,
                glow=glow,
                plate=plate,
                underline=underline,
                tracking=tracking,
                transform=transform,
                max_width=max_width,
            )
        )
    return tuple(notes)


def _line_height(value: object, path: str) -> float:
    number = _finite_float(value, path)
    if not _MIN_LINE_HEIGHT <= number <= _MAX_LINE_HEIGHT:
        raise RecipeError(
            f"{path} must be a finite number between {_MIN_LINE_HEIGHT} and {_MAX_LINE_HEIGHT}"
        )
    return number


def _text_glow(value: object, path: str) -> TextGlow:
    raw = _object(value, {"color", "radius"}, path)
    return TextGlow(
        color=parse_hex_color(raw.get("color"), f"{path}.color"),
        radius=_finite_number(raw.get("radius"), f"{path}.radius", _MAX_GLOW_RADIUS),
    )


def _text_plate(value: object, path: str) -> TextPlate:
    raw = _object(value, {"color", "padding", "corner_radius"}, path)
    return TextPlate(
        color=parse_hex_color(raw.get("color"), f"{path}.color"),
        padding=_bounded_integer(raw.get("padding"), f"{path}.padding", 0, _MAX_PLATE_INSET),
        corner_radius=_bounded_integer(
            raw.get("corner_radius"), f"{path}.corner_radius", 0, _MAX_PLATE_INSET
        ),
    )


def _text_underline(value: object, path: str) -> TextUnderline:
    raw = _object(value, {"color", "width", "style"}, path)
    style = raw.get("style")
    if style not in ("straight", "wave"):
        raise RecipeError(f'{path}.style must be "straight" or "wave"')
    return TextUnderline(
        color=parse_hex_color(raw.get("color"), f"{path}.color"),
        width=_bounded_integer(raw.get("width"), f"{path}.width", 1, _MAX_UNDERLINE_WIDTH),
        style=style,
    )
