"""What the memory alarm tells beside its gate: traffic, a queue that memory holds, growth.

Nothing here holds a command back or the alarm up: all but `vm_stat` runs in a thread of its own.
A program appears with its name alone, never with a file or a window.
The two files lie in the folder of the queue: capacity.py shows HELD, loop/watch.py tells both.
"""

import collections
import contextlib
import ctypes
import itertools
import os
import re
import subprocess
import time
from pathlib import Path
from threading import Event, Thread

import shares
from keeper import libproc
from shares import GROWTH, HELD

import safe_write

COUNTERS = ("Compressions", "Swapouts", "Decompressions", "Swapins")
TRAFFIC_ANSWER, TOP_ANSWER = 0.15, 20
WINDOW, WAIT, CALM, HOUR = 30, 600, 30, 3600
# A program grows when it is so many GB larger at each look. Less is the noise of a flat one.
LOOKS, STEP = 6, 0.1
LARGEST = 3
UNITS = {"B": 2**-30, "K": 2**-20, "M": 2**-10, "G": 1, "T": 2**10}
ROW = re.compile(r"^(\d+)\S*\s+(\d+)\s+(\d+)\s+([\d.]+)([BKMGT])", re.MULTILINE)
SCRIPT = "on run argv\ndisplay notification (item 1 of argv) with title (item 2 of argv)\nend run"


class Traffic:
    """Pages a second that memory moves out, back, and both at once: the highest WINDOW seconds."""

    def __init__(self):
        self.looks, self.highest = collections.deque(), None

    def look(self, now):
        """Read the counters. Without an answer the next one covers the gap."""
        try:
            text = subprocess.check_output(["vm_stat"], text=True, timeout=TRAFFIC_ANSWER)
            found = dict(re.findall(r"^(\w+):\s+(\d+)\.$", text, re.MULTILINE))
            counts = [int(found[name]) for name in COUNTERS]
        except (OSError, ValueError, KeyError, subprocess.SubprocessError):
            return
        self.add(now, counts)

    def add(self, now, counts):
        """Compare with the look WINDOW seconds ago. Counters that began anew begin the time anew."""
        if self.looks and any(
            new < old for new, old in zip(counts, self.looks[-1][1], strict=True)
        ):
            self.looks.clear()
        self.looks.append((now, counts))
        while len(self.looks) > 1 and now - self.looks[1][0] >= WINDOW:
            self.looks.popleft()
        seconds = now - self.looks[0][0]
        if not WINDOW <= seconds < 2 * WINDOW:
            return
        moved = [new - old for new, old in zip(counts, self.looks[0][1], strict=True)]
        out, back = sum(moved[:2]) / seconds, sum(moved[2:]) / seconds
        rates = (out, back, min(out, back))
        self.highest = tuple(map(max, rates, self.highest or rates))

    def words(self):
        """Return the highest rates since the last call."""
        rates, self.highest = self.highest, None
        if rates is None:
            return "traffic unknown"
        return "traffic out {:.0f}, back {:.0f}, both {:.0f} pages/s".format(*rates)


def path_of(pid):
    """Return the file of a process, or an empty text when it has ended."""
    path = ctypes.create_string_buffer(4096)
    length = libproc().proc_pidpath(pid, path, len(path))
    return path.raw[: max(length, 0)].decode("utf-8", "replace")


def program_of(path):
    """Return the app of a helper, or the name of the file. No other folder gives a name."""
    if app := re.search(r"/([^/]+)\.app/", path):
        return app[1]
    version = re.search(r"([^/]+)/versions/[\d.]+$", path)
    name = version[1] if version else path.rpartition("/")[2]
    return "a program without a name" if re.fullmatch(r"[\d.]+", name) else name


def outside(folder):
    """Return the time and the GB of each program that no slot of the queue runs."""

    def groups():
        return {row.get("group") for row in shares.holders(folder, {}).values()}

    # A command may end or start while `top` looks.
    inside = groups()
    words = ["top", "-l", "1", "-stats", "pid,ppid,pgrp,mem"]
    text = subprocess.check_output(words, text=True, timeout=TOP_ANSWER)
    inside |= groups()
    found = {int(row[0]): (int(row[1]), int(row[2]), row[3:]) for row in ROW.findall(text)}
    if not found:
        raise ValueError("top lists no process")

    def in_slot(pid):
        for _ in found:  # A table in which the parents run in a circle ends too.
            if pid not in found or pid <= 1:
                return False
            pid, group, _ = found[pid]
            if group in inside:
                return True
        return False

    sizes = collections.Counter()
    for pid, (_, _, (size, unit)) in found.items():
        if not in_slot(pid) and (name := program_of(path_of(pid))):
            sizes[name] += float(size) * UNITS[unit]
    return time.strftime("%H:%M"), sizes


def send(text, title="Build queue"):
    """Show one notice of macOS. The text is an argument, so no name in it is read as a script."""
    words = ["osascript", "-e", SCRIPT, text, title]
    subprocess.run(words, capture_output=True, timeout=TOP_ANSWER, check=True)


