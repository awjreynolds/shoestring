"""For the tests: a private Mac with its own home, a copy of the factory, and made-up repositories.

T3 and GitHub are small programs that print a file and write down each call. The three programs of
the loop are stand-ins that use the real rounds.py. No test asks the network or reads a real folder.
"""

import fcntl
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
FACTORY = HERE.parent
sys.path.append(str(FACTORY / "loop"))
from git_for_tests import INIT
from project import LOCKF
from world import PATIENCE, waited_for

PROGRAMS = ("stream.py", "dispatch.py", "merge-when-green.py")
ACTIVE = ("requested", "pending", "queued", "in_progress")
# The states in which a run waits for a person. The second one GitHub calls the end of the run.
WAITS = ("waiting", "action_required")
# The number of a thread as T3 writes it.
THREAD = "0123abcd-0123-4567-89ab-0123456789ab"
# What the setup writes on a Mac: the build queue, and the subscriptions.
QUEUE = """[queue]
folder = "{0}/slots"
slots = 6
"""
SUBSCRIPTIONS = """[[subscriptions]]
vendor = "anthropic"
plan = ""
lead = "claudeAgent"
worker = "claudeWorker"

[[subscriptions]]
vendor = "openai"
plan = ""
lead = "codex"
worker = "codexWorker"
"""
# Finish asks the same programs for each run state, several times per look. Use the same
# stand-ins as functions there, and as commands in the other programs and the crash tests.
ANSWER = """#!{python} -B
import runpy, subprocess, sys
from pathlib import Path

says = Path({says!r})
real = subprocess.run

def answer(command, **options):
    tool, *args = command
    if tool not in ("gh", "t3"):
        return real(command, **options)
    calls, kind = says / "calls", " ".join(command[:2])
    with calls.open("a") as out:
        print(*command, file=out)
    name, state = options.get("cwd") or Path.cwd(), ""
    for word, value in zip(args, args[1:]):
        if word in ("--project", "-R", "view"):
            name = value
        if word == "--status":
            state = value
    file = kind + " " + Path(name).name
    if not (says / (file + ".json")).exists():
        return subprocess.CompletedProcess(command, 1, "", "No T3 Code project matches " + str(name))
    number = sum(line.startswith(kind + " ") for line in calls.read_text().splitlines())
    for suffix in (" " + state, "." + str(number), ""):
        path = says / (file + suffix + ".json")
        if path.exists():
            return subprocess.CompletedProcess(command, 0, path.read_text(), "")

if sys.argv[1] in ("gh", "t3"):
    result = answer(sys.argv[1:])
    sys.stdout.write(result.stdout)
    sys.stderr.write(result.stderr)
    sys.exit(result.returncode)

subprocess.run = answer
sys.argv.pop(0)
sys.path[0] = str(Path(sys.argv[0]).parent)
runpy.run_path(sys.argv[0], run_name="__main__")
"""
# A round lasts as long as the file `long` lies in the state folder.
STAND_IN = """import sys, time
from pathlib import Path
sys.path[:0] = [str(Path(__file__).resolve().parent), str(Path(__file__).resolve().parent.parent)]
import factory_settings
FILE = factory_settings.chosen()
FOLDER = Path(factory_settings.read(FILE, {{}})["paths"]["folder"])
if factory_settings.wants_paths():
    factory_settings.show([], [FOLDER])
    sys.exit()
import rounds
rounds.begin(FOLDER / "{0}.lock")
while True:
    while (FOLDER / "long").exists():
        time.sleep(0.02)
    rounds.rest(0.1)
"""
# Runs a program and ends it, as a kill does, at the write with this number. A text is half written.
CRASH = """import os, runpy, sys
from pathlib import Path
left = [int(sys.argv[1])]
def ends(real, half=False):
    def act(*words, **more):
        left[0] -= 1
        if left[0] == 0:
            if half:
                real(words[0], words[1][: len(words[1]) // 2])
            os._exit(9)
        return real(*words, **more)
    return act
Path.write_text = ends(Path.write_text, half=True)
for place, name in ((Path, "mkdir"), (Path, "unlink"), (os, "rename"), (os, "replace"), (os, "fsync")):
    setattr(place, name, ends(getattr(place, name)))
del sys.argv[:2]
sys.path[0] = str(Path(sys.argv[0]).parent)
runpy.run_path(sys.argv[0], run_name="__main__")
"""
WORKFLOW = """name: Checks
on: push
jobs:
  unit:
    runs-on: ubuntu-latest
    steps:
      - name: Not a job
  lint:
    name: "Lint all"
"""


