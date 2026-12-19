"""The ocr command: named text targets for a screenshot that has none.

A screenshot that did not come from ``capture`` carries no element boxes.
``framecraft ocr`` closes that gap locally: it hands the image - a project
directory whose recipe is verified exactly as ``validate`` verifies it and
whose redactions are painted on first, so recognized text never includes
redacted content, or an admitted PNG/JPEG image file - to an on-device
text recognizer and prints every recognized line as a named target in the
same shape ``create --targets`` and the recipe's ``targets`` object take.

Recognition runs on this machine through Apple's Vision framework and uses
no network. Results are a reading aid with errors, so the calling agent
confirms each target on ``preview --targets`` before relying on it, and
recognized text is not a privacy scan. The command writes nothing to a
project it reads.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from importlib import resources
from pathlib import Path

# The slug and de-duplication rules are capture's automatic-target rules,
# so one repository owns one naming behaviour.
from .capture import _slug, _unique_name
from .inspection import InspectionError, _verified_load
from .project import (
    SOURCE_FILENAME,
    ProjectError,
    compact_json_bytes,
    open_admitted_image,
    open_source,
)
from .redactions import apply_redactions
from .render import RenderError
from .schema import MAX_RECIPE_BYTES

DEFAULT_MIN_CONFIDENCE = 0.3
MIN_TIMEOUT_SECONDS = 1
MAX_TIMEOUT_SECONDS = 600
DEFAULT_TIMEOUT_SECONDS = 120
MAX_TARGETS = 500
MAX_LABEL = 200
# The exported targets file is read back by ``create --targets``, which
# holds it in a recipe under the same byte ceiling. The export leaves room
# for the recipe's own metadata and an ordinary brief, so a file that fits
# here still fits in the recipe it is meant for.
MAX_TARGETS_BYTES = MAX_RECIPE_BYTES - 1024

_HELPER_ENV = "FRAMECRAFT_OCR_HELPER"
_HELPER_SOURCE = "assets/ocr/vision_ocr.swift"
_CACHE_DIRECTORY = Path("framecraft") / "ocr"
# Compiling the bundled helper is bounded like the helper run itself, so a
# wedged toolchain cannot hang the command forever.
_COMPILE_TIMEOUT_SECONDS = 300

_NUMBER_FIELDS = ("x", "y", "width", "height", "confidence")
_MALFORMED = (
    "the OCR helper's output is malformed: each line needs a text string and "
    "finite x, y, width, height and confidence numbers"
)


class OcrError(ValueError):
    """An ocr request is invalid for a user-visible reason (exit 2)."""


class OcrEnvironmentError(RuntimeError):
    """The OCR environment failed: no helper, helper failure, output, timeout (exit 4)."""


def _bundled_source() -> bytes:
    """The packaged helper source, read as exact package bytes."""
    try:
        return (resources.files("framecraft") / _HELPER_SOURCE).read_bytes()
    except (FileNotFoundError, OSError, ModuleNotFoundError) as exc:
        raise OcrEnvironmentError(
            f"the bundled OCR helper source is missing: {_HELPER_SOURCE}"
        ) from exc


def _cache_directory() -> Path:
    """The helper cache: $XDG_CACHE_HOME/framecraft/ocr, or ~/.cache there."""
    base = os.environ.get("XDG_CACHE_HOME") or os.path.expanduser("~/.cache")
    return Path(base) / _CACHE_DIRECTORY


def _helper_command() -> str:
    """The helper to run: the environment's, or the compiled bundled one."""
    override = os.environ.get(_HELPER_ENV)
    if override:
        if not Path(override).is_file():
            raise OcrEnvironmentError(
                f"the OCR helper named by {_HELPER_ENV} does not exist: {override}"
            )
        if not os.access(override, os.X_OK):
            raise OcrEnvironmentError(
                f"the OCR helper named by {_HELPER_ENV} is not executable: {override}"
            )
        return override
    if sys.platform != "darwin":
        raise OcrEnvironmentError(
            "no OCR helper available: on-device recognition needs macOS Apple Vision; "
            f"set {_HELPER_ENV} to a helper executable for this platform"
        )
    return _compiled_helper()


