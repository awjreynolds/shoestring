"""What follows a merge: joins into other branches, reasons of red checks, and the tidying."""

import contextlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
import unittest.mock
from pathlib import Path
from types import MappingProxyType

from git_for_tests import CLONE, INIT
from merge_world import HERE, OWN, SETTINGS, Train, m


class Joins(Train):
    def two(self, one=None, two=None, **script):
        """Merge pull request 1 while 2 waits, then look again."""
        self.script(**script)
        self.branch("1", one or {"site/reviewed.json": "one\n"})
        self.place = self.branch("2", two or {"site/reviewed.json": "two\n"})
        self.old = self.head("2")
        self.approve("1")
        self.approve("2")
        self.states["2"] = {"mergeStateStatus": "UNSTABLE"}
        self.look(2)
        self.assertEqual(self.merged, ["1"])
        m.step(set(), set())

    def test_one_without_a_conflict_keeps_its_head_and_its_checks(self):
        self.two({"part-1": "0"}, {"part-2": "0"})
        self.assertEqual((self.joined.exists(), m.load()), (False, {"2": self.old}))
        self.states = {}
        self.look(3)
        self.assertEqual((self.joined.exists(), self.merged), (False, ["1", "2"]))

    def test_a_clean_join_moves_the_approval_and_is_merged(self):
        self.two()
        new = self.head("2")
        self.assertNotEqual(new, self.old)
        self.assertEqual(m.load(), {"2": new})
        self.assertNotIn("PR 2", self.told())
        self.states = {}
        self.look(2)
        self.assertEqual(self.merged, ["1", "2"])

    def test_a_conflict_in_a_digest_file_is_joined(self):
        self.two({"site/reviewed.json": "one\n"}, {"site/reviewed.json": "two\n"})
        self.assertEqual(m.load(), {"2": self.head("2")})
        self.assertNotEqual(self.old, self.head("2"))

    def test_a_join_that_changed_a_source_file_ends_the_approval(self):
        self.two(more="echo more >> source")
        self.assertEqual(m.load(), {})
        self.assertIn(
            f"PR 2 at {self.old}: joined with trunk as {self.head('2')}, "
            "read it: it differs from a plain merge in source",
            self.told(),
        )

    def test_a_join_with_one_more_commit_ends_the_approval(self):
        self.two(
            before="echo y > extra; git add -A; "
            "git -c user.name=t -c user.email=t@l commit -qm extra"
        )
        self.assertEqual(m.load(), {})
        self.assertIn("not one merge of trunk into the approved commit", self.told())

    def test_a_join_of_something_else_ends_the_approval(self):
        self.two(
            before="git update-ref refs/remotes/origin/trunk "
            "$(git -c user.name=t -c user.email=t@l commit-tree "
            "-p origin/trunk -m x origin/trunk^{tree})",
            end="git update-ref refs/remotes/origin/trunk origin/trunk~1",
        )
        self.assertEqual(m.load(), {})
        self.assertIn("not one merge of trunk", self.told())

    def test_a_refused_join_ends_the_approval_and_names_an_unpushed_commit(self):
        self.two(before="echo 'refused: uncommitted files'; exit 1")
        self.assertEqual(m.load(), {})
        self.assertIn(
            f"PR 2 at {self.old}: not joined with trunk: refused: uncommitted", self.told()
        )
        self.assertEqual(self.head("2"), self.old)

    def test_a_join_that_stops_before_the_push_is_named(self):
        self.two(end="echo FAIL lint; exit 1")
        self.assertIn(
            f"{self.here('rev-parse', 'HEAD', where=self.place)} is only in its folder: ",
            self.told(),
        )
        self.assertIn("FAIL lint", self.told())

    def test_a_conflicting_one_is_joined_or_ended_without_a_folder(self):
        self.branch("1", {"source": "a\n2\n"})
        self.branch("2", {"source": "b\n2\n"}, folder=False)
        self.approve("1")
        self.look(2)
        self.approve("2")
        self.states["2"] = {"mergeable": "CONFLICTING"}
        self.look(3)
        self.assertEqual(m.load(), {})
        self.assertIn("no folder has the branch work-2", self.told())
        self.assertFalse(self.joined.exists())

    def test_a_folder_at_another_commit_is_not_joined(self):
        self.script()
        self.branch("1", {"site/reviewed.json": "one\n"})
        place = self.branch("2", {"site/reviewed.json": "two\n"})
        self.states["2"] = {"mergeStateStatus": "UNSTABLE"}
        self.here(
            "-c",
            "user.name=t",
            "-c",
            "user.email=t@l",
            "commit",
            "-q",
            "--allow-empty",
            "-m",
            "x",
            where=place,
        )
        self.approve("1")
        self.approve("2")
        self.look(3)
        self.assertFalse(self.joined.exists())
        self.assertIn("is not at the approved commit", self.told())

    def test_a_late_answer_about_the_new_head_is_awaited(self):
        self.two()
        new = m.load()["2"]
        self.assertEqual(m.state()["moved"], {})
        m.note(moved={"2": self.old})
        self.states["2"] = {"headRefOid": self.old}
        m.step(set(), set())
        self.assertEqual(m.load(), {"2": new})
        self.states["2"] = {}
        m.step(set(), set())
        self.states["2"] = {"headRefOid": self.old}
        m.step(set(), set())
        self.assertEqual(m.load(), {})

    def test_release_is_never_joined(self):
        self.git("branch", "stable", self.start)
        self.here("fetch", "-q", "origin")
        self.branch("1", {"part-1": "0"})
        self.branch("2", {"part-2": "0"})
        self.states = {n: {"baseRefName": "stable", "mergeStateStatus": "UNSTABLE"} for n in "12"}
        self.approve("1")
        self.approve("2")
        m.note(**m.landed([("1", self.heads["1"])], "stable"))
        m.note(join=["2"])
        self.put("part-3", "0")
        self.commit("moved")
        self.look(2)
        self.assertFalse(self.joined.exists())
        self.assertEqual(list(m.load()), ["2"])
        self.states["2"]["mergeable"] = "CONFLICTING"
        self.look(2)
        self.assertFalse(self.joined.exists())
        self.assertIn("conflicts with its base", self.told())

    def test_a_merge_into_release_joins_nothing(self):
        self.branch("1", {"part-1": "0"})
        self.branch("2", {"part-3": "1"})
        self.approve("2")
        self.states["2"] = {"mergeStateStatus": "UNSTABLE"}
        self.put("part-3", "0")
        self.commit("moved")
        self.here("fetch", "-q", "origin")
        m.note(**m.landed([("1", self.heads["1"])], "stable"))
        self.look(2)
        self.assertFalse(self.joined.exists())


