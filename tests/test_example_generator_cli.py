"""CLI subprocess tests for the committed softer-spotlight example generator.

The generator owns an exclusive-fresh-directory boundary: it may never
write into a directory that already exists, and it requires an explicit
output path instead of defaulting to its own committed artifact directory.
"""

from __future__ import annotations

import hashlib
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from tests.test_cli_subprocess import REPO

GENERATOR = REPO / ".evidence" / "spotlight-blur" / "generate_examples.py"
ACCEPTED = REPO / ".evidence" / "spotlight-blur" / "accepted-blur-5"
EXPECTED_PREVIEW_PNG_SHA = "b8195c0d837ba39293bbae9907d65f8442d93e666c66dee1b6d5076f320295f8"
EXPECTED_PREVIEW_REPORT_SHA = "ef22e51614d2af449b1829da376b05a5f1b475c2a16796dbc503a69e8d8f2162"
EXPECTED_ACCEPTED_RECIPE_SHA = "89b1091e5d217c4a6fa05bd185cd36a99f568a97d3cb2ce792a0f1c0766994f2"
EXPECTED_FIXTURE_SHA = "81bd2a34fe96fe3730076a2b7239383abe87d19de5f1f5a0991ae29797c9466f"
ARTIFACTS = [
    "fixture.png",
    "manifest.json",
    "00-plain.png",
    "00-plain.recipe.json",
    "00-plain.report.json",
    "01-strong-dim.png",
    "01-strong-dim.recipe.json",
    "01-strong-dim.report.json",
    "02-gentle-dim.png",
    "02-gentle-dim.recipe.json",
    "02-gentle-dim.report.json",
    "03-blur-only.png",
    "03-blur-only.recipe.json",
    "03-blur-only.report.json",
    "04-rounded-blur-gentle-dim.png",
    "04-rounded-blur-gentle-dim.recipe.json",
    "04-rounded-blur-gentle-dim.report.json",
]


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


class TestRetainedExampleSnapshot(unittest.TestCase):
    def test_retained_hashes_are_internally_consistent(self) -> None:
        snapshot = GENERATOR.parent
        fixture_sha = _sha256(snapshot / "fixture.png")
        manifest = json.loads((snapshot / "manifest.json").read_text())
        self.assertEqual(manifest["fixture_sha256"], fixture_sha)
        self.assertEqual(
            {v["name"] for v in manifest["variants"]},
            {p.name.removesuffix(".report.json") for p in snapshot.glob("*.report.json")},
        )
        for variant in manifest["variants"]:
            name = variant["name"]
            with self.subTest(variant=name):
                recipe = json.loads((snapshot / f"{name}.recipe.json").read_text())
                report = json.loads((snapshot / f"{name}.report.json").read_text())
                self.assertEqual(report["source_sha256"], fixture_sha)
                self.assertEqual(recipe["source"]["sha256"], fixture_sha)
                self.assertEqual(report["recipe_sha256"], _sha256(snapshot / f"{name}.recipe.json"))
                self.assertEqual(report["output_sha256"], _sha256(snapshot / f"{name}.png"))
                self.assertEqual(variant["output_sha256"], report["output_sha256"])
                self.assertEqual(variant["spotlight"], recipe.get("spotlight"))
                self.assertEqual(report.get("spotlight"), recipe.get("spotlight"))


def _run_generator(*args: str, cwd: Path) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(GENERATOR), *args],
        cwd=str(cwd),
        capture_output=True,
        text=True,
    )


