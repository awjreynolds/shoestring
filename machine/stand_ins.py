"""A private machine for the tests: its own slots, settings, projects and alarm.

sysctl, ps, vm_stat, top and osascript are stand-ins that print a file, so no test needs a
full memory. The limit of one job is 300 MB. Outside macOS /proc answers the two questions about the memory of a process.
"""

import fcntl
import importlib.util
import os
import select
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
import types
import unittest
import uuid
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.append(str(HERE.parent))
from loop.git_for_tests import INIT
from loop.world import PATIENCE

HOLD = (
    "import os, time; token = '{token}'; block = os.urandom(2**20) * {size}; time.sleep({seconds})"
)
LAUNCHER = """import importlib.util, os, sys
os.environ["FACTORY_MACHINE"] = {settings!r}
sys.path.insert(0, {here!r})
import stand_ins
main = stand_ins.{load}.main
if __name__ == "__main__":
    main()
"""


def proc_members(group):
    """Return the processes of a group, as Linux tells them."""
    found = []
    for stat in Path("/proc").glob("[0-9]*/stat"):
        try:
            fields = stat.read_text().rpartition(")")[2].split()
        except OSError:
            continue
        if int(fields[2]) == group:
            found.append(int(stat.parent.name))
    return found


def proc_footprint(pid):
    """Return the memory of a process, or 0 for one of another user, as macOS does."""
    try:
        if os.stat(f"/proc/{pid}").st_uid != os.getuid():
            return 0
        return int(Path(f"/proc/{pid}/statm").read_text().split()[1]) * os.sysconf("SC_PAGE_SIZE")
    except OSError:
        return 0


def load_file(name):
    spec = importlib.util.spec_from_file_location("under_test", HERE / name)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def free_disk(place):
    """Return an empty disk, or the free space that a test wrote beside the slots."""
    planted = Path(os.environ.get("FACTORY_MACHINE", "")).parent / "free-gib"
    free = float(planted.read_text()) if planted.exists() else 2**10
    return types.SimpleNamespace(free=free * 2**30)


def load():
    """Return heavy.py as a module with the small limit of the tests."""
    heavy = load_file("heavy.py")
    heavy.disk.shutil = types.SimpleNamespace(disk_usage=free_disk)

    # Signal each retry to the parent. Keep real deadlines and make the next look sooner.
    def pause(seconds):
        if seconds in (1, 0.2, 0.5):
            (heavy.DIRECTORY / f"poll-{os.getpid()}-{seconds}").touch()
            time.sleep(0.05 if seconds == 1 else 0.01)
        else:
            time.sleep(seconds)

    heavy.time = types.SimpleNamespace(**(vars(time) | {"sleep": pause}))
    heavy.JOB_LIMIT = 300 * 2**20
    if sys.platform != "darwin":
        heavy.group_members, heavy.footprint = proc_members, proc_footprint
        heavy.name_of = lambda pid: f"process {pid}"
    return heavy


def load_stuck():
    """No new mark will come. Advance both clocks by each requested wait."""
    heavy = load()
    now = time.time_ns()

    def advance(seconds):
        nonlocal now
        now += round(seconds * 10**9)

    heavy.time.sleep = advance
    heavy.time.time_ns = lambda: now
    heavy.time.monotonic = lambda: now / 10**9
    return heavy


def load_line():
    """Read the planted level directly when dozens of jobs poll at once."""
    heavy = load()
    heavy.memory_left = lambda: int((heavy.DIRECTORY.parent / "level").read_text())
    return heavy


def load_with_keeper(place, line):
    """Return heavy.py with a keeper that does LINE just before the line that begins with PLACE."""
    heavy = load()
    before, after = heavy.KEEPER.split(f"\n    {place}")
    heavy.KEEPER = f"{before}\n    {line}\n    {place}{after}"
    return heavy


