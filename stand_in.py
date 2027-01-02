"""For the tests: a private factory with an `origin`, a list of projects and stand-in programs."""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

from loop.git_for_tests import CLONE, INIT, git_path

HERE = Path(__file__).resolve().parent
sys.path.append(str(HERE / "loop"))
from project import PLAN, DispatchProject

FILES = (
    *("start.py", "update.py", "project_list.py", "checkout.py", "factory_settings.py"),
    *("safe_write.py", "loop/rounds.py", "loop/state_owner.py", "loop/watch-dot.py"),
    *("loop/own_code.py", "disk.py"),
)
IDENTITY = {
    f"GIT_{who}_{what}": text
    for who in ("AUTHOR", "COMMITTER")
    for what, text in (("NAME", "Nobody"), ("EMAIL", "nobody@users.noreply.github.com"))
}
# A project that starts one program of the factory and one stand-in of its own.
SETTINGS = """
checkout = "{top}/checkout"
[lead]
folder = "{top}/state"
home = "a key of another program"
[[lead.children]]
name = "dispatcher"
command = ["python3", "-B", "{top}/programs/dispatch.py"]
[[lead.children]]
name = "watcher of Dot"
command = ["python3", "-B", "{factory}/loop/watch-dot.py", "--settings", "{top}/project.toml"]
[[programs]]
name = "memory alarm"
mark = "{top}/alarm-round"
[[programs]]
name = "dispatcher"
mark = "{top}/dispatch-round"
[paths]
folder = "{top}/state"
[dot]
order = "{top}/to-dot.md"
folders = ["{top}/checkout"]
"""
# A program that registers at the factory, as those of the loop do. Then the file `began` is there.
HOLDER = """import os, sys, time
os.environ["FACTORY_SETTINGS"] = {settings!r}
sys.path.insert(0, {loop!r})
import rounds
from pathlib import Path
rounds.begin(Path({state!r}, "holder.lock"))
Path({state!r}, "began").touch()
time.sleep(60)
"""
ENTRY = """
[[projects]]
name = "{name}"
checkout = "{top}/checkout"
settings = "{settings}"
slots = 0
"""


# T3 of a machine with two projects. It knows a project only by the folder of the call.
T3 = """#!/bin/sh
top=$(dirname "$(pwd -P)")
[ -e "$top/threads" ] || { echo "no project $PWD" >&2; exit 1; }
echo "t3 $*" >> "$top/calls"
case "$1 $2" in
  "thread start") cat > "$top/sent"; cat "$top/start-says" ;;
  "thread list") cat "$top/threads" ;;
  "thread show") echo '{"thread": {"pendingRequestCount": 0}, "messages": []}' ;;
esac
"""
# Python reads it at its start, so the programs run as they are, with short pauses.
QUICK = """import shutil, time, types
real = time.sleep
time.sleep = lambda seconds: real(min(seconds, 0.005))
shutil.disk_usage = lambda place: types.SimpleNamespace(free=2**40)
"""
DISPATCHER = """
[[lead.children]]
name = "dispatcher"
command = ["python3", "-B", "{program}", "--settings", "{settings}"]
"""


