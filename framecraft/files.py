"""Exclusive file reservations with rollback limited to files this call owns."""

from __future__ import annotations

import os
import tempfile
from collections.abc import Iterator
from contextlib import ExitStack, contextmanager
from pathlib import Path
from typing import BinaryIO


@contextmanager
def new_files(*paths: Path) -> Iterator[tuple[BinaryIO, ...]]:
    """Reserve new paths without following symlinks, and remove owned files on failure.

    Publication is not crash-atomic. Callers finish all writes within the context.
    No deterministic staging paths or pre-existing directory entries are touched.
    """
    owned: list[tuple[Path, os.stat_result]] = []
    completed = False
    try:
        with ExitStack() as stack:
            streams = []
            for path in paths:
                stream = path.open("x+b")
                owned.append((path, os.fstat(stream.fileno())))
                stack.enter_context(stream)
                streams.append(stream)
            yield tuple(streams)
        completed = True
    finally:
        if not completed:
            for path, identity in reversed(owned):
                try:
                    current = path.lstat()
                except FileNotFoundError:
                    continue
                # A competing invocation cannot acquire our reserved entry. If an
                # external actor replaced it, that replacement does not belong to us.
                if (current.st_dev, current.st_ino) == (identity.st_dev, identity.st_ino):
                    path.unlink()


def _default_file_mode() -> int:
    """The mode a plain `open` would create, so replaced files match new ones.

    The umask is read by setting it and putting it straight back; the CLI
    is single-threaded, so no other thread can observe the window.
    """
    current = os.umask(0o022)
    os.umask(current)
    return 0o666 & ~current


@contextmanager
def replaced_files(*paths: Path) -> Iterator[tuple[BinaryIO, ...]]:
    """Write to sibling temporaries and replace each target only on success.

    Each target is written through a sibling temporary file with an
    unpredictable name, so a failed write never truncates the file that is
    already there. The temporaries become the targets with one `os.replace`
    each, after every stream is written and closed. A failure removes the
    temporaries and leaves the existing files untouched.

    Publication is not crash-atomic across several targets: a crash between
    two replacements leaves the first one published and the second one
    untouched.
    """
    temporaries: list[tuple[Path, Path]] = []
    completed = False
    try:
        with ExitStack() as stack:
            streams = []
            for path in paths:
                handle, name = tempfile.mkstemp(dir=path.parent, prefix=".framecraft-")
                temporary = Path(name)
                stream = os.fdopen(handle, "w+b")
                os.chmod(temporary, _default_file_mode())
                stack.enter_context(stream)
                temporaries.append((path, temporary))
                streams.append(stream)
            yield tuple(streams)
            for stream in streams:
                stream.flush()
        for path, temporary in temporaries:
            os.replace(temporary, path)
        completed = True
    finally:
        if not completed:
            for _, temporary in temporaries:
                try:
                    temporary.unlink()
                except FileNotFoundError:
                    pass
