"""CLI subprocess tests for the local preview editor (framecraft edit).

The editor is driven through its real seam: the command runs as a
subprocess on an operating-system chosen port with --no-open, and every
check speaks the token-gated HTTP API the page itself speaks. The state
contract is cross-checked against the real `measure` command, so the
page's bounds can never drift from the facts an agent reads. One
real-Chrome test loads the actual page and proves nothing on it moves
while a move re-renders or an invalid message appears; it is skipped when
no Chrome is discoverable. The pure authored-JSON position edit is unit
tested for every item kind.
"""

from __future__ import annotations

import copy
import hashlib
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.error
import urllib.request
from io import BytesIO
from pathlib import Path

from PIL import Image

from framecraft.editor.moves import MoveError, move_item
from tests.test_cli_subprocess import REPO

STARTUP_URL = re.compile(r"http://127\.0\.0\.1:(\d+)/\?token=([0-9a-f]{32})")

# The editor page's own identifiers, used by the layout test.
RECTS_EXPRESSION = """
(() => {
  const rect = (el) => { const r = el.getBoundingClientRect();
    return {x: r.left, y: r.top, width: r.width, height: r.height}; };
  return JSON.stringify({
    bar: rect(document.getElementById("bar")),
    undo: rect(document.getElementById("undo")),
    image: rect(document.getElementById("render")),
  });
})()
"""

SRC_EXPRESSION = "JSON.stringify(document.getElementById('render').src)"
STATUS_EXPRESSION = "JSON.stringify(document.getElementById('status').textContent)"

ITEM_CENTER_EXPRESSION = """
(() => {
  const el = Array.from(document.querySelectorAll(".item"))
    .find((node) => node.dataset.id === "texts[0]");
  if (!el) { return JSON.stringify(null); }
  const r = el.getBoundingClientRect();
  return JSON.stringify({x: r.left + r.width / 2, y: r.top + r.height / 2});
})()
"""


def _fixture_source_bytes() -> bytes:
    """A small, non-uniform 300x200 source PNG."""
    image = Image.new("RGB", (300, 200), (244, 241, 234))
    for y in range(60, 100):
        for x in range(150, 210):
            image.putpixel((x, y), (214, 222, 230))
    for y in range(0, 30):
        for x in range(0, 120):
            image.putpixel((x, y), (235, 226, 214))
    buffer = BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


def write_fixture_project(project: Path) -> Path:
    """One project holding one of every draggable kind, plus the two fixed ones.

    The target-referenced badge (``badges[1]``) and the linked arrow
    (``arrows[1]``) are the fixed items every state assertion names; the
    canvas runs from (-64, -24) with the crop at the origin, so a note at
    x -50 can move a little in every direction before leaving it.
    """
    source_bytes = _fixture_source_bytes()
    project.mkdir()
    (project / "assets").mkdir()
    (project / "source").write_bytes(source_bytes)
    Image.new("RGB", (8, 8), (0, 120, 215)).save(project / "assets" / "logo.png", "PNG")
    recipe = {
        "version": 1,
        "source": {
            "sha256": hashlib.sha256(source_bytes).hexdigest(),
            "width": 300,
            "height": 200,
            "format": "PNG",
        },
        "brief": "Editor fixture: one of every draggable kind.",
        "crop": {"x": 0, "y": 0, "width": 300, "height": 200},
        "padding": {"top": 24, "right": 24, "bottom": 24, "left": 64},
        "background": "#F4F1EA",
        "style": "studio",
        "targets": {"ctrl": {"x": 150, "y": 60, "width": 60, "height": 40, "label": "the control"}},
        "spotlight": {"opacity": 0.25, "regions": [{"x": 150, "y": 60, "width": 60, "height": 40}]},
        "redactions": [
            {"x": 4, "y": 4, "width": 40, "height": 16, "mode": "fill", "color": "#1E1A16"}
        ],
        "shapes": [
            {
                "type": "rect",
                "x": 150,
                "y": 60,
                "width": 60,
                "height": 40,
                "stroke": {"color": "#E4572E", "width": 3},
            }
        ],
        "images": [{"file": "logo.png", "at": {"x": -48, "y": 176}, "width": 24}],
        "badges": [
            {
                "text": "1",
                "at": {"x": -32, "y": 120},
                "diameter": 28,
                "color": "#E4572E",
                "text_color": "#FFFFFF",
                "font": "sans",
                "weight": 700,
            },
            {
                "text": "2",
                "at": {"target": "ctrl", "anchor": "top-right"},
                "diameter": 28,
                "color": "#0A84FF",
                "text_color": "#FFFFFF",
                "font": "sans",
                "weight": 700,
            },
        ],
        "texts": [
            {
                "text": "Margin note",
                "at": {"x": -50, "y": 24},
                "preset": "subhead",
                "font": "sans",
                "size": 18,
                "weight": 600,
                "color": "#111827",
            }
        ],
        "arrows": [
            {"tail": {"x": 170, "y": 36}, "tip": {"x": 176, "y": 66}},
            {
                "note": {"texts": [0]},
                "target": {"x": 150, "y": 60, "width": 60, "height": 40},
                "gap": 8,
                "style": {
                    "template": "tapered-v1",
                    "color": "#E4572E",
                    "shaft_width": 6,
                    "head_size": 16,
                    "bend": 0,
                    "rounding": 2,
                    "border_width": 0,
                    "glow_sigma": 0,
                },
            },
        ],
    }
    (project / "recipe.json").write_text(json.dumps(recipe, indent=2) + "\n")
    return project


