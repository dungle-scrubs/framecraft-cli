"""Read-only colour facts of the cropped, redacted pane.

One narrow command serves background and accent choices: it verifies the
project exactly as render does, takes the crop the recipe names from the
redacted source (the same redacted pixels every later layer reads), and
summarizes its most common colours. Each channel is quantized to its top 4
bits to bucket near colours together; a bucket's reported hex is the mean
of the pixels it holds, rounded per channel half up. Facts only: no
threshold, no recommendation, no winner. The command writes nothing:
recipe, source and exports stay byte-identical.
"""

from __future__ import annotations

from pathlib import Path

from PIL import Image

from .palette import _relative_luminance
from .project import SOURCE_FILENAME, ProjectError, load_recipe, open_source
from .redactions import apply_redactions

MIN_COUNT = 1
MAX_COUNT = 32
DEFAULT_COUNT = 8
# The outermost ring of the crop the edge summary reads, in pixels.
_EDGE_RING = 4
# How many entries the edge summary keeps.
_EDGE_LIMIT = 4
# Bits kept per channel when bucketing.
_BUCKET_SHIFT = 4


class ColorsError(RuntimeError):
    """A colour-facts request is invalid for a user-visible reason."""


def color_facts(project_dir: Path, count: int = DEFAULT_COUNT) -> dict:
    """Collect deterministic colour facts of the redacted crop; read-only."""
    if type(count) is not int or not MIN_COUNT <= count <= MAX_COUNT:
        raise ColorsError(f"count must be an integer from {MIN_COUNT} through {MAX_COUNT}")
    loaded = load_recipe(project_dir)
    recipe = loaded.recipe
    crop = recipe.crop
    try:
        with (project_dir / SOURCE_FILENAME).open("rb") as source:
            with open_source(source, recipe.source) as opened:
                with opened.image.convert("RGBA") as rgba:
                    # The redactions replace source pixels before the crop,
                    # so the summary reads only redacted pixels, exactly as
                    # the render's backdrop and pane do.
                    apply_redactions(rgba, recipe)
                    with rgba.crop(
                        (crop.x, crop.y, crop.x + crop.width, crop.y + crop.height)
                    ) as pane:
                        with pane.convert("RGB") as rgb:
                            return _facts(rgb, count, recipe.source.sha256, loaded.sha256)
    except OSError as exc:
        raise ProjectError(f"cannot read source: {exc}") from exc


def _facts(pane: Image.Image, count: int, source_sha256: str, recipe_sha256: str) -> dict:
    """Summarize one RGB pane into the settled facts object."""
    width, height = pane.size
    buckets = _BucketCounts()
    edges = _BucketCounts()
    edge_total = 0
    for index, pixel in enumerate(pane.get_flattened_data()):
        x = index % width
        y = index // width
        buckets.add(pixel)
        if x < _EDGE_RING or x >= width - _EDGE_RING or y < _EDGE_RING or y >= height - _EDGE_RING:
            edges.add(pixel)
            edge_total += 1
    return {
        "source_sha256": source_sha256,
        "recipe_sha256": recipe_sha256,
        "scope": "redacted_crop",
        "pixel_count": width * height,
        "colors": buckets.entries(width * height, count),
        "edge_colors": edges.entries(edge_total, _EDGE_LIMIT),
    }


class _BucketCounts:
    """Per-bucket pixel counts and channel sums over a pixel population."""

    def __init__(self) -> None:
        self._data: dict[tuple[int, int, int], list[int]] = {}

    def add(self, pixel: tuple[int, int, int]) -> None:
        key = (
            pixel[0] >> _BUCKET_SHIFT,
            pixel[1] >> _BUCKET_SHIFT,
            pixel[2] >> _BUCKET_SHIFT,
        )
        entry = self._data.get(key)
        if entry is None:
            self._data[key] = [1, pixel[0], pixel[1], pixel[2]]
        else:
            entry[0] += 1
            entry[1] += pixel[0]
            entry[2] += pixel[1]
            entry[3] += pixel[2]

    def entries(self, total: int, limit: int | None = None) -> list[dict[str, object]]:
        """The summary entries: share descending, then hex ascending."""
        summarized: list[tuple[float, dict[str, object]]] = []
        for count, red, green, blue in self._data.values():
            mean = (
                int(red / count + 0.5),
                int(green / count + 0.5),
                int(blue / count + 0.5),
            )
            share = round(count / total, 4)
            summarized.append(
                (
                    share,
                    {
                        "hex": "#{:02X}{:02X}{:02X}".format(*mean),
                        "share": share,
                        "luminance": round(_relative_luminance(mean), 4),
                    },
                )
            )
        summarized.sort(key=lambda item: (-item[0], item[1]["hex"]))
        entries = [entry for _share, entry in summarized]
        return entries if limit is None else entries[:limit]
