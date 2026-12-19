#!/usr/bin/env python3
"""A stub Chrome for framecraft capture and record tests: CDP over pipes.

This script is passed to `framecraft capture --chrome` or
`framecraft record --chrome` instead of a real browser. It answers exactly
the commands' protocol sequences from canned page models, so the clients,
the element-box arithmetic, the timelines, the exit codes and the cleanup
can all be proven without a browser.

The model comes from a JSON file named by the environment variable
FRAMECRAFT_CAPTURE_STUB_CONFIG:

    {
      "mode": "ok" | "hang" | "die",
      "scroll": [scroll_x, scroll_y],
      "document": [doc_width, doc_height],
      "elements": [
        {"selector": "#box-a", "box": [x, y, w, h], "color": [r, g, b],
         "auto": true, "name": "Save changes", "prefix": "button"}
      ],
      "log": "/path/to/calls.jsonl",
      "argv_log": "/path/to/argv.jsonl",
      "lock_delay": 0,
      "signin_sleep": 0.3,
      "signin_exit": 0,
      "expand": {
        "selector": "#log",
        "matches": true,
        "target": {"top": 0, "client_height": 200, "scroll_height": 1000,
                   "viewport_grows": true, "style_grows": true,
                   "overflow_y": "auto"},
        "ancestors": [
          {"top": 0, "client_height": 300, "scroll_height": 1000,
           "viewport_grows": true, "style_grows": true, "overflow_y": "auto"}
        ]
      },
      "record": {
        "background": [r, g, b],
        "elements": [
          {"selector": "#button", "box": [x, y, w, h], "kind": "button",
           "before": [r, g, b], "after": [r, g, b]},
          {"selector": "#input", "box": [x, y, w, h], "color": [r, g, b]},
          {"selector": "#mirror", "box": [x, y, w, h], "color": [r, g, b],
           "per_char": 12}
        ]
      }
    }

For capture, "box" is the element's CSS-pixel rectangle in viewport
coordinates, the coordinates the page reports through
getBoundingClientRect, and "color" paints the returned screenshot at the
element's device-pixel box: at that rectangle for a viewport screenshot,
and at the rectangle plus the scroll offset for a document screenshot, one
taken with a clip that reaches past the viewport. So a capture's target
rectangles line up with the painted pixels in both origins. With mode
"hang" the stub answers nothing after Page.navigate and keeps reading, so
the client times out; with mode "die" it exits immediately, so the client
sees Chrome exit early.

The "expand" section models the page that capture --expand drives. The
"target" is the element the selector matches and each entry of
"ancestors" is one ancestor of it, innermost first. Every entry has
"top", "client_height" and "scroll_height", plus "viewport_grows" and
"style_grows": the first says a taller emulated viewport grows the
element, the second says the style method grows it to its content.
"overflow_y" says whether the element clips its content. A config
without "expand" behaves as before.

The expand procedure evaluates page scripts that each carry a first line
`const E = <JSON selector>;` and a second line `const OP = "<name>";`,
and the stub answers them by that operation name: "chain" returns the
target and the ancestors that scroll, "measure" returns one chain
member's own numbers, "style" opens that member, "frames" waits two
animation frames, and "verify" reports whether the target now shows all
of its content. The "measure" and "style" scripts carry a third line
`const I = <index>;`, the member's place in the chain. The client wraps
each script in a function of its own, so the two const lines do not
collide between scripts; the stub reads them anywhere in the expression.

For record, the "record" model is a small scripted page: mousePressed
inside a button's box toggles that button between "before" and "after",
Input.insertText appends to a typed string that grows the "mirror"
element's width by "per_char" pixels per character, and window.scrollBy
moves the scroll offset the screenshots and element boxes follow. Every
received message is appended to the "log" file as one JSON line, so tests
can assert the exact protocol call sequence.

The "argv_log", "signin_exit", "no_lock", "lock_pid", "lock_delay",
"signin_sleep" and "ignore_term" keys cover the profile commands. With
"argv_log" set, the stub appends one JSON line `{"argv": [...], "pid": N}`
of its own command-line arguments and process id to that file at start, so
a test can assert exactly how Chrome was launched and signal a specific
one. Launched with a "--user-data-dir=DIR" argument, in either mode, it
replaces "DIR/SingletonLock" with a symlink to "stub-<own pid>", the way a
real Chrome holds its profile, before answering anything, sleeping or
exiting, unless the config has "no_lock": true; "lock_pid" N, when set,
makes the lock name N instead of the stub's own pid, and "lock_delay" S
makes it wait S seconds first, as a slow Chrome might.

Launched without "--remote-debugging-pipe", as the signin command launches
Chrome, the stub behaves like a browser window a person quits: it takes the
profile lock, sleeps "signin_sleep" S seconds (default 0.3, so a test that
signals at once finds the lock already taken), exits with "signin_exit"
(default 0) without touching descriptors 3 and 4, and, on a clean exit,
removes the lock it wrote when that lock still names its own pid; a nonzero
"signin_exit" leaves the lock, as a crash does. "ignore_term": true makes
it ignore SIGTERM, whose handler is installed before anything else runs, so
a test that has seen the "argv_log" line may signal at once. A config
without any of these keys behaves as before. Only the standard library is
used.
"""

