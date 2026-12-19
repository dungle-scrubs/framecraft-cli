"""The local preview editor: one project, one loopback page, one token.

``framecraft edit`` serves a project's real render and lets a person drag
the things that have positions, writing only those numbers back to
``recipe.json``. It is a positioning aid, not an image editor: it creates
no layers and changes no styling.

The server binds 127.0.0.1 only - the operating system picks the port
when ``--port`` is 0 - prints one JSON line with the token-gated URL once
it is listening, and runs until interrupted. Every request must carry the
session's random token: the page through its ``token`` query parameter,
the API through its ``X-Framecraft-Token`` header, and a request whose
``Host`` header is not the loopback host is refused. The recipe is re-read
on every state request, so edits made by an agent or a text editor appear
on the page's next poll, and every write lands through the same
sibling-temporary replacement render uses.

Only the standard library serves here: ``http.server`` for the loopback
socket and ``importlib.resources`` for the one packaged page. The page is
a single self-contained HTML file with inline CSS and JavaScript, and it
makes no request to anything but this server.
"""

from __future__ import annotations

import hashlib
import html
import io
import json
import secrets
import signal
import threading
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib import resources
from pathlib import Path
from urllib.parse import parse_qs

from ..badges import badge_extent
from ..callouts import CalloutError, ResolvedCallout, resolve_callouts
from ..files import replaced_files
from ..inspection import _canvas_box, _pane_box, _source_bounds
from ..project import (
    RECIPE_FILENAME,
    SOURCE_FILENAME,
    LoadedRecipe,
    ProjectError,
    load_recipe,
    recipe_bytes,
)
from ..render import RenderError, paint_composition, pre_arrow_canvas
from ..schema import (
    LinkedArrow,
    Recipe,
    RecipeError,
    RectShape,
    decode_recipe_bytes,
    output_size,
    padding_sides,
    parse_recipe_value,
)
from ..styles import StyleError, expand_recipe
from ..targets import TargetError, expand_targets
from ..texts import note_extent
from .moves import MoveError, move_item

_PAGE_ASSET = "assets/editor/index.html"
_PROJECT_PLACEHOLDER = "__FRAMECRAFT_PROJECT__"
_TOKEN_HEADER = "X-Framecraft-Token"
_MAX_BODY_BYTES = 4096
_MAX_UNDO = 100

_FIXED_BY_REFERENCE = "its position is a target reference"
_FIXED_BY_LINK = "the arrow is linked and follows its note group"

# Every failure a recipe load or a move validation can raise; the state
# endpoint turns each into its error field and the endpoints map them to
# their documented codes.
_RECIPE_FAILURES = (
    RecipeError,
    StyleError,
    TargetError,
    ProjectError,
    RenderError,
    CalloutError,
)


class EditorError(RuntimeError):
    """An editor run failed for a user-visible reason (exit 2)."""


def _box_dict(box: tuple[int, int, int, int]) -> dict[str, int]:
    return {"x": box[0], "y": box[1], "width": box[2], "height": box[3]}


def _shorten(text: str, limit: int = 40) -> str:
    """The first line of a note, cut with plain dots for a hover label."""
    line = text.split("\n", 1)[0]
    if len(line) > limit:
        return line[: limit - 3] + "..."
    return line


def _entry_at(value: object, layer: str, index: int) -> object:
    """One authored array entry, or None when the recipe lacks it."""
    entries = value.get(layer) if isinstance(value, dict) else None
    if isinstance(entries, list) and 0 <= index < len(entries):
        return entries[index]
    return None


def _is_reference(position: object) -> bool:
    """Whether an authored position object is a target reference."""
    return isinstance(position, dict) and "target" in position


def _movability(position: object) -> tuple[bool, str | None]:
    """A positioned item is fixed exactly when its recipe position is a reference."""
    if _is_reference(position):
        return False, _FIXED_BY_REFERENCE
    return True, None


def _item(
    item_id: str,
    kind: str,
    label: str,
    box: tuple[int, int, int, int],
    movable: bool,
    reason: str | None,
) -> dict[str, object]:
    result: dict[str, object] = {
        "id": item_id,
        "kind": kind,
        "label": label,
        "bounds": _box_dict(box),
        "movable": movable,
    }
    if reason is not None:
        result["reason"] = reason
    return result


def _point_item(
    item_id: str, label: str, point, movable: bool, reason: str | None
) -> dict[str, object]:
    """A one-source-pixel outline around an authored or resolved point."""
    return _item(item_id, "arrow-point", label, (point.x, point.y, 1, 1), movable, reason)