def load_alarm(program, bad_start=False, **numbers):
    """Return watch-memory.py as a module that looks more often and starts PROGRAM as the alarm."""
    sys.modules["heavy"] = load()
    alarm = load_file("watch-memory.py")
    alarm.PROGRAM, alarm.PAUSE = program, 0.05
    folder = Path(program).parent

    def pause(seconds):
        if seconds == alarm.PAUSE:
            (folder / "round-ended").touch()
        elif seconds == 0.1:
            (folder / "asked-for-lock").touch()
        time.sleep(seconds)

    def after_bad_rounds(read, write, errors, seconds):
        # Check the real readiness socket once the child has failed two rounds.
        if not wait_until(lambda: alarm.heavy.LOG.read_text().count("BAD ROUND") >= 2, seconds):
            raise AssertionError("the alarm did not finish two bad rounds")
        return select.select(read, write, errors, 0)

    alarm.time = types.SimpleNamespace(**(vars(time) | {"sleep": pause}))
    if bad_start:
        alarm.select = types.SimpleNamespace(select=after_bad_rounds)
    for name, number in numbers.items():
        setattr(alarm, name, number)
    return alarm


def hold(token, size, seconds=2 * PATIENCE):
    """Return a command that keeps SIZE MB for SECONDS. As it is, it outlives each wait."""
    return [sys.executable, "-c", HOLD.format(token=token, size=size, seconds=seconds)]


def pids_with(*tokens):
    listing = subprocess.check_output(["ps", "-axo", "pid=,command="], text=True)
    return [
        int(line.split()[0])
        for line in listing.splitlines()
        if any(token in line for token in tokens)
    ]


def wait_until(condition, seconds):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if condition():
            return True
        time.sleep(0.02)
    return False


def git(*words):
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *words], check=True)


class Alarm:
    """An alarm in this process: it holds the lock and marks until it is stuck or dead."""

    def __init__(self, lock, mark):
        self.mark, self.file = mark, open(lock, "w")  # noqa: SIM115 - held until it dies
        fcntl.flock(self.file, fcntl.LOCK_EX)
        self.go, self.over = threading.Event(), threading.Event()
        self.mutex = threading.Lock()
        self.thread = threading.Thread(target=self.beat, daemon=True)
        mark.touch()
        self.go.set()
        self.thread.start()

    def beat(self):
        while not self.over.wait(0.01):
            with self.mutex:
                if self.go.is_set():
                    self.mark.touch()

    def stick(self):
        with self.mutex:
            self.go.clear()

    def die(self):
        self.over.set()
        self.thread.join()
        self.file.close()


