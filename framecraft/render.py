"""Native-pixel rendering with exclusive output/report creation and owned rollback."""

from __future__ import annotations

import hashlib
import json
import math
from collections.abc import Callable, Iterator
from contextlib import AbstractContextManager, contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO

from PIL import Image, ImageChops, ImageColor, ImageDraw, ImageFilter

from .arrow_profile import template_sha256
from .arrow_svg import paint_styled_arrow
from .badges import paint_badges
from .callouts import CalloutError, ResolvedCallout, resolve_callouts
from .chrome import paint_chrome, window_masks
from .files import new_files, replaced_files
from .fonts import font_sha256
from .images import paint_images
from .project import (
    RECIPE_FILENAME,
    SOURCE_FILENAME,
    ProjectError,
    load_recipe,
    open_source,
)
from .redactions import apply_redactions
from .schema import (
    ORDER_LAYERS,
    Arrow,
    Background,
    BackgroundGradient,
    BlurBackdrop,
    CropBox,
    Export,
    ImageBackdrop,
    LinkedArrow,
    Recipe,
    Spotlight,
    arrow_window,
    output_size,
    padding_sides,
)
from .shapes import paint_shapes
from .styles import StyleUse
from .texts import layout, paint_texts


@dataclass(frozen=True)
class RenderOutcome:
    output_path: Path
    report_path: Path
    result: dict


@dataclass(frozen=True)
class _OutputJob:
    """One render's resolved output, known before a pixel is painted."""

    output: Path
    report_path: Path
    output_format: str
    native_size: tuple[int, int]
    final_size: tuple[int, int]
    recipe: Recipe
    recipe_sha: str
    style: StyleUse | None
    callouts: dict[int, ResolvedCallout]
    force: bool


class RenderError(RuntimeError):
    """A render operation failed for a user-visible reason."""


# The output format follows the output path's suffix, case-insensitively.
_OUTPUT_FORMATS = {
    ".png": "PNG",
    ".jpg": "JPEG",
    ".jpeg": "JPEG",
    ".webp": "WEBP",
}
# The default lossy quality for the formats that have one.
_DEFAULT_QUALITY = 90


def resolve_output_format(output: Path) -> str:
    """The image format an output path asks for; an unknown suffix rejects."""
    image_format = _OUTPUT_FORMATS.get(output.suffix.lower())
    if image_format is None:
        raise RenderError(f"output path must end in .png, .jpg, .jpeg or .webp: {output}")
    return image_format


def final_size(native: tuple[int, int], export: Export | None) -> tuple[int, int]:
    """The output size for the export controls; the native size without them.

    A scale shrinks the native canvas by a factor, and a maximum width
    shrinks it to that width when it is wider. Neither ever upscales.
    """
    width, height = native
    if export is None:
        return width, height
    if export.scale is not None:
        return max(1, round(width * export.scale)), max(1, round(height * export.scale))
    if export.max_width is not None and width > export.max_width:
        return export.max_width, max(1, round(height * export.max_width / width))
    return width, height


def refuse_protected_paths(project_dir: Path, *targets: Path) -> None:
    """Refuse to replace a project artifact or a directory.

    A forced write replaces files, so it must never replace the project's
    own source snapshot or recipe, nor a directory that happens to sit at
    an output path. Symlinks are resolved, so an alias of a project
    artifact is refused as well.
    """
    protected = {
        (project_dir / SOURCE_FILENAME).resolve(): SOURCE_FILENAME,
        (project_dir / RECIPE_FILENAME).resolve(): RECIPE_FILENAME,
    }
    for path in targets:
        if path.is_dir():
            raise RenderError(f"cannot replace an existing directory: {path}")
        target = path.resolve()
        for resolved, name in protected.items():
            if target == resolved:
                raise RenderError(f"cannot replace the project's {name} file: {path}")


@contextmanager
def pre_arrow_canvas(image: Path, recipe: Recipe) -> Iterator[Image.Image]:
    """Yield the crop composited onto the background and spotlighted, pre-arrow.

    This is the single composition every arrow-free fact shares: the source
    snapshot is opened and verified against the recipe, redacted, cropped
    without resampling, alpha-composited exactly once onto the opaque
    background, and dimmed by the spotlight when present. Render continues
    by painting the saved arrows on this canvas; the read-only palette
    command samples it exactly as yielded, so facts and renders can never
    drift apart. Exclusive new-file export stays in render: this context
    manager only reads.
    """
    out_w, out_h = output_size(recipe.crop, recipe.padding)
    try:
        with image.open("rb") as source:
            with open_source(source, recipe.source) as opened:
                crop_box = (
                    recipe.crop.x,
                    recipe.crop.y,
                    recipe.crop.x + recipe.crop.width,
                    recipe.crop.y + recipe.crop.height,
                )
                sides = padding_sides(recipe.padding)
                pane_box = (
                    sides.left,
                    sides.top,
                    sides.left + recipe.crop.width,
                    sides.top + recipe.crop.height,
                )
                with opened.image.convert("RGBA") as rgba:
                    # The redactions replace source pixels before the crop,
                    # so every later layer reads only redacted pixels.
                    apply_redactions(rgba, recipe)
                    with rgba.crop(crop_box) as crop:
                        with backdrop_canvas(recipe, image.parent, crop, out_w, out_h) as canvas:
                            with canvas.crop(pane_box) as pane:
                                if recipe.frame is not None and recipe.frame.shadow is not None:
                                    _paint_frame_shadow(canvas, recipe)
                                # The border ring paints above the shadow and
                                # below the pane, around the whole window
                                # shape, so the shadow follows it outside-in.
                                if recipe.frame is not None and recipe.frame.border is not None:
                                    _paint_frame_border(canvas, recipe)
                                # Chrome paints between the shadow and the pane paste so
                                # the pane never covers the bar, and the pane's own mask
                                # rounds only its bottom corners when a bar sits above.
                                if recipe.frame is not None and recipe.frame.chrome is not None:
                                    paint_chrome(canvas, recipe)
                                pane.alpha_composite(crop, (0, 0))
                                if recipe.spotlight is not None:
                                    _dim_around_regions(pane, recipe, recipe.spotlight)
                                radius = (
                                    recipe.frame.corner_radius if recipe.frame is not None else 0
                                )
                                if radius > 0:
                                    with _pane_shape(recipe) as shape:
                                        pane.putalpha(shape)
                                canvas.alpha_composite(pane, (sides.left, sides.top))
                                yield canvas
    except OSError as exc:
        raise ProjectError(f"cannot read source: {exc}") from exc


