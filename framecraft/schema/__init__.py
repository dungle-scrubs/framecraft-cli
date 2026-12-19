"""Parse the strict, bounded recipe v1 boundary into typed native-pixel values.

The package keeps one module per layer over the shared core; every public
name stays importable from ``framecraft.schema`` itself, so callers outside
the package are unaffected by the layout. Compositions share the boundary's
decode and the export and background parsers with recipes.
"""

from __future__ import annotations

from .arrows import (
    ARROW_CANONICAL_CELL,
    Arrow,
    ArrowStyle,
    LinkedArrow,
    NoteRef,
    arrow_effect_overscan,
    arrow_window,
)
from .badges import Badge, BadgeBorder
from .core import (
    ASSET_FILE_NAME,
    MAX_PIXELS,
    MAX_RECIPE_BYTES,
    SUPPORTED_FORMATS,
    SUPPORTED_SOURCE_MODES,
    Background,
    BackgroundGradient,
    BlurBackdrop,
    CropBox,
    ImageBackdrop,
    PaddingSides,
    Point,
    RecipeError,
    SourceInfo,
    canvas_box,
    crop_inside,
    output_size,
    output_within_admission_limit,
    padding_sides,
    parse_background,
    parse_hex_color,
)
from .export import Aspect, Export, aspect_padding, parse_export
from .frame import Frame, FrameBorder, FrameChrome, FrameShadow
from .images import ImageOverlay
from .recipe import (
    ORDER_LAYERS,
    Recipe,
    decode_bounded_json,
    decode_recipe_bytes,
    parse_recipe_bytes,
    parse_recipe_value,
)
from .redactions import Redaction
from .shapes import (
    MAX_SHAPE_EXTENT,
    EllipseShape,
    LineShape,
    RectShape,
    Shape,
    ShapeFill,
    ShapeStroke,
)
from .spotlight import MAX_BLUR_RADIUS, FocusRegion, Spotlight
from .texts import (
    MAX_TEXT_LENGTH,
    TEXT_ALIGNS,
    TEXT_TRANSFORMS,
    TextGlow,
    TextNote,
    TextPlate,
    TextUnderline,
)

__all__ = [
    "ARROW_CANONICAL_CELL",
    "ASSET_FILE_NAME",
    "Aspect",
    "Arrow",
    "ArrowStyle",
    "Background",
    "BackgroundGradient",
    "Badge",
    "BadgeBorder",
    "BlurBackdrop",
    "CropBox",
    "EllipseShape",
    "Export",
    "FocusRegion",
    "Frame",
    "FrameBorder",
    "FrameChrome",
    "FrameShadow",
    "ImageBackdrop",
    "ImageOverlay",
    "LineShape",
    "LinkedArrow",
    "MAX_BLUR_RADIUS",
    "MAX_PIXELS",
    "MAX_RECIPE_BYTES",
    "MAX_SHAPE_EXTENT",
    "MAX_TEXT_LENGTH",
    "NoteRef",
    "ORDER_LAYERS",
    "PaddingSides",
    "Point",
    "RectShape",
    "Recipe",
    "RecipeError",
    "Redaction",
    "Shape",
    "ShapeFill",
    "ShapeStroke",
    "SourceInfo",
    "SUPPORTED_FORMATS",
    "SUPPORTED_SOURCE_MODES",
    "Spotlight",
    "TEXT_ALIGNS",
    "TEXT_TRANSFORMS",
    "TextGlow",
    "TextNote",
    "TextPlate",
    "TextUnderline",
    "arrow_effect_overscan",
    "arrow_window",
    "aspect_padding",
    "canvas_box",
    "crop_inside",
    "decode_bounded_json",
    "decode_recipe_bytes",
    "output_size",
    "output_within_admission_limit",
    "parse_background",
    "parse_export",
    "parse_hex_color",
    "parse_recipe_bytes",
    "parse_recipe_value",
    "padding_sides",
]
