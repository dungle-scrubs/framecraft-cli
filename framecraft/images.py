"""Image overlays: assets from ``PROJECT/assets`` pasted onto the canvas.

An image overlay is a small foreign picture - a logo, a cursor, a sticker,
a small inset - the recipe names by bare file name. The asset lives under
the project's ``assets/`` directory and passes the same admission the
project's own source passes (static PNG or JPEG, supported mode, single
frame, pixel ceiling), oriented by its EXIF tag; a name that tries to
escape that directory, by separator or by symlink, rejects at parse time.

Each entry paints once, clipped to the canvas, at its authored top-left
corner: the asset is resized with LANCZOS exactly once when the painted
size differs from its native size, its own alpha survives, and the entry's
opacity multiplies that alpha through one quantized factor,
``int(opacity * 255 + 0.5)``, the same single quantization every other
alpha in a recipe takes.

Every failure here is a ``ProjectError``, so the CLI surface stays one
diagnostic line whatever step of the load admits or refuses the asset.
"""

from __future__ import annotations

import hashlib
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from PIL import Image

from .project import ProjectError, open_admitted_image
from .schema import ImageOverlay, Recipe, padding_sides

ASSETS_DIRNAME = "assets"


@dataclass(frozen=True)
class AssetFacts:
    """The admitted facts of one asset: its digest and oriented size."""

    sha256: str
    width: int
    height: int


def asset_path(project_dir: Path, name: str, path: str) -> Path:
    """Resolve one admitted asset name inside ``PROJECT/assets``.

    The name must already match the bare-file-name pattern the schema
    checks; here it must also resolve inside the project's ``assets``
    directory, symlinks included, so no overlay reads pixels from outside
    the project.
    """
    assets = project_dir / ASSETS_DIRNAME
    resolved_assets = assets.resolve()
    resolved = (assets / name).resolve()
    if resolved != resolved_assets and not resolved.is_relative_to(resolved_assets):
        raise ProjectError(f'{path}.file "{name}" must resolve inside PROJECT/{ASSETS_DIRNAME}')
    return resolved


@contextmanager
def open_asset(path: Path, label: str) -> Iterator[Image.Image]:
    """Open one asset stream and admit it; read failures name the label."""
    try:
        stream = path.open("rb")
    except OSError as exc:
        raise ProjectError(f"cannot read {label}: {exc}") from exc
    with stream:
        with open_admitted_image(stream, label) as oriented:
            yield oriented


def load_asset_facts(project_dir: Path, name: str, path: str) -> AssetFacts:
    """Hash and admit one recipe-referenced asset, oriented by its EXIF tag."""
    resolved = asset_path(project_dir, name, path)
    try:
        with resolved.open("rb") as stream:
            digest = hashlib.file_digest(stream, "sha256").hexdigest()
    except OSError as exc:
        raise ProjectError(
            f'{path}.file "{name}" cannot be read from PROJECT/{ASSETS_DIRNAME}'
        ) from exc
    with open_asset(resolved, path) as oriented:
        return AssetFacts(digest, oriented.width, oriented.height)


def paint_images(canvas: Image.Image, recipe: Recipe, project_dir: Path) -> None:
    """Paint every image overlay in recipe order, clipped to the canvas."""
    sides = padding_sides(recipe.padding)
    for index, overlay in enumerate(recipe.images or ()):
        _paint_overlay(canvas, recipe, sides, project_dir, overlay, f"images[{index}]")


def _paint_overlay(
    canvas: Image.Image,
    recipe: Recipe,
    sides,
    project_dir: Path,
    overlay: ImageOverlay,
    path: str,
) -> None:
    """Paste one admitted asset at its authored corner, canvas-clipped."""
    origin_x = overlay.at.x - recipe.crop.x + sides.left
    origin_y = overlay.at.y - recipe.crop.y + sides.top
    painted_width, painted_height = overlay.painted_size
    box = _visible_box(
        (origin_x, origin_y, origin_x + painted_width, origin_y + painted_height),
        canvas.size,
    )
    if box is None:
        return
    # The parse admitted this asset already; resolving and opening it again
    # keeps the painter independent of the parse's file handles.
    with open_asset(asset_path(project_dir, overlay.file, path), path) as oriented:
        image = oriented.convert("RGBA")
    try:
        if image.size != overlay.painted_size:
            resized = image.resize(overlay.painted_size, Image.Resampling.LANCZOS)
            image.close()
            image = resized
        alpha = image.getchannel("A")
        if overlay.alpha < 255:
            scaled = alpha.point(lambda value, a=overlay.alpha: (value * a + 127) // 255)
            alpha.close()
            alpha = scaled
        offset_x = box[0] - origin_x
        offset_y = box[1] - origin_y
        part = (
            offset_x,
            offset_y,
            offset_x + box[2] - box[0],
            offset_y + box[3] - box[1],
        )
        with image.crop(part) as visible, alpha.crop(part) as mask:
            with visible.convert("RGB") as rgb_part:
                canvas.paste(rgb_part, box, mask)
    finally:
        image.close()


def _visible_box(
    box: tuple[int, int, int, int], size: tuple[int, int]
) -> tuple[int, int, int, int] | None:
    """Intersect a painted box with the half-open canvas; None when gone."""
    x0 = max(box[0], 0)
    y0 = max(box[1], 0)
    x1 = min(box[2], size[0])
    y1 = min(box[3], size[1])
    if x1 <= x0 or y1 <= y0:
        return None
    return (x0, y0, x1, y1)
