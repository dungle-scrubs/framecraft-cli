"""The pieces the browser commands share: discovery, the URL rule, profiles.

``capture`` and ``record`` both drive a private headless Chrome through the
pipe client in ``cdp.py``: capture takes one still screenshot, record plays
a scripted session into frames. Both find Chrome the same way, admit the
same URL schemes, and give the browser a profile: a fresh temporary
directory removed on every exit path by default, or a kept directory a
person signed in to once through ``signin``. Those shared pieces live here
once; each command keeps its own error names, timeline and policy around
them.
"""

from __future__ import annotations

import fcntl
import os
import re
import shutil
import stat
import subprocess
import tempfile
from collections.abc import Callable, Iterator
from contextlib import ExitStack, contextmanager
from pathlib import Path
from urllib.parse import urlsplit

from .cdp import CdpConnection, chrome_session
from .files import new_files

# Chrome discovery, first hit wins: --chrome, the environment, the usual
# macOS applications, then the usual names on PATH.
_ENVIRONMENT_VARIABLE = "FRAMECRAFT_CHROME"
_APPLICATION_CANDIDATES = (
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
    "/Applications/Chromium.app/Contents/MacOS/Chromium",
)
_PATH_CANDIDATES = ("google-chrome", "chromium", "chromium-browser", "chrome")

# The URL schemes the browser commands load.
URL_SCHEMES = ("http", "https", "file")

# A kept profile is a directory carrying this marker with exactly these
# bytes, so a mistaken path (a Chrome data directory, a project) is refused
# instead of quietly filled or emptied.
PROFILE_MARKER = "framecraft-profile.json"
_MARKER_BYTES = b'{"version": 1}\n'
_GITIGNORE_BYTES = b"*\n"
# What signin writes into a profile, in order: the marker comes last.
_PROTECTIONS = ((".gitignore", _GITIGNORE_BYTES), (PROFILE_MARKER, _MARKER_BYTES))

# Chrome holds a profile with a symlink whose target is "<hostname>-<pid>"
# while it runs; a dangling lock is Chrome's own leftover to clear.
_SINGLETON_PID = re.compile(r"-(\d+)$")
# The executable names of a Chrome ("Google Chrome", "chromium-browser"),
# and not of a neighbour such as chromedriver.
_CHROME_NAME = re.compile(r"(google[ -])?chrom(e|ium)\b")


class BrowserError(RuntimeError):
    """A Chrome environment failure: not found, exited, errored or timed out.

    Both browser commands exit 4 on this failure; capture exposes it as
    ``CaptureEnvironmentError`` and record translates it into its own
    environment error.
    """


class ProfileError(ValueError):
    """A profile request the caller got wrong (exit 2 at each command)."""


def discover_chrome(explicit: str | None) -> str:
    """First hit wins, exactly in the documented order."""
    for candidate in (explicit, os.environ.get(_ENVIRONMENT_VARIABLE)):
        if candidate:
            if Path(candidate).exists():
                return candidate
            raise BrowserError(f"Chrome was not found at {candidate}")
    for candidate in _APPLICATION_CANDIDATES:
        if Path(candidate).is_file():
            return candidate
    for name in _PATH_CANDIDATES:
        found = shutil.which(name)
        if found:
            return found
    raise BrowserError("Chrome was not found; pass --chrome PATH or set FRAMECRAFT_CHROME")


def url_scheme_allowed(url: str) -> bool:
    """True for the schemes the browser commands load: http, https and file."""
    try:
        return urlsplit(url).scheme in URL_SCHEMES
    except ValueError:
        return False  # A URL the parser cannot split, such as "ftp://[".