from __future__ import annotations

import base64
import json
import math
import os
import re
import signal
import struct
import sys
import time
import zlib

READ_DESCRIPTOR = 3
WRITE_DESCRIPTOR = 4

DEFAULT_CONFIG = {
    "mode": "ok",
    "scroll": [0, 0],
    "document": [400, 300],
    "elements": [],
}

EXPAND_OP = re.compile(r'const OP = "([a-z]+)";')
EXPAND_SELECTOR = re.compile(r'const E = ("(?:[^"\\]|\\.)*");')
EXPAND_INDEX = re.compile(r"const I = (\d+);")


def _log(message: str) -> None:
    print(f"stub-chrome: {message}", file=sys.stderr)


def _user_data_dir(arguments: list[str]) -> str | None:
    """The directory named by the stub's --user-data-dir argument, if any."""
    for argument in arguments:
        if argument.startswith("--user-data-dir="):
            return argument.split("=", 1)[1]
    return None


def _write_singleton_lock(directory: str, pid: int) -> None:
    """Replace the profile's SingletonLock with one naming pid, as Chrome does."""
    lock = os.path.join(directory, "SingletonLock")
    try:
        os.unlink(lock)
    except FileNotFoundError:
        pass
    os.symlink(f"stub-{pid}", lock)


def _clear_singleton_lock(directory: str, pid: int) -> None:
    """Remove the lock this stub wrote, when it still names the stub's own pid."""
    lock = os.path.join(directory, "SingletonLock")
    try:
        target = os.readlink(lock)
    except OSError:
        return
    if target == f"stub-{pid}":
        os.unlink(lock)


def _read_message(buffer: list[bytes]):
    """Read one NUL-separated JSON message from descriptor 3."""
    while b"\0" not in buffer[0]:
        chunk = os.read(READ_DESCRIPTOR, 65536)
        if not chunk:
            raise SystemExit(0)
        buffer[0] += chunk
    raw, buffer[0] = buffer[0].split(b"\0", 1)
    return json.loads(raw)


def _write_message(message: dict) -> None:
    os.write(WRITE_DESCRIPTOR, json.dumps(message).encode("utf-8") + b"\0")


