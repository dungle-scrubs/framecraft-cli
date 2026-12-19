"""CLI subprocess tests for the batch command.

A batch manifest renders every project it names, in one call, exactly as
``framecraft render`` would render each entry. The tests cover the
manifest-order summary on stdout, the per-failure stderr lines with exit
code 3, the up-front manifest validation that renders nothing, duplicate
resolved outputs, relative path resolution against the manifest's
directory, and ``--force`` pass-through. A retained baseline pair also
proves this slice keeps ordinary render bytes unchanged.
"""

from __future__ import annotations

import hashlib
import json
import shutil
import tempfile
import unittest
from pathlib import Path

from PIL import Image

from tests.test_cli_subprocess import REPO, _read_json, _run_cli

BASELINE_DIR = REPO / "tests" / "data" / "slice5-baseline"

GOOD_MANIFEST = {
    "version": 1,
    "renders": [
        {"project": "proj-one", "output": "out/one.png"},
        {"project": "proj-two", "output": "out/two.webp"},
    ],
}


def _report_of(output: str) -> str:
    """The report path an as-written output path pairs with."""
    return str(Path(output).with_suffix(".report.json"))


def _make_solid_png(path: Path, width=12, height=8, color=(255, 0, 0)) -> None:
    Image.new("RGB", (width, height), color).save(path, "PNG")


class BatchFixture(unittest.TestCase):
    def setUp(self) -> None:
        self._temp = tempfile.TemporaryDirectory(prefix="framecraft-batch-")
        self.addCleanup(self._temp.cleanup)
        self.tmp = Path(self._temp.name)
        (self.tmp / "out").mkdir()

    def create_project(self, name: str, color) -> Path:
        image = self.tmp / f"{name}.png"
        _make_solid_png(image, color=color)
        project = self.tmp / f"proj-{name}"
        result = _run_cli(
            "create", str(image), str(project), "--brief", f"{name} brief", cwd=self.tmp
        )
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        return project

    def write_manifest(self, manifest: dict | str, name: str = "batch.json") -> Path:
        path = self.tmp / name
        if isinstance(manifest, str):
            path.write_text(manifest)
        else:
            path.write_text(json.dumps(manifest))
        return path

    def run_batch(self, manifest: Path, *extra: str, cwd: Path | None = None):
        return _run_cli("batch", str(manifest), *extra, cwd=cwd or self.tmp)

    def outputs(self) -> list[str]:
        return sorted(entry.name for entry in (self.tmp / "out").iterdir())


class TestBatchSuccess(BatchFixture):
    def test_two_projects_render_in_manifest_order(self) -> None:
        self.create_project("one", (255, 0, 0))
        self.create_project("two", (0, 0, 255))
        manifest = self.write_manifest(GOOD_MANIFEST)
        result = self.run_batch(manifest)
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        self.assertEqual(result.stderr, "")
        summary = json.loads(result.stdout)
        self.assertEqual(
            [entry["project"] for entry in summary["rendered"]], ["proj-one", "proj-two"]
        )
        self.assertEqual(summary["failed"], [])
        for entry, expected in zip(
            summary["rendered"], ("out/one.png", "out/two.webp"), strict=True
        ):
            self.assertEqual(entry["output"], expected)
            self.assertEqual(entry["report"], _report_of(expected))
            output = self.tmp / expected
            self.assertTrue(output.is_file())
            self.assertTrue((self.tmp / entry["report"]).is_file())
            digest = hashlib.sha256(output.read_bytes()).hexdigest()
            self.assertEqual(entry["output_sha256"], digest)
            with Image.open(output) as image:
                self.assertEqual(entry["output_size"], [image.width, image.height])

    def test_batch_renders_exactly_what_render_renders(self) -> None:
        self.create_project("one", (10, 200, 30))
        direct = self.tmp / "out" / "direct.png"
        result = _run_cli("render", str(self.tmp / "proj-one"), str(direct), cwd=self.tmp)
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        manifest = self.write_manifest(
            {"version": 1, "renders": [{"project": "proj-one", "output": "out/batch.png"}]}
        )
        result = self.run_batch(manifest)
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        self.assertEqual((self.tmp / "out" / "batch.png").read_bytes(), direct.read_bytes())
        self.assertEqual(
            (self.tmp / "out" / "batch.report.json").read_bytes(),
            (self.tmp / "out" / "direct.report.json").read_bytes(),
        )