class Reds(Train):
    FAIL = (
        "2026-12-30T15:57:46.07Z ##[group]Run a\nFAIL old\n##[group]Run b\nFAIL tests/a.py\n  x\n"
        "FAIL tests/b.py\ncompiler: command not found\n"
        "##[error]Process completed with exit code 1.\n##[group]Run c\nFAIL later\n"
    )
    LIMIT = MappingProxyType(
        {
            "conclusion": "cancelled",
            "note": "The job has exceeded the maximum execution time of 10m0s",
        }
    )

    def setUp(self):
        super().setUp()
        m.note(told=[])
        self.pull("1", {"part-1": "0"})

    def open(self, row):
        self.opened = [
            {
                "number": 1,
                "headRefOid": self.heads["1"],
                "statusCheckRollup": [
                    row,
                    {
                        "name": "Summary",
                        "conclusion": "FAILURE",
                        "completedAt": "s",
                        "detailsUrl": row["detailsUrl"],
                    },
                ],
            }
        ]

    def test_missing_diagnostics_of_an_unapproved_pull_do_not_stop_merges(self):
        self.approve("1")
        self.open(self.failed(7))
        self.opened[0].update(number=23, headRefOid="b" * 40)
        with (
            unittest.mock.patch.object(m, "api", side_effect=RuntimeError("HTTP 404")) as api,
            unittest.mock.patch.object(m.rounds, "begin"),
            unittest.mock.patch.object(m.rounds, "rest", side_effect=[None] * 11 + [StopIteration]),
            unittest.mock.patch.object(m, "ROUND", self.top / "round"),
            self.assertRaises(StopIteration),
        ):
            m.run()
        api.assert_called_once_with("actions/runs/7")
        self.assertEqual(self.asked, ["1"])
        self.assertEqual(self.told().count("PR 23 at"), 1)
        self.assertEqual(self.told().count("HTTP 404"), 1)
        self.assertNotIn("errors in a row", self.told())

    def test_an_unreadable_required_run_is_not_a_pass(self):
        commit = self.ready()
        self.runs = [self.run_of(commit, conclusion="failure", number=7)]
        with (
            unittest.mock.patch.object(m, "api", side_effect=RuntimeError("HTTP 404")),
            self.assertRaisesRegex(RuntimeError, "HTTP 404"),
        ):
            self.look(2)
        self.assertEqual((self.asked, m.load()), ([], {"1": commit}))

    def test_the_reason_of_an_approved_one_is_told_once(self):
        self.approve("1")
        row = self.failed(7, self.FAIL)
        self.red("1", row)
        self.open(row)
        self.look(4)
        self.assertEqual(self.merged, [])
        self.assertEqual(m.load(), {})
        self.assertEqual(
            self.told().split("merge: ")[1:],
            [
                (
                    f"PR 1 at {self.heads['1']}: red: tests\n    tests: FAIL tests/a.py\n"
                    "    tests: Run b\n    tests: FAIL tests/b.py: needs a build that this job lacks\n"
                )
            ],
        )

    def test_the_reason_of_another_one_is_told_once_and_again_for_a_new_run(self):
        self.open(self.failed(7, self.FAIL))
        self.look(3)
        self.assertEqual(self.told().count("NEEDS LEAD"), 1)
        self.assertIn("not approved: red\n    tests: FAIL tests/a.py", self.told())
        self.open(self.failed(7, self.FAIL, attempt=2))
        self.look(3)
        self.assertEqual(self.told().count("NEEDS LEAD"), 2)

    def test_what_was_red_before_the_first_look_is_not_news(self):
        m.STATE.unlink()
        self.open(self.failed(7, self.FAIL))
        self.look(3)
        self.assertEqual(self.told(), "")

    def test_a_job_at_the_limit_runs_once_more(self):
        self.approve("1")
        self.red("1", self.failed(7, status="in_progress", **self.LIMIT))
        self.look(2)
        self.assertEqual((self.again, list(m.load())), ([], ["1"]))
        self.red("1", self.failed(7, **self.LIMIT))
        self.look(1)
        self.assertEqual(self.again, [("7", "--failed")])
        self.assertEqual(self.told(), "")
        self.red("1", self.failed(7, attempt=2, **self.LIMIT))
        self.look(3)
        self.assertEqual(len(self.again), 1)
        self.assertIn("tests: stopped at its time limit", self.told())
        self.assertEqual(m.load(), {})

    REFUSED = (
        (
            "curl: (22) The requested URL returned error: 403\n"
            "elan: command failed: curl -sSfL https://github.com/x.tar.gz"
        ),
        (
            "info: caused by: error during download\n"
            "info: caused by: [33] Requested range was not delivered by the server"
        ),
        "fatal: unable to access 'https://github.com/x/': Could not resolve host: github.com",
    )

    def step_log(self, text):
        return f"##[group]Run b\n{text}\n##[error]Process completed with exit code 1."

    def test_a_refused_download_runs_once_more(self):
        for run, text in enumerate(self.REFUSED, 7):
            self.again.clear()
            self.approve("1")
            log = self.step_log(text)
            self.red("1", self.failed(run, log, status="in_progress"))
            self.look(2)
            self.assertEqual((self.again, list(m.load())), ([], ["1"]))
            self.red("1", self.failed(run, log))
            self.look(1)
            self.assertEqual((self.again, self.told()), ([(str(run), "--failed")], ""))
        self.red("1", self.failed(run, log, attempt=2))
        self.look(3)
        self.assertEqual(len(self.again), 1)
        self.assertIn("Could not resolve host", self.told())
        self.assertEqual(m.load(), {})

    def test_a_failed_test_beside_a_refused_download_is_not_repeated(self):
        self.approve("1")
        self.red("1", self.failed(7, self.step_log(self.REFUSED[0] + "\nFAIL tests/a.py")))
        self.look(2)
        self.assertEqual((self.again, m.load()), ([], {}))
        self.assertIn("tests: FAIL tests/a.py", self.told())

    def test_a_failed_job_beside_a_refused_one_is_not_repeated(self):
        self.approve("1")
        row = self.failed(7, self.step_log(self.REFUSED[0]))
        page = "actions/runs/7/jobs?per_page=100"
        self.answers[page] = json.dumps(
            {
                "jobs": [
                    *json.loads(self.answers[page])["jobs"],
                    {"id": 71, "name": "lint", "conclusion": "failure"},
                ]
            }
        )
        self.answers["actions/jobs/71/logs"] = self.step_log("FAIL tests/a.py")
        self.red("1", row)
        self.look(2)
        self.assertEqual((self.again, m.load()), ([], {}))
        self.assertIn("lint: FAIL tests/a.py", self.told())

    def test_a_missing_page_is_not_a_refused_download(self):
        self.approve("1")
        self.red(
            "1", self.failed(7, self.step_log("curl: (22) The requested URL returned error: 404"))
        )
        self.look(2)
        self.assertEqual((self.again, m.load()), ([], {}))

    def test_a_cancelled_job_is_not_a_limit(self):
        self.open(
            self.failed(
                7,
                conclusion="cancelled",
                note="Canceling since a higher priority waiting request exists",
            )
        )
        self.look(3)
        self.assertEqual((self.again, self.told()), ([], ""))
        m.note(told=[])
        self.approve("1")
        self.red("1", self.failed(7, conclusion="cancelled"))
        self.look(2)
        self.assertIn("cancelled before its end", self.told())

    def test_a_late_answer_after_a_repeat_is_awaited(self):
        self.approve("1")
        self.red("1", self.failed(7, **self.LIMIT))
        self.answers["actions/runs/7"] = json.dumps(
            {"status": "completed", "conclusion": "success", "run_attempt": 2}
        )
        self.look(2)
        self.assertEqual((list(m.load()), self.told(), self.again), (["1"], "", []))

    def test_size_before_the_tail(self):
        log = """##[group]Run pipx install uv
uv run scripts/check-code-rules.py
shell: bash
##[endgroup]
OK
.github/workflows/ci.yml: 61,461 bytes, 61,325 at the merge base.
docs/a.json: reviewed change no longer needed
docs/b.json: reviewed change no longer needed
docs/c.json: reviewed change no longer needed
3 long names in 2 files, none new
0 long lines in 0 files, none new
5 open notes in 4 files, none new
##[error]Process completed with exit code 1."""
        self.open(self.failed(7, log))
        self.look(1)
        out = self.told()
        self.assertIn("ci.yml: 61,461 bytes, 61,325", out)
        self.assertIn("uv run scripts/check-code-rules.py", out)

    def test_plain_error_before_the_tail(self):
        log = "error: input missing\ncleanup\nfinished"
        self.assertEqual(m.red_runs.from_log(log), ["error: input missing"])

    def test_unknown_tail(self):
        log = self.step_log("one\ntwo\nthree")
        self.open(self.failed(7, log))
        self.look(1)
        out = self.told()
        self.assertIn("no reason", out)
        self.assertIn("two", out)
        self.assertIn("three", out)

    def test_at_most_six_lines(self):
        log = (
            "##[group]Run b\n"
            + "".join(f"FAIL tests/{n}.py {'x' * 400}\n" for n in range(20))
            + "##[error]Process completed with exit code 1."
        )
        self.open(self.failed(7, log))
        self.look(1)
        lines = self.told().splitlines()
        self.assertEqual((len(lines), lines[-1]), (6, "    and 17 more"))
        self.assertLessEqual(max(map(len, lines[1:])), 200)

    def test_a_repeated_line_is_told_once_for_each_job(self):
        first, second = "FAIL: test_a (x.X.test_a)", "FAIL: test_b (x.X.test_b)"
        log = self.step_log("\n".join([first] * 4 + [second, first]))
        jobs = [{"id": n, "name": f"part {n}", "conclusion": "failure"} for n in (1, 2)]
        self.assertEqual(
            m.red_runs.job_reasons(jobs, lambda path: log),
            [
                f"part 1: {first}",
                "part 1: Run b",
                f"part 1: {second}",
                f"part 2: {first}",
                "and 2 more",
            ],
        )

    def test_a_repeated_line_of_an_approved_one_is_told_once(self):
        self.approve("1")
        self.red("1", self.failed(7, self.step_log("FAIL tests/a.py\n" * 4 + "FAIL tests/b.py")))
        self.look(2)
        self.assertEqual(self.told().count("tests: FAIL tests/a.py"), 1)
        self.assertIn("tests: FAIL tests/b.py", self.told())

    def test_two_steps_that_print_the_limit_are_not_repeated(self):
        step = (
            "##[group]Run \n##[endgroup]\nstopped at its time limit\n== exit 1\n"
            "##[error]Process completed with exit code 1.\n"
        )
        self.approve("1")
        self.red("1", self.failed(7, step * 2))
        self.look(2)
        self.assertEqual((self.again, m.load()), ([], {}))
        self.assertEqual(self.told().count("tests: stopped at its time limit"), 1)

    def test_job_error_first(self):
        errors = [
            "error: error loading library, libLake_shared.so: cannot open shared object file",
            "example: error: tests failed in Shop/Tests.lean (Lean exit 1)",
        ]
        log = "\n".join(
            [
                "##[group]Run examples",
                *errors,
                "Shop.price: the first compared with the second: no.",
                "Not compared: the comparison is not built.",
                "##[error]Process completed with exit code 1.",
            ]
        )
        self.assertEqual(m.red_runs.from_log(log), [errors[0], "Run examples", errors[1]])

    def test_other_logs(self):
        end = "##[error]Process completed with exit code 1."
        for log, wanted in (
            (
                f"##[group]Run b\nFAIL: test_a (x)\nFAILED (failures=1)\n{end}",
                ["FAIL: test_a (x)", "Run b"],
            ),
            (
                f"##[group]Run b\nTrace\n  c\nOSError: no\n{end}",
                ["its log names no reason", "Run b", "c", "OSError: no"],
            ),
            (
                "##[group]Run b\n"
                "error: object file '/x/.lake/build/lib/A.olean' of module A does not exist\n"
                + end,
                ["needs a build that this job lacks", "Run b"],
            ),
            ("", ["its log names no reason"]),
        ):
            self.assertEqual(m.red_runs.from_log(log), wanted)


