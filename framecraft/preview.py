"""Gridded preview PNGs: a working aid for picking source-pixel coordinates.

The calling agent reads a downscaled view of an image and must otherwise
convert what it sees into source pixels by hand. ``preview`` writes one PNG
that removes the arithmetic: the composition (or, with ``--source``, the
whole EXIF-oriented source with only the redactions applied) downscaled to
at most the requested width, with a labelled source-pixel grid on top. Grid
lines sit at source coordinates that are multiples of the step, padding
included, and every line carries its source coordinate as a small mono
label, so a coordinate can be read straight off the image.

A preview is a working aid, never an export: no report is written, render
stays the only way to produce the artifact, and redactions always apply so
a preview never reveals pixels the recipe hides.
"""

from __future__ import annotations

import math
from collections.abc import Iterator
from contextlib import AbstractContextManager, contextmanager
from pathlib import Path
from typing import BinaryIO

from PIL import Image, ImageDraw, ImageFont

from .callouts import CalloutError, resolve_callouts
from .files import new_files, replaced_files
from .fonts import load_font
from .project import SOURCE_FILENAME, ProjectError, load_recipe, open_source
from .redactions import apply_redactions
from .render import paint_composition, refuse_protected_paths
from .schema import Recipe, output_size, padding_sides

# The default preview width and the admitted --max-width band.
DEFAULT_MAX_WIDTH = 1600
_MIN_MAX_WIDTH = 200
_MAX_MAX_WIDTH = 8000
# The admitted --grid band, in source pixels.
_MIN_GRID_STEP = 1
_MAX_GRID_STEP = 100_000
# Grid lines land at most this many preview pixels apart, so the labels stay
# readable; the automatic step is the smallest 1/2/5-times-a-power-of-ten
# value that reaches it.
_TARGET_GRID_SPACING = 80
# Line ink: #FF2BD6 at 50 percent opacity; the origin lines are opaque.
_GRID_COLOR = (255, 43, 214)
_GRID_ALPHA = int(0.5 * 255 + 0.5)
# Label ink: white text at mono 12/500 on a #1E1A16 plate with 2px padding,
# the plate's top-left corner 2px right of and below the line's start.
_LABEL_PLATE = (30, 26, 22)
_LABEL_TEXT = (255, 255, 255)
_LABEL_FONT_KEY = "mono"
_LABEL_FONT_SIZE = 12
_LABEL_FONT_WEIGHT = 500
_LABEL_PADDING = 2
_LABEL_OFFSET = 2

# A drawn target: a 2 pixel #00C2FF outline on the downscaled image, its
# name labelled at the outline's top-left corner in the grid label style.
_TARGET_COLOR = (0, 194, 255)
_TARGET_OUTLINE_WIDTH = 2

# One shown rectangle in source pixels: x, y, width, height.
Shown = tuple[int, int, int, int]


class PreviewError(RuntimeError):
    """A preview request is invalid for a user-visible reason."""


def preview_project(
    project_dir: Path,
    output: Path,
    max_width: int = DEFAULT_MAX_WIDTH,
    grid_step: int | None = None,
    source: bool = False,
    force: bool = False,
    targets: bool = False,
) -> dict:
    """Write one gridded working-aid PNG and describe it; never an export."""
    if output.suffix.lower() != ".png":
        raise PreviewError(f"output path must end in .png: {output}")
    if not _MIN_MAX_WIDTH <= max_width <= _MAX_MAX_WIDTH:
        raise PreviewError(
            f"--max-width must be an integer from {_MIN_MAX_WIDTH} through {_MAX_MAX_WIDTH}"
        )
    if grid_step is not None and not _MIN_GRID_STEP <= grid_step <= _MAX_GRID_STEP:
        raise PreviewError(
            f"--grid must be an integer from {_MIN_GRID_STEP} through {_MAX_GRID_STEP}"
        )
    loaded = load_recipe(project_dir)
    recipe = loaded.recipe
    try:
        callouts = resolve_callouts(recipe)
    except CalloutError as exc:
        raise PreviewError(str(exc)) from exc
    if source:
        with _source_canvas(project_dir, recipe) as base:
            shown = (0, 0, base.width, base.height)
            downscaled = _downscale(base, max_width)
    else:
        with paint_composition(project_dir, recipe, callouts) as base:
            shown = _canvas_shown(recipe)
            downscaled = _downscale(base, max_width)
    try:
        step = grid_step if grid_step is not None else _automatic_step(shown, downscaled.size)
        _paint_grid(downscaled, shown, step)
        drawn = 0
        if targets:
            drawn = _paint_targets(downscaled, shown, recipe.targets or {})
        with downscaled.convert("RGB") as preview:
            _write_png(preview, project_dir, output, force)
        result = {
            "output": str(output),
            "mode": "source" if source else "composition",
            "size": [downscaled.width, downscaled.height],
            "scale": round(downscaled.width / shown[2], 4),
            "grid_step": step,
            "shown": {"x": shown[0], "y": shown[1], "width": shown[2], "height": shown[3]},
        }
        if targets:
            result["targets"] = drawn
        return result
    finally:
        downscaled.close()


