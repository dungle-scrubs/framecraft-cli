"""The pointer and caption overlays, drawn onto captured frames by this CLI.

The recorder hands each captured frame to this module before the frame is
encoded, so the pointer, its click ring and the captions are decoration in
the output file and never injected into the page: the scripted session
drives a page that has no idea it is being annotated.

Every shape rasterizes 4x supersampled and downsamples with LANCZOS, the
same technique the still layers use, so edges carry antialiasing while the
captured pixels are never resampled. Positions and sizes are authored in
CSS pixels and multiplied by the recording's scale, because frames arrive
at device resolution: a pointer diameter of 28 paints 56 device pixels at
scale 2.
"""

from __future__ import annotations

import math

from PIL import Image, ImageDraw

from ..fonts import load_font
from .script import CAPTION_WEIGHT, CaptionsSpec, PointerSpec

# Supersampling of the pointer and plate rasterizers.
_SUPERSAMPLE = 4
# The pointer disc's opacity and its white edge, in CSS pixels.
POINTER_OPACITY = 0.85
POINTER_EDGE_CSS = 2.0
# The click ring's stroke, as a share of the pointer diameter.
RING_STROKE_FRACTION = 0.08
# The caption plate's geometry, as shares of the caption size.
CAPTION_PAD_X_FRACTION = 0.6
CAPTION_PAD_Y_FRACTION = 0.35
CAPTION_RADIUS_FRACTION = 0.3
# The plate's bottom edge sits this share of the frame height above the bottom.
CAPTION_BOTTOM_FRACTION = 0.95


def _rgba(color: str) -> tuple[int, int, int]:
    return (*(int(color[index : index + 2], 16) for index in (1, 3, 5)),)


def _scaled_mask_value(mask: Image.Image, opacity: float) -> Image.Image:
    """The mask rescaled so painting through it lands at the given opacity."""
    return mask.point(lambda value: int(value * opacity + 0.5))


def _paste(
    canvas: Image.Image,
    color: tuple[int, int, int],
    box: tuple[int, int, int, int],
    mask: Image.Image,
    opacity: float,
) -> None:
    """Paint an opaque colour through a mask at an opacity, clipped to the canvas."""
    visible = _clip_box(box, canvas.size)
    if visible is None:
        return
    with mask.crop(
        (visible[0] - box[0], visible[1] - box[1], visible[2] - box[0], visible[3] - box[1])
    ) as part:
        with _scaled_mask_value(part, opacity) as scaled:
            canvas.paste((*color, 255), visible, scaled)


def _clip_box(
    box: tuple[int, int, int, int], size: tuple[int, int]
) -> tuple[int, int, int, int] | None:
    """Intersect a box with the canvas; None when nothing remains."""
    x0 = max(box[0], 0)
    y0 = max(box[1], 0)
    x1 = min(box[2], size[0])
    y1 = min(box[3], size[1])
    if x1 <= x0 or y1 <= y0:
        return None
    return (x0, y0, x1, y1)


def draw_pointer(
    canvas: Image.Image, centre: tuple[float, float], spec: PointerSpec, scale: int
) -> None:
    """The pointer disc: a filled circle at 85 percent opacity with a white edge.

    ``centre`` is the pointer position in CSS pixels; the disc's diameter is
    the authored diameter times the scale, and the 2 CSS pixel edge sits just
    outside the disc, also scaled.
    """
    radius = spec.diameter * scale / 2.0
    edge = POINTER_EDGE_CSS * scale
    x, y = centre[0] * scale, centre[1] * scale
    margin = math.ceil(radius + edge + 2)
    box = (
        math.floor(x - margin),
        math.floor(y - margin),
        math.ceil(x + margin) + 1,
        math.ceil(y + margin) + 1,
    )
    width = box[2] - box[0]
    height = box[3] - box[1]
    scale_up = _SUPERSAMPLE
    colour = _rgba(spec.color)
    centre_x = (x - box[0]) * scale_up
    centre_y = (y - box[1]) * scale_up
    # The fill: the disc itself, painted at 85 percent opacity.
    with Image.new("L", (width * scale_up, height * scale_up), 0) as fill_mask:
        ImageDraw.Draw(fill_mask).ellipse(
            (
                (centre_x - radius * scale_up, centre_y - radius * scale_up),
                (centre_x + radius * scale_up, centre_y + radius * scale_up),
            ),
            fill=255,
        )
        with fill_mask.resize((width, height), Image.Resampling.LANCZOS) as smooth:
            _paste(canvas, colour, box, smooth, POINTER_OPACITY)
    # The edge: a white rim just outside the disc, at full opacity.
    with Image.new("L", (width * scale_up, height * scale_up), 0) as edge_mask:
        outer = radius + edge
        ImageDraw.Draw(edge_mask).ellipse(
            (
                (centre_x - outer * scale_up, centre_y - outer * scale_up),
                (centre_x + outer * scale_up, centre_y + outer * scale_up),
            ),
            outline=255,
            width=int(round(edge * scale_up)),
        )
        with edge_mask.resize((width, height), Image.Resampling.LANCZOS) as smooth:
            _paste(canvas, (255, 255, 255), box, smooth, 1.0)


