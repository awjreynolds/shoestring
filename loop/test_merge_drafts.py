"""An approved draft waits: no join, no hosted run, no merge. And no new join after a stop."""

import json
import unittest
import unittest.mock

from merge_world import Train, m, view

DRAFT = {"isDraft": True, "mergeStateStatus": "DRAFT"}
LIMIT = "The job has exceeded the maximum execution time of 1h30m0s"


class Drafts(Train):
    def said(self, number="2"):
        return self.told().count(f"#{number} is approved and a draft")

    def train(self):
        """Three approved ones with Lean files, up to the round that makes their train."""
        for number in "123":
            self.pull(number, {f"Core/{number}.lean": "x"})
            self.approve(number)

    def test_a_draft_in_conflict_is_joined_only_when_it_is_ready(self):
        for number in "12":
            self.branch(number, {"site/reviewed.json": f"{number}\n"})
            self.approve(number)
        old = self.head("2")
        self.states["2"] = DRAFT
        self.look(4)
        self.assertEqual(self.merged, ["1"])
        self.states["2"] = DRAFT | {"mergeable": "CONFLICTING", "mergeStateStatus": "DIRTY"}
        self.look(4)
        self.assertFalse(self.joined.exists(), "a draft was joined")
        self.assertEqual((m.load(), self.said()), ({"2": old}, 1))
        self.states["2"] = {"mergeable": "CONFLICTING", "mergeStateStatus": "DIRTY"}
        self.look(2)
        self.assertEqual(self.joined.read_text(), "x\n")
        self.states = {}
        self.look(3)
        self.assertEqual((self.merged, self.said()), (["1", "2"], 1))

    def test_a_draft_in_conflict_with_the_release_keeps_its_approval(self):
        self.git("branch", "stable")
        self.pull("1", {"part-1": "0"})
        self.states["1"] = DRAFT | {"baseRefName": "stable", "mergeable": "CONFLICTING"}
        self.approve("1")
        self.look(2)
        self.assertEqual((m.load(), self.said("1")), ({"1": self.heads["1"]}, 1))

    def test_a_draft_starts_no_hosted_run_and_holds_nobody(self):
        for number, name in (("1", "Core/A.lean"), ("2", "part-2")):
            self.pull(number, {name: "0"})
            self.approve(number)
        self.states["1"] = DRAFT
        self.look(4)
        self.assertEqual((self.started, self.merged, self.said("1")), ([], ["2"], 1))
        self.states = {}
        self.look(3)
        self.assertEqual(len(self.started), 1)

    def test_a_waiting_train_starts_no_run_for_a_new_draft(self):
        self.train()
        with unittest.mock.patch.object(m, "room", lambda *a: "no machine is free"):
            self.look(3)
        self.assertEqual((self.started, self.aboard()), ([], ["1", "2", "3"]))
        self.states["2"] = DRAFT
        m.step(set(), set())
        self.assertEqual(self.started, [], "a run was started with a draft aboard")
        self.assertIn("train #1, #2, #3 ends, #2 is a draft", self.told())
        self.look(3)
        self.assertEqual((self.aboard(), len(self.started)), (["1", "3"], 1))
        self.assertIn("2", m.load())

    def test_the_run_of_a_train_ends_but_no_check_and_no_merge_follows(self):
        self.train()
        with unittest.mock.patch.object(m, "local", lambda *a: ""):
            self.look(3)
        commit = self.started[0]
        self.runs = [self.run_of(commit, "in_progress", "")]
        self.states["2"] = DRAFT
        self.look(3)
        self.assertEqual((self.aboard(), self.cancelled), (["1", "2", "3"], []))
        self.assertEqual(self.tests, [], "the required checks began with a draft aboard")
        self.runs = [self.run_of(commit)]
        m.step({"900"}, set())
        self.assertEqual((self.tests, self.merged, self.cancelled), ([], [], []))
        self.assertIn("ends, #2 is a draft", self.told())

    def test_failed_jobs_do_not_run_again_for_a_draft(self):
        self.train()
        self.look(3)
        commit = self.started[0]
        self.failed(self.ids[commit], conclusion="cancelled", note=LIMIT)
        self.runs = [self.run_of(commit, conclusion="failure")]
        self.states["2"] = DRAFT
        m.step(set(), set())
        self.assertEqual(self.again, [])
        self.assertIn("ends, #2 is a draft", self.told())
        self.assertEqual(set(m.load()), {"1", "2", "3"})

    def test_a_draft_at_the_last_look_is_not_merged(self):
        for number in "12":
            self.pull(number, {f"part-{number}": "0"})
            self.approve(number)
        self.at("pr view 2 --json state,headRefOid", lambda: self.states.update({"2": DRAFT}))
        self.look(4)
        self.assertEqual(self.merged, ["1"])
        self.assertIn("ends, #2 is a draft", self.told())
        self.assertEqual(set(m.load()), {"2"})

    def test_a_join_that_was_pushed_is_taken_over_for_a_draft(self):
        self.branch("1", {"site/reviewed.json": "1\n"})
        self.approve("1")
        old = self.head("1")
        m.note(join=["1"], joining={"1": old})
        self.states["1"] = DRAFT
        self.put("part-9", "0")
        self.commit("later")
        self.here("fetch", "-q", "origin")
        self.assertEqual(m.run_join(self.top / "folder-1"), "")
        self.look(1)
        self.assertEqual(m.load(), {"1": self.head("1")})
        self.assertNotEqual(self.head("1"), old)

    def test_no_answer_about_the_draft_is_an_error_before_any_act(self):
        self.pull("1", {"part-1": "0"})
        real = m.gh
        for wrong in ({"isDraft": None}, {"isDraft": "false"}, {}):

            def gh(*a, wrong=wrong):
                row = json.loads(real(*a)) if a[1] == "view" else None
                if row is None:
                    return real(*a)
                del row["isDraft"]
                return json.dumps(row | wrong)

            with self.subTest(wrong), unittest.mock.patch.object(m, "gh", gh):
                m.write(m.APPROVED, {})
                with self.assertRaisesRegex(RuntimeError, "whether #1 is a draft"):
                    self.approve("1")
                self.assertEqual(m.load(), {})
                m.write(m.APPROVED, {"1": m.grant("trunk", self.heads["1"])})
                with self.assertRaisesRegex(RuntimeError, "whether #1 is a draft"):
                    self.look(3)
                self.assertEqual((self.merged, list(m.load())), ([], ["1"]))

    def test_a_blocked_train_with_a_draft_lets_the_others_go_on(self):
        for number in "12":
            self.pull(number, {f"part-{number}": "0"})
            self.approve(number)
        self.states["900"] = {"mergeStateStatus": "BLOCKED"}
        self.look(3)
        self.assertEqual(self.aboard(), ["1", "2"])
        self.states["2"] = DRAFT
        self.look(4)
        self.assertEqual((self.merged, list(m.load())), (["1"], ["2"]))
        self.assertEqual(self.told().count("ends, #2 is a draft"), 1)

    def late(self, number, **more):
        """A check of this pull request was stopped at its time limit."""
        self.red(number, self.failed(42, conclusion="cancelled", note=LIMIT))
        self.states[number] |= more

    def test_a_check_at_its_limit_runs_again_only_when_the_draft_is_ready(self):
        self.pull("1", {"part-1": "0"})
        self.approve("1")
        self.late("1", **DRAFT)
        self.look(3)
        self.assertEqual((self.again, list(m.load()), self.said("1")), ([], ["1"], 1))
        self.late("1")
        self.look(1)
        self.assertEqual(self.again, [("42", "--failed")])

    def test_a_check_of_a_train_at_its_limit_does_not_run_again_for_a_draft(self):
        for number in "12":
            self.pull(number, {f"part-{number}": "0"})
            self.approve(number)
        self.states["900"] = {"mergeStateStatus": "BLOCKED"}
        self.look(3)
        self.states["2"] = DRAFT
        self.late("900")
        self.look(1)
        self.assertEqual((self.again, set(m.load())), ([], {"1", "2"}))
        self.assertIn("ends, #2 is a draft", self.told())

    def test_a_draft_can_be_approved_and_is_named(self):
        self.pull("1", {"part-1": "0"})
        self.states["1"] = DRAFT
        self.assertEqual(
            self.approve("1"),
            "#1 is a draft. It is approved, and waits until it is ready for review\n",
        )
        self.assertEqual(m.load(), {"1": self.heads["1"]})
        self.states = {}
        self.assertEqual(self.approve("1"), "")

    def test_a_red_or_changed_draft_still_loses_its_approval(self):
        for change in ({"headRefOid": "b" * 40}, {"state": "CLOSED"}, {"baseRefName": "x"}):
            said = m.judge(view(**(DRAFT | change)), "a" * 40, "trunk")
            self.assertNotIn(said, ("wait", "merge", "it is a draft"))
        red = [{"name": "x", "conclusion": "FAILURE"}]
        said = m.judge(view(**DRAFT, statusCheckRollup=red), "a" * 40, "trunk")
        self.assertEqual(said, "red: x")


