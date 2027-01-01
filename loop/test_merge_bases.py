"""A merge lands in the base that was approved, or everything stops."""

import contextlib
import io
import sys
import unittest
import unittest.mock

from merge_world import OWN, Train, m

LAST_LOOK = "pr view 1 --json state,headRefOid,baseRefName,statusCheckRollup"


class Bases(Train):
    def setUp(self):
        super().setUp()
        self.git("branch", "stable", self.start)
        self.here("fetch", "-q", "origin")

    def into_stable(self, number="1"):
        self.states[number] = {"baseRefName": "stable"}

    def proved(self, commit):
        """Give a commit every hosted run that a merge into the release needs."""
        rows = [self.run_of(commit) for _ in m.LONG]
        for row, suite in zip(rows, m.LONG, strict=True):
            row["displayTitle"] = f"long-checks {suite} {commit}"
        self.runs = [*self.runs, *rows]

    def go_on(self):
        with unittest.mock.patch.object(sys, "argv", ["x", "go-on"]):
            m.main()

    def small(self, *numbers):
        for number in numbers:
            self.pull(number, {f"part-{number}": "0"})
            self.approve(number)


class Base(Bases):
    def test_an_approval_holds_the_repository_the_base_and_the_commit(self):
        self.small("1")
        wanted = {"repository": "owner/name", "base": "trunk", "commit": self.heads["1"]}
        self.assertEqual(m.granted(), {"1": wanted | {"reviewer": "mcp:reader"}})

    def test_approval_requires_a_review_and_still_reads_old_rows(self):
        self.pull("1", {"part": "x"})
        args = ["x", "approve", "1", self.heads["1"]]
        with (
            unittest.mock.patch.object(sys, "argv", args),
            self.assertRaisesRegex(SystemExit, "reviewer"),
        ):
            m.main()
        self.assertEqual(m.load(), {})
        with unittest.mock.patch.object(sys, "argv", args + ["--reviewer", "lead read it"]):
            m.main()
        self.assertEqual(m.granted()["1"]["reviewer"], "lead read it")
        m.write(m.APPROVED, {"1": m.grant("trunk", self.heads["1"])})
        self.assertTrue(m.approved("1", "trunk", self.heads["1"]))

    def test_a_withdrawn_grant_stops_an_approved_merge(self):
        grants = OWN / "lead/grants.md"
        self.addCleanup(grants.write_text, grants.read_text())
        grants.write_text("merge = true")
        self.small("1")
        grants.write_text("merge = false")
        self.look(4)
        self.assertFalse([call for call in self.calls if call[:2] == ("pr", "merge")])
        self.assertEqual(self.told().count("grants.md"), 1)
        self.assertEqual(m.load(), {})

    def test_withdrawal_does_not_hide_an_interrupted_merge(self):
        self.small("1")
        self.at("pr merge", unittest.mock.Mock(side_effect=KeyboardInterrupt), late=True)
        with self.assertRaises(KeyboardInterrupt):
            self.look(2)
        with unittest.mock.patch.object(m.grants, "merges", return_value=False):
            self.look(2)
        self.assertEqual((self.asked, m.load()), (["1"], {}))
        self.assertEqual(self.told().count("MERGED"), 1)

    def test_another_base_ends_the_approval_for_good(self):
        self.small("1")
        self.proved(self.heads["1"])
        self.into_stable()
        self.look(4)
        self.assertEqual((self.asked, m.load()), ([], {}))
        self.assertIn("the base is now stable, it was approved for trunk", self.told())
        self.states = {}
        self.look(4)
        self.assertEqual((self.asked, self.told().count("NEEDS LEAD")), ([], 1))
        self.approve("1")
        self.look(2)
        self.assertEqual(self.asked, ["1"])

    def test_an_approval_of_another_repository_ends(self):
        self.small("1")
        m.write(m.APPROVED, {"1": m.grant("trunk", self.heads["1"]) | {"repository": "two/beta"}})
        self.look(3)
        self.assertEqual((self.asked, m.load()), ([], {}))
        self.assertIn("it was approved for two/beta", self.told())

    def elsewhere(self, number, **other):
        """Put an approval in the place of ours that differs in one part, at the same commit."""
        table = m.granted()
        table[number] = m.grant("trunk", self.heads[number]) | other
        m.write(m.APPROVED, table)

    def test_nothing_is_joined_for_another_approval(self):
        for other in ({"repository": "two/beta"}, {"base": "stable"}):
            for cut in (False, True):
                with self.subTest(other=other, cut=cut):
                    self.setUp()
                    self.branch("2", {"part-2": "0"})
                    self.approve("2")
                    self.put("docs/x", "x")
                    self.commit("the base moves")
                    m.note(join=["2"])
                    if cut:
                        with (
                            unittest.mock.patch.object(m, "settle", side_effect=KeyboardInterrupt),
                            self.assertRaises(KeyboardInterrupt),
                        ):
                            m.joins()
                    before, old = self.git("for-each-ref"), self.heads["2"]
                    self.elsewhere("2", **other)
                    calls = len(self.calls)
                    m.joins()
                    self.assertEqual(self.joined.exists(), cut)
                    self.assertEqual((self.git("for-each-ref"), len(self.calls)), (before, calls))
                    self.assertEqual((m.load(), m.state()["moved"]), ({"2": old}, {}))
                    self.assertEqual((m.state()["join"], m.state()["joining"]), ([], {}))
                    self.look(2)
                    self.assertEqual((m.load(), self.asked), ({}, []))

    def test_an_approval_that_changes_during_a_join_is_not_moved(self):
        self.branch("2", {"part-2": "0"})
        self.approve("2")
        self.put("docs/x", "x")
        self.commit("the base moves")
        m.note(join=["2"])
        real = m.run_join

        def joined(folder):
            self.elsewhere("2", repository="two/beta")
            return real(folder)

        with unittest.mock.patch.object(m, "run_join", joined):
            m.joins()
        self.assertEqual(m.granted()["2"]["repository"], "two/beta")
        self.assertEqual((m.load(), m.state()["moved"]), ({"2": self.heads["2"]}, {}))

    def test_nothing_is_tidied_up_for_another_approval(self):
        """At each moment: before the program notes the merge, and before it tidies up."""
        for other in ({"repository": "two/beta"}, {"base": "stable"}):
            for noted in (False, True):
                with self.subTest(other=other, noted=noted):
                    self.setUp()
                    place, commit = self.branch("1", {"part-1": "0"}), self.heads["1"]
                    self.approve("1")
                    self.git("merge", "-q", "--no-ff", "-m", "m", commit)
                    if noted:
                        m.note(**m.landed([("1", commit)], "trunk"))
                    self.elsewhere("1", **other)
                    if not noted:
                        m.note(**m.landed([("1", commit)], "trunk"))
                    m.finish()
                    self.assertTrue(place.exists() and self.head("1"))
                    self.assertEqual((self.settled, m.state()["clean"]), ([], {}))
                    self.assertEqual(list(m.load()), ["1"])
                    self.assertEqual(self.told().count("NOT CLEANED UP: the approval of #1"), 1)

    def test_another_approval_does_not_stop_a_merge(self):
        """Its commit is unknown here, so nothing may ask Git about it."""
        self.small("1")
        self.look(1)
        table = m.granted() | {"7": m.grant("trunk", "c" * 40) | {"repository": "two/beta"}}
        m.write(m.APPROVED, table)
        m.landed([("1", self.heads["1"])], "trunk")
        self.assertEqual(m.state()["join"], [])

    def test_an_approval_without_its_base_is_an_error(self):
        for row in ("a" * 40, {"commit": "a" * 40}):
            m.write(m.APPROVED, {"1": row})
            with self.assertRaisesRegex(RuntimeError, "#1 has no base"):
                m.step(set(), set())

    def test_a_quote_in_a_workflow_name_still_requires_review(self):
        name = '.github/workflows/build"two.yml'
        self.pull("1", {name: "name: build"})
        said = self.approve("1")
        self.assertIn("--read-checks", said)
        self.assertIn(name, said)
        self.assertEqual(m.load(), {})

    def test_a_quote_in_a_source_name_still_requires_a_run(self):
        commit = self.ready('Core/a"b.lean')
        self.look(2)
        self.assertEqual((self.asked, self.started), ([], [commit]))

    def test_a_newer_failed_run_blocks_both_bases_in_either_order(self):
        for base in ("stable", "trunk"):
            for first in (True, False):
                with self.subTest(base=base, failure_first=first):
                    self.setUp()
                    if base == "stable":
                        self.into_stable()
                        commit = self.ready()
                        self.proved(commit)
                        for number, run in enumerate(self.runs, 100):
                            run["databaseId"] = number
                    else:
                        old = self.pull("1", {"Core/A.lean": "x"})
                        commit = self.pull("1", {"docs/a": "x"}, old)
                        self.approve("1")
                        self.runs = [self.run_of(commit, number=75), self.run_of(old)]
                    failed = self.runs[0] | {"databaseId": 1001, "conclusion": "failure"}
                    self.failed(1001)
                    self.runs.insert(0 if first else len(self.runs), failed)
                    self.look(2)
                    self.assertEqual(self.asked, [])
                    self.assertEqual(m.load(), {})

    def test_a_base_outside_the_settings_is_not_approved(self):
        self.pull("1", {"part-1": "0"})
        self.states["1"] = {"baseRefName": "elsewhere"}
        self.assertIn("REFUSED: #1 is not approved, it goes into elsewhere", self.approve("1"))
        self.assertEqual(m.load(), {})

    def stops(self, number, *merged):
        """Everything stands still after a merge into the release until the lead calls `go-on`."""
        self.assertEqual(self.asked, [number])
        self.assertNotEqual(self.git("rev-parse", "stable"), self.start)
        self.assertEqual(self.told().count(f"STOPPED: #{number} at"), 1)
        self.assertIn("is not in trunk. GitHub names stable as its base", self.told())
        for member in merged:
            self.assertIn(f"PR {member} at {self.heads[member]}: its merge is not in", self.told())
        self.assertNotIn("MERGED", self.told())
        self.small("5")
        self.look(4)
        self.assertEqual((self.asked, list(m.load())), ([number], ["5"]))
        self.go_on()
        self.look(3)
        self.assertEqual((self.asked, m.load()), ([number, "5"], {}))

    def test_a_new_base_at_the_merge_call_of_a_single_one_stops_everything(self):
        self.small("1")
        self.at("pr merge", self.into_stable)
        self.look(3)
        self.stops("1", "1")

    def test_a_new_base_at_the_merge_call_of_a_train_stops_everything(self):
        self.small("1", "2")
        self.at("pr merge", lambda: self.into_stable("900"))
        self.look(4)
        self.stops("900", "1", "2")

    def test_a_program_that_ends_at_a_merge_into_another_base_stops_when_it_is_back(self):
        self.small("1")

        def dies():
            raise KeyboardInterrupt

        self.at("pr merge", self.into_stable)
        self.at("pr merge", dies, late=True)
        with self.assertRaises(KeyboardInterrupt):
            self.look(3)
        self.assertEqual(self.told(), "")
        self.put("docs/x", "somebody moves the base")
        self.commit("moved")
        self.look(2)
        self.stops("1", "1")

    def test_a_stale_reply_after_a_crash_cannot_hide_a_merge_elsewhere(self):
        self.small("1")
        self.at("pr merge", self.into_stable)
        self.at("pr merge", unittest.mock.Mock(side_effect=KeyboardInterrupt), late=True)
        with self.assertRaises(KeyboardInterrupt):
            self.look(2)
        self.put("docs/x", "somebody moves the base")
        self.commit("moved")
        self.small("2")
        real = m.asked

        def stale(kind, number, fields):
            if number == "1":
                m.asked = real
                return {"state": "OPEN", "baseRefName": "trunk"}
            return real(kind, number, fields)

        with unittest.mock.patch.object(m, "asked", stale):
            self.look(2)
        self.assertEqual(self.asked, ["1"])
        self.assertTrue(m.HALT.exists())
        self.assertIn("GitHub names stable as its base", self.told())
        self.assertEqual(list(m.load()), ["2"])

    def lose_reply(self, *, merged=False):
        self.at("pr merge", unittest.mock.Mock(side_effect=RuntimeError("HTTP 502")), late=merged)
        green, tested = set(), set()
        with self.assertRaisesRegex(RuntimeError, "HTTP 502"):
            for _ in range(4):
                m.step(green, tested)
        return green, tested

    def test_an_open_pull_gets_one_more_try_after_a_lost_merge_call(self):
        self.small("1", "2")
        approved = m.granted()
        caches = self.lose_reply()
        self.later(m.MERGED_MINUTES - 1)
        m.step(*caches)
        self.assertEqual((self.asked, self.told()), ([], ""))
        self.later(1)
        m.step(*caches)
        self.assertFalse(m.HALT.exists())
        self.assertEqual(m.granted(), approved)
        self.assertEqual(self.told().count("retry"), 1)
        for _ in range(4):
            m.step(*caches)
        self.assertEqual((self.asked, self.merged), (["900"], ["1", "2"]))
        self.assertEqual(len(self.tests), 2)
        self.assertFalse(m.HALT.exists())

    def test_a_second_lost_merge_call_halts_the_train(self):
        self.small("1")
        self.lose_reply()
        self.later(m.MERGED_MINUTES)
        self.lose_reply()
        self.later(m.MERGED_MINUTES)
        self.look(3)
        self.assertTrue(m.HALT.exists())
        self.assertEqual((self.asked, m.load()), ([], {}))
        self.assertEqual(self.told().count("retry"), 1)
        self.assertEqual(self.told().count("STOPPED"), 1)

    def test_a_lost_reply_after_the_merge_never_repeats_the_call(self):
        self.small("1")
        self.lose_reply(merged=True)
        self.later(m.MERGED_MINUTES)
        self.look(4)
        self.assertEqual(len([call for call in self.calls if call[:2] == ("pr", "merge")]), 1)
        self.assertEqual((self.merged, m.load()), (["1"], {}))
        self.assertNotIn("retry", self.told())
        self.assertFalse(m.HALT.exists())

    def test_the_base_catches_up_one_round_after_a_lost_merge_reply(self):
        self.small("1")
        self.lose_reply(merged=True)
        with unittest.mock.patch.object(m, "tip_of", return_value=self.start):
            self.look(1)
        self.assertFalse(m.HALT.exists())
        self.assertEqual(self.told(), "")
        self.look(1)
        self.assertEqual((self.asked, m.load()), (["1"], {}))
        self.assertEqual(self.told().count("MERGED"), 1)
        self.assertFalse(m.HALT.exists())

    def test_conflicting_evidence_after_a_lost_reply_halts_without_a_retry(self):
        for change, wait in (
            ({"baseRefName": "stable"}, 0),
            ({"state": "MERGED"}, m.MERGED_MINUTES),
            ({"headRefOid": "b" * 40}, m.MERGED_MINUTES),
        ):
            with self.subTest(change=change):
                self.setUp()
                self.small("1")
                self.lose_reply()
                self.states["1"] = change
                if wait:
                    self.later(wait - 1)
                    self.look(1)
                    self.assertFalse(m.HALT.exists())
                    self.later(1)
                self.look(1)
                self.assertTrue(m.HALT.exists())
                self.assertNotIn("retry", self.told())

    def test_a_merge_that_never_shows_in_the_base_stops_everything(self):
        self.small("1")
        with unittest.mock.patch.object(m, "tip_of", lambda base: self.start):
            self.look(4)
            self.assertEqual((self.asked, self.told()), (["1"], ""))
            self.later(6)
            self.look(2)
        self.assertEqual(self.told().count("STOPPED: #1 at"), 1)
        self.assertTrue(m.HALT.exists())

    def test_a_merge_by_hand_that_the_base_does_not_show_yet_is_awaited(self):
        commit = self.ready()
        self.look(2)
        self.states["1"] = {"state": "MERGED"}
        self.look(3)
        self.assertEqual((self.aboard(), list(m.load()), self.told()), (["1"], ["1"], ""))
        self.git("merge", "-q", "--no-ff", "-m", "by hand", commit)
        self.look(2)
        self.assertEqual((m.load(), self.told().count("MERGED")), ({}, 1))

    def test_a_dry_run_gives_each_approval_its_base(self):
        self.pull("1", {"part-1": "0"})
        self.into_stable()
        words = ["x", "dry", "1", self.heads["1"]]
        with (
            contextlib.redirect_stdout(io.StringIO()) as out,
            unittest.mock.patch.object(sys, "argv", words),
        ):
            names = m.APPROVED, m.STATE, m.LOG
            try:
                m.main()
            finally:
                m.DRY = False
                m.APPROVED, m.STATE, m.LOG = names
        self.assertIn(f"#1 into stable at {self.heads['1']}: no green run", out.getvalue())


