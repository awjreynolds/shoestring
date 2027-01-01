"""The program that asks Claude Code for its week writes both files, or leaves both alone."""

import datetime
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

import fuel
import week
from offers import Silent

NOW = time.time()


def iso(seconds):
    return datetime.datetime.fromtimestamp(seconds, datetime.UTC).isoformat()


def limits(used=60, end=NOW + 3e5, **more):
    """Return the limits in the form that Claude Code 2.1.358 gives them."""
    return {"five_hour": None, "seven_day": {"utilization": used, "resets_at": iso(end)}} | more


def answer(found, **more):
    said = {"response": {"subtype": "success", "response": {"rate_limits": found}}} | more
    rows = [{"type": "system", "subtype": "ui_invalidate"}, {"type": "control_response"} | said]
    return "\n".join(map(json.dumps, rows))


BAD = {
    "no limits": answer(None),
    "no seven_day": answer({"five_hour": {"utilization": 1}}),
    "an empty seven_day": answer(limits() | {"seven_day": None}),
    "no reset": answer({"seven_day": {"utilization": 60, "resets_at": None}}),
    "a reset without a zone": answer(
        {"seven_day": {"utilization": 60, "resets_at": "2999-01-01T00:00:00"}}
    ),
    "no number": answer(limits(None)),
    "boolean": answer(limits(True)),
    "less than nothing": answer(limits(-1)),
    "not a number": answer(limits(float("nan"))),
    "a week that is over": answer(limits(end=NOW - 5)),
    "a wrong time of the answer": answer(limits(seven_day_breakdown={"as_of": "today"})),
    "an error": answer({}, response={"subtype": "error", "error": "unknown request"}),
    "no answer": json.dumps({"type": "system"}),
    "nothing": "",
    "no json": "oops",
    "a list": "[]",
}


class Asked(unittest.TestCase):
    def ask(self, text):
        return week.week("claude", lambda command, asked: text)

    def test_the_question_reaches_no_model_and_goes_to_the_named_program(self):
        asked = mock.Mock(return_value=answer(limits()))
        week.week("/x/claude", asked)
        ((command, text),) = [call.args for call in asked.call_args_list]
        self.assertEqual(command[0], "/x/claude")
        self.assertIn("--no-session-persistence", command)
        (row,) = map(json.loads, text.splitlines())
        self.assertEqual(row["type"], "control_request")
        self.assertEqual(row["request"], {"subtype": "get_usage", "skip_behaviors": True})

    def test_what_is_left_and_the_reset(self):
        found = self.ask(answer(limits(59.5)))
        self.assertEqual(found[:2], (40.5, int(NOW + 3e5)))
        self.assertAlmostEqual(found.read_at, time.time(), delta=60)
        self.assertEqual(self.ask(answer(limits(104))).left, 0)

    def test_an_answer_from_before_keeps_its_own_time(self):
        found = self.ask(answer(limits(seven_day_breakdown={"as_of": iso(NOW - 9000)})))
        self.assertAlmostEqual(found.read_at, NOW - 9000, delta=1)
        found = self.ask(answer(limits(seven_day_breakdown={"as_of": iso(NOW + 9000)})))
        self.assertLess(found.read_at, NOW + 8000)

    def test_no_sound_answer_is_said(self):
        for name, text in BAD.items():
            with self.subTest(name), self.assertRaises(Silent):
                self.ask(text)


