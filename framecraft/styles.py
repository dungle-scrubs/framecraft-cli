"""Styles as data: named JSON files whose presets fill a recipe's defaults.

A style is a small JSON object shipped with the CLI (or dropped into a
project's ``styles/`` directory). A recipe names one through its optional
top-level ``style`` field; the named style supplies the background, frame
and spotlight treatment and named presets for text notes, arrows, badges
and shapes, so an article keeps one visual treatment without retyping
thirty values per image.

Expansion is a pure step on decoded JSON, strictly before the existing
recipe parser: the recipe's decoded object plus the style go in, a plain
recipe object comes out, and the parser then validates that object exactly
as it validates a hand-written one. The only structural rules enforced
here are the ones the parser cannot see, because its input no longer
carries them: the style file's own shape, the preset name pattern, the
position and content fields a preset may never carry, and the ``scale``
arithmetic applied to the style's pixel dimensions before the merge.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
from dataclasses import dataclass
from importlib import resources
from pathlib import Path

MAX_STYLE_BYTES = 64 * 1024
STYLES_DIRNAME = "styles"

# A style file carries exactly these keys; all but version and name are
# optional, and every one of them is optional to use.
STYLE_KEYS = frozenset(
    {"version", "name", "background", "frame", "spotlight", "texts", "arrows", "badges", "shapes"}
)
PRESET_LAYERS = ("texts", "arrows", "badges", "shapes")
PRESET_NAME = re.compile(r"^[a-z0-9_-]{1,40}$")
_NAME_RULE = "1 through 40 characters of a-z, 0-9, _ and -"

# A preset holds styling only. Position and content stay in the recipe,
# where the calling agent places them per image. A line's endpoints are
# position, exactly as an arrow's tail and tip are.
FORBIDDEN_PRESET_FIELDS = frozenset(
    {
        "text",
        "at",
        "x",
        "y",
        "width",
        "height",
        "tail",
        "tip",
        "from",
        "to",
        "note",
        "target",
        "gap",
        "avoid",
    }
)

# The style's frame and spotlight accept only their treatment fields:
# geometry and regions belong to the recipe.
FRAME_FIELDS = frozenset({"corner_radius", "shadow", "border"})
SPOTLIGHT_FIELDS = frozenset({"opacity", "color", "blur_radius"})

MIN_STYLE_SCALE = 0.25
MAX_STYLE_SCALE = 4

_NOT_FOUND = 'style "{name}" not found in PROJECT/styles or the bundled styles'


class StyleError(ValueError):
    """A style reference or style file is malformed, unknown, or misused."""


@dataclass(frozen=True)
class StyleDocument:
    """One structurally valid style file: its own name, values and bytes."""

    name: str
    value: dict[str, object]
    sha256: str
    origin: str


@dataclass(frozen=True)
class StyleUse:
    """The style facts a render reports: which file, at which scale."""

    name: str
    scale: int | float
    origin: str
    sha256: str

    def as_dict(self) -> dict[str, object]:
        return {
            "name": self.name,
            "scale": self.scale,
            "origin": self.origin,
            "sha256": self.sha256,
        }


@dataclass(frozen=True)
class ExpandedRecipe:
    """The plain recipe object the parser accepts, plus the style used."""

    value: object
    style: StyleUse | None


def _no_duplicates(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result: dict[str, object] = {}
    for key, value in pairs:
        if key in result:
            raise StyleError(f"style file has duplicate key: {key!r}")
        result[key] = value
    return result


def _nonfinite_number(value: str) -> None:
    raise StyleError(f"style file is not valid JSON: {value} is not a JSON number")


def _check_structure(value: object) -> dict[str, object]:
    """Enforce the style file's own shape; field values stay the parser's job."""
    if not isinstance(value, dict):
        raise StyleError("style file must be a JSON object")
    extras = value.keys() - STYLE_KEYS
    if extras:
        raise StyleError(f"style file has unknown fields: {sorted(extras)}")
    version = value.get("version")
    if type(version) is not int or version != 1:
        raise StyleError("style.version must be 1")
    if not isinstance(value.get("name"), str):
        raise StyleError("style.name must be a string")
    for field, allowed in (("frame", FRAME_FIELDS), ("spotlight", SPOTLIGHT_FIELDS)):
        if field in value and isinstance(value[field], dict):
            extras = value[field].keys() - allowed
            if extras:
                raise StyleError(f"style.{field} has unknown fields: {sorted(extras)}")
    for layer in PRESET_LAYERS:
        if layer not in value:
            continue
        presets = value[layer]
        if not isinstance(presets, dict):
            raise StyleError(f"style.{layer} must be a JSON object of presets")
        for preset_name, entry in presets.items():
            if not isinstance(preset_name, str) or not PRESET_NAME.fullmatch(preset_name):
                raise StyleError(f'style.{layer} preset name "{preset_name}" must be {_NAME_RULE}')
            if not isinstance(entry, dict):
                raise StyleError(f"style.{layer}.{preset_name} must be a JSON object")
            forbidden = entry.keys() & FORBIDDEN_PRESET_FIELDS
            if forbidden:
                raise StyleError(
                    f"style.{layer}.{preset_name} has forbidden position or content fields: "
                    f"{sorted(forbidden)}"
                )
    return value


def _document(data: bytes, origin: str) -> StyleDocument:
    """Decode one style file's exact bytes into a structurally valid document."""
    if len(data) > MAX_STYLE_BYTES:
        raise StyleError(f"style file exceeds {MAX_STYLE_BYTES} bytes")
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise StyleError("style file is not valid UTF-8") from exc
    try:
        value = json.loads(text, object_pairs_hook=_no_duplicates, parse_constant=_nonfinite_number)
    except StyleError:
        raise
    except json.JSONDecodeError as exc:
        raise StyleError(f"style file is not valid JSON: {exc.msg}") from exc
    except RecursionError as exc:
        raise StyleError("style file JSON nesting is too deep") from exc
    except ValueError as exc:
        raise StyleError("style file is not valid JSON: number outside parser limits") from exc
    checked = _check_structure(value)
    return StyleDocument(
        name=checked["name"],
        value=checked,
        sha256=hashlib.sha256(data).hexdigest(),
        origin=origin,
    )


