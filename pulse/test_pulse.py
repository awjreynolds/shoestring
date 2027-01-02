"""Tests of the pulse on recorded answers. No test asks GitHub, T3 or the real folders."""

import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import time
import tomllib
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).parent))
import pulse
from loop.git_for_tests import CLONE, INIT

RECORDED = Path(__file__).parent / "recorded"
SETTINGS = """
state = "ROOT/state"
repository = "someone/project"
checkout = "ROOT"
every_minutes = 5
repeat_minutes = 60
lanes = [
  {name = "Claude", kind = "workers", quiet_minutes = 60, fuel = "claudeAgent", instances = ["c1"]},
  {name = "Codex", kind = "workers", quiet_minutes = 60, fuel = "codex", instances = ["c2"]},
  {name = "Dot", kind = "dot", quiet_minutes = 180},
  {name = "Machines", kind = "machines", quiet_minutes = 60},
  {name = "Merge", kind = "merge", quiet_minutes = 120},
  {name = "Programs", kind = "programs", quiet_minutes = 30},
]
programs = [{name = "watcher", minutes = 30}, {name = "alarm", mark = "ROOT/alarm", minutes = 5}]
[threads]
title = '^Part (\\d+)'
queue = "ROOT/queue.json"
started = "ROOT/started.json"
gauge = ["gauge"]
[dot]
labels = ["owner: dot", "ready"]
order = "ROOT/dot/to-dot.md"
named = '#(\\d+)'
folders = ["ROOT/dot"]
files = '^(dot|review)-\\d+\\.json$|^from-dot'
[machines]
workflow = "long-checks.yml"
title = 'long-checks (\\S+) ([0-9a-f]{40})'
approved = "ROOT/approved.json"
run_minutes = 240
main_workflows = {Weekly = 8, Guide = 0}
needs = [{base = "next", suites = ["long-files"], changed = '.*\\.lean'},
         {base = "main", suites = ["slow-b", "slow-c"], changed = '.*'}]
[merge]
base = "next"
branch = 'part-(\\d+)'
[door]
words = "ROOT/words.txt"
"""


def at(clock, day=30):
    return pulse.stamp(f"2026-12-{day}T{clock}:00Z")