def _paint_rows(width: int, height: int, boxes: list, background: bytes) -> bytes:
    """One flat-coloured PNG with colour runs, later boxes over earlier.

    Rows are painted as colour runs rather than per pixel, so a
    multi-megapixel viewport for the admission test stays fast.
    """

    def chunk(tag: bytes, payload: bytes) -> bytes:
        body = tag + payload
        return struct.pack(">I", len(payload)) + body + struct.pack(">I", zlib.crc32(body))

    plain = background * width
    compressor = zlib.compressobj(6)
    parts = []
    for y in range(height):
        active = [box for box in boxes if box[1] <= y < box[3]]
        if not active:
            parts.append(compressor.compress(b"\x00" + plain))
            continue
        row = bytearray(plain)
        for x0, _y0, x1, _y1, paint in active:
            start = max(0, x0)
            end = min(width, x1)
            if end > start:
                row[start * 3 : end * 3] = paint * (end - start)
        parts.append(compressor.compress(b"\x00" + bytes(row)))
    parts.append(compressor.flush())
    header = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", header)
        + chunk(b"IDAT", b"".join(parts))
        + chunk(b"IEND", b"")
    )


def _device_boxes(config: dict, dpr: int, document_origin: bool) -> list:
    """The capture model's painted boxes at device resolution.

    The page reports each element's box in viewport coordinates, which is
    where a viewport screenshot shows it. A document screenshot starts at
    the document's top left, so the same element is painted there at its
    document position, the viewport box plus the scroll offset.
    """
    scroll_x, scroll_y = config["scroll"] if document_origin else (0, 0)
    boxes = []
    for element in config["elements"]:
        css_x, css_y, css_w, css_h = element["box"]
        x0 = math.floor((css_x + scroll_x) * dpr)
        y0 = math.floor((css_y + scroll_y) * dpr)
        x1 = math.ceil((css_x + css_w + scroll_x) * dpr)
        y1 = math.ceil((css_y + css_h + scroll_y) * dpr)
        boxes.append((x0, y0, x1, y1, bytes(element["color"])))
    return boxes


def _record_boxes(record: dict, state: dict, dpr: int) -> list:
    """The record model's painted boxes, following its live state."""
    background_scroll = (0.0, -state["scroll_y"])
    boxes = []
    for element in record["elements"]:
        css_x, css_y, css_w, css_h = element["box"]
        if element.get("kind") == "button":
            paint = bytes(element["after"] if state["pressed"] else element["before"])
        elif "per_char" in element:
            css_w = state["typed"] * element["per_char"]
            if css_w <= 0:
                continue
            paint = bytes(element["color"])
        else:
            paint = bytes(element.get("color", (200, 200, 200)))
        x0 = math.floor((css_x + background_scroll[0]) * dpr)
        y0 = math.floor((css_y + background_scroll[1]) * dpr)
        x1 = math.ceil((css_x + css_w + background_scroll[0]) * dpr)
        y1 = math.ceil((css_y + css_h + background_scroll[1]) * dpr)
        boxes.append((x0, y0, x1, y1, paint))
    return boxes


def _screenshot(
    width: int, height: int, config: dict, dpr: int, state: dict, document_origin: bool
) -> bytes:
    """One flat-coloured PNG of the canned page at device resolution."""
    record = config.get("record")
    if record is not None:
        boxes = _record_boxes(record, state, dpr)
        background = bytes(record.get("background", (255, 255, 255)))
    else:
        boxes = _device_boxes(config, dpr, document_origin)
        background = bytes((255, 255, 255))
    return _paint_rows(width, height, boxes, background)


def _expand_model(config: dict) -> list[dict]:
    """The expand page model: the target, then its ancestors, innermost first."""
    expand = config.get("expand")
    if not isinstance(expand, dict):
        return []
    model = []
    target = expand.get("target")
    if isinstance(target, dict):
        model.append(dict(target))
    ancestors = expand.get("ancestors")
    for ancestor in ancestors if isinstance(ancestors, list) else []:
        if isinstance(ancestor, dict):
            model.append(dict(ancestor))
    return model


def _expand_measure(element: dict) -> dict:
    """One model element's own numbers, as the page would report them."""
    return {
        "extra": element["scroll_height"] - element["client_height"],
        "client_height": element["client_height"],
        "scroll_height": element["scroll_height"],
        "bottom": element["top"] + element["client_height"],
        "overflow_y": element.get("overflow_y", "visible"),
    }


