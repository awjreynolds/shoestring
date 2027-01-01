"""Watch memory and battery. Close the build gate when either runs out, and go on watching.

usage: watch-memory.py start | watch-memory.py
  start   start the alarm on its own, wait for its first good round, and end. No session keeps it
  (none)  be the alarm, in the foreground, as a login item needs it

There is one alarm for the whole machine, for all projects. One lock: a second alarm refuses. After
each good round it touches its mark. A round is good when every measurement answered and, in danger,
the gate is closed. Without a fresh mark heavy.py starts nothing. The alarm ends no process and
never opens the gate. It covers builds started beside heavy.py, which the queue cannot see.
Paths: MARK, LOCK and LOG in heavy.py, beside the folder of the slots.
"""

import fcntl
import os
import re
import select
import socket
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import heavy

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
LEVEL_LIMIT = heavy.ALARM_LEVEL
PAUSE = 2
REPORT_SECONDS = 60
BATTERY_LIMIT = 40
BATTERY_SECONDS = 30
START_SECONDS = 20
ANSWER_SECONDS = 20
LOCK_PATIENCE = 3
ENDING = {"Z", "E"}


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


class Alarm:
    """The times of the last report and of the last look at a battery that was not low."""

    def __init__(self):
        self.reported = self.checked = float("-inf")

    def look(self):
        """Measure once, close the gate in danger, then leave the mark."""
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
        if time.monotonic() - self.checked > BATTERY_SECONDS:
            charge = battery()
            if charge is not None and charge < BATTERY_LIMIT:
                close_gate(f"On battery with {charge}% left. Commit your work.")
            else:
                self.checked = time.monotonic()
        heavy.MARK.touch()
        if time.monotonic() - self.reported > REPORT_SECONDS:
            say(line + (" GATE CLOSED" if heavy.closed() else ""))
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