def editor_items(
    recipe: Recipe, callouts: dict[int, ResolvedCallout], authored: object
) -> list[dict[str, object]]:
    """Every positioned thing, in source pixels, fixed ones named with a reason.

    Bounds come from the same layout the painters and ``measure`` use:
    ``note_extent`` and ``badge_extent`` rounded outward, an image
    overlay's exact painted rectangle, and each remaining kind's authored
    or resolved geometry.
    """
    sides = padding_sides(recipe.padding)
    items: list[dict[str, object]] = []
    for index, note in enumerate(recipe.texts or ()):
        box = _source_bounds(note_extent(note, recipe.crop, sides), recipe)
        entry = _entry_at(authored, "texts", index)
        movable, reason = _movability(entry.get("at") if isinstance(entry, dict) else None)
        items.append(_item(f"texts[{index}]", "text", _shorten(note.text), box, movable, reason))
    for index, badge in enumerate(recipe.badges or ()):
        box = _source_bounds(badge_extent(badge, recipe.crop, sides), recipe)
        entry = _entry_at(authored, "badges", index)
        movable, reason = _movability(entry.get("at") if isinstance(entry, dict) else None)
        items.append(_item(f"badges[{index}]", "badge", badge.text, box, movable, reason))
    for index, overlay in enumerate(recipe.images or ()):
        box = (overlay.at.x, overlay.at.y, *overlay.painted_size)
        items.append(_item(f"images[{index}]", "image", overlay.file, box, True, None))
    for index, shape in enumerate(recipe.shapes or ()):
        if not hasattr(shape, "x"):
            # A line's endpoints are points, not a movable rectangle.
            continue
        entry = _entry_at(authored, "shapes", index)
        movable, reason = _movability(entry)
        items.append(
            _item(
                f"shapes[{index}]",
                "shape",
                "rect" if isinstance(shape, RectShape) else "ellipse",
                (shape.x, shape.y, shape.width, shape.height),
                movable,
                reason,
            )
        )
    for index, arrow in enumerate(recipe.arrows or ()):
        if isinstance(arrow, LinkedArrow):
            resolved = callouts[index].arrow
            items.append(
                _point_item(f"arrows[{index}].tail", "tail", resolved.tail, False, _FIXED_BY_LINK)
            )
            items.append(
                _point_item(f"arrows[{index}].tip", "tip", resolved.tip, False, _FIXED_BY_LINK)
            )
            continue
        entry = _entry_at(authored, "arrows", index)
        for point_name in ("tail", "tip"):
            movable, reason = _movability(
                entry.get(point_name) if isinstance(entry, dict) else None
            )
            items.append(
                _point_item(
                    f"arrows[{index}].{point_name}",
                    point_name,
                    getattr(arrow, point_name),
                    movable,
                    reason,
                )
            )
    spotlight = authored.get("spotlight") if isinstance(authored, dict) else None
    region_entries = spotlight.get("regions") if isinstance(spotlight, dict) else None
    regions = recipe.spotlight.regions if recipe.spotlight is not None else ()
    for index, region in enumerate(regions):
        entry = (
            region_entries[index]
            if isinstance(region_entries, list) and 0 <= index < len(region_entries)
            else None
        )
        movable, reason = _movability(entry)
        items.append(
            _item(
                f"spotlight.regions[{index}]",
                "spotlight-region",
                "focus region",
                (region.x, region.y, region.width, region.height),
                movable,
                reason,
            )
        )
    for index, redaction in enumerate(recipe.redactions or ()):
        entry = _entry_at(authored, "redactions", index)
        movable, reason = _movability(entry)
        items.append(
            _item(
                f"redactions[{index}]",
                "redaction",
                "redaction",
                (redaction.x, redaction.y, redaction.width, redaction.height),
                movable,
                reason,
            )
        )
    return items


def _verified_recipe(
    project_dir: Path, data: bytes
) -> tuple[LoadedRecipe, dict[int, ResolvedCallout], object]:
    """Validate recipe bytes exactly as validate does: parse, resolve, verify.

    This is the same sequence ``inspection`` runs for one loaded project:
    the strict decode, the pure target and style expansions, the parser,
    the linked-arrow resolution and the source verification through the
    composite. The decoded authored object comes back too, because the
    editor reads movability from the positions as they were written.
    """
    authored = decode_recipe_bytes(data)
    expanded = expand_recipe(expand_targets(authored), project_dir)
    recipe = parse_recipe_value(expanded.value, project_dir)
    loaded = LoadedRecipe(
        recipe=recipe,
        sha256=hashlib.sha256(data).hexdigest(),
        expanded=expanded.value if isinstance(expanded.value, dict) else {},
        style=expanded.style,
    )
    callouts = resolve_callouts(recipe)
    with pre_arrow_canvas(project_dir / SOURCE_FILENAME, recipe):
        pass
    return loaded, callouts, authored


def _error_state(message: str) -> dict[str, object]:
    return {
        "recipe_sha256": None,
        "native_size": None,
        "canvas": None,
        "pane": None,
        "items": [],
        "error": message,
    }