def paint_composition(
    project_dir: Path, recipe: Recipe, callouts: dict[int, ResolvedCallout]
) -> Image.Image:
    """The finished RGB canvas for one loaded recipe, before export scaling.

    Render and preview share this single composition path: the verified
    source is composited exactly as ``pre_arrow_canvas`` yields it, then
    the five overlay layers - shapes, images, arrows, badges and texts -
    paint in the order the recipe's ``order`` names, first at the bottom,
    defaulting to shapes, images, arrows, badges, texts. The caller owns
    the returned image and closes it.
    """
    with pre_arrow_canvas(project_dir / SOURCE_FILENAME, recipe) as canvas:
        clip = pane_clip_mask(recipe)
        try:
            for layer in recipe.order or ORDER_LAYERS:
                if layer == "shapes":
                    if recipe.shapes:
                        paint_shapes(canvas, recipe, clip)
                elif layer == "images":
                    if recipe.images:
                        paint_images(canvas, recipe, project_dir)
                elif layer == "arrows":
                    # Arrows paint in array order, legacy and styled forms
                    # alike, linked arrows included as canvas arrows.
                    for index, arrow in enumerate(recipe.arrows or ()):
                        if isinstance(arrow, LinkedArrow):
                            # A linked arrow is a canvas arrow: it reaches from a
                            # margin note into the screenshot.
                            paint_styled_arrow(canvas, recipe, callouts[index].arrow, None)
                            continue
                        # A canvas arrow clips to the whole canvas, never the pane.
                        arrow_clip = None if arrow.layer == "canvas" else clip
                        if arrow.style is None:
                            _draw_arrow(canvas, recipe, arrow, arrow_clip)
                        else:
                            paint_styled_arrow(canvas, recipe, arrow, arrow_clip)
                elif layer == "badges":
                    if recipe.badges:
                        paint_badges(canvas, recipe)
                elif layer == "texts":
                    if recipe.texts:
                        paint_texts(canvas, recipe)
        finally:
            if clip is not None:
                clip.close()
        return canvas.convert("RGB")


def render_project(project_dir: Path, output: Path, force: bool = False) -> RenderOutcome:
    """Render from the unchanged original to two files, replacing them only with force."""
    output_format = resolve_output_format(output)
    loaded = load_recipe(project_dir)
    recipe = loaded.recipe
    report_path = output.with_suffix(".report.json")
    if recipe.export is not None and recipe.export.quality is not None and output_format == "PNG":
        raise RenderError("export.quality applies only to .jpg, .jpeg and .webp outputs")
    if force:
        refuse_protected_paths(project_dir, output, report_path)
    # A linked arrow's endpoints are resolved here, before anything is
    # painted, so a placement failure writes no output at all.
    try:
        callouts = resolve_callouts(recipe)
    except CalloutError as exc:
        raise RenderError(str(exc)) from exc
    native_size = output_size(recipe.crop, recipe.padding)
    final = final_size(native_size, recipe.export)
    job = _OutputJob(
        output=output,
        report_path=report_path,
        output_format=output_format,
        native_size=native_size,
        final_size=final,
        recipe=recipe,
        recipe_sha=loaded.sha256,
        style=loaded.style,
        callouts=callouts,
        force=force,
    )
    with paint_composition(project_dir, recipe, callouts) as rgb:
        if final == native_size:
            report = _write_outputs(rgb, job)
        else:
            with rgb.resize(final, Image.Resampling.LANCZOS) as scaled:
                report = _write_outputs(scaled, job)
    return RenderOutcome(output_path=output, report_path=report_path, result=report)


def _write_outputs(image: Image.Image, job: _OutputJob) -> dict:
    """Write the image and its report for one resolved render job."""
    quality = job.recipe.export.quality if job.recipe.export is not None else None
    return write_outputs(
        image,
        job.output,
        job.report_path,
        job.output_format,
        quality,
        job.force,
        lambda output_sha: _build_report(job, output_sha),
    )


