"""The badge layer: numbered circle badges with optional border rings."""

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
    _object,
    parse_hex_color,
)


@dataclass(frozen=True)
class BadgeBorder:
    """Ring drawn inside a badge's circle edge."""

    color: str
    width: int

    def as_dict(self) -> dict[str, object]:
        return {"color": self.color, "width": self.width}


@dataclass(frozen=True)
class Badge:
    """One numbered circle badge with centred glyph ink above the arrows."""

    text: str
    at: Point
    diameter: int
    color: str
    text_color: str
    font: str
    weight: int
    border: BadgeBorder | None = None

    def as_dict(self) -> dict[str, object]:
        result: dict[str, object] = {
            "text": self.text,
            "at": self.at.as_dict(),
            "diameter": self.diameter,
            "color": self.color,
            "text_color": self.text_color,
            "font": self.font,
            "weight": self.weight,
        }
        if self.border is not None:
            result["border"] = self.border.as_dict()
        return result


_BADGE_FIELDS = {"text", "at", "diameter", "color", "text_color", "font", "weight", "border"}
_MIN_BADGE_DIAMETER = 12
_MAX_BADGE_DIAMETER = 400
_MAX_BADGE_TEXT_LENGTH = 3
_MAX_BADGE_BORDER_WIDTH = 20


def _badge_border(value: object, path: str) -> BadgeBorder:
    raw = _object(value, {"color", "width"}, path)
    return BadgeBorder(
        color=parse_hex_color(raw.get("color"), f"{path}.color"),
        width=_bounded_integer(raw.get("width"), f"{path}.width", 1, _MAX_BADGE_BORDER_WIDTH),
    )


def _badges(value: object, crop: CropBox, padding: int | PaddingSides) -> tuple[Badge, ...]:
    """Parse the optional numbered-badge array; every badge needs its font."""
    if not isinstance(value, list) or not value:
        raise RecipeError("badges must be a nonempty array of badge objects")
    badges: list[Badge] = []
    for index, item in enumerate(value):
        path = f"badges[{index}]"
        raw = _object(item, _BADGE_FIELDS, path)
        text = raw.get("text")
        if (
            not isinstance(text, str)
            or not 1 <= len(text) <= _MAX_BADGE_TEXT_LENGTH
            or not text.strip()
        ):
            raise RecipeError(
                f"{path}.text must be a nonblank string of at most "
                f"{_MAX_BADGE_TEXT_LENGTH} characters"
            )
        font = raw.get("font")
        if not isinstance(font, str) or font not in FONTS:
            raise RecipeError(f"{path}.font must be one of {sorted(FONTS)}")
        spec = FONTS[font]
        border = _badge_border(raw["border"], f"{path}.border") if "border" in raw else None
        badges.append(
            Badge(
                text=text,
                at=_canvas_point(raw.get("at"), f"{path}.at", crop, padding),
                diameter=_bounded_integer(
                    raw.get("diameter"),
                    f"{path}.diameter",
                    _MIN_BADGE_DIAMETER,
                    _MAX_BADGE_DIAMETER,
                ),
                color=parse_hex_color(raw.get("color"), f"{path}.color"),
                text_color=parse_hex_color(raw.get("text_color"), f"{path}.text_color"),
                font=font,
                weight=_bounded_integer(
                    raw.get("weight"), f"{path}.weight", spec.min_weight, spec.max_weight
                ),
                border=border,
            )
        )
    return tuple(badges)
