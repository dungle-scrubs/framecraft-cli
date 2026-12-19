"""The spotlight layer: focus regions with dimming, colour and blur."""

from __future__ import annotations

from dataclasses import dataclass

from .core import (
    CropBox,
    RecipeError,
    SourceInfo,
    _corner_radius,
    _finite_number,
    _intersects,
    _number_in_unit_interval,
    _object,
    _source_rect,
    crop_inside,
    parse_hex_color,
)


@dataclass(frozen=True)
class FocusRegion:
    """A spotlight focus rectangle; corner_radius None means absent, 0 means square."""

    x: int
    y: int
    width: int
    height: int
    corner_radius: int | None = None

    def as_dict(self) -> dict[str, object]:
        result: dict[str, object] = {
            "x": self.x,
            "y": self.y,
            "width": self.width,
            "height": self.height,
        }
        if self.corner_radius is not None:
            result["corner_radius"] = self.corner_radius
        return result


@dataclass(frozen=True)
class Spotlight:
    opacity: float
    regions: tuple[FocusRegion, ...]
    blur_radius: float | None = None
    color: str | None = None

    def as_dict(self) -> dict[str, object]:
        result: dict[str, object] = {"opacity": self.opacity}
        if self.blur_radius is not None:
            result["blur_radius"] = self.blur_radius
        if self.color is not None:
            result["color"] = self.color
        result["regions"] = [region.as_dict() for region in self.regions]
        return result


MAX_BLUR_RADIUS = 64


def _blur_radius(value: object, path: str) -> float:
    """Finite Gaussian standard deviation in native pixels, 0 through 64."""
    return _finite_number(value, path, MAX_BLUR_RADIUS)


def _focus_region(box: dict, path: str) -> FocusRegion:
    """Parse a focus rectangle with an optional corner radius, crop rules intact."""
    rect = _source_rect(box, path)
    corner = (
        _corner_radius(box["corner_radius"], f"{path}.corner_radius", rect.width, rect.height)
        if "corner_radius" in box
        else None
    )
    return FocusRegion(rect.x, rect.y, rect.width, rect.height, corner)


def _spotlight(value: object, source: SourceInfo, crop: CropBox) -> Spotlight:
    raw = _object(value, {"opacity", "regions", "blur_radius", "color"}, "spotlight")
    opacity = _number_in_unit_interval(raw.get("opacity"), "spotlight.opacity")
    blur = (
        _blur_radius(raw["blur_radius"], "spotlight.blur_radius") if "blur_radius" in raw else None
    )
    color = parse_hex_color(raw["color"], "spotlight.color") if "color" in raw else None
    regions_raw = raw.get("regions")
    if not isinstance(regions_raw, list) or not regions_raw:
        raise RecipeError("spotlight.regions must be a nonempty array of rectangles")
    regions: list[FocusRegion] = []
    for index, item in enumerate(regions_raw):
        path = f"spotlight.regions[{index}]"
        region = _focus_region(
            _object(item, {"x", "y", "width", "height", "corner_radius"}, path), path
        )
        if not crop_inside(region, source):
            raise RecipeError(f"{path} must lie fully inside source")
        regions.append(region)
    if not any(_intersects(region, crop) for region in regions):
        raise RecipeError("spotlight.regions needs at least one region intersecting the crop")
    return Spotlight(opacity=opacity, regions=tuple(regions), blur_radius=blur, color=color)
