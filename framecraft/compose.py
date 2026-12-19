"""Multi-image compositions: join finished images into one.

A composition file names two to twelve finished images - the before and
after of a change, or a short sequence of steps - and this module joins
them at native size onto a solid or gradient background, in order, with a
gap and a padding, aligned on the cross axis. Output publication (format
by suffix, exclusive creation or ``--force`` replacement, the paired
report) is the same door render uses; the inputs and the composition file
itself are never replaced.
"""

from __future__ import annotations

import hashlib
import warnings
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO

from PIL import Image, ImageOps, UnidentifiedImageError

from .render import (
    background_canvas,
    final_size,
    resolve_output_format,
    write_outputs,
)
from .schema import (
    MAX_PIXELS,
    MAX_RECIPE_BYTES,
    BackgroundGradient,
    Export,
    RecipeError,
    decode_bounded_json,
    parse_background,
    parse_export,
)

# A composition is as bounded as a recipe: the same byte ceiling, the same
# strict decode, its own file named in every failure.
MAX_COMPOSITION_BYTES = MAX_RECIPE_BYTES
# The image count bounds: a pair through a short sequence.
MIN_IMAGES = 2
MAX_IMAGES = 12
# Gap and padding bounds, in native pixels.
_MAX_SPACING = 2000
# The static formats a composition input may take.
_COMPOSITION_FORMATS = frozenset({"PNG", "JPEG", "WEBP"})

_LAYOUTS = ("row", "column")
_ALIGNS = ("start", "center", "end")

_COMPOSITION_FIELDS = {
    "version",
    "layout",
    "gap",
    "padding",
    "background",
    "images",
    "align",
    "export",
}


class ComposeError(RuntimeError):
    """A composition operation failed for a user-visible reason."""


@dataclass(frozen=True)
class ComposedImage:
    """One admitted input: its written path, resolved path, digest and size."""

    written: str
    path: Path
    sha256: str
    size: tuple[int, int]


@dataclass(frozen=True)
class Composition:
    """A parsed composition, its images admitted and sized."""

    layout: str
    gap: int
    padding: int
    align: str
    background: str | BackgroundGradient
    images: tuple[ComposedImage, ...]
    export: Export | None
    sha256: str = ""


def compose_images(composition_path: Path, output: Path, force: bool = False) -> dict:
    """Join the composition's images into one output and its paired report."""
    output_format = resolve_output_format(output)
    composition = _load_composition(composition_path)
    export = composition.export
    quality = export.quality if export is not None else None
    if quality is not None and output_format == "PNG":
        raise ComposeError("export.quality applies only to .jpg, .jpeg and .webp outputs")
    report_path = output.with_suffix(".report.json")
    if force:
        _refuse_protected_paths(composition_path, composition.images, output, report_path)
    native, positions = _layout(composition)
    width, height = native
    if width * height > MAX_PIXELS:
        raise ComposeError(f"composition exceeds {MAX_PIXELS} pixel admission limit")
    with background_canvas(composition.background, width, height) as canvas:
        for image, placed_at in zip(composition.images, positions, strict=True):
            _composite_image(canvas, image, placed_at)
        with canvas.convert("RGB") as rgb:
            final = final_size(native, export)
            if final == native:
                report = write_outputs(
                    rgb,
                    output,
                    report_path,
                    output_format,
                    quality,
                    force,
                    lambda output_sha: _build_report(
                        composition, output_sha, native, final, output_format
                    ),
                )
            else:
                with rgb.resize(final, Image.Resampling.LANCZOS) as scaled:
                    report = write_outputs(
                        scaled,
                        output,
                        report_path,
                        output_format,
                        quality,
                        force,
                        lambda output_sha: _build_report(
                            composition, output_sha, native, final, output_format
                        ),
                    )
    return report


