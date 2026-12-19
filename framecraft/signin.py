"""The signin command: one visible Chrome on a kept profile.

``framecraft signin`` opens an ordinary, visible Chrome window on a profile
directory framecraft keeps, so a person can sign in to a site once; later
``capture --profile`` and ``record --profile`` run headless on that profile
with the sessions it holds. The window is an ordinary browser on purpose:
no headless flag, no debugging pipe, no automation flag, because sites
refuse sign-in to a browser that reports automation.

The command reserves the profile, starts Chrome, and requires Chrome's own
lock to show that this Chrome holds the profile; a Chrome that hands its
window to another, or that a managed policy sends to another directory, is
a failure, not a sign-in. It then waits, with no deadline, for the person
to quit that Chrome (Cmd+Q on macOS) and reports the profile it used.
``Ctrl-C`` stops the Chrome and still exits 0 with the result, as ``edit``
does, and so does ``SIGTERM``, so a backgrounded sign-in never leaves its
Chrome running; stopped before Chrome held the profile, it exits 4.
"""

from __future__ import annotations

import signal
import subprocess
import sys
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path

from .browser import (
    BrowserError,
    discover_chrome,
    prepare_profile,
    profile_not_held,
    reserved_profile,
    url_scheme_allowed,
)

# A person needs time to sign in, so the wait has no deadline. Two things
# are bounded: Chrome takes its profile lock within a fraction of a second
# of starting, so one that has not after this long is on another directory;
# and a Chrome that will not die when stopped is killed after a short wait.
_HOLD_SECONDS = 10.0
_POLL_SECONDS = 0.05
_TERMINATED_SECONDS = 5.0


class SigninError(ValueError):
    """A sign-in request is invalid for a user-visible reason (exit 2)."""


def signin_profile(
    profile_dir: Path, url: str, chrome_path: str | None = None
) -> dict[str, object]:
    """Open one visible Chrome on the kept profile and wait for it to exit.

    The Chrome window is the person's to sign in in; the returned object is
    the shared JSON result naming the profile, whether this call created it
    and the URL it opened.
    """
    if not url_scheme_allowed(url):
        raise SigninError("URL must start with http://, https:// or file://")
    chrome = discover_chrome(chrome_path)
    with _stop_requests() as stopped:
        profile, created = prepare_profile(profile_dir)
        arguments = [
            f"--user-data-dir={profile}",
            "--no-first-run",
            "--no-default-browser-check",
            url,
        ]
        with reserved_profile(profile) as held_by:
            if stopped():
                raise _stopped_early(profile)
            print(
                "framecraft: sign in in the Chrome window, then quit that Chrome "
                "(Cmd+Q on macOS) to finish.",
                file=sys.stderr,
            )
            try:
                child = subprocess.Popen(
                    [chrome, *arguments],
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
            except OSError as exc:
                raise BrowserError(f"cannot launch Chrome: {chrome}: {exc}") from exc
            try:
                code = _wait(child, profile, held_by, stopped)
            finally:
                _stop(child)
    if code:
        raise BrowserError(f"Chrome exited with code {code}")
    return {"profile": str(profile), "created": created, "url": url}


def _stopped_early(profile: Path) -> BrowserError:
    """The failure when a stop arrives before Chrome was seen to hold the profile."""
    return BrowserError(f"signin was stopped before Chrome opened the profile {profile}")


@contextmanager
def _stop_requests() -> Iterator[Callable[[], bool]]:
    """Turn SIGINT and SIGTERM into a flag for as long as the block runs.

    A shell that starts this command in the background leaves SIGINT
    ignored, and SIGTERM would otherwise end it with Chrome still running
    on the profile. The handler only assigns the flag: it raises nothing
    and takes no lock, so a signal can interrupt neither the profile's
    preparation, nor the launch, nor the cleanup, nor an earlier signal's
    handler. Yields the flag's reader.
    """
    requested = False

    def request(signum: int, frame: object) -> None:
        nonlocal requested
        requested = True

    previous = {
        number: signal.signal(number, request) for number in (signal.SIGINT, signal.SIGTERM)
    }
    try:
        yield lambda: requested
    finally:
        for number, handler in previous.items():
            signal.signal(number, handler)


def _wait(
    child: subprocess.Popen[bytes],
    profile: Path,
    held_by: Callable[[int], bool],
    stopped: Callable[[], bool],
) -> int | None:
    """Chrome's exit code once it exits, or ``None`` when a signal ends the wait.

    Each pass reads the lock first, and only while Chrome runs and only
    within ``_HOLD_SECONDS`` of the start: until the lock names the child,
    the child has not shown that it runs on the profile. Exiting 0 before
    that, or outliving the deadline without it, is the failure
    ``profile_not_held`` describes, and a stop request before that is a
    failure too: only a Chrome seen to hold the profile was a sign-in. A
    stop request is read before the exit code, because Ctrl-C reaches
    Chrome as well and its exit would otherwise look like a crash.
    """
    held = False
    hold_by = time.monotonic() + _HOLD_SECONDS
    while True:
        code = child.poll()
        if code is None and not held:
            if time.monotonic() > hold_by:
                raise profile_not_held(profile)
            held = held_by(child.pid)
        if stopped():
            if not held:
                raise _stopped_early(profile)
            return None
        if code is not None:
            if code == 0 and not held:
                raise profile_not_held(profile)
            return code
        time.sleep(_POLL_SECONDS)


def _stop(child: subprocess.Popen[bytes]) -> None:
    """Make sure the Chrome this command started is gone: terminate, then kill."""
    if child.poll() is not None:
        return
    child.terminate()
    try:
        child.wait(timeout=_TERMINATED_SECONDS)
    except subprocess.TimeoutExpired:
        child.kill()
        child.wait()


__all__ = ["SigninError", "signin_profile"]
