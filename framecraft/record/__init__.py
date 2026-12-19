"""The record command: a scripted page session recorded to a short animation.

``framecraft record`` plays a strict JSON script against a private headless
Chrome and writes an animated ``.webp``, ``.gif`` or ``.mp4`` with a paired
report. The package keeps the four pieces the contract names: ``script.py``
(strict parsing and the timeline, pure and unit-testable), ``recorder.py``
(the Chrome session that plays a script on the fixed frame clock),
``overlay.py`` (the pointer and caption drawing) and ``encode.py`` (the three
output formats and the render-style publication door).
"""

from __future__ import annotations

from .recorder import RecordEnvironmentError, RecordError, record_media

__all__ = ["RecordEnvironmentError", "RecordError", "record_media"]
