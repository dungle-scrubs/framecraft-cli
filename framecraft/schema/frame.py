"""The frame layer: rounded pane corners with shadow, chrome and border."""

from __future__ import annotations

from dataclasses import dataclass

from .core import (
    CropBox,
    PaddingSides,
    RecipeError,
    _bounded_integer,
    _corner_radius,
    _finite_number,
    _number_in_unit_interval,
    _object,
    padding_sides,
    parse_hex_color,
)


@dataclass(frozen=True)
class FrameShadow:
    """Soft shadow of the pane's rounded shape, painted under the pane."""

    offset_x: int
    offset_y: int
    blur: float
    color: str
    opacity: float

    def as_dict(self) -> dict[str, object]:
        return {
            "offset_x": self.offset_x,
            "offset_y": self.offset_y,
            "blur": self.blur,
            "color": self.color,
            "opacity": self.opacity,
        }


@dataclass(frozen=True)
class FrameBorder:
    """Solid ring drawn just outside the window shape, under the pane."""

    color: str
    width: int

    def as_dict(self) -> dict[str, object]:
        return {"color": self.color, "width": self.width}


@dataclass(frozen=True)
class FrameChrome:
    """Browser or window title bar directly above the pane, in the top padding."""

    style: str
    theme: str
    height: int
    title: str | None = None

    def as_dict(self) -> dict[str, object]:
        result: dict[str, object] = {
            "style": self.style,
            "theme": self.theme,
            "height": self.height,
        }
        if self.title is not None:
            result["title"] = self.title
        return result


@dataclass(frozen=True)
class Frame:
    """Rounded-corner pane treatment; corner_radius is required as stored."""

    corner_radius: int
    shadow: FrameShadow | None = None
    chrome: FrameChrome | None = None
    border: FrameBorder | None = None

    def as_dict(self) -> dict[str, object]:
        result: dict[str, object] = {"corner_radius": self.corner_radius}
        if self.shadow is not None:
            result["shadow"] = self.shadow.as_dict()
        if self.chrome is not None:
            result["chrome"] = self.chrome.as_dict()
        if self.border is not None:
            result["border"] = self.border.as_dict()
        return result


def _frame_chrome(value: object, padding: int | PaddingSides) -> FrameChrome:
    """Parse the title bar; it must fit inside the top padding."""
    raw = _object(value, {"style", "theme", "height", "title"}, "frame.chrome")
    style = raw.get("style")
    if not isinstance(style, str) or style not in ("browser", "window"):
        raise RecipeError('frame.chrome.style must be "browser" or "window"')
    theme = raw.get("theme")
    if not isinstance(theme, str) or theme not in ("light", "dark"):
        raise RecipeError('frame.chrome.theme must be "light" or "dark"')
    height = _bounded_integer(raw.get("height"), "frame.chrome.height", 16, 200)
    title = None
    if "title" in raw:
        title = raw["title"]
        if not isinstance(title, str) or not 1 <= len(title) <= 120:
            raise RecipeError("frame.chrome.title must be a string of at most 120 characters")
    if padding_sides(padding).top < height:
        raise RecipeError(f"frame.chrome.height requires padding.top of at least {height}")
    return FrameChrome(style=style, theme=theme, height=height, title=title)


def _frame_border(
    value: object, padding: int | PaddingSides, chrome: FrameChrome | None
) -> FrameBorder:
    """Parse the border ring; every side's padding must give it room.

    The ring sits just outside the window shape, so each side's padding
    must be at least the ring's width, and the top must also hold the bar
    when chrome is present. The check runs against the effective padding,
    aspect growth included, exactly as the render sees it.
    """
    raw = _object(value, {"color", "width"}, "frame.border")
    border = FrameBorder(
        color=parse_hex_color(raw.get("color"), "frame.border.color"),
        width=_bounded_integer(raw.get("width"), "frame.border.width", 1, 64),
    )
    sides = padding_sides(padding)
    requirements = (
        ("top", border.width + (chrome.height if chrome is not None else 0)),
        ("right", border.width),
        ("bottom", border.width),
        ("left", border.width),
    )
    for side, minimum in requirements:
        if getattr(sides, side) < minimum:
            raise RecipeError(f"frame.border.width requires padding.{side} of at least {minimum}")
    return border


def _frame(value: object, crop: CropBox, padding: int | PaddingSides) -> Frame:
    """Parse the optional pane frame; radius fits half the crop's smaller side."""
    raw = _object(value, {"corner_radius", "shadow", "chrome", "border"}, "frame")
    radius = _corner_radius(
        raw.get("corner_radius"), "frame.corner_radius", crop.width, crop.height
    )
    shadow = None
    if "shadow" in raw:
        raw_shadow = _object(
            raw["shadow"],
            {"offset_x", "offset_y", "blur", "color", "opacity"},
            "frame.shadow",
        )
        shadow = FrameShadow(
            offset_x=_bounded_integer(
                raw_shadow.get("offset_x"), "frame.shadow.offset_x", -512, 512
            ),
            offset_y=_bounded_integer(
                raw_shadow.get("offset_y"), "frame.shadow.offset_y", -512, 512
            ),
            blur=_finite_number(raw_shadow.get("blur"), "frame.shadow.blur", 128),
            color=parse_hex_color(raw_shadow.get("color"), "frame.shadow.color"),
            opacity=_number_in_unit_interval(raw_shadow.get("opacity"), "frame.shadow.opacity"),
        )
    chrome = _frame_chrome(raw["chrome"], padding) if "chrome" in raw else None
    border = _frame_border(raw["border"], padding, chrome) if "border" in raw else None
    return Frame(corner_radius=radius, shadow=shadow, chrome=chrome, border=border)
