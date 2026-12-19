"""CLI subprocess tests for ``framecraft signin``: one visible Chrome.

The same stub Chrome as the capture and record suites, logging its own
command line and pid and holding the profile through its SingletonLock the
way a real Chrome does, proves the profile contract end to end: ``signin``
creates or adopts the profile directory with its marker and ``.gitignore``
at mode 0700, refusing at either name a file it did not write, rolling back
the files it made when a write fails, and launching an ordinary window (no
pipe, no headless, no automation flag) that must take the profile's lock
within the grace period before it counts as the sign-in Chrome. The command
ends on the window's own quit with the shared JSON result, on Ctrl-C or on
SIGTERM, which stops the Chrome it started and still exits 0 once the lock
was seen; a stop before that, or a Chrome that never holds the profile, is
the exit-4 environment failure. The profile fixture, the CLI runner and the
process helpers come from ``tests.test_profile_cli``, as the capture and
record suites import theirs from each other.
"""

from __future__ import annotations

import json
import os
import resource
import signal
import stat
import subprocess
import time
import unittest
from contextlib import redirect_stderr
from io import StringIO
from pathlib import Path
from unittest import mock

from tests.test_capture_cli import STUB
from tests.test_cli_subprocess import PYTHON, REPO
from tests.test_profile_cli import (
    GITIGNORE_BYTES,
    MARKER_BYTES,
    ProfileFixture,
    _entry_shape,
)
from tests.test_record_cli import STUB_RECORD


