"""Strict parsing and the frame timeline of a record script, browser-free.

A record script is a bounded, strict JSON object naming one page and a
linear list of steps: what to click, type, press, scroll, wait and caption.
This module owns everything about a script that can be decided without a
browser - the field rules and ranges, the caption width rejection, and the
timeline: every step's start and end, the frame times the recorder samples
on its fixed clock, and the overall deadline. It stays pure and
unit-testable; the Chrome session that plays a script lives in
``recorder.py``, and this module also defines the command's two error
classes because the parser, the encoder and the session share them.

The timeline is the scripted duration (the sum of every step's duration:
its own value for a wait, the 400 ms travel plus the 400 ms click ring for
a click or a type, one 60 ms tick per character on top of that for a type,
500 ms for a scroll, nothing for a press or a caption) plus a 500 ms tail,
sampled every ``1000 / fps`` ms. Frame durations follow this timeline, not
the wall clock.
"""

from __future__ import annotations

from dataclasses import dataclass

from ..browser import url_scheme_allowed
from ..fonts import FONTS, load_font
from ..schema import (
    MAX_RECIPE_BYTES,
    Export,
    RecipeError,
    decode_bounded_json,
    parse_export,
    parse_hex_color,
)

# A script is as bounded as a recipe: the same byte ceiling, the same strict
# decode (UTF-8, no duplicate keys, no nonfinite numbers).
SCRIPT_LIMIT_BYTES = MAX_RECIPE_BYTES

DEFAULT_VIEWPORT = (1200, 800)
MIN_VIEWPORT_SIDE = 200
MAX_VIEWPORT_SIDE = 4000
MIN_SCALE = 1
MAX_SCALE = 2
MIN_FPS = 2
MAX_FPS = 30
DEFAULT_FPS = 12
MIN_POINTER_DIAMETER = 8
MAX_POINTER_DIAMETER = 120
MIN_CAPTION_SIZE = 10
MAX_CAPTION_SIZE = 120
MAX_CAPTION_CHARS = 120
MAX_TYPE_CHARS = 500
MIN_STEPS = 1
MAX_STEPS = 100
MIN_WAIT_MS = 0
MAX_WAIT_MS = 30000
MIN_SCROLL_Y = -20000
MAX_SCROLL_Y = 20000
MAX_SCRIPT_MS = 120000

# The fixed durations the timeline is built from, in milliseconds.
TRAVEL_MS = 400
RING_MS = 400
CHAR_MS = 60
SCROLL_MS = 500
TAIL_MS = 500
SELECTOR_WAIT_SECONDS = 5.0
DEADLINE_MARGIN_SECONDS = 60

# Caption styling defaults, exactly as the contract shows them.
DEFAULT_CAPTION_FONT = "sans"
DEFAULT_CAPTION_SIZE = 26
DEFAULT_CAPTION_COLOR = "#FFFFFF"
DEFAULT_CAPTION_PLATE = "#1E1A16"
CAPTION_WEIGHT = 400
CAPTION_WIDTH_FRACTION = 0.9

# The press step's closed key set, with each key's code and virtual key code.
KEY_CODES: dict[str, tuple[str, int]] = {
    "Enter": ("Enter", 13),
    "Tab": ("Tab", 9),
    "Escape": ("Escape", 27),
    "Backspace": ("Backspace", 8),
    "ArrowUp": ("ArrowUp", 38),
    "ArrowDown": ("ArrowDown", 40),
    "ArrowLeft": ("ArrowLeft", 37),
    "ArrowRight": ("ArrowRight", 39),
    "Space": ("Space", 32),
}


class RecordError(ValueError):
    """A record request or script is invalid for a user-visible reason (exit 2)."""


class RecordEnvironmentError(RuntimeError):
    """The recording environment failed: Chrome, a step, the deadline, ffmpeg (exit 4)."""


@dataclass(frozen=True)
class PointerSpec:
    """The visible pointer: a filled disc with a white edge."""

    color: str
    diameter: int


@dataclass(frozen=True)
class CaptionsSpec:
    """The styling every caption step paints with."""

    font: str
    size: int
    color: str
    plate: str


