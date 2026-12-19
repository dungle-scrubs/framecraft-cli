"""Browser-style window chrome: a title bar above the pane, in the padding.

The bar spans the pane's width, sits directly above it inside the top
padding, and carries three traffic-light dots plus an optional centred
rounded address pill with the page title. Light and dark themes use the
settled palette. The frame's corner radius rounds the bar's top corners;
the bar mask clips every interior element so a large radius cannot let a
dot or the pill paint over an exposed background corner. All masks
rasterize 4x supersampled and downsample with LANCZOS, matching the pane's
rounded corners; the title renders with FreeType antialiasing from the
bundled sans font.
"""

from __future__ import annotations

from PIL import Image, ImageChops, ImageDraw

from .fonts import load_font
from .schema import Recipe, padding_sides

# Supersampling of the chrome masks, matching the pane's rounded corners.
_SUPERSAMPLE = 4
_ALL_CORNERS = (True, True, True, True)

_LIGHT = {"bar": "#F3F2EF", "pill": "#E6E4DF", "title": "#55524C", "line": "#DDDAD3"}
_DARK = {"bar": "#2A2B30", "pill": "#3A3B41", "title": "#C9CAD0", "line": "#1C1D21"}
_TRAFFIC_LIGHTS = ("#FF5F57", "#FEBC2E", "#28C840")


def paint_chrome(canvas: Image.Image, recipe: Recipe) -> None:
    """Paint the browser title bar between the shadow and the pane paste."""
    frame = recipe.frame
    assert frame is not None and frame.chrome is not None
    chrome = frame.chrome
    sides = padding_sides(recipe.padding)
    height = chrome.height
    x0 = sides.left
    x1 = x0 + recipe.crop.width
    bar_top = sides.top - height
    palette = _LIGHT if chrome.theme == "light" else _DARK

    bar_mask, pane_mask = window_masks(recipe)
    pane_mask.close()
    canvas.paste(_rgba(palette["bar"]), (x0, bar_top, x1, sides.top), bar_mask)

    _paint_traffic_lights(canvas, chrome, bar_mask, x0, bar_top, height)
    if chrome.title is not None:
        if chrome.style == "window":
            _paint_window_title(canvas, recipe, chrome, bar_mask, x0, bar_top, height, palette)
        else:
            _paint_title_pill(canvas, recipe, chrome, bar_mask, x0, bar_top, height, palette)
    # The 1 px separator is the bar's last row, painted through that row of
    # the window mask so it follows the rounding when the radius exceeds
    # the bar's height.
    with bar_mask.crop((0, height - 1, recipe.crop.width, height)) as line_mask:
        canvas.paste(_rgba(palette["line"]), (x0, sides.top - 1, x1, sides.top), line_mask)
    bar_mask.close()


def _paint_traffic_lights(
    canvas: Image.Image,
    chrome,
    bar_mask: Image.Image,
    x0: int,
    bar_top: int,
    height: int,
) -> None:
    """Three dots sized and spaced from the bar height, vertically centred."""
    diameter = round(height * 0.26)
    first_center = round(height * 0.5)
    spacing = round(height * 0.4)
    center_y = bar_top + height / 2
    for index, color in enumerate(_TRAFFIC_LIGHTS):
        center_x = x0 + first_center + index * spacing
        dot = _circle_mask(diameter)
        _paste_through(
            canvas,
            color,
            (round(center_x - diameter / 2), round(center_y - diameter / 2)),
            dot,
            bar_mask,
            (x0, bar_top),
        )


def _paint_window_title(
    canvas: Image.Image,
    recipe: Recipe,
    chrome,
    bar_mask: Image.Image,
    x0: int,
    bar_top: int,
    height: int,
    palette: dict[str, str],
) -> None:
    """Centred plain title in the window bar, clipped to the bar.

    The window style carries no address pill, so the title itself sits at
    the bar's centre in sans 600, sized from the bar height, and the bar
    mask clips it exactly as it clips every interior element.
    """
    bar_width = recipe.crop.width
    font = load_font("sans", round(height * 0.32), 600)
    bar_width_px, bar_height_px = bar_mask.size
    with Image.new("L", (bar_width_px, bar_height_px), 0) as text_mask:
        ImageDraw.Draw(text_mask).text(
            (bar_width / 2, height / 2),
            chrome.title,
            font=font,
            fill=255,
            anchor="mm",
        )
        with ImageChops.multiply(text_mask, bar_mask) as mask:
            canvas.paste(
                _rgba(palette["title"]),
                (x0, bar_top, x0 + bar_width_px, bar_top + bar_height_px),
                mask,
            )


