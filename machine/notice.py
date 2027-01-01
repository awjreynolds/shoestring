"""What the memory alarm tells beside its gate: traffic, a queue that memory holds, growth.

Nothing here holds a command back. `top` and `osascript` run in a thread of their own, so a look of
the alarm waits for neither. A program appears with its name alone, never with a file or a window.
The two files lie in the folder of the queue: capacity.py shows HELD, loop/watch.py tells both.
"""

import collections
import ctypes
import itertools
import re
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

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
    """Return the app that a helper belongs to, or the name of the file without its version."""
    if app := re.search(r"/([^/]+)\.app/", path):
        return app[1]
    names = [name for name in path.split("/") if not re.fullmatch(r"[\d.]*|versions", name)]
    return names[-1] if names else ""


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
        while pid in found and pid > 1:
            pid, group, _ = found[pid]
            if group in inside:
                return True
        return False

    sizes = collections.Counter()
    for pid, (_, _, (size, unit)) in found.items():
        if not in_slot(pid) and (name := program_of(path_of(pid))):
            sizes[name] += float(size) * UNITS[unit]
    return time.strftime("%H:%M"), sizes


def send(text):
    """Show one notice of macOS. The text is an argument, so no name in it is read as a script."""
    words = ["osascript", "-e", SCRIPT, text, "Build queue"]
    subprocess.run(words, capture_output=True, timeout=TOP_ANSWER, check=True)


class Notice:
    """What the alarm remembers about its commands that wait and about programs outside.

    `since` tells when memory began to hold each waiting command, `held` when it last held one.
    """

    def __init__(self, folder, say):
        self.folder, self.say = Path(folder), say
        self.beside = ThreadPoolExecutor(1)
        self.hourly = self.asked = self.sent = None
        self.due, self.readings, self.growing = float("-inf"), collections.deque(maxlen=LOOKS), {}
        self.since, self.held = {}, None
        # An alarm that starts again does not repeat the notice of the one before.
        self.told = (self.folder / HELD).exists()

    def log(self, text):
        self.say(f"{time.strftime('%d %b %H:%M:%S')} {text}")

    def result(self, future):
        """Return what a call beside the looks gave, or None after a line about its error."""
        try:
            return future.result()
        except (OSError, ValueError, subprocess.SubprocessError) as error:
            self.log(f"no answer for the notice: {error!r}")
            return None

    def look(self, now, waiting, reason):
        """Take the commands that memory holds back now, by name, and why."""
        if self.sent and self.sent.done():
            self.result(self.sent)
            self.sent = None
        self.grow(now)
        if waiting or self.held is None:
            self.held = now
        if waiting:
            self.since = {name: self.since.get(name, now) for name in waiting}
            waited = now - min(self.since.values())
            if waited >= WAIT and not self.told:
                self.tell(waited, reason)
        elif now - self.held >= CALM:
            self.since, self.asked = {}, None
            if self.told:
                (self.folder / HELD).unlink(missing_ok=True)
                self.told = False
                self.log("memory holds the build queue no longer")

    def tell(self, waited, reason):
        """Ask `top` first. A later look tells, also when `top` gave no answer."""
        if self.asked is None:
            self.asked = self.beside.submit(outside, self.folder)
        if not self.asked.done():
            return
        reading, self.asked, self.told = self.result(self.asked), None, True
        clock = time.strftime("%H:%M", time.localtime(time.time() - waited))
        text = f"Build queue waits for memory since {clock}: {reason}."
        if reading:
            largest = reading[1].most_common(LARGEST)
            text += f" Outside the factory: {', '.join(self.sized(*row) for row in largest)}."
        self.log(text)
        self.sent = self.beside.submit(send, text)
        safe_write.replace(self.folder / HELD, text + "\n")

    def sized(self, name, size):
        """Say how large a program is, and what it grew since the first hourly look that has it."""
        clock, before = next((row for row in self.readings if name in row[1]), ("", {name: size}))
        grown = size - before[name]
        more = f" (+{grown:.1f} GB since {clock})" if grown >= STEP else ""
        return f"{name} {size:.1f} GB{more}"

    def grow(self, now):
        """Once an hour tell each program that was larger at each of the last LOOKS looks."""
        if self.hourly is None and now >= self.due:
            self.due = now + HOUR
            self.hourly = self.beside.submit(outside, self.folder)
        if self.hourly is None or not self.hourly.done():
            return
        reading, self.hourly = self.result(self.hourly), None
        if reading is None:
            return
        self.readings.append(reading)
        before, self.growing = self.growing, {}
        for name, size in reading[1].items():
            sizes = [row[1].get(name, size) for row in self.readings]
            steps = [new - old for old, new in itertools.pairwise(sizes)]
            if len(steps) == LOOKS - 1 and min(steps) >= STEP:
                text = f"Outside the factory, larger at each of {LOOKS} hourly looks: "
                self.growing[name] = before.get(name) or text + self.sized(name, size)
        for name in self.growing.keys() - before.keys():
            self.log(self.growing[name])
        if self.growing:
            text = "".join(f"{line}\n" for line in self.growing.values())
            safe_write.replace(self.folder / GROWTH, text)
        else:
            (self.folder / GROWTH).unlink(missing_ok=True)
