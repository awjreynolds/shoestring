"""Start the real stream.py on planted threads, log lines and hosted runs.

Stand-ins: t3, gh, the pulse, and the lines of ps for the dispatcher and the merge program. Each
answers from the project that it is asked for, so a call that names no project gets none. The free
disk is a planted number too.
"""

import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

SOURCE = Path(__file__).resolve().parent
sys.path.append(str(SOURCE.parent / "orchestrator"))
from git_for_tests import INIT
from stand_ins import THREAD, Mac
from world import PATIENCE, Session, is_free, waited_for

A, B = "a" * 40, "b" * 40
PULSE = """import json, os, sys
from pathlib import Path
place = Path(sys.argv[sys.argv.index("--settings") + 1]).parent
facts = json.loads((place / "facts").read_text())
if "pulse.py" in facts["dead"]:
    sys.exit("no answer")
if "--changes" in sys.argv:
    print(facts["pulse"], end="")
    sys.stdout.flush()
    (place / "facts").write_text(json.dumps(facts | {"pulse": "", "kill_by_pulse": False}))
    if facts.get("kill_by_pulse"):
        os.kill(os.getppid(), 9)
"""
# It lies in a file with the name stream.py, because rounds.py knows a program by its name.
START = """import json, os, sys, types
sys.path.insert(0, {code!r})
import stream, stream_tools
stream_tools.install({top!r})
def disk(folder):
    return types.SimpleNamespace(free=json.load(open(f"{{folder}}/facts"))["free"] * 2**30)
stream.watch.disk.shutil.disk_usage = disk
stream.POLL, stream.HEALTH_SECONDS, stream.PATIENCE = 0.05, 0, {patience}
def at(point):
    if point and point == {kill!r}:
        os.kill(os.getpid(), 9)
    if point and {kill!r} == f"its session, {{point}}":
        session = os.getppid()
        os.kill(session, 9)
        while os.getppid() == session:
            stream_tools.time.sleep(0.01)
save, look, hosted = stream.Watcher.save, stream.Watcher.look, stream.Watcher.hosted
def saving(self):
    found = bool(self.place["outbox"])
    at("found" if found else self.told and "printed")
    self.told = found
    save(self)
def looking(self):
    at("before the first look")
    assert {kill!r} != "local only", "the inbox check asked T3"
    look(self)
def asking(self):
    hosted(self)
    at("after the first runs")
stream.Watcher.told, stream.Watcher.save = False, saving
question = stream.watch.open_hosted
def questioned():
    assert {kill!r} != "local only", "the inbox check asked GitHub"
    at("asked")
    return question()
stream.watch.open_hosted = questioned
stream.Watcher.look, stream.Watcher.hosted = looking, asking
write = stream.write
def writing(path, table):
    write(path, table)
    at("kept" if table.get("outbox") else "")
stream.write = writing
if {slow!r}:
    stream_tools.overlap(stream)
rest = stream.rounds.rest
def counted(seconds):
    with open({here!r} + "/looks", "a") as out:
        print("look", file=out)
    rest(seconds)
stream.rounds.rest = counted
def durable(text, **more):
    rows = json.loads(stream.PLACE.read_text())["outbox"]
    kept = [row if isinstance(row, str) else row[-1] for row in rows]
    assert kept and text.startswith("\\n".join(kept)), "printed before it was kept"
    print(text, **more)
    if {kill!r} == "stop after delivery":
        assert "stop" not in stream.rounds.JOURNAL.read_text(), "polled after stop"
        with stream.rounds.JOURNAL.open("a") as out:
            print("stop", file=out)
stream.print = durable
if {kill!r} == "stop after delivery":
    sys.argv.remove("--once")
    stream.Watcher.pulse = lambda self: self.tell("pulse refused")
stream.rounds.LOOK = {look}
if __name__ == "__main__":
    stream.main()
"""
# New code that holds still in the process that starts itself anew, until `go` is there.
HOLDS = """
import os, time
from pathlib import Path
if os.getpid() == {pid}:
    Path({here!r}, "there").touch()
    while not Path({here!r}, "go").exists():
        time.sleep(0.01)
"""
# The least that a project needs. FULL adds what a project can have besides.
SMALL = """repository = "own/{name}"
checkout = "{root}"
[threads]
word = "{word}"
[paths]
folder = "{root}/state"
goal = "{root}/goal.md"
worktrees = "{root}/trees"
[lead]
folder = "{root}/lead"
home = "{root}"
closed = "{root}/slots/CLOSED"
"""
FULL = """closed_for_work = "{root}/slots/WORK"
[[lead.children]]
name = "dispatcher"
command = {dispatch}
[[lead.children]]
name = "merge program"
command = {merge}
[[programs]]
name = "memory alarm"
mark = "{root}/alarm-round"
minutes = 5
[train]
work = "next"
release = "main"
[machines]
workflow = "checks.yml"
"""
HOSTED = """[hosted]
name = "long"
[hosted.suites]
build = 7
"""


def thread(number, status="running", run=1, **more):
    return {
        "title": f"Task {number}: work",
        "projectId": "own",
        "threadId": f"mcp:{number}",
        "status": status,
        "latestRunId": f"r:{run}",
        "updatedAt": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "createdAt": "2026-12-30T00:00:00Z",
    } | more


def ready(number, pull=7, commit=A):
    place = f"PR #{pull} into next, head {commit}"
    return f"- NEEDS LEAD {number}: {place}, required checks green. Report: {number}-report.md"


def hosted(run, end, attempt=1):
    return {
        "databaseId": run,
        "attempt": attempt,
        "displayTitle": "long",
        "status": "completed",
        "conclusion": end,
    }


def ago(minutes):
    """The time so many minutes ago, as GitHub writes it, and 20 seconds more."""
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - 60 * minutes - 20))


def table(rows):
    """A list of GitHub as `gh api --jq` prints it for runners.py."""
    return "\n".join("\t".join(map(str, row)) for row in [("all", len(rows)), *rows])


MERGE_LINE = "- 30 Dec 10:00: NEEDS LEAD merge:"
NO_ROOM = (
    "less than 50 GiB of disk is free, so no heavy build starts: "
    "run loop/garbage.py and make one `delete` ask of the inbox as improve.md says"
)
IDLE = "PROBLEM: no thread is running"
EMPTY = "EMPTY Own: no program is named: name them"
CLEAN = "Folder, branch on GitHub and thread are cleaned up"


def merged(pull):
    return f"{MERGE_LINE} PR {pull} at {A}: MERGED. {CLEAN}. Kept here: the branch task-{pull}"


class Project:
    """One project with its own settings, state, log and answers, on a shared machine."""

    def __init__(self, test, name, word="Task", more=FULL):
        self.test, self.word, self.root = test, word, test.top / name
        self.here, self.goal = self.root / "state", self.root / "goal.md"
        self.gate, self.mark = self.root / "slots/CLOSED", self.root / "alarm-round"
        self.settings = self.root / "factory.toml"
        self.rounds = self.root / "lead/rounds"
        for folder in (self.here, self.rounds):
            folder.mkdir(parents=True)
        after = ["--settings", str(self.settings)]
        self.dispatch = ["python3", "-B", str(test.code / "dispatch.py"), *after]
        self.merge = ["python3", "-B", str(test.code / "merge-when-green.py"), *after, "run"]
        first = 9_000_000 + 10 * len(list(test.top.glob("*/facts")))
        programs = {}
        if more:
            for pid, command in enumerate((self.dispatch, self.merge), first):
                programs[str(pid)] = " ".join(command)
                (self.rounds / f"{pid}.txt").write_text("listens\n")
        self.facts = {
            "dead": [],
            "programs": programs,
            "pulse": "",
            "runs": [],
            "bases": {},
            "threads": [self.thread(1)],
            "pending": 0,
            "free": 50,
        }
        self.settings.write_text(
            (SMALL + more).format(
                name=name,
                root=self.root,
                word=word,
                dispatch=json.dumps(self.dispatch),
                merge=json.dumps(self.merge),
            )
        )
        self.mark.touch()
        self.goal.write_text("- start\n")
        self.world()

    def thread(self, number, *words, **more):
        return thread(number, *words, **more, title=f"{self.word} {number}: work")

    def world(self, *lines, **facts):
        """Change the log and the answers of T3 and GitHub."""
        self.facts |= facts
        new = self.root / "facts.new"
        new.write_text(json.dumps(self.facts))
        os.replace(new, self.root / "facts")
        with self.goal.open("a") as out:
            out.write("".join(f"{line}\n" for line in lines))

    def end_programs(self, *names):
        """Take programs of the loop out of the list of processes."""
        left = self.facts["programs"].items()
        self.world(programs={p: c for p, c in left if not any(name in c for name in names)})

    def start(self, *words, patience=600, kill="", slow=False, look=60):
        folder = Path(tempfile.mkdtemp(dir=self.root))
        text = START.format(
            code=str(self.test.code),
            top=str(self.test.top),
            here=str(self.here),
            patience=patience,
            kill=kill,
            slow=slow,
            look=look,
        )
        (folder / "stream.py").write_text(text)
        return self.test.python(
            folder / "stream.py", "--settings", self.settings, *(words or ["--once"])
        )

    def killed(self, kill="", **facts):
        """A watcher that is killed at a point, and prints nothing before it."""
        self.world(**facts)
        child = self.start(kill=kill)
        said = child.communicate(timeout=PATIENCE)
        self.test.assertEqual((said, child.returncode), (("", ""), -signal.SIGKILL))

    def told(self, child=None, **more):
        """The next event."""
        out, error = (child or self.start(**more)).communicate(timeout=PATIENCE)
        self.test.assertEqual(error, "")
        for block in re.split(r"\n(?! )", out.strip()):
            self.test.assertLessEqual(len(block.splitlines()), 6, block)
        return out

    def looks(self):
        path = self.here / "looks"
        return path.read_text().count("look") if path.exists() else 0

    def looking(self, more=1, **how):
        """A watcher that has looked and waits."""
        before, child, end = self.looks(), self.start(**how), time.time() + PATIENCE
        while child.poll() is None and self.looks() < before + more and time.time() < end:
            time.sleep(0.02)
        return child

    def code(self, child):
        """Return the line that names the code of a run. It differs after a start anew."""
        rows = (self.rounds / f"{child.pid}.txt").read_text().splitlines()
        return next((row for row in rows if row.startswith("code ")), "")

    def silent(self):
        """Nothing wakes the lead in three looks. Then the watcher is killed."""
        before = self.looks()
        child = self.looking(3)
        woke = child.poll() is not None
        child.kill()
        out, error = child.communicate()
        self.test.assertEqual((woke, out, error), (False, "", ""))
        self.test.assertGreaterEqual(self.looks(), before + 3)

    def quiet(self):
        return (self.here / "watch-quiet.log").read_text()

    def journal(self, child):
        path = self.rounds / f"{child.pid}.txt"
        rows = path.read_text().splitlines() if path.exists() else []
        return [row for row in rows if not row.startswith(("run ", "code "))]