def _paint_title_pill(
    canvas: Image.Image,
    recipe: Recipe,
    chrome,
    bar_mask: Image.Image,
    x0: int,
    bar_top: int,
    height: int,
    palette: dict[str, str],
) -> None:
    """Centred rounded address pill carrying the title, clipped to the bar."""
    bar_width = recipe.crop.width
    font = load_font("sans", round(height * 0.3), 400)
    text_width = font.getlength(chrome.title)
    pill_height = round(height * 0.55)
    natural = text_width + height
    pill_width = round(min(max(natural, 0.3 * bar_width), 0.6 * bar_width))
    pill_x0 = x0 + (bar_width - pill_width) / 2
    pill_y0 = bar_top + (height - pill_height) / 2
    pill = _rounded_rect_mask(pill_width, pill_height, pill_height / 2, _ALL_CORNERS)
    _paste_through(
        canvas,
        palette["pill"],
        (round(pill_x0), round(pill_y0)),
        pill,
        bar_mask,
        (x0, bar_top),
    )
    pill.close()
    bar_width_px, bar_height_px = bar_mask.size
    with Image.new("L", (bar_width_px, bar_height_px), 0) as text_mask:
        # The mask is bar-relative: draw at the title's position minus the
        # bar's top-left corner, then paste back at the bar's origin. The
        # pill is vertically centred, so its centre row is height / 2.
        ImageDraw.Draw(text_mask).text(
            (pill_x0 + pill_width / 2 - x0, height / 2),
            chrome.title,
            font=font,
            fill=255,
            anchor="mm",
        )
        with ImageChops.multiply(text_mask, bar_mask) as mask:
            canvas.paste(
                _rgba(palette["title"]),
                (x0, bar_top, x0 + bar_width_px, bar_top + bar_height_px),
                mask,
            )


def _paste_through(
    canvas: Image.Image,
    color: str,
    origin: tuple[int, int],
    mask: Image.Image,
    clip: Image.Image,
    clip_origin: tuple[int, int],
) -> None:
    """Paste a color through one element mask intersected with the bar mask.

    The clip mask lives in the bar's own coordinates, so the element's
    window crops it at the matching position before the multiply; Pillow's
    channel ops otherwise clip size mismatches at the top-left corner.
    """
    local = (
        origin[0] - clip_origin[0],
        origin[1] - clip_origin[1],
        origin[0] - clip_origin[0] + mask.size[0],
        origin[1] - clip_origin[1] + mask.size[1],
    )
    with clip.crop(local) as clip_part, ImageChops.multiply(mask, clip_part) as masked:
        canvas.paste(
            _rgba(color),
            (origin[0], origin[1], origin[0] + masked.size[0], origin[1] + masked.size[1]),
            masked,
        )


def window_masks(recipe: Recipe) -> tuple[Image.Image, Image.Image]:
    """Bar and pane slices of one rounded window (bar plus pane).

    Rounding the whole window once keeps the requested radius even when it
    exceeds the bar's height: the arc continues from the bar into the pane.
    Downsampled with BOX, so each slice is exact for its own pixels.
    """
    frame = recipe.frame
    assert frame is not None and frame.chrome is not None
    width = recipe.crop.width
    bar = frame.chrome.height
    total = bar + recipe.crop.height
    scale = _SUPERSAMPLE
    with Image.new("L", (width * scale, total * scale), 0) as big:
        ImageDraw.Draw(big).rounded_rectangle(
            (0, 0, width * scale - 1, total * scale - 1),
            frame.corner_radius * scale,
            fill=255,
        )
        with big.resize((width, total), Image.Resampling.BOX) as window:
            return window.crop((0, 0, width, bar)), window.crop((0, bar, width, total))


def _rounded_rect_mask(width: float, height: float, radius: float, corners) -> Image.Image:
    """Antialiased filled rounded-rectangle L mask at native scale."""
    scale = _SUPERSAMPLE
    size = (round(width * scale), round(height * scale))
    with Image.new("L", size, 0) as mask:
        ImageDraw.Draw(mask).rounded_rectangle(
            (0, 0, size[0] - 1, size[1] - 1), radius * scale, fill=255, corners=corners
        )
        return mask.resize((round(width), round(height)), Image.Resampling.LANCZOS)


def _circle_mask(diameter: int) -> Image.Image:
    """Antialiased filled-circle L mask of the given pixel diameter."""
    return _rounded_rect_mask(diameter, diameter, diameter / 2, _ALL_CORNERS)


def _rgba(color: str) -> tuple[int, int, int, int]:
    return (*(int(color[i : i + 2], 16) for i in (1, 3, 5)), 255)