class Factory(unittest.TestCase):
    """A folder with the recorded files, and recorded answers in place of every command."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.now = at("05:27")
        self.seen: dict[str, float] = {}
        self.settings = tomllib.loads(SETTINGS.replace("ROOT", folder.name))
        names = ("threads", "fuel", "tickets", "pulls", "long runs", "main runs", "queue")
        self.says = {
            name: json.loads((RECORDED / f"{name.replace(' ', '-')}.json").read_text())
            for name in names
        }
        for row in self.says["threads"]:
            row["projectId"] = "own"
        self.says["changed"] = "Files/A.lean\n"
        self.says["later"] = self.says["ancestors"] = ""
        self.says["here"] = self.says["fetched"] = ""
        self.says["merged"] = f"{at('05:00')}\n"
        self.broken: dict[str, str | Exception] = {}
        self.commands = []
        self.put("queue.json", json.dumps(self.says["queue"]), at("01:00"))
        self.put("started.json", "{}", at("01:00"))
        self.put("approved.json", "{}", at("01:00"))
        self.put("dot/to-dot.md", (RECORDED / "to-dot.md").read_text(), at("04:44"))
        self.put("dot/from-dot.md", "I take ticket 98", at("04:43"))
        self.put("dot/holiday.jpg", "", at("05:20"))
        self.put("alarm", "", at("05:26"))
        patch = mock.patch.object(pulse.subprocess, "run", self.answer)
        patch.start()
        self.addCleanup(patch.stop)

    @staticmethod
    def grant(letter):
        """Return an approval as the merge program writes it."""
        return {"repository": "someone/project", "base": "next", "commit": letter * 40}

    def put(self, name, text, when):
        path = self.root / name
        path.parent.mkdir(exist_ok=True)
        path.write_text(text)
        os.utime(path, (when, when))

    def answer(self, command, **_):
        self.commands.append(command)
        words = " ".join(command)
        parts = {
            "cat-file": "here", "fetch": "fetched", "gh issue list": "tickets", "-w long-checks.yml": "long runs", "-b main": "main runs",
            "gh pr list": "pulls", "t3 thread list": "threads", "gauge": "fuel",
            "...": "changed", "diff": "later", "rev-list": "ancestors", "log -1": "merged",
        }  # fmt: skip
        name = next(name for part, name in parts.items() if part in words)
        fault = next((self.broken[key] for key in self.broken if key in (name, *command)), None)
        if isinstance(fault, Exception):
            raise fault
        if fault is not None:
            return subprocess.CompletedProcess(command, 1, "", fault)
        said = self.says[name]
        if name == "main runs":
            said = [row for row in said if row["name"] == command[command.index("-w") + 1]]
        if "-L" in command:
            said = said[: int(command[command.index("-L") + 1])]
        return subprocess.CompletedProcess(
            command, 0, said if isinstance(said, str) else json.dumps(said), ""
        )

    def lane(self, name):
        lanes = pulse.look(self.settings, self.now, self.now, self.seen)
        return next(lane for lane in lanes if lane["name"] == name)

    def expect(self, name, answer, text=""):
        lane = self.lane(name)
        self.assertEqual(lane["answer"], answer, lane)
        self.assertIn(text, lane["text"])

    def changes(self, clock=None, day=30):
        """One call of `pulse --changes`, as main() does it. The marks of programs stay fresh."""
        if clock:
            self.now = at(clock, day)
        self.put("alarm", "", self.now)
        text, after = pulse.pulse(self.settings, self.now, changes=True)
        if after:
            pulse.save(self.root / "state/pulse.json", after)
        return text

    def pull(self, number):
        return next(pull for pull in self.says["pulls"] if pull["number"] == number)

    def many(self, name, **change):
        """Fill a list up to the limit of one read with copies of its last row, newest first."""
        rows = self.says[name]
        rows[:0] = [rows[-1] | change for _ in range(pulse.LIMIT - len(rows))]

    def threads_end(self):
        for thread in self.says["threads"]:
            thread["status"] = "completed"


class RealCase(Factory):
    def test_three_tickets_that_the_order_does_not_name(self):
        tickets, self.says["tickets"] = self.says["tickets"], []
        self.assertIn("EMPTY Dot: no ticket is open", self.changes("05:20"))
        self.says["tickets"] = tickets
        self.assertEqual(
            self.changes("05:27"), "QUIET Dot: 3 tickets not named in to-dot.md: 1, 2, 3"
        )


class Workers(Factory):
    def test_works(self):
        self.expect("Claude", "WORKS")
        self.expect("Codex", "WORKS")
        self.assertEqual(self.lane("Claude")["last"], at("04:50"))

    def test_quiet_after_an_hour_without_a_step(self):
        self.now = at("06:19")
        self.expect("Claude", "WORKS")
        self.now = at("06:22")
        self.expect("Claude", "QUIET", "11 made no step for 62 min")
        self.expect("Codex", "WORKS")

    def test_input_request_survives_an_unreadable_gauge_or_queue(self):
        self.says["threads"][0]["waitingForInput"] = True
        for source in ("fuel", "queue"):
            with self.subTest(source):
                self.broken = {"fuel": "partial log"} if source == "fuel" else {}
                if source == "queue":
                    self.put("queue.json", "[", self.now)
                lane = self.lane("Claude")
                self.assertEqual(lane["answer"], "QUIET")
                self.assertEqual(lane["running"], 1)
                self.assertIn("11 waits for an answer", lane["text"])
                self.assertIn(source, lane["faults"])
                self.assertIn("partial log" if source == "fuel" else "JSON", lane["text"])

    def test_unknown_fuel_never_suggests_work(self):
        self.threads_end()
        plan = self.says["fuel"]
        plan["states"]["claudeAgent"] = "unknown"
        plan["unread"] = {"claudeAgent": "no independent reading"}
        self.expect("Claude", "UNKNOWN", "no independent reading")
        self.assertNotIn("give it", self.lane("Claude")["text"])

    def test_future_completion_does_not_hide_a_queue_wait(self):
        self.threads_end()
        self.says["threads"] = self.says["threads"][:1]
        self.says["threads"][0]["updatedAt"] = "2027-01-03T05:27:00Z"
        self.put("queue.json", '[{"num": "21", "base": null}]', at("01:00"))
        self.seen["queued 21"] = self.now - 3 * 3600
        self.expect("Claude", "QUIET", "not started: 21")
        self.assertIsNone(self.lane("Claude")["last"])

    def test_quiet_when_a_thread_asks(self):
        self.says["threads"][0]["waitingForInput"] = True
        self.expect("Claude", "QUIET", "11 waits for an answer")

    def test_a_background_task_keeps_a_thread_alive(self):
        self.threads_end()
        self.says["threads"][0]["pendingBackgroundTasks"] = [{"id": "x"}]
        self.expect("Claude", "WORKS")
        self.expect("Codex", "EMPTY")

    def test_numeric_job_matches_dispatch_and_late_waits(self):
        self.threads_end()
        self.put("queue.json", '[{"num": 21, "base": null}]', at("05:00"))
        self.seen = {"queued 21": at("05:00")}
        self.now = at("06:40")
        self.expect("Claude", "QUIET", "not started: 21:")
        self.put("started.json", '{"21": "x"}', at("05:00"))
        self.expect("Claude", "EMPTY")

    def test_mixed_threads_are_unknown(self):
        self.says["threads"][0]["projectId"] = "other"
        self.expect("Claude", "UNKNOWN", "projectId")

    def test_quiet_when_the_queue_does_not_start(self):
        self.threads_end()
        rows = [{"num": "21", "base": None}, {"num": "22", "base": None, "provider": "codex"}]
        self.put("queue.json", json.dumps(rows), at("05:00"))
        self.seen = {"queued 21": at("05:00"), "queued 22": at("05:00")}
        self.expect("Claude", "WORKS")
        self.now = at("06:40")
        self.expect("Claude", "QUIET", "not started: 21:")
        self.expect("Codex", "QUIET", "not started: 22:")
        self.put("started.json", '{"21": "x"}', at("05:00"))
        self.expect("Claude", "EMPTY")

    def test_the_age_of_an_item_is_its_own(self):
        self.threads_end()
        item = {"num": "98", "base": None, "provider": "codex"}
        self.put("queue.json", json.dumps([item]), at("01:00"))
        self.changes("05:27")
        self.put("queue.json", json.dumps([item, item | {"num": "99"}]), at("06:20"))
        self.assertIn("not started: 98: read", self.changes("06:28"))
        self.assertIn("not started: 98, 99: read", self.changes("07:29"))

    def test_empty(self):
        self.threads_end()
        self.expect("Claude", "EMPTY", "fuel normal: give it the next piece")

    def test_at_the_reserve_a_queue_is_no_fault(self):
        self.threads_end()
        self.says["fuel"]["states"]["claudeAgent"] = "reserve"
        self.put("queue.json", '[{"num": "21", "base": null}]', at("01:00"))
        self.now = at("09:00")
        self.expect("Claude", "EMPTY", "wait for the reset")

    def test_a_held_subscription_is_not_told_to_wait_for_the_reset(self):
        self.threads_end()
        self.says["fuel"]["states"]["claudeAgent"] = "reserve"
        self.says["fuel"]["waiting"] = ["claudeAgent"]
        self.expect("Claude", "EMPTY", "fuel on hold")
        text = self.lane("Claude")["text"]
        self.assertNotIn("reset", text)
        # Without the folder the gauge answers for the folder of the reader, another project.
        self.assertIn(f"delegation/fuel.py --folder {self.root}` tells which", text)

    def test_unreadable(self):
        self.broken["threads"] = "no server\n"
        self.expect("Claude", "UNKNOWN", "t3 thread failed: no server")
        self.broken = {"fuel": subprocess.TimeoutExpired("gauge", 6)}
        self.expect("Codex", "UNKNOWN", "gave no answer")
        self.broken = {}
        self.says["threads"] = [{"title": "Part 11: no other field"}]
        self.expect("Claude", "UNKNOWN", "projectId")


class NoDotAndNoMachines(Factory):
    """A project without these two tables has no such lanes, and nothing is asked for them."""

    def setUp(self):
        super().setUp()
        self.settings = {k: v for k, v in self.settings.items() if k not in ("dot", "machines")}
        kinds = ("workers", "merge", "programs")
        self.settings["lanes"] = [x for x in self.settings["lanes"] if x["kind"] in kinds]

    def test_the_other_lanes_are_judged(self):
        whole = pulse.look(self.settings, self.now, self.now, {})
        self.assertEqual([lane["name"] for lane in whole], ["Claude", "Codex", "Merge", "Programs"])
        self.assertNotIn("UNKNOWN", [lane["answer"] for lane in whole], whole)
        asked = [" ".join(command) for command in self.commands]
        self.assertFalse([words for words in asked if "gh issue" in words or "gh run" in words])
        self.assertTrue([words for words in asked if "gh pr list" in words])

    def test_the_approvals_lie_beside_the_queue(self):
        self.put("approved.json", "half", at("01:00"))
        self.expect("Merge", "UNKNOWN")


class Dot(Factory):
    def name_all(self):
        self.put("dot/to-dot.md", "Take **#1**, #2 and #3.", at("05:30"))

    def test_works_when_all_are_named(self):
        self.name_all()
        self.now = at("08:25")
        self.expect("Dot", "WORKS")

    def test_only_the_ticket_that_is_not_named(self):
        self.put("dot/to-dot.md", "Take #1 and #21, then #3.", at("05:30"))
        self.expect("Dot", "QUIET", "1 tickets not named in to-dot.md: 2")

    def test_quiet_when_named_and_no_file_comes(self):
        self.name_all()
        self.now = at("08:30")
        self.expect("Dot", "QUIET", "3 named tickets wait, no file for 3.1 h")
        self.put("dot/dot-1.json", "{}", at("08:00"))
        self.expect("Dot", "WORKS")

    def test_a_list_that_is_cut_is_unknown(self):
        self.name_all()
        self.many("tickets")
        self.expect("Dot", "UNKNOWN", "only the newest 300 tickets were read")

    def test_empty(self):
        self.says["tickets"] = []
        self.expect("Dot", "EMPTY", "write the next one")

    def test_unreadable(self):
        self.broken["tickets"] = "gh: Bad credentials (HTTP 401)"
        self.expect("Dot", "UNKNOWN", "refuses the login")
        self.broken = {}
        (self.root / "dot/to-dot.md").unlink()
        self.expect("Dot", "UNKNOWN", "to-dot.md")

    def test_a_folder_that_hangs(self):
        with (
            mock.patch.object(pulse, "dot_files", lambda _: time.sleep(2)),
            mock.patch.object(pulse, "READ_SECONDS", -0.3),
        ):
            self.expect("Dot", "UNKNOWN", "dot files: no answer")


class Machines(Factory):
    def test_works_while_a_run_is_open(self):
        run = self.says["long runs"][0]
        run["status"], run["conclusion"] = "in_progress", None
        self.expect("Machines", "WORKS")
        self.now = at("08:40")
        self.expect("Machines", "QUIET", "run 901 is open for 4.1 h")

    def test_a_run_in_the_queue_has_the_limit_of_a_start(self):
        for status in ("queued", "waiting", "requested", "pending"):
            self.says["long runs"][1] |= {"status": status, "conclusion": None}
            self.now = at("03:55")
            self.expect("Machines", "WORKS")
            self.now = at("06:27")
            self.expect("Machines", "QUIET", "run 900 waits in the queue for 3.5 h: free a machine")

    def test_a_run_in_the_queue_does_not_start_the_check_of_a_commit(self):
        self.now = at("05:30")
        self.says["long runs"][0] |= {"status": "queued", "conclusion": None}
        self.says["long runs"][0]["created_at"] = "2026-12-30T05:29:00Z"
        self.expect("Machines", "WORKS")
        self.now = at("05:55")
        self.expect("Machines", "QUIET", "no green long-files: its run waits, free a machine")
        self.says["long runs"][0]["status"] = "in_progress"
        self.expect("Machines", "WORKS")

    def test_quick_checks_do_not_reset_the_wait_for_a_long_check(self):
        self.put("approved.json", json.dumps({"71": self.grant("a")}), at("05:00"))
        quick = self.pull(71)["statusCheckRollup"]
        quick[1] |= {"conclusion": "SUCCESS", "completedAt": "2026-12-30T05:20:00Z"}
        self.changes("05:27")
        quick[0]["completedAt"] = "2026-12-30T06:30:00Z"
        self.assertIn("#71 at aaaaaaaaa has no green long-files", self.changes("06:31"))

    def test_an_answer_that_fails_keeps_the_first_time_of_a_commit(self):
        self.says["long runs"][0]["conclusion"] = "failure"
        self.changes("05:27")
        self.broken["pulls"] = "HTTP 502"
        self.changes("05:33")
        self.broken = {}
        self.pull(72)["statusCheckRollup"][1]["completedAt"] = "2026-12-30T06:30:00Z"
        self.assertIn("#72 at bbbbbbbbb", self.changes("06:31"))

    def test_quiet_when_a_finished_commit_has_no_long_check(self):
        self.says["long runs"][0]["conclusion"] = "failure"
        self.expect("Machines", "WORKS")
        self.now = at("05:55")
        self.expect("Machines", "QUIET", "#72 at bbbbbbbbb has no green long-files: start it")
        self.says["changed"] = "docs/page.md\n"
        self.expect("Machines", "EMPTY")

    def test_a_train_is_no_stranger_and_its_members_need_no_own_run(self):
        self.says["long runs"][0]["conclusion"] = "failure"
        self.lane("Machines")
        self.now = at("05:55")
        self.expect("Machines", "QUIET", "#72 at bbbbbbbbb has no green long-files: start it")
        train = self.pull(72) | {
            "number": 90,
            "headRefName": "train/next-1",
            "headRefOid": "e" * 40,
        }
        self.says["pulls"].append(train)
        self.assertNotIn("has no green", self.lane("Machines")["text"])
        self.now = at("23:27")
        self.assertNotIn("#90", self.lane("Merge")["text"])
        train["isCrossRepository"] = True
        self.assertIn("#90", self.lane("Merge")["text"])
        self.assertIn("#72 at bbbbbbbbb has no green", self.lane("Machines")["text"])

    def test_quiet_when_an_approved_commit_has_no_long_check(self):
        self.now = at("06:10")
        self.expect("Machines", "EMPTY")
        self.put("approved.json", json.dumps({"71": self.grant("a")}), at("05:00"))
        self.expect("Machines", "QUIET", "#71 at aaaaaaaaa")

    def test_main_needs_each_suite(self):
        self.pull(72)["baseRefName"] = "main"
        self.now = at("06:10")
        self.expect("Machines", "QUIET", "no green slow-b, slow-c")

    def test_quiet_when_main_is_red_or_its_schedule_stopped(self):
        weekly = self.says["main runs"][1]
        weekly["conclusion"] = "failure"
        self.expect("Machines", "QUIET", "Weekly is red on main since 42.2 h")
        weekly["conclusion"] = "success"
        self.now = at("11:30", 31) + 5 * 86400
        self.expect("Machines", "QUIET", "Weekly did not run on main for 192.2 h")
        self.says["main runs"].remove(weekly)
        self.expect("Machines", "QUIET", "Weekly has no run on main")

    def test_the_newest_run_of_each_workflow_is_asked_by_name(self):
        guide = self.says["main runs"][0]
        self.says["main runs"][:0] = [guide] * 100
        self.expect("Machines", "EMPTY")

    def test_a_cut_list_of_long_runs_is_unknown_without_a_pull_request(self):
        self.says["pulls"] = []
        self.many("long runs")
        self.expect("Machines", "UNKNOWN", "only the newest 300 long runs were read")
        self.says["long runs"].pop()
        self.expect("Machines", "EMPTY")

    def test_only_the_long_runs_of_the_last_days_are_read(self):
        self.lane("Machines")
        command = next(words for words in self.commands if "long-checks.yml" in words)
        self.assertEqual(command[command.index("--created") + 1], ">=2026-12-27")

    def older(self, **change):
        """The run of #72 tested an earlier commit in place of its head."""
        old = "d" * 40
        self.says["long runs"][0] |= {"display_title": f"long-checks long-files {old}"} | change
        self.says["ancestors"] = f"{'b' * 40}\n{old}\n"
        self.now = at("06:10")

    def test_an_older_green_run_counts_when_no_path_that_needs_it_changed(self):
        self.older()
        self.says["later"] = "docs/page.md\n"
        self.expect("Machines", "EMPTY")
        self.says["later"] = "docs/page.md\nFiles/B.lean\n"
        self.expect("Machines", "QUIET", "#72 at bbbbbbbbb")

    def test_an_older_run_of_another_branch_or_a_red_one_does_not_count(self):
        self.older()
        self.says["ancestors"] = f"{'b' * 40}\n"
        self.expect("Machines", "QUIET", "#72 at bbbbbbbbb")
        self.older(conclusion="failure")
        self.expect("Machines", "QUIET", "start it")
        self.older(conclusion=None, status="queued")
        self.expect("Machines", "QUIET", "its run waits")
        self.older(conclusion=None, status="in_progress")
        self.expect("Machines", "WORKS")

    def test_only_runs_of_pull_requests_are_no_evidence_about_main(self):
        self.says["main runs"] = [self.says["main runs"][2]] * 100 + self.says["main runs"][:2]
        self.expect("Machines", "UNKNOWN", "Guide: the newest 100 runs are all of pull requests")

    def test_a_workflow_that_cannot_be_read_hides_no_red_one(self):
        self.says["main runs"][1]["conclusion"] = "failure"
        self.settings["machines"]["main_workflows"] = {"long-checks.yml": 0, "Weekly": 8}
        self.broken["long runs"] = "HTTP 502"
        self.expect("Machines", "UNKNOWN", "HTTP 502")
        self.broken = {"Guide": "could not find any workflows named Guide"}
        self.settings["machines"]["main_workflows"] = {"Guide": 0, "Weekly": 8}
        self.expect("Machines", "QUIET", "Weekly is red")
        self.expect("Machines", "QUIET", "could not find any workflows named Guide")

    def test_a_cut_list_of_long_runs_is_no_evidence_that_one_is_missing(self):
        self.now = at("06:10")
        self.many("long runs", created_at="2026-12-30T04:40:00Z")
        for row in self.says["long runs"]:
            row["conclusion"] = "failure"
        self.says["long runs"][-1]["created_at"] = "2026-12-30T04:31:00Z"
        self.expect("Machines", "UNKNOWN", "only the newest 300 long runs were read")
        self.says["long runs"][0] = self.says["long runs"][0] | {
            "display_title": f"long-checks long-files {'b' * 40}",
            "status": "queued",
        }
        self.expect("Machines", "QUIET", "#72 at bbbbbbbbb")
        self.says["long runs"][0] = self.says["long runs"][1]
        self.says["long runs"][-1]["created_at"] = "2026-12-30T04:29:00Z"
        self.expect("Machines", "QUIET", "#72 at bbbbbbbbb")

    def test_a_commit_that_cannot_be_fetched_is_unknown(self):
        self.now = at("06:10")
        self.says["long runs"] = []
        self.broken = {"cat-file": "Not a valid object name", "fetch": "could not read from remote"}
        self.expect("Machines", "UNKNOWN", "could not read from remote")
        del self.broken["fetch"]
        self.expect("Machines", "QUIET", "#72 at bbbbbbbbb")

    def test_empty(self):
        self.expect("Machines", "EMPTY", "start a long check")

    def test_unreadable(self):
        for name in ("long runs", "main runs", "pulls"):
            self.broken = {name: "error connecting to api.github.com"}
            self.expect("Machines", "UNKNOWN", "error connecting")


