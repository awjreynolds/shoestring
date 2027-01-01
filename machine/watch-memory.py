"""Watch memory and battery. Close the build gate when either runs out. Open it after memory.

usage: watch-memory.py start | watch-memory.py
  start   start the alarm on its own, wait for its first good round, and end. No session keeps it
  (none)  be the alarm, in the foreground, as a login item needs it

There is one alarm for the whole machine, for all projects. One lock: a second alarm refuses. After
each good round it touches its mark. A round is good when every measurement answered and, in danger,
the gate is closed. Without a fresh mark heavy.py starts nothing. The alarm ends no process. It
covers builds started beside heavy.py, which the queue cannot see.
It opens only the gate that it closed for memory: when each look of OPEN_SECONDS found the level
of a start or more, and nothing that closes the gate. A look without an answer, or a new start of
the alarm, begins the time anew. A gate with any other words stays until a person removes it.
After the mark it measures the traffic of the memory and tells who waits for it: notice.py.
Paths: MARK, LOCK and LOG in heavy.py, beside the folder of the slots.
"""

import fcntl
import os
import re
import select
import socket
import stat
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import heavy
import notice
import shares
from capacity import ALARM_LEVEL, START_LEVEL

PROGRAM = Path(__file__).resolve()
BUILD = {
    "lean",
    "lake",
    "rustc",
    "cargo",
    "leanexport",
    "nanoda_bin",
    "clang",
    "clang++",
    "swift-frontend",
    "ld",
}
# One job alone may use its whole limit.
TOTAL_LIMIT = max(24, heavy.JOB_LIMIT // heavy.GIGABYTE + 10)
LEVEL_LIMIT = ALARM_LEVEL
OPEN_SECONDS = 120
PAUSE = 2
REPORT_SECONDS = 60
BATTERY_LIMIT = 40
BATTERY_SECONDS = 30
START_SECONDS = 20
ANSWER_SECONDS = 20
LOCK_PATIENCE = 3
ENDING = {"Z", "E"}
# The whole text of a gate closed for memory, so a word that a person adds makes it another gate.
OWN_WORDS = re.compile(
    r"Closed by the memory alarm at \d\d \w+ [\d:]{8} \d+% free, \d+ build processes, "
    r"[\d.]+GB: (?:[\w+-]+ \d+ [\d.]+GB(?:, )?)*\n"
)


def answer(*command):
    """Return the output of a system program. No answer in time is an error."""
    return subprocess.check_output(command, text=True, timeout=ANSWER_SECONDS)


def footprint(pid):
    """Return the memory of a build process in GB. 0 only when it has ended or is ending."""
    size = heavy.footprint(pid)
    if size == 0:
        words = ["ps", "-o", "stat=", "-p", str(pid)]
        state = subprocess.run(
            words, capture_output=True, text=True, timeout=ANSWER_SECONDS, check=False
        ).stdout.strip()
        if state and not set(state) & ENDING:
            raise OSError(f"the system does not tell the memory of process {pid}")
    return size / heavy.GIGABYTE


def builds():
    """Return the build processes with their memory in GB, the largest first."""
    if heavy.footprint(os.getpid()) == 0:
        raise OSError("the system does not tell the memory of a process")
    rows = [row.split(None, 1) for row in answer("ps", "-axo", "pid=,comm=").splitlines()]
    named = {int(pid): path.strip().rsplit("/", 1)[-1] for pid, path in rows}
    if os.getpid() not in named:
        raise ValueError(f"ps lists {len(named)} processes and not this one")
    found = [(footprint(pid), pid, name) for pid, name in named.items() if name in BUILD]
    return sorted(found, reverse=True)


def battery():
    """Return the charge in percent while the machine runs on battery, or None on mains power."""
    text = answer("pmset", "-g", "batt")
    if "'AC Power'" in text:
        return None
    if "'Battery Power'" not in text:
        raise ValueError(f"pmset names no source of power: {text!r}")
    charge = re.search(r"(\d+)%", text)
    if charge is None:
        raise ValueError(f"pmset names no charge: {text!r}")
    return int(charge[1])


def say(line):
    """Print a line. A log that cannot be written does not stop the alarm."""
    try:
        print(line, flush=True)
    except OSError:
        return


def close_gate(reason):
    """Write the danger file. A file that is there already keeps its first reason."""
    try:
        # The name alone closes the gate, so it also closes on a disk that takes no text.
        with open(heavy.DANGER, "x") as gate:  # direct write: an empty file closes the gate too
            gate.write(f"{reason}\n")
    except FileExistsError:
        return
    say(f"ALARM gate closed. {reason}")


def closed_for_memory(gate):
    """Whether a gate is a plain file with exactly the words that this alarm writes for memory."""
    try:
        if not stat.S_ISREG(gate.lstat().st_mode):
            return False
        return bool(OWN_WORDS.fullmatch(gate.read_text(errors="replace")))
    except OSError:
        return False


def open_gate(level):
    """Remove the gate that was closed for memory, or leave all as it is when that is not sure.

    Another may write the gate after its words were read. So the file first gets another name, in
    one step, and its words are read again there, where nobody writes a new gate. Other words go
    back to their place. The turn of the queue is held meanwhile: no command starts in the moment
    without a gate. While a command is in its turn, the next look tries again.
    """
    with open(heavy.TURN, "a") as turn:  # direct write: a lock, nothing is written
        try:
            fcntl.flock(turn, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return
        taken = heavy.DANGER.with_name("CLOSED.taken")
        try:
            heavy.DANGER.rename(taken)
        except FileNotFoundError:
            return
        if closed_for_memory(taken):
            taken.unlink()
            say(f"{time.strftime('%d %b %H:%M:%S')} gate opened. {level}% free")
        elif os.path.lexists(heavy.DANGER):
            taken.unlink()
        else:
            taken.rename(heavy.DANGER)


def held_for_memory(level, own):
    """Return the names of the commands that wait for memory: a free slot is not enough for them."""
    settings = heavy.settings_now()
    if settings is None:
        return []
    share = shares.shares(settings)
    line = shares.line(heavy.DIRECTORY, share)
    gates = shares.closed_gates(heavy.DIRECTORY)
    if own:
        return [ticket.name for ticket in line] if gates == [heavy.DANGER.name] else []
    held = shares.holders(heavy.DIRECTORY, share)
    full = len(held) >= settings["queue"]["slots"]
    if gates or full or level >= START_LEVEL or os.path.lexists(heavy.QUIET):
        return []
    # All folders of no project have one slot together. Behind it they wait for that slot.
    others = shares.held_by(held.values())[shares.OTHERS]
    return [ticket.name for ticket in line if not (others and ticket.project == shares.OTHERS)]


def why_held(level, total, low):
    """Say what keeps the commands from a start."""
    if total > TOTAL_LIMIT:
        return f"the builds hold {total:.0f} GB, {TOTAL_LIMIT} GB allowed"
    if level >= START_LEVEL and low:
        return f"{level}% free, but the battery is low, so the gate stays closed"
    return f"{level}% free, {START_LEVEL}% needed"


class Alarm:
    """What one alarm remembers from look to look.

    `reported` and `checked` are the times of the last report and of the last look at a battery
    that was not low. `calm` is the first of the looks in a row that found nothing against opening
    the gate that was closed for memory, or None.
    """

    def __init__(self):
        self.reported = self.checked = float("-inf")
        self.calm = None
        self.traffic, self.notice = notice.Traffic(), notice.Notice(heavy.DIRECTORY, say)

    def battery_low(self, now, at_once):
        """Close the gate on a low battery. Ask at once, or when the last good answer is old."""
        if not at_once and now - self.checked <= BATTERY_SECONDS:
            return False
        charge = battery()
        if charge is not None and charge < BATTERY_LIMIT:
            close_gate(f"On battery with {charge}% left. Commit your work.")
            return True
        self.checked = now
        return False

    def look(self):
        """Measure once, close or open the gate, then leave the mark."""
        now = time.monotonic()
        # A look that fails on its way leaves None, so the time begins anew.
        since, self.calm = self.calm, None
        found = builds()
        total = sum(size for size, _, _ in found)
        level = heavy.memory_left()
        largest = ", ".join(f"{name} {pid} {size:.1f}GB" for size, pid, name in found[:4])
        line = (
            f"{time.strftime('%d %b %H:%M:%S')} {level}% free, {len(found)} build processes, "
            f"{total:.1f}GB: {largest}"
        )
        if total > TOTAL_LIMIT or level < LEVEL_LIMIT:
            close_gate(f"Closed by the memory alarm at {line}")
        own = closed_for_memory(heavy.DANGER)
        low = self.battery_low(now, at_once=own)
        if own and not low and total <= TOTAL_LIMIT and level >= START_LEVEL:
            self.calm = now if since is None else since
            if now - self.calm >= OPEN_SECONDS:
                open_gate(level)
        heavy.MARK.touch()
        self.traffic.look(now)
        try:
            self.notice.look(now, held_for_memory(level, own), why_held(level, total, low))
        except (OSError, ValueError) as error:
            say(f"{time.strftime('%d %b %H:%M:%S')} no notice: {error!r}")
        if time.monotonic() - self.reported > REPORT_SECONDS:
            say(f"{line}; {self.traffic.words()}" + (" GATE CLOSED" if heavy.closed() else ""))
            self.reported = time.monotonic()


def hold(path):
    """Take the one lock of the alarm and write the process into it. Refuse when it is taken.

    A build that asks whether the alarm runs holds the lock for a moment, so it tries for a while.
    """
    lock = open(path, "a+")  # noqa: SIM115 # direct write: a lock, held as long as the alarm runs
    deadline = time.monotonic() + LOCK_PATIENCE
    while True:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            break
        except BlockingIOError:
            if time.monotonic() > deadline:
                lock.seek(0)
                owner = lock.read().strip()
                sys.exit(f"The memory alarm runs already, process {owner}. One is enough.")
        time.sleep(0.1)
    lock.truncate(0)
    lock.write(f"{os.getpid()}\n")
    lock.flush()
    return lock


def watch():
    """Look every two seconds, without an end. A failed round leaves no mark."""
    heavy.round_seconds()
    ready = os.environ.pop("_ALARM_READY_FD", None)
    with hold(heavy.LOCK):
        alarm = Alarm()
        while True:
            try:
                alarm.look()
            except (OSError, ValueError, subprocess.SubprocessError) as error:
                say(f"{time.strftime('%d %b %H:%M:%S')} BAD ROUND, no mark: {error!r}")
            else:
                if ready is not None:
                    with socket.socket(fileno=int(ready)) as channel:
                        try:
                            channel.sendall(b"1")
                        except OSError:
                            pass  # The starter timed out. Keep watching.
                    ready = None
            time.sleep(PAUSE)


def start():
    """Wait for this child to finish a good round under the alarm lock."""
    ours, theirs = socket.socketpair()
    with ours, theirs, open(heavy.LOG, "a") as log:  # direct write: output of the alarm child
        alarm = subprocess.Popen(
            [sys.executable, "-B", str(PROGRAM)],
            cwd="/",
            stdin=subprocess.DEVNULL,
            stdout=log,
            stderr=log,
            start_new_session=True,
            pass_fds=(theirs.fileno(),),
            env=os.environ | {"_ALARM_READY_FD": str(theirs.fileno())},
        )
        theirs.close()
        if select.select([ours], [], [], START_SECONDS)[0]:
            if ours.recv(1) == b"1" and alarm.poll() is None:
                print(f"The memory alarm runs, process {alarm.pid}. Log: {heavy.LOG}")
                return
            last = heavy.LOG.read_text(errors="replace").strip().rsplit("\n", 1)[-1]
            sys.exit(f"The memory alarm did not start. {last}")
    sys.exit(
        f"The memory alarm, process {alarm.pid}, had no good round in {START_SECONDS} seconds. "
        f"Read {heavy.LOG}."
    )


def main():
    if sys.argv[1:] not in ([], ["start"]):
        sys.exit(__doc__)
    # On a new machine the alarm comes before the first job.
    heavy.DIRECTORY.mkdir(parents=True, exist_ok=True)
    if sys.argv[1:]:
        start()
    else:
        watch()


if __name__ == "__main__":
    main()
