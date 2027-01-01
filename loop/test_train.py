"""The rules of the merge train."""

import contextlib
import fcntl
import io
import sys
import threading
import unittest
import unittest.mock

from merge_world import H, Train, m, view
from world import PATIENCE


class Lean(Train):
    def test_a_missing_run_is_started_once_and_awaited(self):
        for name in (
            "Core/A.lean",
            "plans/plan.json",
            "tests/B.lean",
            "lean-toolchain",
            "lake-manifest.json",
        ):
            with self.subTest(name=name):
                self.setUp()
                commit = self.ready(name)
                self.look(4)
                self.assertEqual((self.merged, list(m.load()), len(self.started)), ([], ["1"], 1))
                self.assertEqual(self.tree(self.started[0]), self.tree(commit, self.origin))
        commit = self.started[0]
        self.runs = [self.run_of(commit, "in_progress", "")]
        self.look(3)
        self.assertEqual(self.merged, [])
        self.runs = [self.run_of(commit)]
        self.look(3)
        self.assertEqual((self.merged, len(self.started)), (["1"], 1))

    def test_a_second_fetch_repairs_a_moved_tracking_branch(self):
        commit = self.ready()
        self.here("update-ref", "refs/remotes/origin/trunk", self.git("rev-parse", "trunk~1"))
        m.fetch("1", "trunk", commit)
        self.assertEqual(self.here("rev-parse", "origin/trunk"), self.start)

    def test_other_files_need_no_run(self):
        for number, name in enumerate(("docs/lean.md", "Core/Parts/README.md"), 1):
            with self.subTest(name=name):
                self.pull(str(number), {name: "x"})
                self.approve(str(number))
                self.look(2)
                self.assertEqual((self.merged[-1:], self.started), ([str(number)], []))

    def test_a_run_on_an_ancestor_counts_until_a_lean_file_changes(self):
        tested = self.pull("1", {"Core/A.lean": "x"})
        self.pull("1", {"docs/a": "x"}, tested)
        self.approve("1")
        self.runs = [self.run_of(tested, "queued", "")]
        self.look(3)
        self.assertEqual((self.merged, self.started), ([], []))
        self.runs = [self.run_of(tested)]
        self.look(2)
        self.assertEqual((self.merged, self.started), (["1"], []))
        self.pull("2", {"Core/B.lean": "x"}, tested)
        self.approve("2")
        self.look(3)
        self.assertEqual(self.merged, ["1"])
        self.assertEqual(len(self.started), 1)

    def test_a_green_run_of_another_suite_or_commit_does_not_count(self):
        commit = self.ready()
        other = self.pull("9", {"Core/A.lean": "y"})
        self.here("fetch", "-q", "origin", "refs/pull/9/head")
        self.runs = [
            self.run_of(commit) | {"displayTitle": f"long-checks build {commit}"},
            self.run_of(other, number=51),
            self.run_of("c" * 40, number=52),
        ]
        self.look(3)
        self.assertEqual(self.merged, [])
        self.assertEqual(len(self.started), 1)

    def test_a_red_run_of_a_single_one_ends_the_approval_with_its_reason(self):
        self.ready()
        self.look(2)
        self.fails(self.started[0], "FAIL 0.9s tests/A.lean")
        self.look(3)
        self.assertEqual((self.merged, m.load(), len(self.started)), ([], {}, 1))
        self.assertEqual(self.told().count("FAIL 0.9s tests/A.lean"), 1)
        self.assertEqual(m.state()["runs"], {"1001": "1"}, "watch.py would tell it again")
        self.assertEqual(self.trains(), [])

    def test_a_run_that_never_appears_is_told_once_and_awaited(self):
        commit = self.ready()
        self.look(2)
        self.lost = {str(self.ids[commit])}
        self.later(60 * 24)
        for rounds in range(2, 14):
            self.look(1)
            told = self.told().count("10 times in a row GitHub did not show the run of long-files")
            self.assertEqual(told, int(rounds > 10), rounds)
        self.assertIn(self.requests[commit], self.told())
        self.assertEqual((list(m.load()), self.started), (["1"], [commit]))
        self.runs = [self.run_of(commit)]
        self.look(2)
        self.assertEqual((self.merged, self.started), (["1"], [commit]))

    def test_a_run_on_a_later_page_is_found(self):
        commit = self.ready()
        self.look(2)
        self.runs = [self.run_of(H, number=number) for number in range(2000, 2250)]
        self.runs.append(self.run_of(commit))
        self.look(2)
        self.assertEqual((self.merged, self.started), (["1"], [commit]))
        self.assertTrue(m.state()["requests"][commit]["ended"])

    def test_its_own_green_run_counts_behind_many_others_and_a_red_ancestor(self):
        old = self.pull("1", {"Core/A.lean": "x"})
        self.pull("1", {"docs/a": "x"}, old)
        self.approve("1")
        self.look(2)
        (commit,) = self.started
        others = [self.run_of(H, number=number) for number in range(2000, 2199)]
        red = self.run_of(old, conclusion="failure", number=900)
        self.runs = [red, *others, self.run_of(commit)]
        self.look(3)
        self.assertEqual((self.merged, self.started), (["1"], [commit]))

    def test_its_own_green_run_counts_although_github_does_not_list_every_run(self):
        commit = self.ready()
        self.look(2)
        self.beyond, self.hidden = [self.run_of(commit)], 1
        self.look(3)
        self.assertEqual((self.merged, self.started), (["1"], [commit]))

    def test_a_green_run_of_an_ancestor_counts_behind_a_red_one(self):
        old = self.pull("1", {"Core/A.lean": "x"})
        self.pull("1", {"docs/a": "x"}, old)
        self.approve("1")
        others = [self.run_of(H, number=number) for number in range(2000, 2199)]
        red = self.run_of(old, conclusion="failure", number=900)
        self.runs = [red, *others, self.run_of(old, number=901)]
        self.look(3)
        self.assertEqual((self.merged, self.started), (["1"], []))

    def test_an_ended_run_that_github_does_not_show_any_more_is_not_replaced(self):
        commit = self.ready()
        self.look(2)
        m.mark(commit, ended=True)
        self.lost = {str(self.ids[commit])}
        self.look(12)
        self.assertEqual((self.started, list(m.load())), ([commit], ["1"]))
        self.assertEqual(self.told().count("10 times in a row GitHub did not show the run"), 1)

    def test_the_same_commit_in_another_train_is_not_started_again(self):
        """The first train ends because its base moved. Its run does not show yet."""
        commit = self.ready()
        self.look(2)
        self.pull("2", {"docs/a": "x"})
        self.git("merge", "-q", "--no-ff", "-m", "by hand", self.heads["2"])
        self.look(5)
        self.assertEqual(self.started, [commit])
        self.assertEqual(self.aboard(), ["1"])

    def test_the_same_lean_files_run_again_after_a_red_run(self):
        """The red run tested an older commit. The new one gets its own run, as before."""
        commit = self.ready()
        self.look(2)
        self.failed(self.ids[commit])
        self.runs = [self.run_of(commit, conclusion="failure")]
        self.look(2)
        self.assertEqual(m.load(), {})
        self.move("1", {"docs/a": "x"})
        self.approve("1")
        self.look(3)
        self.assertEqual(self.started, [commit, self.heads["1"]])

    def test_a_refused_start_ends_the_approval(self):
        commit, real = self.ready(), m.gh

        def refuses(*words):
            if words[0] == "workflow":
                raise m.runners.Absent("gh workflow run: HTTP 422: no")
            return real(*words)

        m.gh = refuses
        self.look(3)
        self.assertEqual((m.load(), m.state()["requests"]), ({}, {}))
        self.assertIn("long-files run was not started: GitHub refused it", self.told())
        m.gh = real
        self.approve("1")
        self.look(3)
        self.assertEqual(self.started, [commit])

    def test_a_private_repository_starts_nothing(self):
        self.private = "true"
        self.ready()
        self.look(3)
        self.assertEqual((self.started, self.merged, m.state()["requests"]), ([], [], {}))
        self.assertIn("run was not started: the repository is private", self.told())

    def test_a_private_repository_repeats_nothing(self):
        commit = self.ready()
        self.look(2)
        limit = {"conclusion": "timed_out", "name": "long-files 6 of 12"}
        self.failed(self.ids[commit], **limit)
        self.runs = [self.run_of(commit, conclusion="failure")]
        self.private = "true"
        self.look(2)
        self.assertEqual((self.again, m.load()), ([], {}))

    def test_release_starts_nothing(self):
        self.git("branch", "stable", self.start)
        self.here("fetch", "-q", "origin")
        self.states["1"] = {"baseRefName": "stable"}
        self.ready()
        self.look(2)
        self.assertEqual((self.started, self.merged), ([], []))
        self.assertIn("no green run of slow-a", self.told())


