"""Portable projects: exact source snapshot and a bounded editable recipe."""

from __future__ import annotations

import hashlib
import json
import shutil
import warnings
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO

from PIL import Image, ImageOps, UnidentifiedImageError

from .files import new_files
from .schema import (
    MAX_PIXELS,
    MAX_RECIPE_BYTES,
    SUPPORTED_FORMATS,
    SUPPORTED_SOURCE_MODES,
    CropBox,
    Recipe,
    RecipeError,
    SourceInfo,
    decode_bounded_json,
    decode_recipe_bytes,
    parse_recipe_value,
)
from .styles import StyleError, StyleUse, expand_recipe, resolve_style
from .targets import TargetError, expand_targets, parse_targets_map

SOURCE_FILENAME = "source"
RECIPE_FILENAME = "recipe.json"
CAPTURE_FILENAME = "capture.json"


class ProjectError(RuntimeError):
    """A project operation failed for a user-visible reason."""


@dataclass(frozen=True)
class SourceOpenResult:
    info: SourceInfo
    image: Image.Image


def _open_image(stream: BinaryIO, label: str = "source") -> Image.Image:
    """Open one stream lazily, mapping every Pillow failure to a user-visible error."""
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            return Image.open(stream)
    except (Image.DecompressionBombWarning, Image.DecompressionBombError) as exc:
        raise ProjectError(f"{label} exceeds {MAX_PIXELS} pixel admission limit") from exc
    except UnidentifiedImageError as exc:
        raise ProjectError(f"cannot identify {label} as a PNG or JPEG image") from exc
    except (OSError, ValueError, SyntaxError) as exc:
        raise ProjectError(f"cannot open {label} image: {exc}") from exc


def _admit_header(raw: Image.Image, label: str = "source") -> str:
    """Admit format, mode, pixel count and frame count from the header, before any pixel loads."""
    fmt = raw.format
    if fmt is None or fmt not in SUPPORTED_FORMATS:
        raise ProjectError(f"unsupported {label} format: {fmt!r}; expected PNG or JPEG")
    if raw.mode not in SUPPORTED_SOURCE_MODES:
        raise ProjectError(f"unsupported {label} mode: {raw.mode!r}")
    if raw.width * raw.height > MAX_PIXELS:
        raise ProjectError(f"{label} exceeds {MAX_PIXELS} pixel admission limit")
    if getattr(raw, "n_frames", 1) != 1:
        raise ProjectError(
            f"{label} has multiple frames (animation); only single-frame inputs are accepted"
        )
    return fmt


@contextmanager
def open_source(stream: BinaryIO, expected: SourceInfo | None = None) -> Iterator[SourceOpenResult]:
    """Hash and decode one snapshot, admitting its header before loading pixels.

    Both create and render use the same format/mode/frame/size and EXIF policy.
    The decoded image is valid only within this context. The caller owns stream.
    """
    stream.seek(0)
    digest = hashlib.file_digest(stream, "sha256").hexdigest()
    if expected is not None and digest != expected.sha256:
        raise ProjectError(
            "source integrity check failed: sha256 mismatch (source may have been replaced)"
        )
    stream.seek(0)
    with _open_image(stream) as raw:
        try:
            fmt = _admit_header(raw)
            # exif_transpose loads pixels once, then orients them in place. No raw fallback.
            ImageOps.exif_transpose(raw, in_place=True)
            info = SourceInfo(digest, raw.width, raw.height, fmt)
            if expected is not None:
                if info.format != expected.format:
                    raise ProjectError("source format changed from recipe")
                if (info.width, info.height) != (expected.width, expected.height):
                    raise ProjectError("source oriented dimensions changed from recipe")
        except (OSError, ValueError, SyntaxError, Image.DecompressionBombError) as exc:
            raise ProjectError(f"cannot decode/orient source image: {exc}") from exc
        yield SourceOpenResult(info, raw)


@contextmanager
def open_admitted_image(stream: BinaryIO, label: str) -> Iterator[Image.Image]:
    """Open, admit and EXIF-orient one image without an integrity expectation.

    Recipe-referenced assets (the ``images`` overlays) pass the same header
    admission the project source passes - format, mode, single frame, pixel
    ceiling - and orient by their EXIF tag the same way, but carry no digest
    the recipe pins, so there is no integrity check to run. The decoded
    image is valid only within this context. The caller owns the stream.
    """
    stream.seek(0)
    with _open_image(stream, label) as raw:
        try:
            _admit_header(raw, label)
            ImageOps.exif_transpose(raw, in_place=True)
        except (OSError, ValueError, SyntaxError, Image.DecompressionBombError) as exc:
            raise ProjectError(f"cannot decode/orient {label} image: {exc}") from exc
        yield raw


def _load_targets_file(path: Path) -> dict[str, object]:
    """Read one ``--targets`` file: exactly ``version`` (1) and ``targets``."""
    try:
        data = path.read_bytes()
    except OSError as exc:
        raise ProjectError(f"cannot read targets file: {exc}") from exc
    try:
        value = decode_bounded_json(data, "targets file", MAX_RECIPE_BYTES)
    except RecipeError as exc:
        raise ProjectError(str(exc)) from exc
    if not isinstance(value, dict):
        raise ProjectError("targets file must be a JSON object")
    extras = value.keys() - {"version", "targets"}
    if extras:
        raise ProjectError(f"targets file has unknown fields: {sorted(extras)}")
    version = value.get("version")
    if type(version) is not int or version != 1:
        raise ProjectError("targets file version must be 1")
    targets = value.get("targets")
    if not isinstance(targets, dict):
        raise ProjectError("targets file targets must be a JSON object of named source rectangles")
    return targets


