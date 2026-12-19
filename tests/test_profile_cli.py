"""CLI subprocess tests for a kept Chrome profile reused by --profile.

The same stub Chrome as the capture and record suites, logging its own
command line and pid and holding the profile through its SingletonLock the
way a real Chrome does, proves the profile contract end to end:
``capture --profile`` and ``record --profile`` settle the profile - marker,
mode and ``.gitignore`` - before Chrome is looked for, reserve it for the
whole command so a second framecraft command exits 4, pass the directory as
``--user-data-dir``, require the Chrome they started to hold the lock,
record ``"profile": "kept"`` and never delete the profile, on success or on
Chrome dying, hanging, being refused while another Chrome holds the lock or
failing to open the profile at all. A marker that is not exactly what
signin wrote, a mode open to other users, a ``.gitignore`` that is missing
or changed, and a path that cannot be resolved are refused before any
launch. The real-Chrome test, skipped when discovery finds no browser,
proves the point of it all: a ``localStorage`` flag a first capture leaves
in a kept profile is answered by the second, while two logged-out captures
never see it.
"""

from __future__ import annotations

import json
import os
import shutil
import signal
import stat
import subprocess
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from tests.test_capture_cli import STUB
from tests.test_cli_subprocess import PYTHON, REPO, _read_json, _run_cli
from tests.test_record_cli import STUB_RECORD

RETURNING = REPO / "tests" / "data" / "capture" / "returning.html"
MARKER_BYTES = b'{"version": 1}\n'
GITIGNORE_BYTES = b"*\n"
SEEN_BOX = {"x": 0, "y": 44, "width": 120, "height": 40}


def _real_chrome() -> str | None:
    try:
        from framecraft.capture import CaptureEnvironmentError, discover_chrome

        return discover_chrome(None)
    except CaptureEnvironmentError:
        return None


CHROME = _real_chrome()


def _reap(child: subprocess.Popen) -> None:
    """Kill a helper process and wait for it, so no test leaves one behind."""
    if child.poll() is None:
        child.kill()
        child.wait()