_STYLES_ASSET_DIR = "assets/styles"
_bundled_cache: dict[str, StyleDocument] = {}


def bundled_style_names() -> list[str]:
    """The bundled style names, sorted; the wheel is their only home."""
    try:
        directory = resources.files("framecraft") / _STYLES_ASSET_DIR
        names = sorted(
            entry.name[: -len(".json")]
            for entry in directory.iterdir()
            if entry.name.endswith(".json") and entry.is_file()
        )
    except (OSError, ModuleNotFoundError, AttributeError) as exc:
        raise StyleError(f"bundled styles are unreadable: {_STYLES_ASSET_DIR}: {exc}") from exc
    return names


def bundled_style(name: str) -> StyleDocument:
    """Load one bundled style; an unknown name is the shared not-found error."""
    document = _bundled_cache.get(name)
    if document is not None:
        return document
    try:
        data = (resources.files("framecraft") / _STYLES_ASSET_DIR / f"{name}.json").read_bytes()
    except (FileNotFoundError, OSError, ModuleNotFoundError) as exc:
        raise StyleError(_NOT_FOUND.format(name=name)) from exc
    document = _document(data, "bundled")
    _check_declared_name(document, name)
    _bundled_cache[name] = document
    return document


def _check_declared_name(document: StyleDocument, name: str) -> None:
    if document.name != name:
        raise StyleError(f'style "{name}" is defined by a file declaring name "{document.name}"')


def resolve_style(project_dir: Path | None, name: str) -> StyleDocument:
    """A project style wins over a bundled style of the same name."""
    if project_dir is not None:
        candidate = project_dir / STYLES_DIRNAME / f"{name}.json"
        if candidate.exists():
            try:
                data = candidate.read_bytes()
            except OSError as exc:
                raise StyleError(f"cannot read style file: {candidate}: {exc}") from exc
            document = _document(data, "project")
            _check_declared_name(document, name)
            return document
    return bundled_style(name)


# Scale maps: which fields of a style's entries are pixel dimensions, and
# the recipe minimum each integer-typed field never falls below. Float
# fields scale unchanged; every upper bound stays the parser's own rule.
_LAYER_SCALE: dict[str, tuple[dict[tuple[str, ...], int], frozenset[tuple[str, ...]]]] = {
    "texts": (
        {
            ("size",): 6,
            ("plate", "padding"): 0,
            ("plate", "corner_radius"): 0,
            ("underline", "width"): 1,
        },
        frozenset({("tracking",), ("glow", "radius")}),
    ),
    "arrows": (
        {},
        frozenset(
            {
                ("shaft_width",),
                ("head_size",),
                ("bend",),
                ("rounding",),
                ("border_width",),
                ("glow_sigma",),
            }
        ),
    ),
    "badges": ({("diameter",): 12, ("border", "width"): 1}, frozenset()),
    "shapes": ({("corner_radius",): 0, ("stroke", "width"): 1}, frozenset()),
    "background": ({}, frozenset({("radius",)})),
    "frame": (
        {
            ("corner_radius",): 0,
            ("shadow", "offset_x"): -512,
            ("shadow", "offset_y"): -512,
            ("border", "width"): 1,
        },
        frozenset({("shadow", "blur")}),
    ),
    "spotlight": ({}, frozenset({("blur_radius",)})),
}


