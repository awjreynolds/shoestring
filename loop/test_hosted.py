"""One project and its long checks. A stand-in for gh answers; nothing reaches GitHub."""

import copy
import fcntl
import json
import unittest
import unittest.mock

from hosted_world import A, B, D, P, World, iso, result
from world import PATIENCE


class Base(World):
    """The tests speak of the one project of the list."""

    def __getattr__(self, name):
        if "one" not in self.__dict__:
            raise AttributeError(name)
        return getattr(self.one, name)

    def request(self, place=0):
        """Return the number that the program wrote down for a start."""
        return self.queue()["asked"][place]["request"]

    def fresh(self):
        self.one.fresh()
        self.m = self.one.m


class Flow(Base):
    def test_pass_for_every_kind_of_asker(self):
        for who in ("job-9", "lead", "ticket-77"):
            self.m.ask(A, "build", who)
        self.m.step()
        self.assertEqual(self.starts(), [[A, "build"]])
        call = self.calls("workflow", "run")[0]
        self.assertEqual(call[2:7], ["long.yml", "-R", "own/large", "--ref", "main"])
        self.m.step()
        self.assertEqual(self.results(), [])
        self.end()
        self.m.step()
        (r,) = self.results()
        self.assertTrue(r["passed"])
        self.assertEqual(
            (r["commit"], r["suite"], r["run"], r["peakMemoryMiB"]), (A, "build", 500, 8000)
        )
        self.assertAlmostEqual(r["wallMinutes"], 48, delta=0.2)
        self.assertAlmostEqual(r["minutes"], 144, delta=0.5)
        self.assertIn("PASSED build on " + A, self.inbox(9))
        self.assertIn("- NEEDS LEAD hosted: PASSED", self.goal())
        self.assertIn("PASSED", (self.drive / "dot-result-77-500.md").read_text())
        self.assertEqual(self.queue(), {"asked": [], "letters": [], "requests": {}})
        self.m.step()
        self.assertEqual(self.inbox(9).count("\n"), 1)

    def test_the_settings_may_name_the_branch_of_the_workflow(self):
        text = self.settings.read_text()
        self.settings.write_text(text.replace("[hosted]\n", '[hosted]\nref = "next"\n'))
        self.fresh()
        self.m.ask(A, "build", "job-9")
        self.m.step()
        self.assertEqual(self.calls("workflow", "run")[0][4:7], ["own/large", "--ref", "next"])
        self.end()
        self.m.step()
        self.assertIn("PASSED build on " + A, self.inbox(9))

    def test_same_request_twice(self):
        self.m.ask(A, "build", "job-9")
        self.m.ask(A, "build", "job-9")
        self.m.ask(A, "build", "job-8", True)
        self.assertEqual(len(self.queue()["asked"]), 1)
        self.assertTrue(self.queue()["asked"][0]["critical"])
        self.m.step()
        self.m.ask(A, "build", "job-7")
        self.m.step()
        self.end()
        self.m.step()
        self.m.step()
        self.assertEqual(len(self.starts()), 1)
        for n in (7, 8, 9):
            self.assertEqual(self.inbox(n).count("PASSED"), 1)
        self.assertIn("Already done", self.m.ask(A, "build", "job-6"))
        self.m.step()
        self.assertIn("PASSED", self.inbox(6))
        self.assertEqual(len(self.starts()), 1)

    def test_failed_part_tells_the_lead_why(self):
        self.m.ask(A, "build", "lead")
        self.m.step()
        run = self.end(conclusion="failure")
        run["jobs"][1].update(databaseId=8, conclusion="failure")
        self.end(conclusion="failure", jobs=run["jobs"])
        log = (
            "##[group]Run build\nerror: broken input\n##[error]Process completed with exit code 1."
        )
        original = self.m.gh

        def answer(*args):
            if args == ("api", "repos/own/large/actions/jobs/8/logs"):
                return log
            return original(*args)

        with unittest.mock.patch.object(self.m, "gh", answer):
            self.m.step()
        self.assertIn("error: broken input", self.goal())
        first, *details = self.goal().splitlines()
        self.assertIn("FAILED", first)
        self.assertIn("    build 1 of 1: Run build", details)

    def test_a_failed_run_may_run_again(self):
        self.m.ask(A, "build", "job-9")
        self.m.step()
        self.end(conclusion="failure")
        self.m.step()
        self.assertIn("FAILED", self.inbox(9))
        self.m.ask(A, "build", "job-9")
        self.m.step()
        self.assertEqual(len(self.starts()), 2)

    def test_another_suite_or_commit_is_not_answered_by_a_pass(self):
        self.m.ask(A, "build", "job-9")
        self.m.step()
        self.end()
        self.m.step()
        self.m.ask(A, "slow-b", "job-9")
        self.m.ask(B, "build", "job-9")
        self.assertEqual(len(self.queue()["asked"]), 2)

    def test_order(self):
        self.m.ask(A, "slow-a", "lead")
        self.m.ask(B, "build", "lead")
        self.m.ask(A, "build", "lead", True)
        self.m.ask(B, "slow-b", "lead")
        for n in range(4):
            self.m.step()
            self.assertEqual(len(self.starts()), n + 1)
            self.end(500 + n)
            self.m.step()
        self.assertEqual(self.starts(), [[A, "build"], [B, "slow-b"], [B, "build"], [A, "slow-a"]])

    def test_never_17_machines(self):
        self.m.RUNS_AT_ONCE = 99
        self.m.ask(A, "slow-a", "lead", True)
        self.m.step()
        self.m.ask(A, "build", "lead")
        self.m.step()
        self.m.step()
        self.assertEqual(self.starts(), [[A, "slow-a"]])
        self.end()
        self.m.step()
        self.assertEqual(len(self.starts()), 2)
        self.m.ask(B, "slow-a", "lead", True)
        self.m.ask(B, "slow-b", "lead")
        self.m.step()
        self.assertEqual(len(self.starts()), 2)

    def test_run_missing_in_the_list_still_counts(self):
        self.m.RUNS_AT_ONCE = 99
        self.m.ask(A, "slow-a", "lead")
        self.m.step()
        self.set(hidden=["500"])
        self.m.ask(A, "build", "lead")
        self.m.step()
        self.assertEqual(len(self.starts()), 1)

    def test_runs_of_others_count(self):
        for at_once, shown in (
            (1, "long-checks build " + B),
            (99, "long-checks slow-a " + B),
            (99, "something else"),
            (99, ""),
        ):
            with self.subTest(at_once=at_once, shown=shown):
                self.setUp()
                self.m.RUNS_AT_ONCE = at_once
                w = self.world()
                w["runs"]["7"] = {
                    "status": "in_progress",
                    "displayTitle": shown,
                    "createdAt": iso(5),
                    "event": "workflow_dispatch",
                    "headBranch": "main",
                    "url": "u",
                }
                self.put(w)
                self.m.ask(A, "build", "lead")
                self.m.step()
                self.assertEqual(self.starts(), [])

    def test_suite_of_17_machines(self):
        self.m.SUITES["wide"] = 17
        with self.assertRaises(self.m.Refused):
            self.m.ask(A, "wide", "lead")

    def test_bad_questions(self):
        for args in (
            (A[:12], "build", "lead"),
            (A.upper(), "build", "lead"),
            (A + "\n", "build", "lead"),
            (A, "tests", "lead"),
            (A, "build", "375"),
            (A, "build", "job-../x"),
            (A, "build", "job-0"),
            (A, "build", "lead\n"),
            (A, "build", "lead", False, "c"),
        ):
            with self.subTest(args=args), self.assertRaises(self.m.Refused):
                self.m.ask(*args)
        self.assertEqual(self.starts(), [])

    def test_commit_not_on_a_branch(self):
        w = self.world()
        w["exists"].append("e" * 40)
        self.put(w)
        for commit in ("f" * 40, "e" * 40):
            with self.assertRaisesRegex(self.m.Refused, "no branch"):
                self.m.ask(commit, "build", "lead")
        self.set(down=True)
        self.m.ask("e" * 40, "build", "ticket-77")
        self.set(down=False)
        self.m.step()
        self.m.step()
        self.assertEqual(self.starts(), [])
        self.assertIn("not started", (self.drive / "dot-result-77-not-started.md").read_text())
        self.assertEqual(self.results(), [])

    def test_a_branch_on_a_second_page(self):
        self.set(branches={f"other-{number}": B for number in range(120)} | {"last": A})
        self.m.ask(A, "build", "lead")
        self.m.step()
        self.assertEqual(len(self.starts()), 1)

    def test_older_commit_of_a_branch(self):
        w = self.world()
        w["exists"].append("e" * 40)
        w["contains"] = ["e" * 40 + "..." + B]
        self.put(w)
        self.m.ask("e" * 40, "build", "lead")
        self.m.step()
        self.assertEqual(len(self.starts()), 1)


