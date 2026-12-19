"""Expand an inner scroll container so one capture holds all of its content.

Many pages never scroll the document: the page is a fixed shell and one
panel inside it scrolls, a chat log, a settings list, a table. For such a
page a full-page capture returns one screenful, because the document is
no taller than the viewport. ``framecraft capture --expand CSS`` lays the
page out so the first element matching ``CSS`` shows all of its vertical
content, then takes one screenshot of the whole document.

The procedure has two methods. The viewport method raises the emulated
viewport height by the element's overflow, which grows a panel whose size
follows the viewport, such as an app shell's flexible grid row. The style
method sets ``height: auto``, ``max-height: none`` and ``overflow:
visible`` as inline important styles on the element, which opens a box
that has a fixed height of its own. The viewport method runs first and
the style method runs when the viewport did not move the element.

Everything here uses the standard library only, and reaches the browser
over the same debugging pipe capture already uses. The page scripts this
module evaluates each carry a first line ``const E = <JSON selector>;``
and a second line ``const OP = "<name>";``, which is how the capture
stub in the test suite recognises them.
"""

from __future__ import annotations

import json
import math
from dataclasses import dataclass

from .cdp import CdpConnection
from .schema import MAX_PIXELS

# At most four viewport rounds per element, and at most two passes over
# the chain: expanding an inner element can make an outer one overflow.
MAX_VIEWPORT_ROUNDS = 4
MAX_PASSES = 2
# An element needs nothing when it overflows by a pixel or less.
EXTRA_TOLERANCE = 1
# The methods in the order the record lists them.
METHOD_ORDER = ("viewport", "style")


class ExpandError(ValueError):
    """The expansion failed for a user-visible reason (exit 2)."""


class ExpandEnvironmentError(RuntimeError):
    """The expansion failed because of the browser or the page (exit 4)."""


@dataclass(frozen=True)
class ExpandOutcome:
    """What the procedure did: the methods that changed the target, and the height."""

    methods: tuple[str, ...]
    viewport_height: int


_CHAIN_SCRIPT = """
return (() => {
  const target = document.querySelector(E);
  if (!target) { return JSON.stringify({found: false}); }
  const measure = (el) => {
    const style = getComputedStyle(el);
    const rect = el.getBoundingClientRect();
    return {
      extra: el.scrollHeight - el.clientHeight,
      client_height: el.clientHeight,
      scroll_height: el.scrollHeight,
      bottom: rect.bottom,
      overflow_y: style.overflowY
    };
  };
  const elements = [];
  const chain = [];
  const add = (el) => {
    elements.push(el);
    chain.push(Object.assign({index: elements.length - 1}, measure(el)));
  };
  add(target);
  let el = target.parentElement;
  while (el && el.tagName !== 'HTML') {
    const info = measure(el);
    if (info.overflow_y !== 'visible' && info.extra > 1) { add(el); }
    el = el.parentElement;
  }
  window.__framecraftExpand = elements;
  return JSON.stringify({found: true, chain: chain});
})();
"""

_MEASURE_SCRIPT = """
return (() => {
  const elements = window.__framecraftExpand || [];
  const el = elements[I];
  if (!el) { return JSON.stringify({missing: true}); }
  const style = getComputedStyle(el);
  const rect = el.getBoundingClientRect();
  return JSON.stringify({
    extra: el.scrollHeight - el.clientHeight,
    client_height: el.clientHeight,
    scroll_height: el.scrollHeight,
    bottom: rect.bottom,
    overflow_y: style.overflowY
  });
})();
"""

_STYLE_SCRIPT = """
return (() => {
  const elements = window.__framecraftExpand || [];
  const el = elements[I];
  if (!el) { return JSON.stringify({missing: true}); }
  el.style.setProperty('height', 'auto', 'important');
  el.style.setProperty('max-height', 'none', 'important');
  el.style.setProperty('overflow', 'visible', 'important');
  return JSON.stringify({styled: true});
})();
"""

_FRAMES_SCRIPT = """
return new Promise((resolve) => requestAnimationFrame(() => requestAnimationFrame(
  () => resolve(JSON.stringify({ok: true})))));
"""