def write_outputs(
    image: Image.Image,
    output: Path,
    report_path: Path,
    output_format: str,
    quality: int | None,
    force: bool,
    build_report: Callable[[str], dict],
) -> dict:
    """Write one finished image and its paired report: the shared publication path.

    Render and compose publish through this one door: the image is saved
    in the requested format, hashed from the bytes on disk, and the report
    built from that digest is written alongside. New paths are reserved
    exclusively; with ``force`` both files are written through sibling
    temporaries and replaced only after every write succeeded.
    """
    try:
        with _output_files(output, report_path, force) as (image_file, report_file):
            _save_image(image, image_file, output_format, quality)
            image_file.flush()
            image_file.seek(0)
            output_sha = hashlib.file_digest(image_file, "sha256").hexdigest()
            report = build_report(output_sha)
            report_file.write((json.dumps(report, indent=2) + "\n").encode("utf-8"))
    except FileExistsError as exc:
        raise RenderError(
            f"output or report already exists (pass --force to replace it): {exc.filename}"
        ) from exc
    except OSError as exc:
        raise RenderError(f"cannot write output/report: {exc}") from exc
    return report


def _output_files(
    output: Path, report_path: Path, force: bool
) -> AbstractContextManager[tuple[BinaryIO, ...]]:
    """The two file streams a publication writes, new or replacing."""
    if force:
        return replaced_files(output, report_path)
    return new_files(output, report_path)


def _save_image(
    image: Image.Image, stream: BinaryIO, output_format: str, quality: int | None
) -> None:
    """Write the finished canvas in the requested format."""
    if output_format == "PNG":
        image.save(stream, format="PNG")
    elif output_format == "JPEG":
        image.save(
            stream,
            format="JPEG",
            quality=quality if quality is not None else _DEFAULT_QUALITY,
            optimize=True,
        )
    else:
        image.save(
            stream,
            format="WEBP",
            quality=quality if quality is not None else _DEFAULT_QUALITY,
            method=6,
        )


# Supersampling of the pane's rounded-corner mask, matching the approved
# frame prototype: the shape is drawn 4x and downsampled with LANCZOS, so
# the pane's corners carry antialiased edges and the screenshot itself is
# never resampled.
_PANE_SUPERSAMPLE = 4
_ALL_CORNERS = (True, True, True, True)


def _rounded_rect_mask(
    width: int, height: int, radius: int, fill: int, corners=_ALL_CORNERS
) -> Image.Image:
    """Antialiased rounded-rectangle L mask of the given native size."""
    scale = _PANE_SUPERSAMPLE
    with Image.new("L", (width * scale, height * scale), 0) as mask:
        ImageDraw.Draw(mask).rounded_rectangle(
            (0, 0, width * scale - 1, height * scale - 1),
            radius * scale,
            fill=fill,
            corners=corners,
        )
        return mask.resize((width, height), Image.Resampling.LANCZOS)


def _rounded_pane_mask(crop: CropBox, radius: int, fill: int, corners=_ALL_CORNERS) -> Image.Image:
    """Antialiased rounded-rectangle L mask of the pane shape."""
    return _rounded_rect_mask(crop.width, crop.height, radius, fill, corners)


def pane_clip_mask(recipe: Recipe) -> Image.Image | None:
    """The pane's rounded mask when a frame rounds it, else None.

    Pane-layer arrow and shape ink stays clipped to the pane, and a rounded
    pane is the rounded shape, not its bounding rectangle: callers intersect
    their ink masks with this so nothing paints over the exposed corners.
    With browser chrome the bar owns the top corners, so the pane mask
    rounds only the bottom pair.
    """
    if recipe.frame is None or recipe.frame.corner_radius == 0:
        return None
    return _pane_shape(recipe)


def _pane_shape(recipe: Recipe) -> Image.Image:
    """The pane's rounded mask: its own rectangle, or the pane slice of the
    bar-plus-pane window when browser chrome sits above it."""
    assert recipe.frame is not None
    if recipe.frame.chrome is not None:
        bar, pane = window_masks(recipe)
        bar.close()
        return pane
    return _rounded_pane_mask(recipe.crop, recipe.frame.corner_radius, 255, _ALL_CORNERS)


def _window_shape(recipe: Recipe) -> tuple[int, int, int, int, int]:
    """The window shape the frame paints around: position, size and radius.

    The shape is the pane, or the bar plus the pane when chrome sits above
    it, inflated by the border ring's width when one is present. The
    shadow, the border ring and the outer rounding all share it.
    """
    assert recipe.frame is not None
    frame = recipe.frame
    sides = padding_sides(recipe.padding)
    bar = frame.chrome.height if frame.chrome is not None else 0
    ring = frame.border.width if frame.border is not None else 0
    return (
        sides.left - ring,
        sides.top - bar - ring,
        recipe.crop.width + 2 * ring,
        recipe.crop.height + bar + 2 * ring,
        frame.corner_radius + ring,
    )


