"""Shape overlays: rectangles, ellipses and lines above the pane.

Each shape paints above the spotlight in the layer order the recipe's
``order`` names (shapes first by default), in array order, fill before
stroke. Every mask rasterizes 4x supersampled in the shape's own unclipped
geometry and downsamples with LANCZOS or BOX, exactly as the pane's rounded
corners and the text decorations do; only the paste is clipped, to the pane
(including its rounded shape) or to the whole canvas for
``layer: "canvas"`` shapes, so a crop edge slices a shape instead of
re-rounding it.

A fill may ask for ``blend: "multiply"``: instead of blending the fill
colour over the covered pixels, the painter multiplies each covered pixel
by the fill colour at the same quantized alpha, so dark ink under a
yellow highlighter stays dark while the light surround takes the colour.
"""

from __future__ import annotations

import math

from PIL import Image, ImageChops, ImageDraw

from .schema import (
    CropBox,
    EllipseShape,
    LineShape,
    PaddingSides,
    Recipe,
    RectShape,
    padding_sides,
)

# Supersampling of shape masks, matching the pane's rounded-corner mask.
_SUPERSAMPLE = 4
# Conservative extra ink reach beyond the centred stroke's outer half, so
# the antialiased edge never samples a clipped mask boundary.
_STROKE_MARGIN = 1.0


def paint_shapes(canvas: Image.Image, recipe: Recipe, clip: Image.Image | None) -> None:
    """Paint every saved shape in recipe order, above the spotlight.

    ``clip`` is the pane's rounded mask the caller already built (None when
    the pane is square); pane-layer shapes intersect their masks with it so
    no shape ink paints over the exposed rounded corners.
    """
    for shape in recipe.shapes or ():
        if isinstance(shape, LineShape):
            _paint_line(canvas, recipe, shape, clip)
        else:
            _paint_shape(canvas, recipe, shape, clip)