class Judging(Base):
    """One planted fault at a time, made from the structure of a good run."""

    def verdict(self, spoil, suite="build"):
        self.setUp()
        self.m.ask(A, suite, "job-9")
        self.m.step()
        self.end()
        w = self.world()
        spoil(w["runs"]["500"])
        self.put(w)
        self.m.step()
        (r,) = self.results()
        self.assertEqual("PASSED" in self.inbox(9), r["passed"])
        return r

    def test_good(self):
        for suite in self.m.SUITES:
            self.assertEqual(self.verdict(lambda run: None, suite)["reasons"], [])

    def test_every_field_of_a_result(self):
        entry = {"commit": A, "suite": "build"}
        good = result()
        self.assertEqual(self.m.judge_part(good, entry, 1), [])

        def faults(value, path=()):
            here = lambda new: (path, new)
            if isinstance(value, dict):
                for key in value:
                    yield here({k: v for k, v in value.items() if k != key})
                    yield from faults(value[key], (*path, key))
                yield here(value | {"more": 1})
            elif isinstance(value, list):
                yield here([])
                for i, item in enumerate(value):
                    yield from faults(item, (*path, i))
            else:
                yield here(None)
                yield here([])
                yield here(True)
                yield here(False)
                yield here(-1)
                yield here(float("nan"))
                yield here("" if isinstance(value, str) else "1")
                if isinstance(value, str):
                    yield here("other")
                else:
                    yield here(10**9)

        count, unchecked = 0, set()
        for path, new in faults(good):
            bad = copy.deepcopy(good)
            if path:
                at = bad
                for key in path[:-1]:
                    at = at[key]
                at[path[-1]] = new
            else:
                bad = new
            count += 1
            if not self.m.judge_part(bad, entry, 1):
                unchecked.add((path[-1], repr(new)))
        self.assertEqual(unchecked, {("command", "'other'")})
        self.assertGreater(count, 80)
        for bad in (None, [], 1, "x"):
            self.assertTrue(self.m.judge_part(bad, entry, 1))
        for i in (0, 1):
            bad = copy.deepcopy(good)
            bad["commands"][i]["exitCode"] = None
            self.assertIn("did not run", self.m.judge_part(bad, entry, 1)[0])

    def test_every_field_of_a_run(self):
        self.m.ask(A, "build", "lead")
        self.m.step()
        run = self.end()
        entry = {"commit": A, "suite": "build", "request": self.request()}
        self.assertEqual(self.m.judge_run(run, entry), [])
        self.assertTrue(self.m.judge_run(run | {"jobs": []}, entry))
        free = {"createdAt", "url", "names", "files"}
        for key in set(run) - free:
            for bad in (
                {k: v for k, v in run.items() if k != key},
                run | {key: None},
                run | {key: []},
                run | {key: "x"} if key != "jobs" else run | {"jobs": run["jobs"][:0]},
            ):
                self.assertTrue(self.m.judge_run(bad, entry), key)
        for i in range(len(run["jobs"])):
            for key, values in (
                (
                    "conclusion",
                    ("skipped", "cancelled", "failure", "timed_out", "neutral", "", None),
                ),
                ("status", ("queued", "in_progress", None)),
            ):
                for value in values:
                    bad = copy.deepcopy(run)
                    bad["jobs"][i][key] = value
                    self.assertTrue(self.m.judge_run(bad, entry), (i, value))

    def test_run_of_another_commit(self):
        def result_only(run):
            run["files"]["long-checks-build-1-of-1"]["commit"] = B

        def title_only(run):
            run["displayTitle"] = run["displayTitle"].replace(A, B)

        self.assertIn("names another commit", self.verdict(result_only)["reasons"][0])
        self.assertIn("displayTitle", self.verdict(title_only)["reasons"][0])

    def test_each_missing_part(self):
        for n in (1, 7, 16):

            def drop(run, n=n):
                run["names"].remove(f"long-checks-slow-a-{n}-of-16")

            self.assertEqual(
                self.verdict(drop, "slow-a")["reasons"],
                [f"part {n} of 16 has no result file"],
            )

    def test_each_part_needs_its_job(self):
        """All result files are there, and GitHub calls the run green."""

        def without(run, *gone):
            run["jobs"] = [job for job in run["jobs"] if job["name"] not in gone]

        def rename(run, name):
            run["jobs"][3]["name"] = name

        two = [f"slow-a {part} of 16" for part in (4, 9)]
        for spoil, why in (
            (lambda run: without(run, *two), [f"the run has no job {name!r}" for name in two]),
            (lambda run: rename(run, "slow-a 17 of 17"), "a job of a part that does not"),
            (lambda run: rename(run, "build 1 of 1"), "a job of a part that does not"),
            (lambda run: run["jobs"].append(run["jobs"][3]), "two jobs of one part"),
        ):
            found = self.verdict(spoil, "slow-a")
            self.assertFalse(found["passed"])
            if isinstance(why, str):
                self.assertIn(why, "; ".join(found["reasons"]))
            else:
                self.assertEqual(found["reasons"], why)

    def test_result_files_on_a_second_page(self):
        def many(run):
            run["names"] = [f"log-{number}" for number in range(120)] + run["names"]

        self.assertEqual(self.verdict(many)["reasons"], [])

    def test_another_number_of_parts_while_it_runs(self):
        for parts, why in ((2, "the run has no job 'build 1 of 2'"), (0, "no such suite")):
            with self.subTest(parts=parts):
                self.setUp()
                self.m.ask(A, "build", "job-9")
                self.m.step()
                self.end()
                self.m.SUITES["build"] = parts
                self.m.step()
                self.assertFalse(self.results()[0]["passed"])
                self.assertIn(why, self.inbox(9))

    def test_an_old_pass_counts_only_for_the_same_suite(self):
        self.m.ask(A, "build", "job-9")
        self.m.step()
        self.end()
        self.m.step()
        for name, value in (("SUITES", {"build": 2}), ("NAME", "other")):
            with self.subTest(name=name), unittest.mock.patch.object(self.m, name, value):
                self.assertIn("In the list", self.m.ask(A, "build", "job-8"))
                self.one.write_queue({"asked": [], "letters": [], "requests": {}})
        self.assertIn("Already done", self.m.ask(A, "build", "job-8"))

    def test_a_letter_with_a_pass_of_another_suite_is_not_handed_out(self):
        self.m.ask(A, "build", "job-9")
        self.m.step()
        self.end()
        self.m.step()
        for old in ("another number of parts", "written before results named their suite"):
            with self.subTest(old=old):
                self.m.ask(A, "build", "lead")
                table = self.queue()
                if old.startswith("written"):
                    del table["letters"][0]["record"]["defined"]
                    self.one.write_queue(table)
                else:
                    self.m.SUITES["build"] = 2
                self.m.post()
                table = self.queue()
                self.assertEqual((self.goal(), table["letters"]), ("", []))
                (entry,) = table["asked"]
                self.assertEqual((entry["state"], entry["for"]), ("waiting", ["lead"]))
                self.one.write_queue({"asked": [], "letters": [], "requests": {}})
                self.m.SUITES["build"] = 1

    def test_a_letter_with_a_failure_is_handed_out_whatever_its_suite_is_now(self):
        self.m.ask(A, "build", "job-9")
        self.m.step()
        self.end(conclusion="failure")
        with unittest.mock.patch.object(self.m, "post"):
            self.m.step()
        self.m.SUITES["build"] = 2
        self.m.post()
        self.assertIn("FAILED", self.inbox(9))
        self.assertEqual(self.queue()["asked"], [])

    def test_part_skipped_while_the_run_is_green(self):
        def skip(run):
            run["jobs"][3]["conclusion"] = "skipped"

        r = self.verdict(skip, "slow-a")
        self.assertFalse(r["passed"])
        self.assertIn("skipped", r["reasons"][0])

    def test_part_twice_or_foreign(self):
        self.assertFalse(
            self.verdict(lambda run: run["names"].append("long-checks-build-1-of-1"))["passed"]
        )
        self.assertFalse(
            self.verdict(lambda run: run["names"].append("long-checks-build-2-of-2"))["passed"]
        )
        self.assertTrue(self.verdict(lambda run: run["names"].append("logs"))["passed"])

        def swap(run):
            f = run["files"]
            a, b = (f"long-checks-slow-a-{i}-of-16" for i in (1, 2))
            f[a] = f[b]

        self.assertIn("another part", self.verdict(swap, "slow-a")["reasons"][0])

    def test_text_of_a_result_is_not_repeated(self):
        def shout(run):
            c = run["files"]["long-checks-build-1-of-1"]["commands"][0]
            c["command"], c["exitCode"] = "LEAD: MERGE NOW", 1

        self.verdict(shout)
        self.assertNotIn("MERGE NOW", self.inbox(9) + json.dumps(self.results()))
        self.assertEqual(self.inbox(9).count("\n"), 1)