class Together(Train):
    def records(self, *, base=True, extra=""):
        calls = self.top / "calls"
        compare = f"echo compare >> {calls}; echo combined >site/reviewed.json"
        join = f'git merge -q --no-ff -X ours -m Join "$1" && echo join >> {calls}' + extra
        self.enterContext(
            unittest.mock.patch.dict(
                m.SETTINGS["handover"],
                {
                    "join": ["sh", "-ec", join, "join"],
                    "statements": {"command": ["sh", "-ec", compare], "file": "site/reviewed.json"},
                },
            )
        )
        if base:
            self.put("site/reviewed.json", "new base")
            self.commit("change the record")
        for number in "12":
            self.pull(number, {"site/reviewed.json": number, f"Core/{number}.lean": number})
            if base:
                self.states[number] = {"mergeable": "CONFLICTING"}
            self.approve(number)
        return calls

    def test_records_conflicting_with_the_base_share_one_comparison_and_one_run(self):
        calls = self.records()
        self.look(4)
        self.assertIn("trunk", m.state()["trains"], self.told())
        self.assertEqual(self.aboard(), ["1", "2"])
        self.assertEqual(calls.read_text().splitlines(), ["join", "join", "compare"])
        (result,) = self.started
        self.assertEqual(self.here("show", f"{result}:site/reviewed.json"), "combined")
        self.runs = [self.run_of(result)]
        self.look(3)
        self.assertEqual((self.asked, self.merged), (["900"], ["1", "2"]))
        self.assertEqual(self.tree("trunk", self.origin), self.tree(result))

    def test_conflicts_between_members_leave_out_only_the_other_file(self):
        calls = self.records(base=False)
        self.pull("3", {"Core/1.lean": "other", "site/reviewed.json": "3"})
        self.approve("3")
        self.look(3)
        self.assertEqual(self.aboard(), ["1", "2"])
        self.assertIn("Core/1.lean", self.told())
        self.assertEqual(calls.read_text().count("compare"), 1)
        self.fails(self.started[0], "FAIL 0.9s Core/1.lean")
        self.look(1)
        self.assertEqual(m.state()["alone"], ["1", "2"])
        self.assertFalse(self.merged)

    def test_a_join_changing_source_never_reaches_the_train(self):
        self.records(extra="; echo extra > source; git commit -qam extra")
        self.look(2)
        self.assertFalse(self.trains())
        self.assertIn("source", self.told())
        self.assertFalse(self.merged)

    def test_three_approved_ones_need_one_run_and_land_as_the_tested_tree(self):
        commit = self.three()
        self.assertEqual(self.trains(), [f"train/trunk-{commit[:12]}"])
        self.runs = [self.run_of(commit)]
        self.look(3)
        self.assertEqual((self.merged, self.started), (["3", "1", "2"], [commit]))
        self.assertEqual(self.tree("trunk", self.origin), self.tree(commit))
        self.assertFalse(self.joined.exists())
        self.assertEqual(
            (self.trains(), m.state()["trains"], m.state()["ended"], self.cancelled, self.closed),
            ([], {}, [], [], {}),
        )
        self.assertNotIn("ends", self.told())
        self.assertEqual(self.asked, ["900"])
        self.assertEqual(
            self.texts["900"],
            ("Merge train: #3, #1, #2", "\n".join(f"- #{n} at {self.heads[n]}" for n in "312")),
        )
        self.assertEqual(m.state()["runs"], {"1001": "900 (train of #3, #1, #2)"})

    def test_one_approved_during_the_run_waits_for_the_next_train(self):
        commit = self.three()
        self.pull("5", {"docs/a": "x"})
        self.approve("5")
        self.runs = [self.run_of(commit, "queued", "")]
        self.look(3)
        self.assertEqual(self.merged, [])
        self.runs = [self.run_of(commit)]
        self.look(2)
        self.assertEqual(self.merged[:3], ["3", "1", "2"])
        self.look(3)
        self.assertEqual((self.merged[3:], self.asked), (["5"], ["900", "5"]))

    def test_a_change_of_the_checks_gets_a_train_of_its_own(self):
        self.pull("1", {"Core/1.lean": "x"})
        self.approve("1")
        self.pull("2", {"Core/2.lean": "x", ".github/x": "x"})
        self.approve("2", "--read-checks")
        self.look(3)
        self.assertEqual(self.aboard(), ["1"])

    def test_a_red_file_with_one_author_takes_out_that_one_only(self):
        self.put("tests/A.lean", "public import Core.Base\nimport Lean\n")
        self.put("Core/Base.lean", "import Core.2\n")
        self.put("Core/2.lean", "old")
        self.start = self.commit("base")
        self.here("fetch", "-q", "origin")
        commit = self.three()
        self.fails(commit, "FAIL 0.9s tests/A.lean")
        self.look(3)
        self.assertEqual((sorted(m.load()), len(self.started), self.merged), (["1", "3"], 2, []))
        self.assertIn(
            f"PR 2 at {self.heads['2']}: red: long-files\n"
            "    long-files 6 of 12: FAIL 0.9s tests/A.lean",
            self.told(),
        )
        self.runs = [self.run_of(self.started[1])]
        self.look(2)
        self.assertEqual(self.merged, ["3", "1"])

    def each_alone(self, log):
        self.fails(self.three(self.branch), log)
        self.look(3)
        self.assertEqual((len(m.load()), len(self.started)), (3, 2))
        self.assertIn("train #3, #1, #2: red: long-files", self.told())
        self.assertEqual(self.aboard(), ["3"])

    def test_a_red_file_without_an_author_sends_each_alone(self):
        self.each_alone("FAIL 0.9s tests/A.lean")
        self.runs = [self.run_of(self.started[1])]
        self.look(5)
        self.assertEqual(
            (self.merged, len(self.started), self.started[2]), (["3"], 3, self.head("1"))
        )
        self.assertEqual(self.aboard(), ["1"])

    def test_red_files_of_two_authors_send_each_alone(self):
        self.each_alone("FAIL 0.9s Core/1.lean\nFAIL 0.9s Core/2.lean")

    def test_a_red_run_that_names_no_file_sends_each_alone(self):
        self.each_alone("no space left")

    def test_a_toolchain_can_break_every_file(self):
        self.fails(self.three(f1={"lean-toolchain": "x"}), "FAIL 0.9s tests/A.lean")
        self.look(2)
        self.assertEqual(sorted(m.load()), ["2", "3"])

    def test_a_head_that_moves_during_the_run_ends_the_train_and_its_run(self):
        self.allow(2)
        commit = self.three()
        self.runs = [
            self.run_of(commit, "in_progress", ""),
            self.run_of("d" * 40, "in_progress", "", 72),
        ]
        self.pull("1", {"Core/1.lean": "y"}, self.heads["1"])
        self.look(4)
        self.assertEqual(
            (self.merged, sorted(m.load()), self.cancelled, len(self.started)),
            ([], ["2", "3"], ["1001"], 2),
        )
        self.assertIn("PR 1 at", self.told())
        self.assertIn(
            "train #3, #1, #2 ends, #1 changed on GitHub"
            if "changed on" in self.told()
            else "train #3, #1, #2 ends, #1 is no longer approved",
            self.told(),
        )
        self.assertRegex(self.closed["900"], "^This train was not merged: #1 [^.]*[.]$")
        self.runs = [self.run_of(commit, "completed", "cancelled"), self.run_of(self.started[1])]
        self.look(3)
        self.assertEqual((self.merged, self.trains(), self.cancelled), (["3", "2"], [], ["1001"]))

    def test_a_merge_by_hand_during_the_run_ends_the_train(self):
        commit = self.three()
        self.put("docs/hand", "x")
        self.commit("by hand")
        self.runs = [self.run_of(commit)]
        self.look(4)
        self.assertEqual(self.merged, [])
        self.assertEqual(
            self.told().count(
                "train #3, #1, #2 ends, trunk changed. What is still approved waits for a new test"
            ),
            1,
        )
        self.assertEqual(len(self.started), 2)
        self.runs = [self.run_of(self.started[1])]
        self.look(3)
        self.assertEqual(self.merged, ["3", "1", "2"])
        self.assertEqual(self.tree("trunk", self.origin), self.tree(self.started[1]))

    def test_a_program_that_ends_during_the_run_goes_on_with_it(self):
        commit = self.three()
        self.runs = [self.run_of(commit, "queued", "")]
        self.look(3)
        self.assertEqual((self.started, self.cancelled), ([commit], []))
        self.runs = [self.run_of(commit)]
        self.look(3)
        self.assertEqual((self.merged, self.started), (["3", "1", "2"], [commit]))

    def cut_off(self, name):
        """Kill the program at one of its functions. A new one goes on with the same train."""
        commit = self.three(self.branch)
        self.runs = [self.run_of(commit)]
        with (
            unittest.mock.patch.object(m, name, side_effect=KeyboardInterrupt),
            self.assertRaises(KeyboardInterrupt),
        ):
            self.look(3)
        self.assertEqual(self.merged, ["3", "1", "2"])
        # Cleanup and removal of the train must reach disk in the same write.
        self.assertEqual(m.state()["clean"], {})
        self.look(3)
        self.assertEqual(
            (
                self.asked,
                self.started,
                self.joined.exists(),
                m.load(),
                self.trains(),
                m.state()["trains"],
            ),
            (["900"], [commit], False, {}, [], {}),
        )
        self.assertEqual(self.tree("trunk", self.origin), self.tree(commit))
        self.assertEqual(self.told().count("MERGED. Folder"), 3)
        self.assertEqual(self.told().count("NEEDS LEAD"), 3)

    def test_a_program_that_ends_right_after_the_merge_goes_on(self):
        self.cut_off("arrive")

    def test_a_program_that_ends_before_it_notes_a_merge_goes_on(self):
        self.cut_off("landed")

    def test_a_program_that_ends_before_it_clears_the_train_goes_on(self):
        self.cut_off("scrap")

    def test_a_member_that_changes_during_the_last_look_stops_the_merge(self):
        commit = self.three()
        self.runs = [self.run_of(commit)]
        self.at("pr view 3 --json state,headRefOid", lambda: self.move("1", {"docs/x": "x"}))
        self.look(2)
        self.assertEqual(self.asked, [])
        self.assertIn("train #3, #1, #2 ends, #1 changed on GitHub.", self.told())
        self.assertEqual(list(m.load()), ["3", "2"])

    def test_a_pull_request_that_goes_into_another_base_by_now_is_not_merged(self):
        commit = self.ready()
        self.look(2)
        self.runs = [self.run_of(commit)]
        self.git("branch", "stable", self.start)
        runs = [self.run_of(commit) for _ in range(3)]
        for run, suite in zip(runs, ("slow-a", "slow-b", "slow-c"), strict=True):
            run["displayTitle"] = f"long-checks {suite} {commit}"
        self.runs += runs
        wanted = "pr view 1 --json state,headRefOid"
        self.at(wanted, lambda: self.states.update({"1": {"baseRefName": "stable"}}))
        self.look(4)
        self.assertEqual((self.asked, m.load()), ([], {}))
        why = f"PR 1 at {commit}: the base is now stable, it was approved for trunk"
        self.assertEqual(self.told().count(why), 1)
        self.states = {}
        self.look(4)
        self.assertEqual((self.asked, self.told().count("PR 1")), ([], 1))

    def test_a_member_is_not_joined_during_the_run(self):
        self.put("docs/n", "x")
        self.commit("moved")
        commit = self.three(self.branch)
        self.runs = [self.run_of(commit, "queued", "")]
        m.note(join=["1"])
        self.look(3)
        self.assertEqual(
            (self.joined.exists(), self.aboard(), len(self.started)), (False, ["3", "1", "2"], 1)
        )

    def test_a_red_local_check_ends_the_train_too(self):
        self.pull("1", {"Core/1.lean": "x", "part-1": "1"})
        self.pull("2", {"part-2": "1"})
        self.approve("1")
        self.approve("2")
        self.look(2)
        self.assertEqual(m.state()["trains"], {})
        self.look(2)
        self.assertEqual(self.aboard(), ["1"])
        self.assertEqual(len(self.started), 2)


