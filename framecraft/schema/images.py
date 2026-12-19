"""The image layer: asset-admitted overlays pasted onto the canvas."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from .core import (
    ASSET_FILE_NAME,
    CropBox,
    PaddingSides,
    Point,
    RecipeError,
    _any_integer,
    _bounded_integer,
    _intersects,
    _number_in_unit_interval,
    _object,
    canvas_box,
)

_MAX_IMAGE_WIDTH = 20_000


@dataclass(frozen=True)
class ImageOverlay:
    """One image asset pasted onto the canvas: a logo, cursor, sticker or inset.

    ``file`` names an asset under ``PROJECT/assets``; the resolved facts
    (the asset bytes' digest, its EXIF-oriented native size and the painted
    size the width resolves to) are admitted once, at parse time, so every
    consumer - painter, report and measure - shares the same geometry.
    """

    file: str
    at: Point
    width: int
    opacity: float | None = None
    alpha: int = 255
    sha256: str = ""
    native_size: tuple[int, int] = (0, 0)
    painted_size: tuple[int, int] = (0, 0)

    def as_dict(self) -> dict[str, object]:
        result: dict[str, object] = {
            "file": self.file,
            "at": self.at.as_dict(),
            "width": self.width,
        }
        if self.opacity is not None:
            result["opacity"] = self.opacity
        return result


def _images(
    value: object,
    project_dir: Path,
    crop: CropBox,
    padding: int | PaddingSides,
) -> tuple[ImageOverlay, ...]:
    """Parse the optional image-overlay array, admitting every asset now.

    The asset facts a render, a report and a measure all need - the bytes'
    digest, the EXIF-oriented native size, the painted size the entry's
    width resolves to - are resolved here, once, so a changed asset on a
    later render is caught as a recipe parse failure, never as a silent
    repaint.
    """
    if not isinstance(value, list) or not value:
        raise RecipeError("images must be a nonempty array of image objects")
    # Imported here rather than at the top: the product images.py owns
    # the asset loading and painting, and it imports names from this
    # package, so the two modules cannot import each other at module scope.
    from ..images import load_asset_facts

    canvas = canvas_box(crop, padding)
    overlays: list[ImageOverlay] = []
    for index, item in enumerate(value):
        path = f"images[{index}]"
        raw = _object(item, {"file", "at", "width", "opacity"}, path)
        name = raw.get("file")
        if not isinstance(name, str) or not ASSET_FILE_NAME.fullmatch(name):
            raise RecipeError(
                f"{path}.file must be a bare file name of at most 80 characters "
                "(letters, digits, dot, underscore or hyphen; no path separators)"
            )
        facts = load_asset_facts(project_dir, name, path)
        at = _object(raw.get("at"), {"x", "y"}, f"{path}.at")
        x = _any_integer(at.get("x"), f"{path}.at.x")
        y = _any_integer(at.get("y"), f"{path}.at.y")
        width = _bounded_integer(raw.get("width"), f"{path}.width", 1, _MAX_IMAGE_WIDTH)
        opacity = (
            _number_in_unit_interval(raw["opacity"], f"{path}.opacity")
            if "opacity" in raw
            else None
        )
        # The painted height follows the native aspect ratio; the width is
        # the entry's own, and neither may fall to zero.
        painted_height = max(1, round(facts.height * width / facts.width))
        if not _intersects(CropBox(x, y, width, painted_height), canvas):
            raise RecipeError(f"{path} must overlap the canvas")
        overlays.append(
            ImageOverlay(
                file=name,
                at=Point(x, y),
                width=width,
                opacity=opacity,
                alpha=255 if opacity is None else int(opacity * 255 + 0.5),
                sha256=facts.sha256,
                native_size=(facts.width, facts.height),
                painted_size=(width, painted_height),
            )
        )
    return tuple(overlays)