def _load_composition(composition_path: Path) -> Composition:
    """Read, decode and parse the composition, admitting every image."""
    label = composition_path.name
    try:
        with composition_path.open("rb") as stream:
            data = stream.read(MAX_COMPOSITION_BYTES + 1)
    except OSError as exc:
        raise ComposeError(f"cannot read {label}: {exc}") from exc
    digest = hashlib.sha256(data).hexdigest()
    try:
        value = decode_bounded_json(data, label, MAX_COMPOSITION_BYTES)
    except RecipeError as exc:
        raise ComposeError(str(exc)) from exc
    if not isinstance(value, dict):
        raise ComposeError(f"{label} must be a JSON object")
    extras = value.keys() - _COMPOSITION_FIELDS
    if extras:
        raise ComposeError(f"composition has unknown fields: {sorted(extras)}")
    version = value.get("version")
    if type(version) is not int or version != 1:
        raise ComposeError("version must be 1")
    layout = value.get("layout")
    if not isinstance(layout, str) or layout not in _LAYOUTS:
        raise ComposeError('layout must be "row" or "column"')
    gap = value.get("gap")
    if type(gap) is not int or not 0 <= gap <= _MAX_SPACING:
        raise ComposeError(f"gap must be an integer from 0 through {_MAX_SPACING}")
    padding = value.get("padding")
    if type(padding) is not int or not 0 <= padding <= _MAX_SPACING:
        raise ComposeError(f"padding must be an integer from 0 through {_MAX_SPACING}")
    align = value.get("align", "center")
    if not isinstance(align, str) or align not in _ALIGNS:
        raise ComposeError('align must be "start", "center" or "end"')
    try:
        background = parse_background(value.get("background"))
        export = parse_export(value["export"]) if "export" in value else None
    except RecipeError as exc:
        raise ComposeError(str(exc)) from exc
    if not isinstance(background, (str, BackgroundGradient)):
        # A backdrop is a render background: it is built from a project's
        # redacted crop or a project asset, and a composition has neither.
        raise ComposeError("composition.background must be a hex color or a linear gradient")
    images = _parse_images(value.get("images"), composition_path.parent)
    return Composition(
        layout=layout,
        gap=gap,
        padding=padding,
        align=align,
        background=background,
        images=images,
        export=export,
        sha256=digest,
    )


def _parse_images(value: object, base: Path) -> tuple[ComposedImage, ...]:
    """Parse the images array and admit every image it names."""
    if not isinstance(value, list) or not MIN_IMAGES <= len(value) <= MAX_IMAGES:
        raise ComposeError(
            f"images must be an array of {MIN_IMAGES} through {MAX_IMAGES} nonempty strings"
        )
    images: list[ComposedImage] = []
    for index, written in enumerate(value):
        if not isinstance(written, str) or not written:
            raise ComposeError(f"images[{index}] must be a nonempty string")
        path = base / written
        try:
            with path.open("rb") as stream:
                digest = hashlib.file_digest(stream, "sha256").hexdigest()
                stream.seek(0)
                with _open_image(stream, written) as oriented:
                    size = (oriented.width, oriented.height)
        except OSError as exc:
            raise ComposeError(f"cannot read image {written}: {exc}") from exc
        images.append(ComposedImage(written=written, path=path, sha256=digest, size=size))
    return tuple(images)


@contextmanager
def _open_image(stream: BinaryIO, written: str) -> Iterator[Image.Image]:
    """Open, admit and EXIF-orient one composition input, no digest check.

    The admission mirrors the project source's: a static PNG, JPEG or WebP
    under the shared pixel ceiling, single frame, oriented by its EXIF tag.
    The decoded image is valid only within this context; the caller owns
    the stream.
    """
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            image = Image.open(stream)
    except (Image.DecompressionBombWarning, Image.DecompressionBombError) as exc:
        raise ComposeError(f"image {written} exceeds {MAX_PIXELS} pixel admission limit") from exc
    except UnidentifiedImageError as exc:
        raise ComposeError(f"cannot identify image {written} as a PNG, JPEG or WebP") from exc
    except (OSError, ValueError, SyntaxError) as exc:
        raise ComposeError(f"cannot open image {written}: {exc}") from exc
    with image:
        try:
            image_format = image.format
            if image_format not in _COMPOSITION_FORMATS:
                raise ComposeError(
                    f"unsupported image format for {written}: {image_format!r}; "
                    "expected PNG, JPEG or WebP"
                )
            if image.width * image.height > MAX_PIXELS:
                raise ComposeError(f"image {written} exceeds {MAX_PIXELS} pixel admission limit")
            if getattr(image, "n_frames", 1) != 1:
                raise ComposeError(
                    f"image {written} has multiple frames (animation); "
                    "only single-frame inputs are accepted"
                )
            ImageOps.exif_transpose(image, in_place=True)
        except (OSError, ValueError, SyntaxError, Image.DecompressionBombError) as exc:
            raise ComposeError(f"cannot decode/orient image {written}: {exc}") from exc
        yield image