def ring_geometry(spec: PointerSpec, scale: int, progress: float) -> tuple[float, float]:
    """The click ring's radius and stroke in device pixels at a progress.

    The ring grows from the pointer diameter to twice it over its animation;
    the stroke stays 8 percent of the pointer diameter.
    """
    diameter = spec.diameter * scale * (1.0 + min(1.0, max(0.0, progress)))
    return diameter / 2.0, spec.diameter * scale * RING_STROKE_FRACTION


def draw_ring(
    canvas: Image.Image,
    centre: tuple[float, float],
    spec: PointerSpec,
    scale: int,
    progress: float,
) -> None:
    """The click ring: a stroked circle in the pointer colour, fading out.

    ``progress`` runs from 0 at the press to 1 when the ring has fully
    expanded and faded; a complete ring paints nothing.
    """
    if progress < 0.0 or progress >= 1.0:
        return
    radius, stroke = ring_geometry(spec, scale, progress)
    x, y = centre[0] * scale, centre[1] * scale
    margin = math.ceil(radius + stroke + 2)
    box = (
        math.floor(x - margin),
        math.floor(y - margin),
        math.ceil(x + margin) + 1,
        math.ceil(y + margin) + 1,
    )
    width = box[2] - box[0]
    height = box[3] - box[1]
    scale_up = _SUPERSAMPLE
    with Image.new("L", (width * scale_up, height * scale_up), 0) as mask:
        centre_x = (x - box[0]) * scale_up
        centre_y = (y - box[1]) * scale_up
        ImageDraw.Draw(mask).ellipse(
            (
                (centre_x - radius * scale_up, centre_y - radius * scale_up),
                (centre_x + radius * scale_up, centre_y + radius * scale_up),
            ),
            outline=255,
            width=int(round(stroke * scale_up)),
        )
        with mask.resize((width, height), Image.Resampling.LANCZOS) as smooth:
            _paste(canvas, _rgba(spec.color), box, smooth, 1.0 - progress)


def draw_caption(canvas: Image.Image, text: str, spec: CaptionsSpec, scale: int) -> None:
    """One caption line, centred, on a rounded plate above the frame's bottom.

    The glyphs render from the bundled font at the caption size times the
    scale. The plate pads the text by 0.6 of the size horizontally and 0.35
    vertically, rounds its corners at 0.3 of the size, and its bottom edge
    sits 5 percent of the frame height above the frame's bottom.
    """
    size = spec.size * scale
    font = load_font(spec.font, size, CAPTION_WEIGHT)
    ascent, descent = font.getmetrics()
    text_width = font.getlength(text)
    text_height = ascent + descent
    pad_x = CAPTION_PAD_X_FRACTION * size
    pad_y = CAPTION_PAD_Y_FRACTION * size
    radius = CAPTION_RADIUS_FRACTION * size
    plate_width = text_width + 2 * pad_x
    plate_height = text_height + 2 * pad_y
    frame_width, frame_height = canvas.size
    left = (frame_width - plate_width) / 2
    top = frame_height * CAPTION_BOTTOM_FRACTION - plate_height
    plate = (
        math.floor(left),
        math.floor(top),
        math.ceil(left + plate_width),
        math.ceil(top + plate_height),
    )
    _paint_rounded_plate(canvas, plate, int(round(radius)), _rgba(spec.plate))
    draw = ImageDraw.Draw(canvas, "RGBA")
    draw.text(
        (frame_width / 2, (plate[1] + plate[3]) / 2),
        text,
        font=font,
        fill=(*_rgba(spec.color), 255),
        anchor="mm",
    )


def _paint_rounded_plate(
    canvas: Image.Image, box: tuple[int, int, int, int], radius: int, colour: tuple[int, int, int]
) -> None:
    """An opaque filled rounded rectangle through a supersampled mask."""
    visible = _clip_box(box, canvas.size)
    if visible is None:
        return
    width = visible[2] - visible[0]
    height = visible[3] - visible[1]
    scale_up = _SUPERSAMPLE
    with Image.new("L", (width * scale_up, height * scale_up), 0) as mask:
        ImageDraw.Draw(mask).rounded_rectangle(
            (
                (box[0] - visible[0]) * scale_up,
                (box[1] - visible[1]) * scale_up,
                (box[2] - visible[0]) * scale_up - 1,
                (box[3] - visible[1]) * scale_up - 1,
            ),
            radius * scale_up,
            fill=255,
        )
        with mask.resize((width, height), Image.Resampling.LANCZOS) as smooth:
            canvas.paste((*colour, 255), visible, smooth)


__all__ = ["draw_caption", "draw_pointer", "draw_ring", "ring_geometry"]