def editor_state(project_dir: Path) -> dict[str, object]:
    """The page's whole view of the project, re-read from disk every call."""
    try:
        data = (project_dir / RECIPE_FILENAME).read_bytes()
        loaded, callouts, authored = _verified_recipe(project_dir, data)
    except (OSError, *_RECIPE_FAILURES) as exc:
        return _error_state(str(exc))
    recipe = loaded.recipe
    native = output_size(recipe.crop, recipe.padding)
    return {
        "recipe_sha256": loaded.sha256,
        "native_size": [native[0], native[1]],
        "canvas": _box_dict(_canvas_box(recipe)),
        "pane": _box_dict(_pane_box(recipe)),
        "items": editor_items(recipe, callouts, authored),
        "error": None,
    }


def editor_render(project_dir: Path) -> bytes:
    """The composition as PNG bytes at native size, before export scaling."""
    loaded = load_recipe(project_dir)
    callouts = resolve_callouts(loaded.recipe)
    with paint_composition(project_dir, loaded.recipe, callouts) as image:
        buffer = io.BytesIO()
        image.save(buffer, format="PNG")
        return buffer.getvalue()


def editor_page(project_dir: Path) -> str:
    """The one packaged page, with the project's name filled in."""
    data = (resources.files("framecraft") / _PAGE_ASSET).read_bytes()
    return data.decode("utf-8").replace(_PROJECT_PLACEHOLDER, html.escape(project_dir.name))