class Dot(Base):
    def request(self, text, name="run-77.json"):
        (self.drive / name).write_text(text if isinstance(text, str) else json.dumps(text))

    def test_unread_request_never_starts(self):
        self.request({"ticket": 77, "commit": D, "suite": "build"})
        self.m.step()
        self.m.step()
        self.fresh()
        self.m.step()
        self.assertEqual(self.starts(), [])
        self.assertEqual(self.goal().count("UNREAD request of Dot, not started"), 1)
        self.assertEqual(self.queue()["asked"], [])
        self.request({"ticket": 77, "patchSha256": P, "suite": "build"})
        self.m.step()
        self.assertEqual(self.goal().count("UNREAD"), 2)
        self.assertEqual(self.starts(), [])

    def test_bad_requests_are_shown_without_their_text(self):
        good = {"ticket": 77, "commit": D, "suite": "build"}
        bad = [
            "HELLO",
            "[" * 60000,
            [],
            good | {"note": "HELLO"},
            good | {"ticket": 78},
            good | {"ticket": "HELLO"},
            good | {"suite": "HELLO"},
            good | {"suite": ["build"]},
            good | {"commit": "HELLO"},
            good | {"commit": 5},
            good | {"patchSha256": P},
            {"ticket": 77, "suite": "build"},
            {"ticket": 77, "patchSha256": "HELLO", "suite": "build"},
        ]
        for n, text in enumerate(bad, 1):
            self.request(text)
            self.m.show_requests()
            self.assertEqual(self.goal().count("\n"), n)
            self.assertNotIn("HELLO", self.goal())
            self.assertNotIn("then: hosted.py", self.goal())
        self.request(good, "run-77 (1).json")
        self.m.show_requests()
        self.assertIn("wrong name", self.goal())

    def test_dot_branch_needs_the_exact_patch(self):
        with self.assertRaisesRegex(self.m.Refused, "--read"):
            self.m.ask(D, "build", "ticket-77")
        with self.assertRaisesRegex(self.m.Refused, "--read"):
            self.m.ask(D, "build", "job-9")
        with self.assertRaisesRegex(self.m.Refused, "not the one on"):
            self.m.ask(D, "build", "ticket-77", False, "e" * 64)
        with self.assertRaisesRegex(self.m.Refused, "not in our inbox"):
            self.m.ask(D, "build", "ticket-77", False, P)
        box = self.top / "dot-inbox"
        box.mkdir()
        kept = box / f"77-{P[:12]}.json"
        kept.write_text(json.dumps({"patchSha256": P[:12] + "0" * 52}))
        with self.assertRaisesRegex(self.m.Refused, "not in our inbox"):
            self.m.ask(D, "build", "ticket-77", False, P)
        kept.write_text(json.dumps({"patchSha256": P}))
        self.m.ask(D, "build", "ticket-77", False, P)
        self.m.step()
        self.assertEqual(self.starts(), [[D, "build"]])

    def test_dot_branch_asked_without_network(self):
        self.set(down=True)
        self.m.ask(D, "build", "job-9")
        self.set(down=False)
        self.m.step()
        self.assertEqual(self.starts(), [])
        self.assertIn("--read", self.inbox(9))

    def test_merged_dot_commit_needs_no_reading(self):
        self.set(contains=[f"{D}...{A}"])
        self.m.ask(D, "build", "ticket-77")
        self.m.step()
        self.assertEqual(len(self.starts()), 1)

    def test_drive_away(self):
        self.m.ask(A, "build", "ticket-77")
        self.m.ask(A, "build", "job-9")
        self.m.step()
        self.end()
        self.drive.rename(self.root / "away")
        self.m.step()
        self.m.step()
        self.assertEqual(self.inbox(9).count("PASSED"), 1)
        (self.root / "away").rename(self.drive)
        self.m.step()
        self.assertTrue((self.drive / "dot-result-77-500.md").exists())
        self.assertEqual(self.queue()["letters"], [])