class Dry(Train):
    """The dry run says why a pull request goes alone."""

    def dry(self):
        names = m.APPROVED, m.STATE, m.LOG
        with contextlib.redirect_stdout(io.StringIO()) as out:
            try:
                m.dry([])
            finally:
                m.DRY = False
                m.APPROVED, m.STATE, m.LOG = names
        return out.getvalue().splitlines()

    def line(self, number, rest, base="trunk"):
        return f"#{number} into {base} at {self.heads[number]}: {rest}"

    def small(self, number, *files):
        self.pull(number, dict.fromkeys((f"docs/{number}", *files), "x"))
        self.approve(number, *(["--read-checks"] if files else []))

    def test_files_of_the_checks_are_named_up_to_three(self):
        self.small("1", ".github/a", ".github/b", ".github/c")
        self.small("2", ".github/a", ".github/b", ".github/c", ".github/d")
        said = self.dry()
        why = "merge, goes alone: it changes files of the checks: .github/a, .github/b, .github/c"
        self.assertIn(self.line("1", why), said)
        self.assertIn(self.line("2", f"{why} and 1 more"), said)
        self.assertIn("WOULD test and merge into trunk: #1", said)

    def test_a_red_train_without_a_culprit_is_named(self):
        for number in "12":
            self.small(number)
        m.note(alone=["1"])
        said = self.dry()
        why = "its last train was red without a culprit or could not be built"
        self.assertIn(self.line("1", f"merge, goes alone: {why}"), said)
        self.assertIn(self.line("2", "merge"), said)
        self.assertIn("WOULD test and merge into trunk: #1", said)

    def test_a_base_without_trains_is_named(self):
        self.git("branch", "stable", self.start)
        self.states["1"] = {"baseRefName": "stable"}
        self.small("1")
        with unittest.mock.patch.object(m, "proofs", return_value="merge"):
            said = self.dry()
        self.assertIn(
            self.line("1", "merge, goes alone: stable takes no trains", "stable"),
            said,
        )
        self.assertIn("WOULD test and merge into stable: #1", said)

    def test_members_of_a_train_get_no_reason(self):
        for number in "12":
            self.small(number)
        said = self.dry()
        for number in "12":
            self.assertIn(self.line(number, "merge"), said)
        self.assertIn("WOULD test and merge into trunk: #1, #2", said)

    def test_a_head_that_moved_is_told_without_its_files(self):
        self.small("1", ".github/a")
        old = self.heads["1"]
        new = self.pull("1", {"docs/1": "y"})
        self.assertIn(f"#1 into trunk at {old}: the head is now {new}", self.dry())

    def test_a_moved_head_on_stable_gets_no_reason(self):
        self.git("branch", "stable", self.start)
        self.states["1"] = {"baseRefName": "stable"}
        self.small("1")
        old = self.heads["1"]
        new = self.pull("1", {"docs/1": "y"})
        self.assertIn(f"#1 into stable at {old}: the head is now {new}", self.dry())

    def test_another_base_gets_no_reason(self):
        self.git("branch", "stable", self.start)
        self.states["1"] = {"baseRefName": "stable"}
        self.small("1")
        self.states["1"] = {"baseRefName": "trunk"}
        why = "the base is now trunk, it was approved for stable"
        self.assertIn(self.line("1", why, "stable"), self.dry())

    def test_a_closed_one_is_told_without_a_fetch(self):
        self.small("1", ".github/a")
        self.states["1"] = {"state": "CLOSED"}
        self.git("update-ref", "-d", "refs/pull/1/head")
        self.assertIn(self.line("1", "it is closed"), self.dry())

    def test_a_waiting_draft_moves_no_local_ref(self):
        self.small("1", ".github/a")
        self.states["1"] = {"isDraft": True}
        self.put("docs/later", "x")
        tip = self.commit("trunk goes on")
        before = self.here("for-each-ref")
        self.assertNotIn(tip, before)
        said = self.dry()
        self.assertEqual(self.here("for-each-ref"), before)
        self.assertIn(self.line("1", "it is a draft"), said)


