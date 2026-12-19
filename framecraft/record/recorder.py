"""The record command's Chrome session: one script played on a fixed clock.

``record_media`` launches a private headless Chrome, loads the script's page,
and walks the timeline ``script.py`` resolved: for each frame time it
advances the script to that time - starting or finishing steps whose time
has come, interpolating pointer travel and scroll, dispatching the input
events at their moments - then takes one PNG screenshot of the viewport and
waits for it before the next frame. The wall clock may run slower than the
timeline; the output's frame durations follow the timeline, and one overall
deadline of the scripted duration plus 60 seconds bounds the whole
conversation with the browser.

Overlays are painted onto each captured frame by ``overlay.py``, never
injected into the page, and the finished frames leave through
``encode.py``: held as PNG and encoded at once for WebP and GIF, piped into
ffmpeg as they arrive for mp4.
"""

from __future__ import annotations

import base64
import hashlib
import io
import json
import math
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from fractions import Fraction
from pathlib import Path
from typing import BinaryIO

from PIL import Image

from ..browser import (
    BrowserError,
    ProfileError,
    browser_session,
    discover_chrome,
    kept_profile,
)
from ..cdp import CdpConnection, CdpError
from . import encode, overlay
from .script import (
    CHAR_MS,
    KEY_CODES,
    RING_MS,
    SCROLL_MS,
    SELECTOR_STEP_TYPES,
    SELECTOR_WAIT_SECONDS,
    TRAVEL_MS,
    CaptionStep,
    ClickStep,
    HoverStep,
    PressStep,
    RecordEnvironmentError,
    RecordError,
    RecordScript,
    ScrollStep,
    StepTiming,
    TypeStep,
    ease_in_out,
    parse_script,
)

# The output suffixes record writes, with the format each names.
RECORD_FORMATS = {".webp": "webp", ".gif": "gif", ".mp4": "mp4"}

# The marker the selector query carries, so the stub Chrome can answer it
# from its scripted model; the scroll expression is recognized by its head.
_SELECTOR_MARKER = "framecraft-record-select"
_SELECTOR_POLL_SECONDS = 0.1


def _resolve_format(output: Path) -> str:
    output_format = RECORD_FORMATS.get(output.suffix.lower())
    if output_format is None:
        raise RecordError(f"output path must end in .webp, .gif or .mp4: {output}")
    return output_format


def _selector_expression(selector: str) -> str:
    """One evaluate expression answering the first match's viewport box."""
    return (
        "(() => {\n"
        f"  const SELECTOR = {json.dumps(selector)};  // {_SELECTOR_MARKER}\n"
        "  const el = document.querySelector(SELECTOR);\n"
        "  if (!el || !el.getClientRects().length) { return JSON.stringify({box: null}); }\n"
        "  const r = el.getBoundingClientRect();\n"
        "  if (r.width <= 0 || r.height <= 0) { return JSON.stringify({box: null}); }\n"
        "  return JSON.stringify("
        "{box: {x: r.left, y: r.top, width: r.width, height: r.height}});\n"
        "})()"
    )


def _evaluate(connection: CdpConnection, session_id: str, expression: str) -> dict:
    reply = connection.call(
        "Runtime.evaluate",
        {"expression": expression, "returnByValue": True},
        session=session_id,
    )
    if reply.get("exceptionDetails"):
        raise RecordEnvironmentError(f"evaluating in the page failed: {reply['exceptionDetails']}")
    return reply