class TestBatchFailures(BatchFixture):
    def test_one_failure_does_not_stop_the_others(self) -> None:
        self.create_project("one", (255, 0, 0))
        broken = self.create_project("two", (0, 0, 255))
        self.create_project("three", (0, 255, 0))
        (broken / "source").write_bytes(b"tampered")
        manifest = self.write_manifest(
            {
                "version": 1,
                "renders": [
                    {"project": "proj-one", "output": "out/one.png"},
                    {"project": "proj-two", "output": "out/two.png"},
                    {"project": "proj-three", "output": "out/three.png"},
                ],
            }
        )
        result = self.run_batch(manifest)
        self.assertEqual(result.returncode, 3)
        summary = json.loads(result.stdout)
        self.assertEqual(
            [entry["project"] for entry in summary["rendered"]],
            ["proj-one", "proj-three"],
        )
        self.assertEqual(len(summary["failed"]), 1)
        failure = summary["failed"][0]
        self.assertEqual(failure["project"], "proj-two")
        self.assertEqual(failure["output"], "out/two.png")
        self.assertIn("integrity", failure["error"])
        self.assertEqual(result.stderr.strip(), f"framecraft: proj-two: {failure['error']}")
        self.assertTrue((self.tmp / "out" / "one.png").is_file())
        self.assertTrue((self.tmp / "out" / "three.png").is_file())
        self.assertFalse((self.tmp / "out" / "two.png").exists())

    def test_every_failure_prints_one_stderr_line(self) -> None:
        self.create_project("one", (255, 0, 0))
        manifest = self.write_manifest(
            {
                "version": 1,
                "renders": [
                    {"project": "missing-a", "output": "out/a.png"},
                    {"project": "proj-one", "output": "out/one.png"},
                    {"project": "missing-b", "output": "out/b.png"},
                ],
            }
        )
        result = self.run_batch(manifest)
        self.assertEqual(result.returncode, 3)
        summary = json.loads(result.stdout)
        self.assertEqual(
            [entry["project"] for entry in summary["failed"]], ["missing-a", "missing-b"]
        )
        lines = result.stderr.strip().splitlines()
        self.assertEqual(len(lines), 2)
        for line, failure in zip(lines, summary["failed"], strict=True):
            self.assertEqual(line, f"framecraft: {failure['project']}: {failure['error']}")


class TestBatchManifestValidation(BatchFixture):
    """A malformed manifest exits 2 and renders nothing, not even its good rows."""

    def assert_rejected(self, manifest: dict | str, needle: str) -> None:
        self.create_project("one", (255, 0, 0))
        path = self.write_manifest(manifest)
        result = self.run_batch(path)
        self.assertEqual(result.returncode, 2)
        self.assertIn(needle, result.stderr)
        self.assertEqual(result.stdout, "")
        self.assertEqual(self.outputs(), [])

    def test_not_valid_json(self) -> None:
        self.assert_rejected("{not json", "is not valid JSON")

    def test_duplicate_keys(self) -> None:
        self.assert_rejected('{"version": 1, "version": 1, "renders": []}', "has duplicate key")

    def test_unknown_top_level_field(self) -> None:
        self.assert_rejected({**GOOD_MANIFEST, "extra": 1}, "has unknown fields: ['extra']")

    def test_missing_renders(self) -> None:
        self.assert_rejected({"version": 1}, "renders must be a nonempty array")

    def test_version_two(self) -> None:
        self.assert_rejected({**GOOD_MANIFEST, "version": 2}, "version must be 1")

    def test_empty_renders(self) -> None:
        self.assert_rejected({"version": 1, "renders": []}, "nonempty array")

    def test_renders_not_an_array(self) -> None:
        self.assert_rejected({"version": 1, "renders": {"project": "x"}}, "nonempty array")

    def test_more_than_two_hundred_renders(self) -> None:
        rows = [{"project": f"p{i}", "output": f"out/{i}.png"} for i in range(201)]
        self.assert_rejected({"version": 1, "renders": rows}, "at most 200")

    def test_entry_with_unknown_field(self) -> None:
        manifest = {
            "version": 1,
            "renders": [{"project": "proj-one", "output": "out/one.png", "force": True}],
        }
        self.assert_rejected(manifest, "renders[0] has unknown fields: ['force']")

    def test_entry_missing_output(self) -> None:
        self.assert_rejected(
            {"version": 1, "renders": [{"project": "proj-one"}]},
            "renders[0].output must be a nonempty string",
        )

    def test_entry_project_not_a_string(self) -> None:
        self.assert_rejected(
            {"version": 1, "renders": [{"project": 5, "output": "out/one.png"}]},
            "renders[0].project must be a nonempty string",
        )

    def test_entry_empty_output(self) -> None:
        self.assert_rejected(
            {"version": 1, "renders": [{"project": "proj-one", "output": ""}]},
            "renders[0].output must be a nonempty string",
        )

    def test_over_sixty_four_kib(self) -> None:
        # The size check runs before any parse, so raw bytes beyond the
        # ceiling reject without needing valid JSON of that size.
        self.assert_rejected("0" * 70000, "exceeds 65536 bytes")

    def test_not_utf8(self) -> None:
        path = self.write_manifest("x")
        path.write_bytes(b"\xff\xfe\x00")
        result = self.run_batch(path)
        self.assertEqual(result.returncode, 2)
        self.assertIn("not valid UTF-8", result.stderr)

    def test_missing_manifest_file(self) -> None:
        result = self.run_batch(self.tmp / "absent.json")
        self.assertEqual(result.returncode, 2)
        self.assertIn("cannot read absent.json", result.stderr)


