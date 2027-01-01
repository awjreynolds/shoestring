"""The rules of one merge: what is green, what ends an approval, and the test of the result."""

import json
import subprocess
import sys
import unittest
import unittest.mock

from merge_world import H, Harness, also, m, view


class Judge(unittest.TestCase):
    def test_green(self):
        self.assertEqual(m.judge(also("site", "SKIPPED"), H, "trunk"), "merge")

    def test_pending(self):
        self.assertEqual(m.judge(also("x", ""), H, "trunk"), "wait")

    def test_red(self):
        self.assertEqual(m.judge(also("x", "FAILURE"), H, "trunk"), "red: x")

    def test_cancelled(self):
        self.assertEqual(m.judge(also("x", "CANCELLED"), H, "trunk"), "red: x")

    def test_unknown_result(self):
        self.assertEqual(m.judge(also("x", "NEW"), H, "trunk"), "wait")

    def test_only_the_newest_run_of_a_check_counts(self):
        def ran(run, result, workflow="A"):
            return {
                "name": "tests",
                "workflowName": workflow,
                "conclusion": result,
                "detailsUrl": f"https://x/actions/runs/{run}/job/9",
            }

        base = view()["statusCheckRollup"]
        for rows, wanted in (
            ([ran(1, "FAILURE"), ran(2, "SUCCESS")], "merge"),
            ([ran(2, "SUCCESS"), ran(1, "FAILURE")], "merge"),
            ([ran(1, "SUCCESS"), ran(2, "FAILURE")], "red: tests"),
            ([ran(1, "SUCCESS"), ran(2, "")], "wait"),
            ([ran(1, "FAILURE"), ran(2, "SUCCESS", "B")], "red: tests"),
        ):
            self.assertEqual(m.judge(view(statusCheckRollup=base + rows), H, "trunk"), wanted)

    def test_no_checks_yet(self):
        self.assertEqual(m.judge(view(statusCheckRollup=[]), H, "trunk"), "wait")

    def test_needed_check_skipped(self):
        self.assertEqual(
            m.judge(
                view(statusCheckRollup=[{"name": n, "conclusion": "SKIPPED"} for n in m.ALWAYS]),
                H,
                "trunk",
            ),
            "wait",
        )

    def test_other_head(self):
        self.assertIn("head is now", m.judge(view(headRefOid="b" * 40), H, "trunk"))

    def test_closed(self):
        self.assertEqual(m.judge(view(state="MERGED"), H, "trunk"), "it is merged")

    def test_base(self):
        why = "the base is now {}, it was approved for {}"
        for now, base in (("x", "trunk"), ("stable", "trunk"), ("trunk", "stable"), ("x", "x")):
            said = m.judge(view(baseRefName=now), H, base)
            self.assertEqual(said, why.format(now, base))

    def test_conflict(self):
        self.assertIn("conflicts", m.judge(view(mergeable="CONFLICTING"), H, "trunk"))

    def test_blocked(self):
        self.assertEqual(m.judge(view(mergeStateStatus="BLOCKED"), H, "trunk"), "wait")

    def test_release_needs_the_suites_of_the_exact_commit(self):
        def run(status, conclusion, commit=H, suite="slow-a"):
            return {
                "displayTitle": f"long-checks {suite} {commit}",
                "status": status,
                "conclusion": conclusion,
            }

        good, red, late = (
            run("completed", "success"),
            run("completed", "failure"),
            run("queued", ""),
        )
        none = "no green run of slow-a on this commit"
        stop, late_stop, red_stop = (
            run(*a, suite="slow-b")
            for a in (("completed", "success"), ("queued", ""), ("completed", "failure"))
        )
        no_stop = "no green run of slow-b on this commit"
        cases = [
            ([good], no_stop),
            ([good, late_stop], "wait"),
            ([good, red_stop], no_stop),
            ([late, red_stop], no_stop),
            ([red, late_stop], none),
        ]
        calls = run("completed", "success", suite="slow-c")
        no_calls = "no green run of slow-c on this commit"
        for rows, wanted in (
            ([good, stop], no_calls),
            ([good, stop, run("queued", "", suite="slow-c")], "wait"),
            *((r + [calls], w) for r, w in cases),
            *(
                (rows + [stop, calls], wanted)
                for rows, wanted in (
                    ([good], "merge"),
                    ([red, good], "merge"),
                    ([red, late], "wait"),
                    ([late], "wait"),
                    ([red], none),
                    ([], none),
                    ([run("completed", "cancelled")], none),
                    ([run("completed", "success", "b" * 40)], none),
                )
            ),
        ):
            for base, result in (("stable", wanted), ("trunk", "merge")):

                def answer(*a, base=base, rows=rows):
                    if a[0] == "pr":
                        return json.dumps(view(baseRefName=base))
                    return json.dumps([row | {"databaseId": i} for i, row in enumerate(rows)])

                with unittest.mock.patch.object(m, "gh", answer):
                    self.assertEqual(m.look("1", H, base), result)
        with unittest.mock.patch.object(
            m, "gh", lambda *a: json.dumps(view(baseRefName="stable", state="MERGED"))
        ):
            self.assertEqual(m.look("1", H, "stable"), "it is merged")