class _EditorHandler(BaseHTTPRequestHandler):
    """One loopback connection; the class attributes are set once per server."""

    project_dir: Path
    token: str
    undo_stack: list[tuple[bytes, str]]
    undo_lock: threading.Lock

    server_version = "framecraft-editor"
    protocol_version = "HTTP/1.1"

    def do_GET(self) -> None:
        try:
            self._route_get()
        except Exception as exc:
            self._answer_json(500, {"error": str(exc)})

    def do_POST(self) -> None:
        try:
            self._route_post()
        except Exception as exc:
            self._answer_json(500, {"error": str(exc)})

    def _route_get(self) -> None:
        path, _, query = self.path.partition("?")
        if not self._host_allowed():
            self._answer_json(403, {"error": "forbidden Host header"})
            return
        if path == "/":
            self._serve_page(query)
            return
        if not self._token_ok():
            self._answer_json(403, {"error": "missing or wrong token"})
            return
        if path == "/api/state":
            self._answer_json(200, editor_state(self.project_dir))
            return
        if path == "/api/render.png":
            self._serve_render()
            return
        self._answer_json(404, {"error": f"not found: {path}"})

    def _route_post(self) -> None:
        path = self.path.partition("?")[0]
        if not self._host_allowed():
            self._answer_json(403, {"error": "forbidden Host header"})
            return
        if not self._token_ok():
            self._answer_json(403, {"error": "missing or wrong token"})
            return
        if path == "/api/move":
            self._move()
            return
        if path == "/api/undo":
            self._undo()
            return
        self._answer_json(404, {"error": f"not found: {path}"})

    def _serve_page(self, query: str) -> None:
        values = parse_qs(query).get("token", [])
        if len(values) != 1 or not self._token_matches(values[0]):
            self._answer_json(403, {"error": "missing or wrong token"})
            return
        body = editor_page(self.project_dir).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _serve_render(self) -> None:
        try:
            png = editor_render(self.project_dir)
        except _RECIPE_FAILURES as exc:
            self._answer_json(409, {"error": str(exc)})
            return
        self.send_response(200)
        self.send_header("Content-Type", "image/png")
        self.send_header("Content-Length", str(len(png)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(png)

    def _move(self) -> None:
        request = self._read_json()
        if request is None:
            return
        if not isinstance(request, dict):
            self._answer_json(400, {"error": "the move body must be a JSON object"})
            return
        sha = request.get("recipe_sha256")
        item_id = request.get("id")
        dx = request.get("dx")
        dy = request.get("dy")
        if not isinstance(sha, str) or not isinstance(item_id, str):
            self._answer_json(400, {"error": "recipe_sha256 and id must be strings"})
            return
        if type(dx) is not int or type(dy) is not int:
            self._answer_json(400, {"error": "dx and dy must be integers in source pixels"})
            return
        recipe_path = self.project_dir / RECIPE_FILENAME
        with self.undo_lock:
            try:
                data = recipe_path.read_bytes()
            except OSError as exc:
                self._answer_json(422, {"error": f"cannot read recipe.json: {exc}"})
                return
            if hashlib.sha256(data).hexdigest() != sha:
                self._answer_json(
                    409, {"error": "stale recipe_sha256: recipe.json changed since it was read"}
                )
                return
            try:
                moved = move_item(decode_recipe_bytes(data), item_id, dx, dy)
                result = recipe_bytes(moved)
                _verified_recipe(self.project_dir, result)
            except (MoveError, *_RECIPE_FAILURES) as exc:
                self._answer_json(422, {"error": str(exc)})
                return
            try:
                with replaced_files(recipe_path) as (stream,):
                    stream.write(result)
            except OSError as exc:
                self._answer_json(500, {"error": f"cannot write recipe.json: {exc}"})
                return
            self.undo_stack.append((data, hashlib.sha256(result).hexdigest()))
            if len(self.undo_stack) > _MAX_UNDO:
                del self.undo_stack[0]
        self._answer_json(200, editor_state(self.project_dir))

    def _undo(self) -> None:
        self._drain_body()
        recipe_path = self.project_dir / RECIPE_FILENAME
        with self.undo_lock:
            if not self.undo_stack:
                self._answer_json(404, {"error": "nothing to undo"})
                return
            before, expected = self.undo_stack[-1]
            try:
                current = recipe_path.read_bytes()
            except OSError as exc:
                self._answer_json(409, {"error": f"cannot read recipe.json: {exc}"})
                return
            if hashlib.sha256(current).hexdigest() != expected:
                self._answer_json(
                    409, {"error": "recipe.json changed outside the editor; undo refused"}
                )
                return
            try:
                with replaced_files(recipe_path) as (stream,):
                    stream.write(before)
            except OSError as exc:
                self._answer_json(500, {"error": f"cannot write recipe.json: {exc}"})
                return
            self.undo_stack.pop()
        self._answer_json(200, editor_state(self.project_dir))

    def _host_allowed(self) -> bool:
        host = self.headers.get("Host", "")
        port = self.server.server_address[1]
        return host in (f"127.0.0.1:{port}", f"localhost:{port}")

    def _token_ok(self) -> bool:
        return self._token_matches(self.headers.get(_TOKEN_HEADER, ""))

    def _token_matches(self, value: str) -> bool:
        if not value:
            return False
        try:
            return secrets.compare_digest(value, self.token)
        except TypeError:
            return False

    def _content_length(self) -> int | None:
        value = self.headers.get("Content-Length")
        if value is None:
            return None
        try:
            length = int(value)
        except ValueError:
            return None
        return length if 0 <= length <= _MAX_BODY_BYTES else None

    def _read_json(self) -> object | None:
        length = self._content_length()
        if length is None:
            self._answer_json(400, {"error": "send a bounded JSON body with Content-Length"})
            return None
        raw = self.rfile.read(length)
        try:
            return json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            self._answer_json(400, {"error": "the request body is not valid JSON"})
            return None

    def _drain_body(self) -> None:
        length = self._content_length()
        if length is None:
            self.close_connection = True
            return
        while length > 0:
            chunk = self.rfile.read(min(length, 4096))
            if not chunk:
                self.close_connection = True
                return
            length -= len(chunk)

    def _answer_json(self, status: int, value: dict[str, object]) -> None:
        body = (json.dumps(value) + "\n").encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format: str, *args: object) -> None:
        return None


def run_editor(project_dir: Path, port: int = 0, open_browser: bool = True) -> int:
    """Serve the editor until interrupted; Ctrl-C exits 0."""
    if not project_dir.is_dir():
        raise EditorError(f"not a project directory: {project_dir}")
    if not 0 <= port <= 65535:
        raise EditorError("--port must be an integer from 0 through 65535")
    token = secrets.token_hex(16)
    _EditorHandler.project_dir = project_dir
    _EditorHandler.token = token
    _EditorHandler.undo_stack = []
    _EditorHandler.undo_lock = threading.Lock()
    try:
        server = ThreadingHTTPServer(("127.0.0.1", port), _EditorHandler)
    except OSError as exc:
        raise EditorError(f"cannot bind 127.0.0.1:{port}: {exc}") from exc
    with server:
        url = f"http://127.0.0.1:{server.server_address[1]}/?token={token}"
        print(json.dumps({"url": url, "project": str(project_dir)}), flush=True)
        if open_browser:
            webbrowser.open(url)
        # A shell that starts this command in the background leaves SIGINT
        # ignored, and SIGTERM would otherwise end the process with a
        # failure status. Both stop the server the same way Ctrl-C does.
        previous = {
            number: signal.signal(number, _interrupt) for number in (signal.SIGINT, signal.SIGTERM)
        }
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            for number, handler in previous.items():
                signal.signal(number, handler)
    return 0


def _interrupt(signum: int, frame: object) -> None:
    raise KeyboardInterrupt


__all__ = [
    "EditorError",
    "editor_items",
    "editor_page",
    "editor_render",
    "editor_state",
    "run_editor",
]
