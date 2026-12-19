"""Batch rendering: one manifest renders every image of an article.

A batch manifest names finished projects and their outputs; the command
renders each exactly as ``framecraft render`` would, in manifest order,
keeping one entry's failure from stopping the others. The manifest is
validated whole - strict JSON, exact fields, no duplicate outputs, no
duplicate report paths - before the first render starts, so a malformed
manifest never renders anything.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from .project import ProjectError
from .render import RenderError, render_project, resolve_output_format
from .schema import MAX_RECIPE_BYTES, RecipeError, decode_bounded_json

# A manifest is as bounded as a recipe: the same byte ceiling, the same
# strict decode, its own file named in every failure.
MAX_MANIFEST_BYTES = MAX_RECIPE_BYTES
# The most renders one manifest may ask for.
MAX_RENDERS = 200

_MANIFEST_FIELDS = {"version", "renders"}
_ENTRY_FIELDS = {"project", "output"}


class BatchError(RuntimeError):
    """A batch manifest is malformed, or the manifest itself cannot be read."""


@dataclass(frozen=True)
class _Entry:
    """One manifest row, kept as written while rendering the resolved paths."""

    project: str
    output: str


@dataclass(frozen=True)
class BatchOutcome:
    """The manifest-order summary plus the failures, for stdout and stderr."""

    result: dict
    failed: list[dict]


def _report_path(output: Path) -> Path | None:
    """Unsupported formats fail per row and never claim a report."""
    try:
        resolve_output_format(output)
    except RenderError:
        return None
    return output.with_suffix(".report.json")


def render_batch(manifest_path: Path, force: bool = False) -> BatchOutcome:
    """Render every manifest entry; one failure never stops the others."""
    entries = _parse_manifest(manifest_path)
    base = manifest_path.parent
    rendered: list[dict] = []
    failed: list[dict] = []
    for entry in entries:
        try:
            outcome = render_project(base / entry.project, base / entry.output, force=force)
        except (ProjectError, RenderError) as exc:
            failed.append({"project": entry.project, "output": entry.output, "error": str(exc)})
            continue
        report = outcome.result
        rendered.append(
            {
                "project": entry.project,
                "output": entry.output,
                "report": str(Path(entry.output).with_suffix(".report.json")),
                "output_sha256": report["output_sha256"],
                "output_size": report["output_size"],
            }
        )
    return BatchOutcome(result={"rendered": rendered, "failed": failed}, failed=failed)


def _parse_manifest(manifest_path: Path) -> list[_Entry]:
    """Read and validate the manifest completely, before anything renders."""
    label = manifest_path.name
    try:
        with manifest_path.open("rb") as stream:
            data = stream.read(MAX_MANIFEST_BYTES + 1)
    except OSError as exc:
        raise BatchError(f"cannot read {label}: {exc}") from exc
    try:
        value = decode_bounded_json(data, label, MAX_MANIFEST_BYTES)
    except RecipeError as exc:
        raise BatchError(str(exc)) from exc
    if not isinstance(value, dict):
        raise BatchError(f"{label} must be a JSON object")
    extras = value.keys() - _MANIFEST_FIELDS
    if extras:
        raise BatchError(f"{label} has unknown fields: {sorted(extras)}")
    version = value.get("version")
    if type(version) is not int or version != 1:
        raise BatchError("version must be 1")
    rows = value.get("renders")
    if not isinstance(rows, list) or not rows:
        raise BatchError(
            f"renders must be a nonempty array of at most {MAX_RENDERS} render objects"
        )
    if len(rows) > MAX_RENDERS:
        raise BatchError(
            f"renders must be a nonempty array of at most {MAX_RENDERS} render objects"
        )
    entries: list[_Entry] = []
    seen: dict[Path, int] = {}
    seen_reports: dict[Path, int] = {}
    for index, row in enumerate(rows):
        path = f"renders[{index}]"
        if not isinstance(row, dict):
            raise BatchError(f"{path} must be a JSON object")
        extras = row.keys() - _ENTRY_FIELDS
        if extras:
            raise BatchError(f"{path} has unknown fields: {sorted(extras)}")
        project = row.get("project")
        if not isinstance(project, str) or not project:
            raise BatchError(f"{path}.project must be a nonempty string")
        output = row.get("output")
        if not isinstance(output, str) or not output:
            raise BatchError(f"{path}.output must be a nonempty string")
        joined = manifest_path.parent / output
        resolved = joined.resolve()
        if resolved in seen:
            raise BatchError(
                f"{path}.output resolves to the same path as renders[{seen[resolved]}].output"
            )
        seen[resolved] = index
        # Different image formats can still share a single report.
        report = _report_path(joined)
        if report is not None:
            resolved_report = report.resolve()
            if resolved_report in seen_reports:
                raise BatchError(
                    f"{path}.output resolves to the same report path as "
                    f"renders[{seen_reports[resolved_report]}].output"
                )
            seen_reports[resolved_report] = index
        entries.append(_Entry(project=project, output=output))
    return entries