class Machine(unittest.TestCase):
    """One private machine. `first` is the checkout of its first project."""

    projects = (("first", 6),)

    @classmethod
    def setUpClass(cls):
        top = Path(cls.enterClassContext(tempfile.TemporaryDirectory())).resolve()
        cls.empty, cls.tool = top / "checkout", top / "tool"
        git(*INIT, "-q", str(cls.empty))
        # macOS checks new executables. Change the answer, keeping the executable.
        cls.tool.write_text('#!/bin/sh\n. "$0.answer"\n')
        cls.tool.chmod(0o755)

    def setUp(self):
        self.folder = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, self.folder)
        self.slots = self.folder / "slots"
        self.slots.mkdir()
        self.danger, self.work = self.slots / "CLOSED", self.slots / "CLOSED-FOR-WORK"
        self.memory = self.slots / "CLOSED-FOR-MEMORY"
        self.mark, self.lock = self.folder / "memory-round", self.folder / "memory-alarm.lock"
        for name, _ in self.projects:
            shutil.copytree(self.empty, self.folder / name)
        self.first = self.folder / self.projects[0][0]
        self.settings = self.folder / "machine.toml"
        self.write_settings("[alarm]\nround_seconds = 15\n")
        self.program = self.folder / "heavy.py"
        self.write_launcher(self.program, "load()")
        (self.folder / "bin").mkdir()
        self.level = self.folder / "level"
        self.level.write_text("70\n")
        self.fake("sysctl", f"exec cat '{self.level}'")
        self.environment = os.environ | {"PATH": f"{self.folder / 'bin'}:{os.environ['PATH']}"}
        self.keeper = Alarm(self.lock, self.mark)
        self.addCleanup(lambda: self.keeper.die())
        self.token = uuid.uuid4().hex
        self.addCleanup(self.end_leftovers)

    def write_settings(self, more="", slots=6):
        rows = [f'[queue]\nfolder = "{self.slots}"\nslots = {slots}\n']
        for name, share in self.projects:
            rows.append(
                f'[[projects]]\nname = "{name}"\ncheckout = "{self.folder / name}"\n'
                f"slots = {share}\n"
            )
        new = self.settings.with_suffix(".new")
        new.write_text(more + "\n" + "\n".join(rows))
        new.replace(self.settings)

    def write_launcher(self, program, load):
        words = {"settings": str(self.settings), "here": str(HERE), "load": load}
        program.write_text(LAUNCHER.format(**words))

    def fake(self, name, line):
        path = self.folder / "bin" / name
        new = path.with_suffix(".answer.new")
        new.write_text(line + "\n")
        new.replace(path.with_suffix(".answer"))
        if not path.exists():
            path.symlink_to(self.tool)

    def fake_second_look(self, line):
        """Let the second question for the free memory do LINE first: just before the start."""
        seen = self.folder / "seen"
        self.fake(
            "sysctl",
            f"if test -e '{seen}'; then {line}; fi; touch '{seen}'\nexec cat '{self.level}'",
        )

    def end_leftovers(self):
        for pid in pids_with(self.token, str(self.folder)):
            try:
                os.kill(pid, signal.SIGKILL)
            except ProcessLookupError:
                continue

    def module(self):
        os.environ["FACTORY_MACHINE"] = str(self.settings)
        self.addCleanup(os.environ.pop, "FACTORY_MACHINE", None)
        return load()

    def start(self, *command, cwd=None, program=None, stdin=None):
        return subprocess.Popen(
            [sys.executable, "-B", str(program or self.program), *command],
            cwd=cwd or self.first,
            stdin=stdin,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            env=self.environment,
        )

    def finish(self, *command, seconds=PATIENCE, cwd=None, program=None):
        started = time.monotonic()
        job = self.start(*command, cwd=cwd, program=program)
        try:
            _, errors = job.communicate(timeout=seconds)
        except subprocess.TimeoutExpired:
            job.kill()
            job.communicate()
            self.fail(f"the job still ran after {seconds} seconds")
        return job.returncode, errors, time.monotonic() - started

    def taken(self):
        return len([slot for slot in self.slots.glob("slot-*") if slot.read_text()])

    def running(self, count):
        """Whether so many jobs run: each has its slot and has left the line."""
        return self.taken() == count and not list((self.slots / "line").glob("*"))

    def blocked(self, cwd=None, before=""):
        """Run a command until ends_well closes its input, even on a busy machine."""
        job = self.start("sh", "-c", before + "cat >/dev/null", cwd=cwd, stdin=subprocess.PIPE)
        self.addCleanup(job.stdin.close)
        return job

    def tickets(self):
        """Return the tickets that name their job: the queue creates the file before it writes."""
        return [path for path in (self.slots / "line").glob("*") if path.stat().st_size]

    def waiting(self, count):
        self.assertTrue(wait_until(lambda: len(self.tickets()) == count, PATIENCE))

    def still_waits(self, job, pause=1):
        """See a full retry after the last change, even if another was already underway."""
        mark = self.slots / f"poll-{job.pid}-{pause}"
        for _ in range(2):
            mark.unlink(missing_ok=True)
            self.assertTrue(wait_until(lambda: mark.exists() or job.poll() is not None, PATIENCE))
            self.assertIsNone(job.poll(), job.args)

    def ends_well(self, job, seconds=PATIENCE):
        _, errors = job.communicate(timeout=seconds)
        self.assertEqual(job.returncode, 0, errors)
        return errors