def _canvas_shown(recipe: Recipe) -> Shown:
    """The composition's source-space rectangle: the whole output canvas."""
    sides = padding_sides(recipe.padding)
    width, height = output_size(recipe.crop, recipe.padding)
    return (recipe.crop.x - sides.left, recipe.crop.y - sides.top, width, height)


@contextmanager
def _source_canvas(project_dir: Path, recipe: Recipe) -> Iterator[Image.Image]:
    """The whole EXIF-oriented source with only the redactions applied."""
    try:
        with (project_dir / SOURCE_FILENAME).open("rb") as stream:
            with open_source(stream, recipe.source) as opened:
                with opened.image.convert("RGBA") as rgba:
                    # Redactions always apply, so the preview never reveals
                    # pixels the recipe hides.
                    apply_redactions(rgba, recipe)
                    with rgba.convert("RGB") as base:
                        yield base
    except OSError as exc:
        raise ProjectError(f"cannot read source: {exc}") from exc


def _downscale(base: Image.Image, max_width: int) -> Image.Image:
    """The image shrunk to at most max_width pixels wide, never upscaled."""
    scale = min(1.0, max_width / base.width)
    size = (max(1, round(base.width * scale)), max(1, round(base.height * scale)))
    if size == base.size:
        return base.convert("RGBA")
    with base.resize(size, Image.Resampling.LANCZOS) as scaled:
        return scaled.convert("RGBA")


def _automatic_step(shown: Shown, size: tuple[int, int]) -> int:
    """The smallest 1/2/5-times-a-power-of-ten step at least 80/scale wide."""
    needed = _TARGET_GRID_SPACING * shown[2] / size[0]
    power = 1
    while needed > 5 * power:
        power *= 10
    for candidate in (power, 2 * power, 5 * power):
        if candidate >= needed:
            return candidate
    return 5 * power


