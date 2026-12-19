"""A minimal Chrome DevTools Protocol client over the remote-debugging pipe.

The capture command drives a private headless Chrome through exactly the
small slice of CDP it needs: create and attach to a target, enable pages,
set the device metrics, navigate, evaluate one expression, take one PNG
screenshot and close the browser. With ``--remote-debugging-pipe`` the
protocol is JSON objects separated by a single NUL byte, exchanged over
the child's file descriptors 3 (Chrome reads) and 4 (Chrome writes).

Only the standard library is used: two pipes, one NUL byte and one
deadline. The child's pipe ends are duplicated above descriptor 20 before
the child's ``dup2`` so they can never collide with descriptors 3 and 4,
whatever numbers ``os.pipe`` returned. The client starts exactly one
child process and only ever signals that child; it never attaches to,
signals or closes any other Chrome process, and every wait is bounded by
the capture's deadline so a silent browser cannot hang the command.
"""

from __future__ import annotations

import fcntl
import json
import os
import select
import subprocess
import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

# Chrome may need a moment to honour Browser.close before it must be
# signalled; both waits stay generous but finite.
_GRACEFUL_CLOSE_SECONDS = 10.0
_TERMINATED_CLOSE_SECONDS = 5.0


class CdpError(RuntimeError):
    """A Chrome environment failure: missing, exited, errored or timed out."""


@dataclass(frozen=True)
class ChromeProcess:
    """The one child this client owns, with its two protocol descriptors."""

    process: subprocess.Popen[bytes]
    to_chrome: int
    from_chrome: int


def _launch(chrome_path: str, arguments: list[str]) -> ChromeProcess:
    """Start Chrome with descriptors 3 and 4 wired to the protocol pipes."""
    to_read, to_write = os.pipe()
    from_read, from_write = os.pipe()
    child_read = -1
    child_write = -1
    try:
        # Duplicating the child's ends above descriptor 20 keeps them clear
        # of 3 and 4 before the child's dup2, whatever os.pipe returned.
        child_read = fcntl.fcntl(to_read, fcntl.F_DUPFD, 20)
        child_write = fcntl.fcntl(from_write, fcntl.F_DUPFD, 20)

        def child_setup() -> None:
            os.dup2(child_read, 3)
            os.dup2(child_write, 4)
            os.close(child_read)
            os.close(child_write)

        try:
            process = subprocess.Popen(
                [chrome_path, *arguments],
                preexec_fn=child_setup,
                close_fds=False,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        except OSError as exc:
            raise CdpError(f"cannot launch Chrome: {chrome_path}: {exc}") from exc
    finally:
        for descriptor in (child_read, child_write, to_read, from_write):
            if descriptor >= 0:
                try:
                    os.close(descriptor)
                except OSError:
                    pass
    return ChromeProcess(process=process, to_chrome=to_write, from_chrome=from_read)


class CdpConnection:
    """One bounded conversation with the launched Chrome over the pipes."""

    def __init__(self, chrome: ChromeProcess, timeout_seconds: int) -> None:
        self._process = chrome.process
        self._to_chrome = chrome.to_chrome
        self._from_chrome = chrome.from_chrome
        self._timeout_seconds = timeout_seconds
        self._deadline = time.monotonic() + timeout_seconds
        self._buffer = b""
        self._next_id = 0

    def _recv_message(self) -> dict:
        """Read one NUL-separated JSON message, honouring the deadline."""
        while b"\0" not in self._buffer:
            if self._process.poll() is not None:
                raise CdpError(f"Chrome exited early with code {self._process.returncode}")
            remaining = self._deadline - time.monotonic()
            if remaining <= 0:
                raise CdpError(f"browser session timed out after {self._timeout_seconds} seconds")
            ready, _, _ = select.select([self._from_chrome], [], [], remaining)
            if not ready:
                continue
            try:
                chunk = os.read(self._from_chrome, 65536)
            except InterruptedError:
                continue
            if not chunk:
                raise CdpError("Chrome closed the debugging pipe")
            self._buffer += chunk
        raw, self._buffer = self._buffer.split(b"\0", 1)
        try:
            message = json.loads(raw)
        except (ValueError, UnicodeDecodeError) as exc:
            raise CdpError(f"Chrome sent an unreadable protocol message: {exc}") from exc
        if not isinstance(message, dict):
            raise CdpError("Chrome sent an unexpected protocol message")
        return message

    def send(self, method: str, params: dict | None = None, session: str | None = None) -> int:
        """Write one command message; the caller keeps the returned id."""
        self._next_id += 1
        message: dict[str, object] = {"id": self._next_id, "method": method, "params": params or {}}
        if session is not None:
            message["sessionId"] = session
        data = json.dumps(message).encode("utf-8") + b"\0"
        try:
            while data:
                data = data[os.write(self._to_chrome, data) :]
        except OSError as exc:
            raise CdpError(f"cannot talk to Chrome: {method}: {exc}") from exc
        return self._next_id

    def call(self, method: str, params: dict | None = None, session: str | None = None) -> dict:
        """Send one command and wait for its reply, skipping other traffic."""
        message_id = self.send(method, params, session)
        while True:
            reply = self._recv_message()
            if reply.get("id") == message_id:
                if "error" in reply:
                    detail = reply["error"]
                    message = detail.get("message", detail) if isinstance(detail, dict) else detail
                    raise CdpError(f"{method} failed: {message}")
                return reply.get("result") or {}

    def wait_event(self, method: str, session: str | None = None) -> dict:
        """Wait for one protocol event, skipping replies and other events."""
        while True:
            event = self._recv_message()
            if event.get("method") == method and (
                session is None or event.get("sessionId") == session
            ):
                return event

    @property
    def pid(self) -> int:
        """The process id of the one Chrome this connection started."""
        return self._process.pid

    def remaining(self) -> float:
        """Seconds left before the deadline; never negative."""
        return max(0.0, self._deadline - time.monotonic())

    def close(self) -> None:
        """Close the browser and stop the child; only this child is signalled."""
        try:
            self.send("Browser.close")
        except (OSError, CdpError):
            pass
        try:
            self._process.wait(timeout=_GRACEFUL_CLOSE_SECONDS)
        except subprocess.TimeoutExpired:
            self._process.terminate()
            try:
                self._process.wait(timeout=_TERMINATED_CLOSE_SECONDS)
            except subprocess.TimeoutExpired:
                self._process.kill()
                self._process.wait(timeout=_TERMINATED_CLOSE_SECONDS)
        except OSError:
            pass
        for descriptor in (self._to_chrome, self._from_chrome):
            try:
                os.close(descriptor)
            except OSError:
                pass


@contextmanager
def chrome_session(
    chrome_path: str,
    viewport: tuple[int, int],
    scale: int,
    user_data_dir: Path,
    timeout_seconds: int,
) -> Iterator[CdpConnection]:
    """Run one private headless Chrome for the caller's conversation.

    The temporary profile is the caller's to remove; this context manager
    only guarantees the child is terminated on every exit path.
    """
    arguments = [
        "--headless=new",
        "--remote-debugging-pipe",
        f"--user-data-dir={user_data_dir}",
        "--no-first-run",
        "--no-default-browser-check",
        "--hide-scrollbars",
        f"--window-size={viewport[0]},{viewport[1]}",
        f"--force-device-scale-factor={scale}",
        "about:blank",
    ]
    chrome = _launch(chrome_path, arguments)
    connection = CdpConnection(chrome, timeout_seconds)
    try:
        yield connection
    finally:
        connection.close()


__all__ = ["CdpConnection", "CdpError", "ChromeProcess", "chrome_session"]
