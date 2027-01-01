"""Several projects share the machines of one owner on GitHub. Nothing reaches GitHub."""

import contextlib
import datetime
import fcntl
import json
import os
import re
import subprocess
import sys
import time
import unittest
from pathlib import Path
from unittest import mock

import hosted_faults
import own_code
from hosted_world import SETTINGS, SIXTEEN, A, B, D, World, iso
from world import PATIENCE

HERE = str(Path(__file__).resolve().parent)
LARGE, SMALL = "slow-a", "build"
# Code that runs in a process before the program: its pauses take no time.
FAST = """import time
real = time.sleep
time.sleep = lambda seconds: real(min(seconds, 0.001))
"""
CRASH = """import os
import runners
real = runners.gh
def gh(*words):
    if words[0] == "workflow":
        AFTER
        os._exit(9)
    return real(*words)
runners.gh = gh
"""
HOLD = """import time
from pathlib import Path
import runners
real = runners.hindrance
def hindrance(*words):
    said = real(*words)
    Path("counted").touch()
    while not Path("go").exists():
        time.sleep(0.01)
    return said
runners.hindrance = hindrance
"""


class Two(World):
    """Two projects of one owner."""

    def setUp(self):
        super().setUp()
        self.two = self.add("small")

    def total(self):
        return len(self.one.starts()) + len(self.two.starts())

    def child(self, project, *words, code=""):
        child = project.start(*words, code=code)

        def end():
            child.kill()
            with contextlib.suppress(ValueError):
                child.communicate()

        self.addCleanup(end)
        return child

    def older(self, project, **changes):
        table = project.queue()
        table["asked"][0].update(changes)
        project.write_queue(table)