def _compiled_helper() -> str:
    """The bundled helper compiled once into the cache, reused afterwards.

    The binary is named by the first 16 hex digits of its source's sha256,
    so a changed package compiles to a new name and the old binary simply
    stops being used. The compile writes through an unpredictable temporary
    name and renames, so a concurrent invocation never runs a half-written
    binary, and an existing binary is reused without touching the toolchain.
    """
    digest = hashlib.sha256(_bundled_source()).hexdigest()[:16]
    cache = _cache_directory()
    binary = cache / f"vision_ocr-{digest}"
    if binary.is_file():
        return str(binary)
    xcrun = shutil.which("xcrun")
    if xcrun is None:
        raise OcrEnvironmentError(
            "no OCR helper available: xcrun was not found on PATH to compile the "
            f"bundled helper; set {_HELPER_ENV} to a helper executable"
        )
    try:
        cache.mkdir(parents=True, exist_ok=True)
        handle, name = tempfile.mkstemp(dir=cache, prefix=".vision_ocr-")
    except OSError as exc:
        raise OcrEnvironmentError(
            f"cannot create the OCR helper cache directory: {cache}: {exc}"
        ) from exc
    os.close(handle)
    temporary = Path(name)
    try:
        with resources.as_file(resources.files("framecraft") / _HELPER_SOURCE) as source_path:
            compiled = subprocess.run(
                [xcrun, "swiftc", "-O", str(source_path), "-o", str(temporary)],
                capture_output=True,
                timeout=_COMPILE_TIMEOUT_SECONDS,
            )
        if compiled.returncode != 0:
            detail = compiled.stderr.decode("utf-8", "replace").strip().splitlines()
            raise OcrEnvironmentError(
                "compiling the bundled OCR helper failed: "
                + (detail[-1] if detail else f"status {compiled.returncode}")
            )
        os.chmod(temporary, 0o755)
        os.replace(temporary, binary)
    except subprocess.TimeoutExpired as exc:
        raise OcrEnvironmentError(
            f"compiling the bundled OCR helper timed out after {_COMPILE_TIMEOUT_SECONDS} seconds"
        ) from exc
    except OcrEnvironmentError:
        raise
    except OSError as exc:
        raise OcrEnvironmentError(f"compiling the bundled OCR helper failed: {exc}") from exc
    finally:
        temporary.unlink(missing_ok=True)
    return str(binary)


def _write_project_png(project_dir: Path, destination: Path) -> tuple[int, int]:
    """One verified project's redacted source as a PNG, with its oriented size."""
    try:
        recipe = _verified_load(project_dir).recipe
    except InspectionError as exc:
        raise OcrError(str(exc)) from exc
    except (ProjectError, RenderError) as exc:
        raise OcrError(str(exc)) from exc
    try:
        with (project_dir / SOURCE_FILENAME).open("rb") as stream:
            with open_source(stream, recipe.source) as opened:
                rgba = opened.image.convert("RGBA")
                try:
                    apply_redactions(rgba, recipe)
                    rgba.save(destination, format="PNG")
                finally:
                    rgba.close()
                return opened.info.width, opened.info.height
    except ProjectError as exc:
        raise OcrError(str(exc)) from exc
    except OSError as exc:
        raise OcrError(f"cannot read the project source: {exc}") from exc


def _write_admitted_png(image_path: Path, destination: Path) -> tuple[int, int]:
    """One admitted image file, EXIF-oriented, as a PNG, with its oriented size."""
    try:
        with image_path.open("rb") as stream:
            with open_admitted_image(stream, "input image") as oriented:
                rgba = oriented.convert("RGBA")
                try:
                    rgba.save(destination, format="PNG")
                finally:
                    rgba.close()
                return oriented.width, oriented.height
    except ProjectError as exc:
        raise OcrError(str(exc)) from exc
    except OSError as exc:
        raise OcrError(f"cannot read the input image: {exc}") from exc


@contextmanager
def _helper_image(input_path: Path) -> Iterator[tuple[Path, int, int]]:
    """The input as one temporary EXIF-oriented PNG, removed on every exit path.

    A project input is verified exactly as ``validate`` verifies it and its
    redactions are painted on, so the recognizer never reads pixels the
    recipe hides; an image file input passes the source admission rules.
    Either way the helper receives a plain oriented PNG, so its boxes are
    in EXIF-oriented source pixels whatever the original file carried.
    """
    try:
        handle, name = tempfile.mkstemp(prefix="framecraft-ocr-", suffix=".png")
    except OSError as exc:
        raise OcrError(f"cannot create a temporary image: {exc}") from exc
    os.close(handle)
    temporary = Path(name)
    try:
        if input_path.is_dir():
            width, height = _write_project_png(input_path, temporary)
        else:
            width, height = _write_admitted_png(input_path, temporary)
        yield temporary, width, height
    finally:
        temporary.unlink(missing_ok=True)


def _recognize(image: Path, timeout: int) -> list[object]:
    """Run the helper once and return its decoded lines."""
    helper = _helper_command()
    try:
        run = subprocess.run([helper, str(image)], capture_output=True, timeout=timeout)
    except subprocess.TimeoutExpired as exc:
        raise OcrEnvironmentError(f"the OCR helper timed out after {timeout} seconds") from exc
    except OSError as exc:
        raise OcrEnvironmentError(f"cannot run the OCR helper: {exc}") from exc
    if run.returncode != 0:
        detail = run.stderr.decode("utf-8", "replace").strip().splitlines()
        suffix = f": {detail[-1]}" if detail else ""
        raise OcrEnvironmentError(f"the OCR helper exited with status {run.returncode}{suffix}")
    try:
        value = json.loads(run.stdout)
    except ValueError as exc:
        raise OcrEnvironmentError(f"the OCR helper printed invalid JSON: {exc}") from exc
    lines = value.get("lines") if isinstance(value, dict) else None
    if not isinstance(lines, list):
        raise OcrEnvironmentError(
            "the OCR helper's output is malformed: expected width, height and a lines array"
        )
    return lines