_VERIFY_SCRIPT = """
return (() => {
  const target = document.querySelector(E);
  if (!target) { return JSON.stringify({found: false}); }
  const rect = target.getBoundingClientRect();
  const ancestors = [];
  let el = target.parentElement;
  while (el) {
    const style = getComputedStyle(el);
    if (style.overflowY !== 'visible') {
      const r = el.getBoundingClientRect();
      const border = parseFloat(style.borderTopWidth) || 0;
      ancestors.push({bottom: r.top + border + el.clientHeight});
    }
    el = el.parentElement;
  }
  return JSON.stringify({
    found: true,
    extra: target.scrollHeight - target.clientHeight,
    bottom: rect.bottom,
    ancestors: ancestors
  });
})();
"""


def _script(selector: str, op: str, body: str, index: int | None = None) -> str:
    """One page script, with the selector and the operation name on top.

    The script is a function body rather than a whole program: the client
    evaluates it inside a function of its own, so the two ``const`` lines
    do not collide with the ones the previous script declared.
    """
    head = f'const E = {json.dumps(selector)};\nconst OP = "{op}";\n'
    if index is not None:
        head += f"const I = {index};\n"
    return head + body


def _evaluate(session: CdpConnection, session_id: str, expression: str) -> str:
    """One Runtime.evaluate whose answer is a JSON string."""
    reply = session.call(
        "Runtime.evaluate",
        {
            "expression": f"(() => {{\n{expression}\n}})()",
            "returnByValue": True,
            "awaitPromise": True,
        },
        session=session_id,
    )
    if reply.get("exceptionDetails"):
        details = reply["exceptionDetails"]
        text = details.get("text") if isinstance(details, dict) else None
        raise ExpandEnvironmentError(f"the expand script failed in the page: {text}")
    value = (reply.get("result") or {}).get("value")
    if not isinstance(value, str):
        raise ExpandEnvironmentError("the expand script returned no value")
    return value


def _json(value: str) -> dict:
    """One page script's answer, decoded and shape checked."""
    try:
        data = json.loads(value)
    except ValueError as exc:
        raise ExpandEnvironmentError(f"the expand script returned malformed data: {exc}") from exc
    if not isinstance(data, dict):
        raise ExpandEnvironmentError("the expand script returned malformed data")
    return data


def _number(data: dict, name: str) -> float:
    """One numeric field of a page answer, checked."""
    value = data.get(name)
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ExpandEnvironmentError(f"the expand script returned no {name}")
    return float(value)


def _chain(session: CdpConnection, session_id: str, selector: str) -> list[dict]:
    """The expand chain: the target, then each ancestor that scrolls.

    An ancestor joins the chain when its computed ``overflow-y`` is not
    ``visible`` and it overflows by more than a pixel. The chain is
    returned innermost first.
    """
    data = _json(_evaluate(session, session_id, _script(selector, "chain", _CHAIN_SCRIPT)))
    if not data.get("found"):
        raise ExpandError(f"--expand selector matches nothing: {selector}")
    chain = data.get("chain")
    if not isinstance(chain, list):
        raise ExpandEnvironmentError("the expand script returned no chain")
    members = []
    for member in chain:
        if not isinstance(member, dict):
            raise ExpandEnvironmentError("the expand script returned a malformed chain")
        members.append(
            {
                "index": int(_number(member, "index")),
                "extra": _number(member, "extra"),
                "client_height": _number(member, "client_height"),
            }
        )
    return members


def _measure(session: CdpConnection, session_id: str, selector: str, index: int) -> dict:
    """One chain member's own numbers, measured again."""
    data = _json(
        _evaluate(session, session_id, _script(selector, "measure", _MEASURE_SCRIPT, index))
    )
    if data.get("missing"):
        raise ExpandEnvironmentError("the expand script lost the element")
    return {
        "extra": _number(data, "extra"),
        "client_height": _number(data, "client_height"),
    }


def _wait_frames(session: CdpConnection, session_id: str, selector: str) -> None:
    """Wait two animation frames, so the page has laid the change out."""
    _evaluate(session, session_id, _script(selector, "frames", _FRAMES_SCRIPT))


