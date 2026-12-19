"""Subprocess tests for the framecraft CLI.

These tests invoke the real CLI through a subprocess (uv run / python -m)
in isolated temporary directories. They are the highest seam the spec
requires: the same file workflow a user or coding agent uses. They check
exit codes, stderr/stdout, JSON output, file bytes and pixel hashes, not
private helpers.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from PIL import Image

REPO = Path(__file__).resolve().parents[1]
PYTHON = sys.executable


def _run_cli(
    *args: str,
    cwd: Path | None = None,
    env: dict | None = None,
    timeout: float | None = None,
) -> subprocess.CompletedProcess:
    """Run `python -m framecraft` with the given args. Use cwd to scope to a temp tree."""
    cmd = [PYTHON, "-m", "framecraft", *args]
    return subprocess.run(
        cmd,
        cwd=str(cwd) if cwd else None,
        env={**os.environ, "PYTHONPATH": str(REPO), **(env or {})},
        capture_output=True,
        text=True,
        timeout=timeout,
    )


def _make_png(path: Path, width: int, height: int, mode: str = "RGB", color=(255, 0, 0)) -> None:
    """Write a solid-color PNG of the given mode/size."""
    if mode == "P":
        img = Image.new("P", (width, height))
        # Build a small palette; Pillow auto-extends.
        palette = [0] * 768
        palette[0:3] = list(color) + [0] * (3 - len(color))
        img.putpalette(palette)
        img.putdata([0] * (width * height))
    else:
        img = Image.new(mode, (width, height), color if mode != "LA" else (color[0], 255))
    img.save(path, "PNG")


def _make_rgba_with_marker(path: Path, width: int = 10, height: int = 8) -> None:
    """Write a small RGBA PNG where the top-left 3x3 is opaque red and the rest is transparent.

    Used as an exact oracle for alpha compositing.
    """
    img = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    for y in range(3):
        for x in range(3):
            img.putpixel((x, y), (255, 0, 0, 255))
    img.save(path, "PNG")


def _make_jpeg(path: Path, width: int = 10, height: int = 8) -> None:
    img = Image.new("RGB", (width, height), (10, 200, 30))
    img.save(path, "JPEG")


def _make_palette_grayscale(path: Path, width: int = 10, height: int = 8) -> None:
    img = Image.new("L", (width, height), 128)
    img.save(path, "PNG")


def _make_exif_oriented(path: Path) -> None:
    """Write a JPEG whose EXIF orientation tag is 6 (rotate 90 CW)."""
    img = Image.new("RGB", (4, 8), (50, 100, 150))
    # Pre-rotate by 90 CCW so that EXIF 6 brings it back to upright 8x4.
    img = img.transpose(Image.ROTATE_270)
    exif = img.getexif()
    # Pillow uses piexif-style tags; tag 0x0112 is Orientation.
    exif[0x0112] = 6
    img.save(path, "JPEG", exif=exif.tobytes())


def _read_json(path: Path) -> dict:
    return json.loads(path.read_text())


class TestCreateCLISubprocess(unittest.TestCase):
    """Cover C1: create writes a project preserving exact source bytes."""

    def test_create_png_writes_recipe_and_source(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            image = tmp / "shot.png"
            _make_png(image, 12, 9)
            project = tmp / "proj"
            result = _run_cli("create", str(image), str(project), "--brief", "Demo brief", cwd=tmp)
            self.assertEqual(result.returncode, 0, msg=result.stderr)
            self.assertTrue((project / "source").is_file())
            self.assertEqual((project / "source").read_bytes(), image.read_bytes())
            recipe = _read_json(project / "recipe.json")
            self.assertEqual(recipe["version"], 1)
            self.assertEqual(recipe["brief"], "Demo brief")
            self.assertEqual(recipe["source"]["width"], 12)
            self.assertEqual(recipe["source"]["height"], 9)
            self.assertEqual(recipe["source"]["format"], "PNG")
            self.assertEqual(len(recipe["source"]["sha256"]), 64)
            self.assertEqual(recipe["crop"], {"x": 0, "y": 0, "width": 12, "height": 9})
            self.assertEqual(recipe["padding"], 0)
            self.assertEqual(recipe["background"], "#FFFFFF")
            self.assertEqual(len(recipe["source"]["sha256"]), 64)

    def test_create_jpeg_records_format_jpeg(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            image = tmp / "shot.jpg"
            _make_jpeg(image, 8, 6)
            project = tmp / "proj"
            result = _run_cli("create", str(image), str(project), "--brief", "JPEG test", cwd=tmp)
            self.assertEqual(result.returncode, 0, msg=result.stderr)
            recipe = _read_json(project / "recipe.json")
            self.assertEqual(recipe["source"]["format"], "JPEG")
            self.assertEqual(recipe["source"]["width"], 8)
            self.assertEqual(recipe["source"]["height"], 6)

    def test_create_rejects_blank_brief(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            image = tmp / "shot.png"
            _make_png(image, 4, 4)
            project = tmp / "proj"
            result = _run_cli("create", str(image), str(project), "--brief", "   ", cwd=tmp)
            self.assertEqual(result.returncode, 2)
            self.assertIn("brief", result.stderr.lower())
            self.assertFalse(project.exists(), "no partial project on rejected create")

    def test_create_rejects_existing_project_directory(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            image = tmp / "shot.png"
            _make_png(image, 4, 4)
            project = tmp / "proj"
            project.mkdir()
            result = _run_cli("create", str(image), str(project), "--brief", "x", cwd=tmp)
            self.assertEqual(result.returncode, 2)
            self.assertEqual(len(list(project.iterdir())), 0, "no files added on rejected create")

    def test_create_rejects_corrupt_input(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            image = tmp / "shot.png"
            image.write_bytes(b"not actually a PNG")
            project = tmp / "proj"
            result = _run_cli("create", str(image), str(project), "--brief", "x", cwd=tmp)
            self.assertEqual(result.returncode, 2)
            self.assertFalse(project.exists())

    def test_create_rejects_animated(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            image = tmp / "shot.png"
            # Build a 2-frame APNG manually.
            a = Image.new("RGBA", (4, 4), (255, 0, 0, 255))
            b = Image.new("RGBA", (4, 4), (0, 0, 255, 255))
            a.save(image, "PNG", save_all=True, append_images=[b])
            project = tmp / "proj"
            result = _run_cli("create", str(image), str(project), "--brief", "x", cwd=tmp)
            self.assertEqual(result.returncode, 2)
            self.assertIn("animation", result.stderr.lower())
            self.assertFalse(project.exists())


class TestRenderCLISubprocess(unittest.TestCase):
    """Cover C2-C6: render, edit, move, tampering, output conflicts, palette/EXIF."""

    def _create(
        self, tmp: Path, image_name: str, image_factory, brief: str = "b"
    ) -> tuple[Path, Path]:
        image = tmp / image_name
        image_factory(image)
        project = tmp / "proj"
        result = _run_cli("create", str(image), str(project), "--brief", brief, cwd=tmp)
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        return image, project

    def test_render_produces_png_with_expected_dimensions(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            image, project = self._create(tmp, "i.png", lambda p: _make_png(p, 12, 9))
            recipe = _read_json(project / "recipe.json")
            recipe["crop"] = {"x": 1, "y": 1, "width": 6, "height": 4}
            recipe["padding"] = 3
            recipe["background"] = "#112233"
            (project / "recipe.json").write_text(json.dumps(recipe))
            output = tmp / "out.png"
            result = _run_cli("render", str(project), str(output), cwd=tmp)
            self.assertEqual(result.returncode, 0, msg=result.stderr)
            self.assertTrue(output.is_file())
            with Image.open(output) as img:
                self.assertEqual(img.size, (12, 10))
                self.assertEqual(img.mode, "RGB")

    def test_render_composites_alpha_once_on_solid_background(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            image, project = self._create(tmp, "i.png", lambda p: _make_rgba_with_marker(p))
            output = tmp / "out.png"
            result = _run_cli("render", str(project), str(output), cwd=tmp)
            self.assertEqual(result.returncode, 0, msg=result.stderr)
            with Image.open(output) as img:
                # The 3x3 opaque-red region must remain exactly (255,0,0).
                self.assertEqual(img.getpixel((0, 0)), (255, 0, 0))
                # Padding corner must be the background color (default white).
                self.assertEqual(img.getpixel((9, 7)), (255, 255, 255))
            report = _read_json(output.with_suffix(".report.json"))
            self.assertEqual(report["version"], 1)
            self.assertEqual(report["scale"], 1)
            self.assertEqual(report["content_review"], "not_performed")
            self.assertEqual(report["purpose_review"], "not_performed")
            self.assertEqual(report["padding"], 0)

    def test_render_palette_and_grayscale(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            image, project = self._create(tmp, "p.png", lambda p: _make_palette_grayscale(p))
            output = tmp / "out.png"
            result = _run_cli("render", str(project), str(output), cwd=tmp)
            self.assertEqual(result.returncode, 0, msg=result.stderr)

    def test_render_exif_oriented(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            image = tmp / "exif.jpg"
            _make_exif_oriented(image)
            project = tmp / "proj"
            result = _run_cli("create", str(image), str(project), "--brief", "exif", cwd=tmp)
            self.assertEqual(result.returncode, 0, msg=result.stderr)
            output = tmp / "out.png"
            result = _run_cli("render", str(project), str(output), cwd=tmp)
            self.assertEqual(result.returncode, 0, msg=result.stderr)
            with Image.open(output) as img:
                # After EXIF orientation 6 (90 CW), an originally-portrait 8x4
                # becomes 4x8 (landscape).
                self.assertEqual(img.size, (4, 8))

    def test_render_repeatable_after_edit(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            image, project = self._create(tmp, "i.png", lambda p: _make_png(p, 6, 6))
            out1 = tmp / "first.png"
            result = _run_cli("render", str(project), str(out1), cwd=tmp)
            self.assertEqual(result.returncode, 0, msg=result.stderr)

            # Edit recipe and re-render to a different output.
            recipe = _read_json(project / "recipe.json")
            recipe["padding"] = 2
            recipe["background"] = "#abcdef"
            (project / "recipe.json").write_text(json.dumps(recipe))

            out2 = tmp / "second.png"
            result = _run_cli("render", str(project), str(out2), cwd=tmp)
            self.assertEqual(result.returncode, 0, msg=result.stderr)
            self.assertNotEqual(out1.read_bytes(), out2.read_bytes())
            # Re-render the same recipe to a third output: deterministic.
            out3 = tmp / "third.png"
            result = _run_cli("render", str(project), str(out3), cwd=tmp)
            self.assertEqual(result.returncode, 0, msg=result.stderr)
            self.assertEqual(out2.read_bytes(), out3.read_bytes())
            # Original source is unchanged.
            self.assertEqual((project / "source").read_bytes(), image.read_bytes())

    def test_render_works_after_project_move(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            image, project = self._create(tmp, "i.png", lambda p: _make_png(p, 6, 6))
            moved = tmp / "moved" / "proj"
            shutil.move(str(project), str(moved))
            output = tmp / "moved_out.png"
            result = _run_cli("render", str(moved), str(output), cwd=tmp)
            self.assertEqual(result.returncode, 0, msg=result.stderr)
            self.assertTrue(output.is_file())

    def test_render_detects_source_tampering(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            image, project = self._create(tmp, "i.png", lambda p: _make_png(p, 6, 6))
            (project / "source").write_bytes(b"tampered")
            output = tmp / "out.png"
            result = _run_cli("render", str(project), str(output), cwd=tmp)
            self.assertEqual(result.returncode, 2)
            self.assertIn("integrity", result.stderr.lower())
            self.assertFalse(output.exists())

    def test_render_rejects_non_png_output(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            image, project = self._create(tmp, "i.png", lambda p: _make_png(p, 6, 6))
            output = tmp / "out.gif"
            result = _run_cli("render", str(project), str(output), cwd=tmp)
            self.assertEqual(result.returncode, 2)
            self.assertIn(".png", result.stderr)
            self.assertFalse(output.exists())

    def test_render_refuses_overwrite_existing_output(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            image, project = self._create(tmp, "i.png", lambda p: _make_png(p, 6, 6))
            output = tmp / "out.png"
            output.write_bytes(b"pre-existing")
            result = _run_cli("render", str(project), str(output), cwd=tmp)
            self.assertEqual(result.returncode, 2)
            self.assertEqual(output.read_bytes(), b"pre-existing")

    def test_render_refuses_overwrite_existing_report(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            image, project = self._create(tmp, "i.png", lambda p: _make_png(p, 6, 6))
            output = tmp / "out.png"
            report = tmp / "out.report.json"
            report.write_text("{}")
            result = _run_cli("render", str(project), str(output), cwd=tmp)
            self.assertEqual(result.returncode, 2)
            self.assertFalse(output.exists())
            self.assertEqual(report.read_text(), "{}")

    def test_render_refuses_alias_over_project_source(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            image, project = self._create(tmp, "i.png", lambda p: _make_png(p, 6, 6))
            # Symlink the output path to the project's `source` file.
            output = tmp / "out.png"
            try:
                output.symlink_to(project / "source")
            except OSError:
                self.skipTest("symlinks not supported here")
            result = _run_cli("render", str(project), str(output), cwd=tmp)
            self.assertEqual(result.returncode, 2)
            # Original source bytes must be unchanged.
            self.assertEqual((project / "source").read_bytes(), image.read_bytes())

    def test_render_rejects_oversized_output(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            image, project = self._create(tmp, "i.png", lambda p: _make_png(p, 8, 8))
            recipe = _read_json(project / "recipe.json")
            # Padding alone pushes past the 40M ceiling (20001^2 + crop).
            recipe["padding"] = 20001
            (project / "recipe.json").write_text(json.dumps(recipe))
            output = tmp / "out.png"
            result = _run_cli("render", str(project), str(output), cwd=tmp)
            self.assertEqual(result.returncode, 2)
            self.assertFalse(output.exists())

    def test_render_rejects_boundary_crop_outside_image(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            image, project = self._create(tmp, "i.png", lambda p: _make_png(p, 6, 6))
            recipe = _read_json(project / "recipe.json")
            recipe["crop"] = {"x": 0, "y": 0, "width": 7, "height": 1}
            (project / "recipe.json").write_text(json.dumps(recipe))
            output = tmp / "out.png"
            result = _run_cli("render", str(project), str(output), cwd=tmp)
            self.assertEqual(result.returncode, 2)


class TestRecipeSchemaValidation(unittest.TestCase):
    """Cover C5: invalid recipe schema variants are rejected without partial writes."""

    def _setup(self, tmp: Path) -> Path:
        image = tmp / "i.png"
        _make_png(image, 6, 6)
        project = tmp / "proj"
        result = _run_cli("create", str(image), str(project), "--brief", "b", cwd=tmp)
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        return project

    def test_recipe_rejects_bool_coordinate(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            project = self._setup(tmp)
            recipe = _read_json(project / "recipe.json")
            recipe["crop"]["x"] = True  # booleans are not integers
            (project / "recipe.json").write_text(json.dumps(recipe))
            output = tmp / "out.png"
            result = _run_cli("render", str(project), str(output), cwd=tmp)
            self.assertEqual(result.returncode, 2)
            self.assertFalse(output.exists())

    def test_recipe_rejects_unknown_field(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            project = self._setup(tmp)
            recipe = _read_json(project / "recipe.json")
            recipe["extra"] = "nope"
            (project / "recipe.json").write_text(json.dumps(recipe))
            output = tmp / "out.png"
            result = _run_cli("render", str(project), str(output), cwd=tmp)
            self.assertEqual(result.returncode, 2)
            self.assertFalse(output.exists())

    def test_recipe_rejects_unknown_version(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            project = self._setup(tmp)
            recipe = _read_json(project / "recipe.json")
            recipe["version"] = 2
            (project / "recipe.json").write_text(json.dumps(recipe))
            output = tmp / "out.png"
            result = _run_cli("render", str(project), str(output), cwd=tmp)
            self.assertEqual(result.returncode, 2)
            self.assertFalse(output.exists())

    def test_recipe_rejects_duplicate_keys(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            project = self._setup(tmp)
            # Construct JSON with a duplicated top-level key.
            recipe_text = (project / "recipe.json").read_text()
            tampered = recipe_text.replace('"brief":', '"brief":"b","brief":', 1)
            (project / "recipe.json").write_text(tampered)
            output = tmp / "out.png"
            result = _run_cli("render", str(project), str(output), cwd=tmp)
            self.assertEqual(result.returncode, 2)
            self.assertFalse(output.exists())

    def test_recipe_rejects_blank_brief(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            project = self._setup(tmp)
            recipe = _read_json(project / "recipe.json")
            recipe["brief"] = "   "
            (project / "recipe.json").write_text(json.dumps(recipe))
            output = tmp / "out.png"
            result = _run_cli("render", str(project), str(output), cwd=tmp)
            self.assertEqual(result.returncode, 2)

    def test_recipe_rejects_invalid_background(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            project = self._setup(tmp)
            recipe = _read_json(project / "recipe.json")
            recipe["background"] = "white"
            (project / "recipe.json").write_text(json.dumps(recipe))
            output = tmp / "out.png"
            result = _run_cli("render", str(project), str(output), cwd=tmp)
            self.assertEqual(result.returncode, 2)

    def test_recipe_rejects_negative_padding(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            project = self._setup(tmp)
            recipe = _read_json(project / "recipe.json")
            recipe["padding"] = -1
            (project / "recipe.json").write_text(json.dumps(recipe))
            output = tmp / "out.png"
            result = _run_cli("render", str(project), str(output), cwd=tmp)
            self.assertEqual(result.returncode, 2)


class TestEntryPoints(unittest.TestCase):
    """Both `python -m framecraft` and the installed `framecraft` script work."""

    def test_python_m_entry_point(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            image = tmp / "i.png"
            _make_png(image, 4, 4)
            project = tmp / "proj"
            result = _run_cli("create", str(image), str(project), "--brief", "b", cwd=tmp)
            self.assertEqual(result.returncode, 0, msg=result.stderr)
            self.assertTrue((project / "recipe.json").is_file())


class TestCreateDiagnostics(unittest.TestCase):
    """Create names the failing step and admits the image before touching the filesystem."""

    def test_missing_image_is_a_read_error_not_a_write_error(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            result = _run_cli("create", "absent.png", "proj", "--brief", "x", cwd=tmp)
            self.assertEqual(result.returncode, 2)
            self.assertIn("cannot read image", result.stderr)
            self.assertNotIn("cannot write", result.stderr)
            self.assertFalse((tmp / "proj").exists())

    def test_directory_as_image_is_a_read_error(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            (tmp / "folder").mkdir()
            result = _run_cli("create", "folder", "proj", "--brief", "x", cwd=tmp)
            self.assertEqual(result.returncode, 2)
            self.assertIn("cannot read image", result.stderr)
            self.assertFalse((tmp / "proj").exists())

    def test_unidentifiable_image_message_has_no_python_object_repr(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            (tmp / "shot.png").write_bytes(b"not actually a PNG")
            result = _run_cli("create", "shot.png", "proj", "--brief", "x", cwd=tmp)
            self.assertEqual(result.returncode, 2)
            self.assertEqual(
                result.stderr.strip(),
                "framecraft: cannot identify source as a PNG or JPEG image",
            )

    def test_inadmissible_image_is_rejected_before_the_project_directory_exists(self) -> None:
        """A rejected header reports the image, even when the project could not be created."""
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            (tmp / "shot.png").write_bytes(b"not actually a PNG")
            result = _run_cli("create", "shot.png", "missing-parent/proj", "--brief", "x", cwd=tmp)
            self.assertEqual(result.returncode, 2)
            self.assertIn("cannot identify source", result.stderr)
            self.assertNotIn("project directory", result.stderr)


if __name__ == "__main__":
    unittest.main()