class Member(Bases):
    """Each member of a train is looked at again directly before it lands."""

    def test_a_member_with_another_base_stops_the_landing(self):
        self.small("1", "2")
        self.at(LAST_LOOK, self.into_stable)
        self.look(4)
        self.assertEqual((self.asked[:1], self.merged), (["2"], ["2"]))
        self.assertIn("train #1, #2 ends, #1 goes into stable now", self.told())
        self.assertEqual(self.told().count("PR 1 at"), 1)
        self.assertIn("the base is now stable, it was approved for trunk", self.told())
        self.states.pop("1")
        self.look(4)
        self.assertEqual((self.asked, m.load()), (["2"], {}))

    def test_a_member_with_a_red_check_stops_the_landing(self):
        self.small("1", "2")
        self.at(LAST_LOOK, lambda: self.red("1", self.failed(7, name="Links")))
        self.look(4)
        self.assertEqual((self.merged, m.load()), (["2"], {}))
        self.assertIn("train #1, #2 ends, #1 is red: Links", self.told())
        self.assertIn(f"PR 1 at {self.heads['1']}: red: Links", self.told())

    def test_a_member_whose_required_check_runs_again_waits(self):
        self.small("1", "2")
        self.look(1)
        row = [{"name": "Links", "conclusion": ""}, {"name": "Pins", "conclusion": "SUCCESS"}]
        self.at(LAST_LOOK, lambda: self.states.update({"1": {"statusCheckRollup": row}}))
        self.look(4)
        self.assertEqual((self.asked, self.aboard()), ([], ["1", "2"]))
        self.assertEqual(m.state()["trains"]["trunk"]["stage"], "the checks of #1")
        self.states = {}
        self.look(2)
        self.assertEqual((self.asked, self.merged), (["900"], ["1", "2"]))

    def test_a_second_workflow_with_the_same_check_name_must_finish(self):
        self.small("1", "2")
        rows = [
            {"name": "Pins", "conclusion": "SUCCESS"},
            {"name": "Links", "workflowName": "primary", "conclusion": "SUCCESS"},
            {"name": "Links", "workflowName": "secondary", "status": "IN_PROGRESS"},
        ]
        self.at(LAST_LOOK, lambda: self.states.update({"1": {"statusCheckRollup": rows}}))
        self.look(4)
        self.assertEqual(self.asked, [])
        self.assertEqual(self.aboard(), ["1", "2"])
        rows[-1].update(status="COMPLETED", conclusion="SUCCESS")
        self.look(2)
        self.assertEqual((self.asked, self.merged), (["900"], ["1", "2"]))

    def test_one_that_leaves_at_the_merge_call_is_not_told_as_merged(self):
        self.small("1", "2")
        self.at("pr merge", self.into_stable)
        self.look(4)
        self.assertEqual(self.asked, ["900"])
        self.assertNotIn("PR 1", self.told())
        self.later(6)
        self.look(1)
        self.assertIn(
            f"PR 1 at {self.heads['1']} is in trunk, but its pull request is still open",
            self.told(),
        )
        self.assertNotIn(f"PR 1 at {self.heads['1']}: MERGED", self.told())
        self.assertIn(f"PR 2 at {self.heads['2']}: MERGED", self.told())


class NoRemoteCheck(Train):
    """When no check on GitHub is required, the local one runs on every head."""

    def setUp(self):
        super().setUp()
        change = unittest.mock.patch.object(m, "ALWAYS", set())
        change.start()
        self.addCleanup(change.stop)

    def test_a_single_one_on_top_of_its_base_is_tested_here(self):
        self.pull("1", {"part-1": "1"})
        self.approve("1")
        self.look(2)
        self.assertEqual((self.merged, len(self.tests)), (["1"], 1))

    def test_a_red_one_is_not_merged(self):
        self.pull("1", {"part-1": "2"})
        self.approve("1")
        self.look(3)
        self.assertEqual((self.merged, len(self.tests), m.load()), ([], 1, {}))
        self.assertIn("FAIL total 2", self.told())


if __name__ == "__main__":
    unittest.main()