def _kill_group(child: subprocess.Popen) -> None:
    """Kill a session-leading CLI and its whole process group, then reap it.

    A failing test must leave no stub Chrome behind, and the stub shares the
    CLI's process group, so the cleanup signals the group, not just the CLI.
    The child is reaped and its pipes closed whatever the signal did, so the
    cleanup itself never leaves the test waiting on a dead reader.
    """
    try:
        os.killpg(child.pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        pass
    if child.poll() is None:
        child.kill()
    try:
        child.wait(timeout=10)
    except subprocess.TimeoutExpired:
        pass
    for stream in (child.stdout, child.stderr):
        if stream is not None:
            stream.close()


def _entry_shape(path: Path) -> tuple[int, int, str | None]:
    """The kind, size and link target of a directory entry, as it stands."""
    status = os.lstat(path)
    return (
        stat.S_IFMT(status.st_mode),
        status.st_size,
        os.readlink(path) if stat.S_ISLNK(status.st_mode) else None,
    )


class ProfileFixture(unittest.TestCase):
    """The profile commands on the real CLI, in a temporary tree."""

    def setUp(self) -> None:
        self._temp = tempfile.TemporaryDirectory(prefix="framecraft-profile-")
        self.addCleanup(self._temp.cleanup)
        self.tmp = Path(self._temp.name)
        self.argv_log = self.tmp / "argv.jsonl"

    def _cli(
        self, *args: str, env: dict[str, str] | None = None, timeout: float | None = None
    ) -> subprocess.CompletedProcess:
        """The real CLI in this tree, optionally under a hard timeout."""
        return _run_cli(*args, cwd=self.tmp, env=env, timeout=timeout)

    def stub_config(self, **extra: object) -> Path:
        """A stub config whose every launch is logged with its arguments and pid."""
        config: dict[str, object] = {"mode": "ok", "document": [400, 300], "elements": []}
        config |= extra
        config["argv_log"] = str(self.argv_log)
        path = self.tmp / f"stub-{len(list(self.tmp.glob('stub-*.json')))}.json"
        path.write_text(json.dumps(config))
        return path

    def argv_log_lines(self) -> list[dict]:
        """Every launch's logged line, its argv and its pid, in order."""
        if not self.argv_log.exists():
            return []
        lines = self.argv_log.read_text().splitlines()
        return [json.loads(line) for line in lines if line.strip()]

    def argv_entries(self) -> list[list[str]]:
        """Every launch's logged arguments, in order."""
        return [line["argv"] for line in self.argv_log_lines()]

    def signin(
        self,
        profile: Path,
        url: str,
        *args: str,
        config: Path | None = None,
        timeout: float | None = None,
    ) -> subprocess.CompletedProcess:
        env = {"FRAMECRAFT_CAPTURE_STUB_CONFIG": str(config)} if config is not None else {}
        return self._cli(
            "signin",
            str(profile),
            url,
            "--chrome",
            str(STUB),
            *args,
            env=env,
            timeout=timeout,
        )

    def capture(
        self,
        project: str,
        *args: str,
        config: Path | None = None,
        url: str = "file:///fixture/page.html",
        timeout: float | None = None,
        env: dict[str, str] | None = None,
    ) -> subprocess.CompletedProcess:
        env = dict(env or {})
        if config is not None:
            env["FRAMECRAFT_CAPTURE_STUB_CONFIG"] = str(config)
        return self._cli(
            "capture",
            url,
            str(self.tmp / project),
            "--brief",
            "Profile capture",
            "--viewport",
            "400x300",
            "--chrome",
            str(STUB),
            *args,
            env=env,
            timeout=timeout,
        )

    def record(
        self,
        script: Path,
        output: str,
        *args: str,
        config: Path | None = None,
        timeout: float | None = None,
    ) -> subprocess.CompletedProcess:
        env = {"FRAMECRAFT_CAPTURE_STUB_CONFIG": str(config)} if config is not None else {}
        return self._cli(
            "record",
            str(script),
            str(self.tmp / output),
            "--chrome",
            str(STUB),
            *args,
            env=env,
            timeout=timeout,
        )

    def record_script(self, name: str = "script.json") -> Path:
        path = self.tmp / name
        path.write_text(
            json.dumps(
                {
                    "version": 1,
                    "url": "file:///fixture/page.html",
                    "viewport": [400, 300],
                    "scale": 1,
                    "fps": 10,
                    "pointer": {"color": "#E4572E", "diameter": 24},
                    "steps": [{"click": "#button"}, {"wait": 200}],
                }
            )
        )
        return path

    def assert_marker(self, profile: Path) -> None:
        self.assertTrue(profile.is_dir())
        self.assertEqual((profile / "framecraft-profile.json").read_bytes(), MARKER_BYTES)

    def snapshot(self, path: Path) -> tuple[list[str], int]:
        """The sorted names inside a directory and its mode, to compare later."""
        return (
            sorted(entry.name for entry in os.scandir(path)),
            stat.S_IMODE(path.stat().st_mode),
        )

    def launch_directory(self) -> Path:
        """The --user-data-dir the most recent launch was given."""
        prefix = "--user-data-dir="
        arguments = self.argv_entries()[-1]
        user_data = next(argument for argument in arguments if argument.startswith(prefix))
        return Path(user_data[len(prefix) :])

    def assert_temporary_launch(self) -> None:
        """The most recent launch ran on a fresh framecraft-chrome- directory, now gone."""
        directory = self.launch_directory()
        self.assertEqual(directory.parent, Path(tempfile.gettempdir()))
        self.assertTrue(directory.name.startswith("framecraft-chrome-"), directory.name)
        self.assertFalse(directory.exists(), f"{directory} must be removed on exit")

    def prepare(self, name: str = "kept") -> Path:
        """One profile made through the stub signin, ready to be reused."""
        profile = self.tmp / name
        result = self.signin(profile, "file:///fixture/page.html", config=self.stub_config())
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        return profile

    def make_profile(self, name: str = "kept") -> Path:
        """One profile made by hand, as signin leaves one, with no Chrome launched."""
        profile = self.tmp / name
        profile.mkdir()
        profile.chmod(0o700)
        (profile / "framecraft-profile.json").write_bytes(MARKER_BYTES)
        (profile / ".gitignore").write_bytes(GITIGNORE_BYTES)
        return profile

    def did_not_open(self, profile: Path) -> str:
        """The message every command prints when its Chrome never held the profile."""
        return (
            f"Chrome did not open the profile {profile.resolve()}; another Chrome may hold it, "
            "or a managed UserDataDir policy may override --user-data-dir"
        )

    def start_signin(self, profile: Path, config: Path) -> subprocess.Popen:
        """Start one long-lived signin CLI in its own session, with its stub in its group.

        The cleanup kills the whole process group, so a failing test leaves
        neither the CLI nor its sleeping stub behind.
        """
        child = subprocess.Popen(
            [
                PYTHON,
                "-m",
                "framecraft",
                "signin",
                str(profile),
                "file:///fixture/page.html",
                "--chrome",
                str(STUB),
            ],
            cwd=str(self.tmp),
            env={
                **os.environ,
                "PYTHONPATH": str(REPO),
                "FRAMECRAFT_CAPTURE_STUB_CONFIG": str(config),
            },
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            start_new_session=True,
        )
        self.addCleanup(_kill_group, child)
        return child

    def wait_for_launch(self, child: subprocess.Popen, timeout: float = 20.0) -> dict:
        """The stub launch one running CLI logged, waited for; its argv log line."""
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if child.poll() is not None:
                self.fail(f"signin exited before the stub started: {child.returncode}")
            lines = self.argv_log_lines()
            if lines:
                return lines[-1]
            time.sleep(0.05)
        self.fail("the stub never started")

    def wait_for_lock(self, profile: Path, timeout: float = 20.0) -> None:
        """Wait until the stub Chrome has taken the profile's SingletonLock.

        The CLI reads the lock before it acts on a stop, so a signal sent
        from here on finds a Chrome the command sees holding the profile.
        """
        lock = profile / "SingletonLock"
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if os.path.lexists(lock):
                return
            time.sleep(0.05)
        self.fail(f"Chrome never took the lock in {profile}")

    def assert_gone(self, pid: int, timeout: float = 10.0) -> None:
        """A pid is no longer running, waited for rather than assumed."""
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            try:
                os.kill(pid, 0)
            except ProcessLookupError:
                return
            time.sleep(0.05)
        self.fail(f"pid {pid} is still running")

    def chrome_named_pid(self, name: str = "chromium") -> int:
        """A live process with the given executable name, as another Chrome would be.

        A copy of /bin/sleep with that name, started with a long argument and
        killed in cleanup. macOS kills a copied system binary at exec, so an
        ad-hoc signature puts the copy back on its feet; elsewhere the plain
        copy already runs.
        """
        binary = self.tmp / name
        shutil.copy("/bin/sleep", binary)
        binary.chmod(0o755)
        codesign = shutil.which("codesign")
        if codesign is not None:
            subprocess.run(
                [codesign, "-f", "-s", "-", str(binary)], check=False, capture_output=True
            )
        child = subprocess.Popen([str(binary), "30"])
        self.addCleanup(_reap, child)
        self.assertIsNone(child.poll(), "the named process must stay alive")
        return child.pid


class TestCaptureProfile(ProfileFixture):
    def test_missing_or_unmarked_profile_exits_2_without_creating_anything(self) -> None:
        plain = self.tmp / "plain"
        plain.mkdir()
        before = self.snapshot(plain)
        for index, path in enumerate([self.tmp / "missing", plain]):
            with self.subTest(index=index):
                project = f"proj-{index}"
                result = self.capture(project, "--profile", str(path), config=self.stub_config())
                self.assertEqual(result.returncode, 2, msg=result.stderr)
                self.assertEqual(result.stdout, "")
                self.assertIn("is not a framecraft profile", result.stderr)
                self.assertIn("signin", result.stderr)
                self.assertNotIn("Traceback", result.stderr)
                self.assertFalse((self.tmp / project).exists())
                self.assertEqual(self.argv_entries(), [], "no Chrome may be launched")
        # Nothing was created at the missing path, no Chrome ran on any
        # profile, and the unmarked directory is untouched.
        self.assertFalse((self.tmp / "missing").exists())
        self.assertEqual(self.snapshot(plain), before)

    def test_a_bad_profile_is_settled_before_chrome_is_looked_for(self) -> None:
        plain = self.tmp / "plain"
        plain.mkdir()
        before = self.snapshot(plain)
        result = self.capture(
            "proj",
            "--profile",
            str(plain),
            "--chrome",
            str(self.tmp / "no-such-chrome"),
            config=self.stub_config(),
        )
        self.assertEqual(result.returncode, 2, msg=result.stderr)
        self.assertIn("is not a framecraft profile", result.stderr)
        self.assertNotIn("Chrome was not found", result.stderr)
        self.assertEqual(self.argv_entries(), [], "no Chrome may be launched")
        self.assertEqual(self.snapshot(plain), before)

    def test_reuses_the_profile_and_records_it(self) -> None:
        profile = self.make_profile()
        result = self.capture("proj", "--profile", str(profile), config=self.stub_config())
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        # Chrome ran on the kept profile itself.
        launches = self.argv_entries()
        self.assertIn(f"--user-data-dir={profile.resolve()}", launches[-1])
        self.assert_marker(profile)
        # capture.json says the profile was kept, immediately before the
        # Chrome version, and never names the path.
        record = _read_json(self.tmp / "proj" / "capture.json")
        self.assertEqual(record["profile"], "kept")
        keys = list(record)
        self.assertEqual(keys.index("profile") + 1, keys.index("chrome_version"))
        self.assertNotIn(str(profile), json.dumps(record))
        # Without the flag: a fresh framecraft-chrome- temporary profile,
        # removed on exit, and no profile fact at all.
        plain = self.capture("proj-plain", config=self.stub_config())
        self.assertEqual(plain.returncode, 0, msg=plain.stderr)
        self.assertNotIn("profile", _read_json(self.tmp / "proj-plain" / "capture.json"))
        self.assert_temporary_launch()

    def test_a_profile_that_lost_its_gitignore_is_refused(self) -> None:
        valid = self.tmp / "valid-ignore"
        valid.write_bytes(GITIGNORE_BYTES)

        def missing(profile: Path) -> None:
            (profile / ".gitignore").unlink()

        def empty(profile: Path) -> None:
            (profile / ".gitignore").write_bytes(b"")

        def trailing(profile: Path) -> None:
            (profile / ".gitignore").write_bytes(b"*\n\n")

        def symlink(profile: Path) -> None:
            (profile / ".gitignore").unlink()
            (profile / ".gitignore").symlink_to(valid)

        cases = (
            ("missing", missing),
            ("empty", empty),
            ("trailing", trailing),
            ("symlink", symlink),
        )
        for name, mangle in cases:
            with self.subTest(gitignore=name):
                profile = self.make_profile(name)
                mangle(profile)
                before = _entry_shape(profile / ".gitignore") if name != "missing" else None
                # A missing .gitignore is the lost-protection failure that
                # points at signin; anything else at that name is a file
                # framecraft did not write and must not overwrite.
                expected = (
                    ("has lost its .gitignore", "framecraft signin")
                    if name == "missing"
                    else ("is not the file framecraft wrote", "remove it")
                )
                project = f"proj-{name}"
                result = self.capture(project, "--profile", str(profile), config=self.stub_config())
                self.assertEqual(result.returncode, 2, msg=result.stderr)
                for fragment in expected:
                    self.assertIn(fragment, result.stderr)
                self.assertIn(".gitignore", result.stderr)
                self.assertNotIn("Traceback", result.stderr)
                self.assertFalse((self.tmp / project).exists())
                script = self.record_script(f"script-{name}.json")
                output = f"out-{name}.webp"
                record_result = self.record(
                    script,
                    output,
                    "--profile",
                    str(profile),
                    config=self.stub_config(record=STUB_RECORD),
                )
                self.assertEqual(record_result.returncode, 2, msg=record_result.stderr)
                for fragment in expected:
                    self.assertIn(fragment, record_result.stderr)
                self.assertIn(".gitignore", record_result.stderr)
                self.assertFalse((self.tmp / output).exists())
                self.assertFalse((self.tmp / output.replace(".webp", ".report.json")).exists())
                self.assertEqual(self.argv_entries(), [], "no Chrome may be launched")
                self.assert_marker(profile)
                if before is not None:
                    self.assertEqual(_entry_shape(profile / ".gitignore"), before)

    def test_the_profile_survives_chrome_dying_and_hanging(self) -> None:
        profile = self.make_profile()
        die = self.stub_config(mode="die")
        result = self.capture("proj-die", "--profile", str(profile), config=die)
        self.assertEqual(result.returncode, 4, msg=result.stderr)
        self.assert_marker(profile)
        hang = self.stub_config(mode="hang")
        result = self.capture("proj-hang", "--profile", str(profile), "--timeout", "2", config=hang)
        self.assertEqual(result.returncode, 4, msg=result.stderr)
        self.assertIn("timed out", result.stderr)
        self.assert_marker(profile)
        # Both failures launched Chrome, exactly once each, on the kept
        # profile itself, and neither removed it.
        self.assertEqual(len(self.argv_entries()), 2)
        for launch in self.argv_entries():
            self.assertIn(f"--user-data-dir={profile.resolve()}", launch)


class TestRecordProfile(ProfileFixture):
    def test_unmarked_profile_exits_2(self) -> None:
        plain = self.tmp / "plain"
        plain.mkdir()
        before = self.snapshot(plain)
        script = self.record_script()
        result = self.record(
            script, "out.webp", "--profile", str(plain), config=self.stub_config(record=STUB_RECORD)
        )
        self.assertEqual(result.returncode, 2, msg=result.stderr)
        self.assertIn("is not a framecraft profile", result.stderr)
        self.assertFalse((self.tmp / "out.webp").exists())
        self.assertFalse((self.tmp / "out.report.json").exists())
        self.assertEqual(self.argv_entries(), [], "no Chrome may be launched")
        self.assertEqual(self.snapshot(plain), before)

    def test_a_bad_profile_is_settled_before_chrome_is_looked_for(self) -> None:
        plain = self.tmp / "plain"
        plain.mkdir()
        script = self.record_script()
        result = self.record(
            script,
            "out.webp",
            "--profile",
            str(plain),
            "--chrome",
            str(self.tmp / "no-such-chrome"),
            config=self.stub_config(record=STUB_RECORD),
        )
        self.assertEqual(result.returncode, 2, msg=result.stderr)
        self.assertIn("is not a framecraft profile", result.stderr)
        self.assertNotIn("Chrome was not found", result.stderr)
        self.assertEqual(self.argv_entries(), [], "no Chrome may be launched")

    def test_reuses_the_profile_and_leaves_it_in_place(self) -> None:
        profile = self.make_profile()
        script = self.record_script()
        result = self.record(
            script,
            "out.webp",
            "--profile",
            str(profile),
            config=self.stub_config(record=STUB_RECORD),
        )
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        launches = self.argv_entries()
        self.assertIn(f"--user-data-dir={profile.resolve()}", launches[-1])
        self.assert_marker(profile)
        report = _read_json(self.tmp / "out.report.json")
        self.assertEqual(report["profile"], "kept")
        keys = list(report)
        self.assertEqual(keys.index("profile") + 1, keys.index("chrome_version"))
        self.assertNotIn(str(profile), json.dumps(report))

    def test_without_the_flag_a_temporary_profile_is_used_and_not_recorded(self) -> None:
        script = self.record_script()
        result = self.record(script, "out.webp", config=self.stub_config(record=STUB_RECORD))
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        self.assertNotIn("profile", _read_json(self.tmp / "out.report.json"))
        self.assert_temporary_launch()

    def test_the_profile_survives_the_stub_dying(self) -> None:
        profile = self.make_profile()
        script = self.record_script()
        die = self.stub_config(mode="die", record=STUB_RECORD)
        result = self.record(script, "out-die.webp", "--profile", str(profile), config=die)
        self.assertEqual(result.returncode, 4, msg=result.stderr)
        self.assertIn("Chrome", result.stderr)
        self.assertFalse((self.tmp / "out-die.webp").exists())
        self.assertFalse((self.tmp / "out-die.report.json").exists())
        # The failure still launched Chrome, exactly once, on the kept
        # profile, and left the profile in place.
        self.assertEqual(len(self.argv_entries()), 1)
        self.assertIn(f"--user-data-dir={profile.resolve()}", self.argv_entries()[0])
        self.assert_marker(profile)

    def test_the_profile_survives_a_deadline(self) -> None:
        # Record has no flag for a short deadline, so the hang runs through
        # the function, as the record suite's own deadline test does.
        from framecraft.record.recorder import RecordEnvironmentError, record_media

        profile = self.make_profile()
        hang = self.stub_config(mode="hang", record=STUB_RECORD)
        with mock.patch.dict(os.environ, {"FRAMECRAFT_CAPTURE_STUB_CONFIG": str(hang)}):
            with self.assertRaises(RecordEnvironmentError) as caught:
                record_media(
                    self.record_script(),
                    self.tmp / "out.webp",
                    chrome_path=str(STUB),
                    profile=profile,
                    deadline_seconds=2,
                )
        self.assertIn("timed out", str(caught.exception))
        self.assertEqual(len(self.argv_entries()), 1)
        self.assertIn(f"--user-data-dir={profile.resolve()}", self.argv_entries()[0])
        self.assertFalse((self.tmp / "out.webp").exists())
        self.assertFalse((self.tmp / "out.report.json").exists())
        self.assert_marker(profile)


class TestSymlinkLoop(ProfileFixture):
    """A profile path that cannot be resolved is refused, not a crash."""

    def test_a_symlink_loop_is_refused_by_all_three_commands(self) -> None:
        a = self.tmp / "a"
        b = self.tmp / "b"
        a.symlink_to(b)
        b.symlink_to(a)
        script = self.record_script()
        results = [
            self.signin(a, "file:///fixture/page.html", config=self.stub_config()),
            self.capture("proj", "--profile", str(a), config=self.stub_config()),
            self.record(
                script, "out.webp", "--profile", str(a), config=self.stub_config(record=STUB_RECORD)
            ),
        ]
        for command, result in zip(("signin", "capture", "record"), results, strict=True):
            with self.subTest(command=command):
                self.assertEqual(result.returncode, 2, msg=result.stderr)
                self.assertIn("framecraft:", result.stderr)
                # The path itself is refused, not only its arguments: a base
                # that stopped resolving it would fail here.
                self.assertRegex(
                    result.stderr, r"cannot resolve the profile path|is not a framecraft profile"
                )
                self.assertNotIn("Traceback", result.stderr)
        self.assertEqual(self.argv_entries(), [], "no Chrome may be launched")
        self.assertFalse((self.tmp / "proj").exists())
        self.assertFalse((self.tmp / "out.webp").exists())


class TestMarkerShape(ProfileFixture):
    """A marker that is not exactly what signin wrote is not a marker."""

    def test_a_symlinked_marker_is_refused_by_capture_and_signin(self) -> None:
        real = self.make_profile("real")
        linked = self.tmp / "linked"
        linked.mkdir()
        (linked / "framecraft-profile.json").symlink_to(real / "framecraft-profile.json")
        before = self.snapshot(linked)
        result = self.capture("proj", "--profile", str(linked), config=self.stub_config())
        self.assertEqual(result.returncode, 2, msg=result.stderr)
        self.assertIn("is not a framecraft profile", result.stderr)
        self.assertNotIn("Traceback", result.stderr)
        self.assertFalse((self.tmp / "proj").exists())
        self.assertEqual(self.argv_entries(), [], "no Chrome may be launched")
        signin_result = self.signin(linked, "file:///fixture/page.html", config=self.stub_config())
        self.assertEqual(signin_result.returncode, 2, msg=signin_result.stderr)
        self.assertIn("is not a framecraft profile", signin_result.stderr)
        self.assertNotIn("Traceback", signin_result.stderr)
        self.assertEqual(self.argv_entries(), [], "no Chrome may be launched")
        self.assertEqual(self.snapshot(linked), before)
        # The profile the link pointed at is untouched too.
        self.assert_marker(real)

    def test_a_fifo_marker_is_refused_by_capture_and_signin(self) -> None:
        profile = self.tmp / "fifo"
        profile.mkdir()
        os.mkfifo(profile / "framecraft-profile.json")
        before = self.snapshot(profile)
        config = self.stub_config()
        # The hard timeout proves a FIFO cannot park the command on open().
        result = self.capture("proj", "--profile", str(profile), config=config, timeout=10)
        self.assertEqual(result.returncode, 2, msg=result.stderr)
        self.assertIn("is not a framecraft profile", result.stderr)
        self.assertNotIn("Traceback", result.stderr)
        self.assertFalse((self.tmp / "proj").exists())
        self.assertEqual(self.argv_entries(), [], "no Chrome may be launched")
        signin_result = self.signin(profile, "file:///fixture/page.html", config=config, timeout=10)
        self.assertEqual(signin_result.returncode, 2, msg=signin_result.stderr)
        self.assertIn("is not a framecraft profile", signin_result.stderr)
        self.assertNotIn("Traceback", signin_result.stderr)
        self.assertEqual(self.snapshot(profile), before)

    def test_a_marker_with_trailing_bytes_is_not_a_profile(self) -> None:
        # The marker must be exactly framecraft's bytes: a hand-edited file
        # that keeps the JSON and adds to it is not a profile.
        profile = self.make_profile()
        marker = profile / "framecraft-profile.json"
        marker.write_bytes(MARKER_BYTES + b"\n")
        result = self.capture("proj", "--profile", str(profile), config=self.stub_config())
        self.assertEqual(result.returncode, 2, msg=result.stderr)
        self.assertIn("is not a framecraft profile", result.stderr)
        self.assertNotIn("Traceback", result.stderr)
        self.assertFalse((self.tmp / "proj").exists())
        self.assertEqual(self.argv_entries(), [], "no Chrome may be launched")
        self.assertEqual(
            marker.read_bytes(), MARKER_BYTES + b"\n", "the file must be left as it was"
        )


class TestProfileMode(ProfileFixture):
    """A kept profile must be closed to other users, as signin leaves it."""

    def test_a_profile_open_to_other_users_is_refused_by_capture_and_record(self) -> None:
        profile = self.make_profile()
        profile.chmod(0o755)
        before = self.snapshot(profile)
        result = self.capture("proj", "--profile", str(profile), config=self.stub_config())
        self.assertEqual(result.returncode, 2, msg=result.stderr)
        self.assertIn("chmod 700", result.stderr)
        self.assertNotIn("Traceback", result.stderr)
        self.assertFalse((self.tmp / "proj").exists())
        script = self.record_script()
        record_result = self.record(
            script,
            "out.webp",
            "--profile",
            str(profile),
            config=self.stub_config(record=STUB_RECORD),
        )
        self.assertEqual(record_result.returncode, 2, msg=record_result.stderr)
        self.assertIn("chmod 700", record_result.stderr)
        self.assertFalse((self.tmp / "out.webp").exists())
        self.assertEqual(self.argv_entries(), [], "no Chrome may be launched")
        self.assertEqual(self.snapshot(profile), before)


class TestProfileHeld(ProfileFixture):
    """A Chrome that never took the profile's lock is not running on it."""

    def protocol_calls(self, log: Path) -> list[str]:
        """The CDP methods the stub received, from its protocol log."""
        if not log.exists():
            return []
        lines = log.read_text().splitlines()
        return [json.loads(line)["method"] for line in lines if line.strip()]

    def test_capture_and_record_exit_4_when_the_stub_chrome_does_not_hold_it(self) -> None:
        cases = (
            ("absent-lock", {"no_lock": True}),
            ("wrong-pid", {"lock_pid": os.getpid()}),
        )
        for name, extra in cases:
            with self.subTest(config=name):
                profile = self.make_profile(name)
                before = self.snapshot(profile)
                capture_log = self.tmp / f"calls-capture-{name}.jsonl"
                project = f"proj-{name}"
                config = self.stub_config(log=str(capture_log), **extra)
                result = self.capture(project, "--profile", str(profile), config=config)
                self.assertEqual(result.returncode, 4, msg=result.stderr)
                self.assertIn(self.did_not_open(profile), result.stderr)
                self.assertNotIn("Traceback", result.stderr)
                self.assertFalse((self.tmp / project).exists())
                self.assert_marker(profile)
                # The Chrome that failed to hold the profile was never sent
                # to the site, though it did answer the session.
                calls = self.protocol_calls(capture_log)
                self.assertTrue(calls, "the stub must have answered the capture session")
                self.assertNotIn("Page.navigate", calls)
                record_log = self.tmp / f"calls-record-{name}.jsonl"
                script = self.record_script(f"script-{name}.json")
                output = f"out-{name}.webp"
                record_result = self.record(
                    script,
                    output,
                    "--profile",
                    str(profile),
                    config=self.stub_config(log=str(record_log), record=STUB_RECORD, **extra),
                )
                self.assertEqual(record_result.returncode, 4, msg=record_result.stderr)
                self.assertIn(self.did_not_open(profile), record_result.stderr)
                self.assertFalse((self.tmp / output).exists())
                self.assertFalse((self.tmp / f"out-{name}.report.json").exists())
                self.assert_marker(profile)
                if name == "absent-lock":
                    # Nothing at all was added to the profile. The wrong-pid
                    # stub leaves its own lock behind, as a Chrome would.
                    self.assertEqual(self.snapshot(profile), before)
                record_calls = self.protocol_calls(record_log)
                self.assertTrue(record_calls, "the stub must have answered the record session")
                self.assertNotIn("Page.navigate", record_calls)


class TestProfileInUse(ProfileFixture):
    """A live SingletonLock naming a running Chrome refuses the profile."""

    def lock(self, profile: Path, pid: int) -> None:
        path = profile / "SingletonLock"
        if os.path.lexists(path):
            path.unlink()
        path.symlink_to(f"host-{pid}")

    def dead_pid(self) -> int:
        child = subprocess.Popen(["sleep", "30"])
        child.terminate()
        child.wait()
        return child.pid

    def test_a_lock_naming_a_live_chrome_exits_4_and_launches_no_chrome(self) -> None:
        profile = self.make_profile()
        pid = self.chrome_named_pid()
        self.lock(profile, pid)
        before = self.snapshot(profile)
        message = (
            f"the profile {profile.resolve()} is open in another Chrome (pid {pid}); "
            "quit that Chrome first"
        )
        # capture
        result = self.capture("proj", "--profile", str(profile), config=self.stub_config())
        self.assertEqual(result.returncode, 4, msg=result.stderr)
        self.assertIn(message, result.stderr)
        self.assertNotIn("Traceback", result.stderr)
        self.assertFalse((self.tmp / "proj").exists())
        self.assertEqual(self.argv_entries(), [], "no Chrome may be launched")
        # record
        script = self.record_script()
        record_result = self.record(
            script,
            "out.webp",
            "--profile",
            str(profile),
            config=self.stub_config(record=STUB_RECORD),
        )
        self.assertEqual(record_result.returncode, 4, msg=record_result.stderr)
        self.assertIn(message, record_result.stderr)
        self.assertFalse((self.tmp / "out.webp").exists())
        self.assertFalse((self.tmp / "out.report.json").exists())
        self.assertEqual(self.argv_entries(), [], "no Chrome may be launched")
        # signin
        signin_result = self.signin(profile, "file:///fixture/page.html", config=self.stub_config())
        self.assertEqual(signin_result.returncode, 4, msg=signin_result.stderr)
        self.assertIn(message, signin_result.stderr)
        # Nothing launched Chrome at all, and nothing was written.
        self.assertEqual(self.argv_entries(), [])
        self.assertEqual(self.snapshot(profile), before)

    def test_a_lock_naming_this_test_process_is_ignored(self) -> None:
        # The pid is alive but its name is not a Chrome's, so the lock is
        # not another Chrome's claim on the profile.
        profile = self.make_profile()
        self.lock(profile, os.getpid())
        result = self.capture("proj", "--profile", str(profile), config=self.stub_config())
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        self.assert_marker(profile)

    def test_a_lock_naming_a_dead_process_is_ignored(self) -> None:
        profile = self.make_profile()
        self.lock(profile, self.dead_pid())
        result = self.capture("proj", "--profile", str(profile), config=self.stub_config())
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        self.assert_marker(profile)

    def test_a_ps_that_cannot_look_refuses_a_live_pid_and_ignores_a_dead_one(self) -> None:
        # A ps without -p (BusyBox) exits nonzero for every pid. That must
        # not read as "the process is gone": a live pid then refuses the
        # profile, and only a pid that really is gone is ignored.
        tools = self.tmp / "tools"
        tools.mkdir()
        fake_ps = tools / "ps"
        fake_ps.write_text("#!/bin/sh\nexit 1\n")
        fake_ps.chmod(0o755)
        env = {"PATH": f"{tools}{os.pathsep}{os.environ['PATH']}"}
        profile = self.make_profile()
        self.lock(profile, os.getpid())
        result = self.capture(
            "proj-live", "--profile", str(profile), config=self.stub_config(), env=env
        )
        self.assertEqual(result.returncode, 4, msg=result.stderr)
        self.assertIn(f"is open in another Chrome (pid {os.getpid()})", result.stderr)
        self.assertEqual(self.argv_entries(), [], "no Chrome may be launched")
        # A dead pid, and zero, which names no process at all.
        for index, pid in enumerate((self.dead_pid(), 0)):
            with self.subTest(pid=pid):
                self.lock(profile, pid)
                result = self.capture(
                    f"proj-gone-{index}",
                    "--profile",
                    str(profile),
                    config=self.stub_config(),
                    env=env,
                )
                self.assertEqual(result.returncode, 0, msg=result.stderr)
                self.assert_marker(profile)

    def test_the_lock_blocks_only_names_that_look_like_a_chrome(self) -> None:
        profile = self.make_profile()
        cases = (
            ("monochrome", False),
            ("chromedriver", False),
            ("chromium", True),
            ("Google Chrome", True),
        )
        for index, (name, blocks) in enumerate(cases):
            with self.subTest(name=name):
                launches_before = len(self.argv_entries())
                pid = self.chrome_named_pid(name)
                self.lock(profile, pid)
                project = f"proj-{index}"
                result = self.capture(project, "--profile", str(profile), config=self.stub_config())
                if blocks:
                    self.assertEqual(result.returncode, 4, msg=result.stderr)
                    self.assertIn(f"is open in another Chrome (pid {pid})", result.stderr)
                    self.assertFalse((self.tmp / project).exists())
                    self.assertEqual(
                        len(self.argv_entries()), launches_before, "no Chrome may be launched"
                    )
                else:
                    self.assertEqual(result.returncode, 0, msg=result.stderr)
                self.assert_marker(profile)


@unittest.skipIf(CHROME is None, "no Chrome discovered for the real-browser tests")
class TestRealChromeProfile(ProfileFixture):
    """The real browser: a kept profile remembers, a fresh one cannot."""

    URL = RETURNING.resolve().as_uri()

    def capture_real(self, project: str, *args: str) -> subprocess.CompletedProcess:
        return self._cli(
            "capture",
            self.URL,
            str(self.tmp / project),
            "--brief",
            "Real Chrome profile capture",
            "--chrome",
            CHROME,
            "--wait",
            "100",
            "--timeout",
            "60",
            "--scale",
            "1",
            "--target",
            "seen=#seen",
            *args,
        )

    def test_the_second_capture_sees_what_the_first_left_behind(self) -> None:
        profile = self.make_profile()
        first = self.capture_real("proj-first", "--profile", str(profile))
        self.assertEqual(first.returncode, 2, msg=first.stderr)
        self.assertIn('target "seen" matched no visible element', first.stderr)
        second = self.capture_real("proj-second", "--profile", str(profile))
        self.assertEqual(second.returncode, 0, msg=second.stderr)
        targets = _read_json(self.tmp / "proj-second" / "recipe.json")["targets"]
        self.assertEqual(targets["seen"], SEEN_BOX)
        self.assertEqual(_read_json(self.tmp / "proj-second" / "capture.json")["profile"], "kept")
        # Without the profile every capture starts logged out.
        third = self.capture_real("proj-third")
        self.assertEqual(third.returncode, 2, msg=third.stderr)
        fourth = self.capture_real("proj-fourth")
        self.assertEqual(fourth.returncode, 2, msg=fourth.stderr)


if __name__ == "__main__":
    unittest.main()
