"""The recording's output formats and its render-style publication door.

Three formats leave this module. WebP and GIF encode in memory from the
finished frames through Pillow; mp4 pipes the frames as PNG into ffmpeg
while the recording runs, H.264 ``yuv420p`` at a constant frame rate with
the CRF mapped from the export quality and even dimensions. Publication is
the same door render uses: the output and its paired report are reserved
exclusively as new paths, or written through sibling temporaries and
replaced only after every write succeeded when ``--force`` was passed, and
the output digest is taken from the bytes on disk.
"""

from __future__ import annotations

import hashlib
import io
import json
import os
import shutil
import subprocess
import tempfile
from collections.abc import Callable
from contextlib import AbstractContextManager
from pathlib import Path
from typing import BinaryIO

from PIL import Image

from ..files import new_files, replaced_files
from .script import RecordEnvironmentError, RecordError

# The default lossy quality for the formats that have one.
DEFAULT_QUALITY = 80
# The GIF palette's colour count.
GIF_COLOURS = 255
# The ffmpeg override, mirroring FRAMECRAFT_CHROME.
_FFMPEG_VARIABLE = "FRAMECRAFT_FFMPEG"


def discover_ffmpeg() -> str:
    """FRAMECRAFT_FFMPEG when it names a file, else ffmpeg on PATH."""
    candidate = os.environ.get(_FFMPEG_VARIABLE)
    if candidate:
        if Path(candidate).exists():
            return candidate
        raise RecordEnvironmentError(f"ffmpeg was not found at {candidate}")
    found = shutil.which("ffmpeg")
    if found:
        return found
    raise RecordEnvironmentError(
        "ffmpeg was not found; install it or set FRAMECRAFT_FFMPEG for .mp4 recordings"
    )


def crf_from_quality(quality: int) -> int:
    """The x264 CRF the export quality maps to."""
    return round(51 - quality * 0.33)


def write_webp(frames: list[bytes], stream: BinaryIO, fps: int, quality: int) -> None:
    """One animated WebP: per-frame duration, looped, at the given quality."""
    duration = 1000.0 / fps
    with Image.open(io.BytesIO(frames[0])) as first:
        base = first.convert("RGB")
    rest = []
    try:
        for frame in frames[1:]:
            image = Image.open(io.BytesIO(frame))
            rest.append(image.convert("RGB"))
            image.close()
        base.save(
            stream,
            format="WEBP",
            save_all=True,
            append_images=rest,
            duration=duration,
            loop=0,
            quality=quality,
            method=4,
        )
    finally:
        base.close()
        for image in rest:
            image.close()


def write_gif(frames: list[bytes], stream: BinaryIO, fps: int) -> None:
    """One animated GIF: a single adaptive palette built from every frame.

    Every frame is quantized without dithering onto one 255-colour adaptive
    palette computed from the whole recording, so flat page colours stay
    exact and the animation carries one palette, not one per frame.
    """
    duration = 1000.0 / fps
    images = []
    try:
        for frame in frames:
            image = Image.open(io.BytesIO(frame))
            images.append(image.convert("RGB"))
            image.close()
        width, height = images[0].size
        with Image.new("RGB", (width, height * len(images))) as builder:
            for index, image in enumerate(images):
                builder.paste(image, (0, index * height))
            palette = builder.quantize(colors=GIF_COLOURS, method=Image.Quantize.MEDIANCUT)
        try:
            quantized = [
                image.quantize(palette=palette, dither=Image.Dither.NONE) for image in images
            ]
            quantized[0].save(
                stream,
                format="GIF",
                save_all=True,
                append_images=quantized[1:],
                duration=duration,
                loop=0,
                disposal=1,
                optimize=True,
            )
        finally:
            for image in quantized:
                image.close()
    finally:
        for image in images:
            image.close()


class Mp4Writer:
    """The ffmpeg pipeline frames are piped into while the recording runs."""

    def __init__(self, ffmpeg: str, fps: int, size: tuple[int, int], quality: int) -> None:
        width, height = size
        # yuv420p needs even dimensions; crop one pixel where they are odd.
        even_width = width - (width % 2)
        even_height = height - (height % 2)
        arguments = [
            ffmpeg,
            "-hide_banner",
            "-loglevel",
            "error",
            "-y",
            "-f",
            "image2pipe",
            "-framerate",
            str(fps),
            "-i",
            "-",
            "-an",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            "-crf",
            str(crf_from_quality(quality)),
        ]
        if (even_width, even_height) != (width, height):
            arguments += ["-vf", f"crop={even_width}:{even_height}:0:0"]
        self.size = (even_width, even_height)
        self._handle, self._path = tempfile.mkstemp(prefix="framecraft-record-", suffix=".mp4")
        arguments.append(self._path)
        self._errors = tempfile.TemporaryFile()
        self.process = subprocess.Popen(
            arguments,
            stdin=subprocess.PIPE,
            stdout=subprocess.DEVNULL,
            stderr=self._errors,
        )

    def write(self, frame: bytes) -> None:
        """Pipe one finished frame, as PNG bytes, into the encoder."""
        assert self.process.stdin is not None
        self.process.stdin.write(frame)

    def finish(self) -> bytes:
        """Close the pipe, wait for the encoder and read the finished file."""
        assert self.process.stdin is not None
        try:
            self.process.stdin.close()
        except OSError:
            pass
        code = self.process.wait()
        self._errors.seek(0)
        message = self._errors.read().decode("utf-8", "replace").strip()
        self._errors.close()
        try:
            if code != 0:
                raise RecordEnvironmentError(
                    f"ffmpeg failed with exit code {code}: {message or 'no diagnostics'}"
                )
            with open(self._path, "rb") as stream:
                return stream.read()
        finally:
            os.close(self._handle)
            try:
                os.unlink(self._path)
            except OSError:
                pass

    def abort(self) -> None:
        """Stop the encoder without waiting for its output; recording failed."""
        assert self.process.stdin is not None
        try:
            self.process.stdin.close()
        except OSError:
            pass
        if self.process.poll() is None:
            self.process.kill()
            self.process.wait()
        self._errors.close()
        os.close(self._handle)
        try:
            os.unlink(self._path)
        except OSError:
            pass


def publish(
    output: Path,
    report_path: Path,
    force: bool,
    write_animation: Callable[[BinaryIO], None],
    build_report: Callable[[str], dict],
) -> dict:
    """Write one recording and its paired report: the shared publication door."""
    files: AbstractContextManager[tuple[BinaryIO, ...]] = (
        replaced_files(output, report_path) if force else new_files(output, report_path)
    )
    try:
        with files as (output_stream, report_stream):
            write_animation(output_stream)
            output_stream.flush()
            output_stream.seek(0)
            output_sha = hashlib.file_digest(output_stream, "sha256").hexdigest()
            report = build_report(output_sha)
            report_stream.write((json.dumps(report, indent=2) + "\n").encode("utf-8"))
    except FileExistsError as exc:
        raise RecordError(
            f"output or report already exists (pass --force to replace it): {exc.filename}"
        ) from exc
    except OSError as exc:
        raise RecordError(f"cannot write output/report: {exc}") from exc
    return report


__all__ = [
    "DEFAULT_QUALITY",
    "Mp4Writer",
    "crf_from_quality",
    "discover_ffmpeg",
    "publish",
    "write_gif",
    "write_webp",
]