class TestBatchDuplicateOutputs(BatchFixture):
    def test_two_entries_with_the_same_output_reject_before_rendering(self) -> None:
        self.create_project("one", (255, 0, 0))
        manifest = self.write_manifest(
            {
                "version": 1,
                "renders": [
                    {"project": "proj-one", "output": "out/same.png"},
                    {"project": "proj-one", "output": "out/same.png"},
                ],
            }
        )
        result = self.run_batch(manifest)
        self.assertEqual(result.returncode, 2)
        self.assertIn(
            "renders[1].output resolves to the same path as renders[0].output", result.stderr
        )
        self.assertEqual(self.outputs(), [])

    def test_duplicates_through_path_normalization_reject(self) -> None:
        self.create_project("one", (255, 0, 0))
        manifest = self.write_manifest(
            {
                "version": 1,
                "renders": [
                    {"project": "proj-one", "output": "out/same.png"},
                    {"project": "proj-one", "output": "out/../out/same.png"},
                ],
            }
        )
        result = self.run_batch(manifest)
        self.assertEqual(result.returncode, 2)
        self.assertIn("resolves to the same path", result.stderr)
        self.assertEqual(self.outputs(), [])


class TestBatchReportPathConflicts(BatchFixture):
    """Two outputs that share a report path reject before anything renders."""

    def manifest(self, *outputs: str) -> Path:
        return self.write_manifest(
            {
                "version": 1,
                "renders": [{"project": "proj-one", "output": output} for output in outputs],
            }
        )

    def test_two_extensions_of_one_stem_reject_before_rendering(self) -> None:
        self.create_project("one", (255, 0, 0))
        manifest = self.manifest("out/hero.png", "out/hero.webp")
        result = self.run_batch(manifest)
        self.assertEqual(result.returncode, 2)
        self.assertIn(
            "renders[1].output resolves to the same report path as renders[0].output",
            result.stderr,
        )
        self.assertEqual(result.stdout, "")
        self.assertEqual(self.outputs(), [])

    def test_the_conflict_rejects_with_force_too(self) -> None:
        self.create_project("one", (255, 0, 0))
        manifest = self.manifest("out/hero.png", "out/hero.webp")
        result = self.run_batch(manifest, "--force")
        self.assertEqual(result.returncode, 2)
        self.assertIn("same report path", result.stderr)
        self.assertEqual(self.outputs(), [])

    def test_the_conflict_rejects_and_keeps_existing_files(self) -> None:
        self.create_project("one", (255, 0, 0))
        (self.tmp / "out" / "hero.png").write_bytes(b"existing")
        (self.tmp / "out" / "hero.report.json").write_bytes(b"existing report")
        manifest = self.manifest("out/hero.png", "out/hero.webp")
        result = self.run_batch(manifest, "--force")
        self.assertEqual(result.returncode, 2)
        self.assertIn("same report path", result.stderr)
        self.assertEqual((self.tmp / "out" / "hero.png").read_bytes(), b"existing")
        self.assertEqual((self.tmp / "out" / "hero.report.json").read_bytes(), b"existing report")
        self.assertFalse((self.tmp / "out" / "hero.webp").exists())

    def test_distinct_stems_keep_the_normal_report_names(self) -> None:
        self.create_project("one", (255, 0, 0))
        manifest = self.manifest("out/one.png", "out/two.webp")
        result = self.run_batch(manifest)
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        summary = json.loads(result.stdout)
        self.assertEqual(
            [entry["report"] for entry in summary["rendered"]],
            ["out/one.report.json", "out/two.report.json"],
        )
        self.assertTrue((self.tmp / "out" / "one.report.json").is_file())
        self.assertTrue((self.tmp / "out" / "two.report.json").is_file())

    def test_an_invalid_output_suffix_fails_only_its_own_row(self) -> None:
        # An unsupported format never produces a report, even with the same stem.
        self.create_project("one", (255, 0, 0))
        manifest = self.manifest("out/one.txt", "out/one.png")
        result = self.run_batch(manifest)
        self.assertEqual(result.returncode, 3)
        summary = json.loads(result.stdout)
        self.assertEqual([entry["output"] for entry in summary["rendered"]], ["out/one.png"])
        self.assertEqual([entry["output"] for entry in summary["failed"]], ["out/one.txt"])
        self.assertIn("must end in", summary["failed"][0]["error"])
        self.assertTrue((self.tmp / "out" / "one.png").is_file())

    def test_a_failing_row_keeps_its_own_report_path(self) -> None:
        self.create_project("one", (255, 0, 0))
        manifest = self.write_manifest(
            {
                "version": 1,
                "renders": [
                    {"project": "proj-one", "output": "out/one.png"},
                    {"project": "missing", "output": "out/two.png"},
                ],
            }
        )
        result = self.run_batch(manifest)
        self.assertEqual(result.returncode, 3)
        summary = json.loads(result.stdout)
        self.assertEqual([entry["output"] for entry in summary["failed"]], ["out/two.png"])
        self.assertTrue((self.tmp / "out" / "one.report.json").is_file())
        self.assertFalse((self.tmp / "out" / "two.report.json").exists())


