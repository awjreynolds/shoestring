"""Hold one slot: start one command in it and stay until the last process of that command has ended.

The queue starts this program with the slot, which is locked already, and with one end of a socket.
The lock belongs to the open file, so the slot is taken from before the command exists until its
group is empty, whoever is killed in between. Without a full first line nothing starts.

The first line on the socket gives the command, the words of the slot, the memory limit of the job
and the floor for the level of the host. Until the last process has ended, the keeper checks both
once a second and ends the group when one of them is broken. Each answer is one line of JSON: the
group just before the command starts, the cause when the keeper ends it, then the exit code and the
peak memory.
"""

import contextlib
import ctypes
import functools
import json
import math
import os
import signal
import socket
import subprocess
import sys
import time

PAUSE = 0.05
EVERY = 1
GRACE = 5
GIGABYTE = 2**30
RUSAGE_WORDS = 12
FOOTPRINT_WORD = 9
FAULTS = (OSError, ValueError, subprocess.SubprocessError)


@functools.cache
def libproc():
    return ctypes.CDLL("/usr/lib/libproc.dylib")


def group_members(group):
    pids = (ctypes.c_int * 8192)()
    count = libproc().proc_listpgrppids(group, pids, ctypes.sizeof(pids))
    return [pid for pid in pids[: max(count, 0)] if pid > 0]


def footprint(pid):
    """Memory the process holds, compressed and swapped pages included. 0 once it has ended."""
    usage = (ctypes.c_uint64 * RUSAGE_WORDS)()
    if libproc().proc_pid_rusage(pid, 0, ctypes.byref(usage)) != 0:
        return 0
    return usage[FOOTPRINT_WORD]


def name_of(pid):
    name = ctypes.create_string_buffer(64)
    libproc().proc_name(pid, name, len(name))
    return name.value.decode("utf-8", "replace") or "ended"


def group_memory(group):
    """Return the memory and the name of each process of the group, from the largest down."""
    if sys.platform == "darwin":
        return sorted(
            ((footprint(pid), name_of(pid)) for pid in group_members(group)), reverse=True
        )
    rows = subprocess.check_output(["ps", "-axo", "pgid=,rss=,comm="], text=True, timeout=2)
    found = [row.split(None, 2) for row in rows.splitlines()]
    return sorted(
        ((int(size) * 1024, name) for number, size, name in found if int(number) == group),
        reverse=True,
    )


def memory_left():
    """Percent of memory the system can still give."""
    level = int(subprocess.check_output(["sysctl", "-n", "kern.memorystatus_level"], timeout=1))
    if not 0 <= level <= 100:
        raise ValueError(f"the system says {level}% of the memory is free")
    return level


def tried(read, *words):
    """Return a reading. Only the third failure in a row counts."""
    for _ in range(2):
        try:
            return read(*words)
        except FAULTS:
            time.sleep(0.1)
    return read(*words)


def lives(group):
    """Whether a process of the group lives. A group of only ended ones does not."""
    try:
        os.killpg(group, 0)
    except OSError:
        return False
    return True


def signal_group(group, number):
    try:
        os.killpg(group, number)
    except (ProcessLookupError, PermissionError):
        return


def end(group, grace=GRACE, job=None):
    """Ask each process of the group to end, then force what is left. Return after the last.

    JOB is the leader when it is a child of this program: on Linux it counts until it is reaped.
    """
    for number, seconds in ((signal.SIGTERM, grace), (signal.SIGKILL, math.inf)):
        signal_group(group, number)
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            if job and sys.platform != "darwin":
                with contextlib.suppress(Exception):  # The group must end in any case.
                    job.poll()
            if not lives(group):
                return
            time.sleep(PAUSE)


