"""The capture command: one web page into a project, with named targets.

``framecraft capture`` loads a URL in a private headless Chrome, takes a PNG
screenshot and creates a project from it exactly as ``create`` would: the
same files, the same recipe, the same stdout. The page's element boxes
become the recipe's ``targets`` object, named through ``--target
NAME=CSS`` and ``--auto-targets``, so the calling agent references controls
by name instead of reading pixels, and the project also records a
``capture.json`` with the capture's own facts.

By default the page loads logged out, in a fresh temporary profile removed
on every exit path. ``--profile DIR`` instead runs Chrome on a kept profile
the ``signin`` command made, so its requests carry that profile's
sessions. A kept profile is never deleted.

``--expand CSS`` lays the page out so the first element matching CSS
shows all of its vertical content, for the pages that scroll inside a
panel rather than inside the document.

This is the one command that uses the network and runs a browser, and the
one command whose failures split in two: usage and validation problems
(bad flags, a URL scheme the command does not take, a selector that
matches nothing, an image over the admission limit) are the caller's and
exit 2, while environment problems (Chrome not found, Chrome exiting, a
navigation error, a timeout) exit 4. Any failure leaves no project
directory and no temporary profile behind. A kept profile is never
deleted, though Chrome may have written to it.
"""

from __future__ import annotations

import base64
import json
import math
import os
import re
import shutil
import struct
import tempfile
import time
from datetime import UTC, datetime
from pathlib import Path

from .browser import (
    BrowserError,
    ProfileError,
    browser_session,
    discover_chrome,
    kept_profile,
    url_scheme_allowed,
)
from .cdp import CdpError
from .expand import ExpandEnvironmentError, ExpandError, expand_container
from .files import new_files
from .project import CAPTURE_FILENAME, ProjectError, create_project
from .schema import MAX_PIXELS
from .targets import TARGET_NAME

DEFAULT_VIEWPORT = (1200, 900)
MIN_VIEWPORT_SIDE = 200
MAX_VIEWPORT_SIDE = 8000
MIN_SCALE = 1
MAX_SCALE = 4
MIN_WAIT_MS = 0
MAX_WAIT_MS = 60000
MIN_TIMEOUT_SECONDS = 1
MAX_TIMEOUT_SECONDS = 600
MAX_AUTO_TARGETS = 300
# A bound on the candidate list the page may return, so a pathological page
# cannot balloon the evaluate result; the first 300 survive.
MAX_AUTO_CANDIDATES = 2000
MAX_LABEL = 200

AUTO_SELECTOR = (
    "a, button, input, select, textarea, summary, label, h1, h2, h3, "
    "[role=button], [role=link], [role=tab], [role=menuitem], "
    "[role=checkbox], [role=switch]"
)
AUTO_ROLES = ("button", "link", "tab", "menuitem", "checkbox", "switch")

_TARGET_NAME_RULE = "1 through 40 characters of a-z, 0-9, _ and -"


class CaptureError(ValueError):
    """A capture request is invalid for a user-visible reason (exit 2)."""


# The environment failure both browser commands share, under capture's own
# name: discovery and the shared client raise it directly.
CaptureEnvironmentError = BrowserError


def _check_url(url: str) -> None:
    if not url_scheme_allowed(url):
        raise CaptureError("URL must start with http://, https:// or file://")


def _parse_viewport(value: str) -> tuple[int, int]:
    match = re.fullmatch(r"([0-9]+)x([0-9]+)", value.strip())
    if match is None:
        raise CaptureError("--viewport must look like WIDTHxHEIGHT, for example 1200x900")
    width, height = int(match[1]), int(match[2])
    for side, label in ((width, "width"), (height, "height")):
        if not MIN_VIEWPORT_SIDE <= side <= MAX_VIEWPORT_SIDE:
            raise CaptureError(
                f"--viewport {label} must be an integer from "
                f"{MIN_VIEWPORT_SIDE} through {MAX_VIEWPORT_SIDE}"
            )
    return width, height