def _paint_grid(image: Image.Image, shown: Shown, step: int) -> None:
    """Draw the labelled source-pixel grid on the downscaled RGBA image."""
    width, height = image.size
    scale_x = width / shown[2]
    scale_y = height / shown[3]
    font = load_font(_LABEL_FONT_KEY, _LABEL_FONT_SIZE, _LABEL_FONT_WEIGHT)
    with Image.new("RGBA", image.size, (0, 0, 0, 0)) as overlay:
        draw = ImageDraw.Draw(overlay)
        labels: list[tuple[int, int, str]] = []
        for axis, span in ((0, shown[2]), (1, shown[3])):
            scale = scale_x if axis == 0 else scale_y
            limit = width if axis == 0 else height
            first = -(-shown[axis] // step) * step
            for coordinate in range(first, shown[axis] + span, step):
                position = math.floor((coordinate - shown[axis]) * scale + 0.5)
                if not 0 <= position < limit:
                    continue
                alpha = 255 if coordinate == 0 else _GRID_ALPHA
                if axis == 0:
                    draw.line((position, 0, position, height - 1), fill=(*_GRID_COLOR, alpha))
                    labels.append((position + _LABEL_OFFSET, _LABEL_OFFSET, str(coordinate)))
                else:
                    draw.line((0, position, width - 1, position), fill=(*_GRID_COLOR, alpha))
                    labels.append((_LABEL_OFFSET, position + _LABEL_OFFSET, str(coordinate)))
        image.alpha_composite(overlay)
    _paint_labels(image, labels, font)


def _paint_targets(image: Image.Image, shown: Shown, targets: dict[str, dict[str, object]]) -> int:
    """Outline every target that intersects the shown area; return the count.

    Each outline lands on the downscaled image at the same half-up rounded
    positions the grid maps source coordinates to, two pixels wide in
    #00C2FF, with the target's name on a label plate at the outline's
    top-left corner. A target is clamped to the shown area first and its
    outline to the preview's bounds, so a target on the last row or column
    still shows ink. The count is the number of targets drawn, which the
    command reports under ``targets``.
    """
    ink = (*_TARGET_COLOR, 255)
    draw = ImageDraw.Draw(image)
    font = load_font(_LABEL_FONT_KEY, _LABEL_FONT_SIZE, _LABEL_FONT_WEIGHT)
    labels: list[tuple[int, int, str]] = []
    drawn = 0
    for name, entry in targets.items():
        x, y, width, height = entry["x"], entry["y"], entry["width"], entry["height"]
        if not _positive_overlap((x, y, width, height), shown):
            continue
        drawn += 1
        left, right = _outline_span(x - shown[0], width, shown[2], image.width)
        top, bottom = _outline_span(y - shown[1], height, shown[3], image.height)
        box = (left, top, right, bottom)
        # For narrow boxes the two strokes meet. Fill the box directly
        # so Pillow never draws an inverted inner edge.
        if min(right - left + 1, bottom - top + 1) <= 2 * _TARGET_OUTLINE_WIDTH:
            draw.rectangle(box, fill=ink)
        else:
            draw.rectangle(box, outline=ink, width=_TARGET_OUTLINE_WIDTH)
        labels.append((left, top, name))
    _paint_labels(image, labels, font)
    return drawn


def _outline_span(start: int, length: int, shown: int, pixels: int) -> tuple[int, int]:
    """Map an intersecting source interval to inclusive preview pixels."""
    scale = pixels / shown
    first = math.floor(start * scale + 0.5)
    stop = math.floor((start + length) * scale + 0.5)
    # Keep room for the stroke even if rounding puts first past the last pixel.
    first = max(0, min(first, pixels - _TARGET_OUTLINE_WIDTH))
    stop = min(pixels, max(stop, first + _TARGET_OUTLINE_WIDTH))
    return first, stop - 1


def _positive_overlap(first: Shown, second: Shown) -> bool:
    """Whether two half-open x/y/width/height rectangles share positive area."""
    return (
        first[0] < second[0] + second[2]
        and second[0] < first[0] + first[2]
        and first[1] < second[1] + second[3]
        and second[1] < first[1] + first[3]
    )


def _paint_labels(
    image: Image.Image, labels: list[tuple[int, int, str]], font: ImageFont.FreeTypeFont
) -> None:
    """Draw one coordinate label per grid line; labels past the edge skip."""
    draw = ImageDraw.Draw(image)
    with Image.new("L", (1, 1)) as scratch:
        measure = ImageDraw.Draw(scratch)
        for x, y, text in labels:
            box = measure.textbbox((0, 0), text, font=font)
            plate = (
                x,
                y,
                x + box[2] - box[0] + 2 * _LABEL_PADDING,
                y + box[3] - box[1] + 2 * _LABEL_PADDING,
            )
            if plate[2] > image.width or plate[3] > image.height:
                continue
            draw.rectangle(plate, fill=(*_LABEL_PLATE, 255))
            draw.text(
                (x - box[0] + _LABEL_PADDING, y - box[1] + _LABEL_PADDING),
                text,
                font=font,
                fill=(*_LABEL_TEXT, 255),
            )


def _write_png(image: Image.Image, project_dir: Path, output: Path, force: bool) -> None:
    """Write the PNG, replacing an existing file only with force."""
    if force:
        refuse_protected_paths(project_dir, output)
        files: AbstractContextManager[tuple[BinaryIO, ...]] = replaced_files(output)
    else:
        files = new_files(output)
    try:
        with files as (stream,):
            image.save(stream, format="PNG")
    except FileExistsError as exc:
        raise PreviewError(
            f"output already exists (pass --force to replace it): {exc.filename}"
        ) from exc
    except OSError as exc:
        raise PreviewError(f"cannot write output: {exc}") from exc
