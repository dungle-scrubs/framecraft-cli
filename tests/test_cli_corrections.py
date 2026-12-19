"""Contract regressions through installed CLI subprocesses and independent file oracles."""

from __future__ import annotations

import hashlib
import json
import os
import resource
import signal
import struct
import subprocess
import sys
import tempfile
import unittest
import zlib
from pathlib import Path

from PIL import Image

CONSOLE = Path(sys.executable).with_name("framecraft")


def cli(*args: object, cwd: Path, console: bool = False) -> subprocess.CompletedProcess:
    # Deliberately omit PYTHONPATH and run outside the checkout: require the installation.
    env = os.environ.copy()
    env.pop("PYTHONPATH", None)
    command = [str(CONSOLE)] if console else [sys.executable, "-m", "framecraft"]
    return subprocess.run(
        [*command, *map(str, args)], cwd=cwd, env=env, capture_output=True, text=True, timeout=15
    )


def oversized_png_header(width: int, height: int) -> bytes:
    """Admissible PNG metadata but invalid pixel data, to detect premature decode."""

    def chunk(kind: bytes, payload: bytes) -> bytes:
        return (
            struct.pack(">I", len(payload))
            + kind
            + payload
            + struct.pack(">I", zlib.crc32(kind + payload))
        )

    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
        + chunk(b"IDAT", b"bad compressed data")
        + chunk(b"IEND", b"")
    )