def _holds(profile: Path, name: str, data: bytes) -> bool:
    """Whether the directory holds a regular file ``name`` with exactly ``data``.

    The file is opened without following a symlink and without blocking,
    and read no further than its own length, so a link to another profile's
    file, a FIFO or a large file is simply not the file framecraft wrote.
    """
    try:
        descriptor = os.open(profile / name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError:
        return False
    try:
        if not stat.S_ISREG(os.fstat(descriptor).st_mode):
            return False
        return os.read(descriptor, len(data) + 1) == data
    except OSError:
        return False
    finally:
        os.close(descriptor)


def _resolved(path: Path) -> Path:
    """The absolute profile path; a path that cannot be resolved is the caller's mistake."""
    try:
        return path.resolve()
    except (OSError, RuntimeError) as exc:  # Python 3.11 raises RuntimeError on a symlink loop.
        raise ProfileError(f"cannot resolve the profile path {path}: {exc}") from exc


def prepare_profile(path: Path) -> tuple[Path, bool]:
    """Resolve a profile path, creating or adopting it; report creation.

    Used only by ``signin``. A missing path or an empty directory becomes a
    profile: mode 0700, a ``.gitignore`` holding ``*`` and the marker; a
    failure partway removes the files this call made. A directory that
    already has the marker gets its mode and a missing ``.gitignore`` put
    back. A file at either name that is not what framecraft writes is
    refused, never replaced, and anything else is a ``ProfileError`` too.
    The second value says whether this call wrote the marker.
    """
    profile = _resolved(path)
    try:
        if not profile.is_dir():
            if profile.exists() or profile.is_symlink():
                raise ProfileError(f"{profile} is not a framecraft profile")
            profile.mkdir(parents=True, mode=0o700)
        missing = [(name, data) for name, data in _PROTECTIONS if not _holds(profile, name, data)]
        created = any(name == PROFILE_MARKER for name, _ in missing)
        if created:
            with os.scandir(profile) as entries:
                if next(entries, None) is not None:
                    raise ProfileError(f"{profile} is not a framecraft profile")
        os.chmod(profile, 0o700)
        try:
            with new_files(*(profile / name for name, _ in missing)) as streams:
                for stream, (_, data) in zip(streams, missing, strict=True):
                    stream.write(data)
                    stream.flush()
        except FileExistsError as exc:
            raise ProfileError(
                f"{exc.filename} is not the file framecraft wrote; remove it and run signin again"
            ) from exc
    except OSError as exc:
        raise ProfileError(f"cannot prepare the profile {profile}: {exc}") from exc
    return profile, created


def kept_profile(path: Path) -> Path:
    """The resolved path of a profile ``signin`` made; never creates one.

    The directory must hold the marker, be closed to other users and keep
    its ``.gitignore``, as ``signin`` leaves it: it holds sessions.
    """
    profile = _resolved(path)
    try:
        status = profile.stat()
    except OSError:
        status = None
    if (
        status is None
        or not stat.S_ISDIR(status.st_mode)
        or not _holds(profile, PROFILE_MARKER, _MARKER_BYTES)
    ):
        raise ProfileError(
            f"{profile} is not a framecraft profile; "
            f'create it with "framecraft signin {profile} URL"'
        )
    mode = stat.S_IMODE(status.st_mode)
    if mode & 0o077:
        raise ProfileError(
            f"the profile {profile} is open to other users (mode {mode:04o}); "
            f'run "chmod 700 {profile}"'
        )
    if not _holds(profile, ".gitignore", _GITIGNORE_BYTES):
        ignore = profile / ".gitignore"
        if os.path.lexists(ignore):
            raise ProfileError(
                f"{ignore} is not the file framecraft wrote; "
                f'remove it, then run "framecraft signin {profile} URL"'
            )
        raise ProfileError(
            f"the profile {profile} has lost its .gitignore; "
            f'run "framecraft signin {profile} URL" to put it back'
        )
    return profile


def _lock_owner(profile: Path) -> int | None:
    """The pid Chrome's ``SingletonLock`` in the profile points at, if any."""
    try:
        target = os.readlink(profile / "SingletonLock")
    except OSError:
        return None
    match = _SINGLETON_PID.search(target)
    pid = int(match.group(1)) if match is not None else 0
    return pid or None  # Zero names no process.


def _alive(pid: int) -> bool:
    """Whether a process with this pid exists, whoever owns it."""
    try:
        os.kill(pid, 0)
    except (ProcessLookupError, OverflowError):
        return False  # Gone, or a pid the system cannot have.
    except OSError:
        pass  # Alive, and another user's.
    return True


def _is_running_chrome(pid: int) -> bool:
    """Whether the pid is a live process that is, or may be, a Chrome.

    A crashed Chrome leaves its lock behind and the system reuses the pid,
    so a live pid alone proves nothing. The process's name settles it.
    When ``ps`` cannot say (it is missing, hangs, or lacks ``-p``), only a
    pid that is really gone is ignored; a live one counts as Chrome, so
    the profile is refused rather than shared.
    """
    try:
        listing = subprocess.run(
            ["ps", "-o", "comm=", "-p", str(pid)],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return _alive(pid)
    if listing.returncode != 0:
        return _alive(pid)  # No such process, or a ps that could not look.
    name = Path(listing.stdout.strip()).name.lower()
    return _CHROME_NAME.match(name) is not None


def profile_not_held(profile: Path) -> BrowserError:
    """The failure when the Chrome a command started does not hold the profile.

    ``--user-data-dir`` is a request: a managed Chrome's ``UserDataDir``
    policy overrides it, and a Chrome that finds the profile taken hands
    its window to the holder and exits. Either way the started Chrome runs
    on other sessions, or none, and the command must not go on.
    """
    return BrowserError(
        f"Chrome did not open the profile {profile}; another Chrome may hold it, "
        "or a managed UserDataDir policy may override --user-data-dir"
    )


@contextmanager
def reserved_profile(profile: Path) -> Iterator[Callable[[int], bool]]:
    """Hold a kept profile for one command, from before launch to after exit.

    Two locks are involved. framecraft's own is an exclusive, non-blocking
    ``flock`` on the marker, so two framecraft commands never launch on one
    profile at the same moment; Chrome's ``SingletonLock`` covers a Chrome
    started any other way. A lock left by a Chrome that is gone is ignored;
    Chrome clears it.

    Yields the question the command asks once its Chrome is up: does
    Chrome's lock in the profile name this pid?
    """
    try:
        marker = os.open(profile / PROFILE_MARKER, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError as exc:
        raise BrowserError(f"cannot reserve the profile {profile}: {exc}") from exc
    try:
        try:
            fcntl.flock(marker, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise BrowserError(
                f"the profile {profile} is in use by another framecraft command"
            ) from exc
        pid = _lock_owner(profile)
        if pid is not None and _is_running_chrome(pid):
            raise BrowserError(
                f"the profile {profile} is open in another Chrome (pid {pid}); "
                "quit that Chrome first"
            )
        yield lambda pid: _lock_owner(profile) == pid
    finally:
        os.close(marker)


@contextmanager
def browser_session(
    chrome_path: str,
    viewport: tuple[int, int],
    scale: int,
    kept: Path | None,
    timeout_seconds: int,
) -> Iterator[tuple[CdpConnection, str]]:
    """One headless Chrome for a command, with the browser's product string.

    With ``None`` Chrome runs on a fresh temporary profile, removed on
    every exit path. With the path ``kept_profile`` returned it runs on
    that directory, which is reserved until this Chrome is gone, never
    removed, and shown to be the one this Chrome holds before the caller
    navigates.
    """
    with ExitStack() as stack:
        if kept is None:
            held_by = None
            user_data = Path(
                stack.enter_context(
                    tempfile.TemporaryDirectory(
                        prefix="framecraft-chrome-", ignore_cleanup_errors=True
                    )
                )
            )
        else:
            held_by = stack.enter_context(reserved_profile(kept))
            user_data = kept
        connection = stack.enter_context(
            chrome_session(chrome_path, viewport, scale, user_data, timeout_seconds)
        )
        product = connection.call("Browser.getVersion").get("product", "")
        if held_by is not None and not held_by(connection.pid):
            raise profile_not_held(kept)
        yield connection, product


__all__ = [
    "PROFILE_MARKER",
    "URL_SCHEMES",
    "BrowserError",
    "ProfileError",
    "browser_session",
    "discover_chrome",
    "kept_profile",
    "prepare_profile",
    "profile_not_held",
    "reserved_profile",
    "url_scheme_allowed",
]