class Mac(unittest.TestCase):
    """One private Mac. A test may put several projects on it."""

    @classmethod
    def setUpClass(cls):
        cls.template = Path(cls.enterClassContext(tempfile.TemporaryDirectory())) / "shop"

    def setUp(self):
        top = tempfile.TemporaryDirectory()
        self.addCleanup(top.cleanup)
        self.top = Path(top.name).resolve()
        self.home, self.factory = self.top / "home", self.top / "factory"
        self.config = self.home / ".config/shoestring"
        for name in ("bin", "says", "slots", "factory/delegation", "factory/machine"):
            (self.top / name).mkdir(parents=True)
        self.config.mkdir(parents=True)
        for name in ("loop", "orchestrator", "pulse"):
            shutil.copytree(
                FACTORY / name,
                self.factory / name,
                ignore=shutil.ignore_patterns("test_*", "__pycache__", "recorded"),
            )
        for name in (
            "factory_settings.py",
            "disk.py",
            "inbox.py",
            "safe_write.py",
            "project_list.py",
            "checkout.py",
            "start.py",
            "update.py",
        ):
            shutil.copy(FACTORY / name, self.factory)
        for name in PROGRAMS:
            (self.factory / "loop" / name).write_text(STAND_IN.format(name))
        answer = ANSWER.format(python=sys.executable, says=str(self.top / "says"))
        self.driver = self.top / "bin/finish"
        self.command = f'#!/bin/sh\nexec "{self.driver}" "${{0##*/}}" "$@"\n'
        stubs = {"t3": self.command, "gh": self.command, "finish": answer}
        if not shutil.which("lockf"):
            stubs["lockf"] = LOCKF.format(python=sys.executable)
        for name, text in stubs.items():
            (self.top / "bin" / name).write_text(text)
            (self.top / "bin" / name).chmod(0o755)
        self.list = self.config / "machine.toml"
        self.list.write_text(QUEUE.format(self.top))
        (self.config / "delegation.toml").write_text(SUBSCRIPTIONS)
        shutil.copy(FACTORY / "machine/shares.py", self.factory / "machine")
        (self.factory / "machine/heavy.py").touch()
        plan = {
            "build": "a",
            "review": "b",
            "why": "x",
            "states": dict.fromkeys(("claudeAgent", "codex"), "normal"),
        }
        self.gauge = self.factory / "delegation/fuel.py"
        self.gauge.write_text(f"print({json.dumps(plan)!r})")
        self.alarm = self.enterContext((self.top / "memory-alarm.lock").open("a"))
        fcntl.flock(self.alarm, fcntl.LOCK_EX)
        self.alarm_running = True
        (self.top / "memory-round").touch()
        self.children = []
        self.addCleanup(self.end)

    def end(self):
        for child in self.children:
            child.kill()
            child.communicate()

    def environment(self, more):
        rest = {
            k: v for k, v in os.environ.items() if not k.startswith(("GIT_", "FACTORY_", "T3CODE_"))
        }
        path = f"{self.top / 'bin'}:{Path(sys.executable).parent}:{os.environ['PATH']}"
        return rest | {"HOME": str(self.home), "PATH": path, "GIT_CONFIG_NOSYSTEM": "1"} | more

    def git(self, folder, *words):
        name = ("-c", "user.name=T", "-c", "user.email=t@users.noreply.github.com")
        done = subprocess.run(
            ["git", "-C", str(folder), *name, *map(str, words)],
            env=self.environment({}), check=True, capture_output=True, text=True,
        )  # fmt: skip
        return done.stdout.strip()

    def repository(self, name="shop", owner="made-up", branch="trunk", place=None):
        """Make a checkout with a workflow and rules. Its origin on GitHub does not exist."""
        folder = place or self.top / name
        standard = (name, owner, branch, place) == ("shop", "made-up", "trunk", None)
        if standard and self.template.exists():
            return Path(shutil.copytree(self.template, folder))
        (folder / ".github/workflows").mkdir(parents=True)
        (folder / ".github/workflows/checks.yml").write_text(WORKFLOW)
        (folder / "AGENTS.md").write_text("Be kind.")
        self.git(folder, *INIT, "-q", "-b", branch)
        self.git(folder, "add", ".")
        self.git(folder, "commit", "-qm", "Begin")
        self.git(folder, "remote", "add", "origin", f"github.com:{owner}/{name}.git")
        self.git(folder, "update-ref", f"refs/remotes/origin/{branch}", "HEAD")
        head = "refs/remotes/origin/HEAD"
        self.git(folder, "symbolic-ref", head, f"refs/remotes/origin/{branch}")
        if standard:
            shutil.copytree(folder, self.template)
        return folder

    def call(self, program, *words, **more):
        """Run a program of the kit or the loop and return its code and all that it said."""
        # A running alarm leaves a fresh mark even when earlier checks took many rounds.
        if program == "check-project.py" and self.alarm_running:
            (self.top / "memory-round").touch()
        path = self.factory / ("loop" if program == "rounds.py" else "orchestrator") / program
        # A project can change what a tool does during the last look.
        driver = []
        if program == "finish-project.py" and all(
            (self.top / "bin" / tool).read_text() == self.command for tool in ("gh", "t3")
        ):
            driver = [str(self.driver)]
        done = subprocess.run(
            [sys.executable, "-B", *driver, str(path), *map(str, words)],
            env=self.environment(more), capture_output=True, text=True, check=False,
            timeout=PATIENCE,
        )  # fmt: skip
        return done.returncode, done.stdout + done.stderr

    def new(self, checkout, *words, check="true", **more):
        """Call new-project.py with the command that proves a branch."""
        return self.call("new-project.py", checkout, "--check", check, *words, **more)

    def project(self, name="shop"):
        """Make an existing project from before check proofs, known to T3 and GitHub."""
        checkout = self.repository(name)
        code, said = self.new(checkout)
        self.assertEqual(code, 0, said)
        project = Project(self, name)
        (project.work / "check-proof.json").unlink()
        project.says("t3 thread", [])
        project.says("gh run", [])
        project.says("gh pr", [])
        return project

    def files(self, folder):
        """Return the content and the time of each file below a folder, without the empty locks."""
        paths = (path for path in folder.rglob("*") if path.is_file() and path.suffix != ".lock")
        return {str(path): (path.read_bytes(), path.stat().st_mtime_ns) for path in paths}

    def until(self, check):
        end = time.time() + PATIENCE
        while not check():
            if time.time() >= end:
                self.fail(f"after {PATIENCE} s it did not happen: {waited_for(check)}")
            time.sleep(0.02)