def _paint_frame_shadow(canvas: Image.Image, recipe: Recipe) -> None:
    """Paint the window-shaped shadow on the canvas, beneath the pane.

    The shadow is the window's rounded shape - the pane, the bar-plus-pane
    with chrome, or the border ring's outer shape when a border is present
    - filled at the quantized opacity, offset by the requested
    displacement, Gaussian-blurred by the requested standard deviation,
    and painted in the shadow color through the resulting mask. It never
    reaches above the window because the window itself is pasted after it.
    """
    assert recipe.frame is not None
    shadow = recipe.frame.shadow
    assert shadow is not None
    alpha = int(shadow.opacity * 255 + 0.5)
    if alpha == 0:
        return
    x0, y0, width, height, radius = _window_shape(recipe)
    color = ImageColor.getrgb(shadow.color) + (255,)
    # Blur on a canvas grown by the Gaussian's reach, so a shape shifted
    # past the edge still casts its visible tail; crop back afterwards.
    margin = math.ceil(3.0 * shadow.blur) + 1
    canvas_width, canvas_height = canvas.size
    with _rounded_rect_mask(width, height, radius, alpha) as shape:
        with Image.new("L", (canvas_width + 2 * margin, canvas_height + 2 * margin), 0) as spread:
            spread.paste(
                shape,
                (x0 + shadow.offset_x + margin, y0 + shadow.offset_y + margin),
            )
            if shadow.blur > 0.0:
                with spread.filter(ImageFilter.GaussianBlur(shadow.blur)) as blurred:
                    with blurred.crop(
                        (margin, margin, margin + canvas_width, margin + canvas_height)
                    ) as mask:
                        canvas.paste(color, (0, 0), mask)
            else:
                with spread.crop(
                    (margin, margin, margin + canvas_width, margin + canvas_height)
                ) as mask:
                    canvas.paste(color, (0, 0), mask)


def _paint_frame_border(canvas: Image.Image, recipe: Recipe) -> None:
    """Paint the border ring just outside the window shape, above the shadow.

    One 4x supersampled mask holds the outer rounded rectangle filled and
    the window shape cut out of it, then downsamples with LANCZOS, so the
    ring's corners carry the same antialiased edges as the pane's own and
    the ring's inner boundary sits exactly under the window's edge.
    """
    assert recipe.frame is not None
    frame = recipe.frame
    border = frame.border
    assert border is not None
    x0, y0, width, height, radius = _window_shape(recipe)
    ring = border.width
    scale = _PANE_SUPERSAMPLE
    with Image.new("L", (width * scale, height * scale), 0) as big:
        draw = ImageDraw.Draw(big)
        draw.rounded_rectangle(
            (0, 0, width * scale - 1, height * scale - 1), radius * scale, fill=255
        )
        inner = (
            ring * scale,
            ring * scale,
            (width - ring) * scale - 1,
            (height - ring) * scale - 1,
        )
        draw.rounded_rectangle(inner, frame.corner_radius * scale, fill=0)
        with big.resize((width, height), Image.Resampling.LANCZOS) as ring_mask:
            canvas.paste(
                ImageColor.getrgb(border.color) + (255,),
                (x0, y0, x0 + width, y0 + height),
                ring_mask,
            )


def backdrop_canvas(
    recipe: Recipe, project_dir: Path, crop: Image.Image, width: int, height: int
) -> Image.Image:
    """The whole-canvas background a recipe's background field names.

    A solid colour or a gradient paints as ever. A backdrop paints over the
    whole canvas first: the blurred pane reads only the redacted crop
    handed in, and the image backdrop reads its admitted asset. Everything
    is opaque and deterministic, and the pane is pasted on top later, so a
    backdrop is decoration the screenshot pane sits on.
    """
    background = recipe.background
    if isinstance(background, BlurBackdrop):
        return _blur_backdrop_canvas(background, crop, width, height)
    if isinstance(background, ImageBackdrop):
        return _image_backdrop_canvas(background, project_dir, width, height)
    return background_canvas(background, width, height)


def _cover_size(source: tuple[int, int], width: int, height: int) -> tuple[int, int]:
    """The resized size that covers the canvas, by the larger ratio."""
    scale = max(width / source[0], height / source[1])
    return round(source[0] * scale), round(source[1] * scale)


def _centre_cropped(image: Image.Image, width: int, height: int) -> Image.Image:
    """Centre-crop a covering image to the canvas size."""
    left = (image.width - width) // 2
    top = (image.height - height) // 2
    return image.crop((left, top, left + width, top + height))


def _blur_backdrop_canvas(
    background: BlurBackdrop, crop: Image.Image, width: int, height: int
) -> Image.Image:
    """The cropped, redacted pane blurred to cover the canvas, then dimmed.

    Only the redacted crop reaches the canvas: it is resized once with
    LANCZOS to cover, centre-cropped, Gaussian-blurred by the radius, then
    blended toward the colour through the once-quantized dim alpha.
    """
    with crop.resize(_cover_size(crop.size, width, height), Image.Resampling.LANCZOS) as cover:
        cropped = _centre_cropped(cover, width, height)
        blurred = cropped.filter(ImageFilter.GaussianBlur(background.radius))
        cropped.close()
    dim = background.dim
    if dim is not None:
        alpha = int(dim * 255 + 0.5)
        if alpha:
            color = background.color or "#000000"
            with Image.new("L", (width, height), alpha) as mask:
                blurred.paste(ImageColor.getrgb(color) + (255,), (0, 0, width, height), mask)
    return blurred.convert("RGBA")


