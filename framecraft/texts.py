"""Canvas text notes: plate, glow, underline and FreeType glyphs, in order.

Every text entry paints onto the output canvas in the settled order - plate,
glow, underline, then the glyphs - each through its own mask so the layers
stay compositable above the background, shadow, pane and arrows. Glyphs
render with Pillow's FreeType antialiasing at the recipe's native pixel
size from the bundled variable fonts only; the screenshot is never
resampled. Ink may extend past the canvas and is clipped to it. The
underline and plate strokes rasterize 4x supersampled and downsample with
LANCZOS, exactly as the approved text prototype did.

The layout one note draws from is shared, not duplicated: the painter and
``note_extent`` read the same lines, tracked widths, plate, underline and
glow, so a measurement window sized from that extent holds the note's
complete ink. A note's optional ``max_width`` wraps inside that shared
layout, so the painter, the extent, the linked-arrow measurement and the
``measure`` command all see the same wrapped lines.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

from PIL import Image, ImageDraw, ImageFilter, ImageFont

from .fonts import load_font
from .schema import CropBox, PaddingSides, Recipe, TextNote, padding_sides

# Supersampling of decorative strokes (underline, plate corners).
_SUPERSAMPLE = 4
# Sample points along one wave underline.
_WAVE_SAMPLES = 160
# Gaussian tail accounted beyond the glow's blur radius when sizing the
# text mask box, so the blur never samples a clipped mask edge.
_GLOW_SIGMA_REACH = 3.0

_ANCHORS = {"left": "la", "center": "ma", "right": "ra"}
_DEFAULT_LINE_HEIGHT = 1.2


def _tracked_line_width(font: ImageFont.FreeTypeFont, line: str, tracking: float) -> float:
    """Line width with the extra tracking pixels after every char but the last."""
    return sum(font.getlength(character) for character in line) + tracking * max(0, len(line) - 1)


def note_lines(note: TextNote, font: ImageFont.FreeTypeFont, text: str) -> tuple[str, ...]:
    """The lines one note paints: split on newlines, wrapped to max_width when set.

    Wrapping is greedy per newline-separated paragraph: a word starts a new
    line when the current line is nonempty and adding one space plus the word
    would push the line's width past max_width. A word wider than max_width
    stays whole on its own line, and an empty paragraph paints as one empty
    line. Without max_width only newlines break lines, exactly as before.
    """

    def line_width(line: str) -> float:
        if note.tracking is not None:
            return _tracked_line_width(font, line, note.tracking)
        return font.getlength(line)

    if note.max_width is None:
        return tuple(text.split("\n"))
    lines: list[str] = []
    for paragraph in text.split("\n"):
        current = ""
        for word in paragraph.split(" "):
            if current and line_width(f"{current} {word}") > note.max_width:
                lines.append(current)
                current = word
            elif current:
                current = f"{current} {word}"
            else:
                current = word
        lines.append(current)
    return tuple(lines)


def _line_start(align: str, origin_x: float, width: float) -> float:
    """First glyph's left edge for one line of the given tracked width."""
    if align == "left":
        return origin_x
    if align == "center":
        return origin_x - width / 2
    return origin_x - width


def paint_texts(canvas: Image.Image, recipe: Recipe) -> None:
    """Paint every saved text note in recipe order, above the arrows."""
    sides = padding_sides(recipe.padding)
    for note in recipe.texts or ():
        _paint_note(canvas, recipe.crop, sides, note)


@dataclass(frozen=True)
class TextLayout:
    """One text note's shared layout: the geometry the painter draws from.

    The painter and the measurement window read the same layout, so a
    window sized from the layout always holds the note's complete ink.
    """

    font: ImageFont.FreeTypeFont
    lines: tuple[str, ...]
    spacing: float
    align: str
    anchor: str
    origin_x: float
    origin_y: float
    ascent: int
    line_widths: tuple[float, ...]
    ink: tuple[float, float, float, float]