def _paint_shape(
    canvas: Image.Image,
    recipe: Recipe,
    shape: RectShape | EllipseShape,
    clip: Image.Image | None,
) -> None:
    """Lay out one rect or ellipse and paint its fill, then its stroke."""
    sides = padding_sides(recipe.padding)
    x0 = shape.x - recipe.crop.x + sides.left
    y0 = shape.y - recipe.crop.y + sides.top
    stroke_width = shape.stroke.width if shape.stroke is not None else 0
    margin = stroke_width / 2 + _STROKE_MARGIN
    ink = (x0 - margin, y0 - margin, x0 + shape.width + margin, y0 + shape.height + margin)
    box = _clip_box(ink, _window(recipe.crop, sides, shape.layer))
    if box is None:
        return
    if shape.fill is not None:
        mask = _fill_mask(shape, box, x0, y0)
        mask = _clipped_to_pane(mask, shape.layer, clip, box, sides)
        alpha = int(shape.fill.opacity * 255 + 0.5)
        if alpha < 255:
            # The mask carries coverage times opacity so one masked paste
            # onto the opaque composite blends at exactly that alpha.
            mask = mask.point(lambda value, a=alpha: (value * a + 127) // 255)
        if shape.fill.blend == "multiply":
            _multiply_fill(canvas, box, shape.fill.color, mask)
        else:
            canvas.paste(_rgba(shape.fill.color), box, mask)
        mask.close()
    if shape.stroke is not None:
        mask = _stroke_mask(shape, box, x0, y0)
        mask = _clipped_to_pane(mask, shape.layer, clip, box, sides)
        canvas.paste(_rgba(shape.stroke.color), box, mask)
        mask.close()


def _paint_line(
    canvas: Image.Image,
    recipe: Recipe,
    line: LineShape,
    clip: Image.Image | None,
) -> None:
    """Lay out one stroked segment and paint it, clipped per its layer."""
    sides = padding_sides(recipe.padding)
    ax = line.from_.x - recipe.crop.x + sides.left
    ay = line.from_.y - recipe.crop.y + sides.top
    bx = line.to.x - recipe.crop.x + sides.left
    by = line.to.y - recipe.crop.y + sides.top
    margin = line.stroke.width / 2 + _STROKE_MARGIN
    ink = (
        min(ax, bx) - margin,
        min(ay, by) - margin,
        max(ax, bx) + margin,
        max(ay, by) + margin,
    )
    box = _clip_box(ink, _window(recipe.crop, sides, line.layer))
    if box is None:
        return
    mask = _line_mask(line, box, ax, ay, bx, by)
    mask = _clipped_to_pane(mask, line.layer, clip, box, sides)
    canvas.paste(_rgba(line.stroke.color), box, mask)
    mask.close()


def _multiply_fill(
    canvas: Image.Image,
    box: tuple[int, int, int, int],
    color: str,
    mask: Image.Image,
) -> None:
    """Multiply the fill colour into the covered pixels at the mask's alpha.

    Each channel becomes ``dst * (255 - a + a * c / 255) / 255`` with both
    divisions rounded to nearest, where ``a`` is the mask's coverage (the
    fill opacity already folded in) and ``c`` the fill colour channel, so
    alpha zero keeps the pixel, alpha full applies the exact multiply, and
    an antialiased edge stays between the two.
    """
    with canvas.crop(box) as region:
        bands = []
        for offset, channel in zip((1, 3, 5), ("R", "G", "B"), strict=True):
            value = int(color[offset : offset + 2], 16)
            factor = mask.point(lambda v, c=value: 255 - v + (v * c + 127) // 255)
            bands.append(ImageChops.multiply(region.getchannel(channel), factor))
            factor.close()
        with Image.merge("RGB", bands) as multiplied:
            canvas.paste(multiplied, box)


def _window(crop: CropBox, sides: PaddingSides, layer: str | None) -> tuple[int, int, int, int]:
    """The half-open canvas window a shape's ink clips to, per its layer."""
    if layer == "canvas":
        width, height = _canvas_size(crop, sides)
        return (0, 0, width, height)
    return (sides.left, sides.top, sides.left + crop.width, sides.top + crop.height)


def _canvas_size(crop: CropBox, sides: PaddingSides) -> tuple[int, int]:
    return crop.width + sides.left + sides.right, crop.height + sides.top + sides.bottom


def _clipped_to_pane(
    mask: Image.Image,
    layer: str | None,
    clip: Image.Image | None,
    box: tuple[int, int, int, int],
    sides: PaddingSides,
) -> Image.Image:
    """Intersect a pane-layer shape's mask with the pane's rounded shape."""
    if clip is None or layer == "canvas":
        return mask
    with clip.crop(
        (
            box[0] - sides.left,
            box[1] - sides.top,
            box[2] - sides.left,
            box[3] - sides.top,
        )
    ) as clip_part:
        return ImageChops.multiply(mask, clip_part)


def _fill_mask(shape: RectShape | EllipseShape, box, x0: int, y0: int) -> Image.Image:
    """Antialiased coverage mask of one shape's interior over the window."""
    scale = _SUPERSAMPLE
    width = box[2] - box[0]
    height = box[3] - box[1]
    with Image.new("L", (width * scale, height * scale), 0) as mask:
        draw = ImageDraw.Draw(mask)
        _draw_shape(
            draw,
            shape,
            (x0 - box[0]) * scale,
            (y0 - box[1]) * scale,
            shape.width * scale,
            shape.height * scale,
            _corner_radius(shape) * scale,
            255,
        )
        return mask.resize((width, height), Image.Resampling.BOX)


def _stroke_mask(shape: RectShape | EllipseShape, box, x0: int, y0: int) -> Image.Image:
    """Antialiased mask of the centred stroke band over the window.

    The band is the shape grown by half the stroke width minus the shape
    shrunk by half, drawn in one supersampled pass so the outer and inner
    edges stay concentric for every admitted radius.
    """
    scale = _SUPERSAMPLE
    width = box[2] - box[0]
    height = box[3] - box[1]
    half = shape.stroke.width / 2
    radius = _corner_radius(shape)
    with Image.new("L", (width * scale, height * scale), 0) as mask:
        draw = ImageDraw.Draw(mask)
        left = (x0 - box[0]) * scale
        top = (y0 - box[1]) * scale
        shape_w = shape.width * scale
        shape_h = shape.height * scale
        _draw_shape(
            draw,
            shape,
            left - half * scale,
            top - half * scale,
            shape_w + 2 * half * scale,
            shape_h + 2 * half * scale,
            (radius + half) * scale,
            255,
        )
        inner_w = shape_w - 2 * half * scale
        inner_h = shape_h - 2 * half * scale
        if inner_w > 0 and inner_h > 0:
            _draw_shape(
                draw,
                shape,
                left + half * scale,
                top + half * scale,
                inner_w,
                inner_h,
                max(0.0, radius - half) * scale,
                0,
            )
        return mask.resize((width, height), Image.Resampling.BOX)


def _corner_radius(shape: RectShape | EllipseShape) -> int:
    """The rect's optional corner radius; an ellipse has none."""
    return (shape.corner_radius or 0) if isinstance(shape, RectShape) else 0


def _line_mask(line: LineShape, box, ax: float, ay: float, bx: float, by: float) -> Image.Image:
    """Antialiased mask of one stroked segment over the window.

    The shaft is the quad between the two endpoint centers offset
    perpendicular by half the stroke width; round caps add one half-width
    disc per endpoint, butt caps stop at the centers. Both draw into the
    same 4x supersampled mask the box shapes use.
    """
    scale = _SUPERSAMPLE
    width = box[2] - box[0]
    height = box[3] - box[1]
    half = line.stroke.width / 2
    with Image.new("L", (width * scale, height * scale), 0) as mask:
        draw = ImageDraw.Draw(mask)
        sx = (ax - box[0]) * scale
        sy = (ay - box[1]) * scale
        tx = (bx - box[0]) * scale
        ty = (by - box[1]) * scale
        length = math.hypot(tx - sx, ty - sy)
        ux, uy = (tx - sx) / length, (ty - sy) / length
        nx, ny = -uy, ux
        offset = half * scale
        draw.polygon(
            (
                (sx + nx * offset, sy + ny * offset),
                (tx + nx * offset, ty + ny * offset),
                (tx - nx * offset, ty - ny * offset),
                (sx - nx * offset, sy - ny * offset),
            ),
            fill=255,
        )
        if line.cap != "butt":
            for cx, cy in ((sx, sy), (tx, ty)):
                draw.ellipse((cx - offset, cy - offset, cx + offset, cy + offset), fill=255)
        return mask.resize((width, height), Image.Resampling.BOX)


def _draw_shape(
    draw: ImageDraw.ImageDraw,
    shape: RectShape | EllipseShape,
    left: float,
    top: float,
    width: float,
    height: float,
    radius: float,
    fill: int,
) -> None:
    """Draw one box shape variant into a supersampled mask, inclusive bounds."""
    box = (left, top, left + width - 1, top + height - 1)
    if isinstance(shape, EllipseShape):
        draw.ellipse(box, fill=fill)
    else:
        draw.rounded_rectangle(box, radius, fill=fill)


def _clip_box(
    box: tuple[float, float, float, float], window: tuple[int, int, int, int]
) -> tuple[int, int, int, int] | None:
    """Intersect an ink box with a half-open window; None when nothing remains."""
    x0 = max(box[0], window[0])
    y0 = max(box[1], window[1])
    x1 = min(box[2], window[2])
    y1 = min(box[3], window[3])
    if x1 <= x0 or y1 <= y0:
        return None
    return (math.floor(x0), math.floor(y0), math.ceil(x1), math.ceil(y1))


def _rgba(color: str) -> tuple[int, int, int, int]:
    return (*(int(color[i : i + 2], 16) for i in (1, 3, 5)), 255)