def _round_half_up(number: float) -> int:
    """Round toward positive infinity at the half, never banker's rounding."""
    return math.floor(number + 0.5)


def _scale_value(
    value: object,
    path: tuple[str, ...],
    minima: dict[tuple[str, ...], int],
    floats: frozenset[tuple[str, ...]],
    scale: int | float,
) -> object:
    """Scale one style value; non-numbers pass through for the parser to judge."""
    if isinstance(value, dict):
        return {
            key: _scale_value(item, (*path, key), minima, floats, scale)
            for key, item in value.items()
        }
    if type(value) in (int, float):
        product = value * scale
        if path in minima:
            if isinstance(product, float) and not math.isfinite(product):
                return product
            return max(minima[path], _round_half_up(product))
        if path in floats:
            return product
    return value


def _scale_style(style: dict[str, object], scale: int | float) -> dict[str, object]:
    """Every pixel dimension the style supplies, multiplied before the merge."""
    scaled: dict[str, object] = {}
    for key, value in style.items():
        minima, floats = _LAYER_SCALE[key] if key in _LAYER_SCALE else ({}, frozenset())
        if key in PRESET_LAYERS and isinstance(value, dict):
            scaled[key] = {
                name: _scale_value(entry, (), minima, floats, scale)
                for name, entry in value.items()
            }
        else:
            scaled[key] = _scale_value(value, (), minima, floats, scale)
    return scaled


def _style_reference(value: object) -> tuple[str, int | float]:
    """The recipe's style field: a name, or an object with a name and a scale."""
    if isinstance(value, str):
        if not PRESET_NAME.fullmatch(value):
            raise StyleError(f"style.name must be {_NAME_RULE}")
        return value, 1
    if isinstance(value, dict):
        extras = value.keys() - {"name", "scale"}
        if extras:
            raise StyleError(f"style has unknown fields: {sorted(extras)}")
        name = value.get("name")
        if not isinstance(name, str) or not PRESET_NAME.fullmatch(name):
            raise StyleError(f"style.name must be {_NAME_RULE}")
        if "scale" not in value:
            return name, 1
        scale = value["scale"]
        if (
            type(scale) not in (int, float)
            or not (MIN_STYLE_SCALE <= scale <= MAX_STYLE_SCALE)
            or (isinstance(scale, float) and not math.isfinite(scale))
        ):
            raise StyleError(
                f"style.scale must be a finite number between {MIN_STYLE_SCALE} "
                f"and {MAX_STYLE_SCALE}"
            )
        return name, scale
    raise StyleError(
        'style must be a style name string or an object with "name" and the optional "scale"'
    )


def _expand_entries(entries: object, presets: object, layer: str, style_name: str) -> object:
    """Merge each entry's named preset under the entry's own fields."""
    if not isinstance(entries, list):
        return entries
    known = presets if isinstance(presets, dict) else {}
    expanded: list[object] = []
    for index, entry in enumerate(entries):
        if not isinstance(entry, dict) or "preset" not in entry:
            expanded.append(entry)
            continue
        name = entry["preset"]
        if not isinstance(name, str) or name not in known:
            raise StyleError(
                f'{layer}[{index}].preset "{name}" is not defined by style "{style_name}"'
            )
        expanded.append({**known[name], **{k: v for k, v in entry.items() if k != "preset"}})
    return expanded


def _expand_arrows(entries: object, presets: object, style_name: str) -> object:
    """An arrow's style may be a preset name, or a preset plus overrides."""
    if not isinstance(entries, list):
        return entries
    known = presets if isinstance(presets, dict) else {}
    expanded: list[object] = []
    for index, entry in enumerate(entries):
        if not isinstance(entry, dict) or "style" not in entry:
            expanded.append(entry)
            continue
        style = entry["style"]
        if isinstance(style, str):
            if style not in known:
                raise StyleError(
                    f'arrows[{index}].style "{style}" is not defined by style "{style_name}"'
                )
            expanded.append({**entry, "style": dict(known[style])})
            continue
        if isinstance(style, dict) and "preset" in style:
            name = style["preset"]
            if not isinstance(name, str) or name not in known:
                raise StyleError(
                    f'arrows[{index}].style.preset "{name}" is not defined by style "{style_name}"'
                )
            merged = {**known[name], **{k: v for k, v in style.items() if k != "preset"}}
            expanded.append({**entry, "style": merged})
            continue
        expanded.append(entry)
    return expanded