def exit_code(job):
    """Return the exit code of the command, or None while it runs.

    On macOS the command stays unreaped, so its process id names nothing else while this runs.
    """
    if sys.platform != "darwin":
        return job.poll()
    ended = os.waitid(os.P_PID, job.pid, os.WEXITED | os.WNOHANG | os.WNOWAIT)
    # macOS also tells of a command that was only stopped.
    if ended is None or ended.si_code not in (os.CLD_EXITED, os.CLD_KILLED, os.CLD_DUMPED):
        return None
    return ended.si_status if ended.si_code == os.CLD_EXITED else -ended.si_status


def tell(channel, answer):
    """Send one answer. When the queue program was killed, nobody reads it."""
    try:
        channel.sendall(json.dumps(answer).encode() + b"\n")
    except OSError:
        return


class Watch:
    """The two limits of one job, and the most memory that it held."""

    def __init__(self, job, limit, floor, channel):
        self.job, self.limit, self.floor, self.channel = job, limit, floor, channel
        self.peak, self.next = 0, time.monotonic() + EVERY

    def cause(self):
        """Measure. Return why the job must stop now, or None."""
        try:
            sizes = tried(group_memory, self.job.pid)
            held = sum(size for size, _ in sizes)
            self.peak = max(self.peak, held)
            if held > self.limit:
                largest = ", ".join(f"{name} {size / GIGABYTE:.1f} GB" for size, name in sizes[:4])
                return (
                    f"This command and its children held {held / GIGABYTE:.1f} GB; the limit is "
                    f"{self.limit / GIGABYTE:.0f} GB. Largest: {largest}. Do not run it again "
                    "unchanged: find what keeps the memory, or run fewer processes at once."
                )
            level = tried(memory_left)
        except FAULTS as error:
            return f"No valid memory reading in three tries. Check sysctl before retrying: {error}"
        if level < self.floor:
            return (
                f"Only {level}% of the machine's memory is left, while this command held "
                f"{held / GIGABYTE:.1f} GB. Other commands or programs outside the queue use the "
                "rest. Tell the lead, and do not start it again until the lead answers."
            )
        return None

    def sample(self):
        """Once a second, counted from the start of a sample, return why the job must stop."""
        if time.monotonic() < self.next:
            return None
        self.next = time.monotonic() + EVERY
        return self.cause()

    def run(self):
        """Stay until the last process has ended. A command that ended by itself keeps its code."""
        code = None
        while code is None or lives(self.job.pid):
            cause = self.sample()
            if code is None:
                code = exit_code(self.job)
                if code is not None:
                    tell(self.channel, [code, self.peak])
                elif cause:
                    tell(self.channel, cause)
            if cause:
                end(self.job.pid, job=self.job)
                if code is None:
                    tell(self.channel, [exit_code(self.job), self.peak])
                return
            time.sleep(PAUSE)


def let_go():
    """Give the folder and the outputs back: who reads them waits for the command, not for this."""
    os.chdir("/")
    nothing = os.open(os.devnull, os.O_RDWR)  # direct write: the empty device
    for standard in range(3):
        os.dup2(nothing, standard)


def main():
    slot = open(int(sys.argv[1]), "a")  # noqa: SIM115 # direct write: the slot, held until the end
    channel = socket.socket(fileno=int(sys.argv[2]))
    line = channel.makefile("rb").readline()
    if not line.endswith(b"\n"):
        return
    asked = json.loads(line)

    def begin():
        """Run in the new process before it becomes the command, so no command hides its group."""
        slot.truncate(0)
        slot.write(json.dumps(asked["words"] | {"group": os.getpid()}))
        slot.flush()
        tell(channel, os.getpid())

    job = subprocess.Popen(
        asked["command"],
        process_group=0,
        preexec_fn=begin,  # noqa: PLW1509 - this program has one thread
    )
    try:
        let_go()
        Watch(job, asked["limit"], asked["floor"], channel).run()
    except BaseException:
        end(job.pid, job=job)
        raise
    slot.truncate(0)


if __name__ == "__main__":
    main()
