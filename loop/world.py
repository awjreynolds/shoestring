"""For the tests: a private factory with its own checkout, state and stand-in programs."""

import fcntl
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
# For a wait on something that must happen. It ends a hang, and a loaded Mac does not reach it.
PATIENCE = 120
SETTINGS = """[dot]
order = "{0}/drive/to-dot.md"
folders = ["{0}/drive", "{0}/loads"]
labels = ["a key of another program"]
[paths]
folder = "{0}/state"
goal = "{0}/goal.md"
[lead]
folder = "{0}/lead"
home = "a key of another program"
[[lead.children]]
name = "watcher"
command = ["python3", "-B", "{0}/old/stream.py", "--once"]
[[lead.children]]
name = "not of the loop"
command = ["python3", "-B", "/elsewhere/other.py"]
"""
# A round of a stand-in lasts as long as the file `long` exists. It begins with `busy`.
STAND_IN = """import sys, time
from pathlib import Path
sys.path.insert(0, {code!r})
import rounds
state, name = Path({state!r}), Path(__file__).stem
rounds.begin(state / f"{{name}}.lock")
while True:
    while name == "merge-when-green" and (state / "long").exists():
        (state / "busy").touch()
        time.sleep(0.02)
    (state / f"{{name}}-round").touch()
    rounds.rest(60)
"""
SHORT = """import runpy, sys, time
real = time.sleep
time.sleep = lambda seconds: real(min(seconds, 0.001))
sys.path.insert(0, {folder!r})
sys.argv = [{program!r}]
{more}
runpy.run_path({program!r}, run_name="__main__")
"""
# It stands for the session of a lead: it starts a program, says its number and waits for its end.
SESSION = """import subprocess, sys
child = subprocess.Popen(sys.argv[1:], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL)
print(child.pid, flush=True)
child.wait()
"""
LOOP = {
    "dispatch.py": (),
    "merge-when-green.py": ("run",),
    "stream.py": ("--once",),
    "watch-dot.py": (),
}


class Session:
    """A session that starts a program with these words, and can be killed without a warning.

    `more` goes to the start of the session.
    """

    def __init__(self, test, *words, **more):
        command = [sys.executable, "-B", "-c", SESSION, *map(str, words)]
        self.parent = subprocess.Popen(command, stdout=subprocess.PIPE, text=True, **more)
        test.addCleanup(self.end)
        self.pid = int(self.parent.stdout.readline())

    def kill(self):
        self.parent.kill()
        self.parent.wait()
        self.parent.stdout.close()

    def lives(self):
        """Say whether the program still runs. It is no child of the test."""
        done = subprocess.run(
            ["ps", "-o", "stat=", "-p", str(self.pid)], capture_output=True, text=True, check=False
        )
        return bool(done.stdout.strip()) and not done.stdout.strip().startswith("Z")

    def end(self):
        """End both. The number of the program counts only while it runs."""
        if self.lives():
            os.kill(self.pid, signal.SIGKILL)
        self.kill()


def is_free(lock):
    """Say whether nobody holds the lock of a program."""
    with lock.open("a") as file:
        try:
            fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return False
    return True


def waited_for(check):
    """Say for a failure what a wait asked: a method and its object, or a place in the code."""
    if hasattr(check, "__self__"):
        return f"{check.__qualname__} of {check.__self__}"
    code = check.__code__
    return f"{Path(code.co_filename).name}:{code.co_firstlineno}"


def ended(child):
    """Say for a failure how a program that has ended did so, with its words on standard error."""
    _, error = child.communicate(timeout=PATIENCE)
    return f"it ended with code {child.returncode}:\n{error}"


class World(unittest.TestCase):
    """A test with the private factory. `old` holds the stand-ins, `code` the moved programs."""

    def setUp(self):
        self.top = Path(self.enterContext(tempfile.TemporaryDirectory(prefix="loop-"))).resolve()
        self.old, self.state, self.lead, self.drive, self.loads = (
            self.top / name for name in ("old", "state", "lead", "drive", "loads")
        )
        self.code = self.top / "factory/loop"
        for folder in (self.old, self.state, self.drive, self.loads, self.code):
            folder.mkdir(parents=True)
        for name in ("disk.py", "factory_settings.py", "safe_write.py"):
            shutil.copy(HERE.parent / name, self.code.parent)
        for name in ("rounds.py", "own_code.py", "state_owner.py", "watch-dot.py"):
            shutil.copy(HERE / name, self.code)
        self.settings = self.top / "factory.toml"
        self.settings.write_text(SETTINGS.format(self.top))
        for name in LOOP.keys() - {"watch-dot.py"}:
            text = STAND_IN.format(state=str(self.state), code=str(self.code))
            (self.old / name).write_text(text)
        (self.drive / "from-dot.md").write_text("fine\n")
        self.seen, self.beat = self.state / "dot-seen.json", self.state / "dot-round"

    def path(self, program):
        return (self.code if program == "watch-dot.py" else self.old) / program

    def start(self, *words, folder=None, **more):
        """Start Python with the private settings. `more` holds other variables."""
        return subprocess.Popen(
            [sys.executable, "-B", *map(str, words)],
            env=os.environ | {"HOME": str(self.top), "FACTORY_SETTINGS": str(self.settings)} | more,
            cwd=folder or self.old,
            text=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )

    def call(self, *words, **more):
        """Run a short call to its end and return its code and both outputs."""
        child = self.start(*words, **more)
        self.addCleanup(child.kill)
        said = child.communicate(timeout=PATIENCE)
        return child.returncode, *said

    def begin(self, *words, refused=False):
        """Start a program and wait until it reads requests.

        It fails the test when the program ends before that, unless the test expects it `refused`.
        """
        child = self.start(*words)
        self.addCleanup(child.communicate)
        self.addCleanup(child.kill)
        self.until(lambda: self.journal(child) or child.poll() is not None)
        # Read the file again: the program can write it and end between the two questions above.
        if not refused and not self.journal(child):
            self.fail(ended(child))
        return child

    def quick(self, path, more="", *, refused=False):
        """Start a program whose pauses take no time. `more` is code that runs before it."""
        code = SHORT.format(folder=str(path.parent), program=str(path), more=more)
        return self.begin("-c", code, refused=refused)

    def file(self, child):
        return self.lead / f"rounds/{child.pid}.txt"

    def journal(self, child):
        """Return what the file of a run says, without the lines that name the run and its code."""
        rows = self.file(child).read_text().splitlines() if self.file(child).exists() else []
        return [row for row in rows if not row.startswith(("run ", "code "))]

    def ask(self, child):
        with self.file(child).open("a") as out:
            out.write("stop\n")

    def until(self, check):
        end = time.time() + PATIENCE
        while not check():
            if time.time() >= end:
                self.fail(f"after {PATIENCE} s it did not happen: {waited_for(check)}")
            time.sleep(0.02)