def _layout(composition: Composition) -> tuple[tuple[int, int], tuple[tuple[int, int], ...]]:
    """The native canvas size and each image's top-left corner, in canvas pixels.

    The main axis carries the sum of the image extents plus the gaps and
    twice the padding; the cross axis carries the largest image plus twice
    the padding. A smaller image's cross-axis placement follows the align:
    ``start`` keeps it at the padding edge, ``end`` pushes it against the
    far edge, and ``center`` places ``free // 2`` pixels before it.
    """
    row = composition.layout == "row"
    sizes = [image.size for image in composition.images]
    main = [size[0] if row else size[1] for size in sizes]
    cross = [size[1] if row else size[0] for size in sizes]
    cross_extent = max(cross)
    gap = composition.gap
    padding = composition.padding
    main_total = sum(main) + gap * (len(sizes) - 1) + 2 * padding
    cross_total = cross_extent + 2 * padding
    canvas_size = (main_total, cross_total) if row else (cross_total, main_total)
    positions: list[tuple[int, int]] = []
    main_cursor = padding
    for index, cross_size in enumerate(cross):
        free = cross_extent - cross_size
        if composition.align == "start":
            offset = 0
        elif composition.align == "end":
            offset = free
        else:
            offset = free // 2
        cross_start = padding + offset
        if row:
            positions.append((main_cursor, cross_start))
        else:
            positions.append((cross_start, main_cursor))
        main_cursor += main[index] + gap
    return canvas_size, tuple(positions)


def _composite_image(canvas: Image.Image, image: ComposedImage, placed_at: tuple[int, int]) -> None:
    """Paste one admitted image at its native size, alpha respected."""
    with image.path.open("rb") as stream:
        with _open_image(stream, image.written) as oriented:
            if (oriented.width, oriented.height) != image.size:
                raise ComposeError(f"image {image.written} changed size while composing")
            with oriented.convert("RGBA") as rgba:
                canvas.alpha_composite(rgba, placed_at)


def _refuse_protected_paths(
    composition_path: Path,
    images: tuple[ComposedImage, ...],
    *targets: Path,
) -> None:
    """Refuse to replace the composition, an input image, or a directory.

    A forced write replaces files, so it must never replace the
    composition file itself or any image it names, nor a directory that
    happens to sit at an output path. Symlinks are resolved, so an alias
    of a protected file is refused as well.
    """
    composition_resolved = composition_path.resolve()
    protected = {image.path.resolve(): "an input image" for image in images}
    protected[composition_resolved] = "the composition file"
    for path in targets:
        if path.is_dir():
            raise ComposeError(f"cannot replace an existing directory: {path}")
        resolved = path.resolve()
        for candidate, name in protected.items():
            if resolved == candidate:
                raise ComposeError(f"cannot replace {name}: {path}")


def _build_report(
    composition: Composition,
    output_sha: str,
    native: tuple[int, int],
    final: tuple[int, int],
    output_format: str,
) -> dict:
    """The composition report, under the render report's field rules."""
    native_w, native_h = native
    out_w, out_h = final
    positions = _layout(composition)[1]
    report = {
        "version": 1,
        "composition_sha256": composition.sha256,
        "output_sha256": output_sha,
        "layout": composition.layout,
        "gap": composition.gap,
        "padding": composition.padding,
        "align": composition.align,
        "background": (
            composition.background
            if isinstance(composition.background, str)
            else composition.background.as_dict()
        ),
        "images": [
            {
                "path": image.written,
                "sha256": image.sha256,
                "size": list(image.size),
                "placed_at": {"x": placed_at[0], "y": placed_at[1]},
            }
            for image, placed_at in zip(composition.images, positions, strict=True)
        ],
        "output_size": [out_w, out_h],
        "scale": 1 if final == native else out_w / native_w,
    }
    if composition.export is not None:
        report["export"] = composition.export.as_dict()
        report["native_size"] = [native_w, native_h]
    if composition.export is not None or output_format != "PNG":
        report["format"] = output_format
    return report