@dataclass(frozen=True)
class WaitStep:
    ms: int

    def duration_ms(self) -> int:
        return self.ms

    def as_given(self) -> dict[str, object]:
        return {"wait": self.ms}


@dataclass(frozen=True)
class ClickStep:
    selector: str

    def duration_ms(self) -> int:
        return TRAVEL_MS + RING_MS

    def as_given(self) -> dict[str, object]:
        return {"click": self.selector}


@dataclass(frozen=True)
class HoverStep:
    selector: str

    def duration_ms(self) -> int:
        return TRAVEL_MS

    def as_given(self) -> dict[str, object]:
        return {"hover": self.selector}


@dataclass(frozen=True)
class TypeStep:
    selector: str
    text: str

    def duration_ms(self) -> int:
        return TRAVEL_MS + RING_MS + CHAR_MS * len(self.text)

    def as_given(self) -> dict[str, object]:
        return {"type": {"selector": self.selector, "text": self.text}}


@dataclass(frozen=True)
class PressStep:
    key: str

    def duration_ms(self) -> int:
        return 0

    def as_given(self) -> dict[str, object]:
        return {"press": self.key}


@dataclass(frozen=True)
class ScrollStep:
    y: int

    def duration_ms(self) -> int:
        return SCROLL_MS

    def as_given(self) -> dict[str, object]:
        return {"scroll": {"y": self.y}}


@dataclass(frozen=True)
class CaptionStep:
    text: str

    def duration_ms(self) -> int:
        return 0

    def as_given(self) -> dict[str, object]:
        return {"caption": self.text}


Step = WaitStep | ClickStep | HoverStep | TypeStep | PressStep | ScrollStep | CaptionStep
SELECTOR_STEP_TYPES = (ClickStep, HoverStep, TypeStep)


@dataclass(frozen=True)
class StepTiming:
    """One step's place on the timeline."""

    step: Step
    index: int
    start_ms: int
    end_ms: int


