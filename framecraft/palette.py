"""Read-only target-aware palette facts from the shared pre-arrow composite.

One narrow command serves model-selected styling: it reuses render's exact
pre-arrow canvas (verified source, cropped, alpha composited once onto the
background, spotlighted) and samples the selected arrow's guide plus a
mandatory tip neighborhood, reporting every distinct sampled target color
with no global share cutoff. Facts are sampled observations with provenance
and separate candidate-contrast minima for the path and target populations;
they carry no approval, no threshold, no winner, and no semantic target
detection. The command writes nothing: recipe, source, and exports stay
byte-identical.
"""

from __future__ import annotations

import math
from pathlib import Path

from PIL import Image, ImageColor

from .arrow_profile import template_sha256
from .arrow_svg import arrow_centerline_samples
from .callouts import CalloutError, resolve_callouts
from .project import SOURCE_FILENAME, load_recipe
from .render import pre_arrow_canvas
from .schema import Arrow, LinkedArrow, Recipe, RecipeError, padding_sides, parse_hex_color

DEFAULT_CANDIDATE = "#E5484D"
_PATH_STEPS = 64
_LATERAL_OFFSET = 6.0
_TARGET_RADIUS = 4
_PATH_SUMMARY_LIMIT = 8


class PaletteError(RuntimeError):
    """A palette-facts request is invalid for a user-visible reason."""


def palette_facts(project_dir: Path, arrow_index: int, candidate: str | None = None) -> dict:
    """Collect deterministic palette facts for one saved arrow; read-only."""
    if type(arrow_index) is not int or arrow_index < 0:
        raise PaletteError("arrow index must be a nonnegative integer")
    loaded = load_recipe(project_dir)
    recipe = loaded.recipe
    if recipe.arrows is None:
        raise PaletteError("recipe has no arrows to inspect")
    if arrow_index >= len(recipe.arrows):
        raise PaletteError(
            f"arrow index {arrow_index} is out of range for {len(recipe.arrows)} saved arrows"
        )
    try:
        normalized_candidate = parse_hex_color(
            DEFAULT_CANDIDATE if candidate is None else candidate, "--color"
        )
    except RecipeError as exc:
        raise PaletteError(str(exc)) from exc
    arrow = recipe.arrows[arrow_index]
    if isinstance(arrow, LinkedArrow):
        # A linked arrow is sampled at its resolved geometry, the same
        # geometry the renderer paints.
        try:
            callouts = resolve_callouts(recipe)
        except CalloutError as exc:
            raise PaletteError(str(exc)) from exc
        arrow = callouts[arrow_index].arrow
    with pre_arrow_canvas(project_dir / SOURCE_FILENAME, recipe) as canvas:
        path_counts = _sample_path(canvas, recipe, arrow)
        target_counts, target_visible = _sample_target(canvas, recipe, arrow)

    candidate_rgb = ImageColor.getrgb(normalized_candidate)
    path_entries = _palette_entries(path_counts, _PATH_SUMMARY_LIMIT)
    target_entries = _palette_entries(target_counts)
    path_total = sum(path_counts.values())
    return {
        "version": 1,
        "source_sha256": recipe.source.sha256,
        "recipe_sha256": loaded.sha256,
        "template_sha256": (
            template_sha256(arrow.style.template) if arrow.style is not None else None
        ),
        "arrow_index": arrow_index,
        "candidate_color": normalized_candidate,
        "sampling": {
            "scope": "visible_pre_arrow_composite",
            "path_steps": _PATH_STEPS,
            "path_geometry": "renderer_centerline",
            "lateral_offset": int(_LATERAL_OFFSET),
            "target_radius": _TARGET_RADIUS,
            "pixel_rounding": "nearest_half_up",
            "path_sample_count": path_total,
            "target_sample_count": sum(target_counts.values()),
            "target_visible": target_visible,
        },
        "path_palette": path_entries,
        "other_path_sample_count": path_total - sum(entry["count"] for entry in path_entries),
        "target_palette": target_entries,
        "path_min_contrast": _min_contrast(candidate_rgb, path_counts),
        "target_min_contrast": _min_contrast(candidate_rgb, target_counts),
    }