def _parse_expand(entries: list[str]) -> str | None:
    """The one --expand selector, when the flag was given at all."""
    if not entries:
        return None
    if len(entries) > 1:
        raise CaptureError("--expand may be given once")
    selector = entries[0].strip()
    if not selector:
        raise CaptureError("--expand needs a CSS selector")
    return selector


def _parse_named_targets(entries: list[str]) -> list[tuple[str, str]]:
    """Each --target entry is NAME=CSS, unique, with a well-formed name."""
    named: list[tuple[str, str]] = []
    seen: set[str] = set()
    for entry in entries:
        name, separator, selector = entry.partition("=")
        if not separator or not name or not selector:
            raise CaptureError(f'--target must look like NAME=CSS, not "{entry}"')
        if not TARGET_NAME.fullmatch(name):
            raise CaptureError(f'--target name "{name}" must be {_TARGET_NAME_RULE}')
        if name in seen:
            raise CaptureError(f'--target name "{name}" is repeated')
        seen.add(name)
        named.append((name, selector))
    return named


def _page_facts_expression(selectors: list[str], auto_targets: bool) -> str:
    """One Runtime.evaluate expression returning the page's raw target facts.

    The expression answers everything the command needs in one round trip:
    the scroll offset, the device pixel ratio, the document's scroll size
    and, per requested selector, every match's CSS-pixel box, plus the
    automatic candidates in document order. All device-pixel arithmetic,
    clipping and naming happen in this module, deterministically. The
    ``const S = [...]`` line is the selector contract the capture stub in
    the test suite answers.
    """
    return (
        "(() => {\n"
        f"  const S = {json.dumps(selectors)};\n"
        f"  const AUTO = {'true' if auto_targets else 'false'};\n"
        f"  const AUTO_SELECTOR = {json.dumps(AUTO_SELECTOR)};\n"
        f"  const ROLES = new Set({json.dumps(list(AUTO_ROLES))});\n"
        "  const box = (el) => { const r = el.getBoundingClientRect();\n"
        "    return {x: r.left, y: r.top, width: r.width, height: r.height}; };\n"
        "  const out = {\n"
        "    scrollX: window.scrollX, scrollY: window.scrollY,\n"
        "    dpr: window.devicePixelRatio,\n"
        "    docWidth: document.documentElement.scrollWidth,\n"
        "    docHeight: document.documentElement.scrollHeight,\n"
        "    innerWidth: window.innerWidth, innerHeight: window.innerHeight,\n"
        "    boxes: {}, auto: [] };\n"
        "  for (const selector of S) {\n"
        "    out.boxes[selector] = Array.from(document.querySelectorAll(selector), box);\n"
        "  }\n"
        "  if (AUTO) {\n"
        f"    for (const el of document.querySelectorAll(AUTO_SELECTOR)) {{\n"
        f"      if (out.auto.length >= {MAX_AUTO_CANDIDATES}) {{ break; }}\n"
        "      const name = [el.getAttribute('aria-label'),\n"
        "                    (el.innerText || '').trim(),\n"
        "                    el.getAttribute('placeholder'),\n"
        "                    (el.value === undefined || el.value === null)\n"
        "                      ? '' : String(el.value),\n"
        "                    el.getAttribute('name'),\n"
        "                    el.id]\n"
        "        .find((part) => typeof part === 'string' && part.trim() !== '');\n"
        "      if (!name) { continue; }\n"
        "      const rect = box(el);\n"
        "      if (rect.width <= 0 || rect.height <= 0) { continue; }\n"
        "      const role = el.getAttribute('role');\n"
        "      out.auto.push({box: rect, name: name,\n"
        "        prefix: (role && ROLES.has(role)) ? role : el.tagName.toLowerCase()});\n"
        "    }\n"
        "  }\n"
        "  return JSON.stringify(out);\n"
        "})()"
    )


def _page_facts(result: dict) -> dict:
    """The evaluate reply's decoded facts, with their shape checked."""
    value = (result.get("result") or {}).get("value")
    if not isinstance(value, str):
        raise CaptureEnvironmentError("reading the page's element boxes failed")
    try:
        facts = json.loads(value)
    except ValueError as exc:
        raise CaptureEnvironmentError(f"reading the page's element boxes failed: {exc}") from exc
    if not isinstance(facts, dict) or not isinstance(facts.get("boxes"), dict):
        raise CaptureEnvironmentError("the page's element boxes came back malformed")
    return facts