def _merge(
    recipe: dict[str, object], scaled: dict[str, object], style_name: str
) -> dict[str, object]:
    """Recipe fields over the style's, per the settled rules of each layer."""
    out = {key: value for key, value in recipe.items() if key != "style"}
    if "background" not in out and "background" in scaled:
        out["background"] = scaled["background"]
    if "frame" in scaled:
        style_frame = scaled["frame"]
        if "frame" not in out:
            out["frame"] = style_frame
        elif isinstance(out["frame"], dict) and isinstance(style_frame, dict):
            out["frame"] = {**style_frame, **out["frame"]}
    if (
        "spotlight" in out
        and "spotlight" in scaled
        and isinstance(out["spotlight"], dict)
        and isinstance(scaled["spotlight"], dict)
    ):
        merged = dict(out["spotlight"])
        for field in ("opacity", "color", "blur_radius"):
            if field not in merged and field in scaled["spotlight"]:
                merged[field] = scaled["spotlight"][field]
        out["spotlight"] = merged
    # Presets are referenced per entry, so a style's preset map never adds a
    # layer the recipe does not carry; only entries that exist can use one.
    for layer in ("texts", "badges", "shapes"):
        if layer in out:
            out[layer] = _expand_entries(out[layer], scaled.get(layer), layer, style_name)
    if "arrows" in out:
        out["arrows"] = _expand_arrows(out["arrows"], scaled.get("arrows"), style_name)
    return out


def _reject_presets_without_style(recipe: dict[str, object]) -> None:
    """A preset is meaningless without a named style; name the first offender."""
    for layer in ("texts", "badges", "shapes"):
        entries = recipe.get(layer)
        if not isinstance(entries, list):
            continue
        for index, entry in enumerate(entries):
            if isinstance(entry, dict) and "preset" in entry:
                raise StyleError(
                    f'{layer}[{index}].preset "{entry["preset"]}" requires a recipe style'
                )
    arrows = recipe.get("arrows")
    if not isinstance(arrows, list):
        return
    for index, entry in enumerate(arrows):
        if not isinstance(entry, dict):
            continue
        style = entry.get("style")
        if isinstance(style, str):
            raise StyleError(f'arrows[{index}].style "{style}" requires a recipe style')
        if isinstance(style, dict) and "preset" in style:
            raise StyleError(
                f'arrows[{index}].style.preset "{style["preset"]}" requires a recipe style'
            )


def expand_recipe(value: object, project_dir: Path | None) -> ExpandedRecipe:
    """Expand one decoded recipe object against the style it names, if any."""
    if not isinstance(value, dict) or "style" not in value:
        if isinstance(value, dict):
            _reject_presets_without_style(value)
        return ExpandedRecipe(value, None)
    name, scale = _style_reference(value["style"])
    document = resolve_style(project_dir, name)
    scaled = _scale_style(document.value, scale)
    merged = _merge(value, scaled, document.name)
    return ExpandedRecipe(
        value=merged,
        style=StyleUse(name=name, scale=scale, origin=document.origin, sha256=document.sha256),
    )


def styles_overview() -> dict[str, object]:
    """The bundled styles and every preset name each defines, sorted by name."""
    styles: list[dict[str, object]] = []
    for name in bundled_style_names():
        document = bundled_style(name)
        presets: dict[str, list[str]] = {}
        for layer in PRESET_LAYERS:
            declared = document.value.get(layer)
            presets[layer] = sorted(declared) if isinstance(declared, dict) else []
        styles.append({"name": name, "presets": presets})
    return {"styles": styles}


def bundled_style_object(name: str) -> dict[str, object]:
    """One bundled style's own JSON object, printable and reusable as a project file."""
    return dict(bundled_style(name).value)


__all__ = [
    "MAX_STYLE_BYTES",
    "STYLES_DIRNAME",
    "ExpandedRecipe",
    "StyleDocument",
    "StyleError",
    "StyleUse",
    "bundled_style",
    "bundled_style_names",
    "bundled_style_object",
    "expand_recipe",
    "resolve_style",
    "styles_overview",
]
