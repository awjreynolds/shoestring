"""For the tests: one private project. Several may run at once from the same programs."""

import contextlib
import importlib.util
import json
import os
import subprocess
import sys
import time
from pathlib import Path

from git_for_tests import INIT, git_path
from world import PATIENCE, ended

os.environ["PATH"] = git_path()

HERE = Path(__file__).resolve().parent
SETTINGS = """state = "{0}/pulse"
repository = "{3}"
checkout = "{0}/checkout"
[threads]
word = "{1}"
gauge = ["python3", "-B", "{0}/gauge.py", "--json"]
[paths]
folder = "{0}/state"
goal = "{0}/goal.md"
checks_lock = "{0}/checks.lock"
refusals = "{0}/refusals.log"
dot_inbox = "{0}/dot-inbox"
worktrees = "{0}/trees"
[train]
work = "{2}"
release = "main"
[lead]
folder = "{0}/lead"
home = "{0}/home"
closed = "{0}/slots/CLOSED"
[handover]
join = ["python3", "-B", "scripts/join.py"]
check = ["python3", "-B", "scripts/checks.py", "--base"]
private = '/private-place/|(?<![A-Za-z])[Jj]ob [0-9]|@mail'
[handover.statements]
command = ["python3", "-B", "scripts/statements.py", "--write"]
file = "docs/statements.txt"
"""
PLAN = {
    "build": "claudeAgent",
    "effort": "low",
    "review": "codex",
    "why": "x",
    "benchmarks": "current",
    "states": {"claudeAgent": "normal", "codex": "normal"},
    "workers": {"claudeAgent": "claudeWorker", "codex": "codexWorker"},
    "models": {
        "claudeAgent": {
            "coding": ["claude-opus-5-6", "effort=low"],
            "small": ["claude-sonnet-5-6", "effort=medium"],
            "hard": ["claude-opus-5-6", "effort=high"],
            "review": ["claude-opus-5-6", "effort=high"],
        },
        "codex": {
            "coding": ["gpt-6.3-astra", "reasoningEffort=medium"],
            "small": ["gpt-6.3-astra", "reasoningEffort=medium"],
            "hard": ["gpt-6.3-astra", "reasoningEffort=high"],
            "hard proof": ["gpt-6.3-astra", "reasoningEffort=high"],
            "review": ["gpt-6.3-astra", "reasoningEffort=medium"],
            "risky review": ["gpt-6.3-astra", "reasoningEffort=high"],
        },
    },
}
T3 = """#!/bin/sh
echo "$(basename "$0") $*" >> "{top}/calls"
pwd >> "{top}/places"
if [ -z "$ONLY_START" ] || [ "$2" = start ]; then
  touch "{top}/busy"
  while [ -e "{top}/long" ]; do sleep 0.05; done
  rm -f "{top}/busy"
fi
[ "$1 $2" != "thread start" ] || {{
  cat > "{top}/sent"; cat "{top}/start-says"; exit "$(cat "{top}/start-ends")"
}}
[ "$1 $2" != "thread list" ] || {{ cat "{top}/threads"; exit; }}
echo "[]"
"""
# lockf belongs to macOS. Elsewhere this one takes the same lock.
LOCKF = """#!{python} -IS
import fcntl, subprocess, sys
with open(sys.argv[2], "a") as lock:
    fcntl.flock(lock, fcntl.LOCK_EX)
    sys.exit(subprocess.run(sys.argv[3:]).returncode)
"""
# GitHub for git: ssh starts git beside the bare repositories in $HUB.
SSH = """#!/bin/sh
[ "${1#*@}" = github.com ] || { echo "$1 is not GitHub" >&2; exit 1; }
eval "set -- $2"
exec git "${1#git-}" "$HUB${2%.git}"
"""


def github(folder, hub):
    """Return the environment in which `ssh://github.com/OWNER/NAME` is a folder below `hub`."""
    file = Path(folder) / "ssh"
    file.write_text(SSH)
    file.chmod(0o755)
    return {"GIT_SSH_COMMAND": str(file), "GIT_SSH_VARIANT": "simple", "HUB": str(hub)}