class World(unittest.TestCase):
    """A test with the factory of a user: a clone of `origin` that stands at the release v0.1.0."""

    files = FILES

    @classmethod
    def setUpClass(cls):
        cls.template = Path(cls.enterClassContext(tempfile.TemporaryDirectory())) / "world"

    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="factory-test-")
        self.top = Path(self.enterContext(temporary)).resolve()
        self.source, self.factory = self.top / "source", self.top / "factory"
        self.list = self.top / ".config/shoestring/machine.toml"
        if self.template.exists():
            shutil.copytree(self.template, self.top, dirs_exist_ok=True)
            self.git("remote", "set-url", "origin", self.source)
            return
        self.list.parent.mkdir(parents=True)
        self.source.mkdir()
        self.git(*INIT, "-q", "-b", "main", where=self.source)
        for name in self.files:
            (self.source / name).parent.mkdir(exist_ok=True)
            shutil.copy(HERE / name, self.source / name)
        (self.source / ".gitignore").write_text("__pycache__/\nmine.txt\n")
        self.publish("0.1.0", "The first one.")
        self.git(*CLONE, "-q", self.source, self.factory, where=self.top)
        self.git("switch", "-q", "--detach")
        shutil.copytree(self.top, self.template)

    def git(self, *words, where=None):
        command = ["git", *map(str, words)]
        done = subprocess.run(
            command, cwd=where or self.factory, env=self.environment(), capture_output=True,
            text=True, check=False,
        )  # fmt: skip
        self.assertEqual(done.returncode, 0, done.stderr)
        return done.stdout.strip()

    def environment(self, **more):
        drop = {"FACTORY_MACHINE", "FACTORY_SETTINGS"}
        drop |= {"CLAUDECODE", "CLAUDE_CODE_BRIDGE_SESSION_ID"}
        kept = {
            key: value
            for key, value in os.environ.items()
            if key not in drop and not key.startswith("GIT_")
        }
        kept["PATH"] = git_path()
        return kept | IDENTITY | {"HOME": str(self.top), "GIT_CONFIG_NOSYSTEM": "1"} | more

    def publish(self, version, news, **files):
        """Commit a version with some changed files on main of `origin`, and tag it."""
        log = self.source / "CHANGELOG.md"
        old = log.read_text().removeprefix("# Changelog\n") if log.exists() else ""
        log.write_text(f"# Changelog\n\n## {version}\n\n{news}\n{old}")
        (self.source / "VERSION").write_text(f"{version}\n")
        self.commit(f"Version {version}", files)
        self.git("tag", "-a", f"v{version}", "-m", "a release", where=self.source)

    def commit(self, message, files):
        """Commit on main of `origin`. A name `loop__x_py` stands for the file loop/x.py."""
        for name, text in files.items():
            path = self.source / name.replace("__", "/").replace("_py", ".py").replace(
                "_toml", ".toml"
            )
            if text is None:
                path.unlink()
            else:
                path.write_text(text)
        self.git("add", "-A", where=self.source)
        self.git("commit", "-q", "-m", message, where=self.source)

    def project(self, name):
        """Make a project with its state and put it into the list. Return its folder."""
        top = self.top / name
        for part in ("checkout", "state", "programs"):
            (top / part).mkdir(parents=True)
        (top / "programs/dispatch.py").write_text("import time\ntime.sleep(60)\n")
        (top / "project.toml").write_text(SETTINGS.format(top=top, factory=self.factory))
        (top / "state/place.md").write_text(f"# The page\n\nThe work of {name}.\nMore.\n")
        (top / "state/continue.md").write_text(f"You are the orchestrator of {name}.\n")
        with self.list.open("a") as out:
            out.write(ENTRY.format(name=name, top=top, settings=top / "project.toml"))
        return top

    def begin(self, top):
        """Start the stand-in program of a project and wait until the list of processes has it."""
        script = top / "programs/dispatch.py"
        child = subprocess.Popen([sys.executable, "-B", script])
        self.addCleanup(child.wait)
        self.addCleanup(child.kill)
        end = time.time() + 20
        while str(script) not in self.commands(child):
            self.assertLess(time.time(), end, "the program did not begin")
            time.sleep(0.02)
        return child

    def holder(self, top, name="dispatch.py"):
        """Write a program of a project that registers at the factory. Return its file."""
        file = top / "programs" / name
        settings, state, loop = top / "project.toml", top / "state", self.factory / "loop"
        text = HOLDER.format(settings=str(settings), state=str(state), loop=str(loop))
        file.write_text(text)
        return file

    def begin_holder(self, top, name="dispatch.py"):
        """Start such a program and wait until it has registered."""
        child = subprocess.Popen([sys.executable, "-B", self.holder(top, name)])
        self.addCleanup(child.wait)
        self.addCleanup(child.kill)
        end = time.time() + 20
        while not (top / "state/began").exists():
            self.assertLess(time.time(), end, "the program did not register")
            self.assertIsNone(child.poll(), "the program ended")
            time.sleep(0.02)
        return child

    def commands(self, child):
        asked = ["ps", "-wwo", "command=", "-p", str(child.pid)]
        return subprocess.run(asked, capture_output=True, text=True, check=False).stdout

    def call(self, program, *words, **more):
        """Run a program of the factory and return its code and both outputs."""
        command = [sys.executable, "-B", self.factory / program, *words]
        done = subprocess.run(
            list(map(str, command)), cwd=self.top, env=self.environment(**more),
            capture_output=True, text=True, timeout=60, check=False,
        )  # fmt: skip
        return done.returncode, done.stdout, done.stderr

    def fake_git(self, text):
        """Put a shell script before git. It sees the words of a call, and the real one as $GIT."""
        folder = self.top / "bin"
        folder.mkdir(exist_ok=True)
        real = shutil.which("git", path=git_path())
        (folder / "git").write_text(f'#!/bin/sh\nGIT={real}\n{text}\nexec "$GIT" "$@"\n')
        (folder / "git").chmod(0o755)
        return {"PATH": f"{folder}{os.pathsep}{os.environ['PATH']}"}