def _image_backdrop_canvas(
    background: ImageBackdrop, project_dir: Path, width: int, height: int
) -> Image.Image:
    """One admitted asset resized to cover the canvas, composited on white.

    The asset was admitted at parse time; the painter re-opens it through
    the same admission, resizes once with LANCZOS to cover, centre-crops,
    and composites onto white so any alpha reads against the same base.
    """
    # Imported here rather than at the top: images.py owns the asset
    # loading, and it imports names from this module.
    from .images import asset_path, open_asset

    with open_asset(asset_path(project_dir, background.file, "background"), "background") as asset:
        with asset.convert("RGBA") as image:
            with image.resize(
                _cover_size(image.size, width, height), Image.Resampling.LANCZOS
            ) as cover:
                cropped = _centre_cropped(cover, width, height)
                canvas = Image.new("RGBA", (width, height), (255, 255, 255, 255))
                canvas.alpha_composite(cropped)
                cropped.close()
    return canvas


def background_canvas(background: Background, width: int, height: int) -> Image.Image:
    """Whole-canvas background: the opaque solid color or the linear gradient."""
    if isinstance(background, BackgroundGradient):
        return _linear_gradient(background, width, height).convert("RGBA")
    if not isinstance(background, str):
        # A backdrop never reaches here: it is built from the redacted crop
        # or from its asset in backdrop_canvas, and a composition rejects one.
        raise RenderError("a backdrop background is not usable here")
    return Image.new("RGBA", (width, height), ImageColor.getrgb(background) + (255,))