def _resolve_selector(
    connection: CdpConnection, session_id: str, timing: StepTiming
) -> tuple[float, float, float, float]:
    """The selector's box in CSS pixels, polled until it is visible.

    A selector that matches no visible element within 5 seconds fails the
    recording, naming the step's index.
    """
    selector = timing.step.selector  # type: ignore[union-attr]
    deadline = time.monotonic() + SELECTOR_WAIT_SECONDS
    while True:
        reply = _evaluate(connection, session_id, _selector_expression(selector))
        value = (reply.get("result") or {}).get("value")
        box = None
        if isinstance(value, str):
            try:
                parsed = json.loads(value)
            except ValueError:
                parsed = None
            if isinstance(parsed, dict) and isinstance(parsed.get("box"), dict):
                box = parsed["box"]
        if box is not None:
            try:
                return (
                    float(box["x"]),
                    float(box["y"]),
                    float(box["width"]),
                    float(box["height"]),
                )
            except (KeyError, TypeError, ValueError) as exc:
                raise RecordEnvironmentError(
                    f"step {timing.index}: the element box came back malformed"
                ) from exc
        if time.monotonic() >= deadline:
            raise RecordEnvironmentError(
                f'step {timing.index}: selector "{selector}" matched no visible element '
                f"within {SELECTOR_WAIT_SECONDS:.0f} seconds"
            )
        time.sleep(_SELECTOR_POLL_SECONDS)


def _press_key(connection: CdpConnection, session_id: str, key: str) -> None:
    """One key press: keyDown, the character for Space, then keyUp."""
    code, virtual = KEY_CODES[key]
    params = {
        "type": "keyDown",
        "key": " " if key == "Space" else key,
        "code": code,
        "windowsVirtualKeyCode": virtual,
        "nativeVirtualKeyCode": virtual,
    }
    connection.call("Input.dispatchKeyEvent", params, session=session_id)
    if key == "Space":
        connection.call("Input.insertText", {"text": " "}, session=session_id)
    connection.call("Input.dispatchKeyEvent", {**params, "type": "keyUp"}, session=session_id)


@dataclass
class _StepRun:
    """One step's live state inside the recording loop."""

    timing: StepTiming
    started: bool = False
    pressed: bool = False
    chars_typed: int = 0
    scroll_applied: float = 0.0
    origin: tuple[float, float] = (0.0, 0.0)
    centre: tuple[float, float] = (0.0, 0.0)
    box: tuple[float, float, float, float] | None = None


