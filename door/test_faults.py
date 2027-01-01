"""Tests of the fault runner on a small repository. No output goes to a pipe that a child can hold."""

import contextlib
import io
import json
import signal
import subprocess
import sys
import time
import unittest
from unittest import mock

import faults
from test_door import ENV, HERE, Repository
from world import PATIENCE

CODE = "LIMIT = 3\n\n\ndef over(number):\n    return number > LIMIT\n"
TESTS = """
import subprocess, sys, time, unittest
from pathlib import Path
import limit

class Limits(unittest.TestCase):
    def test_over(self):
        self.assertTrue(limit.over(4))

    def test_same(self):
        self.assertFalse(limit.over(3))

    def test_child(self):
        if not limit.over(4):
            child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
            Path(PID).write_text(str(child.pid))
            self.fail("left a child behind")

class Prepared(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        limit.over(4)

    def test_it(self):
        pass
"""
OVER, SAME = "code/test_limit.py Limits.test_over", "code/test_limit.py Limits.test_same"
CHILD = "code/test_limit.py Limits.test_child"
NEVER = ("never over", "return number > LIMIT", "return False", OVER)
EQUAL = ("the limit itself is over", "number > LIMIT", "number >= LIMIT", SAME)


def alive(pid):
    # A process that has ended and waits to be collected is not alive.
    done = subprocess.run(["ps", "-o", "stat=", "-p", str(pid)], capture_output=True, check=False)
    return bool(done.stdout.strip()) and not done.stdout.strip().startswith(b"Z")