def _expand_selector(expression: str) -> str:
    """The selector a page script carries."""
    match = EXPAND_SELECTOR.search(expression)
    if match is None:
        return ""
    return json.loads(match.group(1))


def _expand_index(expression: str) -> int | None:
    """The chain position a page script carries, when it carries one."""
    match = EXPAND_INDEX.search(expression)
    if match is None:
        return None
    return int(match.group(1))


def _expand_answer(config: dict, state: dict, op: str, expression: str) -> str:
    """The answer to one expand script, from the canned page model."""
    elements = state["expand_elements"]
    if op == "frames":
        return json.dumps({"ok": True})
    expand = config.get("expand")
    if not isinstance(expand, dict) or not expand.get("matches", True):
        return json.dumps({"found": False})
    if expand.get("selector") != _expand_selector(expression):
        return json.dumps({"found": False})
    if op == "chain":
        positions = []
        for index, element in enumerate(elements):
            scrolls = element.get("overflow_y", "visible") != "visible" and (
                element["scroll_height"] - element["client_height"] > 1
            )
            if index == 0 or scrolls:
                positions.append(index)
        state["expand_chain"] = positions
        chain = [
            dict(_expand_measure(elements[index]), index=position)
            for position, index in enumerate(positions)
        ]
        return json.dumps({"found": True, "chain": chain})
    if op in ("measure", "style"):
        position = _expand_index(expression)
        chain = state["expand_chain"]
        if position is None or position < 0 or position >= len(chain):
            return json.dumps({"missing": True})
        element = elements[chain[position]]
        if op == "measure":
            return json.dumps(_expand_measure(element))
        if element.get("style_grows", True):
            element["client_height"] = element["scroll_height"]
        element["overflow_y"] = "visible"
        return json.dumps({"styled": True})
    if op == "verify":
        if not elements:
            return json.dumps({"found": False})
        target = elements[0]
        ancestors = [
            {"bottom": element["top"] + element["client_height"]}
            for element in elements[1:]
            if element.get("overflow_y", "visible") != "visible"
        ]
        return json.dumps(
            {
                "found": True,
                "extra": target["scroll_height"] - target["client_height"],
                "bottom": target["top"] + target["client_height"],
                "ancestors": ancestors,
            }
        )
    return json.dumps({"found": False})


def _page_facts(config: dict, selectors: list[str], auto: bool, dpr: int) -> str:
    """The canned answer to capture's single Runtime.evaluate."""
    scroll_x, scroll_y = config["scroll"]
    boxes: dict[str, list[dict]] = {}
    for selector in selectors:
        matches = []
        for element in config["elements"]:
            if element.get("selector") != selector:
                continue
            css_x, css_y, css_w, css_h = element["box"]
            matches.append({"x": css_x, "y": css_y, "width": css_w, "height": css_h})
        boxes[selector] = matches
    auto_entries = []
    if auto:
        for element in config["elements"]:
            if not element.get("auto"):
                continue
            css_x, css_y, css_w, css_h = element["box"]
            auto_entries.append(
                {
                    "box": {"x": css_x, "y": css_y, "width": css_w, "height": css_h},
                    "name": element["name"],
                    "prefix": element["prefix"],
                }
            )
    facts = {
        "scrollX": scroll_x,
        "scrollY": scroll_y,
        "dpr": dpr,
        "docWidth": config["document"][0],
        "docHeight": config["document"][1],
        "innerWidth": config["viewport"][0],
        "innerHeight": config["viewport"][1],
        "boxes": boxes,
        "auto": auto_entries,
    }
    return json.dumps(facts)