class NewBranch(unittest.TestCase):
    """A commit that somebody pushed after the last fetch of the checkout, with the real git."""

    def test_it_is_fetched_and_no_branch_moves(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        origin, here = Path(folder.name) / "origin", Path(folder.name) / "here"

        def git(*words, where=origin):
            names = ["-c", "user.name=x", "-c", "user.email=x"]
            command = ["git", "-C", str(where), *names, *words]
            return subprocess.run(command, check=True, capture_output=True, text=True).stdout

        origin.mkdir()
        git(*INIT, "-q", "-b", "next")
        git("commit", "-q", "--allow-empty", "-m", "one")
        subprocess.run(["git", *CLONE, "-q", str(origin), str(here)], check=True)
        git("switch", "-q", "-c", "work")
        (origin / "Files").mkdir()
        (origin / "Files/A.lean").write_text("x")
        git("add", ".")
        git("commit", "-q", "-m", "two")
        settings = tomllib.loads(SETTINGS.replace("ROOT", folder.name)) | {"checkout": str(here)}
        pull = {"headRefOid": git("rev-parse", "work").strip(), "baseRefName": "next"}
        before = git("for-each-ref", where=here)
        self.assertEqual(pulse.untested(settings, pull, []), (["long-files"], set()))
        self.assertEqual(git("for-each-ref", where=here), before)
        self.assertFalse((here / ".git/FETCH_HEAD").exists())


class Merge(Factory):
    def test_works_within_the_limit(self):
        self.expect("Merge", "WORKS")
        self.assertEqual(self.lane("Merge")["last"], at("05:00"))

    def test_a_future_or_stale_step_moves_neither_lane(self):
        self.says["pulls"] = [self.pull(71)]
        self.pull(71)["statusCheckRollup"][0]["conclusion"] = "FAILURE"
        worker = self.says["threads"][0]
        self.says["threads"] = [worker]
        worker["updatedAt"] = "2027-01-03T09:27:00Z"
        for hours in (0, 24, 48, 96, 99):
            with self.subTest(hours=hours):
                self.now = at("09:27") + hours * 3600
                self.expect(
                    "Claude", "UNKNOWN" if hours < 96 else "WORKS" if hours == 96 else "QUIET"
                )
                self.expect("Merge", "WORKS" if hours == 96 else "QUIET")

    def test_a_worker_counts_while_it_runs_or_when_it_started_in_time(self):
        self.says["pulls"].remove(self.pull(72))
        self.pull(71)["statusCheckRollup"][0]["conclusion"] = "FAILURE"
        self.now = at("09:27")
        worker = self.says["threads"][0]
        worker["updatedAt"] = "2026-12-30T09:25:00Z"
        self.expect("Merge", "WORKS")
        for status in ("queued", "starting", "pending", "preparing"):
            worker |= {"status": status, "createdAt": "2026-12-30T09:25:00Z"}
            self.expect("Merge", "QUIET", "#71 red for 4.5 h: repair it")
        for status in ("completed", "waiting"):
            worker |= {"status": status, "createdAt": "2026-12-30T07:28:00Z"}
            self.expect("Merge", "WORKS")
            worker["createdAt"] = "2026-12-30T07:26:00Z"
            self.expect("Merge", "QUIET", "#71 red")

    def test_a_worker_that_waits_for_an_answer_hides_no_red_pull_request(self):
        self.says["pulls"].remove(self.pull(72))
        self.pull(71)["statusCheckRollup"][0]["conclusion"] = "FAILURE"
        self.now = at("09:27")
        worker = self.says["threads"][0]
        worker |= {"waitingForInput": True, "createdAt": "2026-12-30T09:25:00Z"}
        self.expect("Merge", "QUIET", "#71 red for 4.5 h: repair it")

    def test_a_worker_with_the_number_in_its_title_moves_a_pull_request(self):
        self.now = at("07:15")
        self.says["pulls"].remove(self.pull(71))
        self.expect("Merge", "WORKS")
        self.says["threads"][1]["title"] = "Part 12: review of #7"
        self.expect("Merge", "QUIET", "#72 ready")

    def test_a_report_from_the_future_is_no_progress(self):
        self.threads_end()
        self.now = at("07:15")
        self.says["pulls"].remove(self.pull(72))
        self.put("11-report.md", "", at("07:17"))
        self.expect("Merge", "QUIET", "#71 checks")

    def test_a_new_report_moves_a_pull_request(self):
        self.threads_end()
        self.now = at("07:15")
        self.says["pulls"].remove(self.pull(72))
        self.put("11-report.md", "", at("05:00"))
        self.expect("Merge", "QUIET", "#71 checks")
        self.put("11-report.md", "", at("05:20"))
        self.expect("Merge", "WORKS")

    def test_a_started_long_run_moves_a_pull_request(self):
        self.threads_end()
        self.now = at("07:15")
        self.says["pulls"].remove(self.pull(71))
        run = self.says["long runs"][0]
        run |= {"created_at": "2026-12-30T07:00:00Z", "status": "in_progress"}
        self.expect("Merge", "WORKS")
        run["status"] = "queued"
        self.expect("Merge", "QUIET", "#72 ready")

    def test_a_comment_does_not_make_a_conflict_young(self):
        self.threads_end()
        self.pull(72)["mergeStateStatus"] = "DIRTY"
        self.changes("05:27")
        self.pull(72)["updatedAt"] = "2026-12-30T07:29:00Z"
        self.assertIn("#72 conflict for 2.0 h: join its base", self.changes("07:30"))

    def test_a_conflict_seen_in_the_future_is_seen_again(self):
        self.threads_end()
        self.pull(72)["mergeStateStatus"] = "DIRTY"
        self.changes("05:27", 31)
        self.changes("05:27", 30)
        self.assertIn("#72 conflict for 2.0 h", self.changes("07:30", 30))

    def test_a_list_of_checks_that_goes_missing_in_a_quiet_lane_is_told_at_once(self):
        self.threads_end()
        self.assertIn("#71 checks", self.changes("07:15"))
        self.pull(72)["statusCheckRollup"] = []
        self.assertEqual(self.changes("07:21"), "")
        self.assertIn("#72 has no full list", self.changes("07:27"))

    def test_a_pull_request_without_the_list_of_its_checks_is_unknown(self):
        self.threads_end()
        checks = self.pull(72)["statusCheckRollup"]
        for rows in ([], None, checks[1:] * 50):
            self.pull(72)["statusCheckRollup"] = rows
            self.seen, self.now = {}, at("05:27")
            self.expect("Merge", "WORKS")
            self.assertEqual(self.lane("Merge")["waiting"], 2)
            self.now += 300
            self.expect("Merge", "UNKNOWN", "#72 has no full list of its checks")
        self.now = at("07:15")
        self.expect("Merge", "QUIET", "#71 checks for 2.2 h")
        self.expect("Merge", "QUIET", "#72 has no full list of its checks")

    def test_a_red_pull_request_beyond_the_newest_100(self):
        self.threads_end()
        self.now = at("07:15")
        fresh = self.pull(71) | {"createdAt": "2026-12-30T07:00:00Z", "number": 900}
        red = self.pull(72)
        red["statusCheckRollup"][1]["conclusion"] = "FAILURE"
        self.says["pulls"] = [fresh] * 100 + [red]
        self.expect("Merge", "QUIET", "#72 red for 2.4 h")

    def test_a_list_of_pull_requests_that_is_cut_is_unknown(self):
        self.many("pulls")
        self.expect("Merge", "UNKNOWN", "only the newest 300 pull requests were read")

    def test_quiet_and_what_to_do(self):
        self.threads_end()
        self.now = at("07:15")
        waits = "#72 ready for 2.4 h: review and approve it"
        self.expect("Merge", "QUIET", waits)
        for other in ("a" * 40, self.grant("b") | {"base": "main"}, self.grant("a")):
            self.put("approved.json", json.dumps({"72": other}), at("05:00"))
            self.expect("Merge", "QUIET", waits)
        for own in ("b" * 40, self.grant("b")):
            self.put("approved.json", json.dumps({"72": own}), at("05:00"))
            self.expect("Merge", "QUIET", "#72 approved for 2.4 h: read the log")
        self.pull(72)["mergeStateStatus"] = "DIRTY"
        self.seen = {f"conflict {'b' * 40}": at("05:05")}
        self.expect("Merge", "QUIET", "#72 conflict for 2.2 h: join its base")
        self.pull(72)["statusCheckRollup"][1]["conclusion"] = "FAILURE"
        self.expect("Merge", "QUIET", "#72 red for 2.4 h: repair it")

    def test_no_approval_is_named_while_the_user_allows_no_merge(self):
        self.threads_end()
        self.now = at("07:15")
        self.settings["lead"] = {"folder": str(self.root / "lead")}
        waits = '#72 ready for 2.4 h: review it, then ask by the inbox, see "Merges" in rules.md'
        approve = "#72 ready for 2.4 h: review and approve it"
        self.expect("Merge", "QUIET", approve)
        self.put("lead/grants.md", "merge = false\n", at("05:00"))
        self.expect("Merge", "QUIET", waits)
        self.put("lead/grants.md", "# nothing yet\n", at("05:00"))
        self.expect("Merge", "QUIET", approve)
        mark = {"repository": "someone/project", "checkout": str(self.root)}
        self.put("owner.json", json.dumps(mark), at("05:00"))
        self.expect("Merge", "QUIET", waits)
        self.put("lead/grants.md", "merge = true\n", at("05:00"))
        self.expect("Merge", "QUIET", approve)

    def test_empty(self):
        self.pull(71)["isDraft"] = True
        self.says["pulls"].remove(self.pull(72))
        self.expect("Merge", "EMPTY", "hand over the next finished branch")

    def test_unreadable(self):
        self.broken["pulls"] = "HTTP 502"
        self.expect("Merge", "UNKNOWN", "gh pr failed: HTTP 502")


class Programs(Factory):
    def test_works(self):
        self.expect("Programs", "WORKS")

    def test_quiet_when_a_round_is_late_or_left_no_mark(self):
        self.now = at("05:32")
        self.expect("Programs", "QUIET", "alarm did its last round 6 min ago: start it again")
        (self.root / "alarm").unlink()
        self.expect("Programs", "QUIET", "alarm left no mark")

    def test_the_table_shows_a_watcher_that_stopped_calling(self):
        self.changes("05:27")
        self.now = at("06:00")
        self.put("alarm", "", self.now)
        text, after = pulse.pulse(self.settings, self.now, changes=False)
        self.assertIsNone(after)
        self.assertIn("watcher did its last round 33 min ago", text)
        self.assertIn("Last pulse: 30 Dec 05:27 UTC, 33 min ago", text)

    def test_a_mark_in_the_future_is_no_proof(self):
        self.put("alarm", "", self.now + 59)
        self.expect("Programs", "WORKS")
        self.put("alarm", "", self.now + 86400)
        self.expect("Programs", "UNKNOWN", "alarm has a mark in the future")
        self.assertEqual(self.lane("Programs")["running"], 1)

    def test_empty(self):
        self.settings["programs"] = []
        self.expect("Programs", "EMPTY", "name them")

    def test_unreadable(self):
        self.settings["programs"][1]["mark"] = "a" * 5000
        self.expect("Programs", "UNKNOWN", "File name too long")


class News(Factory):
    def setUp(self):
        super().setUp()
        self.says["tickets"] = []
        self.put("dot/to-dot.md", "Take #1, #2 and #3.", at("05:00"))
        self.says["long runs"][1] |= {"status": "in_progress", "conclusion": None}
        self.says["long runs"][1]["created_at"] = "2026-12-30T05:20:00Z"

    def test_all_well_says_nothing(self):
        self.says["tickets"] = json.loads((RECORDED / "tickets.json").read_text())
        self.assertEqual(self.changes("05:27"), "")

    def test_empty_is_said_once_until_it_changes(self):
        self.assertIn("EMPTY Dot", self.changes("05:27"))
        self.assertEqual(self.changes("05:33"), "")
        self.says["threads"][0]["updatedAt"] = "2026-12-30T07:00:00Z"
        self.says["threads"][1]["updatedAt"] = "2026-12-30T07:00:00Z"
        self.says["threads"][0]["createdAt"] = "2026-12-30T07:00:00Z"
        self.says["threads"][1]["createdAt"] = "2026-12-30T07:00:00Z"
        self.assertEqual(self.changes("07:05"), "")
        self.says["tickets"] = [{"number": 1, "created_at": "2026-12-30T07:10:00Z"}]
        self.assertEqual(self.changes("07:12"), "")
        self.says["tickets"] = []
        self.assertIn("EMPTY Dot", self.changes("07:18"))

    def test_quiet_comes_each_hour_and_at_once_for_something_new(self):
        self.says["tickets"] = [{"number": 7, "created_at": "2026-12-30T05:26:00Z"}]
        self.assertIn("not named in to-dot.md: 7", self.changes("05:27"))
        self.assertEqual(self.changes("05:40"), "")
        self.says["tickets"].append({"number": 8, "created_at": "2026-12-30T05:41:00Z"})
        self.assertIn("not named in to-dot.md: 7, 8", self.changes("05:46"))
        for thread in self.says["threads"][:2]:
            thread["updatedAt"] = "2026-12-30T06:40:00Z"
        self.assertEqual(self.changes("06:40"), "")
        self.assertIn("QUIET Dot", self.changes("06:46"))

    def test_an_answer_that_fails_does_not_repeat_what_was_said(self):
        self.assertIn("EMPTY Dot", self.changes("05:27"))
        self.broken["tickets"] = "HTTP 502"
        self.assertIn("UNKNOWN Dot: gh issue failed: HTTP 502", self.changes("05:33"))
        self.assertEqual(self.changes("05:39"), "")
        self.broken = {}
        self.assertEqual(self.changes("05:45"), "")

    def test_a_call_too_early_asks_nothing(self):
        self.changes("05:27")
        self.assertEqual(sum(command[0] == "gh" for command in self.commands), 5)
        self.commands.clear()
        self.assertEqual(self.changes("05:31"), "")
        self.assertEqual(self.commands, [])

    def test_the_state_file_holds_the_lanes_that_the_table_shows(self):
        self.changes("05:27")
        saved = json.loads((self.root / "state/pulse.json").read_text())
        lanes = pulse.look(self.settings, self.now, self.now, {})
        self.assertEqual(saved["lanes"], lanes)
        self.assertEqual(
            pulse.table(saved["lanes"], None, self.now), pulse.table(lanes, None, self.now)
        )

    def test_a_time_in_the_future_silences_nothing(self):
        self.says["tickets"] = [{"number": 7, "created_at": "2026-12-29T05:26:00Z"}]
        self.says["long runs"][0]["conclusion"] = "failure"
        self.assertIn("QUIET Dot", self.changes("05:27", 31))
        self.assertIn("QUIET Dot", self.changes("05:27", 30))
        self.assertEqual(self.changes("05:33", 30), "")
        self.assertIn("#72 at bbbbbbbbb", self.changes("06:28", 30))
        self.now = at("04:00")
        self.assertIn("No pulse yet", pulse.pulse(self.settings, self.now, changes=False)[0])

    def test_a_damaged_state_file_says_things_again(self):
        self.changes("05:27")
        (self.root / "state/pulse.json").write_text('{"at":')
        self.assertIn("EMPTY Dot", self.changes("05:28"))


class Command(Factory):
    def call(self, *words):
        path = self.root / "factory.toml"
        if not path.exists():
            path.write_text(SETTINGS.replace("ROOT", str(self.root)))
        said = io.StringIO()
        with (
            mock.patch.object(sys, "argv", ["pulse.py", "--settings", str(path), *words]),
            mock.patch.object(pulse.time, "time", lambda: self.now),
            contextlib.redirect_stdout(said),
        ):
            pulse.main()
        return said.getvalue()

    def test_the_table_has_one_line_for_each_lane(self):
        self.broken["pulls"] = "HTTP 502"
        lines = self.call().splitlines()
        self.assertEqual(len(lines), 2 + len(self.settings["lanes"]))
        self.assertEqual(lines[0], "No pulse yet")
        self.assertFalse((self.root / "state").exists())

    def test_a_wrong_key_is_refused_by_name_before_any_source_is_read(self):
        wrong = SETTINGS.replace("ROOT", str(self.root)).replace("checkout =", "chekout =")
        (self.root / "factory.toml").write_text(wrong)
        with self.assertRaisesRegex(SystemExit, "missing key: checkout"):
            self.call()
        self.assertEqual(self.commands, [])

    def write(self, old, new):
        text = SETTINGS.replace("ROOT", str(self.root))
        self.assertIn(old, text)
        (self.root / "factory.toml").write_text(text.replace(old, new))

    def test_the_state_of_another_project_is_neither_read_nor_written(self):
        (self.root / "state").mkdir()
        mark = json.dumps({"repository": "own/other", "checkout": "/other"})
        (self.root / "state/owner.json").write_text(mark)
        self.write("[merge]", "[merge]")
        with self.assertRaisesRegex(SystemExit, "holds the state of own/other"):
            self.call()
        self.assertIn("holds the state of own/other", self.call("--changes"))
        self.assertEqual(self.commands, [])
        self.assertEqual([path.name for path in (self.root / "state").iterdir()], ["owner.json"])

    def test_refused_settings_are_told_at_once_and_each_hour(self):
        self.write("[merge]", '[merge]\nextra = "x"')
        said = self.call("--changes")
        self.assertRegex(said, r"\AREFUSED: .*unknown key: merge\.extra\n\Z")
        self.now += 59 * 60
        self.assertEqual(self.call("--changes"), "")
        self.now += 60
        self.assertEqual(self.call("--changes"), said)
        self.write("[merge]", '[merge]\nother = "x"')
        self.assertIn("merge.other", self.call("--changes"))
        self.now -= 86400
        self.assertIn("merge.other", self.call("--changes"))
        self.assertEqual(self.commands, [])

    def test_the_same_fault_after_a_repair_is_told_at_once(self):
        self.write("[merge]", "[merge")
        self.assertIn("cannot read the settings", self.call("--changes"))
        self.write("[merge]", "[merge]")
        self.assertIn("QUIET Dot", self.call("--changes"))
        self.write("[merge]", "[merge")
        self.assertIn("cannot read the settings", self.call("--changes"))

    def test_a_refusal_that_cannot_be_remembered_is_told_each_time(self):
        self.write("[merge]", "[merge")
        (self.root / "factory.toml.refused").mkdir()
        with contextlib.redirect_stderr(io.StringIO()) as aside:
            for _ in range(2):
                self.assertRegex(self.call("--changes"), r"\AREFUSED: cannot read .*\n\Z")
        self.assertIn("factory.toml.refused cannot be written", aside.getvalue())
        self.assertEqual(
            [path.name for path in self.root.glob("factory.toml.*")], ["factory.toml.refused"]
        )

    def test_a_refusal_that_was_not_printed_is_told_again(self):
        self.write("[merge]", "[merge")
        with (
            mock.patch.object(pulse, "print", side_effect=BrokenPipeError, create=True),
            self.assertRaises(BrokenPipeError),
        ):
            self.call("--changes")
        self.assertIn("cannot read the settings", self.call("--changes"))

    def test_a_state_folder_that_cannot_be_used_is_one_sentence(self):
        for folder in ("alarm", "alarm/below", "locked", "a\\u0000b"):
            with self.subTest(folder):
                self.write(f'state = "{self.root}/state"', f'state = "{self.root}/{folder}"')
                (self.root / "locked").mkdir(mode=0o500, exist_ok=True)
                said = self.call("--changes")
                self.assertRegex(said, r"\A(BROKEN: the pulse stopped|REFUSED): .*\n\Z")
                self.assertTrue(said.rstrip("\n").isprintable(), said)
                self.assertEqual(self.call("--changes"), "")
        self.assertEqual(self.commands, [])

    def test_a_kind_that_is_a_list_is_one_sentence(self):
        self.write('kind = "merge"', 'kind = ["merge"]')
        self.assertRegex(self.call("--changes"), r"\AREFUSED: .*lanes\[5\]\.kind must be .*\n\Z")

    def test_check_without_door(self):
        new = self.root / "new.toml"
        new.write_text(SETTINGS.partition("[door]")[0].replace("ROOT", str(self.root)))
        with mock.patch.object(sys, "argv", ["pulse.py", "--check", str(new)]):
            pulse.main()

    def test_check_judges_a_new_file_and_writes_nothing(self):
        new = self.root / "new.toml"
        good = SETTINGS.replace("ROOT", str(self.root))
        new.write_text(good)
        before = sorted(self.root.rglob("*"))
        said = io.StringIO()
        with (
            mock.patch.object(sys, "argv", ["pulse.py", "--check", str(new)]),
            mock.patch.dict(os.environ),
            contextlib.redirect_stdout(said),
        ):
            os.environ.pop("FACTORY_SETTINGS", None)
            pulse.main()
            self.assertIn("can replace the live settings", said.getvalue())
            for old, key in (("base =", "merge.bse"), ("words =", "door.wrds")):
                new.write_text(good.replace(old, key.split(".")[1] + " ="))
                with self.assertRaisesRegex(SystemExit, f"unknown key: {key}"):
                    pulse.main()
        self.assertEqual(sorted(self.root.rglob("*")), before)
        self.assertEqual(self.commands, [])

    def test_changes_are_remembered(self):
        self.assertIn("QUIET Dot", self.call("--changes"))
        self.now += 600
        self.put("alarm", "", self.now)
        self.assertEqual(self.call("--changes"), "")

    def test_reading_changes_no_file_of_the_factory(self):
        def files():
            return {
                path: (path.stat().st_mtime_ns, path.read_bytes())
                for path in self.root.rglob("*")
                if path.is_file() and path.parent.name != "state"
            }

        self.call()
        before = files()
        self.call("--changes")
        self.assertEqual(files(), before)


if __name__ == "__main__":
    unittest.main()