def layout(note: TextNote, crop: CropBox, sides: PaddingSides) -> TextLayout:
    """Lay out one note: its lines, its tracked widths and its ink box.

    The lines carry the note's optional max_width wrapping, so the painter,
    ``note_extent``, the linked-arrow measurement and ``measure`` all read
    one wrapped layout.
    """
    font = load_font(note.font, note.size, note.weight)
    text = note.text.upper() if note.transform == "upper" else note.text
    lines = note_lines(note, font, text)
    line_height = note.line_height if note.line_height is not None else _DEFAULT_LINE_HEIGHT
    spacing = line_height * note.size
    align = note.align if note.align is not None else "left"
    anchor = _ANCHORS[align]
    origin_x = note.at.x - crop.x + sides.left
    origin_y = note.at.y - crop.y + sides.top
    ascent, _descent = font.getmetrics()
    line_widths = tuple(
        _tracked_line_width(font, line, note.tracking)
        if note.tracking is not None
        else font.getlength(line)
        for line in lines
    )
    with Image.new("L", (1, 1)) as scratch:
        measure = ImageDraw.Draw(scratch)
        boxes = []
        for index, line in enumerate(lines):
            y = origin_y + index * spacing
            if note.tracking is None:
                boxes.append(measure.textbbox((origin_x, y), line, anchor=anchor, font=font))
            elif line:
                cursor = _line_start(align, origin_x, line_widths[index])
                for character in line:
                    boxes.append(measure.textbbox((cursor, y), character, anchor="la", font=font))
                    cursor += font.getlength(character) + note.tracking
    if boxes:
        ink = (
            min(box[0] for box in boxes),
            min(box[1] for box in boxes),
            max(box[2] for box in boxes),
            max(box[3] for box in boxes),
        )
    else:
        ink = (origin_x, origin_y, origin_x, origin_y)
    return TextLayout(
        font=font,
        lines=lines,
        spacing=spacing,
        align=align,
        anchor=anchor,
        origin_x=origin_x,
        origin_y=origin_y,
        ascent=ascent,
        line_widths=line_widths,
        ink=ink,
    )


def _paint_note(canvas: Image.Image, crop: CropBox, sides: PaddingSides, note: TextNote) -> None:
    """Lay out one note and paint plate, glow, underline, then the glyphs."""
    note_layout = layout(note, crop, sides)
    font = note_layout.font
    lines = note_layout.lines
    spacing = note_layout.spacing
    align = note_layout.align
    anchor = note_layout.anchor
    origin_x = note_layout.origin_x
    origin_y = note_layout.origin_y
    ascent = note_layout.ascent
    line_widths = note_layout.line_widths
    ink = note_layout.ink

    def draw_glyphs(draw: ImageDraw.ImageDraw, offset: tuple[float, float]) -> None:
        for index, line in enumerate(lines):
            y = origin_y + index * spacing
            if note.tracking is None:
                draw.text(
                    (origin_x - offset[0], y - offset[1]), line, font=font, fill=255, anchor=anchor
                )
                continue
            cursor = _line_start(align, origin_x, line_widths[index])
            for character in line:
                draw.text(
                    (cursor - offset[0], y - offset[1]),
                    character,
                    font=font,
                    fill=255,
                    anchor="la",
                )
                cursor += font.getlength(character) + note.tracking

    if note.plate is not None:
        _paint_plate(canvas, note.plate, ink)

    glow_reach = 1
    if note.glow is not None:
        dilation = round(note.glow.radius * 0.6)
        glow_reach = dilation + math.ceil(note.glow.radius * 0.6 * _GLOW_SIGMA_REACH) + 2
    # Work on the unclipped ink box grown by the glow reach, limited to what
    # can still influence the canvas; filter there, clip only when pasting.
    width, height = canvas.size
    box = _clip_box(
        (
            math.floor(ink[0]) - glow_reach,
            math.floor(ink[1]) - glow_reach,
            math.ceil(ink[2]) + glow_reach,
            math.ceil(ink[3]) + glow_reach,
        ),
        (width + glow_reach, height + glow_reach),
        origin=(-glow_reach, -glow_reach),
    )
    if box is None or _clip_box(box, canvas.size) is None:
        return
    with Image.new("L", (box[2] - box[0], box[3] - box[1]), 0) as text_mask:
        draw = ImageDraw.Draw(text_mask)
        draw_glyphs(draw, (box[0], box[1]))
        if note.glow is not None:
            _paint_glow(canvas, note.glow, box, text_mask)
        if note.underline is not None:
            _paint_underline(
                canvas,
                note.underline,
                note,
                line_widths[-1],
                len(lines),
                origin_x,
                origin_y,
                spacing,
                ascent,
            )
        _paste_clipped(canvas, _rgba(note.color), box, text_mask)


