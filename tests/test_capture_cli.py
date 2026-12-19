"""CLI subprocess tests for framecraft capture: protocol and pixels.

Two kinds of oracle. A stub Chrome (``tests/data/capture/stub_chrome.py``)
speaks the exact pipe protocol on descriptors 3 and 4 from a canned page
model, so the project files, the element-box arithmetic at scale 1 and 2
with a scroll offset, the automatic naming and de-duplication,
``capture.json`` and both failure exit codes (4 for Chrome hanging or
dying, 2 for a selector with no match) are proven without a browser. The
real-Chrome tests are skipped when discovery finds no browser; they
capture the static fixture page by file:// URL at scale 1 and 2 and check
that each target box holds exactly its element's flat colour while the
pixel just outside does not, plus a full-page capture's height.

The same two oracles cover ``capture --expand``, which lays a page out so
an inner scrolling panel shows all of its content: the stub models the
panel, the real-browser fixtures are an app shell, a fixed-height box and
one box inside the other.
"""

from __future__ import annotations

import json
import re
import tempfile
import unittest
from pathlib import Path

from PIL import Image, ImageChops

from tests.test_cli_subprocess import REPO, _read_json, _run_cli

STUB = REPO / "tests" / "data" / "capture" / "stub_chrome.py"
PAGE = REPO / "tests" / "data" / "capture" / "page.html"
SHELL = REPO / "tests" / "data" / "capture" / "expand-shell.html"
BOX = REPO / "tests" / "data" / "capture" / "expand-box.html"
NESTED = REPO / "tests" / "data" / "capture" / "expand-nested.html"
ISO_UTC = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")

GREEN = (52, 199, 89)  # #34C759
BLUE = (10, 132, 255)  # #0A84FF
AMBER = (255, 214, 10)  # #FFD60A
SKY = (100, 210, 255)  # #64D2FF
PURPLE = (191, 90, 242)  # #BF5AF2


def _stub_config(tmp: Path, **config) -> Path:
    path = tmp / "stub-config.json"
    path.write_text(json.dumps(config))
    return path


class CaptureFixture(unittest.TestCase):
    def setUp(self) -> None:
        self._temp = tempfile.TemporaryDirectory(prefix="framecraft-capture-")
        self.addCleanup(self._temp.cleanup)
        self.tmp = Path(self._temp.name)
        self.project = self.tmp / "proj"

    def capture(self, *args: str, config: Path | None = None, project: str = "proj"):
        env = {}
        if config is not None:
            env["FRAMECRAFT_CAPTURE_STUB_CONFIG"] = str(config)
        return _run_cli(
            "capture",
            *args,
            str(self.tmp / project),
            "--brief",
            "Capture test",
            "--chrome",
            str(STUB),
            cwd=self.tmp,
            env=env,
        )

    def standard_config(self) -> Path:
        return _stub_config(
            self.tmp,
            mode="ok",
            scroll=[10, 6],
            document=[400, 300],
            elements=[
                {
                    "selector": "#box-a",
                    "box": [30, 20, 50, 40],
                    "color": [52, 199, 89],
                    "auto": True,
                    "name": "Save changes",
                    "prefix": "button",
                },
                {
                    "selector": "#box-b",
                    "box": [200, 100, 40, 30],
                    "color": [10, 132, 255],
                    "auto": True,
                    "name": "Save  Changes!!",
                    "prefix": "button",
                },
            ],
        )

    def profile_dirs(self) -> list[Path]:
        return sorted(Path(tempfile.gettempdir()).glob("framecraft-chrome-*"))

    def assert_no_leftovers(self, project: Path) -> None:
        self.assertFalse(project.exists())
        self.assertEqual(self.profile_dirs(), self._profiles_before)

    def assert_failure(self, result, code: int, word: str, project: Path) -> None:
        self.assertEqual(result.returncode, code, msg=result.stderr)
        self.assertEqual(result.stdout, "")
        self.assertIn("framecraft:", result.stderr)
        self.assertNotIn("Traceback", result.stderr)
        self.assertIn(word, result.stderr)
        self.assert_no_leftovers(project)