class Probes(Train):
    """The cases of the review 474. Each was red before 475."""

    def total(self):
        return sum(
            int(self.git("show", f"trunk:{name}"))
            for name in self.git("ls-tree", "--name-only", "trunk").splitlines()
            if name.startswith("part-")
        )

    def test_no_mix_that_nobody_tested_reaches_the_base(self):
        self.put("part-0", "1")
        self.start = self.commit("one")
        self.here("fetch", "-q", "origin")
        commit = self.three(
            f3={"part-1": "1", "Core/3.lean": "x"}, f1={"part-0": "0", "Core/1.lean": "x"}
        )
        self.runs = [self.run_of(commit)]
        self.at("pr merge", lambda: self.move("1", {"part-1": "0", "part-0": "0 "}), late=True)
        with contextlib.suppress(RuntimeError):
            self.look(4)
        self.assertLess(self.total(), 2)
        self.assertEqual((len(self.asked), self.tree("trunk", self.origin)), (1, self.tree(commit)))

    def test_a_commit_by_hand_at_the_last_second_stops_everything_until_the_lead_answers(self):
        commit = self.three()
        self.runs = [self.run_of(commit)]
        self.pull("5", {"docs/a": "x"})
        self.approve("5")
        self.at("pr merge", lambda: (self.put("Core/hand.lean", "x"), self.commit("by hand")))
        self.look(5)
        self.assertEqual(self.asked, ["900"])
        self.assertEqual(self.told().count("STOPPED: trunk at"), 1)
        self.assertEqual(list(m.load()), ["5"])
        self.look(3)
        self.assertEqual(self.asked, ["900"])
        with unittest.mock.patch.object(sys, "argv", ["x", "go-on"]):
            m.main()
        self.look(3)
        self.assertEqual(self.asked, ["900", "5"])
        self.assertEqual(self.told().count("STOPPED"), 1)

    def test_an_approval_that_goes_during_the_last_looks_stops_the_merge(self):
        commit = self.three()
        self.runs = [self.run_of(commit)]
        self.at(
            "pr merge",
            lambda: m.write(
                m.APPROVED, {key: value for key, value in m.granted().items() if key != "1"}
            ),
            late=True,
        )
        self.look(2)
        self.assertEqual(len(self.asked), 1, "one merge for all, so nobody can leave in between")
        for n in "78":
            self.pull(n, {f"docs/{n}": "x"})
            self.approve(n)
        self.look(2)
        green = {"7", "8", "901"}, set()
        real = m.look

        def look(*a):
            m.write(m.APPROVED, {"7": m.grant("trunk", self.heads["7"])})
            return real(*a)

        with unittest.mock.patch.object(m, "look", look):
            m.step(*green)
        self.assertEqual((self.merged, self.asked), (["3", "1", "2", "7"], ["900", "7"]))
        self.assertIn("ends, #8 is no longer approved", self.told())

    def test_a_program_that_ends_right_after_the_start_of_a_run_starts_no_second_one(self):
        for n in "12":
            self.pull(n, {f"Core/{n}.lean": "x"})
            self.approve(n)

        def dies():
            raise KeyboardInterrupt

        self.at("workflow run", dies, late=True)
        with self.assertRaises(KeyboardInterrupt):
            self.look(3)
        self.look(2)
        self.assertEqual(len(self.started), 1)
        self.runs = [self.run_of(self.started[0])]
        self.look(2)
        self.assertEqual((self.merged, len(self.started)), (["1", "2"], 1))

    def test_a_branch_with_the_name_of_a_train_that_is_not_ours_stays(self):
        for n in "12":
            self.pull(n, {f"Core/{n}.lean": "x"})
            self.approve(n)

        def taken():
            train = m.state().get("trains", {}).get("trunk") or m.state()["train"]
            self.taken = f"refs/heads/train/trunk-{train['commit'][:12]}"
            self.git("update-ref", self.taken, self.start)

        self.at("push", taken)
        green = set(), set()
        for _ in range(7):
            with contextlib.suppress(RuntimeError):
                m.step(*green)
            self.runs = [self.run_of(commit) for commit in self.started]
        self.assertEqual(self.git("rev-parse", self.taken), self.start)
        self.assertEqual(self.merged, ["1", "2"])
        self.assertIn("somebody else has the branch", self.told())

    def test_a_train_branch_that_somebody_moved_is_not_deleted(self):
        commit = self.three()
        ref = f"refs/heads/train/trunk-{commit[:12]}"
        newer = self.git("commit-tree", "-p", commit, "-m", "x", f"{commit}^{{tree}}")
        self.git("update-ref", ref, newer)
        self.runs = [self.run_of(commit, "in_progress", "")]
        self.move("1", {"docs/x": "x"})
        self.look(2)
        self.runs = [self.run_of(commit, "completed", "cancelled")]
        self.look(2)
        self.assertEqual(self.git("rev-parse", ref), newer)

    def test_a_branch_that_moves_while_it_is_tidied_up_is_not_deleted(self):
        self.branch("1", {"docs/a": "x"})
        commit = self.heads["1"]
        newer = self.git("commit-tree", "-p", commit, "-m", "x", f"{commit}^{{tree}}")
        self.approve("1")
        self.at("push", lambda: self.git("update-ref", "refs/heads/work-1", newer))
        self.look(3)
        self.assertEqual(self.git("rev-parse", "refs/heads/work-1"), newer)
        self.assertIn("MERGED. NOT CLEANED UP", self.told())

    def test_a_run_of_somebody_else_on_the_same_commit_is_never_cancelled(self):
        commit = self.three()
        self.runs = [self.run_of(commit, "queued", "", 81), self.run_of(commit, "in_progress", "")]
        self.move("1", {"docs/x": "x"})
        self.look(4)
        self.assertEqual(self.cancelled, ["1001"])

    def test_a_run_whose_number_is_unknown_is_never_cancelled(self):
        real = self.gh
        m.gh = lambda *a: "" if (answer := real(*a)) and a[0] == "workflow" else answer
        commit = self.three()
        self.runs = [self.run_of(commit, "queued", "", 81)]
        self.move("1", {"docs/x": "x"})
        self.look(4)
        self.assertEqual(self.cancelled, [])

    def test_a_member_that_is_blocked_after_the_start_does_not_hold_the_train(self):
        commit = self.three()
        self.states["1"] = {"mergeStateStatus": "BLOCKED"}
        self.pull("9", {"docs/9": "x"})
        self.approve("9")
        self.runs = [self.run_of(commit)]
        self.look(4)
        self.assertEqual(self.merged, ["3", "1", "2", "9"])

    def test_what_stands_still_is_told_once_with_its_reason(self):
        commit = self.three()
        self.runs = [self.run_of(commit, "queued", "")]
        self.look(2)
        self.later(98)
        self.look(2)
        self.assertEqual(self.told(), "")
        self.later(3)
        self.look(3)
        self.assertEqual(
            self.told().split("merge: ")[1:],
            ["train #3, #1, #2 did not move for 100 minutes: long-files is queued\n"],
        )
        self.runs = [self.run_of(commit, "in_progress", "")]
        self.look(2)
        self.later(101)
        self.look(2)
        self.assertEqual(self.told().count("long-files is in_progress"), 1)

    def test_one_that_is_not_ready_is_told_once_and_holds_nobody(self):
        for n in "123":
            self.pull(n, {f"docs/{n}": "x"})
            self.approve(n)
        self.states["2"] = {"mergeStateStatus": "BLOCKED"}
        self.look(4)
        self.assertEqual((self.merged, self.told().count("#2")), (["1", "3"], 0))
        self.later(28)
        self.look(2)
        self.assertEqual(self.told().count("#2"), 0)
        self.later(3)
        self.look(3)
        self.assertEqual(
            self.told().count(
                "#2 is approved and not ready for 30 minutes, GitHub calls it MERGEABLE, BLOCKED."
            ),
            1,
        )
        self.assertEqual(self.told().count("not ready"), 1)
        self.red("2", {"name": "slow", "conclusion": ""})
        m.note(waiting={})
        self.look(1)
        self.later(31)
        self.look(1)
        self.assertIn("without a result: slow.", self.told())
        del self.states["2"]
        self.look(2)
        self.assertEqual((m.state()["waiting"], self.merged[2:]), ({}, ["2"]))

    def test_an_approval_that_comes_while_another_one_ends_is_kept(self):
        self.pull("1", {"part-1": "0"})
        self.approve("1")
        self.pull("2", {"part-2": "0"})
        real, threads = m.write, []
        flock, ready = fcntl.flock, threading.Event()

        def lock(file, mode):
            if threads and threading.current_thread() is threads[0]:
                try:
                    return flock(file, mode | fcntl.LOCK_NB)
                except BlockingIOError:
                    ready.set()
            return flock(file, mode)

        def approve():
            try:
                m.approve("2", self.heads["2"], False, "mcp:reader")
            finally:
                # With a missing lock the approval finishes before the writer resumes.
                ready.set()

        def write(path, table):
            if path == m.APPROVED and not threads:
                threads.append(threading.Thread(target=approve))
                threads[0].start()
                self.assertTrue(ready.wait(PATIENCE), "the approval neither waited nor finished")
            real(path, table)

        with (
            unittest.mock.patch.object(fcntl, "flock", lock),
            unittest.mock.patch.object(m, "write", write),
        ):
            m.end("1", self.heads["1"], "red")
            threads[0].join()
        self.assertEqual(m.load(), {"2": self.heads["2"]})

    def test_the_end_of_an_old_commit_leaves_a_newer_approval(self):
        old = self.pull("1", {"part-1": "0"})
        self.move("1", {"part-1": "1"})
        self.approve("1")
        m.end("1", old, "red")
        self.assertEqual((m.load(), self.told()), ({"1": self.heads["1"]}, ""))

    def test_nobody_can_approve_during_a_merge(self):
        self.pull("1", {"part-1": "0"})
        self.approve("1")
        seen = []

        def locked():
            with m.APPROVED.with_suffix(".lock").open("a") as file:
                try:
                    fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError:
                    seen.append(1)

        self.at("pr merge", locked)
        self.look(2)
        self.assertEqual((self.merged, seen), (["1"], [1]))

    def test_a_red_group_is_taken_apart_in_later_rounds(self):
        for n in "12":
            self.pull(n, {f"part-{n}": "1"})
            self.approve(n)
        self.look(2)
        self.assertEqual((len(self.tests), self.merged), (1, []))