class TestSignin(ProfileFixture):
    def test_creates_the_profile_and_launches_an_ordinary_chrome(self) -> None:
        profile = self.tmp / "kept"
        result = self.signin(profile, "file:///fixture/page.html", config=self.stub_config())
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        # The directory is created at mode 0700 with the exact marker and
        # gitignore bytes, and the JSON names all three facts.
        self.assertEqual(stat.S_IMODE(profile.stat().st_mode), 0o700)
        self.assertEqual((profile / "framecraft-profile.json").read_bytes(), MARKER_BYTES)
        self.assertEqual((profile / ".gitignore").read_bytes(), GITIGNORE_BYTES)
        self.assertEqual(
            json.loads(result.stdout),
            {
                "profile": str(profile.resolve()),
                "created": True,
                "url": "file:///fixture/page.html",
            },
        )
        # The window is an ordinary browser: the exact argument list, with
        # no headless flag, no pipe and no automation marker.
        self.assertEqual(
            self.argv_entries(),
            [
                [
                    f"--user-data-dir={profile.resolve()}",
                    "--no-first-run",
                    "--no-default-browser-check",
                    "file:///fixture/page.html",
                ]
            ],
        )
        # A second signin finds the profile, does not re-create it and
        # launches Chrome on it again.
        second = self.signin(profile, "file:///fixture/page.html", config=self.stub_config())
        self.assertEqual(second.returncode, 0, msg=second.stderr)
        self.assertEqual(json.loads(second.stdout)["created"], False)

    def test_adopts_an_existing_empty_directory(self) -> None:
        profile = self.tmp / "empty"
        profile.mkdir()
        result = self.signin(profile, "file:///fixture/page.html", config=self.stub_config())
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        self.assertEqual(json.loads(result.stdout)["created"], True)
        self.assertEqual(stat.S_IMODE(profile.stat().st_mode), 0o700)
        self.assert_marker(profile)
        self.assertEqual((profile / ".gitignore").read_bytes(), GITIGNORE_BYTES)

    def test_restores_the_gitignore_on_an_existing_profile(self) -> None:
        profile = self.prepare()
        (profile / ".gitignore").unlink()
        result = self.signin(profile, "file:///fixture/page.html", config=self.stub_config())
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        self.assertEqual(json.loads(result.stdout)["created"], False)
        self.assertEqual((profile / ".gitignore").read_bytes(), GITIGNORE_BYTES)
        self.assert_marker(profile)

    def test_resets_the_mode_of_a_profile_open_to_other_users(self) -> None:
        profile = self.make_profile()
        profile.chmod(0o755)
        result = self.signin(profile, "file:///fixture/page.html", config=self.stub_config())
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        self.assertEqual(stat.S_IMODE(profile.stat().st_mode), 0o700)
        self.assert_marker(profile)

    def test_refuses_paths_that_are_not_profiles(self) -> None:
        plain = self.tmp / "plain"
        plain.mkdir()
        (plain / "keep.txt").write_text("keep")
        marked = self.tmp / "marked"
        marked.mkdir()
        (marked / "framecraft-profile.json").write_text('{"version": 2}\n')
        a_file = self.tmp / "a-file"
        a_file.write_text("not a directory")
        cases = [
            (plain, "keep.txt", "keep"),
            (marked, "framecraft-profile.json", '{"version": 2}\n'),
            (a_file, None, "not a directory"),
        ]
        for path, member, content in cases:
            with self.subTest(path=path.name):
                before = self.snapshot(path) if path.is_dir() else None
                result = self.signin(path, "file:///fixture/page.html", config=self.stub_config())
                self.assertEqual(result.returncode, 2, msg=result.stderr)
                self.assertEqual(result.stdout, "")
                self.assertIn("framecraft:", result.stderr)
                self.assertIn("is not a framecraft profile", result.stderr)
                self.assertNotIn("Traceback", result.stderr)
                if member is None:
                    self.assertEqual(path.read_text(), content)
                else:
                    self.assertEqual((path / member).read_text(), content)
                if before is not None:
                    self.assertEqual(self.snapshot(path), before)
        self.assertFalse(self.argv_log.exists(), "no Chrome may be launched")
        # A bad URL scheme rejects before anything is written.
        missing = self.tmp / "missing-profile"
        result = self.signin(missing, "ftp://example.com/x", config=self.stub_config())
        self.assertEqual(result.returncode, 2, msg=result.stderr)
        self.assertIn("URL must start with", result.stderr)
        self.assertFalse(missing.exists())
        self.assertFalse(self.argv_log.exists())

    def test_a_url_the_parser_cannot_split_rejects_without_a_traceback(self) -> None:
        # "ftp://[" cannot be split, so it must land as a scheme error, not a crash.
        missing = self.tmp / "missing-profile"
        result = self.signin(missing, "ftp://[", config=self.stub_config())
        self.assertEqual(result.returncode, 2, msg=result.stderr)
        self.assertIn("URL must start with", result.stderr)
        self.assertNotIn("Traceback", result.stderr)
        self.assertFalse(missing.exists())
        self.assertFalse(self.argv_log.exists())
        capture_result = self.capture("proj", url="ftp://[", config=self.stub_config())
        self.assertEqual(capture_result.returncode, 2, msg=capture_result.stderr)
        self.assertIn("URL must start with", capture_result.stderr)
        self.assertNotIn("Traceback", capture_result.stderr)
        self.assertFalse((self.tmp / "proj").exists())

    @unittest.skipIf(os.geteuid() == 0, "root can list any directory")
    def test_a_directory_it_cannot_list_exits_2_without_a_traceback(self) -> None:
        profile = self.tmp / "sealed"
        profile.mkdir()
        profile.chmod(0o000)
        self.addCleanup(profile.chmod, 0o700)
        result = self.signin(profile, "file:///fixture/page.html", config=self.stub_config())
        self.assertEqual(result.returncode, 2, msg=result.stderr)
        self.assertIn("cannot prepare the profile", result.stderr)
        self.assertNotIn("Traceback", result.stderr)
        self.assertFalse(self.argv_log.exists())

    def test_environment_failures_exit_4(self) -> None:
        # A missing --chrome path is discovery's failure, before the
        # profile is even created.
        result = self.signin(
            self.tmp / "kept",
            "file:///fixture/page.html",
            "--chrome",
            str(self.tmp / "no-such-chrome"),
        )
        self.assertEqual(result.returncode, 4, msg=result.stderr)
        self.assertIn("Chrome was not found", result.stderr)
        self.assertFalse((self.tmp / "kept").exists())
        # A Chrome that exits nonzero is a BrowserError; the profile was
        # still prepared.
        config = self.stub_config(signin_exit=3)
        result = self.signin(self.tmp / "kept", "file:///fixture/page.html", config=config)
        self.assertEqual(result.returncode, 4, msg=result.stderr)
        self.assertIn("Chrome exited with code 3", result.stderr)
        self.assert_marker(self.tmp / "kept")

    def test_a_chrome_that_exits_0_without_the_lock_exits_4(self) -> None:
        # Chrome ran and exited cleanly, but never showed it held the
        # profile, so the sign-in is not over.
        profile = self.tmp / "kept"
        config = self.stub_config(no_lock=True)
        result = self.signin(profile, "file:///fixture/page.html", config=config)
        self.assertEqual(result.returncode, 4, msg=result.stderr)
        self.assertEqual(result.stdout, "")
        self.assertIn(self.did_not_open(profile), result.stderr)
        self.assertNotIn("Traceback", result.stderr)
        self.assert_marker(profile)

    def test_a_lock_naming_another_live_process_exits_4(self) -> None:
        # Chrome exited 0, but the lock it left names another process, so
        # the Chrome signin started never showed it held the profile.
        profile = self.tmp / "kept"
        config = self.stub_config(lock_pid=os.getpid())
        result = self.signin(profile, "file:///fixture/page.html", config=config)
        self.assertEqual(result.returncode, 4, msg=result.stderr)
        self.assertIn(self.did_not_open(profile), result.stderr)
        self.assertNotIn("Traceback", result.stderr)
        self.assert_marker(profile)

    def test_a_chrome_that_never_takes_the_lock_fails_in_process(self) -> None:
        # The same failure through the function itself, with the hold
        # deadline cut to half a second and the stub sleeping far longer.
        from framecraft.browser import BrowserError
        from framecraft.signin import signin_profile

        profile = self.tmp / "kept"
        config = self.stub_config(no_lock=True, signin_sleep=30)
        started = time.monotonic()
        with (
            mock.patch("framecraft.signin._HOLD_SECONDS", 0.5),
            mock.patch.dict(os.environ, {"FRAMECRAFT_CAPTURE_STUB_CONFIG": str(config)}),
            redirect_stderr(StringIO()),
        ):
            with self.assertRaises(BrowserError) as caught:
                signin_profile(profile, "file:///fixture/page.html", chrome_path=str(STUB))
        self.assertLess(time.monotonic() - started, 5, "the hold deadline must bound the wait")
        self.assertIn(self.did_not_open(profile), str(caught.exception))
        # The Chrome the call started is stopped before the error returns.
        self.assert_gone(self.argv_log_lines()[0]["pid"])

    def test_a_second_framecraft_command_on_the_profile_exits_4(self) -> None:
        profile = self.tmp / "kept"
        # The stub outlives the whole test, however slow the three refused
        # commands are, so only the stop at the end can finish the first one.
        config = self.stub_config(signin_sleep=300)
        first = self.start_signin(profile, config)
        self.wait_for_launch(first)
        message = f"the profile {profile.resolve()} is in use by another framecraft command"
        second = self.signin(profile, "file:///fixture/page.html", config=config)
        self.assertEqual(second.returncode, 4, msg=second.stderr)
        self.assertIn(message, second.stderr)
        self.assertNotIn("Traceback", second.stderr)
        capture_result = self.capture("proj", "--profile", str(profile), config=self.stub_config())
        self.assertEqual(capture_result.returncode, 4, msg=capture_result.stderr)
        self.assertIn(message, capture_result.stderr)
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
        # Only the first command ever launched Chrome, and nothing was written.
        self.assertEqual(len(self.argv_entries()), 1, "only the first command may launch Chrome")
        self.assertFalse((self.tmp / "proj").exists())
        self.assertFalse((self.tmp / "out.webp").exists())
        self.assertFalse((self.tmp / "out.report.json").exists())
        # SIGTERM still ends the holding command with its result, once its
        # Chrome holds the profile.
        self.wait_for_lock(profile)
        os.kill(first.pid, signal.SIGTERM)
        stdout, stderr = first.communicate(timeout=15)
        self.assertEqual(first.returncode, 0, msg=stderr)
        self.assertEqual(
            json.loads(stdout),
            {
                "profile": str(profile.resolve()),
                "created": True,
                "url": "file:///fixture/page.html",
            },
        )

    def test_a_failed_write_rolls_back_the_files_it_made(self) -> None:
        profile = self.tmp / "kept"
        # A 5-byte file-size limit stops the marker's write partway, after
        # the .gitignore landed, so the failure must remove both.
        result = subprocess.run(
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
            env={**os.environ, "PYTHONPATH": str(REPO)},
            capture_output=True,
            text=True,
            preexec_fn=lambda: resource.setrlimit(resource.RLIMIT_FSIZE, (5, 5)),
        )
        self.assertEqual(result.returncode, 2, msg=result.stderr)
        self.assertIn("cannot prepare the profile", result.stderr)
        self.assertNotIn("Traceback", result.stderr)
        self.assertFalse(os.path.lexists(profile / ".gitignore"))
        self.assertFalse(os.path.lexists(profile / "framecraft-profile.json"))
        # A plain signin then adopts the emptied directory and says so.
        second = self.signin(profile, "file:///fixture/page.html", config=self.stub_config())
        self.assertEqual(second.returncode, 0, msg=second.stderr)
        self.assertEqual(
            json.loads(second.stdout),
            {
                "profile": str(profile.resolve()),
                "created": True,
                "url": "file:///fixture/page.html",
            },
        )

    def test_a_gitignore_that_is_not_what_signin_wrote_is_refused(self) -> None:
        elsewhere = self.tmp / "elsewhere"
        elsewhere.write_text("another file\n")
        valid = self.tmp / "valid-ignore"
        valid.write_bytes(GITIGNORE_BYTES)

        def make_empty(profile: Path) -> None:
            (profile / ".gitignore").write_bytes(b"")

        def make_trailing(profile: Path) -> None:
            (profile / ".gitignore").write_bytes(b"*\n\n")

        def make_directory(profile: Path) -> None:
            (profile / ".gitignore").unlink()
            (profile / ".gitignore").mkdir()

        def make_symlink(profile: Path) -> None:
            (profile / ".gitignore").unlink()
            (profile / ".gitignore").symlink_to(elsewhere)

        def make_symlink_to_a_valid_file(profile: Path) -> None:
            (profile / ".gitignore").unlink()
            (profile / ".gitignore").symlink_to(valid)

        manglers = (
            make_empty,
            make_trailing,
            make_directory,
            make_symlink,
            make_symlink_to_a_valid_file,
        )
        for mangle in manglers:
            with self.subTest(gitignore=mangle.__name__):
                profile = self.make_profile(mangle.__name__)
                mangle(profile)
                before = _entry_shape(profile / ".gitignore")
                result = self.signin(
                    profile, "file:///fixture/page.html", config=self.stub_config()
                )
                self.assertEqual(result.returncode, 2, msg=result.stderr)
                self.assertIn(
                    f"{profile.resolve() / '.gitignore'} is not the file framecraft wrote; "
                    "remove it and run signin again",
                    result.stderr,
                )
                self.assertNotIn("Traceback", result.stderr)
                self.assertEqual(self.argv_entries(), [], "no Chrome may be launched")
                self.assertEqual(_entry_shape(profile / ".gitignore"), before)

    def test_sigterm_ends_the_wait_stops_the_stub_and_exits_0(self) -> None:
        profile = self.tmp / "kept"
        config = self.stub_config(signin_sleep=30)
        child = self.start_signin(profile, config)
        stub_pid = self.wait_for_launch(child)["pid"]
        # A stop counts as a sign-in only once Chrome holds the profile, so
        # the signal must arrive after the lock, not merely after the launch.
        self.wait_for_lock(profile)
        os.kill(child.pid, signal.SIGTERM)
        # Well under the stub's 30 second sleep: only the stop can end it in time.
        stdout, stderr = child.communicate(timeout=15)
        self.assertEqual(child.returncode, 0, msg=stderr)
        self.assertEqual(
            json.loads(stdout),
            {
                "profile": str(profile.resolve()),
                "created": True,
                "url": "file:///fixture/page.html",
            },
        )
        # The Chrome this command started is gone, not left on the profile.
        self.assert_gone(stub_pid)
        self.assert_marker(profile)

    def test_a_second_sigterm_changes_nothing_and_the_stub_is_killed(self) -> None:
        profile = self.tmp / "kept"
        config = self.stub_config(ignore_term=True, signin_sleep=30)
        child = self.start_signin(profile, config)
        stub_pid = self.wait_for_launch(child)["pid"]
        self.wait_for_lock(profile)
        os.kill(child.pid, signal.SIGTERM)
        time.sleep(0.5)
        os.kill(child.pid, signal.SIGTERM)
        stdout, stderr = child.communicate(timeout=15)
        self.assertEqual(child.returncode, 0, msg=stderr)
        self.assertEqual(
            json.loads(stdout),
            {
                "profile": str(profile.resolve()),
                "created": True,
                "url": "file:///fixture/page.html",
            },
        )
        # The stubborn Chrome was killed, not left sleeping on the profile.
        self.assert_gone(stub_pid)

    def test_a_stop_before_the_lock_exits_4(self) -> None:
        # A Chrome that has not opened the profile yet is not a sign-in, so
        # a stop then is the environment failure, not the quiet success:
        # the profile keeps no session the command could report.
        profile = self.tmp / "kept"
        config = self.stub_config(no_lock=True, signin_sleep=30)
        child = self.start_signin(profile, config)
        stub_pid = self.wait_for_launch(child)["pid"]
        os.kill(child.pid, signal.SIGTERM)
        # Well under the stub's 30 second sleep: only the stop can end it in time.
        stdout, stderr = child.communicate(timeout=15)
        self.assertEqual(child.returncode, 4, msg=stderr)
        self.assertEqual(stdout, "")
        self.assertIn(
            f"signin was stopped before Chrome opened the profile {profile.resolve()}",
            stderr,
        )
        self.assertNotIn("Traceback", stderr)
        self.assert_gone(stub_pid)
        self.assert_marker(profile)

    def test_a_lock_taken_within_the_grace_period_is_a_signin(self) -> None:
        # Chrome takes the lock a little after it starts, well within the
        # grace period, then exits on its own: still a sign-in.
        profile = self.tmp / "kept"
        config = self.stub_config(lock_delay=0.5, signin_sleep=1.5)
        result = self.signin(profile, "file:///fixture/page.html", config=config, timeout=60)
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        self.assertEqual(
            json.loads(result.stdout),
            {
                "profile": str(profile.resolve()),
                "created": True,
                "url": "file:///fixture/page.html",
            },
        )
        self.assert_marker(profile)

    def test_a_lock_taken_after_the_grace_period_fails_in_process(self) -> None:
        # The same failure through the function itself, with the hold
        # deadline cut to half a second and a Chrome that takes the lock
        # only after three seconds.
        from framecraft.browser import BrowserError
        from framecraft.signin import signin_profile

        profile = self.tmp / "kept"
        config = self.stub_config(lock_delay=3, signin_sleep=30)
        started = time.monotonic()
        with (
            mock.patch("framecraft.signin._HOLD_SECONDS", 0.5),
            mock.patch.dict(os.environ, {"FRAMECRAFT_CAPTURE_STUB_CONFIG": str(config)}),
            redirect_stderr(StringIO()),
        ):
            with self.assertRaises(BrowserError) as caught:
                signin_profile(profile, "file:///fixture/page.html", chrome_path=str(STUB))
        self.assertLess(time.monotonic() - started, 5, "the hold deadline must bound the wait")
        self.assertIn(self.did_not_open(profile), str(caught.exception))
        # The Chrome the call started is stopped before the error returns.
        self.assert_gone(self.argv_log_lines()[0]["pid"])


if __name__ == "__main__":
    unittest.main()