def dispatch_home(home):
    """Give the start rules of the private dispatcher the builder named in PLAN."""
    file = home / ".config/shoestring/delegation.toml"
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_text(
        '[[subscriptions]]\nvendor = "anthropic"\nplan = ""\n'
        'lead = "claudeAgent"\nworker = "claudeWorker"\n'
    )


class TwoProjects(World):
    """Two projects `north` and `south` that run from one factory under one HOME.

    Their folders have the same name `app`, and their threads the same word and the same numbers.
    """

    files = (
        *FILES,
        *(
            f"loop/{name}.py"
            for name in ("dispatch", "stream", "watch", "brief", "grants", "red_runs", "runners")
        ),
        "inbox.py",
        "loop/job_rows.py",
        "machine/shares.py",
        "delegation/policy.toml",
        *(f"delegation/{name}.py" for name in ("policy", "fuel", "thread", "priority")),
    )

    def setUp(self):
        super().setUp()
        dispatch_home(self.top)
        (self.factory / "pulse").mkdir()
        for name in ("loop/archive.py", "pulse/pulse.py"):
            (self.factory / name).touch()
        (self.factory / "loop/usage.py").write_text("print('now 5.0% after 1 h')")
        self.shared, quick = self.top / "shared", self.top / "quick"
        for folder in (self.shared, quick):
            folder.mkdir()
        (self.shared / "t3").write_text(T3)
        (self.shared / "t3").chmod(0o755)
        (quick / "sitecustomize.py").write_text(QUICK)
        self.north, self.south = self.member("north"), self.member("south")

    def member(self, name):
        """Make one of the two projects. A job 7 is ready, and a thread of job 3 runs."""
        more = self.environment(
            PATH=f"{self.shared}{os.pathsep}{os.environ['PATH']}",
            PYTHONPATH=str(self.top / "quick"),
        )
        programs = self.factory / "loop"
        one = DispatchProject(
            self.top / name / "app", repository=f"own/{name}", programs=programs, more=more
        )
        self.addCleanup(one.end)
        with one.settings.open("a") as out:
            out.write(DISPATCHER.format(program=programs / "dispatch.py", settings=one.settings))
        now = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        row = {
            "projectId": name,
            "status": "running",
            "latestRunId": "r1",
            "updatedAt": now,
            "createdAt": now,
        }
        titles = {f"{name}-3": f"Job 3: {name}", f"{name}-7": "It gets the title later"}
        one.threads([row | {"threadId": key, "title": title} for key, title in titles.items()])
        one.queue({"title": f"Job 7: {name}"})
        one.says(json.dumps({"threadId": f"{name}-7"}), 0)
        # The plan was told already. So only an event of the test wakes a watcher.
        known = json.dumps(PLAN, sort_keys=True)
        (one.state / "fuel.json").write_text(known)
        (one.lead / "place.md").write_text(f"# The page\n\nThe work of {name}.\n")
        with self.list.open("a") as out:
            out.write(ENTRY.format(name=name, top=one.top, settings=one.settings))
        return one