class Stop(Train):
    def setUp(self):
        super().setUp()
        self.journal = self.top / "journal"
        self.journal.write_text("listens\n")
        self.enterContext(unittest.mock.patch.object(m.rounds, "JOURNAL", self.journal))

    def test_no_new_join_begins_after_a_stop(self):
        self.script(end=f"echo stop >> '{self.journal}'")
        for number in "12":
            self.branch(number, {"site/reviewed.json": f"{number}\n"})
            self.approve(number)
        old = m.load()
        self.put("site/reviewed.json", "other\n")
        self.commit("other")
        m.note(join=["1", "2"])
        with self.assertRaises(SystemExit) as end:
            m.step(set(), set())
        self.assertEqual((end.exception.code, self.joined.read_text()), (0, "x\n"))
        self.assertEqual(self.journal.read_text().splitlines()[-1], "ended")
        self.assertEqual(m.load(), {"1": self.head("1"), "2": old["2"]})
        self.assertEqual((m.state()["join"], m.state()["joining"]), (["2"], {}))
        self.journal.write_text("listens\n")
        m.step(set(), set())
        self.assertEqual(m.load(), {"1": self.head("1"), "2": self.head("2")})
        self.assertEqual(self.joined.read_text(), "x\nx\n")

    def test_no_new_join_of_a_group_begins_after_a_stop(self):
        rows = [(n, self.pull(n, {f"part-{n}": "0"})) for n in "12"]
        self.here("fetch", "-q", "origin", "refs/pull/1/head", "refs/pull/2/head")
        hand = {"join": ["join"], "statements": {"command": ["compare"], "file": "x"}}
        asked = []

        def join(folder, command):
            if command == ["compare"]:
                return
            asked.append(command)
            self.here("merge", "-q", "--no-ff", "--no-edit", command[-1], where=folder)
            self.journal.write_text("listens\nstop\n")

        with (
            unittest.mock.patch.dict(m.SETTINGS, handover=hand),
            unittest.mock.patch.object(m, "generate", join),
            unittest.mock.patch.object(m, "plain", lambda *a: ("", set())),
            unittest.mock.patch.object(m, "changed", lambda *a: []),
            self.assertRaises(SystemExit),
        ):
            m.together(rows, self.start)
        self.assertEqual(len(asked), 1)
        self.assertEqual(len(self.here("worktree", "list").splitlines()), 1)


if __name__ == "__main__":
    unittest.main()