def _paint_plate(
    canvas: Image.Image, plate: object, ink: tuple[float, float, float, float]
) -> None:
    """Filled rounded rectangle around the text ink bounds grown by padding."""
    rect = (
        math.floor(ink[0]) - plate.padding,
        math.floor(ink[1]) - plate.padding,
        math.ceil(ink[2]) + plate.padding,
        math.ceil(ink[3]) + plate.padding,
    )
    _paint_rounded_rect(canvas, rect, plate.corner_radius, _rgba(plate.color))


def _paint_glow(
    canvas: Image.Image, glow: object, box: tuple[int, int, int, int], text_mask: Image.Image
) -> None:
    """Paint the glow color through the dilated, blurred text mask."""
    dilation = round(glow.radius * 0.6)
    sigma = glow.radius * 0.6
    mask = text_mask
    if dilation > 0:
        mask = mask.filter(ImageFilter.MaxFilter(2 * dilation + 1))
    if sigma > 0.0:
        mask = mask.filter(ImageFilter.GaussianBlur(sigma))
    _paste_clipped(canvas, _rgba(glow.color), box, mask)
    if mask is not text_mask:
        mask.close()


@dataclass(frozen=True)
class _Underline:
    """The shared geometry of one note's underline, before any clipping."""

    x0: float
    y: float
    amplitude: float
    box: tuple[int, int, int, int]


def _underline_geometry(
    note: TextNote,
    line_width: float,
    line_count: int,
    origin_x: float,
    origin_y: float,
    spacing: float,
    ascent: int,
) -> _Underline:
    """The stroke's own coordinates and the box that holds all of it."""
    underline = note.underline
    align = note.align if note.align is not None else "left"
    if align == "left":
        x0 = origin_x
    elif align == "center":
        x0 = origin_x - line_width / 2
    else:
        x0 = origin_x - line_width
    baseline_y = origin_y + (line_count - 1) * spacing + ascent
    y = baseline_y + 0.15 * note.size
    amplitude = 0.06 * note.size
    margin = math.ceil(amplitude + underline.width) + 1
    box = (
        math.floor(x0) - margin,
        math.floor(y) - margin,
        math.ceil(x0 + line_width) + margin,
        math.ceil(y) + margin,
    )
    return _Underline(x0=x0, y=y, amplitude=amplitude, box=box)


def _paint_underline(
    canvas: Image.Image,
    underline: object,
    note: TextNote,
    line_width: float,
    line_count: int,
    origin_x: float,
    origin_y: float,
    spacing: float,
    ascent: int,
) -> None:
    """Stroke below the last line's baseline, straight or as a sine wave."""
    if line_width <= 0.0:
        return
    geometry = _underline_geometry(
        note, line_width, line_count, origin_x, origin_y, spacing, ascent
    )
    box = _clip_box(geometry.box, canvas.size)
    if box is None:
        return
    x0 = geometry.x0
    y = geometry.y
    amplitude = geometry.amplitude
    scale = _SUPERSAMPLE
    if underline.style == "wave":
        points = [
            (
                (x0 + line_width * (i / _WAVE_SAMPLES) - box[0]) * scale,
                (y + amplitude * math.sin(1.3 * math.pi * (i / _WAVE_SAMPLES)) - box[1]) * scale,
            )
            for i in range(_WAVE_SAMPLES + 1)
        ]
    else:
        points = [
            ((x0 - box[0]) * scale, (y - box[1]) * scale),
            ((x0 + line_width - box[0]) * scale, (y - box[1]) * scale),
        ]
    width = box[2] - box[0]
    height = box[3] - box[1]
    with Image.new("L", (width * scale, height * scale), 0) as mask:
        ImageDraw.Draw(mask).line(points, fill=255, width=underline.width * scale, joint="curve")
        with mask.resize((width, height), Image.Resampling.LANCZOS) as smooth:
            canvas.paste(_rgba(underline.color), (box[0], box[1], box[2], box[3]), smooth)