class TestStubCapture(CaptureFixture):
    def test_project_files_and_stdout_match_create(self) -> None:
        config = self.standard_config()
        self._profiles_before = self.profile_dirs()
        result = self.capture(
            "file:///fixture/page.html",
            "--viewport",
            "400x300",
            "--scale",
            "2",
            "--wait",
            "10",
            "--timeout",
            "20",
            "--target",
            "box-a=#box-a",
            config=config,
        )
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        self.assertEqual(
            sorted(entry.name for entry in self.project.iterdir()),
            ["capture.json", "recipe.json", "source"],
        )
        # The stdout is exactly the recipe create would print, and the
        # screenshot became the project's source at device resolution.
        recipe = _read_json(self.project / "recipe.json")
        self.assertEqual(json.loads(result.stdout), recipe)
        self.assertEqual(recipe["crop"], {"x": 0, "y": 0, "width": 800, "height": 600})
        self.assertEqual(recipe["padding"], 0)
        self.assertEqual(recipe["background"], "#FFFFFF")
        with Image.open(self.project / "source") as source:
            self.assertEqual(source.size, (800, 600))
        self.assertEqual(self.profile_dirs(), self._profiles_before)

    def test_target_arithmetic_at_scale_1_and_2_with_a_scroll_offset(self) -> None:
        config = self.standard_config()
        expected = {
            "1": {"x": 40, "y": 26, "width": 50, "height": 40},
            "2": {"x": 80, "y": 52, "width": 100, "height": 80},
        }
        for scale, box in expected.items():
            with self.subTest(scale=scale):
                project = self.tmp / f"proj-{scale}"
                result = self.capture(
                    "file:///fixture/page.html",
                    "--viewport",
                    "400x300",
                    "--scale",
                    scale,
                    "--wait",
                    "10",
                    # A document screenshot starts at the document's top
                    # left, so the scroll offset (10, 6) moves the box
                    # from (30, 20) to (40, 26).
                    "--full-page",
                    "--target",
                    "box-a=#box-a",
                    config=config,
                    project=f"proj-{scale}",
                )
                self.assertEqual(result.returncode, 0, msg=result.stderr)
                recipe = _read_json(project / "recipe.json")
                self.assertEqual(recipe["targets"]["box-a"], box)
                width, height = 400 * int(scale), 300 * int(scale)
                with Image.open(project / "source") as source:
                    self.assertEqual(source.size, (width, height))
                    # The painted pixels sit inside the recorded box.
                    center = (box["x"] + box["width"] // 2, box["y"] + box["height"] // 2)
                    self.assertEqual(source.getpixel(center), GREEN)

    def test_viewport_capture_keeps_the_element_where_the_page_shows_it(self) -> None:
        """A viewport screenshot's targets are the page's viewport coordinates.

        The stub paints the element at the rectangle the page reports,
        which is where a viewport screenshot shows it, so the recorded
        target covers the painted pixels without the scroll offset.
        """
        result = self.capture(
            "file:///fixture/page.html",
            "--viewport",
            "400x300",
            "--scale",
            "1",
            "--wait",
            "10",
            "--target",
            "box-a=#box-a",
            config=self.standard_config(),
        )
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        targets = _read_json(self.project / "recipe.json")["targets"]
        self.assertEqual(targets["box-a"], {"x": 30, "y": 20, "width": 50, "height": 40})
        with Image.open(self.project / "source") as source:
            # The element is painted where the target says it is.
            self.assertEqual(source.getpixel((55, 40)), GREEN)
            self.assertNotEqual(source.getpixel((29, 40)), GREEN)

    def test_scale_three_rounds_real_fractional_edges_outward(self) -> None:
        config = _stub_config(
            self.tmp,
            elements=[
                {"selector": "#box", "box": [10.25, 20.25, 4.5, 7.5], "color": GREEN},
                {"selector": "#thin", "box": [42, 54, 0.00001, 2], "color": BLUE},
            ],
        )
        result = self.capture(
            "file:///fixture/page.html",
            "--viewport",
            "400x300",
            "--scale",
            "3",
            "--target",
            "box=#box",
            "--target",
            "thin=#thin",
            config=config,
        )
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        targets = json.loads(result.stdout)["targets"]
        self.assertEqual(targets["box"], {"x": 30, "y": 60, "width": 15, "height": 24})
        self.assertEqual(targets["thin"], {"x": 126, "y": 162, "width": 1, "height": 6})

    def test_auto_targets_naming_deduplication_and_cuts(self) -> None:
        config = _stub_config(
            self.tmp,
            mode="ok",
            scroll=[0, 0],
            document=[400, 300],
            elements=[
                {
                    "selector": "#one",
                    "box": [10, 10, 40, 20],
                    "color": [1, 2, 3],
                    "auto": True,
                    "name": "Save changes",
                    "prefix": "button",
                },
                {
                    "selector": "#two",
                    "box": [100, 10, 40, 20],
                    "color": [4, 5, 6],
                    "auto": True,
                    "name": "Save  Changes!!",
                    "prefix": "button",
                },
                {
                    "selector": "#three",
                    "box": [200, 10, 40, 20],
                    "color": [7, 8, 9],
                    "auto": True,
                    "name": "A" * 60,
                    "prefix": "input",
                },
                {
                    "selector": "#four",
                    "box": [300, 10, 40, 20],
                    "color": [10, 11, 12],
                    "auto": True,
                    "name": "X" * 250,
                    "prefix": "h2",
                },
            ],
        )
        result = self.capture(
            "file:///fixture/page.html",
            "--viewport",
            "400x300",
            "--scale",
            "1",
            "--auto-targets",
            config=config,
        )
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        targets = _read_json(self.project / "recipe.json")["targets"]
        self.assertEqual(
            targets["button-save-changes"],
            {"x": 10, "y": 10, "width": 40, "height": 20, "label": "Save changes"},
        )
        # The second element slugs to the same name and gets -2.
        self.assertEqual(targets["button-save-changes-2"]["x"], 100)
        self.assertEqual(targets["button-save-changes-2"]["label"], "Save  Changes!!")
        # The whole name cuts to 40 characters; the label cuts to 200.
        self.assertEqual(targets[f"input-{'a' * 60}"[:40]]["x"], 200)
        long_name = targets[("h2-" + "x" * 250)[:40]]
        self.assertEqual(long_name["label"], "X" * 200)
        for name in targets:
            self.assertLessEqual(len(name), 40, name)

    def test_explicit_target_names_win_over_automatic_ones(self) -> None:
        config = self.standard_config()
        result = self.capture(
            "file:///fixture/page.html",
            "--viewport",
            "400x300",
            "--scale",
            "1",
            "--target",
            "button-save-changes=#box-b",
            "--auto-targets",
            # A document screenshot, so the scroll offset (10, 6) applies
            # to both: box-b at 200 becomes 210.
            "--full-page",
            config=config,
        )
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        targets = _read_json(self.project / "recipe.json")["targets"]
        self.assertEqual(targets["button-save-changes"]["x"], 210)
        self.assertEqual(targets["button-save-changes-2"]["x"], 40)

    def test_capture_json_records_the_facts(self) -> None:
        result = self.capture(
            "file:///fixture/page.html",
            "--viewport",
            "400x300",
            "--scale",
            "2",
            "--target",
            "box-a=#box-a",
            config=self.standard_config(),
        )
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        record = _read_json(self.project / "capture.json")
        self.assertEqual(record["version"], 1)
        self.assertEqual(record["url"], "file:///fixture/page.html")
        self.assertEqual(record["viewport"], [400, 300])
        self.assertEqual(record["scale"], 2)
        self.assertFalse(record["full_page"])
        self.assertIn("stub", record["chrome_version"])
        self.assertEqual(record["document_size"], [400, 300])
        self.assertRegex(record["captured_at"], ISO_UTC)

    def test_full_page_capture_uses_the_document_size(self) -> None:
        config = _stub_config(
            self.tmp,
            mode="ok",
            scroll=[0, 0],
            document=[400, 900],
            elements=[],
        )
        result = self.capture(
            "file:///fixture/page.html",
            "--viewport",
            "400x300",
            "--scale",
            "2",
            "--full-page",
            config=config,
        )
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        with Image.open(self.project / "source") as source:
            self.assertEqual(source.size, (800, 1800))
        record = _read_json(self.project / "capture.json")
        self.assertTrue(record["full_page"])
        self.assertEqual(record["document_size"], [400, 900])

    def test_style_flag_behaves_as_on_create(self) -> None:
        result = self.capture(
            "file:///fixture/page.html",
            "--viewport",
            "400x300",
            "--scale",
            "1",
            "--style",
            "studio",
            config=self.standard_config(),
        )
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        self.assertEqual(_read_json(self.project / "recipe.json")["style"], "studio")

    def test_timeout_exits_4_and_leaves_nothing_behind(self) -> None:
        self._profiles_before = self.profile_dirs()
        config = _stub_config(self.tmp, mode="hang", document=[400, 300], elements=[])
        result = self.capture(
            "file:///fixture/page.html",
            "--viewport",
            "400x300",
            "--timeout",
            "2",
            config=config,
        )
        self.assert_failure(result, 4, "timed out", self.project)

    def test_chrome_exiting_early_exits_4(self) -> None:
        self._profiles_before = self.profile_dirs()
        config = _stub_config(self.tmp, mode="die", document=[400, 300], elements=[])
        result = self.capture(
            "file:///fixture/page.html",
            "--viewport",
            "400x300",
            config=config,
        )
        self.assert_failure(result, 4, "Chrome", self.project)

    def test_missing_chrome_executable_exits_4(self) -> None:
        self._profiles_before = self.profile_dirs()
        result = _run_cli(
            "capture",
            "file:///fixture/page.html",
            str(self.project),
            "--brief",
            "b",
            "--chrome",
            str(self.tmp / "no-such-chrome"),
            cwd=self.tmp,
        )
        self.assert_failure(result, 4, "Chrome was not found", self.project)

    def test_selector_with_no_match_exits_2_naming_the_target(self) -> None:
        self._profiles_before = self.profile_dirs()
        result = self.capture(
            "file:///fixture/page.html",
            "--viewport",
            "400x300",
            "--target",
            "ghost=#ghost",
            config=self.standard_config(),
        )
        self.assert_failure(result, 2, 'target "ghost" matched no visible element', self.project)

    def test_existing_project_directory_exits_2(self) -> None:
        self.project.mkdir()
        (self.project / "keep").write_text("keep")
        self._profiles_before = self.profile_dirs()
        result = self.capture(
            "file:///fixture/page.html",
            "--viewport",
            "400x300",
            config=self.standard_config(),
        )
        self.assertEqual(result.returncode, 2, msg=result.stderr)
        self.assertEqual((self.project / "keep").read_text(), "keep")
        self.assertEqual(list(self.project.iterdir()), [self.project / "keep"])

    def test_admission_limit_exits_2_without_a_project(self) -> None:
        self._profiles_before = self.profile_dirs()
        config = _stub_config(
            self.tmp,
            mode="ok",
            scroll=[0, 0],
            document=[6500, 6200],
            elements=[],
        )
        result = self.capture(
            "file:///fixture/page.html",
            "--viewport",
            "6500x6200",
            "--scale",
            "1",
            "--wait",
            "0",
            config=config,
        )
        self.assert_failure(result, 2, "admission", self.project)


class TestExpandCapture(CaptureFixture):
    """--expand: the two methods, the record, and every way it can fail."""

    def expand_config(self, document: tuple[int, int] = (400, 300), **overrides) -> Path:
        """A stub config whose page holds one scrolling panel."""
        expand = {
            "selector": "#log",
            "matches": True,
            "target": {
                "top": 0,
                "client_height": 200,
                "scroll_height": 1000,
                "viewport_grows": True,
                "style_grows": True,
                "overflow_y": "auto",
            },
            "ancestors": [],
        }
        expand.update(overrides)
        return _stub_config(
            self.tmp,
            mode="ok",
            scroll=[0, 0],
            document=list(document),
            elements=[],
            log=str(self.tmp / "calls.jsonl"),
            expand=expand,
        )

    def call_log(self, config: Path) -> list[dict]:
        """Every message the stub received, in order."""
        path = Path(json.loads(config.read_text())["log"])
        return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]

    def viewport_heights(self, config: Path) -> list[int]:
        """Every emulated viewport height the client asked for, in order."""
        return [
            entry["params"]["height"]
            for entry in self.call_log(config)
            if entry["method"] == "Emulation.setDeviceMetricsOverride"
        ]

    def expand_calls(self, config: Path, op: str) -> list[dict]:
        """Every page script the client ran for one expand operation."""
        return [
            entry
            for entry in self.call_log(config)
            if entry["method"] == "Runtime.evaluate"
            and f'const OP = "{op}";' in entry["params"].get("expression", "")
        ]

    def test_viewport_method_grows_the_emulated_viewport(self) -> None:
        config = self.expand_config(document=(400, 1100))
        result = self.capture(
            "file:///fixture/page.html",
            "--viewport",
            "400x300",
            "--scale",
            "1",
            "--expand",
            "#log",
            config=config,
        )
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        # The initial viewport, then one round that raised it by the panel's
        # overflow of 800 pixels.
        self.assertEqual(self.viewport_heights(config), [300, 1100])
        self.assertEqual(self.expand_calls(config, "style"), [])
        record = _read_json(self.project / "capture.json")
        self.assertEqual(
            record["expand"],
            {"selector": "#log", "methods": ["viewport"], "viewport_height": 1100},
        )
        # The screenshot covers the whole document.
        shots = [
            entry["params"]
            for entry in self.call_log(config)
            if entry["method"] == "Page.captureScreenshot"
        ]
        self.assertEqual(shots[0]["clip"]["height"], 1100)
        self.assertTrue(shots[0]["captureBeyondViewport"])
        with Image.open(self.project / "source") as source:
            self.assertEqual(source.size, (400, 1100))

    def test_style_method_opens_a_fixed_height_panel(self) -> None:
        config = self.expand_config(
            document=(400, 1000),
            target={
                "top": 0,
                "client_height": 200,
                "scroll_height": 1000,
                "viewport_grows": False,
                "style_grows": True,
                "overflow_y": "auto",
            },
        )
        result = self.capture(
            "file:///fixture/page.html",
            "--viewport",
            "400x300",
            "--scale",
            "1",
            "--expand",
            "#log",
            config=config,
        )
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        # The viewport round did not move the panel, so its growth was undone
        # before the style method opened the panel instead.
        self.assertEqual(self.viewport_heights(config), [300, 1100, 300])
        self.assertEqual(len(self.expand_calls(config, "style")), 1)
        record = _read_json(self.project / "capture.json")
        self.assertEqual(record["expand"]["methods"], ["style"])
        self.assertEqual(record["expand"]["viewport_height"], 300)

    def test_panel_with_nothing_to_scroll_changes_nothing(self) -> None:
        config = self.expand_config(
            target={
                "top": 0,
                "client_height": 200,
                "scroll_height": 200,
                "viewport_grows": True,
                "style_grows": True,
                "overflow_y": "auto",
            }
        )
        result = self.capture(
            "file:///fixture/page.html",
            "--viewport",
            "400x300",
            "--scale",
            "1",
            "--expand",
            "#log",
            config=config,
        )
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        self.assertEqual(self.viewport_heights(config), [300])
        record = _read_json(self.project / "capture.json")
        self.assertEqual(record["expand"]["methods"], [])
        self.assertEqual(record["expand"]["viewport_height"], 300)

    def test_selector_that_matches_nothing_exits_2(self) -> None:
        self._profiles_before = self.profile_dirs()
        config = self.expand_config()
        result = self.capture(
            "file:///fixture/page.html",
            "--viewport",
            "400x300",
            "--expand",
            "#ghost",
            config=config,
        )
        self.assert_failure(result, 2, "--expand selector matches nothing: #ghost", self.project)

    def test_panel_that_cannot_be_expanded_exits_2(self) -> None:
        self._profiles_before = self.profile_dirs()
        config = self.expand_config(
            target={
                "top": 0,
                "client_height": 200,
                "scroll_height": 1000,
                "viewport_grows": False,
                "style_grows": False,
                "overflow_y": "auto",
            }
        )
        result = self.capture(
            "file:///fixture/page.html",
            "--viewport",
            "400x300",
            "--expand",
            "#log",
            config=config,
        )
        self.assert_failure(
            result, 2, "--expand could not show the whole container: #log", self.project
        )

    def test_expanded_page_over_the_pixel_limit_exits_2(self) -> None:
        self._profiles_before = self.profile_dirs()
        config = self.expand_config(
            target={
                "top": 0,
                "client_height": 200,
                "scroll_height": 200000,
                "viewport_grows": True,
                "style_grows": True,
                "overflow_y": "auto",
            }
        )
        result = self.capture(
            "file:///fixture/page.html",
            "--viewport",
            "400x300",
            "--scale",
            "1",
            "--expand",
            "#log",
            config=config,
        )
        self.assert_failure(result, 2, "pixel admission limit", self.project)
        # The oversized viewport was never sent.
        self.assertEqual(self.viewport_heights(config), [300])

    def test_expand_given_twice_or_empty_exits_2(self) -> None:
        cases = [
            (("--expand", "#log", "--expand", "#log"), "may be given once"),
            (("--expand", ""), "needs a CSS selector"),
        ]
        for index, (args, word) in enumerate(cases):
            with self.subTest(index=index):
                self._profiles_before = self.profile_dirs()
                project = self.tmp / f"proj-{index}"
                result = self.capture(
                    "file:///fixture/page.html",
                    "--viewport",
                    "400x300",
                    *args,
                    config=self.expand_config(),
                    project=f"proj-{index}",
                )
                self.assert_failure(result, 2, word, project)

    def test_without_expand_the_record_and_the_calls_do_not_change(self) -> None:
        config = self.expand_config()
        result = self.capture(
            "file:///fixture/page.html",
            "--viewport",
            "400x300",
            "--scale",
            "1",
            config=config,
        )
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        record = _read_json(self.project / "capture.json")
        self.assertNotIn("expand", record)
        self.assertFalse(record["full_page"])
        # The protocol sequence is the one the command has always used.
        self.assertEqual(
            [entry["method"] for entry in self.call_log(config)],
            [
                "Browser.getVersion",
                "Target.createTarget",
                "Target.attachToTarget",
                "Page.enable",
                "Emulation.setDeviceMetricsOverride",
                "Page.navigate",
                "Runtime.evaluate",
                "Page.captureScreenshot",
                "Browser.close",
            ],
        )