def _linear_gradient(gradient: BackgroundGradient, width: int, height: int) -> Image.Image:
    """Two-stop linear gradient covering the whole canvas, per pixel, no dithering.

    Angle 0 runs top to bottom and 90 left to right: a pixel's share is the
    projection of its center onto the gradient axis, normalized by the
    projections at the canvas corners (a linear function peaks there), so 180
    and 270 reverse the run and the four right angles stay exact in integer
    arithmetic. Each channel rounds half up once; nothing dithers or samples
    an intermediate palette. Axis-aligned angles replicate one computed row
    or column; diagonal angles evaluate every pixel in deterministic float
    arithmetic.
    """
    start = ImageColor.getrgb(gradient.from_color)
    end = ImageColor.getrgb(gradient.to_color)
    angle = gradient.angle
    if angle % 90 == 0:
        step_x, step_y = ((0.0, 1.0), (1.0, 0.0), (0.0, -1.0), (-1.0, 0.0))[int(angle // 90) % 4]
    else:
        radians = math.radians(angle)
        step_x, step_y = math.sin(radians), math.cos(radians)
    projections = [x * step_x + y * step_y for x in (0, width - 1) for y in (0, height - 1)]
    low, high = min(projections), max(projections)
    span = high - low
    deltas = (end[0] - start[0], end[1] - start[1], end[2] - start[2])
    if span == 0.0:
        # A 1x1 canvas (or a degenerate axis): the start color everywhere.
        data = bytes(start) * (width * height)
    elif step_x == 0.0:
        data = b"".join(
            bytes(int(start[c] + deltas[c] * ((y * step_y - low) / span) + 0.5) for c in range(3))
            * width
            for y in range(height)
        )
    elif step_y == 0.0:
        row = b"".join(
            bytes(int(start[c] + deltas[c] * ((x * step_x - low) / span) + 0.5) for c in range(3))
            for x in range(width)
        )
        data = row * height
    else:
        axis_x = step_x / span
        base = -low / span

        def row_bytes(y: int) -> bytes:
            offset = y * step_y / span + base
            return b"".join(
                bytes(
                    (
                        int(start[0] + deltas[0] * (offset + x * axis_x) + 0.5),
                        int(start[1] + deltas[1] * (offset + x * axis_x) + 0.5),
                        int(start[2] + deltas[2] * (offset + x * axis_x) + 0.5),
                    )
                )
                for x in range(width)
            )

        data = b"".join(row_bytes(y) for y in range(height))
    return Image.frombytes("RGB", (width, height), data)


def _dim_around_regions(pane: Image.Image, recipe: Recipe, spotlight: Spotlight) -> None:
    """Process only the screenshot pane around the focus windows.

    The image is the pane-local composited crop (the pane occupies its full
    extent), so every paste lands at (0, 0); the rounded pane is pasted onto
    the canvas only after dimming, which keeps dimming and blur inside the
    pane shape wherever a frame rounds it.

    One pane-sized binary L mask holds 255 across the crop and zero in the
    union of the source-anchored focus windows, each drawn with its full
    original geometry translated into crop coordinates before any clipping:
    Pillow discards drawing outside the image, so a crop edge cuts a window
    instead of rounding a newly exposed edge. Rounded windows rasterize
    exact pixel-center quarter circles with integer distances, including
    the circle boundary; there is no feathering. The mask is scanned once
    up front: a pane with no visible clear pixel rejects the render before
    any output file is created, an entirely clear pane has nothing to
    process, and absent effects return without touching a pixel.

    Dimming alone pastes the opaque overlay color through the mask after
    refilling it with alpha = int(opacity * 255 + 0.5), quantized once -
    the same single masked paste the previous renderer used, with no
    intermediate image copies. The overlay color is the spotlight's
    optional color, defaulting to black, so `"#FFFFFF"` turns the dim into
    a light wash. A quantized alpha of 255 skips the blur entirely because
    the surround becomes the opaque overlay regardless. Otherwise the
    opaque cropped pane is Gaussian-blurred first (sampling stops at the
    crop boundary and never touches padding), dimmed with one overlay
    blended at the quantized alpha, and pasted back through the binary
    mask: surround pixels take the blurred and dimmed values while focus
    pixels keep the exact composited originals. Padding outside the pane
    is never touched, and each pixel is processed at most once however
    much the windows overlap. Arrows paint after this step in
    render_project.
    """
    alpha = int(spotlight.opacity * 255 + 0.5)
    blur = spotlight.blur_radius if spotlight.blur_radius is not None else 0.0
    overlay = (
        (*(int(spotlight.color[i : i + 2], 16) for i in (1, 3, 5)), 255)
        if spotlight.color
        else (0, 0, 0, 255)
    )
    width = recipe.crop.width
    height = recipe.crop.height

    def draw_focus_windows(draw: ImageDraw.ImageDraw) -> None:
        for region in spotlight.regions:
            x0 = region.x - recipe.crop.x
            y0 = region.y - recipe.crop.y
            radius = region.corner_radius or 0
            if radius == 0:
                box = (x0, y0, x0 + region.width - 1, y0 + region.height - 1)
                draw.rectangle(box, fill=0)
                continue
            x1, y1 = x0 + region.width, y0 + region.height
            if x1 <= 0 or x0 >= width or y1 <= 0 or y0 >= height:
                continue
            middle_top = max(0, y0 + radius)
            middle_bottom = min(height, y1 - radius)
            if middle_top < middle_bottom:
                draw.rectangle((x0, middle_top, x1 - 1, middle_bottom - 1), fill=0)
            # Clip row visibility, not the original corner centers. Only the
            # radius-high corner bands need scanlines, even for a tall pane.
            for start, stop, center_y in (
                (max(0, y0), min(height, y0 + radius), y0 + radius),
                (max(0, y1 - radius), min(height, y1), y1 - radius),
            ):
                for y in range(start, stop):
                    dy2 = 2 * y + 1 - 2 * center_y
                    max_dx2 = math.isqrt(4 * radius * radius - dy2 * dy2)
                    inset = (2 * radius - max_dx2) // 2
                    draw.line((x0 + inset, y, x1 - 1 - inset, y), fill=0)

    with Image.new("L", (width, height), 0) as mask:
        draw = ImageDraw.Draw(mask)
        draw.rectangle((0, 0, width - 1, height - 1), fill=255)
        draw_focus_windows(draw)
        low, high = mask.getextrema()
        if low > 0:
            raise RenderError("spotlight.regions leaves no visible clear pixel in the crop")
        if high == 0 or (alpha == 0 and blur == 0.0):
            # Entirely clear pane, or nothing to apply.
            return
        if blur > 0.0 and alpha < 255:
            with pane.filter(ImageFilter.GaussianBlur(blur)) as processed:
                if alpha:
                    with Image.new("L", processed.size, alpha) as dim:
                        processed.paste(
                            overlay,
                            (0, 0, processed.width, processed.height),
                            dim,
                        )
                pane.paste(processed, (0, 0), mask)
        else:
            # Dim only: refill the mask with the quantized alpha and clear the
            # windows again, then one masked overlay paste over the pane box.
            draw.rectangle((0, 0, width - 1, height - 1), fill=alpha)
            draw_focus_windows(draw)
            pane.paste(
                overlay,
                (0, 0, width, height),
                mask,
            )


# Arrows at or above this length use the nominal style dimensions; shorter
# arrows scale every dimension together by length divided by this value.
_ARROW_NOMINAL_LENGTH = 24.0
# Supersampling of the annotation rasterizer, reduced for very large arrow
# bounding boxes so a full-pane arrow cannot exhaust memory. The screenshot
# itself is never resampled; only the annotation mask is.
_ARROW_SUPERSAMPLE_LARGE_BOX = 4_000_000
_ARROW_SUPERSAMPLE_MAX_BOX = 16_000_000
# Native-pixel edge of one rasterization tile in the arrow's canonical grid.
# Only tiles intersecting the visible window are allocated, and each
# supersampled tile mask is at most _ARROW_TILE^2 * factor^2 subpixels
# (16.8M at factor 4), so a long thin arrow never allocates masks
# proportional to its full extent.
_ARROW_TILE = 1024


def _draw_arrow(
    canvas: Image.Image, recipe: Recipe, arrow: Arrow, clip: Image.Image | None = None
) -> None:
    """Paint one arrow above the screenshot and spotlight, in place.

    Called in recipe order from render_project's nonnull arrows guard. The
    style is fixed: a black core with a white halo. Tail names the shaft's
    starting center and tip the head's geometric apex; the halo may extend
    beyond that apex. All ink, including antialiased edges, is clipped to
    the screenshot pane, so padding is never touched and an arrow hidden by
    the current crop paints nothing while remaining valid recipe data. A
    rounded pane clips the ink to the pane's rounded shape through the
    optional clip mask intersected with each tile window.

    Geometry, sampling factor, and rasterization frames are computed in
    source coordinates from the arrow alone. Pillow's polygon rasterizer is
    not exactly invariant under translated coordinates (an integer frame
    shift can flip single subpixels on edges), so every subpixel is always
    drawn in the same fixed tile frame of the arrow's unclipped canonical
    grid: crop and padding revisions translate the pasted window, never the
    rasterization. The visible window in source space is the arrow's layer
    window - the crop rectangle for pane arrows, the whole output canvas in
    source coordinates for canvas arrows - and only canonical tiles
    intersecting it are rasterized.
    """
    tail_x = float(arrow.tail.x)
    tail_y = float(arrow.tail.y)
    tip_x = float(arrow.tip.x)
    tip_y = float(arrow.tip.y)
    dx = tip_x - tail_x
    dy = tip_y - tail_y
    length = math.hypot(dx, dy)
    scale = min(1.0, length / _ARROW_NOMINAL_LENGTH)
    ux, uy = dx / length, dy / length
    nx, ny = -uy, ux
    shaft_half = 2.0 * scale
    head_len = 12.0 * scale
    head_half = 6.0 * scale
    halo = 2.0 * scale
    # Head base center: the head extends back toward the tail, never past it,
    # because head_len stays at most half the arrow length.
    base_x = tip_x - ux * head_len
    base_y = tip_y - uy * head_len

    def point(x: float, y: float, along: float, perp: float) -> tuple[float, float]:
        return (x + ux * along + nx * perp, y + uy * along + ny * perp)

    core_shapes = [
        # Shaft quad from the tail center to the head base.
        [
            point(tail_x, tail_y, 0.0, shaft_half),
            point(base_x, base_y, 0.0, shaft_half),
            point(base_x, base_y, 0.0, -shaft_half),
            point(tail_x, tail_y, 0.0, -shaft_half),
        ],
        # Triangular head with its apex exactly at the requested tip.
        [
            (tip_x, tip_y),
            point(base_x, base_y, 0.0, head_half),
            point(base_x, base_y, 0.0, -head_half),
        ],
    ]
    # The halo offsets every core edge outward by exactly the halo thickness:
    # the shaft sides stay parallel to the axis, and the head sides stay
    # parallel to the core head sides, which pushes the halo apex beyond the
    # tip and widens the base by the slanted-edge margin.
    edge = math.hypot(head_len, head_half)
    sin_theta = head_half / edge
    cos_theta = head_len / edge
    halo_base_half = head_half + halo / cos_theta - head_half * halo / head_len
    halo_shapes = [
        [
            point(tail_x, tail_y, -halo, shaft_half + halo),
            point(base_x, base_y, halo, shaft_half + halo),
            point(base_x, base_y, halo, -(shaft_half + halo)),
            point(tail_x, tail_y, -halo, -(shaft_half + halo)),
        ],
        [
            point(tip_x, tip_y, halo / sin_theta, 0.0),
            point(base_x, base_y, -halo, halo_base_half),
            point(base_x, base_y, -halo, -halo_base_half),
        ],
    ]

    xs = [x for shape in halo_shapes for x, _ in shape]
    ys = [y for shape in halo_shapes for _, y in shape]
    canon_x0 = math.floor(min(xs))
    canon_y0 = math.floor(min(ys))
    canon_x1 = math.ceil(max(xs))
    canon_y1 = math.ceil(max(ys))
    if canon_x1 <= canon_x0 or canon_y1 <= canon_y0:
        return
    width = canon_x1 - canon_x0
    height = canon_y1 - canon_y0
    if width * height <= _ARROW_SUPERSAMPLE_LARGE_BOX:
        factor = 4
    elif width * height <= _ARROW_SUPERSAMPLE_MAX_BOX:
        factor = 2
    else:
        factor = 1
    # The visible window in source coordinates is the arrow's layer window
    # intersected with the arrow's canonical extent.
    bounds = arrow_window(recipe.crop, recipe.padding, arrow.layer)
    win_x0 = max(canon_x0, bounds[0])
    win_y0 = max(canon_y0, bounds[1])
    win_x1 = min(canon_x1, bounds[2])
    win_y1 = min(canon_y1, bounds[3])
    if win_x1 <= win_x0 or win_y1 <= win_y0:
        return
    # Halo first, core second, each over the fixed canonical tiles that
    # intersect the visible window. Tiles are disjoint, so paste order
    # within one shape does not matter; the core pass follows the whole
    # halo pass exactly as a single-window paint would.
    for color, shapes in (
        ((255, 255, 255, 255), halo_shapes),
        ((0, 0, 0, 255), core_shapes),
    ):
        first_tx = canon_x0 + ((win_x0 - canon_x0) // _ARROW_TILE) * _ARROW_TILE
        first_ty = canon_y0 + ((win_y0 - canon_y0) // _ARROW_TILE) * _ARROW_TILE
        for tile_y0 in range(first_ty, win_y1, _ARROW_TILE):
            for tile_x0 in range(first_tx, win_x1, _ARROW_TILE):
                tile_x1 = min(tile_x0 + _ARROW_TILE, canon_x1)
                tile_y1 = min(tile_y0 + _ARROW_TILE, canon_y1)
                part_x0 = max(tile_x0, win_x0)
                part_y0 = max(tile_y0, win_y0)
                part_x1 = min(tile_x1, win_x1)
                part_y1 = min(tile_y1, win_y1)
                if part_x1 <= part_x0 or part_y1 <= part_y0:
                    continue
                mask = Image.new(
                    "L",
                    ((tile_x1 - tile_x0) * factor, (tile_y1 - tile_y0) * factor),
                    0,
                )
                draw = ImageDraw.Draw(mask)
                for shape in shapes:
                    draw.polygon(
                        [((x - tile_x0) * factor, (y - tile_y0) * factor) for x, y in shape],
                        fill=255,
                    )
                if factor > 1:
                    mask = mask.resize((tile_x1 - tile_x0, tile_y1 - tile_y0), Image.Resampling.BOX)
                window = mask.crop(
                    (
                        part_x0 - tile_x0,
                        part_y0 - tile_y0,
                        part_x1 - tile_x0,
                        part_y1 - tile_y0,
                    )
                )
                if clip is not None:
                    with clip.crop(
                        (
                            part_x0 - recipe.crop.x,
                            part_y0 - recipe.crop.y,
                            part_x1 - recipe.crop.x,
                            part_y1 - recipe.crop.y,
                        )
                    ) as clip_part:
                        window = ImageChops.multiply(window, clip_part)
                dest_x0 = part_x0 - recipe.crop.x + padding_sides(recipe.padding).left
                dest_y0 = part_y0 - recipe.crop.y + padding_sides(recipe.padding).top
                canvas.paste(
                    color,
                    (
                        dest_x0,
                        dest_y0,
                        dest_x0 + (part_x1 - part_x0),
                        dest_y0 + (part_y1 - part_y0),
                    ),
                    window,
                )


def _background_entry(background: Background) -> object:
    """The report's background: the resolved form, with the asset's facts."""
    if isinstance(background, str):
        return background
    entry = background.as_dict()
    if isinstance(background, ImageBackdrop):
        entry["sha256"] = background.sha256
        entry["native_size"] = list(background.native_size)
    return entry


def _build_report(job: _OutputJob, output_sha: str) -> dict:
    recipe = job.recipe
    out_w, out_h = job.final_size
    native_w, native_h = job.native_size
    report = {
        "version": 1,
        "source_sha256": recipe.source.sha256,
        "recipe_sha256": job.recipe_sha,
        "output_sha256": output_sha,
        "source_size": [recipe.source.width, recipe.source.height],
        "crop": recipe.crop.as_dict(),
        "padding": (
            recipe.authored_padding
            if isinstance(recipe.authored_padding, int)
            else recipe.authored_padding.as_dict()
        ),
    }
    if job.style is not None:
        report["style"] = job.style.as_dict()
    report["background"] = _background_entry(recipe.background)
    report["output_size"] = [out_w, out_h]
    report["scale"] = 1 if job.final_size == job.native_size else out_w / native_w
    report["content_review"] = "not_performed"
    report["purpose_review"] = "not_performed"
    if recipe.spotlight is not None:
        report["spotlight"] = recipe.spotlight.as_dict()
    if recipe.arrows is not None:
        arrows = []
        for index, arrow in enumerate(recipe.arrows):
            entry = arrow.as_dict()
            if arrow.style is not None:
                entry["style"]["template_sha256"] = template_sha256(arrow.style.template)
            if isinstance(arrow, LinkedArrow):
                resolution = job.callouts[index]
                entry["resolved"] = {
                    "tail": resolution.arrow.tail.as_dict(),
                    "tip": resolution.arrow.tip.as_dict(),
                    "layer": "canvas",
                }
                entry["placement"] = resolution.facts.as_dict()
            arrows.append(entry)
        report["arrows"] = arrows
    if recipe.shapes is not None:
        report["shapes"] = [shape.as_dict() for shape in recipe.shapes]
    if recipe.images is not None:
        report["images"] = [
            {
                **overlay.as_dict(),
                "sha256": overlay.sha256,
                "native_size": list(overlay.native_size),
                "painted_size": list(overlay.painted_size),
            }
            for overlay in recipe.images
        ]
    if recipe.badges is not None:
        report["badges"] = [
            {**badge.as_dict(), "font_sha256": font_sha256(badge.font)} for badge in recipe.badges
        ]
    if recipe.frame is not None:
        frame = recipe.frame.as_dict()
        if recipe.frame.chrome is not None and recipe.frame.chrome.title is not None:
            frame["chrome"]["font_sha256"] = font_sha256("sans")
        report["frame"] = frame
    if recipe.texts is not None:
        sides = padding_sides(recipe.padding)
        text_entries = []
        for note in recipe.texts:
            entry = {**note.as_dict(), "font_sha256": font_sha256(note.font)}
            if note.max_width is not None:
                # Only a wrapped note carries its line count; a note without
                # max_width keeps the report shape it always had.
                entry["line_count"] = len(layout(note, recipe.crop, sides).lines)
            text_entries.append(entry)
        report["texts"] = text_entries
    if recipe.redactions is not None:
        report["redactions"] = [redaction.as_dict() for redaction in recipe.redactions]
    if recipe.order is not None:
        report["order"] = list(recipe.order)
    if recipe.aspect is not None:
        report["aspect"] = recipe.aspect.as_dict()
        report["resolved_padding"] = padding_sides(recipe.padding).as_dict()
    if recipe.targets is not None:
        report["targets"] = recipe.targets
    if recipe.export is not None:
        report["export"] = recipe.export.as_dict()
        report["native_size"] = [native_w, native_h]
    if recipe.export is not None or job.output_format != "PNG":
        report["format"] = job.output_format
    return report