def _png_size(data: bytes) -> tuple[int, int]:
    """The PNG header's own width and height, without decoding the image."""
    if len(data) < 24 or data[:8] != b"\x89PNG\r\n\x1a\n" or data[12:16] != b"IHDR":
        raise CaptureEnvironmentError("Chrome returned a screenshot that is not a PNG")
    width, height = struct.unpack(">II", data[16:24])
    return width, height


def _device_span(start: float, extent: float, offset: float, ratio: float) -> tuple[int, int]:
    low = (start + offset) * ratio
    high = (start + extent + offset) * ratio
    # At 3x, scrolling one device pixel moves a third of a CSS pixel.
    # Chrome can then report 509.000015 for an edge at 509. Ignore that
    # noise before rounding outwards, without collapsing subpixel targets.
    if ratio == 3 and high - low >= 1:
        # Allow one single-precision rounding step at this magnitude.
        # Bound it even on long documents to less than 0.003 device pixels.
        magnitude = min(max(abs(low), abs(high)), MAX_VIEWPORT_SIDE * ratio)
        tolerance = magnitude * 2**-23
        if abs(low - round(low)) <= tolerance:
            low = round(low)
        if abs(high - round(high)) <= tolerance:
            high = round(high)
    return math.floor(low), math.ceil(high)


def _device_box(
    box: object, offset: tuple[float, float], ratio: float, image: tuple[int, int]
) -> tuple[int, int, int, int]:
    """One element box in device pixels, floored and ceiled, clipped to the image.

    ``offset`` moves the box from the page's viewport coordinates into the
    coordinate space of the image that was captured: no offset for a
    viewport screenshot, the scroll offset for a document screenshot.
    """
    if not isinstance(box, dict):
        raise CaptureEnvironmentError("the page's element boxes came back malformed")
    try:
        x = float(box["x"])
        y = float(box["y"])
        width = float(box["width"])
        height = float(box["height"])
    except (KeyError, TypeError, ValueError) as exc:
        raise CaptureEnvironmentError("the page's element boxes came back malformed") from exc
    x0, x1 = _device_span(x, width, offset[0], ratio)
    y0, y1 = _device_span(y, height, offset[1], ratio)
    x0 = max(0, x0)
    y0 = max(0, y0)
    x1 = min(image[0], x1)
    y1 = min(image[1], y1)
    return (x0, y0, x1 - x0, y1 - y0)


def _slug(name: str) -> str:
    """The name lowercased, outside-a-z0-9 runs folded to -, trimmed of -."""
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")


def _unique_name(base: str, taken: set[str]) -> str:
    """The base cut to 40 characters, then -2, -3 and so on on a repeat."""
    name = base[:40]
    suffix = 2
    while name in taken:
        tail = f"-{suffix}"
        name = f"{base[: 40 - len(tail)]}{tail}"
        suffix += 1
    return name


def _scroll_offset(facts: dict) -> tuple[float, float]:
    """The page's scroll offset in CSS pixels, its fractions kept."""
    values = []
    for key in ("scrollX", "scrollY"):
        value = facts.get(key, 0)
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            value = 0
        values.append(float(value))
    return (values[0], values[1])