def _record_selector_answer(config: dict, state: dict, expression: str) -> str | None:
    """The record selector query's answer, or None for other expressions."""
    match = re.search(r'const SELECTOR = ("(?:[^"\\]|\\.)*");', expression)
    if match is None:
        return None
    selector = json.loads(match.group(1))
    for element in config["record"]["elements"]:
        if element.get("selector") != selector:
            continue
        css_x, css_y, css_w, css_h = element["box"]
        if element.get("per_char") is not None:
            css_w = state["typed"] * element["per_char"]
        box = {
            "x": css_x,
            "y": css_y - state["scroll_y"],
            "width": css_w,
            "height": css_h,
        }
        return json.dumps({"box": box})
    return json.dumps({"box": None})


def _record_scroll(state: dict, expression: str) -> bool:
    """Apply a window.scrollBy expression when the message is one."""
    match = re.fullmatch(r"window\.scrollBy\(0, ([-0-9.eE+]+)\)", expression.strip())
    if match is None:
        return False
    state["scroll_y"] += float(match.group(1))
    return True


def main() -> int:
    config = DEFAULT_CONFIG | {"viewport": [1200, 900]}
    config_path = os.environ.get("FRAMECRAFT_CAPTURE_STUB_CONFIG")
    if config_path:
        with open(config_path, encoding="utf-8") as stream:
            config = config | json.load(stream)
    arguments = sys.argv[1:]
    signin = "--remote-debugging-pipe" not in arguments
    if signin and config.get("ignore_term"):
        # Installed before anything else, so a test may signal the moment it
        # has seen the argv_log line below.
        signal.signal(signal.SIGTERM, signal.SIG_IGN)
    argv_log = config.get("argv_log")
    if argv_log:
        with open(argv_log, "a", encoding="utf-8") as stream:
            stream.write(json.dumps({"argv": arguments, "pid": os.getpid()}) + "\n")
    user_data = _user_data_dir(arguments)
    lock_delay = float(config.get("lock_delay") or 0)
    if signin and lock_delay:
        time.sleep(lock_delay)
    if user_data is not None and not config.get("no_lock"):
        lock_pid = config.get("lock_pid")
        _write_singleton_lock(user_data, os.getpid() if lock_pid is None else int(lock_pid))
    if signin:
        # Launched as signin launches Chrome: a plain window, no protocol.
        seconds = config.get("signin_sleep", 0.3)
        if seconds:
            time.sleep(float(seconds))
        code = int(config.get("signin_exit", 0))
        if code == 0 and user_data is not None:
            # A Chrome that quits cleanly clears its own lock.
            _clear_singleton_lock(user_data, os.getpid())
        return code
    if config.get("mode") == "die":
        _log("dying before answering anything")
        return 1
    dpr = 1
    for argument in arguments:
        if argument.startswith("--force-device-scale-factor="):
            dpr = int(argument.split("=", 1)[1])
        if argument.startswith("--window-size="):
            size = argument.split("=", 1)[1]
            config["viewport"] = [int(side) for side in size.split(",")]
    call_log = None
    log_path = config.get("log")
    if log_path:
        call_log = open(log_path, "a", encoding="utf-8")  # noqa: SIM115 - process lifetime
    state = {
        "pressed": False,
        "typed": 0,
        "scroll_y": 0.0,
        "viewport_height": config["viewport"][1],
        "expand_elements": _expand_model(config),
        "expand_chain": [],
    }
    session_id = None
    buffer = [b""]
    _log(f"ready (dpr={dpr}, viewport={config['viewport']})")
    while True:
        message = _read_message(buffer)
        method = message.get("method")
        message_id = message.get("id")
        if message.get("sessionId"):
            session_id = message["sessionId"]
        params = message.get("params") or {}
        if call_log is not None:
            call_log.write(json.dumps({"method": method, "params": params}) + "\n")
            call_log.flush()
        if method == "Browser.close":
            _write_message({"id": message_id, "result": {}})
            _log("closed")
            return 0
        if method == "Browser.getVersion":
            _write_message(
                {
                    "id": message_id,
                    "result": {
                        "protocolVersion": "1.3",
                        "product": "Chrome/131.0.0.0 (framecraft stub)",
                        "revision": "@stub",
                        "userAgent": "framecraft-stub",
                        "jsVersion": "13.1",
                    },
                }
            )
            continue
        if method == "Target.createTarget":
            _write_message({"id": message_id, "result": {"targetId": "stub-target"}})
            continue
        if method == "Target.attachToTarget":
            session_id = "stub-session"
            _write_message({"id": message_id, "result": {"sessionId": session_id}})
            continue
        if method == "Page.enable":
            _write_message({"id": message_id, "result": {}})
            continue
        if method == "Emulation.setDeviceMetricsOverride":
            height = int(params.get("height", state["viewport_height"]))
            delta = height - state["viewport_height"]
            state["viewport_height"] = height
            if delta:
                for element in state["expand_elements"]:
                    if element.get("viewport_grows", True):
                        element["client_height"] += delta
            _write_message({"id": message_id, "result": {}})
            continue
        if method == "Page.navigate":
            if config.get("mode") == "hang":
                _log("hanging on Page.navigate")
                continue
            _write_message({"id": message_id, "result": {"frameId": "stub-frame", "loaderId": "1"}})
            _write_message({"sessionId": session_id, "method": "Page.loadEventFired", "params": {}})
            continue
        if method == "Runtime.evaluate":
            expression = params.get("expression", "")
            op_match = EXPAND_OP.search(expression)
            if op_match is not None:
                value = _expand_answer(config, state, op_match.group(1), expression)
                _write_message(
                    {"id": message_id, "result": {"result": {"type": "string", "value": value}}}
                )
                continue
            if config.get("record") is not None:
                answer = _record_selector_answer(config, state, expression)
                if answer is not None:
                    _write_message(
                        {
                            "id": message_id,
                            "result": {"result": {"type": "string", "value": answer}},
                        }
                    )
                    continue
                if _record_scroll(state, expression):
                    _write_message({"id": message_id, "result": {"result": {"type": "undefined"}}})
                    continue
            selector_match = re.search(r"const S = (\[.*\]);", expression)
            auto_match = re.search(r"const AUTO = (true|false);", expression)
            selectors = json.loads(selector_match.group(1)) if selector_match else []
            auto = bool(auto_match and auto_match.group(1) == "true")
            value = _page_facts(config, selectors, auto, dpr)
            _write_message(
                {"id": message_id, "result": {"result": {"type": "string", "value": value}}}
            )
            continue
        if method == "Input.dispatchMouseEvent":
            if (
                config.get("record") is not None
                and params.get("type") == "mousePressed"
                and params.get("button") == "left"
            ):
                x = params.get("x", -1)
                y = params.get("y", -1)
                for element in config["record"]["elements"]:
                    if element.get("kind") != "button":
                        continue
                    css_x, css_y, css_w, css_h = element["box"]
                    if (
                        css_x <= x < css_x + css_w
                        and css_y - state["scroll_y"] <= y < css_y + css_h - state["scroll_y"]
                    ):
                        state["pressed"] = not state["pressed"]
            _write_message({"id": message_id, "result": {}})
            continue
        if method in ("Input.insertText", "Input.dispatchKeyEvent"):
            if method == "Input.insertText":
                text = params.get("text", "")
                state["typed"] += len(text)
            _write_message({"id": message_id, "result": {}})
            continue
        if method == "Page.captureScreenshot":
            clip = params.get("clip")
            # A clip that reaches past the viewport is the document's own
            # rectangle, so the image starts at the document's top left.
            document_origin = bool(clip) and bool(params.get("captureBeyondViewport"))
            if clip:
                width = int(round(clip["width"] * dpr))
                height = int(round(clip["height"] * dpr))
            else:
                width = int(config["viewport"][0] * dpr)
                height = int(config["viewport"][1] * dpr)
            data = base64.b64encode(
                _screenshot(width, height, config, dpr, state, document_origin)
            ).decode("ascii")
            _write_message({"id": message_id, "result": {"data": data}})
            continue
        _write_message({"id": message_id, "result": {}})


if __name__ == "__main__":
    raise SystemExit(main())