class TestCaptureFlagValidation(CaptureFixture):
    def test_bad_flag_values_exit_2(self) -> None:
        config = self.standard_config()
        cases = [
            (("ftp://example.com/x", "--viewport", "400x300"), "http://, https:// or file://"),
            (("file:///x.html", "--viewport", "100x300"), "--viewport width"),
            (("file:///x.html", "--viewport", "1200x9000"), "--viewport height"),
            (("file:///x.html", "--viewport", "400 300"), "WIDTHxHEIGHT"),
            (("file:///x.html", "--viewport", "400x300", "--scale", "5"), "--scale"),
            (("file:///x.html", "--viewport", "400x300", "--scale", "0"), "--scale"),
            (("file:///x.html", "--viewport", "400x300", "--wait", "-1"), "--wait"),
            (("file:///x.html", "--viewport", "400x300", "--wait", "61000"), "--wait"),
            (("file:///x.html", "--viewport", "400x300", "--timeout", "0"), "--timeout"),
            (("file:///x.html", "--viewport", "400x300", "--timeout", "700"), "--timeout"),
            (("file:///x.html", "--viewport", "400x300", "--target", "Bad!=#a"), "must be"),
            (("file:///x.html", "--viewport", "400x300", "--target", "noequals"), "NAME=CSS"),
            (
                ("file:///x.html", "--viewport", "400x300", "--target", "a=#a", "--target", "a=#b"),
                "repeated",
            ),
        ]
        for index, (args, word) in enumerate(cases):
            with self.subTest(index=index):
                self._profiles_before = self.profile_dirs()
                project = self.tmp / f"proj-{index}"
                result = self.capture(*args, config=config, project=f"proj-{index}")
                self.assert_failure(result, 2, word, project)