def _resolve_targets(
    facts: dict,
    named: list[tuple[str, str]],
    auto_targets: bool,
    ratio: float,
    image: tuple[int, int],
    document_origin: bool,
) -> dict[str, dict[str, object]]:
    """The recipe's targets object: explicit names first, then automatic ones.

    The page reports every box in viewport coordinates, which are the
    coordinates of a viewport screenshot already. A document screenshot
    starts at the document's top left instead, so its boxes carry the
    scroll offset.
    """
    offset = _scroll_offset(facts) if document_origin else (0.0, 0.0)
    targets: dict[str, dict[str, object]] = {}
    for name, selector in named:
        candidates = facts["boxes"].get(selector)
        for candidate in candidates if isinstance(candidates, list) else []:
            box = _device_box(candidate, offset, ratio, image)
            if box[2] > 0 and box[3] > 0:
                targets[name] = {"x": box[0], "y": box[1], "width": box[2], "height": box[3]}
                break
        else:
            raise CaptureError(
                f'--target "{name}" matched no visible element for selector "{selector}"'
            )
    if not auto_targets:
        return targets
    taken = set(targets)
    drawn = 0
    for entry in facts.get("auto", []):
        if drawn >= MAX_AUTO_TARGETS:
            break
        if not isinstance(entry, dict) or not isinstance(entry.get("name"), str):
            continue
        box = _device_box(entry.get("box"), offset, ratio, image)
        if box[2] <= 0 or box[3] <= 0:
            continue
        prefix = entry.get("prefix")
        if not isinstance(prefix, str) or not prefix:
            prefix = "element"
        name = _unique_name(f"{prefix}-{_slug(entry['name'])}", taken)
        taken.add(name)
        targets[name] = {
            "x": box[0],
            "y": box[1],
            "width": box[2],
            "height": box[3],
            "label": entry["name"][:MAX_LABEL],
        }
        drawn += 1
    return targets


def _ratio(facts: dict, scale: int) -> float:
    """The page's own device pixel ratio, which the launch forced to scale."""
    dpr = facts.get("dpr")
    if isinstance(dpr, (int, float)) and not isinstance(dpr, bool) and dpr > 0:
        return float(dpr)
    return float(scale)


def _navigate_result(result: dict) -> None:
    error = result.get("errorText")
    if error:
        raise CaptureEnvironmentError(f"navigation failed: {error}")