class Project:
    """The orchestrator of one project, as far as the programs see it."""

    def __init__(self, mac, name, checkout=None):
        self.mac, self.checkout = mac, checkout or mac.top / name
        self.name = self.checkout.name
        self.state = mac.home / ".shoestring" / name
        self.lead, self.work = self.state / "lead", self.state / "work"
        self.file, self.goal = self.state / "project.toml", self.state / "goal.md"
        self.page = self.lead / "place.md"

    def says(self, call, rows, at=""):
        """Set the answer of T3 or GitHub for this project, or only the one to call number `at`."""
        name = f"{call} {self.name}{at and f'.{at}'}"
        (self.mac.top / "says" / f"{name}.json").write_text(json.dumps(rows))

    def runs(self, *rows):
        """Set the runs on GitHub, each with its number and state. The newest one stands first."""
        rows = [
            {"databaseId": n, "status": s, "displayTitle": f"Run {n}", "conclusion": ""}
            for n, s in rows
        ]
        for state in (*ACTIVE, *WAITS):
            found = [row for row in rows if row["status"] == state]
            if state == WAITS[1]:
                ended = {"status": "completed", "conclusion": state}
                found = [row | ended for row in found]
                rows = [row | ended if row["status"] == state else row for row in rows]
            (self.mac.top / "says" / f"gh run {self.name} {state}.json").write_text(
                json.dumps(found)
            )
        self.says("gh run", rows[:100])

    def thread(self, title="Job 1: x", status="completed", at="", **more):
        """Let T3 list one thread, always or only in its answer number `at`."""
        row = {
            "projectId": self.name,
            "threadId": THREAD,
            "title": title,
            "status": status,
            "settled": False,
        }
        waits = {"waitingForInput": False, "blockedOnThreadWait": False}
        self.says("t3 thread", [row | waits | {"pendingBackgroundTasks": []} | more], at=at)

    def write(self, name, value):
        (self.work / name).write_text(json.dumps(value))

    def log(self, line):
        """Add a line to the log. The page is older then."""
        with self.goal.open("a") as out:
            out.write(f"{line}\n")
        os.utime(self.goal, (time.time() + 5, time.time() + 5))

    def state_page(self, waits="Nothing.", first="Build the shelf."):
        """Write the page as an orchestrator does at the end, after the last line of the log."""
        texts = ("Two shelves.", "Nothing.", waits, first, f"- Work: {self.work}")
        names = ("Done", "Open, and why", "Waits for the user", "Next", "Where things lie")
        parts = [f"## {name}\n{text}\n" for name, text in zip(names, texts, strict=True)]
        self.page.write_text("\n".join([f"# {self.name}\n", *parts]))
        later = self.goal.stat().st_mtime + 1
        os.utime(self.page, (later, later))

    def check(self):
        return self.mac.call("check-project.py", "--settings", self.file)

    def finish(self):
        return self.mac.call("finish-project.py", "--settings", self.file)

    def start(self):
        """Start each program with the line that check-project.py prints, and wait for all."""
        code, said = self.check()
        self.mac.assertEqual(code, 0, said)
        lines = [row for row in said.splitlines() if row.startswith("START ")]
        self.mac.assertEqual(len(lines), len(PROGRAMS), said)
        started = []
        for line in lines:
            child = subprocess.Popen(
                line.partition(": ")[2], shell=True, env=self.mac.environment({}), cwd="/",
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
            )  # fmt: skip
            self.mac.children.append(child)
            started.append(child)
        self.wait_for_starts(started)
        return started

    def wait_for_starts(self, children):
        """Wait for every journal, then for registration to release the shared gate."""
        for child in children:
            journal = self.lead / f"rounds/{child.pid}.txt"
            self.mac.until(
                lambda child=child, journal=journal: child.poll() is not None or journal.exists()
            )
            if child.poll() is not None:
                self.mac.fail(child.communicate())
        with (self.lead / "start.lock").open("r+") as gate:
            fcntl.flock(gate, fcntl.LOCK_EX)