def _real_chrome() -> str | None:
    try:
        from framecraft.capture import CaptureEnvironmentError, discover_chrome

        return discover_chrome(None)
    except CaptureEnvironmentError:
        return None


CHROME = _real_chrome()


class TestReadmeQuickstart(CaptureFixture):
    """The README's recipe fragment renders on a fresh capture."""

    def readme_fragment(self) -> dict:
        readme = (REPO / "README.md").read_text(encoding="utf-8")
        section = readme.split("### Capture a page and point at a control")[1]
        block = section.split("```json")[1].split("```")[0]
        # The block is a fragment of a recipe object, ready to merge.
        return json.loads("{" + block + "}")

    def test_the_readme_fragment_renders_on_a_stub_capture(self) -> None:
        config = _stub_config(
            self.tmp,
            mode="ok",
            document=[400, 300],
            elements=[
                {
                    "selector": "#id-search-field",
                    "box": [240, 100, 100, 50],
                    "color": [250, 55, 90],
                }
            ],
        )
        result = self.capture(
            "file:///fixture/page.html",
            "--viewport",
            "400x300",
            "--target",
            "search=#id-search-field",
            "--style",
            "studio",
            config=config,
        )
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        recipe = json.loads(result.stdout)
        self.assertIn("search", recipe["targets"])
        recipe.update(self.readme_fragment())
        (self.project / "recipe.json").write_text(json.dumps(recipe))
        output = self.tmp / "out.png"
        rendered = _run_cli("render", str(self.project), str(output), cwd=self.tmp)
        self.assertEqual(rendered.returncode, 0, msg=rendered.stderr)
        self.assertTrue(output.is_file())