class Machine(unittest.TestCase):
    """The factory checkout and the stand-ins, which all projects share."""

    def setUp(self):
        self.top = Path(self.enterContext(tempfile.TemporaryDirectory(prefix="stream-"))).resolve()
        self.code = self.top / "factory/loop"
        for folder in (self.code, self.top / "factory/pulse"):
            folder.mkdir(parents=True)
        for name in (
            "stream.py",
            "stream_tools.py",
            "red_runs.py",
            "runners.py",
            "watch.py",
            "rounds.py",
            "own_code.py",
            "state_owner.py",
            "grants.py",
            "job_rows.py",
        ):
            shutil.copy(SOURCE / name, self.code)
        for name in (
            "disk.py",
            "factory_settings.py",
            "safe_write.py",
            "inbox.py",
            "project_list.py",
            "checkout.py",
        ):
            shutil.copy(SOURCE.parent / name, self.code.parent)
        (self.code / "usage.py").write_text("print('now 5.0% after 1 h')")
        (self.code / "archive.py").write_text("")
        self.pulse().write_text(PULSE)
        self.machine = self.top / "machine.toml"
        self.machine.touch()
        self.enterContext(mock.patch.dict(os.environ, FACTORY_MACHINE=str(self.machine)))

    def until(self, check):
        end = time.time() + PATIENCE
        while not check():
            self.assertLess(time.time(), end, waited_for(check))
            time.sleep(0.02)

    def pulse(self):
        return self.top / "factory/pulse/pulse.py"

    def python(self, *words, **more):
        """Start Python as a person does, from a folder that belongs to no project."""
        env = {key: value for key, value in os.environ.items() if key != "FACTORY_SETTINGS"}
        child = subprocess.Popen(
            [sys.executable, "-B", *map(str, words)],
            env=env | more,
            cwd=self.top,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        self.addCleanup(child.communicate)
        self.addCleanup(child.kill)
        return child


class Renamed(Mac):
    def test_finish_sees_each_renamed_run_after_the_watcher_reports_it(self):
        shop = self.project()
        shop.state_page()
        shutil.copy(SOURCE / "stream.py", self.factory / "loop/stream.py")
        (self.factory / "loop/archive.py").write_text("")
        (shop.work / "1-report.md").write_text("Report for the original job.")
        (shop.work / "8-report.md").write_text("Report for a different job.")
        for status, title, entry in (
            ("failed", "Docs cleanup", json.dumps({"threadId": THREAD})),
            ("interrupted", "Job 8: docs", THREAD),
        ):
            with self.subTest(status=status):
                # A successful Finish closes the project until the next preflight.
                code, said = shop.check()
                self.assertEqual(code, 0, said)
                shop.write("dispatched.json", {"1": entry})
                shop.thread(title, status, latestRunId="r2", createdAt="2025-01-01")
                code, said = shop.finish()
                self.assertEqual(code, 1, said)
                self.assertIn("watcher", said)
                code, text = self.call("../loop/stream.py", "--settings", shop.file, "--once")
                self.assertEqual(code, 0, text)
                self.assertIn(f"WORKER {status}: {title}", text)
                self.assertIn("Report for the original job.", text)
                code, said = shop.finish()
                self.assertEqual(code, 0, said)


class Stream(Machine):
    def setUp(self):
        super().setUp()
        self.own = Project(self, "project")
        for name in ("world", "start", "told", "looking", "silent", "quiet", "killed"):
            setattr(self, name, getattr(self.own, name))
        for name in ("root", "here", "goal", "gate", "mark"):
            setattr(self, name, getattr(self.own, name))
        first = self.looking()
        first.kill()
        self.assertEqual(first.communicate(), ("", ""))

    def test_only_new_unread_words_wake_their_own_session(self):
        other = Project(self, "other")
        for project in (self.own, other):
            with self.machine.open("a") as out:
                print(
                    f'[[projects]]\nname = "{project.root.name}"\ncheckout = "{project.root}"',
                    file=out,
                )
                print(f'settings = "{project.settings}"\nslots = 0', file=out)

        def say(*words):
            child = self.python(self.code.parent / "inbox.py", *words)
            out, error = child.communicate(timeout=PATIENCE)
            self.assertEqual(child.returncode, 0, out + error)

        for name in ("project", "other"):
            say(
                "ask",
                name,
                "shop",
                "look",
                "front",
                "--title",
                "Large enough?",
                "--about",
                "The shop",
                "--waiting",
                "The sign",
                "--advice",
                "Larger",
            )
        self.silent()
        say("answer", "other-1", "1", "yes", "--via", "page")
        self.silent()
        say("talk", "project-1", "1", "--via", "page", "--words", "Which shop?")
        text = self.told(kill="local only")
        self.assertIn("project-1", text)
        self.assertNotIn("other-1", text)
        self.assertNotIn("Which shop?", text)
        self.silent()
        say("read", "project-1", "1")
        self.silent()
        say("answer", "project-1", "1", "no", "--via", "page")
        self.assertIn("project-1", self.told())
        self.silent()
        place = self.here / "watch-place.json"
        data = json.loads(place.read_text())
        data["inbox"]["project-1"][1] -= 3600
        place.write_text(json.dumps(data))
        self.assertIn("project-1", self.told())
        say("read", "project-1", "1")
        self.silent()
        self.assertEqual(json.loads(place.read_text())["inbox"], {})

    def test_a_foreign_thread_never_supplies_its_last_message(self):
        self.world(threads=[thread(1, "completed", projectId="other")])
        said = self.told()
        self.assertIn("projectId", said)
        self.assertNotIn("last message", said)
        self.silent()

    def checks(self, result, head=A):
        return {
            "7": {
                "headRefOid": head,
                "statusCheckRollup": [
                    {"name": "Door", "conclusion": result},
                    {"context": "lint", "state": "SUCCESS"},
                ],
            }
        }

    def test_running_survives_restart_and_does_not_hold_another_worker(self):
        other = Project(self, "other")
        other.world(checks=self.checks(""))
        self.world(
            f"- NEEDS LEAD 1: https://github.com/own/other/pull/7 head {A}",
            "- NEEDS LEAD 2: done",
            threads=[thread(1, "completed"), thread(2, "completed")],
        )
        out = self.told()
        self.assertIn("Task 2", out)
        self.assertNotIn("Task 1", out)
        self.silent()
        other.world(checks=self.checks("FAILURE"))
        self.world(threads=[])
        out = self.told()
        self.assertTrue(out.startswith("Checks red: Door"), out)
        self.assertIn("send back to mcp:1", out)
        self.assertNotIn("approve", out)
        self.silent()

    def test_checks_of_the_report_without_a_log_line(self):
        (self.here / "1-report.md").write_text(f"PR #7 head {A}\n")
        self.world(threads=[thread(1, "completed")], checks=self.checks("SUCCESS"))
        self.assertIn("checks green", self.told())

    def test_green_after_a_retry_uses_the_link_in_the_report(self):
        other = Project(self, "other")
        (self.here / "1-report.md").write_text(
            f"Result\nDetails\nhttps://github.com/own/other/pull/7 head {A}\n"
        )
        other.world(checks=self.checks("IN_PROGRESS"))
        self.world(ready(1), threads=[thread(1, "completed"), thread(2)])
        self.silent()
        checks = self.checks("SUCCESS")
        rows = checks["7"]["statusCheckRollup"]
        rows[0]["detailsUrl"] = "/runs/30/job/11"
        rows.append({"name": "Door", "conclusion": "FAILURE", "detailsUrl": "/runs/20/job/10"})
        other.world(checks=checks)
        out = self.told()
        self.assertIn(f"checks green at {A}", out)
        self.assertNotIn("approve", out)
        self.silent()

    def test_a_future_check_wait_is_due_on_restart(self):
        self.check_deadline(86400)

    def test_running_until_thirty_minutes(self):
        self.check_deadline(-1800)
        self.silent()
        self.world(checks=self.checks("SUCCESS"))
        self.assertIn(f"checks green at {A}", self.told())
        self.silent()

    def test_an_outage_after_the_deadline_is_told_once_and_the_end_too(self):
        self.check_deadline(-1800)
        self.world(dead=["gh"])
        self.assertIn("checks unknown", self.told())
        self.silent()
        self.world(dead=[])
        self.silent()
        self.world(dead=["gh"])
        self.silent()
        self.world(dead=[], checks=self.checks("SUCCESS"))
        self.assertIn(f"checks green at {A}", self.told())
        self.silent()

    def test_a_pull_request_that_is_over_ends_the_wait(self):
        for state, late in (("CLOSED", True), ("MERGED", False)):
            with self.subTest(state=state):
                self.setUp()
                if late:
                    self.check_deadline(-1800)
                else:
                    self.world(ready(1), threads=[thread(1, "completed"), thread(2)])
                over = {"7": self.checks("PENDING")["7"] | {"state": state}}
                self.world(checks=over)
                out = self.told()
                self.assertIn(f"the pull request is {state.lower()}, checks not ended: Door", out)
                self.assertNotIn("approve", out)
                self.world(checks=self.checks("SUCCESS"))
                self.silent()

    def check_deadline(self, offset):
        self.world(
            ready(1), threads=[thread(1, "completed"), thread(2)], checks=self.checks("PENDING")
        )
        self.silent()
        path = self.here / "watch-place.json"
        kept = json.loads(path.read_text())
        kept["pending"][0]["since"] += offset
        path.write_text(json.dumps(kept))
        self.world(pulse="tick\n")
        out = self.told()
        self.assertIn("still running: Door", out)
        self.assertNotIn("approve", out)
        self.world(pulse="")

    def test_old_head_and_no_answer(self):
        self.world(ready(1), threads=[thread(1, "completed")], checks=self.checks("SUCCESS", B))
        out = self.told()
        self.assertIn(f"head is not the newest: {B}", out)
        self.assertNotIn("approve", out)
        self.world(ready(2), threads=[thread(2, "completed")], dead=["gh"])
        self.assertIn("checks unknown", self.told())

    def test_nothing_new_is_silent(self):
        self.silent()

    def test_a_long_step_from_the_log_is_cut_and_no_command(self):
        self.told(self.start("--after", "4", "x" * 400))
        self.world(merged(4))
        self.assertTrue(self.told().endswith(f"NEXT: {'x' * 300}\n"))
        self.own.settings.write_text(
            self.own.settings.read_text().replace(f"{self.code}/merge", f"{'/long' * 80}/merge")
        )
        self.world(ready(1), threads=[thread(1, "completed"), thread(2)])
        self.assertTrue(self.told().endswith(f"approve 7 {A} --reviewer THREAD\n"))

    def test_a_worker_is_one_event_after_its_end(self):
        (self.here / "1-report.md").write_text("# The result\n\nIt works.\nMore.\n")
        self.world(ready(1))
        self.silent()
        self.assertIn("told with the end of its thread", self.quiet())
        self.world(threads=[thread(1, "completed"), thread(2)])
        out = self.told()
        self.assertEqual(out.count("WORKER"), 1)
        for part in (
            "completed: Task 1",
            "PR #7",
            A,
            "# The result",
            "It works.",
            f"{self.code}/merge-when-green.py --settings {self.own.settings} approve 7 {A}",
        ):
            self.assertIn(part, out)
        self.assertNotIn("More.", out)
        self.silent()

    def test_several_lines_of_a_worker_are_one_event(self):
        self.world("- NEEDS LEAD 1: half", ready(1), threads=[thread(1, "completed"), thread(2)])
        out = self.told()
        self.assertEqual(out.count("WORKER"), 1)
        self.assertIn("1 earlier lines of 1", out)
        self.silent()

    def test_each_question_survives_a_later_hand_over(self):
        questions = ["- NEEDS LEAD 7: DECIDE hold for review?", "- NEEDS LEAD 7: ask again?"]
        self.world(*questions, ready(7), threads=[thread(7, "completed"), thread(2)])
        out = self.told()
        for line in (*questions, ready(7)):
            self.assertEqual(out.count(line), 1, out)
        self.assertEqual(out.count("WORKER"), 3)
        self.silent()

    def test_two_events_at_once(self):
        self.world(
            ready(1),
            ready(2, 8, B),
            threads=[thread(1, "completed"), thread(2, "completed"), thread(3)],
        )
        out = self.told()
        self.assertEqual((out.count("WORKER"), out.count(A) > 0, out.count(B) > 0), (2, True, True))
        self.silent()

    def test_an_event_between_two_starts(self):
        self.world("- NEEDS LEAD 9: ready")
        self.assertIn("Task 9", self.told())
        self.world(ready(1), threads=[thread(1, "completed"), thread(2)])
        self.assertIn("Task 1:", self.told())
        self.silent()

    def test_a_watcher_killed_while_it_waits(self):
        child = self.looking()
        child.kill()
        child.communicate()
        self.world(ready(1), threads=[thread(1, "completed"), thread(2)])
        self.assertIn("Task 1:", self.told())
        self.silent()

    def test_a_watcher_killed_after_it_printed_repeats_the_event(self):
        self.world(ready(1), threads=[thread(1, "completed"), thread(2)])
        child = self.start(kill="printed")
        self.assertIn("Task 1:", child.communicate(timeout=PATIENCE)[0])
        self.assertEqual(child.returncode, -signal.SIGKILL)
        self.assertIn("Task 1:", self.told())
        self.silent()

    def waits_with_a_held_line(self):
        """Return a watcher that looks at its code all the time and holds back a line of a job."""
        child = self.own.looking(look=0.05)
        self.until(lambda: not self.own.code(child).startswith('code [""'))
        self.world(ready(1), threads=[thread(1), thread(2)])
        self.until(lambda: "new line, told with the end" in self.own.quiet())
        return child

    def hands_over_once(self, said):
        """The event tells the line that was held back, not only that the thread ended."""
        self.assertEqual((said.count("Task 1:"), said.count(f"PR #7 into next, head {A}")), (1, 1))
        self.assertNotIn("WITHOUT a new line", said)

    def test_a_start_anew_in_the_middle_of_the_wait_tells_each_event_once(self):
        child = self.waits_with_a_held_line()
        before = self.own.code(child)
        with (self.code / "grants.py").open("a") as out:
            out.write("# changed\n")
        self.until(lambda: self.own.code(child) not in ("", before))
        self.assertIsNone(child.poll())
        self.world(threads=[thread(1, "completed"), thread(2)])
        self.hands_over_once(self.told(child))
        self.assertEqual(self.own.quiet().count("new line, told with the end"), 1)
        self.silent()

    def test_an_event_that_comes_while_the_new_code_loads_is_told_once(self):
        child = self.waits_with_a_held_line()
        with (self.code / "grants.py").open("a") as out:
            out.write(HOLDS.format(pid=child.pid, here=str(self.here)))
        self.until((self.here / "there").exists)
        self.world(threads=[thread(1, "completed"), thread(2)])
        (self.here / "go").touch()
        self.hands_over_once(self.told(child))
        self.silent()

    def test_a_request_ends_it_between_two_looks_and_without_one_it_waits(self):
        child = self.looking(2)
        self.assertEqual(self.own.journal(child), ["listens"])
        self.assertIsNone(child.poll())
        with (self.root / f"lead/rounds/{child.pid}.txt").open("a") as out:
            out.write("stop\n")
        self.assertEqual(child.communicate(timeout=PATIENCE), ("", ""))
        self.assertEqual(
            (child.returncode, self.own.journal(child)), (0, ["listens", "stop", "ended"])
        )

    def test_a_stop_after_delivery_ends_even_with_constant_output(self):
        child = self.start(kill="stop after delivery")
        self.assertEqual(child.communicate(timeout=PATIENCE), ("pulse refused\n", ""))
        self.assertEqual(child.returncode, 0)
        self.assertEqual(self.own.journal(child), ["listens", "stop", "ended"])
        self.assertEqual(json.loads((self.here / "watch-place.json").read_text())["outbox"], [])

    def test_github_does_not_answer(self):
        self.world(merged(4), dead=["gh"], runs=[hosted(5, "failure")])
        self.silent()
        self.assertIn("no answer, asked again", self.quiet())
        self.world(ready(1), threads=[thread(1, "completed"), thread(2)])
        self.assertIn("Task 1:", self.told())
        self.world(dead=[])
        self.assertIn("HOSTED 5 long: failure", self.told())
        self.silent()

    def test_a_merge_without_a_base_is_told_in_the_end(self):
        self.world(merged(4), dead=["gh"])
        self.assertIn("PR 4", self.told(patience=0))

    def test_a_worker_ends_without_a_report(self):
        self.world(threads=[thread(1, "completed"), thread(2)])
        out = self.told()
        self.assertIn("completed WITHOUT a new line in the log: Task 1", out)
        self.assertIn("last message: I am done.", out)
        self.silent()

    def test_provider_refusal(self):
        folder = self.root / "worker"
        subprocess.run(["git", *INIT, "-q", folder], check=True)
        (folder / "staged").touch()
        subprocess.run(["git", "-C", folder, "add", "staged"], check=True)
        (folder / "new file").touch()
        refusal = (
            "This response cannot be shown as this session was not authenticated "
            "with one of your authorized hardware keys"
        )
        self.world(
            threads=[thread(1, "failed"), thread(2)],
            shown={"worktreePath": str(folder), "lastError": refusal},
        )
        out = self.told()
        for word in ("provider refused", "unchanged to the other provider", "staged", "new file"):
            self.assertIn(word, out)
        self.assertNotIn("start it again", out)

    def test_a_failed_worker_is_told_after_its_hand_over(self):
        self.world(ready(1))
        self.assertIn("running: Task 1", self.told(patience=0))
        self.world(threads=[thread(1, "failed"), thread(2)])
        self.assertIn("failed: Task 1", self.told())

    def test_the_end_after_a_late_hand_over_is_quiet(self):
        self.world(ready(1))
        self.told(patience=0)
        self.world(threads=[thread(1, "completed"), thread(2)])
        self.silent()
        self.assertIn("told already", self.quiet())
        self.world(threads=[thread(1, "completed", 2), thread(2)])
        self.assertIn("Task 1:", self.told())

    def test_a_question_does_not_wait_and_the_end_is_told_too(self):
        self.world("- NEEDS LEAD 1 (question, work goes on): may six tests enter the list?")
        self.assertIn("running: Task 1", self.told())
        self.silent()
        self.world(threads=[thread(1, "completed"), thread(2)])
        self.assertIn("completed", self.told())

    def test_a_waiting_worker_has_not_ended(self):
        self.world(
            ready(1), threads=[thread(1, "completed", pendingBackgroundTasks=[{"taskId": "x"}])]
        )
        self.silent()

    def test_a_line_without_a_dash_is_read(self):
        self.world(
            "NEEDS LEAD 9: ready",
            "- 30 Dec NEEDS LEAD 8: ready",
            "- 30 Dec 10:00: LEAD: 9 NEEDS LEAD 7: old",
        )
        out = self.told()
        self.assertEqual((out.count("Task 9"), out.count("Task 8"), out.count("Task 7")), (1, 1, 0))

    def test_a_half_written_line_waits(self):
        with self.goal.open("a") as out:
            out.write("- NEEDS LEAD 9: rea")
        self.silent()
        self.world("dy")
        self.assertIn("9: ready", self.told())

    def test_merges(self):
        self.world(merged(4))
        self.silent()
        self.assertIn(
            "no named next step waits for it | - 30 Dec 10:00: NEEDS LEAD merge: PR 4", self.quiet()
        )
        self.world("- LEAD: approve #6 after #5 is merged.", merged(5))
        out = self.told()
        self.assertIn("NEXT: - LEAD: approve #6 after #5 is merged.", out)
        self.assertIn("ALSO merged into next: #4", out)
        self.world(merged(8), bases={"8": "main"})
        self.assertIn("take main back", self.told())
        self.world(merged(9).replace(CLEAN, "NOT CLEANED UP: x stays"))
        self.assertIn("NOT CLEANED UP", self.told())
        self.silent()

    def test_no_step_is_named_in_the_state_of_another_project(self):
        mark = {"repository": "own/other", "checkout": str(self.top)}
        (self.here / "owner.json").write_text(json.dumps(mark))
        out, error = self.start("--after", "#4", "start the live run").communicate(timeout=PATIENCE)
        self.assertEqual(out, "")
        self.assertIn("holds the state of own/other", error)
        self.assertFalse((self.here / "watch-steps.json").exists())

    def test_a_named_step(self):
        self.told(self.start("--after", "#4", "start the live run"))
        self.world(merged(4))
        self.assertIn("NEXT: start the live run", self.told())

    def test_two_steps_that_are_named_at_once_are_both_kept(self):
        calls = [self.start("--after", pull, f"step {pull}", slow=True) for pull in ("4", "5")]
        for call in calls:
            self.assertEqual((call.communicate(timeout=PATIENCE), call.returncode), (("", ""), 0))
        self.assertTrue((self.here / "waiting").exists())
        steps = json.loads((self.here / "watch-steps.json").read_text())
        self.assertEqual(steps, {"4": ["step 4"], "5": ["step 5"]})

    def test_only_a_base_of_one_word_gets_the_command_to_approve(self):
        line = ready(1).replace("into next", "into release/v1")
        self.world(line, threads=[thread(1, "completed"), thread(2)])
        out = self.told()
        self.assertIn("into release/v1", out)
        self.assertNotIn("NEXT", out)

    def test_red_checks(self):
        self.world(
            f"- 30 Dec 10:00: NEEDS LEAD merge: PR 4 at {A}, not approved: red",
            "    tests: FAIL a",
            *(f"    tests: FAIL {n}" for n in range(9)),
        )
        out = self.told()
        self.assertIn(A, out)
        self.assertIn("tests: FAIL a", out)
        self.world(f"- 30 Dec 10:00: NEEDS LEAD merge: PR 4 at {A}: the head is now {B}")
        self.assertIn(f"approve 4 {B}", self.told())
        self.world("- 30 Dec 10:00: NEEDS LEAD merge: 3 errors in a row: gh")
        self.silent()
        self.world("- 30 Dec 10:00: NEEDS LEAD merge: stopped after 10 errors: gh")
        self.assertIn("stopped after 10", self.told())

    def test_hosted_poll_after_five_minutes_despite_a_clock_rollback(self):
        code = """import json, sys
from types import SimpleNamespace
sys.path.insert(0, sys.argv.pop(1))
import stream
watcher = stream.Watcher()
for name in ("threads", "log", "ends", "memory", "health", "thread_health", "tidy", "pulse"):
    setattr(watcher, name, lambda: None)
seconds = 0
stream.time = SimpleNamespace(time=lambda: wall, monotonic=lambda: seconds)
wall = 200000
calls = []
runs = {}
stream.watch.hosted = lambda: calls.append(seconds) or runs
stream.log_api = lambda repo, path: json.dumps({"jobs": []})
watcher.look()
stream.name_step("123", "read the failure")
runs["123 1"] = ("build", "failure", "")
wall -= 86400
for seconds in range(60, 301, 60):
    wall += 60
    watcher.look()
print(calls)
print(*watcher.place["outbox"])
"""
        child = self.python("-c", code, self.code, "--settings", self.own.settings)
        out, error = child.communicate(timeout=PATIENCE)
        self.assertEqual((child.returncode, error), (0, ""))
        self.assertIn("[0, 300]", out)
        self.assertIn("HOSTED 123 build: failure", out)
        self.assertIn("NEXT: read the failure", out)

    def test_future_waits_for_a_worker_and_a_merge_are_due_on_restart(self):
        self.world(ready(1), merged(4), dead=["gh"])
        self.silent()
        path = self.here / "watch-place.json"
        saved = json.loads(path.read_text())
        self.assertEqual(len(saved["first"]), 2)
        saved["first"] = dict.fromkeys(saved["first"], time.time() + 86400)
        path.write_text(json.dumps(saved))
        self.world(pulse="tick\n")
        out = self.told()
        self.assertIn("running: Task 1", out)
        self.assertIn("PR 4", out)

    def test_worker_shows_library_error(self):
        log = """##[group]Run tests/example-tests.sh
2026-12-31T18:28:49.3812743Z error: error loading library, libLake_shared.so: cannot open shared object file
example: error: tests failed in Tests.lean (Lean exit 1)
Not compared: the comparison is not built.
##[error]Process completed with exit code 1."""
        checks = self.checks("FAILURE")
        checks["7"]["statusCheckRollup"][0]["detailsUrl"] = (
            "https://github.com/own/project/actions/runs/2/job/8"
        )
        self.world(
            ready(1),
            threads=[thread(1, "completed")],
            checks=checks,
            api={"actions/jobs/8/logs": log},
        )
        out = self.told()
        self.assertIn("libLake_shared.so", out)
        self.assertIn("tests/example-tests.sh", out)
        self.assertNotIn("comparison is not built", out)

    def test_hosted_shows_command_and_cause(self):
        log = """##[group]Run python3 long-checks.py
== bash scripts/check.sh --all
Example.rule: [one, two]
refused in 2 s: one more rule
accepted, but another list than the recorded one: {}
== exit 1 after 28.24 minutes
{
  "commands": [
    {"command": "bash scripts/check.sh --all", "exitCode": 1},
    {"command": "bash scripts/next.sh", "exitCode": null}
  ]
}
##[error]Process completed with exit code 1."""
        jobs = [{"id": 8, "name": "part", "conclusion": "failure"}]
        self.world(
            runs=[hosted(5, "failure")],
            api={
                "actions/runs/5/attempts/1/jobs?per_page=100": json.dumps({"jobs": jobs}),
                "actions/jobs/8/logs": log,
            },
        )
        out = self.told()
        self.assertIn("accepted, but another list than the recorded one", out)
        self.assertIn("bash scripts/check.sh --all", out)
        self.assertNotIn("next.sh", out)

    def test_green_needs_no_log(self):
        self.world(
            ready(1),
            threads=[thread(1, "completed")],
            checks=self.checks("SUCCESS"),
            runs=[hosted(5, "success")],
            no_api=True,
        )
        self.assertIn("checks green", self.told())

    def test_hosted_runs(self):
        (self.here / "train.json").write_text(json.dumps({"runs": {"51111": "7"}}))
        rows = [hosted(51111, "failure"), hosted(52222, "success")]
        self.world(runs=rows)
        self.silent()
        self.assertIn("judges it for #7", self.quiet())
        self.assertIn("green, and no named", self.quiet())
        self.world(
            "- LEAD: approve #6 when long-files 53333 is green.",
            runs=[*rows, hosted(53333, "success")],
        )
        self.assertIn("NEXT: - LEAD: approve #6", self.told())
        self.world(runs=[*rows, hosted(52222, "failure", 2)])
        self.assertIn("52222 long: failure", self.told())

    def test_a_train(self):
        (self.here / "train.json").write_text(
            json.dumps({"runs": {"51111": "90 (train of #3, #1)"}})
        )
        self.world(
            f"{MERGE_LINE} train #3, #1 ends, next changed. "
            "What is still approved waits for a new test",
            runs=[hosted(51111, "failure")],
        )
        self.silent()
        self.assertIn("judges it for #90 (train of #3, #1)", self.quiet())
        self.world(f"{MERGE_LINE} train #3, #1 did not move for 100 minutes: long-files is queued")
        self.assertIn("train #3, #1 did not move", self.told())
        self.world(
            f"{MERGE_LINE} STOPPED: next at a differs from the tested result b of #3, #1. "
            "Nothing is merged until"
        )
        self.assertIn("STOPPED: next", self.told())
        self.silent()

    def test_alarms_are_told_once_until_they_come_again(self):
        gate = self.gate
        gate.parent.mkdir()
        gate.write_text("The disk makes errors.")
        self.assertIn("The disk makes errors", self.told())
        self.silent()
        gate.unlink()
        self.silent()
        gate.write_text("The disk makes errors.")
        self.assertIn("The disk makes errors", self.told())
        gate.unlink()
        (self.code / "usage.py").write_text("print('now 97.5% after 1 h')")
        self.assertIn("allowance", self.told())
        self.mark.unlink()
        self.world(pending=1)
        self.own.end_programs("merge-when-green.py")
        out = self.told()
        for part in ("alarm is not running", "merge program is not running", "waits for an answer"):
            self.assertIn(part, out)
        self.assertNotIn("queue program", out)
        self.silent()

    def test_the_notices_of_the_memory_alarm_wake_once_and_its_own_gate_does_not(self):
        self.gate.parent.mkdir()
        self.gate.with_name("CLOSED-FOR-MEMORY").write_text("24% free.\n")
        self.silent()
        self.gate.with_name("MEMORY-NOTICE").write_text("Build queue waits for memory.\n")
        self.gate.with_name("MEMORY-GROWTH").write_text("One grows.\nAnother grows.\n")
        out = self.told()
        for line in ("Build queue waits for memory.", "One grows.", "Another grows."):
            self.assertIn(f"PROBLEM: {line}\n", out)
        self.silent()
        self.gate.write_text("Closed by the memory alarm. Keep it closed.\n")
        self.assertIn("Keep it closed.", self.told())

    def test_a_missing_program_for_long_checks_is_told(self):
        words = ["python3", "-B", str(self.code / "hosted.py"), "--settings"]
        words.append(str(self.own.settings))
        child = '[[lead.children]]\nname = "{}"\ncommand = {}\n'
        with self.own.settings.open("a") as out:
            out.write(child.format("shows", json.dumps([*words, "status"])))
        self.silent()
        with self.own.settings.open("a") as out:
            out.write(child.format("long checks", json.dumps([*words, "run"])))
        self.own.facts["programs"]["9100000"] = " ".join([*words, "run"])
        (self.own.rounds / "9100000.txt").write_text("listens\n")
        self.world()
        self.silent()
        self.own.end_programs("hosted.py")
        self.assertIn("the program for long checks is not running", self.told())

    def test_a_failed_lookup_leaves_other_threads_and_machine_alarms_visible(self):
        self.own.end_programs("dispatch.py", "merge-when-green.py")
        self.world(
            threads=[thread(1), thread(2)], missing="mcp:1", pending=1, free=0, pulse="tick\n"
        )
        out = self.told()
        for part in ("queue program", "merge program", "disk is free", "Task 2: work waits"):
            self.assertIn(part, out)
        self.assertNotIn("Task 1: work waits", out)
        self.world(pulse="")
        self.silent()

    def test_machine_alarms_survive_a_missing_thread_list(self):
        self.world(dead=["t3"], free=0, pulse="tick\n")
        out = self.told()
        self.assertIn("disk is free", out)
        self.assertNotIn("no thread is running", out)

    def test_a_full_disk_is_told_once(self):
        self.world(free=49.9)
        self.assertEqual(self.told(), f"PROBLEM: {NO_ROOM}\n")
        self.silent()

    def test_the_gate_for_work_is_told_beside_the_danger(self):
        self.gate.parent.mkdir()
        self.gate.write_text("Little memory.")
        self.gate.with_name("WORK").write_text("A demo runs.")
        out = self.told()
        self.assertIn("the build gate is closed: Little memory.", out)
        self.assertIn("the build gate is closed for work: A demo runs.", out)
        self.silent()

    def test_without_its_key_the_gate_for_work_lies_beside_the_other(self):
        file = self.root / "factory.toml"
        file.write_text(
            "".join(
                line for line in file.read_text().splitlines(True) if "closed_for_work" not in line
            )
        )
        self.gate.parent.mkdir()
        self.gate.with_name("CLOSED-FOR-WORK").write_text("A demo runs.")
        self.assertIn("closed for work: A demo runs.", self.told())

    def test_an_alarm_with_an_old_mark_or_one_from_the_future_is_not_running(self):
        for age in (400, -400):
            os.utime(self.mark, (1, time.time() - age))
            self.assertIn("alarm is not running", self.told())
            self.silent()
            self.mark.touch()
            self.silent()

    def test_what_the_pulse_says_is_told_once(self):
        self.world(pulse="QUIET Dot: no file\n")
        self.assertEqual(self.told(), "QUIET Dot: no file\n")
        self.world(pulse="")
        self.silent()

    def test_a_watcher_killed_after_the_pulse_marked_its_change_tells_it_later(self):
        self.killed(pulse="QUIET Dot: no file\n", kill_by_pulse=True)
        self.assertEqual(self.told(), "QUIET Dot: no file\n")
        self.silent()

    def test_a_watcher_killed_before_it_keeps_the_words_of_the_pulse_tells_them_later(self):
        self.killed("found", pulse="QUIET Dot: no file\n")
        self.assertEqual(self.told(), "QUIET Dot: no file\n")
        self.silent()

    def test_a_watcher_killed_after_it_kept_the_words_of_the_pulse_tells_them_once(self):
        self.killed("kept", pulse="QUIET Dot: no file\n")
        self.assertEqual(self.told(), "QUIET Dot: no file\n")
        self.killed(pulse="QUIET Dot: again no file at all\n", kill_by_pulse=True)
        self.assertEqual(self.told(), "QUIET Dot: again no file at all\n")
        self.silent()

    def test_new_words_of_the_pulse_after_told_ones_are_whole_after_a_kill(self):
        self.world(pulse="ONE\n")
        self.assertEqual(self.told(), "ONE\n")
        self.killed(pulse="QUIET Dot: no file\n", kill_by_pulse=True)
        self.assertEqual(self.told(), "QUIET Dot: no file\n")
        self.silent()

    def test_new_words_of_the_pulse_beside_kept_ones_are_told(self):
        self.killed("kept", pulse="ONE\n")
        with (self.here / "pulse-said").open("a") as out:
            out.write("TWO\n")
        self.assertEqual(self.told(), "ONE\n")
        self.assertEqual(self.told(), "TWO\n")
        self.silent()

    def test_events_that_wait_in_the_form_of_yesterday_are_told(self):
        path = self.here / "watch-place.json"
        path.write_text(
            json.dumps(json.loads(path.read_text()) | {"outbox": ["ONE", ["log-1", "TWO"]]})
        )
        self.assertEqual(self.told(), "ONE\nTWO\n")
        self.silent()

    def test_t3_gives_no_list(self):
        self.world(dead=["t3"])
        out = self.told()
        self.assertIn("T3 gave no thread list 10 times", out)
        self.silent()

    def test_only_one_watcher_waits(self):
        first = self.looking()
        _, error = self.start().communicate(timeout=PATIENCE)
        self.assertIn(f"stream.py runs already as process {first.pid}", error)
        self.assertIsNone(first.poll())

    def test_take_over_from_the_old_watcher(self):
        (self.here / "watch-place.json").unlink()
        self.goal.write_text(
            "NEEDS LEAD 7: old\n- NEEDS LEAD 8: told\n- NEEDS LEAD 1: told\n- NEEDS LEAD 9: new\n"
        )
        (self.here / "seen.json").write_text(
            json.dumps(
                {
                    "asked": 2,
                    "hosted": [str(n) for n in range(5, 20)],
                    "told": [],
                    "reported": {"1": "r:1"},
                    "mcp:3": ["completed", "r:1"],
                }
            )
        )
        self.world(
            runs=[*(hosted(n, "failure") for n in range(20, 4, -1)), hosted(3, "failure")],
            threads=[
                thread(1, "completed"),
                thread(2),
                thread(3, "completed"),
                thread(204, "completed"),
            ],
        )
        out = self.told()
        self.assertEqual(sorted(re.findall(r"Task (\d+)", out)), ["204", "9"])
        self.assertEqual(re.findall(r"HOSTED (\d+)", out), ["20"])
        self.silent()

    def shift(self, seconds):
        """Let time pass for the idle notices: put their start back."""
        path = self.here / "watch-place.json"
        kept = json.loads(path.read_text())
        for row in kept["idle"].values():
            row[1] -= seconds
        path.write_text(json.dumps(kept))

    def since(self):
        idle = json.loads((self.here / "watch-place.json").read_text())["idle"]
        return {name: since for name, (_, since) in idle.items()}

    def test_an_idle_notice_waits_and_goes_out_below_the_next_event(self):
        self.world(threads=[])
        self.silent()
        self.world("- NEEDS LEAD fuel: changed")
        self.assertEqual(self.told(), f"- NEEDS LEAD fuel: changed\n{IDLE}\n")
        self.shift(1800)
        self.silent()

    def test_an_idle_notice_goes_out_alone_after_thirty_minutes_over_two_restarts(self):
        self.world(threads=[])
        self.silent()
        first = self.since()
        self.silent()
        self.assertEqual(self.since(), first)
        self.shift(1740)
        self.silent()
        self.shift(60)
        self.assertEqual(self.told(), f"{IDLE}\n")
        self.silent()

    def test_an_idle_notice_from_the_future_is_due(self):
        self.world(threads=[])
        self.silent()
        self.shift(-86400)
        self.assertEqual(self.told(), f"{IDLE}\n")

    def test_an_idle_notice_goes_away_when_a_thread_starts(self):
        self.world(threads=[])
        self.silent()
        self.shift(1700)
        self.world(threads=[thread(1)])
        self.silent()
        self.assertIn("no longer true before the next event | no thread is running", self.quiet())
        self.world("- NEEDS LEAD fuel: changed")
        self.assertEqual(self.told(), "- NEEDS LEAD fuel: changed\n")
        self.world(threads=[])
        self.silent()

    def test_an_idle_notice_waits_while_t3_gives_no_list(self):
        self.world(threads=[])
        self.silent()
        self.shift(1800)
        self.world(dead=["t3"], pulse="tick\n")
        self.assertEqual(self.told(), "tick\n")
        self.world(dead=[], pulse="")
        self.assertEqual(self.told(), f"{IDLE}\n")

    def test_a_problem_beside_an_idle_notice_is_told_at_once(self):
        self.world(threads=[])
        self.silent()
        self.world(free=49.9)
        out = self.told()
        self.assertEqual(out, f"PROBLEM: {NO_ROOM}\n{IDLE}\n")

    def test_an_idle_notice_is_told_again_after_a_kill_before_it_was_printed(self):
        self.world(threads=[])
        self.silent()
        self.shift(1800)
        self.killed("kept")
        self.assertEqual(self.told(), f"{IDLE}\n")
        self.silent()

    def test_a_place_of_yesterday_keeps_what_it_told(self):
        path = self.here / "watch-place.json"
        kept = json.loads(path.read_text())
        del kept["idle"]
        kept["problems"] = {"no thread is running": ["thread health", 0]}
        kept["pending"] = [
            {
                "task": "1",
                "lines": [ready(1)],
                "thread": {"threadId": "mcp:1", "status": "completed", "title": "Task 1: work"},
                "report": [],
                "target": ["own/project", "7", A],
                "since": time.time(),
            }
        ]
        path.write_text(json.dumps(kept))
        self.world(threads=[])
        self.assertIn("checks green", self.told())
        self.shift(1800)
        self.silent()

    def handed_over(self, result="SUCCESS"):
        """A hand-over whose checks end while its thread runs again."""
        self.world(ready(1), threads=[thread(1, "completed")], checks=self.checks(""))
        self.silent()
        self.world(threads=[thread(1, run=2)], checks=self.checks(result))
        self.silent()
        self.assertIn("its thread runs again, the verdict waits", self.quiet())

    def test_a_newer_hand_over_replaces_the_verdict_of_the_older(self):
        self.handed_over()
        self.world(
            ready(1, commit=B), threads=[thread(1, "completed", 2)], checks=self.checks("", B)
        )
        self.silent()
        self.assertIn(f"a newer hand-over of the same job came | {ready(1)}", self.quiet())
        self.world(checks=self.checks("SUCCESS", B))
        out = self.told()
        self.assertEqual((out.count("WORKER"), A in out), (1, False), out)
        self.assertIn(f"checks green at {B}", out)
        self.silent()

    def test_a_red_hand_over_without_a_pull_request_replaces_the_older(self):
        self.handed_over()
        self.replaced_by("REQUIRED CHECKS RED: FAIL: test_a")

    def test_a_green_hand_over_that_is_not_pushed_replaces_the_older(self):
        self.handed_over()
        self.replaced_by("required checks green")

    def test_a_hand_over_with_a_question_in_its_checks_replaces_the_older(self):
        self.handed_over()
        self.replaced_by("REQUIRED CHECKS RED: FAIL: is it there?")

    def replaced_by(self, checks):
        line = f"- NEEDS LEAD 1: head {B} on topic, not pushed, {checks}. Report: 1-report.md"
        self.world(line, threads=[thread(1, "completed", 2)])
        out = self.told()
        self.assertEqual((out.count("WORKER"), "checks green at" in out), (1, False), out)
        self.assertIn("a newer hand-over of the same job came", self.quiet())
        self.silent()

    def test_a_ready_line_without_a_commit_replaces_the_older(self):
        for line in (
            "PR #7 is ready. Report: 1-report.md",
            "https://github.com/own/project/pull/7 ready",
        ):
            with self.subTest(line=line):
                self.setUp()
                self.handed_over("")
                self.world(f"- NEEDS LEAD 1: {line}", threads=[thread(1, "completed", 2)])
                out = self.told()
                self.assertEqual((out.count("WORKER"), "checks unknown" in out), (1, True), out)
                self.assertIn("a newer hand-over of the same job came", self.quiet())
                self.world(checks=self.checks("SUCCESS"))
                self.silent()

    def test_a_progress_line_replaces_nothing(self):
        for line in (
            "waiting for REQUIRED CHECKS",
            f"as in PR #8 head {B}",
            f"rebased, before: PR #7 into next, head {A}, required checks green",
            "PR #7 is not ready",
            "PR #7 ready after one more test",
            "PR #8 is ready",
        ):
            with self.subTest(line=line):
                self.setUp()
                self.handed_over("FAILURE")
                self.world(f"- NEEDS LEAD 1: {line}", threads=[thread(1, "completed", 2)])
                out = self.told()
                self.assertIn(ready(1), out)
                self.assertIn("Checks red: Door", out)
                self.assertNotIn("a newer hand-over", self.quiet())

    def test_an_old_report_does_not_make_a_progress_line_a_hand_over(self):
        (self.here / "1-report.md").write_text(f"PR #7 head {A}\n")
        self.handed_over("FAILURE")
        self.world("- NEEDS LEAD 1: half", threads=[thread(1, "completed", 2)])
        out = self.told()
        self.assertEqual((out.count(ready(1)), out.count("Checks red")), (1, 1), out)
        self.assertNotIn("a newer hand-over", self.quiet())

    def test_an_end_with_the_old_report_keeps_one_row_and_its_deadline(self):
        (self.here / "1-report.md").write_text(f"PR #7 head {A}\n")
        self.handed_over("")
        path = self.here / "watch-place.json"
        (before,) = json.loads(path.read_text())["pending"]
        self.world(threads=[thread(1, "completed", 2)])
        out = self.told()
        self.assertIn("WITHOUT a new line", out)
        self.assertNotIn("checks", out.partition("PR #7")[0])
        (after,) = json.loads(path.read_text())["pending"]
        self.assertEqual(after["since"], before["since"])
        self.world(checks=self.checks("FAILURE"))
        out = self.told()
        self.assertEqual((out.count("WORKER"), out.count("Checks red")), (1, 1), out)
        self.silent()

    def verdict_after_the_end(self, result, words):
        self.handed_over(result)
        self.world(threads=[thread(1, "completed", 2)])
        out = self.told()
        for part in (words, ready(1), "WITHOUT a new line"):
            self.assertIn(part, out)
        self.silent()

    def test_a_green_verdict_is_told_when_the_thread_ends_without_a_new_hand_over(self):
        self.verdict_after_the_end("SUCCESS", f"checks green at {A}")

    def test_a_red_verdict_is_told_when_the_thread_ends_without_a_new_hand_over(self):
        self.verdict_after_the_end("FAILURE", "Checks red: Door")

    def test_a_question_and_a_red_line_of_the_merge_program_pass_a_held_verdict(self):
        self.handed_over("FAILURE")
        self.world("- NEEDS LEAD 1: may I change the base?")
        out = self.told()
        self.assertIn("may I change the base?", out)
        self.assertNotIn("Checks red", out)
        self.world(f"{MERGE_LINE} PR 7 at {A}, not approved: red", "    tests: FAIL a")
        out = self.told()
        self.assertIn("not approved: red", out)
        self.assertNotIn("Checks red", out)
        self.silent()

    def test_a_held_verdict_waits_while_t3_gives_no_list(self):
        self.handed_over()
        self.world(dead=["t3"], pulse="tick\n")
        self.assertEqual(self.told(), "tick\n")


class Lanes(Machine):
    """The real pulse with one lane, which is EMPTY while the settings name no program."""

    def setUp(self):
        super().setUp()
        shutil.copy(SOURCE.parent / "pulse/pulse.py", self.pulse())
        # This pulse is a process of its own, so no answer of stream_tools.py reaches it.
        tools = self.top / "bin"
        tools.mkdir()
        for name in ("t3", "gh"):
            (tools / name).write_text("#!/bin/sh\nexit 1\n")
            (tools / name).chmod(0o755)
        path = f"{tools}{os.pathsep}{os.environ['PATH']}"
        self.enterContext(mock.patch.dict(os.environ, {"PATH": path}))
        self.own = Project(self, "lanes", more="")
        self.empty = self.own.settings.read_text().replace(
            'word = "Task"\n',
            'word = "Task"\ntitle = "x"\nqueue = "/none"\nstarted = "/none"\ngauge = []\n',
        )
        self.empty = (
            f'state = "{self.own.root}/pulse"\nevery_minutes = 0.01\nrepeat_minutes = 60\n'
            'lanes = [{ name = "Own", kind = "programs", quiet_minutes = 5 }]\nprograms = []\n'
            f'{self.empty}[merge]\nbase = "main"\nbranch = "x"\n'
        )
        self.own.mark.touch()
        self.works = self.empty.replace(
            "programs = []",
            f'programs = [{{ name = "one", minutes = 5, mark = "{self.own.mark}" }}]',
        )
        self.own.settings.write_text(self.empty)
        # The stand-in of the watcher starts the pulse only when it has something to say.
        self.own.world(pulse="the real one")
        self.own.silent()

    def test_an_empty_lane_goes_out_below_the_next_event_once(self):
        self.own.world("- NEEDS LEAD fuel: changed")
        self.assertEqual(self.own.told(), f"- NEEDS LEAD fuel: changed\n{EMPTY}\n")
        self.own.silent()

    def test_an_empty_lane_wakes_alone_after_thirty_minutes(self):
        self.own.silent()
        path = self.own.here / "watch-place.json"
        kept = json.loads(path.read_text())
        for row in kept["idle"].values():
            row[1] -= 1800
        path.write_text(json.dumps(kept))
        self.assertEqual(self.own.told(), f"{EMPTY}\n")
        self.own.silent()

    def test_an_empty_lane_that_works_again_is_held(self):
        self.own.settings.write_text(self.works)
        self.own.silent()
        self.assertIn(f"no longer true before the next event | {EMPTY}", self.own.quiet())
        self.own.world("- NEEDS LEAD fuel: changed")
        self.assertEqual(self.own.told(), "- NEEDS LEAD fuel: changed\n")

    def test_lanes_in_another_form_do_not_hide_what_the_pulse_says(self):
        for number, text in enumerate(
            ("null", "[]", "{}", '{"lanes": null}', '{"lanes": [null]}', '{"lanes": [{"name": 1}]}')
        ):
            with self.subTest(text=text):
                self.pulse().write_text(f"""import sys
from pathlib import Path
settings = Path(sys.argv[sys.argv.index("--settings") + 1])
(settings.parent / "pulse/pulse.json").write_text({text!r})
mark = settings.with_name("said-{number}")
if not mark.exists():
    mark.touch()
    print("BROKEN: the pulse stopped {number}")
""")
                self.assertEqual(self.own.told(), f"BROKEN: the pulse stopped {number}\n")

    def test_a_lane_that_stands_still_is_told_at_once(self):
        os.utime(self.own.mark, (1, 1))
        self.own.settings.write_text(self.works)
        self.assertIn("QUIET Own: ", self.own.told())


class OpenRuns(Machine):
    """The long checks that have not ended, below the events that are printed anyway."""

    def setUp(self):
        super().setUp()
        self.own = Project(self, "project", more=FULL + HOSTED)
        self.own.silent()

    def told(self, *runs, jobs=(), **facts):
        """The lines below an event. A run: number, state, minutes, and its workflow."""
        api = {}
        for state in ("requested", "pending", "queued", "in_progress"):
            rows = [
                (run, ago(minutes), 2, f"long {run}", state, f".github/workflows/{file}")
                for run, now, minutes, file in runs
                if now == state
            ]
            api[f"actions/runs?status={state}&per_page=100"] = table(rows)
        rows = [(number, state, ago(minutes)) for number, (state, minutes) in enumerate(jobs)]
        for run, *_ in runs:
            api[f"actions/runs/{run}/attempts/2/jobs?per_page=100"] = table(rows)
        self.own.world(**{"api": api, "pulse": "ONE\n"} | facts)
        first, *more = self.own.told().splitlines()
        self.assertEqual(first, "ONE")
        return more

    def test_a_queued_run_and_no_ordinary_check(self):
        runs = (5, "queued", 14, "checks.yml"), (6, "queued", 20, "door.yml")
        self.assertEqual(self.told(*runs), ["HOSTED open: 5/2 long 5: queued 14 min"])
        self.own.silent()

    def test_a_run_in_progress_counts_from_its_first_job_of_this_attempt(self):
        run = 5, "in_progress", 30, "checks.yml"
        jobs = [("completed", 22), ("completed", 21), ("in_progress", 20), ("queued", 29)]
        line = "HOSTED open: 5/2 long 5: in progress {} min, {} of 4 jobs done"
        self.assertEqual(self.told(run, jobs=jobs), [line.format(22, 2)])
        jobs[0] = "completed", 500
        self.assertEqual(self.told(run, jobs=jobs), [line.format(21, 2)])

    def test_more_than_three_are_the_oldest_three_and_a_number(self):
        runs = [(run, "queued", run, "checks.yml") for run in (4, 9, 7, 5, 8)]
        wanted = [f"HOSTED open: {run}/2 long {run}: queued {run} min" for run in (9, 8, 7)]
        self.assertEqual(self.told(*runs), [*wanted[:2], f"{wanted[2]}, and 2 more"])

    def test_without_an_answer_the_event_goes_out(self):
        (line,) = self.told(api={})
        self.assertIn("HOSTED open: unknown, no answer: gh api", line)
        self.own.silent()

    def test_no_fault_in_reading_them_stops_the_event(self):
        (line,) = self.told(api={"actions/runs?status=requested&per_page=100": "all"})
        self.assertIn("HOSTED open: unknown, no answer: list index", line)
        text = self.own.settings.read_text()
        self.own.settings.write_text(text.replace("build = 7", "build = 0"))
        (line,) = self.told()
        self.assertIn("HOSTED open: unknown, no answer: REFUSED", line)

    def test_all_questions_together_end_after_six_seconds(self):
        said = self.told(slow_api=4)
        self.assertEqual((self.own.root / "limits").read_text().split(), ["6", "2"])
        self.assertIn("HOSTED open: unknown, no answer: gh api", "".join(said))

    def test_without_the_table_nothing_is_asked_or_added(self):
        text = self.own.settings.read_text()
        self.own.settings.write_text(text.replace(HOSTED, ""))
        self.assertEqual(self.told((5, "queued", 14, "checks.yml"), no_api=True), [])

    def test_without_a_workflow_nothing_is_asked_or_added(self):
        text = self.own.settings.read_text()
        self.own.settings.write_text(text.replace('[machines]\nworkflow = "checks.yml"\n', ""))
        self.assertEqual(self.told(no_api=True), [])

    def test_an_event_that_an_older_watcher_saved_comes_out(self):
        path = self.own.here / "watch-place.json"
        place = json.loads(path.read_text())
        path.write_text(json.dumps(place | {"outbox": [["log-1", "ONE"]]}))
        said = self.told((5, "queued", 14, "checks.yml"), pulse="")
        self.assertEqual(said, ["HOSTED open: 5/2 long 5: queued 14 min"])


class Small(Machine):
    """A project without a merge program, hosted runs, a release branch, an alarm or Dot."""

    def test_the_least_settings_are_enough(self):
        own = Project(self, "small", more="")
        own.silent()
        report = "Report: 1-report.md"
        own.world(ready(1), threads=[own.thread(1, "completed"), own.thread(2)])
        out = own.told()
        self.assertIn(f"NEXT: read it, then approve 7 {A}", out)
        self.assertIn(report, out)
        own.world(runs=[hosted(5, "failure")])
        own.silent()
        self.assertNotIn("no answer", own.quiet())

    def test_no_approval_is_named_while_the_user_allows_no_merge(self):
        """A project of the kit needs `merge = true`. An older one is limited only by `false`."""
        own = Project(self, "small", more="")
        own.silent()
        note, mark = own.root / "lead/grants.md", own.root / "owner.json"
        owner = json.dumps({"repository": "own/small", "checkout": str(own.root)})
        for number, (text, kit, allowed) in enumerate((
            (None, False, True), ("# none\n", False, True), ("merge = false\n", False, False),
            (None, True, False), ("# none\n", True, False), ("merge = false\n", True, False),
            ("merge = true\n", True, True),
        ), 11):  # fmt: skip
            with self.subTest(text=text, kit=kit):
                mark.unlink(missing_ok=True)
                note.unlink(missing_ok=True)
                if kit:
                    mark.write_text(owner)
                if text:
                    note.write_text(text)
                lines = (
                    ready(number, number),
                    f"{MERGE_LINE} PR {number} at {A}: the head is now {B}",
                    f"{MERGE_LINE} PR {number} at {A}: ended",
                )
                own.world(*lines, threads=[own.thread(number, "completed")])
                out = own.told()
                self.assertEqual(out.count("NEXT: "), 3, out)
                self.assertEqual(out.count("approve"), 3 * allowed, out)
                self.assertEqual(
                    out.count('ask by the inbox, see "Merges" in rules.md'), 3 * (not allowed), out
                )

    def test_what_comes_after_the_first_start_is_new_whenever_it_ended(self):
        for number, runs in enumerate(([], ["gh"])):
            with self.subTest(github=not runs):
                own = Project(self, f"new{number}")
                own.world("- NEEDS LEAD 8: old", runs=[hosted(4, "failure")], dead=runs)
                own.killed("before the first look")
                own.world("- NEEDS LEAD 9: urgent", dead=[])
                if runs:
                    own.killed("after the first runs")
                own.world(runs=[hosted(5, "failure"), hosted(4, "failure")])
                out = own.told()
                self.assertEqual(
                    re.findall(r"Task (\d+)|HOSTED (\d+)", out), [("9", ""), ("", "5")]
                )
                own.silent()

    def test_a_future_start_after_an_outage_does_not_hide_a_failure(self):
        own = Project(self, "rollback")
        own.world(dead=["gh"])
        own.killed("before the first look")
        place = own.here / "watch-place.json"
        saved = json.loads(place.read_text())
        saved["watching_since"] = time.time() + 86400
        place.write_text(json.dumps(saved))
        own.world(
            dead=[],
            runs=[hosted(123, "failure") | {"updatedAt": thread(1)["updatedAt"]}],
            pulse="tick\n",
        )
        self.assertIn("HOSTED 123 long: failure", own.told())

    def test_startup_outage_keeps_named_and_new_runs_across_restart(self):
        own = Project(self, "outage")
        own.world(dead=["gh"])
        own.killed("before the first look")
        place = own.here / "watch-place.json"
        saved = json.loads(place.read_text())
        self.assertLessEqual(saved["watching_since"], time.time())
        saved["watching_since"] = 1_500_000_000
        place.write_text(json.dumps(saved))
        own.told(own.start("--after", "123", "review the failure"))
        own.world(
            dead=[],
            runs=[
                hosted(125, "failure") | {"updatedAt": "2001-01-01T00:00:00Z"},
                hosted(124, "failure") | {"updatedAt": "2020-01-01T00:00:00Z"},
                hosted(123, "failure") | {"updatedAt": "2001-01-01T00:00:00Z"},
            ],
            pulse="tick\n",
        )
        out = own.told()
        self.assertEqual(out.count("HOSTED 123 long: failure"), 1, out)
        self.assertIn("NEXT: review the failure", out)
        self.assertIn("HOSTED 124 long: failure", out)
        self.assertNotIn("HOSTED 125", out)
        own.world(pulse="")
        own.silent()

    def test_a_folder_without_its_full_path_is_refused(self):
        own = Project(self, "small", more="")
        own.settings.write_text(own.settings.read_text().replace(f"{own.root}/state", "state"))
        out, error = own.start().communicate(timeout=PATIENCE)
        self.assertEqual(out, "")
        self.assertIn("paths.folder must be a full path", error)

    def test_without_a_release_branch_a_merge_into_the_only_branch_is_quiet(self):
        own = Project(self, "small", more='[train]\nwork = "main"\n')
        own.silent()
        own.world(merged(4), bases={"4": "main"})
        own.silent()
        self.assertIn("merged into main, and no named next step", own.quiet())
        own.world("- NEEDS LEAD 9: ready")
        self.assertIn("ALSO merged into main: #4", own.told())
        own.world(merged(5), bases={"5": "other"})
        self.assertNotIn("take other back", own.told())

    def test_a_missing_key_is_refused_by_its_name(self):
        own = Project(self, "small", more="")
        own.settings.write_text(own.settings.read_text().replace('word = "Task"\n', ""))
        out, error = own.start().communicate(timeout=PATIENCE)
        self.assertEqual(out, "")
        self.assertIn("missing key: threads.word", error)

    def test_every_call_names_the_same_paths_and_does_nothing(self):
        own = Project(self, "project")
        before = {path: path.stat().st_mtime_ns for path in self.top.rglob("*")}
        state = "watch-place.json", "watch-steps.json", "watch-quiet.log"
        state += *(f"{name}.new" for name in state), "watch.lock", "pulse-said"
        writes = [own.here / name for name in (*state, "t3-project-id")]
        named = "t3-project-id dispatched.json watch-place.json watch-steps.json seen.json train.json NUMBER-report.md"
        reads = [
            *(own.here / name for name in named.split()),
            *(own.root / name for name in ("", "goal.md", "slots/CLOSED", "slots/WORK")),
            *(own.root / "slots" / name for name in ("MEMORY-NOTICE", "MEMORY-GROWTH")),
            *(self.code / name for name in ("usage.py", "archive.py")),
            *(own.mark, own.settings, self.pulse(), self.machine, self.top / "inbox.json"),
        ]
        lines = [f"read {path}" for path in reads] + [f"write {p}" for p in [*writes, own.rounds]]
        wanted = "\n".join(sorted(lines)) + "\n", ""
        program, name = self.code / "stream.py", str(own.settings)
        for call in ({}, {"FACTORY_SETTINGS": name}):
            words = [] if call else ["--settings", name]
            child = self.python(program, *words, "--paths", **call)
            self.assertEqual(child.communicate(timeout=PATIENCE), wanted)
        after = {path: path.stat().st_mtime_ns for path in self.top.rglob("*")}
        self.assertEqual(after, before)


class Lost(Machine):
    """A watcher whose session is killed."""

    def session(self, own, **more):
        """Start the watcher of a project from a session of its own."""

        def python(*words):
            return Session(self, sys.executable, "-B", *words, cwd=self.top)

        with mock.patch.object(self, "python", python):
            return own.start(**more)

    def ended(self, own, session, times=1):
        self.until(lambda: not session.lives())
        self.assertTrue(is_free(own.here / "watch.lock"))
        self.assertEqual(own.quiet().count("the session that started it is gone"), times)

    def test_it_ends_with_the_session_that_started_it(self):
        own = Project(self, "one")
        session = self.session(own)
        self.until(lambda: own.looks() > 1)
        self.assertFalse(is_free(own.here / "watch.lock"))
        session.kill()
        self.ended(own, session)

    def test_an_event_that_its_session_cannot_hear_is_kept_for_the_next_one(self):
        own = Project(self, "one")
        own.silent()
        for number, point in enumerate(("found", "asked"), 1):
            with self.subTest(point):
                own.world(f"- NEEDS LEAD 9{number}: ready")
                self.ended(own, self.session(own, kill=f"its session, {point}"), times=number)
                self.assertIn(f"NEEDS LEAD 9{number}: ready", own.told())


class TwoProjects(Machine):
    """Two orchestrators on one machine, from one checkout, with the same numbers."""

    def setUp(self):
        super().setUp()
        self.one, self.two = Project(self, "one"), Project(self, "two", word="Piece")

    def test_both_wait_and_each_event_wakes_only_its_own(self):
        first, second = self.one.looking(), self.two.looking()
        self.assertEqual((first.poll(), second.poll()), (None, None))
        self.one.world(ready(1), merged(4))
        self.one.world(
            runs=[hosted(5, "failure")],
            pulse="QUIET Dot: no file\n",
            threads=[self.one.thread(1, "completed"), self.one.thread(2)],
        )
        out = self.one.told(first)
        for _ in range(2):
            if "HOSTED 5" not in out or "completed: Task 1" not in out:
                out += self.one.told()
        self.assertEqual((out.count("HOSTED 5"), out.count("completed: Task 1")), (1, 1))
        self.one.silent()
        looks, end = self.two.looks(), time.time() + PATIENCE
        while self.two.looks() < looks + 3:
            self.assertIsNone(second.poll(), "the other project woke")
            self.assertLess(time.time(), end, "the other project does not look")
            time.sleep(0.02)
        self.assertNotIn("two", out)
        self.assertNotIn("PR", self.two.quiet())
        self.two.world(threads=[self.two.thread(1, "failed"), self.two.thread(2)])
        self.assertIn("failed: Piece 1", self.two.told(second))
        self.two.silent()

    def test_a_program_that_ends_is_missed_by_its_own_project_only(self):
        self.one.end_programs("dispatch.py", "merge-when-green.py")
        for pid in self.two.facts["programs"]:
            (self.one.rounds / f"{pid}.txt").write_text("listens\n")
        out = self.one.told()
        self.assertIn("the queue program is not running", out)
        self.assertIn("the merge program is not running", out)
        self.two.silent()

    def test_the_stop_of_one_leaves_the_other(self):
        self.one.end_programs("dispatch.py", "merge-when-green.py")
        self.one.told()
        first, second = self.one.looking(), self.two.looking()
        stop = self.python(self.code / "rounds.py", "--settings", self.one.settings, "stop")
        said = stop.communicate(timeout=PATIENCE)
        ended = f"ended: stream.py, process {first.pid}\nNo program of the loop lives\n"
        self.assertEqual(said, (ended, ""))
        self.assertEqual(first.wait(timeout=PATIENCE), 0)
        self.assertIsNone(second.poll())
        self.assertEqual(self.two.journal(second), ["listens"])


if __name__ == "__main__":
    unittest.main()