SHORT = """import os, runpy, shutil, sys, time, types
free = float(os.environ.get("FREE_GIB", 100)) * 2**30
shutil.disk_usage = lambda place: types.SimpleNamespace(free=free)
real = time.sleep
time.sleep = lambda seconds: real(min(seconds, 0.005))
sys.argv = [{program!r}, *{words!r}]
runpy.run_path({program!r}, run_name="__main__")
"""


def load(name, settings):
    """Return a program as a module of its own that reads these settings."""
    before = os.environ.get("FACTORY_SETTINGS")
    os.environ["FACTORY_SETTINGS"] = str(settings)
    try:
        spec = importlib.util.spec_from_file_location(name.partition(".")[0], HERE / name)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
    finally:
        os.environ.pop("FACTORY_SETTINGS")
        if before:
            os.environ["FACTORY_SETTINGS"] = before
    return module


class Project:
    """A checkout, a state, a queue and stand-ins for T3 and the gauge, for one settings file.

    `programs` is the folder of the loop that runs. `more` holds variables for every program.
    """

    def __init__(self, top, word="Job", work="next", repository="own/project", **shared):
        self.programs, self.more = shared.get("programs", HERE), shared.get("more", {})
        self.top, self.word = Path(top).resolve(), word
        self.state, self.lead, self.goal = (self.top / n for n in ("state", "lead", "goal.md"))
        for name in ("state/briefs", "lead", "bin", "pulse", "checkout"):
            (self.top / name).mkdir(parents=True, exist_ok=True)
        self.settings = self.top / "factory.toml"
        self.settings.write_text(SETTINGS.format(self.top, word, work, repository))
        self.goal.write_text("")
        self.gauge(PLAN)
        (self.top / "bin/t3").write_text(T3.format(top=self.top))
        (self.top / "bin/t3").chmod(0o755)
        self.children = []
        self.queue()
        self.enters({})
        self.says('{"threadId": "t7"}', 0)
        self.lists("t7")

    def gauge(self, plan):
        (self.top / "gauge.py").write_text(f"print({json.dumps(plan)!r})")

    def queue(self, *rows):
        """Write the queue. Each row changes a job that is ready."""
        jobs = []
        for row in rows:
            number = row.get("num", "7")
            job = {"num": number, "title": f"{self.word} {number}: x", "branch": f"b{number}"}
            job |= {"file": f"briefs/{number}.md", "base": "a" * 40, "cargo": False}
            jobs.append(job | row)
            (self.state / f"briefs/{number}.md").write_text("Do it.")
        (self.state / "briefs/rules.md").write_text("RULES. Be kind.")
        (self.state / "queue.json").write_text(json.dumps(jobs))
        if not (self.top / "checkout/.git").exists():
            subprocess.run(["git", *INIT, "-q", str(self.top / "checkout")], check=True)

    def says(self, text, end):
        """Set what T3 answers to a start."""
        (self.top / "start-says").write_text(text)
        (self.top / "start-ends").write_text(str(end))

    def lists(self, *names):
        rows = [{"threadId": n, "title": f"Other {n}", "status": "idle"} for n in names]
        self.threads(rows)

    def threads(self, rows):
        (self.top / "threads").write_text(json.dumps([{"projectId": "own"} | row for row in rows]))

    def enters(self, entries):
        """Write the entries as somebody saves them by hand."""
        (self.state / "dispatched.json").write_text(json.dumps(entries))

    def started(self):
        return json.loads((self.state / "dispatched.json").read_text())

    def starts(self):
        calls = self.top / "calls"
        rows = calls.read_text().splitlines() if calls.exists() else []
        return [row for row in rows if row.startswith("t3 thread start")]

    def told(self, words="NEEDS LEAD dispatch: "):
        return self.goal.read_text().count(words)

    def environment(self, more):
        path = {"PATH": f"{self.top}/bin:{os.environ['PATH']}", "HOME": str(self.top)}
        rest = {key: value for key, value in os.environ.items() if key != "FACTORY_SETTINGS"}
        return rest | path | self.more | more

    def call(self, program, *words, settings=True, folder=None, **more):
        """Run a short call to its end and return its code and both outputs."""
        first = ["bash"] if program.endswith(".sh") else [sys.executable, "-B"]
        named = ["--settings", str(self.settings)] if settings else []
        command = [*first, str(self.programs / program), *named, *map(str, words)]
        done = subprocess.run(
            command, cwd=folder or self.top, env=self.environment(more), text=True,
            capture_output=True, timeout=PATIENCE, check=False,
        )  # fmt: skip
        return done.returncode, done.stdout, done.stderr

    def begin(self, program="dispatch.py", *, refused=False, **more):
        """Start a program whose pauses take no time. Wait until it listens, as `watched` does."""
        path, words = str(self.programs / program), ["--settings", str(self.settings)]
        code = SHORT.format(program=path, words=words)
        return self.watched([sys.executable, "-B", "-c", code], more, refused=refused)

    def real(self, program="dispatch.py", *words, refused=False, **more):
        """Start a program as a lead does, with its real pauses."""
        path, named = str(self.programs / program), ["--settings", str(self.settings)]
        command = [sys.executable, "-B", path, *named, *words]
        return self.watched(command, more, refused=refused)

    def watched(self, command, more, *, refused=False):
        """Start a program and wait until it reads requests.

        It fails the test when the program ends before that, unless the test expects it `refused`.
        """
        child = subprocess.Popen(
            command, env=self.environment(more), text=True, cwd=self.top,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        )  # fmt: skip
        self.children.append(child)
        self.until(lambda: self.journal(child) or child.poll() is not None)
        # Read the file again: the program can write it and end between the two questions above.
        if not refused and not self.journal(child):
            raise AssertionError(ended(child))
        return child

    def end(self):
        """End what still runs."""
        for child in self.children:
            child.kill()
            with contextlib.suppress(ValueError):
                child.communicate()

    def journal(self, child):
        """Return what the file of a run says, without the lines that name the run and its code."""
        path = self.lead / f"rounds/{child.pid}.txt"
        rows = path.read_text().splitlines() if path.exists() else []
        return [row for row in rows if not row.startswith(("run ", "code "))]

    def ask(self, child):
        with (self.lead / f"rounds/{child.pid}.txt").open("a") as out:
            out.write("stop\n")

    def round(self, **more):
        """Do one round of the dispatcher and return what it said."""
        mark = self.state / "dispatch-round"
        mark.unlink(missing_ok=True)
        child = self.begin(**more)
        self.until(mark.exists)
        self.ask(child)
        return child.communicate(timeout=PATIENCE)

    def files(self):
        paths = (path for path in self.top.rglob("*") if path.is_file())
        return {str(path): path.stat().st_mtime_ns for path in paths}

    @staticmethod
    def until(check):
        end = time.time() + PATIENCE
        while not check():
            assert time.time() < end, "it did not happen"
            time.sleep(0.02)


class DispatchProject(Project):
    """Give every ready row a commit present in this checkout."""

    def queue(self, *rows):
        if rows and not hasattr(self, "base"):
            self.base = self.commit("initial")
        super().queue(*({"base": self.base} | row for row in rows))

    def commit(self, name):
        """Make a commit in the checkout and let the branch on GitHub point to it."""
        git = ["git", "-C", str(self.top / "checkout"), "-c", "user.name=t"]
        git += ["-c", "user.email=noreply@example.invalid"]
        subprocess.run([*git, "commit", "-q", "--allow-empty", "-m", name], check=True)
        ref = f"refs/remotes/origin/{name}"
        subprocess.run([*git, "update-ref", ref, "HEAD"], check=True)
        done = subprocess.run(
            [*git, "rev-parse", "HEAD"], text=True, capture_output=True, check=True
        )
        return done.stdout.strip()