class Pulls(Train):
    """The pull request of a train."""

    def two(self):
        for n in "12":
            self.branch(n, {f"docs/{n}": "x"})
            self.approve(n)

    def test_the_members_are_tidied_up_and_no_word_is_said_about_the_train(self):
        self.two()
        self.look(4)
        self.assertEqual(
            (self.merged, self.asked, self.started, self.trains()), (["1", "2"], ["900"], [], [])
        )
        self.assertEqual(self.told().count("NEEDS LEAD"), 2)
        self.assertEqual(self.told().count("MERGED. Folder"), 2)

    def test_a_single_one_gets_no_train(self):
        self.branch("1", {"Core/1.lean": "x"})
        self.approve("1")
        self.look(2)
        self.assertEqual((self.started, self.trains(), self.texts), ([self.heads["1"]], [], {}))
        self.runs = [self.run_of(self.heads["1"])]
        self.look(1)
        self.assertEqual(self.asked, ["1"])

    def test_its_red_check_ends_it_and_each_goes_alone(self):
        self.states["900"] = {
            "statusCheckRollup": view()["statusCheckRollup"]
            + [
                self.failed(
                    7,
                    "##[group]Run b\nFAIL tests/a.py\n##[error]Process completed with exit code 1.",
                )
            ]
        }
        self.two()
        self.look(6)
        self.assertEqual(self.asked, ["1", "2"])
        self.assertEqual(self.closed, {"900": "This train was not merged: a check of it was red."})
        self.assertEqual(self.trains(), [])
        self.assertIn("train #1, #2: red: tests\n    tests: FAIL tests/a.py", self.told())

    def test_it_waits_for_its_checks_at_two_looks(self):
        self.states["900"] = {"statusCheckRollup": []}
        self.two()
        self.look(4)
        self.assertEqual(self.asked, [])
        del self.states["900"]
        green = set(), set()
        m.step(*green)
        self.assertEqual(self.asked, [])
        m.step(*green)
        self.assertEqual(self.asked, ["900"])

    def test_one_that_somebody_closed_or_changed_is_made_again(self):
        for change in ({"state": "CLOSED"}, {"headRefOid": "b" * 40}):
            with self.subTest(change=change):
                self.setUp()
                self.two()
                self.states["900"] = change
                self.look(6)
                self.assertEqual((self.asked, self.merged), (["901"], ["1", "2"]))
                self.assertIn(
                    "train #1, #2 ends, it is closed"
                    if "state" in change
                    else "ends, the head is now b",
                    self.told(),
                )

    def test_success_without_the_number_of_the_new_one_is_an_error(self):
        for said in (
            "",
            "https://github.com/other/name/pull/900\n",
            "https://github.com/owner/name/pull/1\n",
        ):
            with self.subTest(said=said):
                self.setUp()
                self.two()
                real = m.gh
                answer = lambda *a, real=real, said=said: (real(*a), said)[a[1] == "create"]
                with (
                    unittest.mock.patch.object(m, "gh", answer),
                    self.assertRaises(RuntimeError),
                ):
                    self.look(2)
                self.assertEqual(m.state()["trains"]["trunk"]["pull"], "")
                self.look(3)
                self.assertEqual((self.asked, self.merged), (["900"], ["1", "2"]))
                self.assertEqual(self.closed, {})

    def test_a_run_of_another_repository_is_never_noted_as_started(self):
        self.ready()
        real = m.gh
        said = "https://github.com/other/name/actions/runs/77\n"
        m.gh = lambda *a: (real(*a), said)[a[0] == "workflow"]
        self.look(2)
        self.assertEqual(len(self.started), 1)
        self.assertEqual(m.state()["trains"]["trunk"]["run"], 0)

    def test_a_program_that_ends_after_it_opened_one_finds_it_again(self):
        self.two()

        def dies():
            raise KeyboardInterrupt

        self.at("pr create", dies, late=True)
        with self.assertRaises(KeyboardInterrupt):
            self.look(2)
        self.look(3)
        self.assertEqual((list(self.texts), self.asked), (["900"], ["900"]))

    def test_nobody_is_told_about_the_checks_of_a_train(self):
        m.note(told=[])
        row = {
            "number": 900,
            "headRefName": "train/trunk-1",
            "headRefOid": "c" * 40,
            "statusCheckRollup": [self.failed(7, "")],
        }
        self.opened = [row]
        self.look(1)
        self.assertEqual(self.told(), "")
        self.opened = [row | {"isCrossRepository": True}]
        self.look(1)
        self.assertIn("PR 900 at", self.told())

    def test_a_member_that_github_does_not_call_merged_is_told(self):
        self.two()
        self.look(2)
        self.states["1"] = {"state": "OPEN"}
        self.look(2)
        self.assertEqual((self.merged, self.told().count("MERGED")), (["1", "2"], 1))
        clean = m.state()["clean"]
        self.assertEqual(list(clean), ["1"])
        self.later(6)
        self.look(1)
        self.assertIn(
            f"PR 1 at {self.heads['1']} is in trunk, but its pull request is still open",
            self.told(),
        )
        self.assertNotIn(f"PR 1 at {self.heads['1']}: MERGED", self.told())
        self.assertEqual(self.trains(), [])
        self.assertTrue(self.head("1"))

    def test_the_answer_of_github_about_the_base_may_come_late(self):
        self.two()
        self.look(2)
        real = m.tip_of
        late = [self.start] * 3
        with unittest.mock.patch.object(
            m, "tip_of", lambda base: late.pop() if late and self.asked else real(base)
        ):
            self.look(5)
        self.assertEqual((self.asked, m.load(), self.told().count("ends")), (["900"], {}, 0))
        self.assertFalse(late)

    def test_two_into_release_are_tested_and_merged_one_by_one(self):
        self.git("branch", "stable", self.start)
        self.here("fetch", "-q", "origin")
        self.put("docs/n", "x")
        self.git("commit", "-qm", "x", "--allow-empty")
        for n in "12":
            self.pull(n, {f"part-{n}": "1"})
            self.states[n] = {"baseRefName": "stable"}
            self.approve(n)
        self.runs = [
            {
                "databaseId": 1,
                "displayTitle": f"long-checks {suite} {self.heads[n]}",
                "status": "completed",
                "conclusion": "success",
            }
            for n in "12"
            for suite in m.LONG
        ]
        self.look(4)
        self.assertEqual((self.asked, self.texts), (["1"], {}))
        self.assertIn("PR 2 at " + self.heads["2"] + ": red together with its base", self.told())

    def test_one_behind_other_lean_files_is_joined_first(self):
        self.branch("1", {"Core/1.lean": "x"})
        self.put("Core/9.lean", "x")
        self.commit("moved")
        self.approve("1")
        self.look(3)
        self.assertTrue(self.joined.exists())
        self.assertEqual(m.load(), {"1": self.head("1")})
        self.look(2)
        self.assertEqual((self.started, self.merged), ([self.head("1")], []))
        self.branch("2", {"Core/2.lean": "x"}, folder=False)
        m.write(m.APPROVED, {})
        m.note(trains={})
        self.approve("2")
        self.look(2)
        self.assertEqual(m.load(), {})
        self.assertIn("no folder has the branch work-2 to join them", self.told())


if __name__ == "__main__":
    unittest.main()