class Sharing(Two):
    def test_nobody_deletes_the_lock(self):
        for project in (self.one, self.two):
            project.m.ask(A, SMALL, "lead")
            self.quiet(project)
            self.assertTrue((self.root / "github.lock").exists())

    def test_jobs_that_come_between_two_starts_count(self):
        """The machines are counted again before each start."""
        self.write_list("")
        self.one.m.RUNS_AT_ONCE = 9
        for suite in (SMALL, LARGE):
            self.one.m.ask(A, suite, "lead")
        self.two.ordinary(7, *["queued"] * 8)
        eight = self.two.world()["runs"]["7"]
        self.two.set(runs={})
        self.one.set(arrive={"7": eight})
        self.assertIn("needs 16 machines, 9 of 19 are in use", self.quiet(self.one))
        self.assertEqual(self.one.starts(), [[A, SMALL]])

    def test_the_limit_holds_for_all_projects_together(self):
        self.one.m.ask(A, LARGE, "lead")
        self.two.m.ask(A, SMALL, "lead")
        self.quiet(self.one)
        self.assertIn("needs 1 machines, 16 of 16 are in use", self.quiet(self.two))
        self.assertEqual(self.total(), 1)
        self.one.end()
        self.quiet(self.two)
        self.assertEqual(self.two.starts(), [[A, SMALL]])

    def test_two_that_ask_at_the_same_moment(self):
        """The first has counted and not started yet. The second must not count before that."""
        for project in (self.one, self.two):
            project.m.ask(A, LARGE, "lead")
        self.child(self.one, "run", code=HOLD)
        self.until((self.root / "counted").exists)
        before = self.asked_about()
        self.child(self.two, "run", code=FAST)
        self.until(lambda: self.two.m.runners.lives(self.two.m.ME))
        time.sleep(1)
        self.assertEqual(self.asked_about(), before)
        (self.root / "go").touch()
        self.until(lambda: self.asked_about()[1] > before[1] + 1)
        self.assertEqual((len(self.one.starts()), self.two.starts()), (1, []))

    def asked_about(self):
        return [len(project.calls("run", "list")) for project in (self.one, self.two)]

    def test_two_live_programs_stay_within_the_limit_and_apart(self):
        for project in (self.one, self.two):
            for commit in (A, B):
                for suite in (LARGE, SMALL):
                    project.m.ask(commit, suite, "job-7")
        children = [self.child(one, "run", code=FAST) for one in (self.one, self.two)]
        ended = {self.one.name: 0, self.two.name: 0}

        def all_ended():
            self.assertEqual([child.poll() for child in children], [None, None])
            used = 0
            for project in (self.one, self.two):
                live = [
                    n for n, run in project.world()["runs"].items() if run["status"] == "queued"
                ]
                sizes = [run["displayTitle"].split()[1] for run in project.world()["runs"].values()]
                used += sum(project.m.SUITES[sizes[int(n) - 500]] for n in live)
            self.assertLessEqual(used, 16)
            for project in (self.one, self.two):
                self.end_one(project, ended)
            return min(ended.values()) >= 4

        self.until(all_ended)
        self.assertEqual(ended, {"large": 4, "small": 4})
        self.until(lambda: self.one.inbox(7).count("PASSED") == 4)
        self.until(lambda: self.two.inbox(7).count("PASSED") == 4)
        self.assertEqual([child.poll() for child in children], [None, None])

    def end_one(self, project, ended):
        """End the oldest live run of a project, as GitHub would, beside the live programs."""
        with (self.root / "gh.lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            live = [n for n, run in project.world()["runs"].items() if run["status"] == "queued"]
            if live:
                project.end(live[0])
                ended[project.name] += 1

    def test_a_run_that_github_does_not_show_yet(self):
        self.one.set(late=True)
        self.one.m.ask(A, LARGE, "lead")
        self.two.m.ask(A, SMALL, "lead")
        self.quiet(self.one)
        self.assertIn("16 of 16", self.quiet(self.two))
        self.assertEqual(self.two.starts(), [])

    def test_a_start_without_an_answer_counts_until_it_is_found_and_once(self):
        self.one.set(late=True, lose=True)
        self.one.m.ask(A, SMALL, "lead")
        with self.assertRaises(self.one.m.Lost):
            self.quiet(self.one)
        self.assertEqual(self.held(self.two), 1)
        self.one.set(hidden=[])
        self.assertEqual(self.held(self.two), 1)
        self.one.set(hidden=["500"])
        self.older(self.one, since=iso(60 * 24))
        self.assertEqual(self.held(self.two), 1)

    def held(self, project):
        return sum(project.m.runners.crowd(project.m.ME, {}).load.held.values())

    def test_a_crash_between_the_record_and_the_start(self):
        """Nobody can tell this from a start whose answer was lost. So it keeps its machines."""
        self.one.m.ask(A, LARGE, "lead")
        child = self.child(self.one, "run", code=CRASH.replace("AFTER", "pass"))
        self.assertEqual(child.wait(PATIENCE), 9)
        self.assertTrue(self.one.queue()["asked"][0]["request"])
        self.two.m.ask(A, SMALL, "lead")
        self.assertIn("16 of 16", self.quiet(self.two))
        self.older(self.one, since=iso(60 * 24))
        self.assertIn("16 of 16", self.quiet(self.two))
        self.quiet(self.one)
        self.assertEqual(self.total(), 0)

    def test_a_crash_after_the_start_and_before_its_number_is_known(self):
        self.one.m.ask(A, LARGE, "lead")
        child = self.child(self.one, "run", code=CRASH.replace("AFTER", "real(*words)"))
        self.assertEqual(child.wait(PATIENCE), 9)
        self.two.m.ask(A, SMALL, "lead")
        self.assertIn("16 of 16", self.quiet(self.two))
        self.one.fresh()
        self.quiet(self.one)
        self.assertEqual((self.total(), self.one.queue()["asked"][0]["run"]), (1, 500))

    def test_runs_of_the_merge_program_count_before_github_shows_them(self):
        request = {"request": "f" * 16, "run": 0, "missed": 0, "ended": False}
        for change, runs, count in (
            ({}, {}, 1),
            ({"run": 7}, {}, 1),
            ({"run": 7}, {7: "long-checks build " + B}, 1),
            ({}, {7: f"long-checks build {B} {'f' * 16}"}, 1),
            ({}, {7: "long-checks build " + B}, 2),
            ({"run": 7, "ended": True}, {}, 0),
        ):
            with self.subTest(change=change, runs=runs):
                self.one.set(runs={})
                for number, title in runs.items():
                    self.one.runs(number, title)
                table = {"trains": {}, "requests": {B: request | change}}
                (self.one.home / "train.json").write_text(json.dumps(table))
                self.assertEqual(self.held(self.two), count)

    def test_a_run_of_unknown_size_counts_as_all(self):
        self.one.runs(7, "something else")
        self.assertEqual(self.held(self.two), 16)

    def test_another_owner_has_other_machines(self):
        other = self.add("far", owner="else")
        near = self.add("near", owner="OWN")
        other.runs(7, "long-checks slow-a " + A)
        self.assertEqual(self.held(self.two), 0)
        near.runs(7, "long-checks build " + A)
        self.assertEqual(self.held(self.two), 1)
        self.assertEqual(other.calls(), [])


class Limit(Two):
    def test_the_number_of_the_list(self):
        self.write_list("[github]\nmachines = 3\n")
        with self.assertRaisesRegex(self.m.Refused, "at most 2 machines"):
            self.one.m.ask(A, LARGE, "lead")
        self.one.m.ask(A, SMALL, "lead")
        self.two.m.ask(A, SMALL, "lead")
        third = self.add("third")
        self.write_list("[github]\nmachines = 3\n")
        third.m.ask(A, SMALL, "lead")
        for project in (self.one, self.two, third):
            self.quiet(project)
        self.assertEqual((self.total(), third.starts()), (2, []))

    def test_a_lower_limit_ends_what_can_never_start(self):
        self.one.m.ask(A, LARGE, "job-7")
        self.live(self.one)
        self.write_list("[github]\nmachines = 3\n")
        self.two.m.ask(A, SMALL, "lead")
        self.quiet(self.two)
        self.assertEqual(self.two.starts(), [[A, SMALL]])
        self.quiet(self.one)
        self.assertIn("not started: it needs 16 machines, and the limit is 2", self.one.inbox(7))

    def test_a_wrong_number_is_refused(self):
        for number in ("0", "1", "1.5", "true", '"16"', "-1"):
            self.write_list(f"[github]\nmachines = {number}\n")
            code, _, said = self.one.call("ask", A, SMALL, "lead")
            self.assertEqual((number, code), (number, 1))
            self.assertIn("github.machines must be", said)
        self.write_list("[github]\nmachine = 3\n")
        self.assertIn("unknown key: github.machine", self.one.call("ask", A, SMALL, "lead")[2])

    def test_a_broken_list_stops_the_starts_and_not_the_program(self):
        self.one.m.ask(A, SMALL, "lead")
        self.list.write_text("[[projects")
        with self.assertRaisesRegex(self.m.Lost, "cannot read the settings"):
            self.quiet(self.one)
        self.write_list()
        self.quiet(self.one)
        self.assertEqual(self.total(), 1)

    def test_only_a_listed_project_runs(self):
        far = self.add("far", listed=False)
        # A missed refusal must stop at the lock instead of entering the loop.
        self.live(far)
        code, _, said = far.call("run")
        self.assertEqual(code, 1)
        self.assertIn("lists no project with the settings", said)
        self.list.unlink()
        code, _, said = far.call("run")
        self.assertEqual(code, 1)
        self.assertIn("REFUSED: cannot read the settings", said)

    def test_a_trial_of_new_code_refuses_a_project_that_is_not_listed(self):
        script, far = f"{HERE}/hosted.py", self.add("far", listed=False)
        for project, why in ((self.one, ""), (far, "lists no project with the settings")):
            with mock.patch.dict(os.environ, {"FACTORY_SETTINGS": str(project.settings)}):
                said = own_code.trial(script, str(Path(HERE).parent), ["run"])
            self.assertIn(why, said)
            self.assertEqual(bool(why), bool(said), said)


class Silent(Two):
    """The other project cannot be asked."""

    def test_unknown_counts_as_all(self):
        self.one.set(down=True)
        self.two.m.ask(A, SMALL, "lead")
        said = self.quiet(self.two)
        self.assertIn("large cannot be asked, its last runs are unknown", said)
        self.assertIn("count as 16 machines", said)
        self.assertEqual(self.two.starts(), [])

    def test_the_last_known_runs_count(self):
        self.one.runs(7, "long-checks build " + B)
        self.two.m.ask(A, SMALL, "lead")
        self.quiet(self.two)
        self.two.end()
        self.one.set(gone=True, workflow=False)
        self.two.m.ask(A, LARGE, "lead")
        said = self.quiet(self.two)
        self.assertIn("count as 1 machines", said)
        self.assertIn("needs 16 machines, 1 of 16", said)
        self.two.m.ask(B, SMALL, "lead")
        self.quiet(self.two)
        self.assertEqual(self.two.starts(), [[A, SMALL], [B, SMALL]])

    def test_a_start_since_the_last_answer_counts(self):
        seen = {}
        self.two.m.runners.crowd(self.two.m.ME, seen)
        self.one.m.ask(A, LARGE, "lead")
        self.quiet(self.one)
        self.one.set(down=True)
        others = self.two.m.runners.crowd(self.two.m.ME, seen)
        self.assertEqual(sum(others.load.held.values()), 16)

    def test_the_lead_is_told_once_after_ten_times(self):
        self.one.set(down=True)
        self.two.m.ask(A, SMALL, "lead")
        for times in range(1, 13):
            self.quiet(self.two)
            told = self.two.goal().count("NEEDS LEAD hosted: 10 times in a row: large cannot")
            self.assertEqual(told, int(times >= 10))
        self.assertEqual(self.one.goal(), "")

    def test_broken_settings_and_an_entry_without_settings(self):
        text = self.one.settings.read_text()
        self.two.m.ask(A, SMALL, "lead")
        for spoil in (
            lambda: self.one.settings.write_text("repository"),
            self.one.settings.unlink,
            lambda: self.list.write_text(self.list.read_text().replace("settings", "place", 1)),
            lambda: self.list.write_text(self.list.read_text().replace(str(self.root), "x", 1)),
        ):
            spoil()
            said = self.quiet(self.two)
            self.assertIn("large cannot be asked", said)
            self.assertEqual(self.two.starts(), [])
            self.one.settings.write_text(text)
            self.write_list('first = "large"\n[queue]\nslots = 4\n' + SIXTEEN)
        self.one.runs(7, "long-checks build " + B)
        self.quiet(self.two)
        self.one.settings.unlink()
        others = self.look(self.two)
        self.assertEqual(sum(others.load.held.values()), 1)

    def test_a_broken_work_suite_does_not_stop_either_peer(self):
        third = self.add("third")
        original = third.settings.read_text()
        third.settings.write_text(original.replace('suites = ["build"]', "suites = []"))
        for peer in (self.one, self.two):
            with self.subTest(peer=peer.name):
                peer.m.ask(A, SMALL, "lead")
                seen = peer.home / "hosted-seen.json"
                seen.write_text(json.dumps({"third": {"missed": 9}}))
                said = self.quiet(peer)
                self.assertIn("third cannot be asked", said)
                self.assertIn("count as 16 machines", said)
                self.assertIn("10 times in a row: third", peer.goal())
                self.assertIn("machines.needs", peer.goal())
                self.assertEqual(peer.starts(), [])
        third.settings.write_text(original)
        for peer in (self.one, self.two):
            self.quiet(peer)
            self.assertEqual(peer.starts(), [[A, SMALL]])

    def test_a_workflow_that_is_not_there_yet_has_no_runs(self):
        self.one.set(workflow=False)
        self.assertEqual(self.look(self.two), (16, ({}, set()), [], {}, True))
        self.one.set(gone=True)
        self.assertEqual(self.two.m.runners.crowd(self.two.m.ME, {}).load.held, {"large": 16})

    def test_a_silent_project_keeps_no_room(self):
        self.one.m.ask(A, LARGE, "lead")
        self.live(self.one)
        self.look(self.two)
        self.one.set(gone=True, workflow=False)
        self.two.m.ask(A, SMALL, "lead")
        self.quiet(self.two)
        self.assertEqual(self.two.starts(), [[A, SMALL]])

    def test_nothing_starts_while_an_answer_is_missing(self):
        """GitHub says that there are more rows than it lists, or does not answer."""
        self.one.set(short=7)
        self.one.m.ask(A, SMALL, "lead")
        self.two.m.ask(A, SMALL, "lead")
        self.look(self.two)
        for change in ({"short": 7}, {"down": True, "short": 0}):
            with self.subTest(change=change):
                self.one.set(short=0, down=False)
                self.assertEqual(self.look(self.two).load.held, {})
                self.one.set(**change)
                said = self.quiet(self.two)
                self.assertIn("waits: GitHub did not say everything that runs: large", said)
                self.assertEqual(self.total(), 0)
        self.one.set(down=False, short=7)
        with self.assertRaisesRegex(self.m.Lost, "GitHub listed 0 of 7 rows"):
            self.quiet(self.one)
        self.assertEqual(self.total(), 0)
        self.one.set(short=0)
        self.quiet(self.two)
        self.assertEqual(self.total(), 1)


class Fair(Two):
    def test_an_ended_run_takes_nothing_from_the_others(self):
        """A large run passed the one that waits and ended. A small one may use its machines."""
        self.write_list("")
        self.live(self.one)
        self.one.m.ask(A, LARGE, "lead")
        self.two.runs(7, f"long-checks {LARGE} {B}", "completed", createdAt=iso(0))
        self.two.m.ask(A, SMALL, "lead")
        self.quiet(self.two)
        self.assertEqual(self.two.starts(), [[A, SMALL]])

    def test_a_large_run_gets_its_room_although_small_ones_keep_coming(self):
        self.live(self.one)
        self.live(self.two)
        self.two.m.ask(A, SMALL, "lead")
        self.quiet(self.two)
        self.one.m.ask(A, LARGE, "lead")
        self.assertIn("needs 16 machines, 1 of 16", self.quiet(self.one))
        self.two.m.ask(B, SMALL, "lead")
        self.two.end()
        said = self.quiet(self.two)
        self.assertIn("needs 1 machines, and 16 of 16 are kept for a run before it", said)
        self.quiet(self.one)
        self.assertEqual((self.one.starts(), len(self.two.starts())), ([[A, LARGE]], 1))

    def test_a_large_run_does_not_stop_what_fits_beside_it(self):
        self.live(self.one)
        self.write_list("[github]\nmachines = 18\n")
        self.one.m.ask(A, LARGE, "lead")
        self.two.m.ask(A, SMALL, "lead")
        self.quiet(self.two)
        self.assertEqual(self.two.starts(), [[A, SMALL]])

    def test_two_small_runs_go_side_by_side(self):
        self.live(self.one)
        self.one.m.ask(A, SMALL, "lead")
        self.two.m.ask(A, SMALL, "lead")
        self.quiet(self.two)
        self.assertEqual(self.two.starts(), [[A, SMALL]])

    def test_nobody_is_overtaken_forever(self):
        """Three always wait. Each new request of the first is critical."""
        third = self.add("third")
        everyone = [self.one, self.two, third]
        for project in everyone:
            self.live(project)
        order = []
        for number in range(4):
            for project in everyone:
                table = project.queue()
                if not any(entry["state"] == "waiting" for entry in table["asked"]):
                    commit = A if number % 2 else B
                    project.set(exists=[A, B])
                    self.forget_passes(project)
                    project.m.ask(commit, LARGE, "lead", project is self.one)
            for project in everyone:
                before = len(project.starts())
                self.quiet(project)
                if len(project.starts()) > before:
                    order.append(project.name)
                    project.end(499 + len(project.starts()))
                    self.quiet(project)
        self.assertGreaterEqual(len(order), 9)
        for place in range(len(order) - 2):
            self.assertEqual(len(set(order[place : place + 3])), 3, order)

    @staticmethod
    def forget_passes(project):
        """Keep the turn and let the same commit run again."""
        rows = [row | {"passed": False} for row in project.results()]
        (project.home / "hosted-results.json").write_text(json.dumps(rows))

    def test_a_merge_train_that_waits_goes_before_every_request(self):
        train = {"asked": 0, "run": None, "commit": B, "waits": iso(1)}
        (self.one.home / "train.json").write_text(json.dumps({"trains": {"next": train}}))
        self.one.m.ask(A, SMALL, "lead")
        self.two.m.ask(A, LARGE, "lead")
        with (self.one.home / "merge.lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            self.quiet(self.one)
            self.assertIn("1 of 16 are kept", self.quiet(self.two))
        self.assertEqual(self.total(), 0)
        self.quiet(self.two)
        self.assertEqual(self.total(), 1)

    def test_many_old_requests_do_not_stop_a_new_one_of_another_project(self):
        self.live(self.one)
        self.live(self.two)
        for commit in (A, B):
            self.one.m.ask(commit, LARGE, "lead")
        self.two.m.ask(A, LARGE, "lead")
        self.quiet(self.one)
        self.one.end()
        self.assertIn("16 of 16 are kept", self.quiet(self.one))
        self.quiet(self.two)
        self.assertEqual((len(self.one.starts()), self.two.starts()), (1, [[A, LARGE]]))

    def test_a_run_of_the_merge_program_is_a_turn(self):
        self.live(self.two)
        self.one.m.ask(A, LARGE, "lead")
        self.two.m.ask(A, LARGE, "lead")
        self.one.runs(7, "long-checks build " + B, "completed")
        self.assertIn("16 of 16 are kept", self.quiet(self.one))
        self.quiet(self.two)
        self.assertEqual((self.one.starts(), self.two.starts()), ([], [[A, LARGE]]))

    def test_critical_goes_first_within_its_project_only(self):
        self.live(self.one)
        self.two.runs(7, "long-checks slow-a " + B)
        self.one.m.ask(A, LARGE, "lead")
        self.two.m.ask(A, LARGE, "lead")
        self.two.m.ask(B, LARGE, "lead", True)
        self.two.runs(7, "long-checks slow-a " + B, "completed")
        self.assertIn("16 of 16 are kept", self.quiet(self.two))
        self.quiet(self.one)
        self.one.end()
        self.quiet(self.one)
        self.quiet(self.two)
        self.assertEqual((self.one.starts(), self.two.starts()), ([[A, LARGE]], [[B, LARGE]]))

    def test_a_suite_that_waited_too_long_goes_before_the_others(self):
        self.one.m.ask(A, LARGE, "lead")
        self.one.m.ask(A, SMALL, "lead")
        first = [entry["suite"] for entry in self.order()]
        self.older(self.one, asked=iso(361))
        self.assertEqual(
            (first, [e["suite"] for e in self.order()]), ([SMALL, LARGE], [LARGE, SMALL])
        )
        self.one.m.ask(B, SMALL, "lead", True)
        self.assertEqual(self.order()[0]["commit"], B)

    def order(self):
        return self.m.runners.in_order(self.one.queue()["asked"], self.m.SUITES)

    def test_a_program_that_does_not_live_keeps_no_room(self):
        self.one.m.ask(A, LARGE, "lead")
        self.live(self.one).close()
        self.two.m.ask(A, SMALL, "lead")
        self.quiet(self.two)
        self.assertEqual(self.two.starts(), [[A, SMALL]])

    def test_a_project_with_its_one_run_keeps_no_room(self):
        self.live(self.one)
        self.one.m.ask(A, SMALL, "lead")
        self.quiet(self.one)
        self.one.m.ask(A, LARGE, "lead")
        for commit in (A, B):
            self.two.m.ask(commit, SMALL, "lead")
            self.quiet(self.two)
            self.two.end(499 + len(self.two.starts()))
            self.quiet(self.two)
        self.assertEqual(self.two.starts(), [[A, SMALL], [B, SMALL]])


class Everything(Two):
    """All jobs that run or wait on GitHub count, not only the long checks."""

    def held(self, project=None):
        return sum(self.look(project or self.two).load.held.values())

    def test_other_jobs_count(self):
        states = ("in_progress", "queued", "pending", "completed", "waiting")
        self.one.ordinary(7, *states)
        self.one.ordinary(8, status="queued")
        self.one.ordinary(9, "completed", status="completed")
        self.assertEqual(self.held(), 4)

    def test_jobs_on_a_second_page_count(self):
        self.one.ordinary(7, *["in_progress"] * 101)
        self.assertEqual(self.held(), 101)

    def test_other_jobs_of_the_project_itself_count(self):
        self.two.ordinary(7, "in_progress")
        self.two.m.ask(A, LARGE, "lead")
        self.assertIn("needs 16 machines, 1 of 16 are in use", self.quiet(self.two))
        self.assertEqual(self.two.starts(), [])

    def test_a_run_that_moves_on_while_it_is_asked_for(self):
        self.one.ordinary(7, status="queued")
        self.one.set(moves=[7])
        self.assertEqual(self.held(), 1)

    def test_a_long_check_counts_with_all_parts_until_they_are_there(self):
        parts = ["in_progress"] * 3 + ["queued"] * 2 + ["completed"] * 11
        plan = {"status": "completed", "name": "Accept the request"}
        for title, jobs, count in (
            (f"long-checks {LARGE} {A}", [], 16),
            (f"long-checks {LARGE} {A}", [plan | {"status": "in_progress"}], 16),
            (f"long-checks {LARGE} {A}", [plan, *self.parts(LARGE, *parts)], 5),
            (f"long-checks {SMALL} {A}", [plan, *self.parts(SMALL, "in_progress")], 1),
            ("something else", [plan | {"status": "in_progress"}], 16),
            ("something else", [plan, *self.parts("else", *parts)], 5),
        ):
            with self.subTest(title=title, jobs=len(jobs)):
                self.one.runs(7, title, jobs=jobs)
                self.assertEqual(self.held(), count)

    def parts(self, suite, *states, of=None):
        """Return a job for each part of a suite, as GitHub lists it."""
        return [
            {"status": state, "name": f"{suite} {part} of {of or len(states)}"}
            for part, state in enumerate(states, 1)
        ]

    def trial(self, *jobs, booked=12, project=None):
        """Let a project have a run of a workflow that is booked with another size."""
        one = project or self.one
        text = re.sub(f"{LARGE} = .*", f"{LARGE} = {booked}", one.settings.read_text())
        one.settings.write_text(text)
        one.runs(7, f"long-checks {LARGE} {A}", jobs=list(jobs))

    def test_a_run_that_shows_all_its_parts_counts_with_its_jobs(self):
        plan = {"status": "completed", "name": "Accept the request"}
        self.trial(plan, *self.parts(LARGE, *["in_progress"] * 3, "queued"))
        self.assertEqual(12 - self.held(), 8)
        join = {"status": "queued", "name": "Every part ran"}
        self.trial(plan, *self.parts(LARGE, *["completed"] * 4), join)
        self.assertEqual(self.held(), 1)

    def test_a_run_whose_later_jobs_are_not_listed_keeps_its_size(self):
        gates = [{"status": "in_progress", "name": name} for name in ("Accept", "Lint", "Build")]
        four = self.parts(LARGE, *["in_progress"] * 4)
        for jobs, booked, count in (
            (gates, 12, 12),
            (gates, 2, 3),
            ([{"status": "completed", "name": "Accept"}, *gates[:2]], 1, 2),
            ([gates[0], *[gate | {"status": "completed"} for gate in gates]], 3, 3),
            (self.parts(LARGE, *["in_progress"] * 4, of=8), 12, 12),
            ([*four[:3], four[0]], 12, 12),
            ([*four, *self.parts("other", "queued", of=3)], 12, 12),
            (self.parts(LARGE, *["completed"] * 4), 12, 12),
        ):
            with self.subTest(jobs=jobs, booked=booked):
                self.trial(*jobs, booked=booked)
                self.assertEqual(self.held(), count)

    def test_parts_of_two_names_are_not_one_complete_matrix(self):
        """Each of the two lacks a part, although the numbers together are complete."""
        names = ("alpha 1 of 2", "beta 2 of 2")
        self.trial(*[{"status": "queued", "name": name} for name in names])
        self.assertEqual(self.held(), 12)

    def test_a_run_keeps_its_size_while_github_gives_no_usable_answer(self):
        """Its jobs were known before, and can be others by now."""
        for trouble in ("down", "short"):
            with self.subTest(trouble=trouble):
                self.trial(*self.parts(LARGE, *["in_progress"] * 4))
                self.assertEqual(self.held(), 4)
                self.one.set(**{trouble: 1})
                self.assertEqual(self.held(), 12)
                self.one.set(**{trouble: 0})
        self.assertEqual(self.held(), 4)
        self.one.settings.unlink()
        self.assertEqual(self.held(), 12)

    def test_two_projects_share_what_a_smaller_run_leaves(self):
        """Of 16 machines 4 are in use, so 12 more fit, and not one after that."""
        self.trial(*self.parts(LARGE, *["in_progress"] * 4))
        text = self.two.settings.read_text()
        self.two.settings.write_text(text.replace(f"{LARGE} = 16", f"{LARGE} = 12"))
        self.two.fresh()
        self.two.m.ask(A, LARGE, "lead")
        self.quiet(self.two)
        self.assertEqual(self.two.starts(), [[A, LARGE]])
        text = self.one.settings.read_text()
        line = 'name = "long-checks"\n'
        self.one.settings.write_text(text.replace(line, f"{line}runs_at_once = 2\n"))
        self.one.fresh()
        self.one.m.ask(B, SMALL, "lead")
        self.assertIn("needs 1 machines, 16 of 16 are in use", self.quiet(self.one))
        self.assertEqual(self.one.starts(), [])

    def test_nineteen_of_twenty_without_the_table(self):
        self.write_list("")
        self.one.ordinary(7, *["in_progress"] * 3)
        self.two.m.ask(A, LARGE, "lead")
        self.quiet(self.two)
        self.assertEqual(self.two.starts(), [[A, LARGE]])
        self.one.m.ask(A, SMALL, "lead")
        said = self.quiet(self.one)
        self.assertIn("needs 1 machines, 19 of 19 are in use, and 1 more stays free", said)

    def test_the_last_known_other_jobs_count(self):
        self.one.ordinary(7, "in_progress", "in_progress")
        self.assertEqual(self.held(), 2)
        self.one.set(down=True)
        self.assertEqual(self.held(), 2)

    def test_a_project_with_its_runs_does_not_ask_the_others(self):
        self.two.m.ask(A, SMALL, "lead")
        self.quiet(self.two)
        before = len(self.one.calls())
        self.two.m.ask(B, SMALL, "lead")
        self.quiet(self.two)
        self.assertEqual(len(self.one.calls()), before)


class First(Two):
    """The list names a project that goes before the others."""

    def setUp(self):
        super().setUp()
        self.write_list('first = "large"\n' + SIXTEEN)
        for project in (self.one, self.two):
            self.live(project)

    def test_it_goes_first_although_it_just_had_its_turn(self):
        for commit in (A, B):
            self.one.m.ask(commit, LARGE, "lead")
        self.two.m.ask(A, LARGE, "lead")
        self.quiet(self.one)
        self.one.end()
        self.assertIn("16 of 16 are kept for a run before it", self.quiet(self.two))
        self.quiet(self.one)
        self.assertEqual((self.one.starts(), self.two.starts()), ([[A, LARGE], [B, LARGE]], []))

    def test_its_line_goes_before_one_that_never_ran(self):
        self.one.runs(7, f"long-checks {SMALL} {B}", "completed")
        self.two.m.ask(A, LARGE, "lead")
        self.one.m.ask(A, SMALL, "lead")
        self.quiet(self.one)
        self.assertEqual(self.one.starts(), [[A, SMALL]])

    def test_the_others_use_what_it_does_not_need(self):
        self.two.m.ask(A, LARGE, "lead")
        self.quiet(self.two)
        self.assertEqual(self.two.starts(), [[A, LARGE]])

    def test_all_that_it_could_start_now_goes_first(self):
        text = self.one.settings.read_text()
        for number, starts in ((1, 1), (2, 0)):
            with self.subTest(runs_at_once=number):
                line = f'name = "long-checks"\nruns_at_once = {number}\n'
                self.one.settings.write_text(text.replace('name = "long-checks"\n', line))
                self.write_list('first = "large"\n[github]\nmachines = 3\n')
                self.one.write_queue({"asked": [], "letters": [], "requests": {}})
                self.one.m.ask(A, "slow-b", "lead")
                self.one.m.ask(A, SMALL, "lead")
                self.two.m.ask(A, SMALL, "lead")
                self.quiet(self.two)
                self.assertEqual(len(self.two.starts()), starts)
                self.two.write_queue({"asked": [], "letters": [], "requests": {}})
                self.two.set(runs={})
                (self.root / "calls").unlink()


class Several(Two):
    """A project may have several long checks at once."""

    def setUp(self):
        super().setUp()
        self.write_list("")
        self.at_once(3)

    def at_once(self, number):
        for project in (self.one, self.two):
            text = re.sub("runs_at_once = .*\n", "", project.settings.read_text())
            line = 'name = "long-checks"\n'
            project.settings.write_text(text.replace(line, f"{line}runs_at_once = {number}\n"))
            project.fresh()

    def ask(self, project, *wishes):
        """Put requests into the list, the oldest first, and let them be some minutes old."""
        for commit, suite, critical in wishes:
            project.m.ask(commit, suite, "lead", critical)
        table = project.queue()
        for minutes, entry in enumerate(reversed(table["asked"]), 1):
            entry["asked"] = iso(minutes)
        project.write_queue(table)

    def test_all_that_fits_starts_in_one_round(self):
        self.ask(self.one, (A, "slow-b", False), (A, SMALL, False), (B, LARGE, False))
        self.quiet(self.one)
        self.assertEqual(self.one.starts(), [[A, "slow-b"], [A, SMALL], [B, LARGE]])
        self.two.m.ask(A, LARGE, "lead")
        self.assertIn("18 of 19 are in use", self.quiet(self.two))

    def test_what_started_in_the_same_round_counts(self):
        self.two.ordinary(7, *["in_progress"] * 3)
        self.ask(self.one, (A, "slow-b", False), (A, SMALL, False), (B, LARGE, False))
        self.assertIn("needs 16 machines, 5 of 19 are in use", self.quiet(self.one))
        self.assertEqual(self.one.starts(), [[A, "slow-b"], [A, SMALL]])

    def test_no_more_than_its_number_and_all_starters_count(self):
        self.one.runs(7, f"long-checks {SMALL} {D}")
        self.ask(self.one, (A, "slow-b", False), (A, SMALL, False), (B, SMALL, False))
        self.quiet(self.one)
        self.assertEqual(self.one.starts(), [[A, "slow-b"], [A, SMALL]])

    def test_a_small_run_passes_a_large_one_only_while_it_leaves_room(self):
        """Small ones may follow each other for ever, and the large one always finds its room."""
        self.live(self.two)
        self.two.ordinary(7, *["in_progress"] * 2)
        self.two.m.ask(A, LARGE, "lead")
        self.older(self.two, asked=iso(400))
        self.one.m.ask(A, "slow-b", "lead")
        self.one.m.ask(A, SMALL, "lead")
        self.assertIn("16 of 19 are kept for a run before it", self.quiet(self.one))
        self.assertEqual(self.one.starts(), [[A, "slow-b"]])
        self.one.end(500)
        self.quiet(self.one)
        self.assertEqual(self.one.starts(), [[A, "slow-b"], [A, SMALL]])
        self.quiet(self.two)
        self.assertEqual(self.two.starts(), [[A, LARGE]])

    def test_nothing_passes_a_large_run_that_has_no_room(self):
        self.two.ordinary(7, *["in_progress"] * 10)
        self.ask(self.one, (A, LARGE, False))
        self.older(self.one, asked=iso(400))
        self.one.m.ask(A, "slow-b", "lead")
        self.assertIn("16 of 19 are kept for a run before it", self.quiet(self.one))
        self.assertEqual(self.one.starts(), [])
        self.two.ordinary(7, *["in_progress"] * 2)
        self.quiet(self.one)
        self.assertEqual(self.one.starts(), [[A, LARGE], [A, "slow-b"]])

    def test_nothing_passes_a_critical_run(self):
        self.two.ordinary(7, *["in_progress"] * 10)
        self.ask(self.one, (A, LARGE, True), (A, SMALL, False))
        self.quiet(self.one)
        self.assertEqual(self.one.starts(), [])
        self.before_it()
        self.assertIn("16 of 19 are kept for a run before it", self.quiet(self.one))
        self.assertEqual(self.one.starts(), [])

    def before_it(self):
        """The machines are nearly free, but a large run of the other project goes first."""
        self.two.ordinary(7, *["in_progress"] * 2)
        self.live(self.two)
        self.two.m.ask(A, LARGE, "lead")
        self.older(self.two, asked=iso(500))

    def test_nothing_takes_the_last_place_from_a_run_that_waits(self):
        self.two.ordinary(7, *["in_progress"] * 10)
        self.at_once(1)
        self.ask(self.one, (A, LARGE, False), (A, SMALL, False))
        self.older(self.one, asked=iso(400))
        self.quiet(self.one)
        self.assertEqual(self.one.starts(), [])
        self.before_it()
        self.assertIn("16 of 19 are kept for a run before it", self.quiet(self.one))
        self.assertEqual(self.one.starts(), [])

    def test_two_projects_take_turns(self):
        """The first has older requests. After its first start it is the turn of the other.

        That holds also while GitHub does not show the start yet.
        """
        self.one.set(late=True)
        self.write_list("[github]\nmachines = 33\n")
        for project in (self.one, self.two):
            self.live(project)
        self.ask(self.one, (A, LARGE, False), (B, LARGE, False))
        self.two.m.ask(A, LARGE, "lead")
        self.assertIn("16 of 32 are kept for a run before it", self.quiet(self.one))
        self.quiet(self.two)
        self.assertEqual((len(self.one.starts()), len(self.two.starts())), (1, 1))

    def test_a_wrong_number_is_refused(self):
        for number in ("0", "true", "1.5"):
            text = self.one.settings.read_text()
            self.one.settings.write_text(re.sub("(runs_at_once) = .*", rf"\1 = {number}", text))
            code, _, said = self.one.call("run")
            self.assertEqual(code, 1)
            self.assertRegex(said, "from 1: runs_at_once|runs_at_once must be a number")


class Stop(Two):
    """`rounds.py stop` ends a program between two rounds, and only that of its project."""

    def rounds(self, project, *words):
        command = [sys.executable, "-B", str(Path(HERE) / "rounds.py")]
        command += ["--settings", str(project.settings), *words]
        run = subprocess.run(command, capture_output=True, text=True, timeout=PATIENCE, check=False)
        return run.returncode, run.stdout, run.stderr

    def test_it_ends_on_request_and_finds_its_runs_again(self):
        # A pending stop must take effect before the program sleeps or starts another round.
        journal = self.root / "request"
        journal.write_text("stop\n")
        with (
            mock.patch.object(self.one.m.rounds, "begin"),
            mock.patch.object(self.one.m.rounds, "JOURNAL", journal),
            mock.patch.object(
                self.one.m, "step", side_effect=[None, AssertionError("second round")]
            ),
            mock.patch.object(time, "sleep", side_effect=AssertionError("slept through stop")),
            self.assertRaises(SystemExit) as end,
        ):
            self.one.m.main_loop()
        self.assertEqual(end.exception.code, 0)
        self.one.m.ask(A, SMALL, "job-7")
        children = [self.child(project, "run") for project in (self.one, self.two)]
        self.until(self.one.starts)
        for project in (self.one, self.two):
            self.until(lambda one=project: list((one.top / "lead/rounds").glob("*.txt")))
        said = self.rounds(self.one)
        self.assertEqual(said, (0, f"LIVE: hosted.py, process {children[0].pid}: current\n", ""))
        code, out, _ = self.rounds(self.one, "stop")
        self.assertEqual((code, children[0].wait(timeout=PATIENCE)), (0, 0))
        self.assertIn(f"ended: hosted.py, process {children[0].pid}\n", out)
        self.assertIsNone(children[1].poll())
        self.one.end()
        self.child(self.one, "run", code=FAST)
        self.until(lambda: "PASSED" in self.one.inbox(7))
        self.assertEqual(self.total(), 1)

    def test_a_look_at_the_lock_does_not_end_a_start(self):
        with (self.one.home / "hosted-run.lock").open("w") as lock:
            fcntl.flock(lock, fcntl.LOCK_SH)
            child = self.child(self.one, "run")
            time.sleep(0.8)
        queue = self.one.home / "hosted-queue.json"
        self.until(lambda: queue.exists() or child.poll() is not None)
        self.assertIsNone(child.poll())


class Private(World):
    """A private repository."""

    def test_it_is_refused(self):
        self.one.set(private=True)
        with self.assertRaisesRegex(self.m.Refused, "private, and GitHub's machines are free only"):
            self.one.m.ask(A, SMALL, "lead")
        self.assertEqual((self.one.starts(), self.one.queue()["asked"]), ([], []))

    def test_a_repository_that_became_private_starts_nothing(self):
        self.one.m.ask(A, SMALL, "job-7")
        self.one.set(private=True)
        self.quiet(self.one)
        self.assertEqual(self.one.starts(), [])
        self.assertIn("not started: the repository is private", self.one.inbox(7))

    def test_it_becomes_private_while_the_branches_are_asked(self):
        self.one.m.ask(A, SMALL, "job-7")
        self.one.set(turns=True)
        self.quiet(self.one)
        self.assertEqual(self.one.starts(), [])
        self.assertIn("not started: the repository is private", self.one.inbox(7))
        order = [call for call in self.one.calls("api") if call[1] == "repos/own/large"]
        self.assertGreaterEqual(len(order), 3)

    def test_an_unclear_answer_starts_nothing(self):
        self.one.m.ask(A, SMALL, "lead")
        self.one.set(private=None)
        with self.assertRaisesRegex(self.m.Lost, "does not say"):
            self.quiet(self.one)
        self.assertEqual(self.one.starts(), [])
        self.assertEqual(self.one.queue()["asked"][0]["state"], "waiting")


class Status(Two):
    """What `hosted.py status` prints."""

    def say(self):
        code, said, trouble = self.two.call("status")
        self.assertEqual((code, trouble), (0, ""))
        return said

    @staticmethod
    def job(waited, status="completed", conclusion="success"):
        """Return a job that got its machine a moment ago, or has none yet."""
        begin = datetime.datetime.now(datetime.UTC).replace(microsecond=0)
        made = begin - datetime.timedelta(seconds=waited)
        times = {"made": made.isoformat()}
        if status != "queued":
            times["startedAt"] = begin.isoformat()
        return {"status": status, "conclusion": conclusion} | times

    def test_who_uses_the_machines(self):
        self.one.runs(7, f"long-checks {SMALL} {A}")
        self.one.ordinary(8, "in_progress", "in_progress", createdAt="2000-01-01T00:00:00Z")
        self.two.m.ask(A, SMALL, "job-7")
        said = self.say()
        self.assertIn("3 of 17 machines in use: 1 by long checks, 2 by others\n", said)
        self.assertIn(f"waiting: long-checks build {A} for job-7\n", said)
        self.assertIn("Ordinary checks today: none\n", said)
        self.assertEqual(self.total(), 0)

    def test_how_long_ordinary_checks_waited_today(self):
        """Those of all projects count. Long checks, skipped jobs and older runs do not."""
        now = {"createdAt": iso(0)}
        self.one.ordinary(7, self.job(2), self.job(4), status="completed", **now)
        self.two.ordinary(8, self.job(130), self.job(900, conclusion="skipped"), **now)
        self.one.ordinary(9, self.job(999), createdAt=iso(60 * 25))
        self.one.runs(10, f"long-checks {SMALL} {A}", jobs=[self.job(999)], **now)
        said = self.say()
        self.assertIn("Ordinary checks today: 3 jobs waited 4 s for a machine in the", said)
        self.assertIn("130 s at most", said)

    def test_a_job_that_still_waits_counts_until_now(self):
        self.one.ordinary(7, self.job(200, "queued"), createdAt=iso(0))
        self.assertRegex(self.say(), "1 jobs waited 2[0-9]{2} s for a machine")

    def test_a_run_that_ended_is_asked_once(self):
        self.one.ordinary(7, self.job(2), status="completed", createdAt=iso(0))
        self.one.ordinary(8, self.job(4), createdAt=iso(0))
        first = self.say()
        self.assertEqual(self.say(), first)
        asked = [call[1].split("?")[0].split("/")[-2] for call in self.one.calls("api")]
        self.assertEqual((asked.count("7"), asked.count("8")), (1, 4))

    def test_github_does_not_answer(self):
        self.two.set(down=True)
        code, _, said = self.two.call("status")
        self.assertEqual(code, 1)
        self.assertIn("GitHub does not answer", said)


class Less(World):
    """Projects that have less than the first one."""

    def without(self, name, *tables, **replace):
        text = SETTINGS
        for table in tables:
            begin = text.index(table)
            end = text.find("\n[", begin + 1)
            text = text[:begin] + (text[end + 1 :] if end > 0 else "")
        for old, new in replace.values():
            self.assertIn(old, text)
            text = text.replace(old, new)
        return self.add(name, text=text)

    def test_no_long_checks(self):
        runs_only = self.without("merges", "[hosted]", "[hosted.suites]")
        nothing = self.without(
            "quiet", "[hosted]", "[hosted.suites]", "[machines]", "[[machines.needs]]"
        )
        for project in (runs_only, nothing):
            for words in (["ask", A, SMALL, "lead"], ["run"]):
                code, _, said = project.call(*words)
                self.assertEqual(code, 1)
                self.assertIn("this project has no long checks", said)
            self.assertEqual(project.calls(), [])
            self.assertEqual(project.call("--paths")[1], f"read {project.settings}\n")
        runs_only.runs(7, "long-checks build " + B)
        self.assertEqual(sum(self.look(self.one).load.held.values()), 16)
        nothing.ordinary(7, "in_progress", "queued")
        self.assertEqual(sum(self.look(self.one).load.held.values()), 18)

    def test_no_dot_and_no_release(self):
        inbox = ('dot_inbox = "{top}/dot-inbox"\n', "")
        plain = self.without("plain", "[dot]", inbox=inbox, release=('release = "main"\n', ""))
        with self.assertRaisesRegex(plain.m.Refused, "FOR must be lead, job-NUMBER$"):
            plain.m.ask(A, SMALL, "ticket-7")
        (plain.drive / "run-7.json").write_text("{}")
        plain.set(branches={"dot/some-topic": A})
        plain.m.ask(A, SMALL, "job-7")
        self.quiet(plain)
        (call,) = plain.calls("workflow", "run")
        self.assertEqual(call[call.index("--ref") + 1], "next")
        plain.end()
        self.quiet(plain)
        self.assertIn("PASSED", plain.inbox(7))
        self.assertEqual(plain.goal(), "")

    def test_the_word_of_the_threads(self):
        other = self.add("words", word="Work-Item")
        other.m.ask(A, SMALL, "work-item-7")
        with self.assertRaises(other.m.Refused):
            other.m.ask(A, SMALL, "job-7")
        self.quiet(other)
        other.end()
        self.quiet(other)
        self.assertIn("PASSED", other.inbox(7))

    def test_settings_that_do_not_fit_together(self):
        self.live(self.one)
        text = self.one.settings.read_text()
        for old, new, why in (
            ("dot_inbox", "box", "[dot] needs paths.dot_inbox"),
            ("[machines]", "[elsewhere]", "[hosted] needs the workflow under [machines]"),
            ('"Job"', '"Ticket"', "another word than lead and ticket"),
            ("build = 1", "build = 0", "needs whole numbers from 1: build"),
            ("build = 1", "build = 1.5", "needs whole numbers from 1: build"),
            ('name = "long-checks"', 'title = "x"', "missing key: hosted.name"),
            ('name = "long-checks"', 'name = "x"\nminutes = 3', "unknown key: hosted.minutes"),
            (
                "[hosted.suites]",
                "private_minutes = 9\n[hosted.suites]",
                "unknown key: hosted.private_minutes",
            ),
        ):
            with self.subTest(why=why):
                changed = text.replace(old, new)
                if old == "[machines]":
                    changed = changed.replace("[[machines.needs]]", "[[elsewhere.needs]]")
                self.one.settings.write_text(changed)
                code, _, said = self.one.call("run")
                self.assertEqual(code, 1)
                self.assertIn(why, said)

    def test_the_paths_and_nothing_else(self):
        def files():
            return {path: path.stat().st_mtime_ns for path in self.root.rglob("*")}

        before = files()
        code, said, _ = self.one.call("--paths")
        names = "queue.json queue.json.new queue.lock results.json results.json.new run.lock"
        more = "seen.json seen.json.new waits.json waits.json.new"
        state = [f"hosted-{name}" for name in f"{names} {more}".split()]
        top = self.one.top
        reads = [self.one.settings, top / "drive", top / "dot-inbox", self.list]
        reads.append(self.one.home / "train.json")
        writes = [*(self.one.home / name for name in [*state, "inbox"]), top / "goal.md"]
        writes += [
            top / "goal.md.new",
            top / "drive",
            self.root / "github.lock",
            top / "lead/rounds",
        ]
        rows = [*(f"read {path}" for path in reads), *(f"write {path}" for path in writes)]
        self.assertEqual((code, said.splitlines()), (0, sorted(rows)))
        self.assertEqual(files(), before)

    def test_the_list_has_a_fixed_place(self):
        environment = {k: v for k, v in os.environ.items() if k != "FACTORY_MACHINE"}
        command = [str(Path(HERE) / "hosted.py"), "--settings", str(self.one.settings), "--paths"]
        said = subprocess.run(
            ["python3", "-B", *command],
            env=environment | {"HOME": "/made-up"},
            capture_output=True,
            text=True,
            check=True,
        ).stdout
        self.assertIn("read /made-up/.config/shoestring-factory/machine.toml\n", said)
        self.assertIn("write /made-up/.config/shoestring-factory/github.lock\n", said)


class Workflow(unittest.TestCase):
    def test_the_example_does_what_the_program_needs(self):
        text = (Path(HERE) / "long-checks.yml").read_text()
        name = (
            "run-name: long-checks ${{ inputs.suite }} ${{ inputs.commit }} ${{ inputs.request }}"
        )
        self.assertIn(name, text.splitlines())
        self.assertIn("group: long-checks-${{ inputs.suite }}-${{ inputs.commit }}\n", text)
        jobs = re.split(r"\n  (?=[a-z]+:\n)", text.partition("\njobs:")[2])[1:]
        self.assertTrue(jobs)
        for job in jobs:
            self.assertIn("\n    if: github.event.repository.private == false\n", job)


class Faults(unittest.TestCase):
    def test_each_fault_can_still_be_planted_and_has_its_test(self):
        for name, file, good, bad, part in hosted_faults.FAULTS:
            with self.subTest(fault=name):
                self.assertEqual((Path(HERE) / file).read_text().count(good), 1)
                self.assertNotEqual(good, bad)
                (test,) = unittest.defaultTestLoader.loadTestsFromName(hosted_faults.test_of(part))
                self.assertEqual(test.id(), hosted_faults.test_of(part))


if __name__ == "__main__":
    unittest.main()