def _set_metrics(
    session: CdpConnection, session_id: str, width: int, height: int, scale: int
) -> None:
    """Emulate the viewport at the given size."""
    session.call(
        "Emulation.setDeviceMetricsOverride",
        {"width": width, "height": height, "deviceScaleFactor": scale, "mobile": False},
        session=session_id,
    )


def _check_pixels(width: int, height: int, scale: int) -> None:
    """The expanded viewport must stay inside the pixel admission limit."""
    if width * height * scale * scale > MAX_PIXELS:
        raise ExpandError(f"the expanded page exceeds the {MAX_PIXELS} pixel admission limit")


def _expand_member(
    session: CdpConnection,
    session_id: str,
    selector: str,
    index: int,
    width: int,
    viewport_height: int,
    scale: int,
    methods: set[str],
) -> int:
    """Expand one chain member, and return the viewport height it left."""
    info = _measure(session, session_id, selector, index)
    extra = info["extra"]
    if extra <= EXTRA_TOLERANCE:
        return viewport_height
    height_before = viewport_height
    grew = False
    for _round in range(MAX_VIEWPORT_ROUNDS):
        # Element heights are whole CSS pixels, but the page answers in
        # JSON numbers; the viewport height must stay an integer.
        new_height = viewport_height + math.ceil(extra)
        _check_pixels(width, new_height, scale)
        _set_metrics(session, session_id, width, new_height, scale)
        viewport_height = new_height
        _wait_frames(session, session_id, selector)
        after = _measure(session, session_id, selector, index)
        if after["client_height"] - info["client_height"] < 1:
            break
        grew = True
        methods.add("viewport")
        info = after
        if info["extra"] <= EXTRA_TOLERANCE:
            return viewport_height
        extra = info["extra"]
    if not grew:
        # The viewport did not move this element, so the growth it caused
        # is undone before the style method opens the element instead.
        _set_metrics(session, session_id, width, height_before, scale)
        viewport_height = height_before
    _evaluate(session, session_id, _script(selector, "style", _STYLE_SCRIPT, index))
    _wait_frames(session, session_id, selector)
    after = _measure(session, session_id, selector, index)
    if after["client_height"] - info["client_height"] >= 1:
        methods.add("style")
    return viewport_height


def _verify(session: CdpConnection, session_id: str, selector: str) -> None:
    """The target must show all of its content and nothing may clip it."""
    data = _json(_evaluate(session, session_id, _script(selector, "verify", _VERIFY_SCRIPT)))
    if not data.get("found"):
        raise ExpandError(f"--expand selector matches nothing: {selector}")
    if _number(data, "extra") > EXTRA_TOLERANCE:
        raise ExpandError(f"--expand could not show the whole container: {selector}")
    bottom = _number(data, "bottom")
    ancestors = data.get("ancestors")
    if not isinstance(ancestors, list):
        raise ExpandEnvironmentError("the expand script returned malformed ancestors")
    for ancestor in ancestors:
        if not isinstance(ancestor, dict):
            raise ExpandEnvironmentError("the expand script returned malformed ancestors")
        if bottom > _number(ancestor, "bottom") + EXTRA_TOLERANCE:
            raise ExpandError(f"--expand could not show the whole container: {selector}")


def expand_container(
    session: CdpConnection,
    session_id: str,
    selector: str,
    width: int,
    height: int,
    scale: int,
) -> ExpandOutcome:
    """Lay the page out so the target shows all of its vertical content."""
    methods: set[str] = set()
    viewport_height = height
    chain = _chain(session, session_id, selector)
    for pass_number in range(MAX_PASSES):
        if pass_number:
            chain = _chain(session, session_id, selector)
            if not any(member["extra"] > EXTRA_TOLERANCE for member in chain):
                break
        for member in chain:
            viewport_height = _expand_member(
                session,
                session_id,
                selector,
                member["index"],
                width,
                viewport_height,
                scale,
                methods,
            )
    _verify(session, session_id, selector)
    return ExpandOutcome(
        methods=tuple(name for name in METHOD_ORDER if name in methods),
        viewport_height=viewport_height,
    )


__all__ = [
    "ExpandEnvironmentError",
    "ExpandError",
    "ExpandOutcome",
    "expand_container",
]