class Files(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="factory-week-")
        self.home = Path(self.enterContext(temporary))
        self.files = [self.home / name for name in fuel.WEEK_FILES]
        self.claude = self.home / "claude"

    def run_with(self, text, code=0):
        """Run the program with a stand-in for claude, as launchd does."""
        (self.home / "said").write_text(text)
        self.claude.write_text(f'#!/bin/sh\n/bin/cat "{self.home}/said"\nexit {code}\n')
        self.claude.chmod(0o755)
        return subprocess.run(
            [sys.executable, "-B", week.__file__, self.claude],
            env={"HOME": str(self.home), "PATH": "/usr/bin:/bin"},
            cwd="/", capture_output=True, text=True, check=False,
        )  # fmt: skip

    def picture(self):
        folder = self.home / ".claude"
        return {one.name: (one.read_bytes(), one.stat().st_mtime_ns) for one in folder.iterdir()}

    def test_the_gauge_reads_what_it_writes(self):
        done = self.run_with(answer(limits(59.5)))
        self.assertEqual((done.returncode, done.stdout, done.stderr), (0, "", ""))
        found = fuel.claude_tank(self.home)
        self.assertEqual(found.tank, fuel.Tank(40.5, int(NOW + 3e5)))
        self.assertAlmostEqual(found.read_at, time.time(), delta=60)
        self.assertEqual(len(self.picture()), 3)

    def test_the_gauge_sees_the_age_of_an_answer_from_before(self):
        self.run_with(answer(limits(seven_day_breakdown={"as_of": iso(NOW - 9000)})))
        self.assertAlmostEqual(fuel.claude_tank(self.home).read_at, NOW - 9000, delta=2)

    def test_without_a_sound_answer_both_stay(self):
        self.files[0].parent.mkdir()
        for file, text in zip(self.files, ("7", "8"), strict=True):
            file.write_text(text)
            os.utime(file, (5, 5))
        before = self.picture()
        for name, text in BAD.items():
            with self.subTest(name):
                done = self.run_with(text)
                self.assertEqual(done.returncode, 1)
                self.assertIn("The week files stay as they are", done.stderr)
                self.assertNotIn("Traceback", done.stderr)
                self.assertEqual(self.picture(), before)
        self.assertEqual(self.run_with(answer(limits()), code=1).returncode, 1)
        self.assertEqual(self.picture(), before)

    def test_a_failure_to_write_leaves_both_and_no_rest(self):
        self.files[0].parent.mkdir()
        for file in self.files:
            file.write_text("7")
        before, real = self.picture(), Path.write_text

        def full(path, text):
            if "reset" in path.name:
                raise OSError("the disk is full")
            return real(path, text)

        with mock.patch.object(Path, "write_text", full), self.assertRaises(OSError):
            week.write(self.home, week.Week(40.0, 5, NOW))
        self.assertEqual(self.picture(), before)

    def test_first_publication_during_a_legacy_read_never_mixes_weeks(self):
        self.files[0].parent.mkdir()
        for file, value in zip(self.files, (88, NOW - 3600), strict=True):
            file.write_text(str(value))
        old = Path.read_text
        end = int(NOW + 4e5)

        def publish(path):
            value = old(path)
            if path == self.files[0]:
                week.write(self.home, week.Week(2, end, NOW))
            return value

        with mock.patch.object(Path, "read_text", publish):
            self.assertEqual(fuel.claude_tank(self.home).tank, fuel.Tank(2, end))

    def test_newer_status_line_takes_over_from_the_snapshot(self):
        week.write(self.home, week.Week(50, int(NOW + 4e5), NOW))
        for file, value in zip(self.files, (2, NOW + 5e5), strict=True):
            file.write_text(str(value))
            os.utime(file, (NOW + 60, NOW + 60))
        self.assertEqual(fuel.claude_tank(self.home).tank, fuel.Tank(2, NOW + 5e5))

    def test_interrupted_publication_never_pairs_new_use_with_an_old_reset(self):
        real = Path.replace
        for stop in ("death", "disk full"):
            with self.subTest(stop):
                for file, value in zip(self.files, (0, NOW - 3600), strict=True):
                    file.parent.mkdir(exist_ok=True)
                    file.write_text(str(value))
                moves = []

                def interrupt(path, target, moves=moves, stop=stop):
                    if moves:
                        raise OSError(28, "disk full")
                    real(path, target)
                    moves.append(target)
                    if stop == "death":
                        raise SystemExit

                end = int(NOW + 4e5)
                with (
                    mock.patch.object(Path, "replace", interrupt),
                    self.assertRaises(SystemExit if stop == "death" else OSError),
                ):
                    week.write(self.home, week.Week(2, end, NOW))
                found = fuel.claude_tank(self.home)
                self.assertEqual(found.tank, fuel.Tank(2, end))
                self.assertEqual(fuel.state(fuel.current(found.tank, NOW), NOW), "reserve")

    def test_each_is_complete_beside_its_place_and_the_reset_comes_last(self):
        moved, real = [], Path.replace

        def move(path, target):
            self.assertEqual(path.parent, target.parent)
            moved.append((target, path.read_text()))
            return real(path, target)

        with mock.patch.object(Path, "replace", move):
            week.write(self.home, week.Week(40.0, 1799056800, NOW))
        wanted = [(self.files[0], "40\n"), (self.files[1], "1799056800\n")]
        self.assertEqual(moved[0][0], self.home / fuel.WEEK_SNAPSHOT)
        self.assertEqual(moved[1:], wanted)


if __name__ == "__main__":
    unittest.main()