class Faults(Repository):
    def setUp(self):
        super().setUp()
        self.pid, self.table = self.top / "pid", self.top / "table.toml"
        self.put("code/limit.py", CODE)
        self.put("code/test_limit.py", TESTS.replace("PID", repr(str(self.pid))))
        self.commit("Add the limit")

    def write(self, *rows, file="code/limit.py"):
        keys = ("name", "old", "new", "test")
        parts = [dict(zip(keys, row, strict=True)) | {"file": file} for row in rows]
        lines = [
            "\n".join(["[[fault]]", *(f"{key} = {json.dumps(text)}" for key, text in part.items())])
            for part in parts
        ]
        self.table.write_text("\n".join(lines))

    def start(self, *words, out):
        command = [sys.executable, "-B", str(HERE / "faults.py"), str(self.table), str(self.root)]
        return subprocess.Popen([*command, *words], env=ENV, stdout=out, stderr=subprocess.STDOUT)

    def end(self, job, seconds):
        """Return the exit code. A program that still runs is a failure of it, not of this test."""
        try:
            return job.wait(seconds)
        except subprocess.TimeoutExpired:
            job.kill()
            return self.fail(f"the program still runs after {seconds} seconds")

    def plant(self, *rows, code, words=(), **how):
        """Run the program and return its lines. The checkout must stay as it was."""
        self.write(*rows, **how)
        before = self.git("status", "--porcelain"), (self.root / "code/limit.py").read_text()
        with (self.top / "said").open("wb") as out:
            job = self.start(*words, out=out)
            got = self.end(job, PATIENCE)
        said = (self.top / "said").read_text()
        self.assertEqual(got, code, said)
        after = self.git("status", "--porcelain"), (self.root / "code/limit.py").read_text()
        self.assertEqual(before, after)
        return said.splitlines()

    def refused(self, *rows, reason, **how):
        said = self.plant(*rows, code=1, **how)
        self.assertEqual(said[0], "REFUSED, no fault was planted")
        self.assertIn(reason, "\n".join(said[1:]))

    def test_each_fault_has_a_line_and_all_are_caught(self):
        said = self.plant(NEVER, EQUAL, code=0)
        self.assertEqual(said[-1], "2 faults, 2 lines, 2 caught")
        self.assertIn(f"1 caught: never over | {OVER} | AssertionError: False is not true", said)

    def test_a_missed_fault_is_a_failure(self):
        missed = ("a larger limit", "LIMIT = 3", "LIMIT = 3.5", OVER)
        said = self.plant(NEVER, missed, code=1)
        self.assertIn(f"2 MISSED: a larger limit | {OVER} | ", said)
        self.assertEqual(said[-1], "2 faults, 2 lines, 1 caught")

    def test_the_files_as_they_are_now_are_tested(self):
        self.put("code/limit.py", CODE.replace("LIMIT", "MOST"))
        self.plant(("never over", "return number > MOST", "return False", OVER), code=0)

    def test_tests_that_are_red_without_a_fault(self):
        self.put("code/limit.py", CODE.replace("3", "9"))
        self.refused(NEVER, reason=f"without a fault this test is red: {OVER} AssertionError")

    def test_an_old_text_that_is_not_there_exactly_once(self):
        for old, count in (("nowhere", 0), ("LIMIT", 2), ("", 0)):
            row = ("a", old, "x", OVER)
            self.refused(row, reason=f"a: the old text is there {count} times, not once")

    def test_a_named_test_that_does_not_exist(self):
        for test in ("code/test_limit.py Limits.test_ove", "code/test_none.py", "../test_x.py"):
            self.refused((*NEVER[:3], test), reason=f"no such test ran: {test}")

    def test_a_fault_that_proves_nothing(self):
        self.refused((NEVER[0], "LIMIT = 3", "LIMIT = 3", OVER), reason="the new text is the old")
        self.refused((NEVER[0], "LIMIT = 3", "LIMIT = (", OVER), reason="the file is no Python")
        self.refused(NEVER, NEVER, reason="two faults have the name: never over")

    def test_a_file_outside_the_checkout_is_not_touched(self):
        for file in (str(self.root / "code/limit.py"), "../limit.py", "code"):
            self.refused(NEVER, file=file, reason=f"no file {file} in the checkout")

    def test_a_child_that_a_failing_test_leaves_behind(self):
        start = time.monotonic()
        said = self.plant((*NEVER[:3], CHILD), code=0)
        self.assertLess(time.monotonic() - start, 40)
        self.assertEqual(said[-1], "1 faults, 1 lines, 1 caught")
        self.assertFalse(alive(self.pid.read_text()))

    def test_a_fault_that_ends_in_the_time_limit_is_not_caught(self):
        row = ("endless", "return number > LIMIT", "import time; time.sleep(60)", OVER)
        said = self.plant(row, code=1, words=("--seconds", "5"))
        self.assertIn(f"1 TIME LIMIT: endless | {OVER} | ", said)
        self.assertEqual(said[-1], "1 faults, 1 lines, 0 caught")

    def test_a_test_that_did_not_judge_the_fault_is_no_catch(self):
        wait = "import subprocess; subprocess.run(['sleep', '9'], timeout=0.1)"
        cases = (
            ("LIMIT = 3", "import nothing_here", "ImportError: ModuleNotFoundError: No"),
            ("return number > LIMIT", "import nothing_here", "ModuleNotFoundError: No module"),
            ("return number > LIMIT", "import os; os._exit(1)", "the tests did not come to their"),
            ("return number > LIMIT", wait, "TimeoutExpired: Command"),
        )
        rows = [(f"case {n}", old, new, OVER) for n, (old, new, _) in enumerate(cases)]
        said = self.plant(*rows, code=1)
        for number, (_, _, why) in enumerate(cases):
            start = f"{number + 1} NOT JUDGED: case {number} | {OVER} | {why}"
            self.assertTrue([line for line in said if line.startswith(start)], (start, said))
        self.assertEqual(said[-1], "4 faults, 4 lines, 0 caught")

    def test_a_test_that_did_not_run_is_no_catch(self):
        row = (NEVER[0], "number > LIMIT", "number > nothing", "code/test_limit.py Prepared")
        self.assertIn("1 NOT JUDGED: never over | ", self.plant(row, code=1)[0])

    def test_a_catch_by_an_error_says_so(self):
        said = self.plant((NEVER[0], "number > LIMIT", "number > nothing", OVER), code=0)
        self.assertIn("1 caught by an error: never over | ", said[0])
        self.assertEqual(said[-1], "1 faults, 1 lines, 1 caught")

    def test_a_lost_line_is_a_failure(self):
        self.write(NEVER, EQUAL)
        run = faults.Runner.run

        def full(runner, label, test, fault=None):
            if fault and fault["name"] == NEVER[0]:
                raise OSError("No space left on device")
            return run(runner, label, test, fault)

        words = ["faults.py", str(self.table), str(self.root)]
        with (
            mock.patch.object(faults.Runner, "run", full),
            mock.patch.object(sys, "argv", words),
            contextlib.redirect_stdout(io.StringIO()) as out,
            contextlib.redirect_stderr(io.StringIO()) as err,
            self.assertRaises(SystemExit) as end,
        ):
            faults.main()
        self.assertEqual(end.exception.code, True)
        self.assertIn("2 faults, 1 lines, 1 caught\nNO LINE: never over\n", out.getvalue())
        self.assertIn("1 could not run: No space left on device", err.getvalue())

    def test_a_stop_ends_the_tests_too(self):
        wait = f"import os, time; open({str(self.pid)!r}, 'w').write(str(os.getpid())); "
        self.write(("endless", "return number > LIMIT", wait + f"time.sleep({2 * PATIENCE})", OVER))
        with (self.top / "said").open("wb") as out:
            job = self.start(out=out)
            self.addCleanup(job.kill)
            end = time.monotonic() + PATIENCE
            while not (self.pid.exists() and self.pid.read_text()) and time.monotonic() < end:
                time.sleep(0.05)
            pid = int(self.pid.read_text())
            self.addCleanup(subprocess.run, ["kill", "-KILL", str(pid)], capture_output=True)
            job.terminate()
            self.assertEqual(self.end(job, PATIENCE), 128 + signal.SIGTERM)
        self.assertFalse(alive(pid))


if __name__ == "__main__":
    unittest.main()