class Repositories(Harness):
    def test_two_looks_before_a_merge(self):
        self.pull("5", {"part-1": "1"})
        self.approve("5")
        green = set()
        m.step(green, set())
        self.assertEqual(self.merged, [])
        m.step(green, set())
        self.assertEqual(self.merged, ["5"])
        self.assertEqual(m.load(), {})
        self.assertIn("MERGED", m.LOG.read_text())

    def test_green_alone_and_red_together_are_not_both_merged(self):
        self.pull("1", {"part-1": "1"})
        self.pull("2", {"part-2": "1"})
        self.approve("1")
        self.approve("2")
        self.look()
        self.assertEqual(self.merged, ["1"])
        self.assertEqual(m.load(), {})
        self.assertIn(
            "PR 2 at "
            + self.heads["2"]
            + ": red together with its base. Merged in between: #1. FAIL total 2",
            m.LOG.read_text(),
        )
        self.assertEqual(
            len(
                subprocess.check_output(
                    ["git", "worktree", "list"], cwd=m.CHECKOUT, text=True
                ).splitlines()
            ),
            1,
        )

    def test_green_together_are_both_merged_after_one_test(self):
        self.pull("1", {"part-1": "1"})
        self.pull("2", {"part-2": "0"})
        self.approve("1")
        self.approve("2")
        self.look(3)
        self.assertEqual(self.merged, ["1", "2"])
        self.assertEqual(len(self.tests), 1)

    def test_four_ready_ones_need_one_test_and_keep_the_order_of_approval(self):
        for n in "3142":
            self.pull(n, {"part-" + n: "0"})
            self.approve(n)
        self.look(3)
        self.assertEqual(self.merged, list("3142"))
        self.assertEqual(len(self.tests), 1)
        self.assertEqual(m.load(), {})

    def test_a_red_group_names_the_one_at_fault_and_merges_the_others(self):
        self.pull("1", {"part-1": "0"})
        self.pull("2", {"part-2": "2"})
        self.pull("3", {"part-3": "0"})
        for n in "123":
            self.approve(n)
        self.look(6)
        self.assertEqual(self.merged, ["1", "3"])
        self.assertIn(f"PR 2 at {self.heads['2']}: red together", m.LOG.read_text())
        self.assertEqual(m.load(), {})

    def test_a_conflict_inside_the_group_waits_and_keeps_its_approval(self):
        self.pull("1", {"part-0": "1"})
        self.pull("2", {"part-0": "0 "})
        self.pull("3", {"part-3": "0"})
        for n in "123":
            self.approve(n)
        self.look(3)
        self.assertEqual(self.merged, ["1", "3"])
        self.assertEqual(m.load(), {"2": self.heads["2"]})
        self.assertNotIn("PR 2", m.LOG.read_text())
        self.look(2)
        self.assertEqual(m.load(), {})
        self.assertIn(f"PR 2 at {self.heads['2']}: it conflicts with its base", m.LOG.read_text())

    def test_a_change_of_the_checks_goes_alone(self):
        self.pull("1", {"part-1": "0"})
        self.pull("2", {".github/x": "x"})
        self.pull("3", {"part-3": "0"})
        for n in "123":
            self.approve(n, "--read-checks")
        green, tested = set(), set()
        m.step(green, tested)
        m.step(green, tested)
        m.step(green, tested)
        self.assertEqual(self.merged[:2], ["1", "3"])
        m.step(green, tested)
        self.assertEqual(self.merged, ["1", "3", "2"])
        self.pull("4", {".github/y": "x"})
        self.pull("5", {"part-5": "0"})
        self.approve("4", "--read-checks")
        self.approve("5")
        m.step(green, tested)
        m.step(green, tested)
        self.assertEqual(self.merged[3:], ["4"])

    def during_the_test(self, change):
        real = m.fault
        m.fault = lambda *a: (real(*a), change())[0]

    def test_a_head_state_or_check_that_changes_during_the_test_stops_the_whole_group(self):
        for change in (
            {"headRefOid": "b" * 40},
            {"state": "CLOSED"},
            {"mergeStateStatus": "BLOCKED"},
        ):
            with self.subTest(change=change):
                self.states = {}
                self.pull("1", {"part-1": "0"})
                self.pull("2", {"part-2": "0"})
                self.approve("1")
                self.approve("2")
                self.during_the_test(lambda change=change: self.states.update({"2": change}))
                self.look(2)
                self.assertEqual(self.merged, [])

    def test_a_base_that_moves_during_the_test_stops_the_group_before_a_merge(self):
        self.pull("1", {"part-1": "0"})
        self.pull("2", {"part-2": "0"})
        self.approve("1")
        self.approve("2")
        self.during_the_test(lambda: (self.put("part-6", "0"), self.commit("moved")))
        self.look(2)
        self.assertEqual(self.merged, [])
        self.look(1)
        self.assertIn(
            "trunk changed. What is still approved waits for a new test", m.LOG.read_text()
        )
        self.assertEqual(len(m.load()), 2)

    def test_a_pull_request_in_a_stack_is_named_at_once_and_does_not_stop_the_others(self):
        self.pull("1", {"part-1": "0"})
        self.pull("2", {"part-2": "0"})
        self.approve("1")
        self.states["2"] = {"mergeStateStatus": "BLOCKED"}
        self.approve("2")
        real = m.gh

        def gh(*a):
            if a[1:3] == ("merge", "1"):
                raise RuntimeError(
                    "GraphQL: This pull request is part of a stack and must be merged "
                    "using the asynchronous merge REST API"
                )
            return real(*a)

        m.gh = gh
        self.look(3)
        self.states.clear()
        self.look()
        self.assertEqual(self.merged, ["2"])
        self.assertEqual(m.load(), {})
        self.assertIn(
            "PR 1 at " + self.heads["1"] + ": GitHub put it in a stack", m.LOG.read_text()
        )

    def test_an_answer_about_something_else_is_no_approval_and_no_merge(self):
        self.pull("1", {"part-1": "0"})
        for url in (
            "https://github.com/owner/name/pull/2",
            "https://github.com/owner/name/pull/11",
            "https://github.com/other/name/pull/1",
            "",
        ):
            with self.subTest(url=url):
                self.states = {"1": {"url": url}}
                with self.assertRaisesRegex(RuntimeError, "asked for pr 1 of owner/name"):
                    self.approve("1")
                self.assertEqual(m.load(), {})
                self.states = {}
                self.approve("1")
                self.states = {"1": {"url": url}}
                with self.assertRaisesRegex(RuntimeError, "asked for pr 1 of owner/name"):
                    self.look(3)
                self.assertEqual((self.merged, list(m.load())), ([], ["1"]))
                m.write(m.APPROVED, {})

    def test_a_write_that_breaks_off_leaves_the_old_state(self):
        full = OSError("no space left")
        for path in (m.APPROVED, m.STATE):
            with self.subTest(path=path.name):
                m.write(path, {"1": "old"})
                with (
                    unittest.mock.patch.object(m.safe_write.os, "fsync", side_effect=full),
                    self.assertRaises(OSError),
                ):
                    m.write(path, {"1": "new"})
                self.assertEqual(json.loads(path.read_text()), {"1": "old"})
                m.write(path, {"1": "new"})
                self.assertEqual(json.loads(path.read_text()), {"1": "new"})

    def test_another_refusal_keeps_the_approval_and_is_an_error(self):
        self.pull("1", {"part-1": "0"})
        self.approve("1")
        real = m.gh

        def gh(*a):
            if a[1] == "merge":
                raise RuntimeError("no network")
            return real(*a)

        m.gh = gh
        with self.assertRaisesRegex(RuntimeError, "no network"):
            self.look()
        self.assertEqual(list(m.load()), ["1"])

    def test_errors_are_reported_early_and_end_the_program_late(self):
        m.LOCK.parent.mkdir(parents=True, exist_ok=True)
        with (
            unittest.mock.patch.object(sys, "argv", ["x", "run"]),
            unittest.mock.patch.object(m, "step", side_effect=RuntimeError("no network")),
            unittest.mock.patch.object(m.time, "sleep"),
            self.assertRaises(RuntimeError),
        ):
            m.main()
        self.assertEqual(
            [line.split("merge: ")[1] for line in m.LOG.read_text().splitlines()],
            ["3 errors in a row: no network", "stopped after 10 errors: no network"],
        )

    def test_a_base_that_moves_again_is_tested_again(self):
        self.pull("1", {"part-1": "0"})
        self.put("part-3", "0")
        self.commit("moved")
        self.approve("1")
        green, tested = set(), set()
        self.states = {"1": {}}
        self.during_the_test(lambda: self.states.update({"1": {"mergeStateStatus": "BLOCKED"}}))
        m.step(green, tested)
        m.step(green, tested)
        self.assertEqual(len(tested), 1)
        self.states = {}
        self.put("part-4", "2")
        self.commit("moved again")
        m.step(green, tested)
        m.step(green, tested)
        self.assertEqual(self.merged, [])
        self.assertIn("red together with its base", m.LOG.read_text())

    def test_a_head_that_holds_the_base_needs_no_second_test(self):
        self.put("part-3", "0")
        tip = self.commit("moved")
        self.pull("1", {"part-1": "1"}, tip)
        self.approve("1")
        self.look(2)
        self.assertEqual((self.merged, self.tests), (["1"], []))

    def test_a_conflict_and_a_missing_program_end_the_approval(self):
        self.pull("1", {"part-0": "1"})
        self.put("part-0", "2")
        self.commit("moved")
        self.approve("1")
        self.look(3)
        self.assertIn("it conflicts with its base", m.LOG.read_text())
        self.assertEqual(self.merged, [])
        self.git("rm", "-q", "scripts/checks.py")
        start = self.commit("no program")
        self.pull("2", {"part-9": "0"}, start)
        self.put("part-7", "0")
        self.commit("moved")
        self.approve("2")
        self.look(3)
        self.assertIn("red together with its base", m.LOG.read_text().splitlines()[-1])
        self.assertEqual(self.merged, [])

    def test_a_check_that_exits_zero_without_its_green_line_is_not_green(self):
        self.pull("1", {"part-1": "0"})
        self.put("scripts/checks.py", "print('fine')")
        self.commit("moved")
        self.approve("1")
        self.look(3)
        self.assertEqual(self.merged, [])
        self.assertIn("exit 0", m.LOG.read_text())

    def test_each_file_of_the_checks_needs_the_extra_word(self):
        names = [
            ".github/workflows/links.yml",
            ".github/CODEOWNERS",
            "scripts/checks.py",
            "scripts/pins.py",
            "scripts/tests.py",
            "docs/pins/runs.json",
            "docs/pins/passes/R1.json",
            "releases.json",
        ]
        for number, name in enumerate(names, 10):
            with self.subTest(name=name):
                self.pull(str(number), {name: "x", "part-1": "0"})
                said = self.approve(str(number))
                self.assertIn(name, said)
                self.assertNotIn("part-1", said)
                self.assertIn("--read-checks", said)
                self.assertEqual(m.load(), {})
                self.assertIn(name, self.approve(str(number), "--read-checks"))
                self.assertEqual(m.load(), {str(number): self.heads[str(number)]})
                m.write(m.APPROVED, {})

    def test_a_removed_or_renamed_check_needs_the_extra_word(self):
        self.git("checkout", "-q", "--detach", self.start)
        self.git("mv", "scripts/checks.py", "scripts/other.py")
        self.heads["1"] = self.commit("rename")
        self.git("update-ref", "refs/pull/1/head", "HEAD")
        self.git("checkout", "-q", "trunk")
        self.assertIn("scripts/checks.py", self.approve("1"))
        self.assertEqual(m.load(), {})

    def test_other_files_and_words(self):
        self.pull("1", {"scripts/other.py": "x", "docs/github/a": "x"})
        self.assertEqual(self.approve("1"), "")
        self.assertEqual(m.load(), {"1": self.heads["1"]})
        m.write(m.APPROVED, {})
        self.assertIn("usage", self.approve("1", "--read"))
        self.assertEqual(m.load(), {})

    def test_changes_of_the_base_are_not_changes_of_the_pull_request(self):
        self.pull("1", {"part-1": "0"})
        self.put(".github/x", "x")
        self.commit("moved")
        self.assertEqual(self.approve("1"), "")


if __name__ == "__main__":
    unittest.main()