class _Session:
    """The frame loop: advance the script to a frame time, then capture."""

    def __init__(self, connection: CdpConnection, session_id: str, script: RecordScript) -> None:
        self.connection = connection
        self.session_id = session_id
        self.script = script
        self.pointer: tuple[float, float] = (script.viewport[0] / 2.0, script.viewport[1] / 2.0)
        self.caption = ""
        self.ring: tuple[float, tuple[float, float]] | None = None
        self.runs = [_StepRun(timing) for timing in script.timings]
        self.cursor = 0
        self.boxes: dict[int, tuple[float, float, float, float]] = {}

    def advance(self, frame_time: float) -> None:
        """Start, progress and finish every step whose time has come."""
        while self.cursor < len(self.runs):
            run = self.runs[self.cursor]
            if run.timing.start_ms > frame_time:
                break
            if not run.started:
                run.started = True
                self._start(run)
            self._progress(run, frame_time)
            if run.timing.end_ms <= frame_time:
                self._finish(run)
                self.cursor += 1
                continue
            break

    def _start(self, run: _StepRun) -> None:
        step = run.timing.step
        if isinstance(step, (ClickStep, HoverStep, TypeStep)):
            run.box = _resolve_selector(self.connection, self.session_id, run.timing)
            self.boxes[run.timing.index] = run.box
            run.centre = (run.box[0] + run.box[2] / 2.0, run.box[1] + run.box[3] / 2.0)
            run.origin = self.pointer
        elif isinstance(step, PressStep):
            _press_key(self.connection, self.session_id, step.key)
        elif isinstance(step, CaptionStep):
            self.caption = step.text

    def _progress(self, run: _StepRun, frame_time: float) -> None:
        step = run.timing.step
        if isinstance(step, (ClickStep, HoverStep, TypeStep)):
            elapsed = frame_time - run.timing.start_ms
            if elapsed < TRAVEL_MS:
                share = ease_in_out(elapsed / TRAVEL_MS)
                self.pointer = (
                    run.origin[0] + (run.centre[0] - run.origin[0]) * share,
                    run.origin[1] + (run.centre[1] - run.origin[1]) * share,
                )
                return
            self.pointer = run.centre
            if not run.pressed and isinstance(step, (ClickStep, TypeStep)):
                run.pressed = True
                self._click(run.centre)
                self.ring = (run.timing.start_ms + TRAVEL_MS, run.centre)
            if isinstance(step, TypeStep):
                self._type(run, frame_time)
        elif isinstance(step, ScrollStep):
            elapsed = min(max(frame_time - run.timing.start_ms, 0.0), SCROLL_MS)
            cumulative = step.y * elapsed / SCROLL_MS
            delta = cumulative - run.scroll_applied
            if delta != 0.0:
                self._scroll_by(delta)
                run.scroll_applied = cumulative

    def _finish(self, run: _StepRun) -> None:
        """Land the step exactly: the full scroll, every character."""
        step = run.timing.step
        if isinstance(step, ScrollStep):
            delta = float(step.y) - run.scroll_applied
            if delta != 0.0:
                self._scroll_by(delta)
                run.scroll_applied = float(step.y)
        elif isinstance(step, TypeStep):
            self._type(run, run.timing.end_ms)

    def _type(self, run: _StepRun, frame_time: float) -> None:
        step = run.timing.step
        assert isinstance(step, TypeStep)
        typing_start = run.timing.start_ms + TRAVEL_MS + RING_MS
        while run.chars_typed < len(step.text):
            moment = typing_start + CHAR_MS * (run.chars_typed + 1)
            if moment > frame_time:
                break
            self.connection.call(
                "Input.insertText",
                {"text": step.text[run.chars_typed]},
                session=self.session_id,
            )
            run.chars_typed += 1

    def _click(self, centre: tuple[float, float]) -> None:
        for kind in ("mousePressed", "mouseReleased"):
            self.connection.call(
                "Input.dispatchMouseEvent",
                {"type": kind, "x": centre[0], "y": centre[1], "button": "left", "clickCount": 1},
                session=self.session_id,
            )

    def _scroll_by(self, delta: float) -> None:
        self.connection.call(
            "Runtime.evaluate",
            {"expression": f"window.scrollBy(0, {delta!r})", "returnByValue": True},
            session=self.session_id,
        )

    def capture(self, frame_time: float) -> bytes:
        """Advance to the frame time, then capture and overlay one frame."""
        self.advance(frame_time)
        shot = self.connection.call(
            "Page.captureScreenshot", {"format": "png"}, session=self.session_id
        )
        try:
            png = base64.b64decode(shot.get("data", ""))
        except (ValueError, TypeError) as exc:
            raise RecordEnvironmentError(
                f"Chrome returned a screenshot that is not decodable: {exc}"
            ) from exc
        with Image.open(io.BytesIO(png)) as image:
            frame = image.convert("RGBA")
        try:
            self._paint(frame, frame_time)
            return _finish_frame(frame, self.script)
        finally:
            frame.close()

    def _paint(self, frame: Image.Image, frame_time: float) -> None:
        spec = self.script.pointer
        if spec is not None:
            if self.ring is not None:
                started, centre = self.ring
                overlay.draw_ring(
                    frame, centre, spec, self.script.scale, (frame_time - started) / RING_MS
                )
            overlay.draw_pointer(frame, self.pointer, spec, self.script.scale)
        if self.caption:
            overlay.draw_caption(frame, self.caption, self.script.captions, self.script.scale)


def _finish_frame(frame: Image.Image, script: RecordScript) -> bytes:
    """Apply the export max_width once, then return the frame as PNG bytes."""
    max_width = script.export.max_width if script.export is not None else None
    resized = frame
    if max_width is not None and frame.width > max_width:
        resized = frame.resize(
            (max_width, max(1, round(frame.height * max_width / frame.width))),
            Image.Resampling.LANCZOS,
        )
    try:
        with resized.convert("RGB") as rgb:
            buffer = io.BytesIO()
            rgb.save(buffer, format="PNG")
            return buffer.getvalue()
    finally:
        if resized is not frame:
            resized.close()