class Notice:
    """Tell of commands that wait and of programs outside, in a thread of its own.

    The alarm hands over the facts of each look and never waits. The thread takes the newest ones.
    Whatever fails here, the alarm goes on. `since` tells when memory began to hold each waiting
    command, `free` since when it holds none. `wanted` is what the files do not say yet.
    """

    def __init__(self, folder, say, held, why):
        self.folder, self.say, self.held, self.why = Path(folder), say, held, why
        self.facts, self.fresh, self.gone, self.errors = None, Event(), False, {}
        self.due, self.readings, self.growing = float("-inf"), collections.deque(maxlen=LOOKS), {}
        self.since, self.free, self.wanted = {}, None, {}
        # An alarm that starts again does not repeat the notice of the one before.
        self.told = os.path.exists(self.folder / HELD)
        self.thread = Thread(target=self.run, daemon=True)
        with contextlib.suppress(RuntimeError, MemoryError):  # `look` says that it does not run.
            self.thread.start()

    def log(self, text):
        self.say(f"{time.strftime('%d %b %H:%M:%S')} {text}")

    def look(self, *facts):
        """Hand over the time, the level and the GB of the builds."""
        self.facts = facts
        self.fresh.set()
        if not self.gone and not self.thread.is_alive():
            self.gone = True
            self.log("the thread for notices does not run. The alarm goes on without notices")

    def run(self):
        while True:
            self.fresh.wait()
            self.fresh.clear()
            self.step(*self.facts)

    def step(self, now, level, _):
        self.attempt("growth", self.grow, now)
        self.attempt("wait", self.wait, now, level)
        for name in (HELD, GROWTH):
            self.attempt(name, self.put, name)

    def attempt(self, what, call, *words):
        """Return the answer of a call, or None after a line about its error, once in a row."""
        try:
            answer = call(*words)
        except (Exception, SystemExit) as error:  # noqa: BLE001 - no error may end the notices
            if self.errors.get(what) != repr(error):
                self.log(f"no answer for the notice, {what}: {error!r}")
            self.errors[what] = repr(error)
            return None
        self.errors.pop(what, None)
        return answer

    def put(self, name):
        """Bring one file up to date. After an error the next look tries again."""
        text = self.wanted.get(name)
        if text:
            safe_write.replace(self.folder / name, text)
        elif text is not None:
            (self.folder / name).unlink(missing_ok=True)
        self.wanted[name] = None

    def wait(self, now, level):
        """Tell once when memory has held a command for WAIT seconds, and when it holds none."""
        if first := self.first(now, level):
            if now - first[0] >= WAIT and not self.told:
                self.tell()
            return
        self.free = now if self.free is None else self.free
        if now - self.free >= CALM:
            self.since = {}
            if self.told:
                self.told, self.wanted[HELD] = False, ""
                self.log("memory holds the build queue no longer")

    def first(self, now, level):
        """Return since when memory holds the command that it holds longest, or None."""
        waiting = self.held(level)
        if not waiting:
            return None
        self.free, begun = None, (now, time.strftime("%H:%M"))
        self.since = {name: self.since.get(name, begun) for name in waiting}
        return min(self.since.values())

    def tell(self):
        """Show the notice with the largest programs, when memory still holds the queue."""
        reading = self.attempt("top", outside, self.folder)
        # `top` can take long, so the newest facts decide.
        now, level, total = self.facts
        first = self.first(now, level)
        if first is None or now - first[0] < WAIT:
            return
        text = f"Build queue waits for memory since {first[1]}: {self.why(level, total)}."
        if reading:
            largest = reading[1].most_common(LARGEST)
            text += f" Outside the factory: {', '.join(self.sized(*row) for row in largest)}."
        self.told, self.wanted[HELD] = True, text + "\n"
        self.log(text)
        self.attempt("osascript", send, text)

    def sized(self, name, size):
        """Say how large a program is, and what it grew since the first hourly look that has it."""
        clock, before = next((row for row in self.readings if name in row[1]), ("", {name: size}))
        grown = size - before[name]
        more = f" (+{grown:.1f} GB since {clock})" if grown >= STEP else ""
        return f"{name} {size:.1f} GB{more}"

    def grow(self, now):
        """Once an hour tell each program that was larger at each of the last LOOKS looks."""
        if now < self.due:
            return
        self.due = now + HOUR
        reading = self.attempt("top", outside, self.folder)
        if reading is None:
            self.readings.clear()
        else:
            self.readings.append(reading)
        before, self.growing = self.growing, {}
        for name, size in reading[1].items() if reading else ():
            sizes = [row[1].get(name, size) for row in self.readings]
            steps = [new - old for old, new in itertools.pairwise(sizes)]
            if len(steps) == LOOKS - 1 and min(steps) >= STEP:
                text = f"Outside the factory, larger at each of {LOOKS} hourly looks: "
                self.growing[name] = before.get(name) or text + self.sized(name, size)
        for name in self.growing.keys() - before.keys():
            self.log(self.growing[name])
        self.wanted[GROWTH] = "".join(f"{line}\n" for line in self.growing.values())
