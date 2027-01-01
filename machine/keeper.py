"""Hold one slot: start one command in it and stay until the last process of that command has ended.

The queue starts this program with the slot, which is locked already, and with one end of a socket.
The lock belongs to the open file, so the slot is taken from before the command exists until its
group is empty, whoever is killed in between. Without a full first line nothing starts.

The first line on the socket gives the command, the words of the slot and the memory limit.
The answers are the group of the command just before it starts, then its exit code. The keeper
enforces the same limit for children left in the group after that answer.
"""

import ctypes
import functools
import json
import os
import signal
import socket
import subprocess
import sys
import time

PAUSE = 0.1
RUSAGE_WORDS = 12
FOOTPRINT_WORD = 9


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


def group_memory(group):
    """Count surviving children against the same limit after the leader exits."""
    if sys.platform == "darwin":
        return sum(footprint(pid) for pid in group_members(group))
    rows = subprocess.check_output(["ps", "-axo", "pgid=,rss="], timeout=2).splitlines()
    return sum(int(size) * 1024 for number, size in map(bytes.split, rows) if int(number) == group)


def lives(group):
    """Whether a process of the group lives. A group of only ended ones does not."""
    try:
        os.killpg(group, 0)
    except OSError:
        return False
    return True


def tell(channel, number):
    """Send one answer. When the queue program was killed, nobody reads it."""
    try:
        channel.sendall(f"{number}\n".encode())
    except OSError:
        return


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
    let_go()
    tell(channel, job.wait())
    check = time.monotonic() + 1
    while lives(job.pid):
        if time.monotonic() >= check:
            try:
                if group_memory(job.pid) > asked["limit"]:
                    os.killpg(job.pid, signal.SIGKILL)
            except (OSError, ValueError, subprocess.SubprocessError):
                pass
            check = time.monotonic() + 1
        time.sleep(PAUSE)
    slot.truncate(0)


if __name__ == "__main__":
    main()
