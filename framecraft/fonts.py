"""Bundled variable fonts for text notes; system fonts are never read.

Text notes render exclusively through the four variable fonts shipped as
package data under ``assets/fonts/`` (Caveat for ``hand``, Inter for
``sans``, Fraunces for ``serif``, JetBrains Mono for ``mono``) together
with their SIL Open Font Licence texts. Nothing here queries the operating
system for fonts, so a render is reproducible on any machine with the same
package bytes, and the report can name the exact font bytes it used through
their SHA-256 digests.
"""

from __future__ import annotations

import hashlib
import io
from dataclasses import dataclass
from importlib import resources

from PIL import ImageFont

_FONT_DIR = "assets/fonts"
# Inter's optical-size axis is clamped to this band at the font's own
# design range; Caveat and JetBrains Mono have no optical axis.
_INTER_OPTICAL_MIN = 14
_INTER_OPTICAL_MAX = 32
# Fraunces's optical-size design band, from its own fvar table.
_FRAUNCES_OPTICAL_MIN = 9
_FRAUNCES_OPTICAL_MAX = 144


class FontError(RuntimeError):
    """A bundled font is missing or fails to load for a user-visible reason."""


@dataclass(frozen=True)
class BundledFont:
    """One packaged variable font: its files and the weight band it admits."""

    key: str
    filename: str
    licence_filename: str
    min_weight: int
    max_weight: int


FONTS: dict[str, BundledFont] = {
    spec.key: spec
    for spec in (
        BundledFont(
            key="hand",
            filename="Caveat[wght].ttf",
            licence_filename="Caveat-OFL.txt",
            min_weight=400,
            max_weight=700,
        ),
        BundledFont(
            key="sans",
            filename="Inter[opsz,wght].ttf",
            licence_filename="Inter-OFL.txt",
            min_weight=100,
            max_weight=900,
        ),
        BundledFont(
            key="serif",
            filename="Fraunces[SOFT,WONK,opsz,wght].ttf",
            licence_filename="Fraunces-OFL.txt",
            min_weight=100,
            max_weight=900,
        ),
        BundledFont(
            key="mono",
            filename="JetBrainsMono[wght].ttf",
            licence_filename="JetBrainsMono-OFL.txt",
            min_weight=100,
            max_weight=800,
        ),
    )
}

_bytes_cache: dict[str, bytes] = {}
_sha_cache: dict[str, str] = {}


def font_bytes(key: str) -> bytes:
    """Read one bundled font's exact package bytes, cached after first use."""
    spec = FONTS[key]
    data = _bytes_cache.get(key)
    if data is None:
        try:
            data = (resources.files("framecraft") / _FONT_DIR / spec.filename).read_bytes()
        except (FileNotFoundError, OSError, ModuleNotFoundError) as exc:
            raise FontError(f"bundled font is missing: {_FONT_DIR}/{spec.filename}") from exc
        _bytes_cache[key] = data
    return data


def font_sha256(key: str) -> str:
    """SHA-256 of the bundled font file a render actually rasterized."""
    digest = _sha_cache.get(key)
    if digest is None:
        digest = hashlib.sha256(font_bytes(key)).hexdigest()
        _sha_cache[key] = digest
    return digest


def load_font(key: str, size: int, weight: int) -> ImageFont.FreeTypeFont:
    """Load one bundled variable font at a pixel size and wght axis value.

    The ``wght`` axis is set from the recipe's weight. Inter and Fraunces
    also carry an optical-size axis, set to the pixel size clamped to the
    font's own design band, exactly as the approved text prototype did.
    Fraunces's remaining axes are pinned at their defaults for a plain
    editorial cut. Axes are listed in the order Pillow's
    ``set_variation_by_axes`` expects them, the font's own fvar order.
    Each call parses its own font object, so axis settings can never leak
    between text entries.
    """
    try:
        font = ImageFont.truetype(io.BytesIO(font_bytes(key)), size)
    except OSError as exc:
        raise FontError(f"bundled font cannot be loaded: {FONTS[key].filename}: {exc}") from exc
    font.set_variation_by_axes(_variation_axes(key, size, weight))
    return font


def _variation_axes(key: str, size: int, weight: int) -> list[float]:
    """Axis values in each bundled font's fvar order (Pillow's order)."""
    if key == "sans":
        return [
            float(min(_INTER_OPTICAL_MAX, max(_INTER_OPTICAL_MIN, size))),
            float(weight),
        ]
    if key == "serif":
        # Fraunces fvar order: opsz, wght, SOFT, WONK.
        return [
            float(min(_FRAUNCES_OPTICAL_MAX, max(_FRAUNCES_OPTICAL_MIN, size))),
            float(weight),
            0.0,
            0.0,
        ]
    # Caveat and JetBrains Mono carry only the weight axis.
    return [float(weight)]