def _frame_box(
    x: float,
    y: float,
    width: float,
    height: float,
    viewport: tuple[int, int],
    exported: tuple[int, int],
) -> dict[str, int]:
    """One CSS box on the exported raster, in that raster's own pixels.

    The export scales every frame once, so a box resolved in CSS pixels
    belongs to the exported raster, not to the captured one. The
    viewport's CSS pixels span the exported frame, and the mapping is per
    axis, so a raster that is not exactly proportional to the viewport
    still holds the box. Minimum edges floor and maximum edges ceil, and
    a box outside the viewport keeps its coordinates.
    """
    view_width, view_height = viewport
    out_width, out_height = exported
    factor_x = Fraction(out_width, view_width)
    factor_y = Fraction(out_height, view_height)
    x0 = math.floor(Fraction(x) * factor_x)
    y0 = math.floor(Fraction(y) * factor_y)
    x1 = math.ceil(Fraction(x + width) * factor_x)
    y1 = math.ceil(Fraction(y + height) * factor_y)
    return {"x": x0, "y": y0, "width": x1 - x0, "height": y1 - y0}


def _build_report(
    script: RecordScript,
    script_sha: str,
    output_sha: str,
    chrome_version: str,
    frame_count: int,
    output_size: tuple[int, int],
    output_format: str,
    boxes: dict[int, tuple[float, float, float, float]],
    exported_size: tuple[int, int],
    kept_profile_used: bool = False,
) -> dict:
    steps = []
    for timing in script.timings:
        entry = {**timing.step.as_given(), "start_ms": timing.start_ms, "end_ms": timing.end_ms}
        if isinstance(timing.step, SELECTOR_STEP_TYPES):
            x, y, width, height = boxes[timing.index]
            entry["box"] = _frame_box(x, y, width, height, script.viewport, exported_size)
        steps.append(entry)
    report: dict[str, object] = {
        "version": 1,
        "script_sha256": script_sha,
        "output_sha256": output_sha,
        "url": script.url,
        "viewport": list(script.viewport),
        "scale": script.scale,
        "fps": script.fps,
        "frame_count": frame_count,
        "duration_ms": script.total_ms,
        "output_size": list(output_size),
        "format": output_format,
    }
    if kept_profile_used:
        report["profile"] = "kept"
    report["chrome_version"] = chrome_version
    report["steps"] = steps
    report["captured_at"] = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    return report


def _refuse_replacements(script_path: Path, output: Path, report_path: Path) -> None:
    """Refuse a directory at an output path, or replacing the script itself."""
    for path in (output, report_path):
        if path.is_dir():
            raise RecordError(f"cannot replace an existing directory: {path}")
    protected = script_path.resolve()
    for path in (output, report_path):
        if path.resolve() == protected:
            raise RecordError(f"cannot replace the script file: {path}")