class Clean(Train):
    def merge(self, change=lambda place: None, **files):
        place = self.branch("1", files or {"part-1": "0"})
        self.approve("1")
        change(place)
        self.look(2)
        self.assertEqual(self.merged, ["1"])
        self.assertEqual(self.told().count("PR 1"), 1)
        return place

    def local(self):
        return self.here("branch", "--list", "work-1")

    def remote(self):
        return self.git("branch", "--list", "work-1")

    def stays(self, place, why):
        self.assertTrue(place.exists())
        self.assertTrue(self.local() and self.remote())
        self.assertEqual(self.settled, [])
        self.assertIn(f"MERGED. NOT CLEANED UP: {place} stays, {why}", self.told())

    def stacked(self, **row):
        """An approved pull request on top of another one, as GitHub lists the lower one."""
        lower = self.branch("2", {"part-2": "0"})
        self.branch("1", {"part-1": "0"}, self.heads["2"])
        row = {"number": 2, "headRefName": "work-2", "baseRefName": "trunk"} | row
        self.opened = [{"headRefOid": self.heads["2"], "state": "MERGED"} | row]
        self.approve("1")
        return lower

    def test_a_merged_request_inside_an_approved_one_is_cleaned_up_too(self):
        lower = self.stacked()
        self.look(4)
        self.assertEqual((self.merged, sorted(self.settled)), (["1"], ["1", "2"]))
        self.assertFalse(lower.exists())
        self.assertIn(f"PR 2 at {self.heads['2']}: MERGED. {m.tidy.CLEAN}", self.told())
        self.assertEqual((self.told().count("PR 2"), m.state()["clean"]), (1, {}))

    def test_only_what_the_merge_holds_is_cleaned_up_with_it(self):
        cases = {
            "a commit that is not in it": {"headRefOid": "b" * 40},
            "a fork": {"isCrossRepository": True},
            "closed by hand": {"state": "CLOSED"},
            "no folder here": {"headRefName": "elsewhere"},
        }
        for words, row in cases.items():
            with self.subTest(words):
                self.setUp()
                lower = self.stacked(**row)
                self.look(4)
                self.assertEqual((self.merged, self.settled), (["1"], ["1"]))
                self.assertTrue(lower.exists())
                self.assertNotIn("PR 2", self.told())

    def test_a_carried_folder_with_a_draft_stays(self):
        lower = self.stacked()
        (lower / "draft").write_text("only copy")
        self.look(4)
        self.assertTrue(lower.exists())
        self.assertIn(f"NOT CLEANED UP: {lower} stays, uncommitted files", self.told())

    def test_what_an_earlier_merge_carried_is_not_told_again(self):
        lower = self.stacked()
        self.git("merge", "-q", "--ff-only", self.heads["2"])
        self.look(4)
        self.assertEqual((self.merged, self.settled), (["1"], ["1"]))
        self.assertTrue(lower.exists())
        self.assertNotIn("PR 2", self.told())

    def test_a_branch_in_two_folders_keeps_both(self):
        def twice(place):
            self.here("worktree", "add", "-q", "--force", str(self.top / "twice"), "work-1")

        place = self.merge(twice)
        self.assertTrue(place.exists() and (self.top / "twice").exists())
        self.assertEqual(self.settled, [])
        self.assertIn("NOT CLEANED UP: work-1 is checked out in two folders", self.told())

    def test_a_file_whose_changes_git_hides_stays(self):
        def hide(place):
            self.here("update-index", "--skip-worktree", "source", where=place)
            (place / "source").write_text("only copy")

        self.stays(self.merge(hide), "git does not show changes of")

    def test_mixed_projects_never_settle_a_branch(self):
        def mixed(place):
            self.threads.append(self.threads[0] | {"threadId": "other", "projectId": "other"})

        place = self.merge(mixed)
        self.assertEqual(self.settled, [])
        self.assertTrue(place.exists())
        self.assertIn("projectId", self.told())

    def test_everything_goes(self):
        def inner(place):
            source = m.CHECKOUT / "build/helper"
            subprocess.run(["git", *CLONE, "-q", self.origin, source], check=True)
            (m.CHECKOUT / ".git/info/exclude").write_text("build/\n")
            self.here(
                "worktree", "add", "-q", "--detach", str(place / "build/helper"), where=source
            )

        place = self.merge(inner)
        self.assertFalse(place.exists())
        self.assertEqual((self.local(), self.remote(), self.settled), ("work-1", "", ["1"]))
        self.assertIn(f"MERGED. {m.tidy.CLEAN}", self.told())
        self.assertEqual(m.state()["clean"], {})
        self.assertEqual(
            len(self.here("worktree", "list", where=m.CHECKOUT / "build/helper").splitlines()), 1
        )

    def test_an_inner_worktree_of_a_repository_outside_the_checkout_stays(self):
        def inner(place):
            source = self.top / "other-project"
            subprocess.run(["git", *CLONE, "-q", self.origin, source], check=True)
            (m.CHECKOUT / ".git/info/exclude").write_text("build/\n")
            self.here(
                "worktree", "add", "-q", "--detach", str(place / "build/helper"), where=source
            )

        place = self.merge(inner)
        self.stays(place, f"{place / 'build/helper'} belongs to a repository outside {m.CHECKOUT}")
        self.assertTrue((place / "build/helper/source").exists())

    def test_a_folder_that_is_gone_or_another_repository_is_not_removed(self):
        def gone(place):
            shutil.rmtree(place)

        def other(place):
            shutil.rmtree(place)
            subprocess.run(["git", *CLONE, "-q", self.origin, place], check=True)

        for change in (gone, other):
            with self.subTest(change=change.__name__):
                self.setUp()
                place = self.merge(change)
                self.assertEqual(place.exists(), change is other)
                self.assertTrue(self.local() and self.remote())
                self.assertIn(
                    f"NOT CLEANED UP: {place} stays, it is no worktree of {m.CHECKOUT}", self.told()
                )

    def test_an_ignored_draft_stays_with_its_original_bytes(self):
        for nested in (False, True):
            with self.subTest(nested=nested):
                self.setUp()

                def draft(place, nested=nested):
                    if nested:
                        place = place / "build/helper"
                        self.here("worktree", "add", "-q", "--detach", str(place), "work-1")
                    (place / "draft.local").write_bytes(b"only copy\x00")

                place = self.merge(draft, **{".gitignore": "build/\n*.local\n"})
                folder = place / "build/helper" if nested else place
                self.stays(place, f"ignored file {folder / 'draft.local'}")
                self.assertEqual((folder / "draft.local").read_bytes(), b"only copy\x00")

    def test_a_build_directory_alone_does_not_make_a_draft_disposable(self):
        def draft(place):
            (place / "build").mkdir()
            (place / "build/draft.local").write_bytes(b"only copy")

        place = self.merge(draft, **{".gitignore": "build/\n"})
        self.stays(place, f"ignored file {place / 'build/draft.local'}")
        self.assertEqual((place / "build/draft.local").read_bytes(), b"only copy")

    def test_ignored_build_output_does_not_keep_a_worktree(self):
        def build(place):
            for name in (
                "build/main.o",
                ".lake/build/lib/Core.olean",
                ".lake/lakefile.olean",
                ".lake/config/0/lakefile.olean",
                ".venv/lib/x.py",
                "ui/node_modules/lib/index.js",
                "rust/target/debug/lib.rlib",
                "scripts/__pycache__/checks.cpython-313.pyc",
                ".ruff_cache/.gitignore",
                ".ruff_cache/CACHEDIR.TAG",
                ".ruff_cache/0.17.8/12345",
            ):
                path = place / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text("output")

        ignores = "build/\n.lake/\n.venv/\nnode_modules/\ntarget/\n__pycache__/\n.ruff_cache/\n"
        self.assertFalse(self.merge(build, **{".gitignore": ignores}).exists())

    def give_up(self, *folders):
        """Let the settings of the project name disposable folders."""
        found = m.tidy.disposable({"tidy": {"disposable": list(folders)}})
        self.enterContext(unittest.mock.patch.object(m.tidy, "DISPOSABLE", found))

    def write(self, place, name):
        (place / name).parent.mkdir(parents=True, exist_ok=True)
        (place / name).write_text("only copy")

    def test_a_disposable_folder_of_the_settings_does_not_keep_the_worktree(self):
        for folder in ("build", "build/", "./build"):
            with self.subTest(folder=folder):
                self.setUp()
                self.give_up("out", folder)
                place = self.merge(
                    lambda place: self.write(place, "build/notes.md"), **{".gitignore": "build/\n"}
                )
                self.assertFalse(place.exists(), self.told())

    def test_a_draft_outside_the_disposable_folder_stays(self):
        for name in ("draft.local", "src/build/notes.md", "builds/notes.md"):
            with self.subTest(name=name):
                self.setUp()
                self.give_up("build")

                def drafts(place, name=name):
                    self.write(place, "build/notes.md")
                    self.write(place, name)

                place = self.merge(drafts, **{".gitignore": "build/\nbuilds/\n*.local\n"})
                self.stays(place, f"ignored file {place / name}")

    def test_a_file_that_git_does_not_ignore_stays_in_a_disposable_folder(self):
        for name in ("build/new.md", "build/kept.md"):
            with self.subTest(name=name):
                self.setUp()
                self.give_up("build")
                files = {".gitignore": "build/*.log\n", "build/kept.md": "old"}
                place = self.merge(lambda place, name=name: self.write(place, name), **files)
                self.stays(place, f"uncommitted files in {place}")

    def test_the_disposable_folder_does_not_hide_an_inner_worktree(self):
        def ignored_notes(inner):
            self.write(inner, "build/notes.md")

        def lonely_commit(inner):
            self.here("commit", "-q", "--allow-empty", "-m", "only here", where=inner)

        for change, why in (
            (ignored_notes, "ignored file {}/build/notes.md"),
            (lonely_commit, "{} has a commit that is nowhere else"),
        ):
            with self.subTest(change=change.__name__):
                self.setUp()
                self.give_up("build")

                def inner(place, change=change):
                    helper = place / "build/helper"
                    self.here("worktree", "add", "-q", "--detach", str(helper), "work-1")
                    change(helper)

                place = self.merge(inner, **{".gitignore": "build/\n"})
                self.stays(place, why.format(place / "build/helper"))

    def test_a_repository_in_a_disposable_folder_stays(self):
        self.give_up("build")
        place = self.merge(
            lambda place: subprocess.run(["git", *INIT, "-q", place / "build/own"], check=True),
            **{".gitignore": "build/\n"},
        )
        self.stays(place, f"{place / 'build/own'} is a repository of its own")

    def paths(self, program, table):
        """Start a program with a table more in its settings. It only names its paths."""
        file = Path(self.enterContext(tempfile.TemporaryDirectory())) / "factory.toml"
        file.write_text(f"{SETTINGS.format(OWN)}\n{table}")
        return subprocess.run(
            [sys.executable, "-B", HERE / program, "--settings", file, "--paths"],
            cwd=OWN, env=os.environ, capture_output=True, text=True, check=False,
        )  # fmt: skip

    def test_a_wrong_disposable_folder_is_refused_by_its_key(self):
        for program in ("tidy.py", "merge-when-green.py"):
            for wrong in ("", ".", "./", "/build", "..", "../build", "build/../src"):
                with self.subTest(program=program, wrong=wrong):
                    done = self.paths(program, f'[tidy]\ndisposable = ["build", "{wrong}"]\n')
                    self.assertEqual((done.returncode, done.stdout), (1, ""))
                    self.assertIn("REFUSED: the settings", done.stderr)
                    self.assertIn("tidy.disposable[2] must be a folder below", done.stderr)

    def test_a_wrong_table_for_the_tidying_is_refused_by_its_key(self):
        for table, why in (
            ('disposable = "build"', "tidy.disposable must be a list"),
            ("disposable = [1]", "tidy.disposable[1] must be a text"),
            ('disposible = ["build"]', "unknown key: tidy.disposible"),
        ):
            with self.subTest(table=table):
                done = self.paths("tidy.py", f"[tidy]\n{table}\n")
                self.assertEqual(done.returncode, 1)
                self.assertIn(why, done.stderr)

    def test_a_dirty_folder_stays(self):
        self.stays(
            self.merge(lambda place: (place / "new").write_text("x")), "uncommitted files in"
        )

    def test_a_changed_file_stays(self):
        self.stays(
            self.merge(lambda place: (place / "source").write_text("x")), "uncommitted files in"
        )

    def test_a_dirty_inner_repository_stays(self):
        def inner(place):
            (m.CHECKOUT / ".git/info/exclude").write_text("build/\n")
            subprocess.run(["git", *INIT, "-q", place / "build/helper"], check=True)
            (place / "build/helper/x").write_text("x")

        self.stays(self.merge(inner), "uncommitted files in")

    def test_an_inner_repository_of_its_own_stays(self):
        def inner(place):
            (m.CHECKOUT / ".git/info/exclude").write_text("build/\n")
            subprocess.run(["git", *INIT, "-q", place / "build/own"], check=True)

        place = self.merge(inner)
        self.assertTrue(place.exists())
        self.assertIn("is a repository of its own", self.told())

    def test_a_running_job_in_an_ignored_subfolder_keeps_both_worktrees(self):
        def nested(place):
            folder = place / "build/other job"
            self.here("worktree", "add", "-q", "-b", "other-job", str(folder), "origin/trunk")
            self.threads.append(
                self.threads[0]
                | {
                    "threadId": "2",
                    "status": "running",
                    "title": "Task 2",
                    "branch": "other-job",
                    "worktreePath": str(folder),
                }
            )

        place = self.merge(nested, **{".gitignore": "build/\n"})
        self.stays(place, "the thread 'Task 2' still works")
        self.assertTrue((place / "build/other job/.git").is_file())

    def test_a_working_thread_keeps_the_folder(self):
        for change in (
            {"status": "running"},
            {"status": "queued"},
            {"pendingBackgroundTasks": [{"taskId": "write-report"}], "settled": False},
            {"pendingBackgroundTasks": [{"taskId": "write-report"}], "settled": True},
            {"waitingForInput": True},
            {"blockedOnThreadWait": True, "settled": True},
        ):
            with self.subTest(change=change):
                self.setUp()
                self.stays(
                    self.merge(lambda place, change=change: self.threads[0].update(change)),
                    "the thread 'Task 1' still works",
                )

    def test_an_empty_thread_list_keeps_the_folder_and_branch(self):
        place = self.merge(lambda place: self.threads.clear())
        self.stays(place, "T3 returned no threads")

    def test_no_answer_about_a_working_thread_keeps_the_folder_and_branch(self):
        def missing(*args):
            return {"thread": {}} if args[0] == "show" else self.t3(*args)

        m.t3 = missing
        place = self.merge(lambda place: self.threads[0].update(status="running", settled=True))
        self.stays(place, "T3 gave no location for thread 1")

    def test_a_silent_t3_keeps_the_folder_and_branch(self):
        for question in ("list", "show"):
            for silence in (
                RuntimeError("t3 did not answer"),
                subprocess.TimeoutExpired("t3", 20),
                OSError("no t3"),
                ValueError("no JSON"),
            ):
                with self.subTest(question=question, silence=silence):
                    self.setUp()

                    def silent(*args, question=question, silence=silence):
                        if args[0] == question:
                            raise silence
                        return self.t3(*args)

                    m.t3 = silent
                    place = self.merge()
                    self.assertTrue(place.exists())
                    self.assertTrue(self.local() and self.remote())
                    self.assertEqual(self.settled, [])
                    self.assertIn("NOT CLEANED UP", self.told())

    def test_a_settled_thread_without_work_needs_no_second_settlement(self):
        place = self.merge(lambda place: self.threads[0].update(settled=True))
        self.assertFalse(place.exists())
        self.assertEqual((self.remote(), self.settled), ("", []))

    def test_an_unmerged_commit_keeps_the_folder(self):
        self.stays(
            self.merge(
                lambda place: self.here(
                    "-c",
                    "user.name=t",
                    "-c",
                    "user.email=t@l",
                    "commit",
                    "-q",
                    "--allow-empty",
                    "-m",
                    "x",
                    where=place,
                )
            ),
            "it has a commit that is not merged",
        )

    def test_a_branch_that_another_pull_request_uses_stays(self):
        self.opened = [
            {
                "number": 8,
                "headRefName": "x",
                "baseRefName": "work-1",
                "headRefOid": "b" * 40,
                "statusCheckRollup": [],
            }
        ]
        place = self.merge()
        self.assertTrue(place.exists() and self.remote())
        self.assertIn("work-1 is used by #8", self.told())

    def test_an_open_pull_request_beyond_the_first_page_keeps_the_branch(self):
        for field in ("baseRefName", "headRefName"):
            with self.subTest(field=field):
                self.setUp()
                other = {
                    "headRefName": "x",
                    "baseRefName": "trunk",
                    "headRefOid": "b" * 40,
                    "statusCheckRollup": [],
                }
                self.opened = [other | {"number": n} for n in range(3, 203)]
                self.opened.append(other | {"number": 2, field: "work-1"})
                place = self.merge()
                self.assertTrue(place.exists() and self.remote())
                self.assertIn("work-1 is used by #2", self.told())

    def test_a_newer_commit_on_github_keeps_that_branch(self):
        place = self.branch("1", {"part-1": "0"})
        commit = self.heads["1"]
        self.git("merge", "-q", "--no-ff", "-m", "m", commit)
        m.note(**m.landed([("1", commit)], "trunk"))
        self.states["1"] = {"state": "MERGED"}
        newer = self.git("commit-tree", "-p", commit, "-m", "x", f"{commit}^{{tree}}")
        self.git("update-ref", "refs/heads/work-1", newer)
        m.finish()
        self.assertFalse(place.exists())
        self.assertTrue(self.remote())
        self.assertIn("NOT CLEANED UP: the branch work-1 on GitHub has a commit", self.told())

    def test_the_bases_are_never_deleted(self):
        for name in ("stable", "trunk"):
            self.assertEqual(
                m.tidy.clean(name, "", [], None, None, None, None, None), f"The branch {name} stays"
            )

    def test_the_default_branch_is_never_deleted_though_no_setting_names_it(self):
        self.git("branch", "front", "trunk")
        self.git("symbolic-ref", "HEAD", "refs/heads/front")
        clean = m.tidy.clean("front", self.start, [], m.git, m.t3, m.holds, m.act, m.CHECKOUT)
        self.assertEqual(clean, "The branch front stays")
        self.assertTrue(self.git("rev-parse", "refs/heads/front"))

    def test_an_error_is_told_and_does_not_stop_the_train(self):
        def broken(*a):
            raise RuntimeError("t3 is away")

        m.t3 = broken
        place = self.merge()
        self.assertTrue(place.exists())
        self.assertIn("MERGED. NOT CLEANED UP: t3 is away", self.told())

    def test_a_dry_run_changes_nothing(self):
        place = self.branch("1", {"part-1": "0"})
        self.branch("2", {"Core/A.lean": "x"})
        before = self.git("for-each-ref"), self.here("for-each-ref")
        names = m.APPROVED, m.STATE, m.LOG
        with contextlib.redirect_stdout(io.StringIO()) as out:
            try:
                m.dry([("1", self.heads["1"]), ("2", self.heads["2"])])
            finally:
                m.DRY = False
                m.APPROVED, m.STATE, m.LOG = names
        self.assertIn("WOULD test and merge into trunk: #1, #2", out.getvalue())
        self.assertEqual(
            (
                self.git("for-each-ref"),
                self.here("for-each-ref"),
                self.merged,
                self.started,
                m.APPROVED.exists(),
                m.STATE.exists(),
            ),
            (*before, [], [], False, False),
        )
        self.assertTrue(place.exists())

    def test_a_dry_run_clears_no_train(self):
        commit = self.pull("1", {"docs/a": "x"})
        self.git("branch", "train/trunk-1", commit)
        names = m.APPROVED, m.STATE, m.LOG
        m.note(
            told=[],
            ended=[
                {
                    "members": [["1", commit]],
                    "pull": "1",
                    "commit": commit,
                    "ref": "refs/heads/train/trunk-1",
                    "run": 7,
                    "why": "x",
                }
            ],
        )
        with contextlib.redirect_stdout(io.StringIO()) as out:
            try:
                m.dry([])
            finally:
                m.DRY = False
                m.APPROVED, m.STATE, m.LOG = names
        self.assertEqual(
            (self.trains(), self.closed, self.cancelled, len(m.state()["ended"])),
            (["train/trunk-1"], {}, [], 1),
        )
        for word in ("close #1", "cancel the hosted run 7", "delete refs/heads/train/trunk-1"):
            self.assertIn(f"WOULD {word}", out.getvalue())


if __name__ == "__main__":
    unittest.main()