@unittest.skipIf(CHROME is None, "no Chrome discovered for the real-browser tests")
class TestRealChromeCapture(CaptureFixture):
    """The real browser: box arithmetic and pixels on the static fixture."""

    URL = PAGE.resolve().as_uri()

    def _capture(self, project: str, *args: str):
        return _run_cli(
            "capture",
            self.URL,
            str(self.tmp / project),
            "--brief",
            "Real Chrome capture",
            "--chrome",
            CHROME,
            "--wait",
            "100",
            "--timeout",
            "60",
            *args,
            cwd=self.tmp,
        )

    def test_scale_1_and_2_boxes_hold_exactly_their_flat_colour(self) -> None:
        # CSS boxes: green (20, 16, 60, 40), blue (120, 60, 80, 50).
        cases = {
            "1": {
                "green": {"x": 20, "y": 16, "width": 60, "height": 40},
                "blue": {"x": 120, "y": 60, "width": 80, "height": 50},
                "amber": {"x": 240, "y": 120, "width": 50, "height": 50},
                "size": (400, 300),
            },
            "2": {
                "green": {"x": 40, "y": 32, "width": 120, "height": 80},
                "blue": {"x": 240, "y": 120, "width": 160, "height": 100},
                "amber": {"x": 480, "y": 240, "width": 100, "height": 100},
                "size": (800, 600),
            },
        }
        for scale, expected in cases.items():
            with self.subTest(scale=scale):
                project = f"proj-{scale}"
                result = self._capture(
                    project,
                    "--viewport",
                    "400x300",
                    "--scale",
                    scale,
                    "--target",
                    "green=#box-green",
                    "--target",
                    "blue=#box-blue",
                    "--target",
                    "amber=#box-amber",
                )
                self.assertEqual(result.returncode, 0, msg=result.stderr)
                targets = _read_json(self.tmp / project / "recipe.json")["targets"]
                with Image.open(self.tmp / project / "source") as source:
                    self.assertEqual(source.size, expected["size"])
                    for name, box in expected.items():
                        if name == "size":
                            continue
                        self.assertEqual(targets[name], box, name)
                        inside = (box["x"] + box["width"] // 2, box["y"] + box["height"] // 2)
                        colour = GREEN if name == "green" else BLUE if name == "blue" else None
                        if colour is not None:
                            self.assertEqual(source.getpixel(inside), colour, name)
                    # The device pixel just outside the green box is not green.
                    green = expected["green"]
                    outside = (green["x"] - 1, green["y"] + green["height"] // 2)
                    self.assertNotEqual(source.getpixel(outside), GREEN)

    def test_full_page_capture_height_follows_the_document(self) -> None:
        result = self._capture(
            "proj-full",
            "--viewport",
            "400x300",
            "--scale",
            "2",
            "--full-page",
            "--target",
            "green=#box-green",
        )
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        record = _read_json(self.tmp / "proj-full" / "capture.json")
        self.assertTrue(record["full_page"])
        document_height = record["document_size"][1]
        self.assertGreater(document_height, 300)
        with Image.open(self.tmp / "proj-full" / "source") as source:
            self.assertEqual(source.width, 800)
            self.assertGreaterEqual(source.height, 5200)
            self.assertLessEqual(abs(source.height - document_height * 2), 1)

    def test_auto_targets_name_the_real_controls(self) -> None:
        result = self._capture(
            "proj-auto",
            "--viewport",
            "400x300",
            "--scale",
            "1",
            "--auto-targets",
        )
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        targets = _read_json(self.tmp / "proj-auto" / "recipe.json")["targets"]
        expected = {
            "button-save-changes": "Save changes",
            "input-your-name": "Your name",
            "button-toggle-panel": "Toggle panel",
            "h2-settings": "Settings",
        }
        for name, label in expected.items():
            self.assertIn(name, targets, sorted(targets))
            self.assertEqual(targets[name]["label"], label)
        self.assertLessEqual(len(targets), 300)
        for entry in targets.values():
            self.assertGreater(entry["width"], 0)
            self.assertGreater(entry["height"], 0)


@unittest.skipIf(CHROME is None, "no Chrome discovered for the real-browser tests")
class TestRealChromeScrolledTargets(CaptureFixture):
    """The real browser: targets on a page that was scrolled before capture.

    The page holds one flat red button and scrolls to a fractional offset.
    A viewport screenshot shows the button at its viewport position and a
    document screenshot at its document position, so the two targets differ
    and each must cover the pixels Chrome actually painted.
    """

    def capture_scrolled(self, project: str, scale: int, full: bool, left: int):
        page = self.tmp / "scrolled.html"
        page.write_text(
            "<!doctype html><style>"
            "body{width:1400px;height:700px;margin:0}"
            f"button{{position:absolute;left:{left}px;top:170px;width:60px;height:40px;"
            "background:#ff0000;border:0;padding:0}"
            '</style><button aria-label="Red"></button>'
            "<script>const step = 1 / devicePixelRatio; scrollTo(30+step,40+step)</script>",
            encoding="utf-8",
        )
        return _run_cli(
            "capture",
            page.resolve().as_uri(),
            str(self.tmp / project),
            "--brief",
            "Real Chrome scrolled capture",
            "--chrome",
            CHROME,
            "--wait",
            "100",
            "--timeout",
            "60",
            "--viewport",
            "1200x300",
            "--scale",
            str(scale),
            "--target",
            "red=button",
            "--auto-targets",
            *(["--full-page"] if full else []),
            cwd=self.tmp,
        )

    def test_targets_cover_the_painted_button_in_both_origins(self) -> None:
        for scale, left in ((2, 140), (3, 140), (3, 1100)):
            for full in (False, True):
                with self.subTest(scale=scale, left=left, full_page=full):
                    project = f"proj-{scale}-{left}-{full}"
                    result = self.capture_scrolled(project, scale, full, left)
                    self.assertEqual(result.returncode, 0, msg=result.stderr)
                    with Image.open(self.tmp / project / "source") as source:
                        white = Image.new("RGB", source.size, "white")
                        painted = ImageChops.difference(source.convert("RGB"), white).getbbox()
                    self.assertIsNotNone(painted)
                    # Confirm the page actually scrolled by one extra device pixel.
                    origin = (
                        (left * scale, 170 * scale)
                        if full
                        else ((left - 30) * scale - 1, 130 * scale - 1)
                    )
                    self.assertEqual(painted[:2], origin)
                    targets = _read_json(self.tmp / project / "recipe.json")["targets"]
                    for name in ("red", "button-red"):
                        t = targets[name]
                        self.assertEqual(
                            (t["x"], t["y"], t["x"] + t["width"], t["y"] + t["height"]),
                            painted,
                            name,
                        )


@unittest.skipIf(CHROME is None, "no Chrome discovered for the real-browser tests")
class TestRealChromeExpand(CaptureFixture):
    """The real browser: an inner scrolling panel captured in full."""

    def capture_file(self, page: Path, project: str, *args: str):
        return _run_cli(
            "capture",
            page.resolve().as_uri(),
            str(self.tmp / project),
            "--brief",
            "Real Chrome expand capture",
            "--chrome",
            CHROME,
            "--wait",
            "100",
            "--timeout",
            "60",
            *args,
            cwd=self.tmp,
        )

    def test_app_shell_panel_is_captured_in_full(self) -> None:
        result = self.capture_file(
            SHELL,
            "proj-shell",
            "--viewport",
            "400x300",
            "--scale",
            "1",
            "--expand",
            "#panel",
            "--target",
            "last=#row-6",
            "--target",
            "foot=#footer",
        )
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        record = _read_json(self.tmp / "proj-shell" / "capture.json")
        self.assertEqual(record["expand"]["methods"], ["viewport"])
        self.assertEqual(record["expand"]["viewport_height"], 380)
        targets = _read_json(self.tmp / "proj-shell" / "recipe.json")["targets"]
        with Image.open(self.tmp / "proj-shell" / "source") as source:
            # Header 40 + six rows of 50 + footer 40.
            self.assertEqual(source.size, (400, 380))
            row = targets["last"]
            self.assertEqual(row, {"x": 0, "y": 290, "width": 400, "height": 50})
            centre = (row["x"] + row["width"] // 2, row["y"] + row["height"] // 2)
            self.assertEqual(source.getpixel(centre), AMBER)
            foot = targets["foot"]
            self.assertGreaterEqual(foot["y"], row["y"] + row["height"])
            self.assertEqual(foot["y"] + foot["height"], 380)

    def test_fixed_height_box_is_captured_in_full(self) -> None:
        result = self.capture_file(
            BOX,
            "proj-box",
            "--viewport",
            "400x300",
            "--scale",
            "1",
            "--expand",
            "#box",
            "--target",
            "last=#box-row-4",
        )
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        record = _read_json(self.tmp / "proj-box" / "capture.json")
        self.assertEqual(record["expand"]["methods"], ["style"])
        targets = _read_json(self.tmp / "proj-box" / "recipe.json")["targets"]
        with Image.open(self.tmp / "proj-box" / "source") as source:
            row = targets["last"]
            self.assertEqual(row, {"x": 0, "y": 220, "width": 400, "height": 60})
            centre = (row["x"] + row["width"] // 2, row["y"] + row["height"] // 2)
            self.assertEqual(source.getpixel(centre), SKY)

    def test_nested_box_and_panel_are_captured_in_full(self) -> None:
        result = self.capture_file(
            NESTED,
            "proj-nested",
            "--viewport",
            "400x300",
            "--scale",
            "1",
            "--expand",
            "#box",
            "--target",
            "boxlast=#box-row-4",
            "--target",
            "panellast=#panel-row-6",
        )
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        record = _read_json(self.tmp / "proj-nested" / "capture.json")
        self.assertEqual(record["expand"]["methods"], ["viewport", "style"])
        targets = _read_json(self.tmp / "proj-nested" / "recipe.json")["targets"]
        with Image.open(self.tmp / "proj-nested" / "source") as source:
            self.assertEqual(source.size, (400, 620))
            box_row = targets["boxlast"]
            self.assertEqual(box_row, {"x": 0, "y": 220, "width": 400, "height": 60})
            centre = (box_row["x"] + box_row["width"] // 2, box_row["y"] + box_row["height"] // 2)
            self.assertEqual(source.getpixel(centre), SKY)
            panel_row = targets["panellast"]
            self.assertEqual(panel_row, {"x": 0, "y": 530, "width": 400, "height": 50})
            centre = (
                panel_row["x"] + panel_row["width"] // 2,
                panel_row["y"] + panel_row["height"] // 2,
            )
            self.assertEqual(source.getpixel(centre), PURPLE)


if __name__ == "__main__":
    unittest.main()