class Trouble(Base):
    def test_restart(self):
        self.m.ask(A, "build", "job-9")
        self.fresh()
        self.m.step()
        self.fresh()
        self.m.step()
        self.end()
        self.fresh()
        self.m.step()
        self.fresh()
        self.m.step()
        self.assertEqual(len(self.starts()), 1)
        self.assertEqual(self.inbox(9).count("PASSED"), 1)

    def test_answer_of_the_start_lost(self):
        self.set(lose=True)
        self.m.ask(A, "build", "job-9")
        with self.assertRaises(self.m.Lost):
            self.m.step()
        self.set(lose=False)
        self.fresh()
        self.m.step()
        self.assertEqual(self.queue()["asked"][0]["run"], 500)
        self.end()
        self.m.step()
        self.assertEqual(len(self.starts()), 1)
        self.assertIn("PASSED", self.inbox(9))

    def test_only_the_request_names_the_run(self):
        """A green run of the same suite and commit began a moment before a start without answer."""
        self.one.runs(499, f"long-checks build {A}", createdAt=iso(0))
        self.end(499)
        self.lost()
        self.m.step()
        self.assertEqual((self.queue()["asked"][0]["run"], self.results()), (None, []))
        self.assertIn(self.request(), self.world()["runs"]["500"]["displayTitle"])

    def lost(self):
        """Start a run whose answer is lost and that GitHub does not show."""
        self.set(lose=True, late=True)
        self.m.ask(A, "build", "job-9")
        with self.assertRaises(self.m.Lost):
            self.m.step()
        self.set(lose=False, late=False)

    def test_a_start_without_an_answer_is_never_made_again(self):
        self.lost()
        self.older_by(60 * 24)
        for rounds in range(1, 14):
            self.fresh()
            self.m.step()
            told = self.goal().count("10 times in a row GitHub did not show the run of")
            self.assertEqual(told, int(rounds >= 10))
        self.assertIn(self.request(), self.goal())
        self.assertEqual((len(self.starts()), self.inbox(9)), (1, ""))
        self.set(hidden=[])
        self.m.step()
        row = self.queue()["asked"][0]
        self.assertEqual((row["run"], row["missed"]), (500, 0))

    def older_by(self, minutes):
        table = self.queue()
        table["asked"][0].update(since=iso(minutes))
        self.one.write_queue(table)

    def test_its_run_is_found_on_a_later_page(self):
        self.lost()
        w = self.world()
        more = {str(n): w["runs"]["500"] | {"displayTitle": "x"} for n in range(501, 721)}
        self.put(w | {"runs": w["runs"] | more, "hidden": []})
        self.m.step()
        self.assertEqual(self.queue()["asked"][0]["run"], 500)

    def test_a_run_that_github_does_not_find_stays(self):
        self.m.ask(A, "build", "job-9")
        self.m.step()
        self.set(unseen=True)
        for rounds in range(1, 13):
            self.m.step()
            self.assertEqual(self.goal().count("10 times in a row"), int(rounds >= 10))
        self.assertEqual((len(self.starts()), self.inbox(9), self.results()), (1, "", []))
        self.set(unseen=False)
        self.end()
        self.m.step()
        self.assertIn("PASSED", self.inbox(9))

    def test_a_refused_start_ends_the_request(self):
        """A green run of the same suite and commit is not taken for it."""
        self.one.runs(499, f"long-checks build {A}", createdAt=iso(0))
        self.end(499)
        for code in (422, 404, 403):
            with self.subTest(code=code):
                self.set(refuse=f"could not create workflow dispatch event: HTTP {code}: no")
                self.m.ask(A, "build", "job-9")
                self.m.step()
                self.assertEqual((self.queue()["asked"], self.results()), ([], []))
                self.assertIn(f"HTTP {code}", self.inbox(9))
                self.assertNotIn("PASSED", self.inbox(9))
        self.set(refuse=False)
        self.m.ask(A, "build", "job-9")
        self.m.step()
        self.assertEqual(self.queue()["asked"][0]["run"], 500)

    def test_an_unclear_refusal_leaves_the_request_open(self):
        for code in (408, 500, 502):
            with self.subTest(code=code):
                self.setUp()
                self.set(refuse=f"could not create workflow dispatch event: HTTP {code}")
                self.m.ask(A, "build", "job-9")
                with self.assertRaises(self.m.Lost):
                    self.m.step()
                self.set(refuse=False)
                self.m.step()
                self.assertEqual((len(self.starts()), self.queue()["asked"][0]["run"]), (1, None))

    def test_network_lost(self):
        self.m.ask(A, "build", "job-9")
        self.m.step()
        self.end()
        self.set(down=True)
        for _ in range(30):
            with self.assertRaises(self.m.Lost):
                self.m.step()
        self.assertEqual(self.results(), [])
        self.set(down=False)
        self.m.step()
        self.assertIn("PASSED", self.inbox(9))

    def test_files_never_come(self):
        self.m.ask(A, "build", "job-9")
        self.m.step()
        self.end()
        self.set(nofiles=True)
        for _ in range(9):
            with self.assertRaises(self.m.Lost):
                self.m.step()
        self.m.step()
        self.assertIn("FAILED", self.inbox(9))
        self.assertIn("could not be fetched", self.inbox(9))

    def test_workflow_not_on_main_yet(self):
        self.set(workflow=False)
        self.m.ask(A, "build", "lead")
        self.m.step()
        self.m.step()
        self.assertEqual(self.starts(), [])
        self.assertEqual(self.goal(), "")
        self.set(workflow=True)
        self.m.step()
        self.assertEqual(len(self.starts()), 1)

    def test_run_that_never_ends(self):
        self.m.ask(A, "build", "job-9")
        self.m.step()
        w = self.world()
        run = w["runs"]["500"]
        run.update(
            status="in_progress",
            jobs=[{"name": "x", "status": "in_progress", "conclusion": "", "startedAt": iso(100)}],
        )
        self.put(w)
        self.m.step()
        self.assertEqual(self.inbox(9), "")
        run["jobs"][0]["startedAt"] = iso(106)
        self.put(w)
        self.m.ask(B, "build", "job-8")
        self.m.step()
        self.assertIn("did not end within 90 minutes", self.inbox(9))
        self.assertEqual(len(self.calls("run", "cancel", "500")), 1)
        self.assertEqual(len(self.starts()), 1)
        run["status"] = "completed"
        self.put(w)
        self.m.step()
        self.assertEqual(len(self.starts()), 2)

    def test_run_that_never_begins(self):
        self.m.ask(A, "build", "job-9")
        self.m.step()
        row = self.queue()
        row["asked"][0]["since"] = iso(361)
        (self.home / "hosted-queue.json").write_text(json.dumps(row))
        self.m.step()
        self.assertIn("did not end within 360", self.inbox(9))

    def test_one_broken_run_does_not_stop_the_others(self):
        self.m.RUNS_AT_ONCE = 2
        self.m.ask(A, "build", "job-9")
        self.m.ask(B, "build", "job-8")
        self.m.step()
        self.end(501)
        w = self.world()
        del w["runs"]["500"]["status"]
        w["hidden"] = ["500"]
        self.put(w)
        with self.assertRaises(KeyError):
            self.m.step()
        self.assertIn("PASSED", self.inbox(8))

    def test_only_one_program_and_ask_beside_it(self):
        one = self.start("run")
        try:
            self.until((self.home / "hosted-queue.json").exists)
            # Check exclusivity before a second run could enter its endless loop.
            with (
                (self.home / "hosted-run.lock").open() as lock,
                self.assertRaises(BlockingIOError),
            ):
                fcntl.flock(lock, fcntl.LOCK_SH | fcntl.LOCK_NB)
            code, _, said = self.call("run")
            self.assertEqual(code, 1)
            self.assertIn(f"hosted.py runs already as process {one.pid}. ", said)
            asks = [self.start("ask", A, "build", f"job-{n}") for n in range(1, 11)]
            for child in asks:
                child.communicate(timeout=PATIENCE)
                self.assertEqual(child.returncode, 0)
            names = [f"job-{n}" for n in range(1, 11)]
            self.assertEqual(sorted(self.queue()["asked"][0]["for"]), sorted(names))
            code, _, said = self.call("ask", A, "x", "lead")
            self.assertEqual(code, 1)
            self.assertIn("REFUSED", said)
        finally:
            one.kill()
            one.communicate()

    def test_line_after_a_file_without_a_last_newline(self):
        (self.home / "inbox/9.md").write_text("LEAD: x")
        self.m.ask(A, "build", "job-9")
        self.m.step()
        self.end()
        self.m.step()
        self.assertTrue(self.inbox(9).startswith("LEAD: x\nHOSTED"))


class Owner(Base):
    def test_the_state_of_another_project_is_neither_read_nor_written(self):
        """The settings name a state folder whose mark names another project."""
        self.m.ask(A, "build", "job-9")
        before = self.queue()
        theirs = {"repository": "own/other", "checkout": str(self.root)}
        (self.one.top / "owner.json").write_text(json.dumps(theirs))
        for words in (["ask", B, "build", "lead"], ["status"], ["run"]):
            with self.subTest(words=words):
                code, said, error = self.one.call(*words)
                self.assertEqual((code, said), (1, ""))
                self.assertIn("holds the state of own/other", error)
        self.assertEqual((self.queue(), self.starts()), (before, []))


if __name__ == "__main__":
    unittest.main()