def _pane_pixel(
    canvas: Image.Image, recipe: Recipe, source_x: int, source_y: int
) -> tuple[int, int, int] | None:
    """Composite pixel for a source coordinate, or None outside the visible crop."""
    crop = recipe.crop
    if not (crop.x <= source_x < crop.x + crop.width and crop.y <= source_y < crop.y + crop.height):
        return None
    sides = padding_sides(recipe.padding)
    x = source_x - crop.x + sides.left
    y = source_y - crop.y + sides.top
    return canvas.getpixel((x, y))[:3]


def _sample_path(
    canvas: Image.Image, recipe: Recipe, arrow: Arrow
) -> dict[tuple[int, int, int], int]:
    """Sample the centerline with its +/-6 lateral band, deduplicated in crop."""
    counts: dict[tuple[int, int, int], int] = {}
    seen: set[tuple[int, int]] = set()
    for sample in arrow_centerline_samples(arrow, _PATH_STEPS):
        normal_x, normal_y = -sample.ty, sample.tx
        for offset in (-_LATERAL_OFFSET, 0.0, _LATERAL_OFFSET):
            x = math.floor(sample.x + normal_x * offset + 0.5)
            y = math.floor(sample.y + normal_y * offset + 0.5)
            if (x, y) in seen:
                continue
            seen.add((x, y))
            color = _pane_pixel(canvas, recipe, x, y)
            if color is not None:
                counts[color] = counts.get(color, 0) + 1
    return counts


def _sample_target(
    canvas: Image.Image, recipe: Recipe, arrow: Arrow
) -> tuple[dict[tuple[int, int, int], int], bool]:
    """Every distinct RGB of the tip's inclusive 9x9 neighborhood, clipped."""
    crop = recipe.crop
    tip = arrow.tip
    visible = crop.x <= tip.x < crop.x + crop.width and crop.y <= tip.y < crop.y + crop.height
    counts: dict[tuple[int, int, int], int] = {}
    if visible:
        for dy in range(-_TARGET_RADIUS, _TARGET_RADIUS + 1):
            for dx in range(-_TARGET_RADIUS, _TARGET_RADIUS + 1):
                color = _pane_pixel(canvas, recipe, tip.x + dx, tip.y + dy)
                if color is not None:
                    counts[color] = counts.get(color, 0) + 1
    return counts, visible


def _channel_linear(value: int) -> float:
    ratio = value / 255.0
    if ratio <= 0.04045:
        return ratio / 12.92
    return ((ratio + 0.055) / 1.055) ** 2.4


def _relative_luminance(rgb: tuple[int, int, int]) -> float:
    return (
        0.2126 * _channel_linear(rgb[0])
        + 0.7152 * _channel_linear(rgb[1])
        + 0.0722 * _channel_linear(rgb[2])
    )


def _contrast_ratio(candidate: tuple[int, int, int], sample: tuple[int, int, int]) -> float:
    lighter = max(_relative_luminance(candidate), _relative_luminance(sample))
    darker = min(_relative_luminance(candidate), _relative_luminance(sample))
    return (lighter + 0.05) / (darker + 0.05)


def _min_contrast(
    candidate: tuple[int, int, int], counts: dict[tuple[int, int, int], int]
) -> float | None:
    if not counts:
        return None
    return min(_contrast_ratio(candidate, color) for color in counts)


def _hex(rgb: tuple[int, int, int]) -> str:
    return "#{:02X}{:02X}{:02X}".format(*rgb)


def _palette_entries(
    counts: dict[tuple[int, int, int], int], limit: int | None = None
) -> list[dict[str, object]]:
    """Deterministic color/count entries: count descending, then hex ascending."""
    ordered = sorted(counts.items(), key=lambda item: (-item[1], _hex(item[0])))
    if limit is not None:
        ordered = ordered[:limit]
    return [{"color": _hex(color), "count": count} for color, count in ordered]
