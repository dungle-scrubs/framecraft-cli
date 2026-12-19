"""Numbered circle badges: filled disc, inside-edge ring, centred glyphs.

Each badge paints after the arrows and before the text notes, in array
order, clipped to the canvas. The disc and its border rasterize 4x
supersampled in the badge's own unclipped geometry and downsample with
LANCZOS, exactly as shapes and the pane's rounded corners do; the glyphs
render with FreeType antialiasing at native size from the bundled fonts.
The ink box unions the disc with the glyph bounds because wide three
character labels may be wider than the circle.

``badge_extent`` reports the conservative box one badge can paint into, so
a measurement window sized from it holds the badge's complete ink.
"""

from __future__ import annotations

import math

from PIL import Image, ImageDraw

from .fonts import load_font
from .schema import Badge, CropBox, PaddingSides, Recipe, padding_sides

# Supersampling of the disc and border masks, matching the shape overlays.
_SUPERSAMPLE = 4
# Glyph size relative to the badge diameter, per the settled spec.
_TEXT_SIZE_SHARE = 0.55
# Conservative ink reach beyond the disc and glyph bounds, so the
# antialiased edges never sample a clipped mask boundary.
_INK_MARGIN = 3


def paint_badges(canvas: Image.Image, recipe: Recipe) -> None:
    """Paint every saved badge in recipe order, above the arrows."""
    sides = padding_sides(recipe.padding)
    for badge in recipe.badges or ():
        _paint_badge(canvas, recipe, sides, badge)


def _paint_badge(canvas: Image.Image, recipe: Recipe, sides, badge) -> None:
    """Lay out one badge and paint disc, border, then the centred glyphs."""
    center_x = badge.at.x - recipe.crop.x + sides.left
    center_y = badge.at.y - recipe.crop.y + sides.top
    radius = badge.diameter / 2
    size = round(badge.diameter * _TEXT_SIZE_SHARE)
    font = load_font(badge.font, size, badge.weight)
    with Image.new("L", (1, 1)) as scratch:
        measure = ImageDraw.Draw(scratch)
        glyph_box = measure.textbbox((center_x, center_y), badge.text, anchor="mm", font=font)
    box = _ink_box(
        (
            center_x - radius - _INK_MARGIN,
            center_y - radius - _INK_MARGIN,
            center_x + radius + _INK_MARGIN,
            center_y + radius + _INK_MARGIN,
        ),
        glyph_box,
        canvas.size,
    )
    if box is None:
        return
    disc = _disc_mask(badge, box, center_x, center_y, radius)
    canvas.paste(_rgba(badge.color), box, disc)
    disc.close()
    if badge.border is not None:
        ring = _ring_mask(badge, box, center_x, center_y, radius)
        canvas.paste(_rgba(badge.border.color), box, ring)
        ring.close()
    width = box[2] - box[0]
    height = box[3] - box[1]
    with Image.new("L", (width, height), 0) as text_mask:
        ImageDraw.Draw(text_mask).text(
            (center_x - box[0], center_y - box[1]),
            badge.text,
            font=font,
            fill=255,
            anchor="mm",
        )
        canvas.paste(_rgba(badge.text_color), box, text_mask)


def badge_extent(
    badge: Badge, crop: CropBox, sides: PaddingSides
) -> tuple[float, float, float, float]:
    """The conservative canvas box one badge can paint into.

    The box covers the disc, its border and its glyphs, so a measurement
    window sized from it holds the badge's complete ink. The box only sizes
    that window: the painted alpha, never this estimate, decides the real
    bounds.
    """
    center_x = badge.at.x - crop.x + sides.left
    center_y = badge.at.y - crop.y + sides.top
    radius = badge.diameter / 2
    size = round(badge.diameter * _TEXT_SIZE_SHARE)
    font = load_font(badge.font, size, badge.weight)
    with Image.new("L", (1, 1)) as scratch:
        measure = ImageDraw.Draw(scratch)
        glyph = measure.textbbox((center_x, center_y), badge.text, anchor="mm", font=font)
    disc = (
        center_x - radius - _INK_MARGIN,
        center_y - radius - _INK_MARGIN,
        center_x + radius + _INK_MARGIN,
        center_y + radius + _INK_MARGIN,
    )
    return (
        min(disc[0], glyph[0]),
        min(disc[1], glyph[1]),
        max(disc[2], glyph[2]),
        max(disc[3], glyph[3]),
    )


def _disc_mask(badge, box: tuple[int, int, int, int], cx: float, cy: float, radius: float):
    """Antialiased coverage mask of the badge's disc over the window."""
    scale = _SUPERSAMPLE
    width = box[2] - box[0]
    height = box[3] - box[1]
    left = (cx - radius - box[0]) * scale
    top = (cy - radius - box[1]) * scale
    size = badge.diameter * scale
    with Image.new("L", (width * scale, height * scale), 0) as mask:
        ImageDraw.Draw(mask).ellipse((left, top, left + size - 1, top + size - 1), fill=255)
        return mask.resize((width, height), Image.Resampling.LANCZOS)


def _ring_mask(badge, box: tuple[int, int, int, int], cx: float, cy: float, radius: float):
    """Antialiased mask of the border ring inside the disc's edge."""
    scale = _SUPERSAMPLE
    width = box[2] - box[0]
    height = box[3] - box[1]
    outer = radius
    inner = radius - badge.border.width
    draw_left = (cx - outer - box[0]) * scale
    draw_top = (cy - outer - box[1]) * scale
    with Image.new("L", (width * scale, height * scale), 0) as mask:
        draw = ImageDraw.Draw(mask)
        size = 2 * outer * scale
        draw.ellipse((draw_left, draw_top, draw_left + size - 1, draw_top + size - 1), fill=255)
        if inner > 0:
            inner_size = 2 * inner * scale
            inner_left = (cx - inner - box[0]) * scale
            inner_top = (cy - inner - box[1]) * scale
            draw.ellipse(
                (inner_left, inner_top, inner_left + inner_size - 1, inner_top + inner_size - 1),
                fill=0,
            )
        return mask.resize((width, height), Image.Resampling.LANCZOS)


def _ink_box(
    disc: tuple[float, float, float, float],
    glyph: tuple[float, float, float, float],
    size: tuple[int, int],
) -> tuple[int, int, int, int] | None:
    """Union the disc and glyph bounds, clipped to the canvas; None if off."""
    x0 = max(min(disc[0], glyph[0]), 0)
    y0 = max(min(disc[1], glyph[1]), 0)
    x1 = min(max(disc[2], glyph[2]), size[0])
    y1 = min(max(disc[3], glyph[3]), size[1])
    if x1 <= x0 or y1 <= y0:
        return None
    return (math.floor(x0), math.floor(y0), math.ceil(x1), math.ceil(y1))


def _rgba(color: str) -> tuple[int, int, int, int]:
    return (*(int(color[i : i + 2], 16) for i in (1, 3, 5)), 255)