@dataclass(frozen=True)
class RecordScript:
    """A parsed script with its resolved timeline."""

    url: str
    viewport: tuple[int, int]
    scale: int
    fps: int
    pointer: PointerSpec | None
    captions: CaptionsSpec
    export: Export | None
    steps: tuple[Step, ...]
    timings: tuple[StepTiming, ...]
    script_ms: int
    total_ms: int

    def frame_period_ms(self) -> float:
        """The fixed interval between frames on the recording clock."""
        return 1000.0 / self.fps

    def frame_times_ms(self) -> tuple[float, ...]:
        """Every frame time: multiples of the period up to and including the
        timeline's end when it lands on one, from zero."""
        count = self.total_ms * self.fps // 1000 + 1
        period = self.frame_period_ms()
        return tuple(index * period for index in range(count))

    def deadline_seconds(self) -> int:
        """The whole recording's overall deadline: scripted duration plus 60 s."""
        return -(-(self.script_ms + DEADLINE_MARGIN_SECONDS * 1000) // 1000)


def ease_in_out(fraction: float) -> float:
    """The pointer travel's ease in-out: the smoothstep curve on [0, 1]."""
    clamped = min(1.0, max(0.0, fraction))
    return clamped * clamped * (3.0 - 2.0 * clamped)


_TOP_FIELDS = {
    "version",
    "url",
    "steps",
    "viewport",
    "scale",
    "fps",
    "pointer",
    "captions",
    "export",
}
_STEP_KINDS = ("wait", "click", "hover", "type", "press", "scroll", "caption")


def _bounded_integer(value: object, path: str, low: int, high: int) -> int:
    if type(value) is not int or not low <= value <= high:
        raise RecordError(f"{path} must be an integer from {low} through {high}")
    return value


def _nonempty_string(value: object, path: str) -> str:
    if not isinstance(value, str) or not value:
        raise RecordError(f"{path} must be a nonempty string")
    return value


def _object(value: object, path: str) -> dict:
    if not isinstance(value, dict):
        raise RecordError(f"{path} must be a JSON object")
    return value


def _parse_viewport(value: object, label: str) -> tuple[int, int]:
    path = f"{label}.viewport"
    if not isinstance(value, list) or len(value) != 2:
        raise RecordError(f"{path} must be [WIDTH, HEIGHT]")
    width = _bounded_integer(value[0], f"{path}[0]", MIN_VIEWPORT_SIDE, MAX_VIEWPORT_SIDE)
    height = _bounded_integer(value[1], f"{path}[1]", MIN_VIEWPORT_SIDE, MAX_VIEWPORT_SIDE)
    return width, height


def _parse_pointer(value: object, label: str) -> PointerSpec:
    path = f"{label}.pointer"
    raw = _object(value, path)
    if set(raw) != {"color", "diameter"}:
        raise RecordError(f"{path} must have exactly color and diameter")
    try:
        color = parse_hex_color(raw["color"], f"{path}.color")
    except RecipeError as exc:
        raise RecordError(str(exc)) from exc
    diameter = _bounded_integer(
        raw["diameter"], f"{path}.diameter", MIN_POINTER_DIAMETER, MAX_POINTER_DIAMETER
    )
    return PointerSpec(color=color, diameter=diameter)


def _parse_captions(value: object, label: str) -> CaptionsSpec:
    path = f"{label}.captions"
    raw = _object(value, path)
    extras = raw.keys() - {"font", "size", "color", "plate"}
    if extras:
        raise RecordError(f"{path} has unknown fields: {sorted(extras)}")
    font = raw.get("font", DEFAULT_CAPTION_FONT)
    if not isinstance(font, str) or font not in FONTS:
        raise RecordError(f"{path}.font must be one of {sorted(FONTS)}")
    size = _bounded_integer(
        raw.get("size", DEFAULT_CAPTION_SIZE), f"{path}.size", MIN_CAPTION_SIZE, MAX_CAPTION_SIZE
    )
    try:
        color = parse_hex_color(raw.get("color", DEFAULT_CAPTION_COLOR), f"{path}.color")
        plate = parse_hex_color(raw.get("plate", DEFAULT_CAPTION_PLATE), f"{path}.plate")
    except RecipeError as exc:
        raise RecordError(str(exc)) from exc
    return CaptionsSpec(font=font, size=size, color=color, plate=plate)


def _parse_export(value: object, label: str) -> Export:
    try:
        export = parse_export(value)
    except RecipeError as exc:
        raise RecordError(str(exc)) from exc
    if export.scale is not None:
        raise RecordError(f"{label}.export.scale is not accepted by record; use max_width")
    return export


def _parse_step(value: object, path: str) -> Step:
    raw = _object(value, path)
    if not raw or len(raw) > 1:
        kinds = ", ".join(_STEP_KINDS)
        raise RecordError(f"{path} must be an object with exactly one key, one of {kinds}")
    kind, body = next(iter(raw.items()))
    if kind == "wait":
        return WaitStep(_bounded_integer(body, f"{path}.wait", MIN_WAIT_MS, MAX_WAIT_MS))
    if kind in ("click", "hover"):
        return (ClickStep if kind == "click" else HoverStep)(
            _nonempty_string(body, f"{path}.{kind}")
        )
    if kind == "type":
        fields = _object(body, f"{path}.type")
        if set(fields) != {"selector", "text"}:
            raise RecordError(f"{path}.type must have exactly selector and text")
        text = fields["text"]
        if not isinstance(text, str) or not 1 <= len(text) <= MAX_TYPE_CHARS:
            raise RecordError(
                f"{path}.type.text must be a string of 1 through {MAX_TYPE_CHARS} characters"
            )
        return TypeStep(
            selector=_nonempty_string(fields["selector"], f"{path}.type.selector"), text=text
        )
    if kind == "press":
        if not isinstance(body, str) or body not in KEY_CODES:
            raise RecordError(f"{path}.press must be one of {sorted(KEY_CODES)}")
        return PressStep(body)
    if kind == "scroll":
        fields = _object(body, f"{path}.scroll")
        if set(fields) != {"y"}:
            raise RecordError(f"{path}.scroll must have exactly y")
        return ScrollStep(
            _bounded_integer(fields["y"], f"{path}.scroll.y", MIN_SCROLL_Y, MAX_SCROLL_Y)
        )
    if kind == "caption":
        if not isinstance(body, str) or len(body) > MAX_CAPTION_CHARS:
            raise RecordError(
                f"{path}.caption must be a string of at most {MAX_CAPTION_CHARS} characters"
            )
        return CaptionStep(body)
    raise RecordError(f"{path} has an unknown step kind: {kind}")


def _check_caption_widths(script: RecordScript, label: str) -> None:
    """Reject a caption wider than 90 percent of the frame, before recording.

    The measurement uses the bundled font at the caption size times the
    scale, against the native frame width (viewport times scale), because
    both the glyphs and the limit are painted at device pixels.
    """
    font = load_font(script.captions.font, script.captions.size * script.scale, CAPTION_WEIGHT)
    limit = script.viewport[0] * script.scale * CAPTION_WIDTH_FRACTION
    for timing in script.timings:
        step = timing.step
        if isinstance(step, CaptionStep) and step.text and font.getlength(step.text) > limit:
            raise RecordError(
                f"{label}.steps[{timing.index}].caption is wider than "
                f"{CAPTION_WIDTH_FRACTION:.0%} of the frame width at the caption size"
            )


def parse_script(data: bytes, label: str = "script") -> RecordScript:
    """Decode and parse one record script into its resolved timeline."""
    try:
        value = decode_bounded_json(data, label, SCRIPT_LIMIT_BYTES)
    except RecipeError as exc:
        raise RecordError(str(exc)) from exc
    if not isinstance(value, dict):
        raise RecordError(f"{label} must be a JSON object")
    extras = value.keys() - _TOP_FIELDS
    if extras:
        raise RecordError(f"{label} has unknown fields: {sorted(extras)}")
    missing = {"version", "url", "steps"} - value.keys()
    if missing:
        raise RecordError(f"{label} is missing required fields: {sorted(missing)}")
    version = value["version"]
    if type(version) is not int or version != 1:
        raise RecordError(f"{label}.version must be 1")
    url = _nonempty_string(value["url"], f"{label}.url")
    if not url_scheme_allowed(url):
        raise RecordError(f"{label}.url must start with http://, https:// or file://")
    viewport = (
        _parse_viewport(value["viewport"], label) if "viewport" in value else DEFAULT_VIEWPORT
    )
    scale = _bounded_integer(value.get("scale", 1), f"{label}.scale", MIN_SCALE, MAX_SCALE)
    fps = _bounded_integer(value.get("fps", DEFAULT_FPS), f"{label}.fps", MIN_FPS, MAX_FPS)
    pointer = _parse_pointer(value["pointer"], label) if "pointer" in value else None
    captions = (
        _parse_captions(value["captions"], label)
        if "captions" in value
        else CaptionsSpec(
            font=DEFAULT_CAPTION_FONT,
            size=DEFAULT_CAPTION_SIZE,
            color=DEFAULT_CAPTION_COLOR,
            plate=DEFAULT_CAPTION_PLATE,
        )
    )
    export = _parse_export(value["export"], label) if "export" in value else None
    raw_steps = value["steps"]
    if not isinstance(raw_steps, list) or not MIN_STEPS <= len(raw_steps) <= MAX_STEPS:
        raise RecordError(
            f"{label}.steps must be an array of {MIN_STEPS} through {MAX_STEPS} steps"
        )
    steps = tuple(
        _parse_step(step, f"{label}.steps[{index}]") for index, step in enumerate(raw_steps)
    )
    timings: list[StepTiming] = []
    start = 0
    for index, step in enumerate(steps):
        duration = step.duration_ms()
        timings.append(StepTiming(step=step, index=index, start_ms=start, end_ms=start + duration))
        start += duration
    if start > MAX_SCRIPT_MS:
        raise RecordError(
            f"{label}: the scripted duration {start} ms exceeds the {MAX_SCRIPT_MS} ms limit"
        )
    script = RecordScript(
        url=url,
        viewport=viewport,
        scale=scale,
        fps=fps,
        pointer=pointer,
        captions=captions,
        export=export,
        steps=steps,
        timings=tuple(timings),
        script_ms=start,
        total_ms=start + TAIL_MS,
    )
    _check_caption_widths(script, label)
    return script


__all__ = [
    "CAPTION_WEIGHT",
    "KEY_CODES",
    "RecordEnvironmentError",
    "RecordError",
    "RecordScript",
    "parse_script",
    "ease_in_out",
]