class TestBatchRelativePaths(BatchFixture):
    def test_relative_paths_resolve_against_the_manifest_directory(self) -> None:
        self.create_project("one", (255, 0, 0))
        manifest = self.write_manifest(
            {"version": 1, "renders": [{"project": "proj-one", "output": "out/one.png"}]}
        )
        elsewhere = self.tmp / "elsewhere"
        elsewhere.mkdir()
        result = self.run_batch(manifest, cwd=elsewhere)
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        self.assertTrue((self.tmp / "out" / "one.png").is_file())
        self.assertEqual(list(elsewhere.iterdir()), [])


class TestBatchForce(BatchFixture):
    def test_without_force_an_existing_pair_fails_with_exit_three(self) -> None:
        self.create_project("one", (255, 0, 0))
        manifest = self.write_manifest(
            {"version": 1, "renders": [{"project": "proj-one", "output": "out/one.png"}]}
        )
        result = self.run_batch(manifest)
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        first = (self.tmp / "out" / "one.png").read_bytes()
        result = self.run_batch(manifest)
        self.assertEqual(result.returncode, 3)
        summary = json.loads(result.stdout)
        self.assertEqual(len(summary["failed"]), 1)
        self.assertIn("already exists (pass --force to replace it)", summary["failed"][0]["error"])
        self.assertEqual((self.tmp / "out" / "one.png").read_bytes(), first)

    def test_force_passes_through_and_replaces(self) -> None:
        self.create_project("one", (255, 0, 0))
        manifest = self.write_manifest(
            {"version": 1, "renders": [{"project": "proj-one", "output": "out/one.png"}]}
        )
        result = self.run_batch(manifest)
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        first = (self.tmp / "out" / "one.png").read_bytes()
        recipe = _read_json(self.tmp / "proj-one" / "recipe.json")
        recipe["padding"] = 4
        (self.tmp / "proj-one" / "recipe.json").write_text(json.dumps(recipe))
        result = self.run_batch(manifest, "--force")
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        self.assertNotEqual((self.tmp / "out" / "one.png").read_bytes(), first)


class TestBatchHelp(BatchFixture):
    def test_help_documents_exit_code_three(self) -> None:
        result = _run_cli("batch", "--help")
        self.assertEqual(result.returncode, 0)
        self.assertIn("3", result.stdout)
        self.assertIn("at least one entry failed", result.stdout)


class TestRenderBaseline(unittest.TestCase):
    """This slice adds commands and no recipe field, so render bytes hold.

    The retained pair was rendered by the unmodified tree from this exact
    recipe and source fixture (byte-identical to the committed slice-4
    pair when captured), so any drift the batch and compose changes
    introduce in a render shows here first.
    """

    def test_rich_recipe_matches_the_pre_change_baseline(self) -> None:
        with tempfile.TemporaryDirectory(prefix="framecraft-baseline-") as td:
            tmp = Path(td)
            image = tmp / "source.png"
            shutil.copyfile(BASELINE_DIR / "source.png", image)
            project = tmp / "proj"
            created = _run_cli("create", str(image), str(project), "--brief", "baseline", cwd=tmp)
            self.assertEqual(created.returncode, 0, msg=created.stderr)
            (project / "recipe.json").write_bytes((BASELINE_DIR / "recipe.json").read_bytes())
            output = tmp / "baseline-fresh.png"
            result = _run_cli("render", str(project), str(output), cwd=tmp)
            self.assertEqual(result.returncode, 0, msg=result.stderr)
            self.assertEqual(output.read_bytes(), (BASELINE_DIR / "baseline.png").read_bytes())
            self.assertEqual(
                output.with_suffix(".report.json").read_bytes(),
                (BASELINE_DIR / "baseline.report.json").read_bytes(),
            )


if __name__ == "__main__":
    unittest.main()