class TestExampleGeneratorBoundary(unittest.TestCase):
    def test_occupied_directory_refuses_and_keeps_every_sentinel(self) -> None:
        """No write may precede the refusal, not even the fixture."""
        with tempfile.TemporaryDirectory(prefix="framecraft-gen-occupied-") as td:
            occupied = Path(td) / "occupied"
            occupied.mkdir()
            fixture_sentinel = b"fixture owned by another writer"
            output_sentinel = b"output owned by another writer"
            (occupied / "fixture.png").write_bytes(fixture_sentinel)
            (occupied / "00-plain.png").write_bytes(output_sentinel)
            result = _run_generator(str(occupied), cwd=Path(td))
            self.assertNotEqual(result.returncode, 0, result.stdout)
            self.assertIn("exists", (result.stderr + result.stdout).lower())
            self.assertEqual((occupied / "fixture.png").read_bytes(), fixture_sentinel)
            self.assertEqual((occupied / "00-plain.png").read_bytes(), output_sentinel)
            self.assertEqual(
                sorted(path.name for path in occupied.iterdir()),
                ["00-plain.png", "fixture.png"],
            )

    def test_missing_argument_refuses_without_writing(self) -> None:
        """The generator requires an explicit output directory argument."""
        with tempfile.TemporaryDirectory(prefix="framecraft-gen-noargs-") as td:
            result = _run_generator(cwd=Path(td))
            self.assertNotEqual(result.returncode, 0, result.stdout)
            self.assertIn("output", (result.stderr + result.stdout).lower())
            self.assertEqual(list(Path(td).iterdir()), [])

    def test_two_fresh_runs_are_deterministic_and_consistent(self) -> None:
        with tempfile.TemporaryDirectory(prefix="framecraft-gen-fresh-") as td:
            first, second = Path(td) / "first", Path(td) / "second"
            for fresh in (first, second):
                result = _run_generator(str(fresh), cwd=Path(td))
                self.assertEqual(result.returncode, 0, msg=result.stderr)
                self.assertEqual(sorted(path.name for path in fresh.iterdir()), sorted(ARTIFACTS))
            for name in ARTIFACTS:
                self.assertEqual((first / name).read_bytes(), (second / name).read_bytes(), name)

            fixture_sha = _sha256(first / "fixture.png")
            manifest = json.loads((first / "manifest.json").read_text())
            self.assertEqual(manifest["fixture_sha256"], fixture_sha)
            treatments = {
                "00-plain": None,
                "01-strong-dim": (0.55, None, None),
                "02-gentle-dim": (0.25, None, None),
                "03-blur-only": (0, 5, 8),
                "04-rounded-blur-gentle-dim": (0.25, 5, 8),
            }
            self.assertEqual([v["name"] for v in manifest["variants"]], list(treatments))
            for variant in manifest["variants"]:
                name = variant["name"]
                recipe = json.loads((first / f"{name}.recipe.json").read_text())
                report = json.loads((first / f"{name}.report.json").read_text())
                self.assertEqual(report["source_sha256"], fixture_sha)
                self.assertEqual(recipe["source"]["sha256"], fixture_sha)
                self.assertEqual(report["recipe_sha256"], _sha256(first / f"{name}.recipe.json"))
                self.assertEqual(report["output_sha256"], _sha256(first / f"{name}.png"))
                self.assertEqual(variant["output_sha256"], report["output_sha256"])
                self.assertEqual(report["output_size"], [480, 300])
                self.assertEqual(report["content_review"], "not_performed")
                self.assertEqual(report["purpose_review"], "not_performed")
                self.assertEqual(report.get("spotlight"), recipe.get("spotlight"))
                self.assertEqual(variant["spotlight"], recipe.get("spotlight"))
                treatment = treatments[name]
                if treatment is None:
                    self.assertNotIn("spotlight", recipe)
                    self.assertNotIn("spotlight", report)
                else:
                    opacity, blur, corner = treatment
                    spotlight = recipe["spotlight"]
                    self.assertEqual(spotlight["opacity"], opacity)
                    self.assertEqual(spotlight.get("blur_radius"), blur)
                    self.assertEqual(
                        spotlight["regions"],
                        [
                            {
                                "x": 30,
                                "y": 74,
                                "width": 406,
                                "height": 40,
                                **({"corner_radius": corner} if corner is not None else {}),
                            }
                        ],
                    )


class TestAcceptedBlurFiveSnapshot(unittest.TestCase):
    """Static check on the user-approved blur-5 saved project and PNG.

    Compares stored source, recipe, output hashes, opacity 0.25, blur 5,
    corner 8, and preserved focus geometry. Never rerenders against a
    current renderer invocation.
    """

    def test_accepted_blur_five_is_byte_and_control_consistent(self) -> None:
        preview_png = ACCEPTED / "preview.png"
        preview_report = ACCEPTED / "preview.report.json"
        recipe_path = ACCEPTED / "project" / "recipe.json"
        source_path = ACCEPTED / "project" / "source"
        self.assertEqual(_sha256(preview_png), EXPECTED_PREVIEW_PNG_SHA)
        self.assertEqual(_sha256(preview_report), EXPECTED_PREVIEW_REPORT_SHA)
        self.assertEqual(_sha256(recipe_path), EXPECTED_ACCEPTED_RECIPE_SHA)
        self.assertEqual(_sha256(source_path), EXPECTED_FIXTURE_SHA)
        report = json.loads(preview_report.read_text())
        recipe = json.loads(recipe_path.read_text())
        self.assertEqual(report["output_sha256"], EXPECTED_PREVIEW_PNG_SHA)
        self.assertEqual(report["recipe_sha256"], EXPECTED_ACCEPTED_RECIPE_SHA)
        self.assertEqual(report["source_sha256"], EXPECTED_FIXTURE_SHA)
        self.assertEqual(recipe["source"]["sha256"], EXPECTED_FIXTURE_SHA)
        self.assertEqual(report["spotlight"], recipe["spotlight"])
        spotlight = recipe["spotlight"]
        self.assertEqual(spotlight["opacity"], 0.25)
        self.assertEqual(spotlight["blur_radius"], 5)
        self.assertEqual(
            spotlight["regions"],
            [
                {
                    "x": 30,
                    "y": 74,
                    "width": 406,
                    "height": 40,
                    "corner_radius": 8,
                }
            ],
        )


if __name__ == "__main__":
    unittest.main()
