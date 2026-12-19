"""The recipe document: strict decode, parse and the assembled value."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

from ..targets import TargetError, parse_targets_map
from .arrows import Arrow, LinkedArrow, _arrows
from .badges import Badge, _badges
from .core import (
    MAX_PIXELS,
    MAX_RECIPE_BYTES,
    Background,
    CropBox,
    PaddingSides,
    RecipeError,
    SourceInfo,
    _integer,
    _object,
    _padding,
    _source,
    _source_rect,
    crop_inside,
    output_within_admission_limit,
    padding_sides,
    parse_background,
)
from .export import Aspect, Export, _aspect, aspect_padding, parse_export
from .frame import Frame, _frame
from .images import ImageOverlay, _images
from .redactions import Redaction, _redactions
from .shapes import Shape, _shapes
from .spotlight import Spotlight, _spotlight
from .texts import TextNote, _texts


@dataclass(frozen=True)
class Recipe:
    version: int
    source: SourceInfo
    brief: str
    crop: CropBox
    padding: int | PaddingSides
    background: Background
    authored_padding: int | PaddingSides
    spotlight: Spotlight | None = None
    arrows: tuple[Arrow | LinkedArrow, ...] | None = None
    shapes: tuple[Shape, ...] | None = None
    images: tuple[ImageOverlay, ...] | None = None
    badges: tuple[Badge, ...] | None = None
    frame: Frame | None = None
    texts: tuple[TextNote, ...] | None = None
    redactions: tuple[Redaction, ...] | None = None
    order: tuple[str, ...] | None = None
    export: Export | None = None
    aspect: Aspect | None = None
    targets: dict[str, dict[str, object]] | None = None

    def as_dict(self) -> dict[str, object]:
        result: dict[str, object] = {
            "version": self.version,
            "source": self.source.as_dict(),
            "brief": self.brief,
            "crop": self.crop.as_dict(),
            "padding": (
                self.authored_padding
                if isinstance(self.authored_padding, int)
                else self.authored_padding.as_dict()
            ),
            "background": (
                self.background if isinstance(self.background, str) else self.background.as_dict()
            ),
        }
        if self.aspect is not None:
            result["aspect"] = self.aspect.as_dict()
        if self.spotlight is not None:
            result["spotlight"] = self.spotlight.as_dict()
        if self.arrows is not None:
            result["arrows"] = [arrow.as_dict() for arrow in self.arrows]
        if self.shapes is not None:
            result["shapes"] = [shape.as_dict() for shape in self.shapes]
        if self.images is not None:
            result["images"] = [overlay.as_dict() for overlay in self.images]
        if self.badges is not None:
            result["badges"] = [badge.as_dict() for badge in self.badges]
        if self.frame is not None:
            result["frame"] = self.frame.as_dict()
        if self.texts is not None:
            result["texts"] = [note.as_dict() for note in self.texts]
        if self.redactions is not None:
            result["redactions"] = [redaction.as_dict() for redaction in self.redactions]
        if self.order is not None:
            result["order"] = list(self.order)
        if self.export is not None:
            result["export"] = self.export.as_dict()
        if self.targets is not None:
            result["targets"] = self.targets
        return result


def _validate_callout_references(
    arrows: tuple[Arrow | LinkedArrow, ...],
    texts: tuple[TextNote, ...] | None,
    badges: tuple[Badge, ...] | None,
) -> None:
    """Check every linked arrow's note references against the parsed entries."""
    text_total = len(texts or ())
    badge_total = len(badges or ())
    for index, arrow in enumerate(arrows):
        if not isinstance(arrow, LinkedArrow):
            continue
        path = f"arrows[{index}].note"
        for position, reference in enumerate(arrow.note.texts):
            if reference >= text_total:
                raise RecipeError(f"{path}.texts[{position}] has no matching text note")
        for position, reference in enumerate(arrow.note.badges):
            if reference >= badge_total:
                raise RecipeError(f"{path}.badges[{position}] has no matching badge")


# The five overlay layers the optional top-level order field names. The
# tuple is also the default paint order, first at the bottom.
ORDER_LAYERS = ("shapes", "images", "arrows", "badges", "texts")
_ORDER_NAMES = ", ".join(f'"{name}"' for name in ORDER_LAYERS)


def _order(value: object) -> tuple[str, ...]:
    """Parse the optional paint order: the five layer names once each."""
    if not isinstance(value, list):
        raise RecipeError("order must be an array of layer names")
    names: list[str] = []
    for index, item in enumerate(value):
        if not isinstance(item, str) or item not in ORDER_LAYERS:
            raise RecipeError(f"order[{index}] must be one of {_ORDER_NAMES}")
        names.append(item)
    if len(names) != len(ORDER_LAYERS) or set(names) != set(ORDER_LAYERS):
        raise RecipeError(f"order must hold each of {_ORDER_NAMES} exactly once")
    return tuple(names)


def _no_duplicates(label: str):
    """Build the object-pairs hook that rejects a repeated key, naming the file."""

    def hook(pairs: list[tuple[str, object]]) -> dict:
        # json invokes this hook for every object, including objects inside arrays.
        result: dict[str, object] = {}
        for key, value in pairs:
            if key in result:
                raise RecipeError(f"{label} has duplicate key: {key!r}")
            result[key] = value
        return result

    return hook


def _nonfinite_number(label: str):
    """Build the parse-constant hook that rejects NaN and Infinity, naming the file."""

    def reject(value: str) -> None:
        raise RecipeError(f"{label} is not valid JSON: {value} is not a JSON number")

    return reject