class EditorServer:
    """One real `framecraft edit` subprocess on an OS-chosen port."""

    def __init__(self, project: Path) -> None:
        self.process = subprocess.Popen(
            [sys.executable, "-m", "framecraft", "edit", str(project), "--port", "0", "--no-open"],
            cwd=str(REPO),
            env={**os.environ, "PYTHONPATH": str(REPO)},
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        self.stderr_text = ""
        line = self.process.stdout.readline()
        try:
            announce = json.loads(line)
            self.url = announce["url"]
            self.project_path = Path(announce["project"])
        except (ValueError, KeyError) as exc:
            self.kill()
            raise AssertionError(
                f"editor did not print its URL line: {line!r}: {self.stderr_text}"
            ) from exc
        match = STARTUP_URL.fullmatch(self.url)
        if match is None:
            self.kill()
            raise AssertionError(f"unexpected editor URL: {self.url!r}")
        self.port = int(match.group(1))
        self.token = match.group(2)

    def request(
        self,
        path: str,
        method: str = "GET",
        token: bool = True,
        host: str | None = None,
        body: dict | None = None,
    ) -> tuple[int, bytes]:
        headers = {}
        if token:
            headers["X-Framecraft-Token"] = self.token
        if host is not None:
            headers["Host"] = host
        data = json.dumps(body).encode("utf-8") if body is not None else None
        request = urllib.request.Request(
            f"http://127.0.0.1:{self.port}{path}", data=data, headers=headers, method=method
        )
        try:
            with urllib.request.urlopen(request, timeout=15) as response:
                return response.status, response.read()
        except urllib.error.HTTPError as exc:
            body = exc.read()
            exc.close()
            return exc.code, body

    def state(self) -> dict:
        status, raw = self.request("/api/state")
        assert status == 200, raw
        return json.loads(raw)

    def move(self, sha: str, item_id: str, dx: int, dy: int) -> tuple[int, dict]:
        status, raw = self.request(
            "/api/move",
            method="POST",
            body={"recipe_sha256": sha, "id": item_id, "dx": dx, "dy": dy},
        )
        return status, json.loads(raw)

    def _close_pipes(self) -> None:
        """Capture any stderr text, then close both pipes."""
        if self.process.stdout.closed:
            return
        self.stderr_text = self.process.stderr.read()
        self.process.stdout.close()
        self.process.stderr.close()

    def kill(self) -> None:
        if self.process.poll() is None:
            self.process.kill()
        self.process.wait(timeout=10)
        self._close_pipes()

    def stop(self, signum: int = signal.SIGINT) -> int:
        """Interrupt the server the way Ctrl-C does and return its exit code."""
        if self.process.poll() is None:
            self.process.send_signal(signum)
        code = self.process.wait(timeout=10)
        self._close_pipes()
        return code


class EditorFixture(unittest.TestCase):
    def setUp(self) -> None:
        temp = tempfile.TemporaryDirectory(prefix="framecraft-editor-")
        self.addCleanup(temp.cleanup)
        self.tmp = Path(temp.name)
        self.project = write_fixture_project(self.tmp / "proj")
        self.recipe_path = self.project / "recipe.json"
        self.server = EditorServer(self.project)
        self.addCleanup(self.server.kill)

    def measure(self) -> dict:
        completed = subprocess.run(
            [sys.executable, "-m", "framecraft", "measure", str(self.project)],
            cwd=str(REPO),
            env={**os.environ, "PYTHONPATH": str(REPO)},
            capture_output=True,
            text=True,
            timeout=60,
        )
        self.assertEqual(completed.returncode, 0, msg=completed.stderr)
        return json.loads(completed.stdout)

    def items_by_id(self, state: dict) -> dict[str, dict]:
        return {item["id"]: item for item in state["items"]}


class TestEditorStartupAndAccess(EditorFixture):
    def test_sigterm_exits_zero(self) -> None:
        # A caller that started the server in the background stops it with
        # a terminate signal; that is a normal stop, not a failure.
        self.assertEqual(self.server.stop(signal.SIGTERM), 0)

    def test_start_prints_url_and_sigint_exits_zero(self) -> None:
        self.assertEqual(self.server.project_path, self.project)
        self.assertEqual(self.server.stop(), 0)
        self.assertEqual(self.server.stderr_text, "")

    def test_page_and_api_need_the_token(self) -> None:
        status, _ = self.server.request("/api/state", token=False)
        self.assertEqual(status, 403)
        wrong = urllib.request.Request(
            f"http://127.0.0.1:{self.server.port}/api/state",
            headers={"X-Framecraft-Token": "0" * 32},
        )
        with self.assertRaises(urllib.error.HTTPError) as caught:
            urllib.request.urlopen(wrong, timeout=15)
        self.assertEqual(caught.exception.code, 403)
        page = urllib.request.Request(self.server.url)
        with urllib.request.urlopen(page, timeout=15) as response:
            self.assertEqual(response.status, 200)
            body = response.read().decode("utf-8")
        self.assertIn("<!doctype html>", body)
        self.assertIn("proj", body)
        self.assertNotIn("__FRAMECRAFT_PROJECT__", body)
        for suffix in ("", "=wrong"):
            with self.subTest(page_query=suffix):
                status, _ = self.server.request(f"/?token{suffix}", token=False)
                self.assertEqual(status, 403)

    def test_wrong_host_is_refused(self) -> None:
        status, _ = self.server.request("/api/state", host="evil.example")
        self.assertEqual(status, 403)
        status, _ = self.server.request("/api/state", host=f"localhost:{self.server.port}")
        self.assertEqual(status, 200)


class TestEditorState(EditorFixture):
    def test_state_lists_every_item_with_bounds_and_fixed_reasons(self) -> None:
        state = self.server.state()
        self.assertIsNone(state["error"])
        self.assertEqual(
            state["recipe_sha256"], hashlib.sha256(self.recipe_path.read_bytes()).hexdigest()
        )
        self.assertEqual(state["native_size"], [388, 248])
        self.assertEqual(state["canvas"], {"x": -64, "y": -24, "width": 388, "height": 248})
        self.assertEqual(state["pane"], {"x": 0, "y": 0, "width": 300, "height": 200})
        by_id = self.items_by_id(state)
        self.assertEqual(
            set(by_id),
            {
                "texts[0]",
                "badges[0]",
                "badges[1]",
                "images[0]",
                "shapes[0]",
                "arrows[0].tail",
                "arrows[0].tip",
                "arrows[1].tail",
                "arrows[1].tip",
                "spotlight.regions[0]",
                "redactions[0]",
            },
        )
        # Text, badge and image bounds are the same facts measure prints.
        measure = self.measure()
        for name, index in (("texts", 0), ("badges", 0), ("badges", 1), ("images", 0)):
            with self.subTest(item=f"{name}[{index}]"):
                self.assertEqual(
                    by_id[f"{name}[{index}]"]["bounds"], measure[name][index]["bounds"]
                )
        # Geometry the recipe authored directly.
        self.assertEqual(
            by_id["shapes[0]"]["bounds"], {"x": 150, "y": 60, "width": 60, "height": 40}
        )
        self.assertEqual(
            by_id["spotlight.regions[0]"]["bounds"],
            {"x": 150, "y": 60, "width": 60, "height": 40},
        )
        self.assertEqual(
            by_id["redactions[0]"]["bounds"], {"x": 4, "y": 4, "width": 40, "height": 16}
        )
        self.assertEqual(
            by_id["arrows[0].tail"]["bounds"], {"x": 170, "y": 36, "width": 1, "height": 1}
        )
        self.assertEqual(
            by_id["arrows[0].tip"]["bounds"], {"x": 176, "y": 66, "width": 1, "height": 1}
        )
        # The movable ones.
        for item_id in (
            "texts[0]",
            "badges[0]",
            "images[0]",
            "shapes[0]",
            "arrows[0].tail",
            "arrows[0].tip",
            "spotlight.regions[0]",
            "redactions[0]",
        ):
            with self.subTest(item=item_id):
                self.assertTrue(by_id[item_id]["movable"])
                self.assertNotIn("reason", by_id[item_id])
        # The fixed ones, each with its reason.
        self.assertFalse(by_id["badges[1]"]["movable"])
        self.assertIn("target", by_id["badges[1]"]["reason"])
        for point in ("tail", "tip"):
            item = by_id[f"arrows[1].{point}"]
            self.assertFalse(item["movable"])
            self.assertIn("linked", item["reason"])
            self.assertEqual(item["bounds"]["width"], 1)
            self.assertEqual(item["bounds"]["height"], 1)
        # A linked arrow's endpoints are the resolved ones the report carries.
        self.assertGreaterEqual(by_id["arrows[1].tail"]["bounds"]["x"], -64)
        self.assertLess(by_id["arrows[1].tip"]["bounds"]["x"], 150)

    def test_render_png_matches_native_size(self) -> None:
        state = self.server.state()
        status, raw = self.server.request(f"/api/render.png?v={state['recipe_sha256']}")
        self.assertEqual(status, 200)
        self.assertTrue(raw.startswith(b"\x89PNG\r\n\x1a\n"))
        with Image.open(BytesIO(raw)) as image:
            self.assertEqual(image.size, (388, 248))


class TestEditorMove(EditorFixture):
    def test_move_and_undo_preserve_dense_target_recipe(self) -> None:
        recipe = json.loads(self.recipe_path.read_bytes())
        recipe["targets"].update(
            {
                f"text-{i}": {"x": 10, "y": 10, "width": 3, "height": 1, "label": f"ตัวอย่าง{i}"}
                for i in range(490)
            }
        )
        original = json.dumps(recipe, ensure_ascii=False, separators=(",", ":")).encode()
        self.recipe_path.write_bytes(original)
        status, state = self.server.move(hashlib.sha256(original).hexdigest(), "texts[0]", 5, 3)
        self.assertEqual(status, 200, msg=state.get("error"))
        recipe["texts"][0]["at"]["x"] += 5
        recipe["texts"][0]["at"]["y"] += 3
        self.assertEqual(json.loads(self.recipe_path.read_bytes()), recipe)
        status, _ = self.server.request("/api/undo", method="POST", body={})
        self.assertEqual(status, 200)
        self.assertEqual(self.recipe_path.read_bytes(), original)

    def test_move_changes_exactly_the_two_numbers(self) -> None:
        before = json.loads(self.recipe_path.read_text())
        before_bytes = self.recipe_path.read_bytes()
        sha = hashlib.sha256(before_bytes).hexdigest()
        status, old_png = self.server.request(f"/api/render.png?v={sha}")
        self.assertEqual(status, 200)
        status, new_state = self.server.move(sha, "texts[0]", 5, 3)
        self.assertEqual(status, 200, msg=str(new_state))
        self.assertNotEqual(new_state["recipe_sha256"], sha)
        self.assertIsNone(new_state["error"])
        expected = copy.deepcopy(before)
        expected["texts"][0]["at"]["x"] += 5
        expected["texts"][0]["at"]["y"] += 3
        after = json.loads(self.recipe_path.read_text())
        self.assertEqual(after, expected)
        self.assertEqual(list(after.keys()), list(before.keys()))
        self.assertEqual(list(after["texts"][0].keys()), list(before["texts"][0].keys()))
        self.assertEqual(after["style"], "studio")
        self.assertEqual(after["targets"], before["targets"])
        self.assertEqual(after["texts"][0]["preset"], "subhead")
        status, new_png = self.server.request(f"/api/render.png?v={new_state['recipe_sha256']}")
        self.assertEqual(status, 200)
        self.assertNotEqual(old_png, new_png)

    def test_move_outside_the_canvas_returns_422_and_writes_nothing(self) -> None:
        before_bytes = self.recipe_path.read_bytes()
        sha = hashlib.sha256(before_bytes).hexdigest()
        status, body = self.server.move(sha, "texts[0]", -1000, 0)
        self.assertEqual(status, 422)
        self.assertIn("canvas", body["error"])
        self.assertEqual(self.recipe_path.read_bytes(), before_bytes)

    def test_stale_hash_returns_409(self) -> None:
        status, body = self.server.move("0" * 64, "texts[0]", 1, 0)
        self.assertEqual(status, 409)
        self.assertIn("stale", body["error"])

    def test_undo_restores_bytes_and_refuses_after_an_external_edit(self) -> None:
        original = self.recipe_path.read_bytes()
        sha = hashlib.sha256(original).hexdigest()
        status, _ = self.server.move(sha, "badges[0]", -6, 4)
        self.assertEqual(status, 200)
        moved = self.recipe_path.read_bytes()
        self.assertNotEqual(moved, original)
        status, body = self.server.request("/api/undo", method="POST", body={})
        self.assertEqual(status, 200, msg=str(body))
        self.assertEqual(self.recipe_path.read_bytes(), original)
        # The stack is empty now.
        status, body = self.server.request("/api/undo", method="POST", body={})
        self.assertEqual(status, 404)
        # A move, then an edit from outside the editor, blocks the undo.
        sha = hashlib.sha256(self.recipe_path.read_bytes()).hexdigest()
        status, _ = self.server.move(sha, "arrows[0].tail", 3, 0)
        self.assertEqual(status, 200)
        external = json.loads(self.recipe_path.read_text())
        external["background"] = "#FFFFFF"
        self.recipe_path.write_text(json.dumps(external, indent=2) + "\n")
        external_bytes = self.recipe_path.read_bytes()
        status, body = self.server.request("/api/undo", method="POST", body={})
        self.assertEqual(status, 409)
        self.assertEqual(self.recipe_path.read_bytes(), external_bytes)

    def test_invalid_recipe_reports_error_and_recovers(self) -> None:
        good = self.recipe_path.read_bytes()
        self.recipe_path.write_bytes(b"{ this is not json")
        state = self.server.state()
        self.assertIsNotNone(state["error"])
        self.assertEqual(state["items"], [])
        self.assertIsNone(state["recipe_sha256"])
        self.assertIsNone(state["native_size"])
        self.assertIsNone(state["canvas"])
        self.assertIsNone(state["pane"])
        status, raw = self.server.request("/api/render.png?v=stale")
        self.assertEqual(status, 409)
        self.assertIn("error", json.loads(raw))
        # The same server keeps running and recovers when the file is fixed.
        self.recipe_path.write_bytes(good)
        state = self.server.state()
        self.assertIsNone(state["error"])
        self.assertTrue(state["items"])
        status, raw = self.server.request(f"/api/render.png?v={state['recipe_sha256']}")
        self.assertEqual(status, 200)


def _real_chrome() -> str | None:
    try:
        from framecraft.capture import CaptureEnvironmentError, discover_chrome

        return discover_chrome(None)
    except CaptureEnvironmentError:
        return None


CHROME = _real_chrome()


@unittest.skipIf(CHROME is None, "no Chrome discovered for the real-browser tests")
class TestEditorPageLayout(unittest.TestCase):
    """The real page in a private headless Chrome: nothing moves.

    Records the bounding boxes of the top bar, the Undo button and the
    image before and after a move's re-render, and after an invalid move's
    message appears, and asserts each moved by at most one pixel.
    """

    def setUp(self) -> None:
        temp = tempfile.TemporaryDirectory(prefix="framecraft-editor-page-")
        self.addCleanup(temp.cleanup)
        self.tmp = Path(temp.name)
        self.project = write_fixture_project(self.tmp / "proj")
        self.recipe_path = self.project / "recipe.json"
        self.server = EditorServer(self.project)
        self.addCleanup(self.server.kill)
        # Fail fast with a clear message when the fixture recipe is invalid.
        self.assertIsNone(self.server.state()["error"])

    def _evaluate(self, session, session_id: str, expression: str):
        result = session.call(
            "Runtime.evaluate",
            {"expression": expression, "returnByValue": True},
            session=session_id,
        )
        details = result.get("exceptionDetails")
        self.assertIsNone(details, msg=str(details))
        return json.loads(result["result"]["value"])

    def _rects(self, session, session_id: str) -> dict:
        return self._evaluate(session, session_id, RECTS_EXPRESSION)

    def _wait_for_src_change(self, session, session_id: str, previous: str) -> str:
        deadline = time.monotonic() + 15.0
        while time.monotonic() < deadline:
            value = self._evaluate(session, session_id, SRC_EXPRESSION)
            if value != previous:
                return value
            time.sleep(0.2)
        self.fail("the page never swapped in a new render")

    def _assert_still(self, before: dict, after: dict) -> None:
        for name in ("bar", "undo", "image"):
            with self.subTest(element=name):
                for field in ("x", "y", "width", "height"):
                    self.assertLessEqual(
                        abs(before[name][field] - after[name][field]),
                        1.0,
                        msg=f"{name}.{field} moved: {before[name]} -> {after[name]}",
                    )

    def test_layout_holds_through_a_move_and_an_invalid_message(self) -> None:
        from framecraft.cdp import chrome_session

        profile = Path(tempfile.mkdtemp(prefix="framecraft-editor-chrome-"))
        self.addCleanup(shutil.rmtree, profile, ignore_errors=True)
        with chrome_session(CHROME, (1100, 850), 1, profile, 60) as session:
            target_id = session.call("Target.createTarget", {"url": "about:blank"})["targetId"]
            session_id = session.call(
                "Target.attachToTarget", {"targetId": target_id, "flatten": True}
            )["sessionId"]
            session.call("Page.enable", session=session_id)
            session.call("Page.navigate", {"url": self.server.url}, session=session_id)
            session.wait_event("Page.loadEventFired", session=session_id)
            first_src = self._wait_for_src_change(session, session_id, "")
            before = self._rects(session, session_id)

            sha = hashlib.sha256(self.recipe_path.read_bytes()).hexdigest()
            status, body = self.server.move(sha, "texts[0]", 4, 0)
            self.assertEqual(status, 200, msg=str(body))
            self._wait_for_src_change(session, session_id, first_src)
            after_move = self._rects(session, session_id)
            self._assert_still(before, after_move)

            center = self._evaluate(session, session_id, ITEM_CENTER_EXPRESSION)
            self.assertIsNotNone(center)
            for kind in ("mousePressed", "mouseReleased"):
                session.call(
                    "Input.dispatchMouseEvent",
                    {
                        "type": kind,
                        "x": center["x"],
                        "y": center["y"],
                        "button": "left",
                        "clickCount": 1,
                    },
                    session=session_id,
                )
            # texts[0].at.x is -46 after the move; two Shift nudges of 10
            # leave the canvas, so the move rejects and the message shows.
            for _ in range(2):
                for kind in ("keyDown", "keyUp"):
                    session.call(
                        "Input.dispatchKeyEvent",
                        {
                            "type": kind,
                            "key": "ArrowLeft",
                            "code": "ArrowLeft",
                            "windowsVirtualKeyCode": 37,
                            "nativeVirtualKeyCode": 37,
                            "modifiers": 8,
                        },
                        session=session_id,
                    )
            deadline = time.monotonic() + 10.0
            status_text = ""
            while time.monotonic() < deadline:
                status_text = self._evaluate(session, session_id, STATUS_EXPRESSION)
                if status_text.startswith("Invalid:"):
                    break
                time.sleep(0.2)
            self.assertTrue(status_text.startswith("Invalid:"), msg=status_text)
            after_invalid = self._rects(session, session_id)
            self._assert_still(before, after_invalid)


class TestMoveItem(unittest.TestCase):
    """The pure authored-JSON position edit, one case per item kind."""

    def setUp(self) -> None:
        self.recipe = {
            "version": 1,
            "texts": [{"text": "hi", "at": {"x": 10, "y": 20}, "size": 8}],
            "badges": [{"text": "1", "at": {"x": 1, "y": 2}, "diameter": 20}],
            "images": [{"file": "a.png", "at": {"x": 3, "y": 4}, "width": 10}],
            "shapes": [
                {"type": "rect", "x": 5, "y": 6, "width": 7, "height": 8},
                {"type": "ellipse", "x": 9, "y": 10, "width": 11, "height": 12},
                {"type": "line", "from": {"x": 0, "y": 0}, "to": {"x": 4, "y": 4}},
            ],
            "arrows": [
                {"tail": {"x": 100, "y": 101}, "tip": {"x": 110, "y": 111}},
                {
                    "note": {"texts": [0]},
                    "target": {"x": 1, "y": 1, "width": 2, "height": 2},
                    "gap": 0,
                },
            ],
            "spotlight": {
                "opacity": 0.5,
                "regions": [{"x": 40, "y": 41, "width": 42, "height": 43}],
            },
            "redactions": [
                {"x": 50, "y": 51, "width": 52, "height": 53, "mode": "fill", "color": "#000000"}
            ],
        }

    def _assert_move(self, item_id: str, dx: int, dy: int, path: tuple, x: int, y: int) -> None:
        original = copy.deepcopy(self.recipe)
        moved = move_item(self.recipe, item_id, dx, dy)
        # Pure: the input object is untouched, and exactly two numbers change.
        self.assertEqual(self.recipe, original)
        node = moved
        for key in path:
            node = node[key]
        self.assertEqual((node["x"], node["y"]), (x + dx, y + dy))
        expected = copy.deepcopy(self.recipe)
        node = expected
        for key in path:
            node = node[key]
        node["x"] += dx
        node["y"] += dy
        self.assertEqual(moved, expected)
        self.assertEqual(list(moved.keys()), list(self.recipe.keys()))

    def test_each_item_kind(self) -> None:
        cases = [
            ("texts[0]", (2, -3), ("texts", 0, "at"), 10, 20),
            ("badges[0]", (0, 5), ("badges", 0, "at"), 1, 2),
            ("images[0]", (-7, 1), ("images", 0, "at"), 3, 4),
            ("shapes[0]", (4, 4), ("shapes", 0), 5, 6),
            ("shapes[1]", (-1, 0), ("shapes", 1), 9, 10),
            ("arrows[0].tail", (6, 6), ("arrows", 0, "tail"), 100, 101),
            ("arrows[0].tip", (-2, 9), ("arrows", 0, "tip"), 110, 111),
            ("spotlight.regions[0]", (8, -8), ("spotlight", "regions", 0), 40, 41),
            ("redactions[0]", (1, 1), ("redactions", 0), 50, 51),
        ]
        for item_id, delta, path, x, y in cases:
            with self.subTest(item=item_id):
                self._assert_move(item_id, delta[0], delta[1], path, x, y)

    def test_fixed_positions_refuse(self) -> None:
        referenced = copy.deepcopy(self.recipe)
        referenced["badges"][0]["at"] = {"target": "ctrl", "anchor": "top-left"}
        with self.assertRaises(MoveError):
            move_item(referenced, "badges[0]", 1, 0)
        with self.assertRaises(MoveError):
            move_item(self.recipe, "arrows[1].tail", 1, 0)
        with self.assertRaises(MoveError):
            move_item(self.recipe, "arrows[1].tip", 1, 0)
        with self.assertRaises(MoveError):
            move_item(self.recipe, "shapes[2]", 1, 0)

    def test_unknown_ids_and_bad_deltas_refuse(self) -> None:
        for item_id in ("texts[9]", "wheels[0]", "arrows[0].middle", "spotlight.regions[x]", ""):
            with self.subTest(item=item_id):
                with self.assertRaises(MoveError):
                    move_item(self.recipe, item_id, 1, 0)
        with self.assertRaises(MoveError):
            move_item(self.recipe, "texts[0]", True, 0)
        with self.assertRaises(MoveError):
            move_item(self.recipe, "texts[0]", 1.5, 0)
        broken = copy.deepcopy(self.recipe)
        broken["texts"][0]["at"]["x"] = "10"
        with self.assertRaises(MoveError):
            move_item(broken, "texts[0]", 1, 0)


if __name__ == "__main__":
    unittest.main()