def record_media(
    script_path: Path,
    output: Path,
    force: bool = False,
    chrome_path: str | None = None,
    deadline_seconds: int | None = None,
    profile: Path | None = None,
) -> dict:
    """Play one script against a private Chrome and write one recording.

    The whole recording is bounded by one deadline: the scripted duration
    plus 60 seconds. The override exists for the test seam, which drives
    the same deadline failure path against a hanging stub in seconds; the
    CLI never passes it. With ``profile`` the Chrome runs on that kept
    profile, which is never deleted; without one, on a fresh temporary
    profile removed on every exit path.
    """
    output_format = _resolve_format(output)
    try:
        data = script_path.read_bytes()
    except OSError as exc:
        raise RecordError(f"cannot read {script_path}: {exc}") from exc
    script_sha = hashlib.sha256(data).hexdigest()
    script = parse_script(data, script_path.name)
    report_path = output.with_suffix(".report.json")
    _refuse_replacements(script_path, output, report_path)
    if not force:
        for path in (output, report_path):
            if path.exists():
                raise RecordError(
                    f"output or report already exists (pass --force to replace it): {path}"
                )
    # A bad --profile path is the caller's mistake (exit 2) and is settled
    # before Chrome or ffmpeg is looked for.
    try:
        kept = None if profile is None else kept_profile(profile)
    except ProfileError as exc:
        raise RecordError(str(exc)) from exc
    try:
        chrome = discover_chrome(chrome_path)
    except BrowserError as exc:
        raise RecordEnvironmentError(str(exc)) from exc
    ffmpeg = encode.discover_ffmpeg() if output_format == "mp4" else None
    quality = (
        script.export.quality
        if script.export is not None and script.export.quality is not None
        else encode.DEFAULT_QUALITY
    )
    deadline = script.deadline_seconds() if deadline_seconds is None else deadline_seconds

    frames: list[bytes] = []
    mp4_writer: encode.Mp4Writer | None = None
    frame_count = 0
    exported_size: tuple[int, int] | None = None
    output_size: tuple[int, int] | None = None
    chrome_version = ""
    boxes: dict[int, tuple[float, float, float, float]] = {}
    try:
        try:
            with browser_session(chrome, script.viewport, script.scale, kept, deadline) as (
                connection,
                chrome_version,
            ):
                target_id = connection.call("Target.createTarget", {"url": "about:blank"})[
                    "targetId"
                ]
                session_id = connection.call(
                    "Target.attachToTarget", {"targetId": target_id, "flatten": True}
                )["sessionId"]
                connection.call("Page.enable", session=session_id)
                connection.call(
                    "Emulation.setDeviceMetricsOverride",
                    {
                        "width": script.viewport[0],
                        "height": script.viewport[1],
                        "deviceScaleFactor": script.scale,
                        "mobile": False,
                    },
                    session=session_id,
                )
                navigation = connection.call(
                    "Page.navigate", {"url": script.url}, session=session_id
                )
                error_text = navigation.get("errorText")
                if error_text:
                    raise RecordEnvironmentError(f"navigation failed: {error_text}")
                connection.wait_event("Page.loadEventFired", session=session_id)
                session = _Session(connection, session_id, script)
                for frame_time in script.frame_times_ms():
                    frame = session.capture(frame_time)
                    if exported_size is None:
                        # The frame's own size after the export scaling:
                        # the raster the report's boxes are measured in.
                        with Image.open(io.BytesIO(frame)) as image:
                            exported_size = image.size
                    if output_format == "mp4":
                        if mp4_writer is None:
                            assert ffmpeg is not None and exported_size is not None
                            mp4_writer = encode.Mp4Writer(
                                ffmpeg, script.fps, exported_size, quality
                            )
                        mp4_writer.write(frame)
                    else:
                        frames.append(frame)
                    frame_count += 1
                boxes = session.boxes
        except (BrowserError, CdpError) as exc:
            raise RecordEnvironmentError(str(exc)) from exc
    except BaseException:
        if mp4_writer is not None:
            mp4_writer.abort()
        raise

    mp4_bytes: bytes | None = None
    if mp4_writer is not None:
        mp4_bytes = mp4_writer.finish()
        # The mp4 crops one pixel where a side is odd; the frames the
        # boxes are mapped onto are the ones before that crop.
        output_size = mp4_writer.size
    else:
        output_size = exported_size

    def write_animation(stream: BinaryIO) -> None:
        if output_format == "webp":
            encode.write_webp(frames, stream, script.fps, quality)
        elif output_format == "gif":
            encode.write_gif(frames, stream, script.fps)
        else:
            assert mp4_bytes is not None
            stream.write(mp4_bytes)

    assert exported_size is not None
    assert output_size is not None
    return encode.publish(
        output,
        report_path,
        force,
        write_animation,
        lambda output_sha: _build_report(
            script,
            script_sha,
            output_sha,
            chrome_version,
            frame_count,
            output_size,
            output_format,
            boxes,
            exported_size,
            kept is not None,
        ),
    )


__all__ = ["RecordEnvironmentError", "RecordError", "record_media"]