def decode_bounded_json(data: bytes, label: str, limit: int) -> object:
    """Decode one bounded JSON document with the boundary's shared strictness.

    The size limit, the UTF-8 requirement, the duplicate-key rejection and
    the nonfinite-number rejection belong to the bytes themselves, so every
    strict JSON file this CLI reads - a recipe, a batch manifest, a
    composition - decodes through here and names its own file in failures.
    """
    if len(data) > limit:
        raise RecipeError(f"{label} exceeds {limit} bytes")
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise RecipeError(f"{label} is not valid UTF-8") from exc
    try:
        return json.loads(
            text,
            object_pairs_hook=_no_duplicates(label),
            parse_constant=_nonfinite_number(label),
        )
    except RecipeError:
        raise
    except json.JSONDecodeError as exc:
        raise RecipeError(f"{label} is not valid JSON: {exc.msg}") from exc
    except RecursionError as exc:
        raise RecipeError(f"{label} JSON nesting is too deep") from exc
    except ValueError as exc:
        raise RecipeError(f"{label} is not valid JSON: number outside parser limits") from exc


def decode_recipe_bytes(data: bytes) -> object:
    """Decode recipe bytes with the boundary's shared strictness.

    Style expansion runs between this decode and the parse, so the parser
    validates an expanded recipe exactly as it validates bytes a user
    wrote by hand.
    """
    return decode_bounded_json(data, "recipe.json", MAX_RECIPE_BYTES)


def parse_recipe_value(value: object, project_dir: Path | None = None) -> Recipe:
    """Parse one decoded recipe object; the same rules as a byte parse.

    Style expansion runs between the decode and this function, so the
    parser validates an expanded recipe exactly as it validates bytes a
    user wrote by hand. ``project_dir`` names the project the recipe's
    ``images`` assets resolve inside; without it an ``images`` field is
    unknown, exactly as a ``style`` field is without expansion.
    """
    fields = {
        "version",
        "source",
        "brief",
        "crop",
        "padding",
        "background",
        "spotlight",
        "arrows",
        "shapes",
        "badges",
        "frame",
        "texts",
        "redactions",
        "order",
        "export",
        "aspect",
        "targets",
    }
    if project_dir is not None:
        fields.add("images")
    raw = _object(value, fields, "recipe")
    version = _integer(raw.get("version"), "version", 1)
    if version != 1:
        raise RecipeError("version must be 1")
    source = _source(raw.get("source"))
    brief = raw.get("brief")
    if not isinstance(brief, str) or not brief.strip():
        raise RecipeError("brief must be a nonblank string")
    box = _object(raw.get("crop"), {"x", "y", "width", "height"}, "crop")
    crop = _source_rect(box, "crop")
    padding = _padding(raw.get("padding"))
    background = parse_background(raw.get("background"), project_dir)
    if not crop_inside(crop, source):
        raise RecipeError("crop must lie fully inside source")
    # The aspect ratio grows the canvas at parse time, so every consumer
    # below works on the grown canvas and the authored padding stays intact.
    aspect = _aspect(raw["aspect"]) if "aspect" in raw else None
    effective_padding = padding
    if aspect is not None:
        grown = aspect_padding(aspect, crop, padding)
        effective_padding = padding if grown == padding_sides(padding) else grown
    if not output_within_admission_limit(crop, effective_padding):
        raise RecipeError(f"output exceeds {MAX_PIXELS} pixel admission limit")
    spotlight = _spotlight(raw["spotlight"], source, crop) if "spotlight" in raw else None
    arrows = _arrows(raw["arrows"], source, crop, effective_padding) if "arrows" in raw else None
    shapes = _shapes(raw["shapes"], crop, effective_padding) if "shapes" in raw else None
    images = (
        _images(raw["images"], project_dir, crop, effective_padding) if "images" in raw else None
    )
    badges = _badges(raw["badges"], crop, effective_padding) if "badges" in raw else None
    frame = _frame(raw["frame"], crop, effective_padding) if "frame" in raw else None
    texts = _texts(raw["texts"], crop, effective_padding) if "texts" in raw else None
    redactions = _redactions(raw["redactions"], source) if "redactions" in raw else None
    order = _order(raw["order"]) if "order" in raw else None
    export = parse_export(raw["export"]) if "export" in raw else None
    targets = None
    if "targets" in raw:
        try:
            # The same validation the pure expansion step ran before the
            # parse; running it again keeps a hand-edited expanded recipe
            # to exactly the same rules.
            targets = parse_targets_map(raw["targets"], source.width, source.height)
        except TargetError as exc:
            raise RecipeError(str(exc)) from exc
    # A linked arrow's note references are checked once every entry is
    # parsed, so a reference may name a text note or badge declared later.
    if arrows is not None:
        _validate_callout_references(arrows, texts, badges)
    return Recipe(
        version=version,
        source=source,
        brief=brief,
        crop=crop,
        padding=effective_padding,
        background=background,
        authored_padding=padding,
        spotlight=spotlight,
        arrows=arrows,
        shapes=shapes,
        images=images,
        badges=badges,
        frame=frame,
        texts=texts,
        redactions=redactions,
        order=order,
        export=export,
        aspect=aspect,
        targets=targets,
    )


def parse_recipe_bytes(data: bytes) -> Recipe:
    """Parse the exact input snapshot. All outside-input failures are RecipeError."""
    return parse_recipe_value(decode_recipe_bytes(data))