def capture_project(
    url: str,
    project_dir: Path,
    brief: str,
    viewport: str = "1200x900",
    scale: int = 2,
    full_page: bool = False,
    expand: list[str] | None = None,
    wait: int = 500,
    timeout: int = 30,
    named_targets: list[str] | None = None,
    auto_targets: bool = False,
    chrome_path: str | None = None,
    style: str | None = None,
    profile: Path | None = None,
) -> dict[str, object]:
    """Capture one page and create the project; the recipe as create prints it."""
    _check_url(url)
    width, height = _parse_viewport(viewport)
    if type(scale) is not int or not MIN_SCALE <= scale <= MAX_SCALE:
        raise CaptureError(f"--scale must be an integer from {MIN_SCALE} through {MAX_SCALE}")
    if type(wait) is not int or not MIN_WAIT_MS <= wait <= MAX_WAIT_MS:
        raise CaptureError(f"--wait must be an integer from {MIN_WAIT_MS} through {MAX_WAIT_MS}")
    if type(timeout) is not int or not MIN_TIMEOUT_SECONDS <= timeout <= MAX_TIMEOUT_SECONDS:
        raise CaptureError(
            f"--timeout must be an integer from {MIN_TIMEOUT_SECONDS} through {MAX_TIMEOUT_SECONDS}"
        )
    named = _parse_named_targets(list(named_targets or []))
    expand_selector = _parse_expand(list(expand or []))
    # A bad --profile path is the caller's mistake (exit 2) and is settled
    # before anything about the environment is looked at.
    try:
        kept = None if profile is None else kept_profile(profile)
    except ProfileError as exc:
        raise CaptureError(str(exc)) from exc
    chrome = discover_chrome(chrome_path)
    try:
        with browser_session(chrome, (width, height), scale, kept, timeout) as (session, product):
            target_id = session.call("Target.createTarget", {"url": "about:blank"})["targetId"]
            session_id = session.call(
                "Target.attachToTarget", {"targetId": target_id, "flatten": True}
            )["sessionId"]
            session.call("Page.enable", session=session_id)
            session.call(
                "Emulation.setDeviceMetricsOverride",
                {"width": width, "height": height, "deviceScaleFactor": scale, "mobile": False},
                session=session_id,
            )
            _navigate_result(session.call("Page.navigate", {"url": url}, session=session_id))
            session.wait_event("Page.loadEventFired", session=session_id)
            pause = min(wait / 1000.0, session.remaining())
            if pause > 0:
                time.sleep(pause)
            expand_record: dict[str, object] | None = None
            if expand_selector is not None:
                try:
                    outcome = expand_container(
                        session, session_id, expand_selector, width, height, scale
                    )
                except ExpandError as exc:
                    raise CaptureError(str(exc)) from exc
                except ExpandEnvironmentError as exc:
                    raise CaptureEnvironmentError(str(exc)) from exc
                pause = min(wait / 1000.0, session.remaining())
                if pause > 0:
                    time.sleep(pause)
                expand_record = {
                    "selector": expand_selector,
                    "methods": list(outcome.methods),
                    "viewport_height": outcome.viewport_height,
                }
            evaluate = session.call(
                "Runtime.evaluate",
                {
                    "expression": _page_facts_expression(
                        [selector for _, selector in named], auto_targets
                    ),
                    "returnByValue": True,
                },
                session=session_id,
            )
            if evaluate.get("exceptionDetails"):
                raise CaptureEnvironmentError(
                    f"reading the page's element boxes failed: {evaluate['exceptionDetails']}"
                )
            facts = _page_facts(evaluate)
            document_origin = full_page or expand_selector is not None
            screenshot: dict[str, object] = {"format": "png"}
            if document_origin:
                screenshot = {
                    "format": "png",
                    "captureBeyondViewport": True,
                    "clip": {
                        "x": 0,
                        "y": 0,
                        "width": int(facts.get("docWidth", width)),
                        "height": int(facts.get("docHeight", height)),
                        "scale": 1,
                    },
                }
            shot = session.call("Page.captureScreenshot", screenshot, session=session_id)
        try:
            png = base64.b64decode(shot.get("data", ""))
        except (ValueError, TypeError) as exc:
            raise CaptureEnvironmentError(
                f"Chrome returned a screenshot that is not decodable: {exc}"
            ) from exc
        image = _png_size(png)
        if image[0] * image[1] > MAX_PIXELS:
            raise CaptureError(f"the captured image exceeds the {MAX_PIXELS} pixel admission limit")
        targets = _resolve_targets(
            facts, named, auto_targets, _ratio(facts, scale), image, document_origin
        )
        # The screenshot becomes the project exactly as create treats an
        # image file: same admission, same files, same recipe, same stdout.
        # Its targets travel as a --targets file, so the same validation
        # against the exact image runs once, inside create.
        targets_handle, targets_path = tempfile.mkstemp(prefix="framecraft-targets-")
        image_handle, image_path = tempfile.mkstemp(prefix="framecraft-shot-", suffix=".png")
        try:
            with os.fdopen(image_handle, "wb") as stream:
                stream.write(png)
            with os.fdopen(targets_handle, "w", encoding="utf-8") as stream:
                stream.write(json.dumps({"version": 1, "targets": targets}) + "\n")
            written = create_project(
                Path(image_path),
                project_dir,
                brief,
                style=style,
                targets_file=Path(targets_path) if targets else None,
            )
        finally:
            for path in (Path(targets_path), Path(image_path)):
                try:
                    path.unlink()
                except OSError:
                    pass
        # From here the project directory exists and this command owns it,
        # so any later failure removes it whole rather than leaving a
        # project without its capture facts.
        try:
            record: dict[str, object] = {
                "version": 1,
                "url": url,
                "viewport": [width, height],
                "scale": scale,
                "full_page": document_origin,
            }
            if expand_record is not None:
                record["expand"] = expand_record
            if kept is not None:
                record["profile"] = "kept"
            record["chrome_version"] = product
            record["document_size"] = [
                int(facts.get("docWidth", width)),
                int(facts.get("docHeight", height)),
            ]
            record["captured_at"] = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
            try:
                with new_files(project_dir / CAPTURE_FILENAME) as (record_stream,):
                    record_stream.write((json.dumps(record, indent=2) + "\n").encode("utf-8"))
            except OSError as exc:
                raise ProjectError(f"cannot write capture.json: {exc}") from exc
            return written
        except BaseException:
            shutil.rmtree(project_dir, ignore_errors=True)
            raise
    except CdpError as exc:
        raise CaptureEnvironmentError(str(exc)) from exc


__all__ = [
    "CaptureEnvironmentError",
    "CaptureError",
    "capture_project",
    "discover_chrome",
]