def compact_json_bytes(value: dict) -> bytes:
    """Use the same UTF-8 encoding for target exports and compact recipes."""
    text = json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    return (text + "\n").encode("utf-8", errors="backslashreplace")


def recipe_bytes(value: dict) -> bytes:
    """Preserve the indented form unless a dense target list needs the space."""
    data = (json.dumps(value, indent=2) + "\n").encode("utf-8")
    if "targets" in value and len(data) > MAX_RECIPE_BYTES:
        return compact_json_bytes(value)
    return data


def create_project(
    image_path: Path,
    project_dir: Path,
    brief: str,
    style: str | None = None,
    targets_file: Path | None = None,
) -> dict[str, object]:
    """Create a new project whose metadata describes the exact copied snapshot.

    An optional bundled ``style`` name is written into the recipe as its
    ``style`` field and nothing else changes: the identity background stays,
    so removing the style line later still leaves a valid recipe. An
    optional ``--targets`` file is validated against the image and its
    named rectangles are written into the recipe's ``targets`` object.
    """
    if not brief or not brief.strip():
        raise ProjectError("brief must be a nonblank string")
    if style is not None:
        # Resolve before anything is written, so an unknown name leaves no
        # partial project behind. A new project has no styles directory yet,
        # so only a bundled style can match.
        resolve_style(project_dir, style)
    raw_targets = _load_targets_file(targets_file) if targets_file is not None else None
    try:
        original = image_path.open("rb")
    except OSError as exc:
        raise ProjectError(f"cannot read image: {exc}") from exc
    with original:
        # Admit the header before any directory or copy exists, so an unsupported
        # or oversized input never costs a full copy. The copy is admitted again
        # in full below; this early check only decides whether copying starts.
        with _open_image(original) as raw:
            _admit_header(raw)
        original.seek(0)
        try:
            project_dir.mkdir()
        except OSError as exc:
            raise ProjectError(f"cannot create new project directory: {exc}") from exc

        completed = False
        try:
            with new_files(project_dir / SOURCE_FILENAME, project_dir / RECIPE_FILENAME) as (
                source,
                target,
            ):
                shutil.copyfileobj(original, source)
                source.flush()
                with open_source(source) as opened:
                    targets = None
                    if raw_targets is not None:
                        # The file's rectangles are admitted against the
                        # exact oriented snapshot before anything is written.
                        targets = parse_targets_map(
                            raw_targets, opened.info.width, opened.info.height
                        )
                    recipe = Recipe(
                        version=1,
                        source=opened.info,
                        brief=brief.strip(),
                        crop=CropBox(0, 0, opened.info.width, opened.info.height),
                        padding=0,
                        background="#FFFFFF",
                        authored_padding=0,
                        targets=targets,
                    )
                written = recipe.as_dict()
                if style is not None:
                    written["style"] = style
                data = recipe_bytes(written)
                # Creation and subsequent loads have exactly the same schema
                # and byte limit; the named style expands exactly as a later
                # load expands it, and target references resolve in the same
                # pure step before it.
                expanded = expand_recipe(expand_targets(decode_recipe_bytes(data)), project_dir)
                parse_recipe_value(expanded.value)
                target.write(data)
            completed = True
            return written
        except RecipeError as exc:
            raise ProjectError(str(exc)) from exc
        except StyleError as exc:
            raise ProjectError(str(exc)) from exc
        except TargetError as exc:
            raise ProjectError(str(exc)) from exc
        except OSError as exc:
            raise ProjectError(f"cannot write new project: {exc}") from exc
        finally:
            if not completed:
                try:
                    project_dir.rmdir()
                except FileNotFoundError:
                    pass
                except OSError as exc:
                    # Never enumerate/delete children: another actor may have added them.
                    raise ProjectError(f"cannot remove partial project directory: {exc}") from exc


@dataclass(frozen=True)
class LoadedRecipe:
    """A parsed recipe with its authored bytes' hash, its expanded JSON and
    the style it named, when it named one."""

    recipe: Recipe
    sha256: str
    expanded: dict[str, object]
    style: StyleUse | None


def load_recipe(project_dir: Path) -> LoadedRecipe:
    recipe_path = project_dir / RECIPE_FILENAME
    try:
        with recipe_path.open("rb") as stream:
            data = stream.read(MAX_RECIPE_BYTES + 1)
        # Target references resolve in a pure step on the decoded JSON, then
        # style expansion runs on the resolved object, so the parser sees a
        # plain recipe object and every authored byte stays hashable and
        # reportable as ever.
        expanded = expand_recipe(expand_targets(decode_recipe_bytes(data)), project_dir)
        recipe = parse_recipe_value(expanded.value, project_dir)
        return LoadedRecipe(
            recipe=recipe,
            sha256=hashlib.sha256(data).hexdigest(),
            expanded=expanded.value if isinstance(expanded.value, dict) else {},
            style=expanded.style,
        )
    except (RecipeError, StyleError, TargetError) as exc:
        raise ProjectError(str(exc)) from exc
    except OSError as exc:
        raise ProjectError(f"cannot read recipe.json: {exc}") from exc
