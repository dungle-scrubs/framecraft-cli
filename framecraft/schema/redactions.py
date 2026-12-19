"""The redaction layer: source-anchored regions removed before any read."""

from __future__ import annotations

from dataclasses import dataclass

from .core import RecipeError, SourceInfo, _bounded_integer, _integer, _object, parse_hex_color


@dataclass(frozen=True)
class Redaction:
    """One source-anchored region whose pixels are removed before anything reads them."""

    x: int
    y: int
    width: int
    height: int
    mode: str
    color: str | None = None
    block: int | None = None

    def as_dict(self) -> dict[str, object]:
        result: dict[str, object] = {
            "x": self.x,
            "y": self.y,
            "width": self.width,
            "height": self.height,
            "mode": self.mode,
        }
        if self.color is not None:
            result["color"] = self.color
        if self.block is not None:
            result["block"] = self.block
        return result


_REDACTION_MODES = ("fill", "pixelate")


def _redactions(value: object, source: SourceInfo) -> tuple[Redaction, ...]:
    """Parse the optional redaction array; every entry names exactly one mode.

    A redaction rectangle follows the spotlight region rules: nonnegative
    integer `x`/`y`, positive integer `width`/`height`, no booleans, and the
    whole rectangle inside the EXIF-oriented source. It need not intersect
    the crop, so it stays anchored for a later crop.
    """
    if not isinstance(value, list) or not value:
        raise RecipeError("redactions must be a nonempty array of redaction objects")
    redactions: list[Redaction] = []
    for index, item in enumerate(value):
        path = f"redactions[{index}]"
        raw = _object(item, {"x", "y", "width", "height", "mode", "color", "block"}, path)
        mode = raw.get("mode")
        if mode not in _REDACTION_MODES:
            raise RecipeError(f'{path}.mode must be "fill" or "pixelate"')
        x = _integer(raw.get("x"), f"{path}.x", 0)
        y = _integer(raw.get("y"), f"{path}.y", 0)
        width = _integer(raw.get("width"), f"{path}.width", 1)
        height = _integer(raw.get("height"), f"{path}.height", 1)
        if x + width > source.width or y + height > source.height:
            raise RecipeError(f"{path} must lie fully inside source")
        color = None
        block = None
        if mode == "fill":
            if "block" in raw:
                raise RecipeError(f'{path}.block is not valid when mode is "fill"')
            if "color" not in raw:
                raise RecipeError(f'{path}.color is required when mode is "fill"')
            color = parse_hex_color(raw["color"], f"{path}.color")
        else:
            if "color" in raw:
                raise RecipeError(f'{path}.color is not valid when mode is "pixelate"')
            if "block" not in raw:
                raise RecipeError(f'{path}.block is required when mode is "pixelate"')
            block = _bounded_integer(raw["block"], f"{path}.block", 8, 256)
        redactions.append(Redaction(x, y, width, height, mode, color, block))
    return tuple(redactions)