def _kept_lines(
    lines: list[object], min_confidence: float, width: int, height: int
) -> list[dict[str, object]]:
    """The surviving lines as clipped integer boxes, in reading order.

    Minimum edges floor and maximum edges ceil, then the box clips to the
    image; a box with no positive area is dropped, and so is a line weaker
    than the confidence floor. The order is top to bottom, then left to
    right, by box origin, stable within a tie.
    """
    kept: list[dict[str, object]] = []
    for entry in lines:
        if not isinstance(entry, dict) or not isinstance(entry.get("text"), str):
            raise OcrEnvironmentError(_MALFORMED)
        numbers: list[float] = []
        for field in _NUMBER_FIELDS:
            value = entry.get(field)
            if (
                isinstance(value, bool)
                or not isinstance(value, (int, float))
                or not math.isfinite(value)
            ):
                raise OcrEnvironmentError(_MALFORMED)
            numbers.append(float(value))
        x, y, box_width, box_height, confidence = numbers
        if confidence < min_confidence:
            continue
        x0 = max(0, math.floor(x))
        y0 = max(0, math.floor(y))
        x1 = min(width, math.ceil(x + box_width))
        y1 = min(height, math.ceil(y + box_height))
        if x1 <= x0 or y1 <= y0:
            continue
        kept.append(
            {
                "x": x0,
                "y": y0,
                "width": x1 - x0,
                "height": y1 - y0,
                "text": entry["text"],
                "confidence": confidence,
            }
        )
    kept.sort(key=lambda line: (line["y"], line["x"]))
    return kept


def _targets_and_lines(
    kept: list[dict[str, object]],
) -> tuple[dict[str, dict[str, object]], list[dict[str, object]], bool]:
    """Name the kept lines and build the targets object and the lines array."""
    truncated = len(kept) > MAX_TARGETS
    if truncated:
        kept = kept[:MAX_TARGETS]
    targets: dict[str, dict[str, object]] = {}
    names: list[dict[str, object]] = []
    taken: set[str] = set()
    for line in kept:
        text = line["text"]
        assert isinstance(text, str)
        slug = _slug(text)
        name = _unique_name(f"text-{slug}" if slug else "text-line", taken)
        taken.add(name)
        box: dict[str, object] = {
            "x": line["x"],
            "y": line["y"],
            "width": line["width"],
            "height": line["height"],
        }
        label = text[:MAX_LABEL]
        if label:
            box["label"] = label
        targets[name] = box
        names.append({"name": name, "text": text, "confidence": line["confidence"]})
    return targets, names, truncated


def _write_targets_file(output: Path, targets: dict[str, dict[str, object]]) -> None:
    """Write a new file only when create can use the target list."""
    if not targets:
        raise OcrError("nothing was recognized. To print the result on stdout, omit --output")
    data = compact_json_bytes({"version": 1, "targets": targets})
    if len(data) > MAX_TARGETS_BYTES:
        raise OcrError(
            f"targets file too large ({len(data)} bytes, limit {MAX_TARGETS_BYTES}). "
            "To print the result on stdout, omit --output"
        )
    try:
        with output.open("xb") as stream:
            stream.write(data)
    except FileExistsError as exc:
        raise OcrError(f"output file already exists (refusing to overwrite): {output}") from exc
    except OSError as exc:
        raise OcrError(f"cannot write the output file: {exc}") from exc


def ocr_project(
    input_path: Path,
    output: Path | None = None,
    min_confidence: float = DEFAULT_MIN_CONFIDENCE,
    timeout: int = DEFAULT_TIMEOUT_SECONDS,
) -> dict[str, object]:
    """Recognize one input's text locally; named targets, ready to copy."""
    if (
        isinstance(min_confidence, bool)
        or not isinstance(min_confidence, (int, float))
        or not math.isfinite(min_confidence)
        or not 0.0 <= min_confidence <= 1.0
    ):
        raise OcrError("--min-confidence must be a number from 0 through 1")
    if (
        isinstance(timeout, bool)
        or not isinstance(timeout, int)
        or not MIN_TIMEOUT_SECONDS <= timeout <= MAX_TIMEOUT_SECONDS
    ):
        raise OcrError(
            f"--timeout must be an integer from {MIN_TIMEOUT_SECONDS} through {MAX_TIMEOUT_SECONDS}"
        )
    if not input_path.exists():
        raise OcrError(f"input does not exist: {input_path}")
    if not input_path.is_dir() and not input_path.is_file():
        raise OcrError(f"input must be a project directory or a PNG/JPEG image file: {input_path}")
    with _helper_image(input_path) as (image, width, height):
        recognized = _recognize(image, timeout)
    kept = _kept_lines(recognized, min_confidence, width, height)
    targets, lines, truncated = _targets_and_lines(kept)
    if output is not None:
        _write_targets_file(output, targets)
    result: dict[str, object] = {
        "version": 1,
        "engine": "apple-vision",
        "image_size": [width, height],
        "targets": targets,
        "lines": lines,
    }
    if truncated:
        result["truncated"] = True
    return result


__all__ = ["OcrEnvironmentError", "OcrError", "ocr_project"]
