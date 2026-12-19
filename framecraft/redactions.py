"""Redactions: source pixels removed before any other layer reads them.

A redaction is the one treatment that changes information rather than
presentation. It paints onto the RGBA source image, immediately after the
source is decoded and oriented and before the crop, so the crop, the
spotlight dim and blur, the palette facts and every overlay see only the
redacted pixels. `fill` replaces the rectangle with one opaque colour;
`pixelate` replaces it with block averages, which keeps a coarse trace of
the original content and therefore removes no information completely.
"""

from __future__ import annotations

from PIL import Image

from .schema import Recipe, Redaction


def apply_redactions(image: Image.Image, recipe: Recipe) -> None:
    """Paint every redaction onto the source image, in recipe order.

    The image is the RGBA source in EXIF-oriented source pixels; the
    rectangles are anchored there too, so a redaction outside the current
    crop stays hidden until a later crop reveals it.
    """
    for redaction in recipe.redactions or ():
        _paint(image, redaction)


def _paint(image: Image.Image, redaction: Redaction) -> None:
    """Replace one rectangle's pixels, in place."""
    box = (
        redaction.x,
        redaction.y,
        redaction.x + redaction.width,
        redaction.y + redaction.height,
    )
    if redaction.mode == "fill":
        image.paste(_rgba(redaction.color), box)
        return
    with image.crop(box) as region:
        with region.resize(_block_size(redaction), Image.Resampling.BOX) as averaged:
            with averaged.resize(
                (redaction.width, redaction.height), Image.Resampling.NEAREST
            ) as restored:
                image.paste(restored, (redaction.x, redaction.y))


def _block_size(redaction: Redaction) -> tuple[int, int]:
    """The averaged size one pixelate block grid resolves to.

    The grid is the rectangle shrunk by the block size, never below one
    pixel on either axis, so a rectangle narrower than one block still
    averages over the whole rectangle.
    """
    assert redaction.block is not None
    return (
        max(1, round(redaction.width / redaction.block)),
        max(1, round(redaction.height / redaction.block)),
    )


def _rgba(color: str) -> tuple[int, int, int, int]:
    """One six-digit #RRGGBB colour as an opaque RGBA tuple."""
    return (*(int(color[i : i + 2], 16) for i in (1, 3, 5)), 255)