class CLIFixture(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory(prefix="framecraft-contract-")
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)
        self.image = self.base / "input.png"
        image = Image.new("RGB", (8, 6))
        # Each native pixel identifies its (x, y); this is not a uniform-image oracle.
        for y in range(6):
            for x in range(8):
                image.putpixel((x, y), (x * 20, y * 30, x + y))
        image.save(self.image)
        self.project = self.base / "project"
        result = cli(
            "create", self.image, self.project, "--brief", "Explain the control.", cwd=self.base
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.recipe_path = self.project / "recipe.json"
        self.original = (self.project / "source").read_bytes()
        self.recipe_bytes = self.recipe_path.read_bytes()
        self.recipe = json.loads(self.recipe_bytes)
        self.output = self.base / "out.png"
        self.report = self.output.with_suffix(".report.json")

    def edit(self, **values: object) -> bytes:
        self.recipe.update(values)
        data = json.dumps(self.recipe, separators=(",", ":")).encode()
        self.recipe_path.write_bytes(data)
        return data

    def render(self) -> subprocess.CompletedProcess:
        return cli("render", self.project, self.output, cwd=self.base)

    def assert_user_error(self, result: subprocess.CompletedProcess, word: str = "") -> None:
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertEqual(result.stdout, "")
        self.assertIn("framecraft:", result.stderr)
        self.assertNotIn("Traceback", result.stderr)
        self.assertIn(word, result.stderr)

    def assert_no_export(self) -> None:
        self.assertFalse(os.path.lexists(self.output))
        self.assertFalse(os.path.lexists(self.report))
        self.assertEqual((self.project / "source").read_bytes(), self.original)


class TestExclusiveExports(CLIFixture):
    def test_preexisting_temporary_paths_are_untouched(self) -> None:
        self.edit(crop={"x": 2, "y": 1, "width": 3, "height": 2})
        for target in (self.output, self.report):
            for kind in ("file", "source_symlink", "dangling_symlink"):
                with self.subTest(target=target.name, kind=kind):
                    self.output.unlink(missing_ok=True)
                    self.report.unlink(missing_ok=True)
                    temp = target.with_suffix(target.suffix + ".tmp")
                    if kind == "file":
                        temp.write_bytes(b"pre-existing staging file")
                    else:
                        temp.symlink_to(
                            self.project / ("source" if kind == "source_symlink" else "absent")
                        )
                    try:
                        before = temp.lstat()
                        link = os.readlink(temp) if temp.is_symlink() else None
                        result = self.render()
                        self.assertEqual(result.returncode, 0, result.stderr)
                        self.assertEqual((self.project / "source").read_bytes(), self.original)
                        self.assertEqual(temp.lstat().st_ino, before.st_ino)
                        if link is None:
                            self.assertEqual(temp.read_bytes(), b"pre-existing staging file")
                        else:
                            self.assertEqual(os.readlink(temp), link)
                        self.assertFalse(self.output.is_symlink())
                        self.assertFalse(self.report.is_symlink())
                        self.assertFalse(os.path.lexists(self.project / "absent"))
                    finally:
                        temp.unlink(missing_ok=True)
                        (self.project / "source").write_bytes(self.original)
                        (self.project / "absent").unlink(missing_ok=True)

    def test_existing_output_or_report_never_clobbered_and_reservation_rolls_back(self) -> None:
        for target in (self.output, self.report):
            for kind in (
                "file",
                "directory",
                "symlink",
                "dangling",
                "hardlink",
                "recipe_symlink",
                "recipe_hardlink",
                "project_symlink",
            ):
                with self.subTest(target=target.name, kind=kind):
                    if kind == "file":
                        target.write_bytes(b"keep me")
                    elif kind == "directory":
                        target.mkdir()
                        (target / "keep").write_bytes(b"keep me")
                    elif kind in ("hardlink", "recipe_hardlink"):
                        target.hardlink_to(
                            self.recipe_path
                            if kind == "recipe_hardlink"
                            else self.project / "source"
                        )
                    elif kind == "recipe_symlink":
                        target.symlink_to(self.recipe_path)
                    elif kind == "project_symlink":
                        target.symlink_to(self.project)
                    else:
                        target.symlink_to(
                            self.project / ("source" if kind == "symlink" else "absent")
                        )
                    before = target.lstat()
                    try:
                        self.assert_user_error(self.render())
                        self.assertEqual(target.lstat().st_ino, before.st_ino)
                        if kind in ("file", "directory"):
                            payload = target / "keep" if kind == "directory" else target
                            self.assertEqual(payload.read_bytes(), b"keep me")
                        self.assertEqual((self.project / "source").read_bytes(), self.original)
                        self.assertEqual(self.recipe_path.read_bytes(), self.recipe_bytes)
                        self.assertFalse(os.path.lexists(self.project / "absent"))
                        other = self.report if target == self.output else self.output
                        self.assertFalse(os.path.lexists(other), "rollback only our reserved file")
                    finally:
                        if kind == "directory":
                            (target / "keep").unlink()
                            target.rmdir()
                        else:
                            target.unlink()
                        other = self.report if target == self.output else self.output
                        other.unlink(missing_ok=True)
                        (self.project / "source").write_bytes(self.original)
                        (self.project / "absent").unlink(missing_ok=True)

    def test_concurrent_same_output_has_one_winner_and_intact_pair(self) -> None:
        env = os.environ.copy()
        env.pop("PYTHONPATH", None)
        command = [str(CONSOLE), "render", str(self.project), str(self.output)]
        processes = [
            subprocess.Popen(
                command,
                cwd=self.base,
                env=env,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            )
            for _ in range(6)
        ]
        results = [(p, *p.communicate(timeout=15)) for p in processes]
        self.assertEqual(sorted(p.returncode for p, _, _ in results), [0, 2, 2, 2, 2, 2])
        for process, stdout, stderr in results:
            self.assertNotIn("Traceback", stderr)
            if process.returncode == 0:
                self.assertEqual(json.loads(stdout), json.loads(self.report.read_text()))
        report = json.loads(self.report.read_text())
        self.assertEqual(
            report["output_sha256"], hashlib.sha256(self.output.read_bytes()).hexdigest()
        )
        with Image.open(self.output) as image:
            self.assertEqual(image.size, (8, 6))
            self.assertEqual(image.mode, "RGB")
            self.assertEqual(image.getpixel((7, 5)), (140, 150, 12))
        self.assertEqual((self.project / "source").read_bytes(), self.original)
        self.assertEqual(
            {p.name for p in self.base.iterdir()},
            {"input.png", "project", "out.png", "out.report.json"},
        )


class TestReportAndPixels(CLIFixture):
    def test_report_matches_actual_bytes_and_all_values_after_manual_json_edits(self) -> None:
        self.recipe.update(crop={"x": 2, "y": 1, "width": 3, "height": 2}, padding=2)
        for style in ("compact", "reordered", "lowercase"):
            with self.subTest(style=style):
                self.recipe["background"] = "#aabbcc" if style == "lowercase" else "#AABBCC"
                data = (
                    dict(reversed(list(self.recipe.items())))
                    if style == "reordered"
                    else self.recipe
                )
                raw = json.dumps(data, separators=(",", ":")).encode()
                self.recipe_path.write_bytes(raw)
                self.output.unlink(missing_ok=True)
                self.report.unlink(missing_ok=True)
                result = self.render()
                self.assertEqual(result.returncode, 0, result.stderr)
                expected = {
                    "version": 1,
                    "source_sha256": hashlib.sha256(self.original).hexdigest(),
                    "recipe_sha256": hashlib.sha256(raw).hexdigest(),
                    "output_sha256": hashlib.sha256(self.output.read_bytes()).hexdigest(),
                    "source_size": [8, 6],
                    "crop": {"x": 2, "y": 1, "width": 3, "height": 2},
                    "padding": 2,
                    "background": "#AABBCC",
                    "output_size": [7, 6],
                    "scale": 1,
                    "content_review": "not_performed",
                    "purpose_review": "not_performed",
                }
                self.assertEqual(json.loads(self.report.read_text()), expected)
                self.assertEqual(json.loads(result.stdout), expected)
                with Image.open(self.output) as image:
                    self.assertEqual(image.size, (7, 6))
                    self.assertEqual(image.mode, "RGB")
                    self.assertEqual(image.format, "PNG")
                self.assertEqual(self.recipe_path.read_bytes(), raw)

    def test_nonzero_crop_origin_preserves_each_opaque_pixel_and_every_padding_pixel(self) -> None:
        self.edit(crop={"x": 2, "y": 1, "width": 3, "height": 2}, padding=1, background="#112233")
        self.assertEqual(self.render().returncode, 0)
        expected = [
            [(17, 34, 51)] * 5,
            [(17, 34, 51), (40, 30, 3), (60, 30, 4), (80, 30, 5), (17, 34, 51)],
            [(17, 34, 51), (40, 60, 4), (60, 60, 5), (80, 60, 6), (17, 34, 51)],
            [(17, 34, 51)] * 5,
        ]
        with Image.open(self.output) as image:
            self.assertEqual(image.size, (5, 4))
            self.assertEqual(image.mode, "RGB")
            for y, row in enumerate(expected):
                for x, pixel in enumerate(row):
                    self.assertEqual(image.getpixel((x, y)), pixel, (x, y))
        self.assertEqual((self.project / "source").read_bytes(), self.original)

    def test_half_alpha_composites_once_independently_of_opaque_oracle(self) -> None:
        alpha = self.base / "alpha.png"
        Image.new("RGBA", (1, 1), (200, 100, 50, 128)).save(alpha)
        project = self.base / "alpha-project"
        result = cli("create", alpha, project, "--brief", "Alpha fixture", cwd=self.base)
        self.assertEqual(result.returncode, 0, result.stderr)
        recipe_path = project / "recipe.json"
        recipe = json.loads(recipe_path.read_text())
        recipe.update(padding=1, background="#14283c")
        recipe_path.write_text(json.dumps(recipe))
        result = cli("render", project, self.output, cwd=self.base)
        self.assertEqual(result.returncode, 0, result.stderr)
        with Image.open(self.output) as image:
            self.assertEqual(image.getpixel((1, 1)), (110, 70, 55))
            self.assertEqual(image.getpixel((0, 0)), (20, 40, 60))
        self.assertEqual((project / "source").read_bytes(), alpha.read_bytes())


class TestSourcePixels(CLIFixture):
    def test_palette_grayscale_and_la_modes_have_independent_color_oracles(self) -> None:
        for mode, expected in (("P", (12, 34, 56)), ("L", (77, 77, 77)), ("LA", (166, 166, 166))):
            with self.subTest(mode=mode):
                source = self.base / (mode + ".png")
                if mode == "P":
                    image = Image.new("P", (2, 1), 0)
                    image.putpalette([12, 34, 56] + [0] * 765)
                else:
                    image = Image.new(mode, (2, 1), 77 if mode == "L" else (77, 128))
                image.save(source)
                project = self.base / ("mode-" + mode)
                result = cli("create", source, project, "--brief", "Mode fixture", cwd=self.base)
                self.assertEqual(result.returncode, 0, result.stderr)
                output = self.base / ("mode-" + mode + ".png")
                result = cli("render", project, output, cwd=self.base)
                self.assertEqual(result.returncode, 0, result.stderr)
                with Image.open(output) as rendered:
                    self.assertEqual(rendered.mode, "RGB")
                    self.assertEqual(rendered.getpixel((0, 0)), expected)
                self.assertEqual((project / "source").read_bytes(), source.read_bytes())

    def test_exif_orientation_uses_oriented_nonzero_crop_coordinates_without_exported_exif(
        self,
    ) -> None:
        source = self.base / "oriented.jpg"
        image = Image.new("RGB", (4, 3))
        for y in range(3):
            for x in range(4):
                image.putpixel((x, y), (x * 50, y * 80, x * 10 + y * 20))
        # JPEG compression changes pixels. Decode first, then use an explicit
        # orientation-6 coordinate mapping as oracle, not ImageOps or crop().
        exif = image.getexif()
        exif[274] = 6
        image.save(source, format="JPEG", quality=95, subsampling=0, exif=exif)
        with Image.open(source) as raw:
            expected = [
                [raw.getpixel((1, 1)), raw.getpixel((1, 0))],
                [raw.getpixel((2, 1)), raw.getpixel((2, 0))],
            ]
        project = self.base / "oriented-project"
        result = cli("create", source, project, "--brief", "Orientation fixture", cwd=self.base)
        self.assertEqual(result.returncode, 0, result.stderr)
        recipe_path = project / "recipe.json"
        recipe = json.loads(recipe_path.read_text())
        self.assertEqual((recipe["source"]["width"], recipe["source"]["height"]), (3, 4))
        recipe.update(crop={"x": 1, "y": 1, "width": 2, "height": 2}, padding=1)
        recipe_path.write_text(json.dumps(recipe))
        result = cli("render", project, self.output, cwd=self.base)
        self.assertEqual(result.returncode, 0, result.stderr)
        with Image.open(self.output) as rendered:
            self.assertEqual(rendered.size, (4, 4))
            for y, row in enumerate(expected):
                for x, pixel in enumerate(row):
                    self.assertEqual(rendered.getpixel((x + 1, y + 1)), pixel)
            self.assertNotIn("exif", rendered.info)
        self.assertEqual((project / "source").read_bytes(), source.read_bytes())


class TestMalformedRecipes(CLIFixture):
    def test_wrong_external_types_fail_cleanly_before_membership_or_arithmetic(self) -> None:
        cases = [
            ("source", "format", []),
            ("source", "format", {}),
            ("source", "format", True),
            ("source", "format", None),
            ("source", "width", []),
            ("source", "height", {}),
            ("source", "sha256", []),
            ("crop", "x", {}),
            ("crop", "width", []),
            (None, "padding", []),
            (None, "background", {}),
            (None, "brief", []),
            (None, "version", {}),
            (None, "crop", []),
            (None, "source", []),
        ]
        for parent, key, value in cases:
            with self.subTest(parent=parent, key=key, value=value):
                data = json.loads(self.recipe_bytes)
                (data[parent] if parent else data)[key] = value
                raw = json.dumps(data).encode()
                self.recipe_path.write_bytes(raw)
                self.assert_user_error(self.render(), key)
                self.assert_no_export()
                self.assertEqual(self.recipe_path.read_bytes(), raw)

    def test_bools_and_unknown_fields_at_all_schema_levels_reject_without_exports(self) -> None:
        cases = [(None, "version"), (None, "padding"), ("source", "width"), ("source", "height")]
        cases += [("crop", key) for key in ("x", "y", "width", "height")]
        cases += [(level, "unexpected") for level in (None, "source", "crop")]
        for parent, key in cases:
            with self.subTest(parent=parent, key=key):
                data = json.loads(self.recipe_bytes)
                (data[parent] if parent else data)[key] = True
                self.recipe_path.write_text(json.dumps(data))
                self.assert_user_error(self.render(), "unknown" if key == "unexpected" else key)
                self.assert_no_export()

    def test_invalid_utf8_size_nesting_numbers_and_duplicate_keys_are_boundary_errors(self) -> None:
        cases = [
            (b"\xff", "UTF-8"),
            (b" " * 65537, "65536"),
            (b"[" * 2000 + b"0" + b"]" * 2000, "JSON"),
            (b'{"version":' + b"1" * 5000 + b"}", "JSON"),
            (b'{"version":NaN}', "JSON"),
            (b'{"version":Infinity}', "JSON"),
            (b'{"source":{"width":1,"width":2}}', "duplicate"),
            (b'{"crop":{"x":0,"x":1}}', "duplicate"),
            (b'{"extra":[{"deep":{"key":1,"key":2}}]}', "duplicate"),
            (b'{"brief":"a","brief":"b"}', "duplicate"),
            (b'{"version":', "JSON"),
        ]
        for raw, diagnostic in cases:
            with self.subTest(diagnostic=diagnostic, prefix=raw[:40]):
                self.recipe_path.write_bytes(raw)
                self.assert_user_error(self.render(), diagnostic)
                self.assert_no_export()
                self.assertEqual(self.recipe_path.read_bytes(), raw)


class TestSourceAndFilesystem(CLIFixture):
    def test_create_refuses_all_existing_project_entries_without_changing_them(self) -> None:
        for kind in ("file", "directory", "project_symlink", "dangling_symlink"):
            with self.subTest(kind=kind):
                target = self.base / ("existing-" + kind)
                if kind == "file":
                    target.write_bytes(b"existing project path")
                elif kind == "directory":
                    target.mkdir()
                    (target / "keep").write_bytes(b"existing project child")
                else:
                    target.symlink_to(
                        self.project if kind == "project_symlink" else self.base / "absent-project"
                    )
                identity = target.lstat()
                result = cli(
                    "create", self.image, target, "--brief", "Existing path", cwd=self.base
                )
                self.assert_user_error(result)
                self.assertEqual(target.lstat().st_ino, identity.st_ino)
                if kind == "file":
                    self.assertEqual(target.read_bytes(), b"existing project path")
                elif kind == "directory":
                    self.assertEqual((target / "keep").read_bytes(), b"existing project child")
                    self.assertEqual([p.name for p in target.iterdir()], ["keep"])
                self.assertEqual(self.recipe_path.read_bytes(), self.recipe_bytes)
                self.assertEqual((self.project / "source").read_bytes(), self.original)
                self.assertFalse(os.path.lexists(self.base / "absent-project"))

    def test_create_rejects_recipe_over_64k_including_encoded_brief_without_partial_project(
        self,
    ) -> None:
        for index, brief in enumerate(("x" * 66000, "é" * 11000, " " * 66000)):
            with self.subTest(index=index):
                project = self.base / f"oversized-{index}"
                result = cli("create", self.image, project, "--brief", brief, cwd=self.base)
                self.assert_user_error(result)
                self.assertFalse(os.path.lexists(project))
                self.assertEqual(self.image.read_bytes(), self.original)
        project = self.base / "bounded"
        result = cli("create", self.image, project, "--brief", "é" * 10000, cwd=self.base)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertLessEqual((project / "recipe.json").stat().st_size, 65536)
        result = cli("render", project, self.output, cwd=self.base)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_create_and_render_admit_actual_source_headers_before_decoding(self) -> None:
        oversized = self.base / "oversized.png"
        oversized.write_bytes(oversized_png_header(10000, 4001))
        project = self.base / "oversized-project"
        with self.subTest(operation="create"):
            result = cli(
                "create", oversized, project, "--brief", "Oversized fixture", cwd=self.base
            )
            self.assert_user_error(result, "40000000")
            self.assertFalse(project.exists())
        (self.project / "source").write_bytes(oversized.read_bytes())
        self.recipe["source"]["sha256"] = hashlib.sha256(oversized.read_bytes()).hexdigest()
        self.edit()  # Declared dimensions stay small. They cannot bypass actual admission.
        self.assert_user_error(self.render(), "40000000")
        self.assertFalse(self.output.exists())
        self.assertFalse(self.report.exists())
        self.assertEqual((self.project / "source").read_bytes(), oversized.read_bytes())

    def test_extreme_source_header_rejects_concisely_without_pillow_warning_dump(self) -> None:
        source = self.base / "extreme.png"
        source.write_bytes(oversized_png_header(10000, 10001))
        result = cli(
            "create",
            source,
            self.base / "extreme-project",
            "--brief",
            "Extreme header",
            cwd=self.base,
        )
        self.assert_user_error(result)
        self.assertEqual(len(result.stderr.splitlines()), 1, result.stderr)
        self.assertFalse((self.base / "extreme-project").exists())

    def test_unsupported_modes_formats_and_animation_use_same_policy_on_render(self) -> None:
        cases = [
            ("CMYK", "JPEG", "mode"),
            ("1", "PNG", "mode"),
            ("RGB", "GIF", "format"),
            ("RGBA", "PNG", "animation"),
        ]
        for index, (mode, fmt, diagnostic) in enumerate(cases):
            with self.subTest(mode=mode, format=fmt, diagnostic=diagnostic):
                self.output.unlink(missing_ok=True)
                self.report.unlink(missing_ok=True)
                source = self.base / f"unsupported-{index}"
                image = Image.new(mode, (8, 6))
                options = (
                    {"save_all": True, "append_images": [Image.new(mode, (8, 6), (1, 2, 3, 255))]}
                    if diagnostic == "animation"
                    else {}
                )
                image.save(source, format=fmt, **options)
                project = self.base / f"rejected-{index}"
                result = cli(
                    "create", source, project, "--brief", "Unsupported fixture", cwd=self.base
                )
                self.assert_user_error(result, diagnostic)
                self.assertFalse(project.exists())
                (self.project / "source").write_bytes(source.read_bytes())
                self.recipe["source"]["sha256"] = hashlib.sha256(source.read_bytes()).hexdigest()
                self.recipe["source"]["format"] = "JPEG" if fmt == "JPEG" else "PNG"
                self.edit()
                self.assert_user_error(self.render(), diagnostic)
                self.assertFalse(self.output.exists())
                self.assertFalse(self.report.exists())
                self.assertEqual((self.project / "source").read_bytes(), source.read_bytes())

    def test_missing_and_nondirectory_parents_are_concise_user_errors(self) -> None:
        file_parent = self.base / "not-a-directory"
        file_parent.write_bytes(b"preserve parent")
        for parent in (self.base / "missing", file_parent):
            with self.subTest(parent=parent):
                result = cli(
                    "create",
                    self.image,
                    parent / "project",
                    "--brief",
                    "Parent fixture",
                    cwd=self.base,
                )
                self.assert_user_error(result)
                result = cli("render", self.project, parent / "out.png", cwd=self.base)
                self.assert_user_error(result)
        self.assertEqual(file_parent.read_bytes(), b"preserve parent")
        self.assertEqual((self.project / "source").read_bytes(), self.original)

    @unittest.skipIf(os.geteuid() == 0, "permission denial needs an unprivileged user")
    def test_unreadable_inputs_and_unwritable_destinations_are_user_errors(self) -> None:
        for path in (self.recipe_path, self.project / "source", self.image):
            mode = path.stat().st_mode
            path.chmod(0)
            try:
                result = (
                    cli(
                        "create",
                        path,
                        self.base / "unreadable-project",
                        "--brief",
                        "Read fixture",
                        cwd=self.base,
                    )
                    if path == self.image
                    else self.render()
                )
                self.assert_user_error(result)
                self.assertFalse((self.base / "unreadable-project").exists())
                self.assertFalse(self.output.exists())
                self.assertFalse(self.report.exists())
            finally:
                path.chmod(mode)
        directory = self.base / "unwritable"
        directory.mkdir()
        directory.chmod(0o555)
        try:
            result = cli(
                "create",
                self.image,
                directory / "project",
                "--brief",
                "Write fixture",
                cwd=self.base,
            )
            self.assert_user_error(result)
            result = cli("render", self.project, directory / "out.png", cwd=self.base)
            self.assert_user_error(result)
            self.assertEqual(list(directory.iterdir()), [])
        finally:
            directory.chmod(0o755)
        self.assert_no_export()

    def test_expected_midwrite_failure_cleans_only_owned_files(self) -> None:
        env = os.environ.copy()
        env.pop("PYTHONPATH", None)
        # 64 bytes fails during source/PNG writes. 120 admits those small fixtures
        # but fails during recipe/report writes, after the first artifact is complete.
        for limit in (64, 120):

            def bound_files(limit: int = limit) -> None:
                resource.setrlimit(resource.RLIMIT_FSIZE, (limit, limit))
                signal.signal(signal.SIGXFSZ, signal.SIG_IGN)

            for command in (
                ["render", str(self.project), str(self.output)],
                [
                    "create",
                    str(self.image),
                    str(self.base / "partial-project"),
                    "--brief",
                    "Bounded failure",
                ],
            ):
                with self.subTest(limit=limit, command=command[0]):
                    result = subprocess.run(
                        [str(CONSOLE), *command],
                        cwd=self.base,
                        env=env,
                        capture_output=True,
                        text=True,
                        timeout=15,
                        preexec_fn=bound_files,
                    )
                    self.assert_user_error(result, "File too large")
                    self.assert_no_export()
                    self.assertFalse((self.base / "partial-project").exists())
                    self.assertEqual(self.recipe_path.read_bytes(), self.recipe_bytes)


class TestInstalledEntries(CLIFixture):
    def test_both_installed_entries_create_png_and_jpeg_outside_checkout(self) -> None:
        for console in (False, True):
            for fmt in ("PNG", "JPEG"):
                with self.subTest(console=console, format=fmt):
                    source = self.base / f"source-{console}-{fmt}"
                    Image.new("RGB", (3, 2), (10, 20, 30)).save(source, format=fmt)
                    project = self.base / f"entry-{console}-{fmt}"
                    result = cli(
                        "create",
                        source,
                        project,
                        "--brief",
                        "Entry proof",
                        cwd=self.base,
                        console=console,
                    )
                    self.assertEqual(result.returncode, 0, result.stderr)
                    recipe = json.loads(result.stdout)
                    self.assertEqual(recipe, json.loads((project / "recipe.json").read_text()))
                    self.assertEqual((project / "source").read_bytes(), source.read_bytes())
                    self.assertEqual(
                        recipe["source"],
                        {
                            "sha256": hashlib.sha256(source.read_bytes()).hexdigest(),
                            "width": 3,
                            "height": 2,
                            "format": fmt,
                        },
                    )
                    output = self.base / f"entry-{console}-{fmt}.png"
                    result = cli("render", project, output, cwd=self.base, console=console)
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertEqual(
                        json.loads(result.stdout),
                        json.loads(output.with_suffix(".report.json").read_text()),
                    )


if __name__ == "__main__":
    unittest.main()
