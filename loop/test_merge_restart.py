"""A program that ends at any moment loses no approval, no notice, and starts nothing twice."""

import copy
import itertools
import shutil
import tempfile
import unittest
import unittest.mock
from pathlib import Path

from merge_world import Train, m


class Restart(Train):
    def at_each_write(self, prepare, check):
        """End the program before each line and each file that it writes in one round.

        Each time the scene begins anew, and a new program goes on where the old one ended.
        """
        prepare()
        # Worktrees and join scripts name absolute paths. Restore them at the same place.
        saved = Path(self.enterContext(tempfile.TemporaryDirectory())) / "scene"
        shutil.copytree(self.top, saved, symlinks=True)
        # Keep only the scene, never the unittest result, cleanup stack or Git caches.
        state = copy.deepcopy(
            {
                name: value
                for name, value in vars(self).items()
                if not name.startswith("_") and name != "merged_into"
            }
        )
        for moment in itertools.count(1):
            if moment > 1:
                shutil.copytree(saved, self.top, symlinks=True)
                vars(self).update(copy.deepcopy(state))
                self.reuse_answers()
            if not self.ends_at(moment):
                self.assertGreater(moment, 2, "the round wrote next to nothing")
                return
            with self.subTest(moment=moment):
                check()
            shutil.rmtree(self.top)

    def ends_at(self, moment):
        """Do one round that ends before its write number `moment`. Say whether it came to that."""
        left = itertools.count(1)

        def before(real):
            def call(*a):
                if next(left) == moment:
                    raise KeyboardInterrupt
                return real(*a)

            return call

        green = set(m.load()) | {"900"}, set()
        with (
            unittest.mock.patch.object(m.safe_write, "replace", before(m.safe_write.replace)),
            unittest.mock.patch.object(m, "report", before(m.report)),
        ):
            try:
                m.step(*green)
            except KeyboardInterrupt:
                return True
        return False

    def test_a_join_that_was_pushed_is_found_again(self):
        def prepare():
            self.branch("1", {"site/reviewed.json": "one\n"})
            self.branch("2", {"site/reviewed.json": "two\n"})
            self.approve("1")
            self.approve("2")
            self.states["2"] = {"mergeStateStatus": "UNSTABLE"}
            self.look(2)
            self.old = self.head("2")
            self.assertEqual((self.merged, m.state()["join"]), (["1"], ["2"]))

        def check():
            self.look(2)
            self.assertNotEqual(self.head("2"), self.old)
            self.assertEqual(m.load(), {"2": self.head("2")})
            self.assertNotIn("PR 2", self.told())
            self.assertEqual(self.joined.read_text(), "x\n")
            self.assertEqual((m.state()["join"], m.state()["joining"]), ([], {}))
            self.states = {}
            self.look(2)
            self.assertEqual(self.merged, ["1", "2"])

        self.at_each_write(prepare, check)

    def test_a_pushed_head_that_is_no_plain_join_still_ends_the_approval(self):
        self.script(more="echo more >> source")
        self.branch("1", {"site/reviewed.json": "one\n"})
        self.branch("2", {"site/reviewed.json": "two\n"})
        self.approve("1")
        self.approve("2")
        self.states["2"] = {"mergeStateStatus": "UNSTABLE"}
        with (
            unittest.mock.patch.object(m, "settle", side_effect=KeyboardInterrupt),
            self.assertRaises(KeyboardInterrupt),
        ):
            self.look(3)
        self.look(2)
        self.assertEqual(m.load(), {})
        self.assertIn("read it: it differs from a plain merge in source", self.told())

    def test_a_red_train_without_a_culprit_is_never_made_again(self):
        def prepare():
            for number in "12":
                self.pull(number, {f"Core/{number}.lean": "x"})
                self.approve(number)
            self.look(2)
            self.fails(self.started[0], "FAIL 0.9s something")

        def check():
            self.look(3)
            self.assertIn("No single one is at fault, each goes alone now", self.told())
            self.assertEqual([self.titles(), self.aboard()], [1, ["1"]])

        self.at_each_write(prepare, check)

    def titles(self):
        return len(self.texts)

    def test_the_end_of_a_train_is_always_told(self):
        def prepare():
            commit = self.three()
            self.runs = [self.run_of(commit, "in_progress", "")]
            self.move("1", {"docs/x": "x"})
            self.look(1)

        def check():
            self.look(2)
            self.assertIn("PR 1 at", self.told())
            self.assertIn("train #3, #1, #2 ends", self.told())

        self.at_each_write(prepare, check)

    def test_a_red_check_is_told_after_a_restart(self):
        def prepare():
            m.note(told=[])
            self.pull("1", {"part-1": "0"})
            row = self.failed(7, "##[group]Run a\nFAIL a\n##[error]Process completed with 1.")
            self.opened = [{"number": 1, "headRefOid": self.heads["1"], "statusCheckRollup": [row]}]

        def check():
            self.look(3)
            self.assertIn("not approved: red\n    tests: FAIL a", self.told())
            self.assertLessEqual(self.told().count("not approved"), 2)

        self.at_each_write(prepare, check)

    def test_a_red_approved_one_is_told_with_its_reason_after_a_restart(self):
        def prepare():
            m.note(told=[])
            self.pull("1", {"part-1": "0"})
            self.approve("1")
            log = "##[group]Run a\nFAIL a\n##[error]Process completed with 1."
            self.red("1", self.failed(7, log))

        def check():
            self.look(3)
            self.assertIn(f"PR 1 at {self.heads['1']}: red: tests\n    tests: FAIL a", self.told())
            self.assertEqual(m.load(), {})

        self.at_each_write(prepare, check)

    def test_a_start_that_nobody_can_tell_from_a_lost_one_is_not_made_again(self):
        """The program ended between the note of the start and the start."""
        self.ready()

        def dies():
            raise KeyboardInterrupt

        self.at("workflow run", dies)
        with self.assertRaises(KeyboardInterrupt):
            self.look(2)
        self.later(60 * 24)
        self.look(12)
        self.assertEqual((self.started, list(m.load())), ([], ["1"]))
        self.assertEqual(self.told().count("What to do: loop/README.md"), 1)

    def test_a_run_whose_number_is_lost_is_found_by_its_request(self):
        commit = self.ready()

        def dies():
            raise KeyboardInterrupt

        self.at("workflow run", dies, late=True)
        with self.assertRaises(KeyboardInterrupt):
            self.look(2)
        self.runs = [self.run_of(commit, "queued", "", 81), self.run_of(commit, "queued", "")]
        self.later(11)
        self.look(4)
        self.assertEqual((len(self.started), self.told()), (1, ""))
        self.assertEqual(m.state()["requests"][commit]["run"], self.ids[commit])
        self.assertEqual(m.state()["trains"]["trunk"]["run"], self.ids[commit])

    def test_a_run_whose_number_never_came_is_not_started_again(self):
        self.ready()
        real = m.gh
        m.gh = lambda *a: "" if (answer := real(*a)) and a[0] == "workflow" else answer
        self.look(2)
        for _ in range(3):
            self.later(60 * 24)
            self.look(5)
        self.assertEqual((len(self.started), list(m.load())), (1, ["1"]))

    def without_a_number(self):
        """The start of a run reaches GitHub, but the program ends before it hears the number."""
        self.ready()

        def dies():
            raise KeyboardInterrupt

        self.at("workflow run", dies, late=True)
        with self.assertRaises(KeyboardInterrupt):
            self.look(2)
        return self.heads["1"]

    def test_a_run_that_was_seen_is_awaited_when_the_list_lacks_it(self):
        commit = self.without_a_number()
        self.runs = [self.run_of(commit, "in_progress", "")]
        self.look(1)
        self.runs, self.beyond, self.hidden = [], self.runs, 5000
        self.later(11)
        self.look(3)
        self.assertEqual((len(self.started), self.told(), list(m.load())), (1, "", ["1"]))
        self.assertEqual(m.state()["trains"]["trunk"]["run"], self.ids[commit])
        self.beyond, self.hidden = [self.run_of(commit)], 0
        self.look(2)
        self.assertEqual((self.merged, len(self.started), self.cancelled), (["1"], 1, []))

    def test_a_run_that_was_never_seen_is_found_on_a_later_page(self):
        commit = self.without_a_number()
        other = [self.run_of("c" * 40, number=number) for number in (7, 8)]
        self.beyond = [*other, self.run_of(commit, "queued", "")]
        self.later(11)
        self.look(3)
        self.assertEqual((len(self.started), self.told()), (1, ""))
        self.assertEqual(m.state()["requests"][commit]["run"], self.ids[commit])
        self.beyond = [*other, self.run_of(commit)]
        self.look(2)
        self.assertEqual((self.merged, len(self.started)), (["1"], 1))

    def test_nothing_is_started_again_while_github_does_not_show_every_run(self):
        """Nor when it does: the start is known, and only its run ends it."""
        commit = self.without_a_number()
        self.hidden = 1
        self.later(11)
        self.look(12)
        self.assertEqual((len(self.started), list(m.load())), (1, ["1"]))
        self.assertEqual(self.told().count("NEEDS LEAD"), 1)
        self.assertIn(f"did not show the run of long-files on {commit}", self.told())
        self.hidden = 0
        self.look(2)
        self.assertEqual((len(self.started), self.told().count("NEEDS LEAD")), (1, 1))

    def test_nothing_is_started_while_an_older_run_may_be_hidden(self):
        """Somebody else may have started one on this commit. That is no error of the program."""
        commit = self.ready()
        self.hidden = 1
        self.look(3)
        self.later(60 * 24)
        for self.hidden in range(2, 12):
            self.look(1)
        self.assertEqual((self.started, list(m.load())), ([], ["1"]))
        self.assertEqual(self.told().count("NEEDS LEAD"), 1)
        self.assertIn(f"nobody knows whether long-files ran on {commit}", self.told())
        self.hidden = 0
        self.look(2)
        self.assertEqual(self.started, [commit])

    def test_an_error_about_the_runs_is_told_once_and_starts_nothing(self):
        self.without_a_number()
        self.later(11)
        lost = m.runners.Lost("gh api: HTTP 502")
        with unittest.mock.patch.object(m.runners, "every_run", side_effect=lost):
            self.look(12)
        self.assertEqual((len(self.started), self.told().count("NEEDS LEAD")), (1, 1))

    def test_a_new_train_of_the_same_commit_knows_the_start_and_the_runs(self):
        for seen in (False, True):
            with self.subTest(seen=seen):
                self.setUp()
                commit = self.without_a_number()
                self.runs = [self.run_of(commit, "queued", "")] if seen else []
                self.look(1)
                self.runs, self.beyond = [], [self.run_of(commit, "queued", "")]
                self.put("docs/x", "x")
                self.commit("the base moves")
                self.look(3)
                self.assertEqual((self.aboard(), len(self.started)), (["1"], 1))
                self.later(11)
                self.look(3)
                self.assertEqual((len(self.started), self.told()), (1, ""))

    def test_an_ended_train_whose_run_github_does_not_know_is_cleared(self):
        self.three()
        self.lost = {"1001"}
        self.move("1", {"docs/x": "x"})
        self.look(2)
        self.assertEqual((self.cancelled, m.state()["ended"]), ([], []))

    def test_a_repeat_is_asked_for_once_for_each_run_and_attempt(self):
        m.note(told=[])
        self.pull("1", {"part-1": "0"})
        limit = {"conclusion": "cancelled"}
        limit["note"] = "The job has exceeded the maximum execution time of 10m0s"
        rows = [self.failed(run, **limit) for run in (7, 8)]
        for row in rows:
            self.opened = [{"number": 1, "headRefOid": self.heads["1"], "statusCheckRollup": [row]}]
            self.look(4)
        self.assertEqual(self.again, [("7", "--failed"), ("8", "--failed")])
        self.assertEqual(self.told(), "")
        self.later(11)
        self.look(3)
        self.assertEqual((len(self.again), self.told().count("stopped at its time limit")), (2, 1))

    def test_a_halt_is_written_as_a_whole(self):
        commit = self.three()
        self.runs = [self.run_of(commit)]
        self.at("pr merge", lambda: (self.put("Core/hand.lean", "x"), self.commit("by hand")))
        real = m.os.replace

        def cut(old, new):
            if new == m.HALT:
                raise KeyboardInterrupt
            real(old, new)

        with (
            unittest.mock.patch.object(m.os, "replace", cut),
            self.assertRaises(KeyboardInterrupt),
        ):
            self.look(3)
        self.assertFalse(m.HALT.exists())
        self.look(2)
        self.assertRegex(m.HALT.read_text(), "^trunk at [0-9a-f]{40} differs from the tested")
        self.assertEqual(self.told().count("STOPPED: trunk at"), 1)

    def test_a_program_that_starts_tells_of_a_halt(self):
        m.HALT.write_text("trunk differs\n")
        with (
            unittest.mock.patch.object(m.rounds, "begin"),
            unittest.mock.patch.object(m, "step", side_effect=KeyboardInterrupt),
            self.assertRaises(KeyboardInterrupt),
        ):
            m.run()
        self.assertIn("STILL STOPPED: trunk differs. Nothing is merged until", self.told())

    def test_nothing_is_joined_during_a_halt(self):
        self.branch("1", {"site/reviewed.json": "one\n"})
        self.branch("2", {"site/reviewed.json": "two\n"})
        self.approve("1")
        self.approve("2")
        self.states["2"] = {"mergeStateStatus": "UNSTABLE"}
        self.look(2)
        m.HALT.write_text("trunk differs\n")
        self.look(2)
        self.assertFalse(self.joined.exists())
        m.HALT.unlink()
        self.look(1)
        self.assertTrue(self.joined.exists())


if __name__ == "__main__":
    unittest.main()
