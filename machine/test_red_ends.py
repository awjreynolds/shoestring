"""The cost report finds each red end of an approval in the words of the programs that write it.

The merge program runs with two real repositories, as in its own tests.
"""

import contextlib
import importlib.util
import io
import os
import re
import sys
import types
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent / "loop")]
import cost
from merge_world import OWN, Train, m


def refused_checks(folder):
    """Return what the hand-over program prints when the required checks of a join are red."""
    text = (OWN / "factory.toml").read_text()
    text = text.replace("[handover]\n", '[handover]\nprivate = "no such word"\n')
    text = text.replace("[paths]\n", f'[paths]\nchecks_lock = "{folder}/checks.lock"\n')
    settings = Path(folder) / "hand-over.toml"
    settings.write_text(text)
    os.environ["FACTORY_SETTINGS"] = str(settings)
    found = importlib.util.spec_from_file_location("hand_over", HERE.parent / "loop/handover.py")
    program = importlib.util.module_from_spec(found)
    found.loader.exec_module(program)

    def red(*_, stdout, **__):
        stdout.write("FAIL one test\nFAIL another test\n")
        return types.SimpleNamespace(returncode=1)

    with (
        contextlib.chdir(folder),
        contextlib.redirect_stdout(io.StringIO()) as out,
        mock.patch.multiple(program, own_state=mock.Mock(), own_folder=mock.Mock()),
        mock.patch.object(program, "git", lambda *_: str(folder)),
        mock.patch.object(program, "join_push", lambda _: program.check("x", "b", "log", "h")),
        mock.patch.object(program.subprocess, "run", red),
        mock.patch.object(sys, "argv", ["handover.py", "--join", str(folder)]),
    ):
        if program.main() != 1:
            raise AssertionError("the hand-over was not refused")
    return out.getvalue()


class RedEnds(Train):
    def count(self):
        """Return how many red ends the report finds in the log of the merge program."""
        found = cost.ended_red(m.LOG, [str(day) for day in self.days()])
        return sum(found.values())

    def days(self):
        """Return the days of UTC around now, because a test can run at midnight."""
        now = cost.datetime.datetime.now(cost.datetime.UTC).date()
        return [now + cost.datetime.timedelta(days=days) for days in (-1, 0, 1)]

    def test_a_red_check_on_github(self):
        self.pull("1", {"part-1": "1"})
        self.approve("1")
        check = {"name": "unit", "status": "COMPLETED", "conclusion": "FAILURE"}
        with mock.patch.object(m, "results", lambda _: ({check["name"]: ["FAILURE"]}, ["unit"])):
            self.look(2)
        self.assertEqual(m.load(), {})
        self.assertEqual(self.count(), 1)

    def test_red_together_with_its_base(self):
        for number in ("1", "2"):
            self.pull(number, {f"part-{number}": "1"})
            self.approve(number)
        self.look()
        self.assertEqual((self.merged, m.load()), (["1"], {}))
        self.assertEqual(self.count(), 1)

    def refused_join(self, said):
        self.script()
        for number in ("1", "2"):
            self.branch(number, {"site/reviewed.json": f"{number}\n"})
            self.approve(number)
        self.states["2"] = {"mergeStateStatus": "UNSTABLE"}
        with mock.patch.object(m, "run_join", lambda _: said):
            self.look(2)
            m.step(set(), set())
        self.assertEqual(m.load(), {})
        self.assertIn("not joined with", self.told())

    def test_a_join_with_red_checks(self):
        self.refused_join(refused_checks(self.top).strip())
        self.assertEqual(self.count(), 1)

    def test_a_join_that_was_refused_for_another_reason_is_not_red(self):
        self.refused_join("REFUSED: uncommitted files. Next: commit your work first.")
        self.assertEqual(self.count(), 0)

    def test_an_end_that_is_not_red_and_what_others_write_below_it_do_not_count(self):
        m.report("PR 1 at 0a1b: the head is now 2c3d")
        m.report("PR 1 at 0a1b: not joined with trunk: REFUSED: a conflict")
        with m.LOG.open("a") as file:
            file.write("- 01 Jan 09:00 lead: REFUSED: the required checks are not green\n")
        self.assertEqual(self.count(), 0)
        self.assertEqual(len(re.findall("NEEDS LEAD merge", self.told())), 2)


if __name__ == "__main__":
    unittest.main()