def note_extent(
    note: TextNote, crop: CropBox, sides: PaddingSides
) -> tuple[float, float, float, float]:
    """The conservative canvas box one text note can paint into.

    The box covers every line of the note, its plate, its underline and its
    glow, so a measurement window sized from it holds the note's complete
    ink. The box only sizes that window: the painted alpha, never this
    estimate, decides the note's real bounds.
    """
    note_layout = layout(note, crop, sides)
    ink = note_layout.ink
    boxes = [ink]
    if note.plate is not None:
        boxes.append(
            (
                math.floor(ink[0]) - note.plate.padding,
                math.floor(ink[1]) - note.plate.padding,
                math.ceil(ink[2]) + note.plate.padding,
                math.ceil(ink[3]) + note.plate.padding,
            )
        )
    if note.glow is not None:
        radius = note.glow.radius
        reach = round(radius * 0.6) + math.ceil(radius * 0.6 * _GLOW_SIGMA_REACH) + 2
        boxes.append(
            (
                math.floor(ink[0]) - reach,
                math.floor(ink[1]) - reach,
                math.ceil(ink[2]) + reach,
                math.ceil(ink[3]) + reach,
            )
        )
    if note.underline is not None:
        boxes.append(
            _underline_geometry(
                note,
                note_layout.line_widths[-1],
                len(note_layout.lines),
                note_layout.origin_x,
                note_layout.origin_y,
                note_layout.spacing,
                note_layout.ascent,
            ).box
        )
    return (
        min(box[0] for box in boxes),
        min(box[1] for box in boxes),
        max(box[2] for box in boxes),
        max(box[3] for box in boxes),
    )


def _paint_rounded_rect(
    canvas: Image.Image,
    box: tuple[int, int, int, int],
    radius: int,
    color: tuple[int, int, int, int],
) -> None:
    """Antialiased filled rounded rectangle through a 4x supersampled mask.

    The full rectangle is drawn in its own coordinates and only the part on
    the canvas is kept, so clipping slices it instead of re-rounding it.
    """
    rect = box
    box = _clip_box(rect, canvas.size)
    if box is None:
        return
    scale = _SUPERSAMPLE
    width = box[2] - box[0]
    height = box[3] - box[1]
    with Image.new("L", (width * scale, height * scale), 0) as mask:
        ImageDraw.Draw(mask).rounded_rectangle(
            (
                (rect[0] - box[0]) * scale,
                (rect[1] - box[1]) * scale,
                (rect[2] - box[0]) * scale - 1,
                (rect[3] - box[1]) * scale - 1,
            ),
            radius * scale,
            fill=255,
        )
        with mask.resize((width, height), Image.Resampling.LANCZOS) as smooth:
            canvas.paste(color, (box[0], box[1], box[2], box[3]), smooth)


def _paste_clipped(
    canvas: Image.Image,
    color: tuple[int, int, int, int],
    box: tuple[int, int, int, int],
    mask: Image.Image,
) -> None:
    """Paint color through a mask placed at box, keeping only the canvas part."""
    visible = _clip_box(box, canvas.size)
    if visible is None:
        return
    with mask.crop(
        (visible[0] - box[0], visible[1] - box[1], visible[2] - box[0], visible[3] - box[1])
    ) as part:
        canvas.paste(color, visible, part)


def _clip_box(
    box: tuple[int, int, int, int],
    size: tuple[int, int],
    origin: tuple[int, int] = (0, 0),
) -> tuple[int, int, int, int] | None:
    """Intersect a box with [origin, size); None when nothing remains."""
    x0 = max(box[0], origin[0])
    y0 = max(box[1], origin[1])
    x1 = min(box[2], size[0])
    y1 = min(box[3], size[1])
    if x1 <= x0 or y1 <= y0:
        return None
    return (x0, y0, x1, y1)


def _rgba(color: str) -> tuple[int, int, int, int]:
    return (*(int(color[i : i + 2], 16) for i in (1, 3, 5)), 255)
