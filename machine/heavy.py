"""Run one heavy command in a slot of the machine, inside a memory budget. All projects share it.

usage: python3 heavy.py [--settings FILE] COMMAND [ARG ...]
FILE names the projects and their shares. Without it:
~/.config/shoestring/machine.toml.
Waits its turn for a free slot, runs the command at lower priority and returns its exit code. The
slot is taken until the last process of the command has ended, also when this program is killed.
Only a process that leaves the process group of the command does not count.

Whose turn it is: a project that holds less than its share goes first. A slot that no such project
waits for goes to the oldest job of the others. Projects with share 0 count together as one with a
share of 1. When FILE names a project that goes first, it gets each free slot that it waits for,
once each other project that waits has one. Inside a project the folders named in the file FIRST go
first, then the oldest. The project follows from the folder of the call.
A command starts when a slot is free and the memory gauge stands at START_LEVEL of capacity.py or
above, whatever else runs.

Exit 75: the command and its children together held more than `job_gb` of FILE, 14 GB without that
key, the machine ran out of memory, or three memory readings failed. The queue stopped the
command. Check the reported cause before running again.
Exit 69: the memory alarm (watch-memory.py) does not run, or left no mark in three rounds, so
nothing new starts. The sentence says how to start it. Running commands go on. A command starts only
after a look that the alarm took while the command already had its slot.
Nothing starts while less disk is free than disk.py asks for. What runs goes on.
Nothing starts while one of three files in the folder of the slots exists. A waiting command goes on
waiting.
CLOSED: closed because of danger. A person or the lead writes it.
Only the user removes it, after a look at the cause.
CLOSED-FOR-WORK: closed for work. The lead sets it and removes it.
CLOSED-FOR-MEMORY: the memory ran short. Only the memory alarm writes it and removes it.
Every heavy command goes through this program. Never start one beside it.
"""

import contextlib
import ctypes
import fcntl
import functools
import json
import os
import select
import signal
import socket
import stat
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import shares
from capacity import START_LEVEL, memory_left
from keeper import footprint, group_members, libproc
from shares import alive

import disk
import safe_write

# Another program that loads this one keeps its own words.
FILE = shares.named(sys.argv if __name__ == "__main__" else [])
SETTINGS = shares.read(FILE)
GIGABYTE = 2**30
JOB_GB = 14
JOB_LIMIT = SETTINGS["queue"].get("job_gb", JOB_GB) * GIGABYTE
FLOOR_LEVEL = 15
THREADS = {"LEAN_NUM_THREADS": "3", "CARGO_BUILD_JOBS": "4"}
DIRECTORY = Path(SETTINGS["queue"]["folder"])
QUIET = DIRECTORY / "QUIET"
DANGER, WORK, MEMORY_GATE = (DIRECTORY / name for name in shares.GATES)
GATES = {
    DANGER: "The build gate is closed because of danger. Only the user opens it, "
    "after a look at the cause.",
    WORK: "The lead has closed the build gate for work.",
    MEMORY_GATE: "The build gate is closed until the memory has come back. Nothing to do: the "
    "memory alarm opens it by itself.",
}
ALARM = Path(__file__).resolve().with_name("watch-memory.py")
WATCH = shares.Alarm(FILE, SETTINGS)
MARK, LOCK, LOG = WATCH.mark, WATCH.lock, WATCH.log
round_seconds = WATCH.round_seconds
alarm_fault = WATCH.fault
MARK_PATIENCE = 5
LEFT_PATIENCE = 1
UNWATCHED = 69
KEEPER_GONE = "Somebody ended the program that holds the slot of this command."
# Read now: a job that waits must not start with the keeper of a later version.
KEEPER = Path(__file__).resolve().with_name("keeper.py").read_text()
FIRST = DIRECTORY / "FIRST"
TURN = DIRECTORY / "turn"


@functools.cache
def say_once(text):
    print(f"heavy: {text}", file=sys.stderr, flush=True)


def goes_first():
    """Whether FIRST names this worktree: the lead's list of work on the critical path."""
    try:
        listed = FIRST.read_text().split("\n")
    except FileNotFoundError:
        return False
    except (OSError, UnicodeError) as error:
        say_once(f"Cannot read {FIRST}. Using normal queue order. Check the priority list: {error}")
        return False
    here = Path.cwd().resolve()
    return any(line and here.is_relative_to(line) for line in listed)


def own_words():
    """What this job says about itself in its ticket and its slot. The folder names the project."""
    folder, settings = os.getcwd(), shares.read(FILE)
    alone = "such folders together get one slot, when no project waits for it."
    try:
        project = shares.project_of(folder, settings)
        if project == shares.OTHERS:
            say_once(f"{folder} belongs to no project in {FILE}: {alone}")
    except shares.Slow as error:
        project = shares.OTHERS
        say_once(f"{error}, {shares.TRIES} times. {folder} counts as of no project: {alone}")
    for row in settings["projects"]:
        if row["name"] == project and row["fault"]:
            say_once(f"the entry of {project} in {FILE} is wrong: {row['fault']}")
    return {"project": project, "folder": folder, "pid": os.getpid()}


def acquire(command):
    """Hold a place in the line, lock the first free slot and start the job in it."""
    (DIRECTORY / "line").mkdir(parents=True, exist_ok=True)
    words = own_words()
    rank = "0" if goes_first() else ""
    ticket = DIRECTORY / "line" / f"{rank}{time.time_ns()}-{os.getpid()}"
    with open(ticket, "w") as held:  # direct write: a lock with the words of its holder
        fcntl.flock(held, fcntl.LOCK_EX)
        try:
            held.write(json.dumps(words))
            held.flush()
            return wait_for_slot(ticket, command, words)
        finally:
            ticket.unlink()


def written_owner():
    """The worktree that QUIET names, or None while the file is not one complete path."""
    if not stat.S_ISREG(QUIET.lstat().st_mode):
        return None
    owner = QUIET.read_bytes().removesuffix(b"\n")
    if not owner or b"\n" in owner or b"\0" in owner:
        return None
    path = Path(owner.decode("utf-8"))
    real = path.is_absolute() and path.is_dir()
    return owner if real and os.fsencode(path.resolve(strict=True)) == owner else None


def quiet_owner():
    deadline = time.monotonic() + 3
    while True:
        try:
            owner = written_owner()
            if owner is not None:
                return owner
        except FileNotFoundError:
            if not os.path.lexists(QUIET):
                return None
        except (OSError, UnicodeError, ValueError, RuntimeError):
            pass
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            sys.exit(
                f"heavy: invalid QUIET owner in {QUIET} after 3 seconds. "
                "Check the active measurement and ask the refresh owner to restore "
                "one absolute path to the existing worktree, then retry."
            )
        time.sleep(min(0.1, remaining))


def room_for_job():
    """Whether memory and disk allow a start. It counts nothing for the new job or young ones."""
    if disk.low(Path.cwd()):
        say_once(f"Less than {disk.FREE_GIB} GiB of disk is free. Waiting here for room.")
        return False
    try:
        return memory_left() >= START_LEVEL
    except (OSError, ValueError, subprocess.SubprocessError):
        say_once("No valid memory reading. Waiting here. Check sysctl if this continues.")
        return False


def name_of(pid):
    name = ctypes.create_string_buffer(64)
    libproc().proc_name(pid, name, len(name))
    return name.value.decode("utf-8", "replace") or "ended"


def measure(group):
    """Total memory of the job, and its processes from the largest down."""
    sizes = sorted(((footprint(pid), pid) for pid in group_members(group)), reverse=True)
    return sum(size for size, _ in sizes), sizes


def refusal(held, sizes):
    """Why the job must stop now, or None."""
    if held > JOB_LIMIT:
        largest = ", ".join(f"{name_of(pid)} {size / GIGABYTE:.1f} GB" for size, pid in sizes[:4])
        return (
            f"This command and its children held {held / GIGABYTE:.1f} GB; the limit is "
            f"{JOB_LIMIT / GIGABYTE:.0f} GB. Largest: {largest}. Do not run it again "
            "unchanged: find what keeps the memory, or run fewer processes at once."
        )
    for attempt in range(3):
        try:
            level = memory_left()
            break
        except (OSError, ValueError, subprocess.SubprocessError) as error:
            if attempt == 2:
                return (
                    f"No valid memory reading in three tries. Check sysctl before retrying: {error}"
                )
            time.sleep(0.1)
    if level < FLOOR_LEVEL:
        return (
            f"Only {level}% of the machine's memory is left, while this command held "
            f"{held / GIGABYTE:.1f} GB. Other commands or programs outside the queue use the rest. "
            "Tell the lead, and do not start it again until the lead answers."
        )
    return None


def signal_group(group, number):
    try:
        os.killpg(group, number)
    except (ProcessLookupError, PermissionError):
        return


def stop(job):
    """End every process of the job: ask first, then force whatever is left. Return after the last.

    The caller holds the slot until then, also when the keeper is gone.
    """
    signal_group(job.pid, signal.SIGTERM)
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline and group_members(job.pid):
        time.sleep(0.2)
    signal_group(job.pid, signal.SIGKILL)
    job.line()
    while shares.answers(os.killpg, job.pid):
        time.sleep(0.1)


def job_input():
    """Empty input in place of an open socket: a command that reads it would never end."""
    return subprocess.DEVNULL if stat.S_ISSOCK(os.fstat(0).st_mode) else None


class Job:
    """One command in its slot. Its keeper starts it, holds the slot and tells how it ended."""

    def __init__(self, command, slot, words, commit, queued):
        """Start the command and wait for its group. A stop request is passed on to the group."""
        self.commit = commit
        self.started = time.monotonic()
        self.waited = self.started - queued
        self.pid, self.requests = None, []
        for number in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
            signal.signal(number, self.pass_on)
        channel, theirs = socket.socketpair()
        with theirs:
            self.keeper = subprocess.Popen(
                [sys.executable, "-ISB", "-c", KEEPER, str(slot.fileno()), str(theirs.fileno())],
                env=THREADS | os.environ,
                stdin=job_input(),
                pass_fds=(slot.fileno(), theirs.fileno()),
                start_new_session=True,
            )
        self.answers = channel.makefile("rb", buffering=0)
        with contextlib.suppress(OSError):
            order = {"command": command, "words": words, "limit": JOB_LIMIT}
            channel.sendall(json.dumps(order).encode() + b"\n")
        channel.close()
        group = self.line()
        if not group:
            sys.exit("heavy: the program that starts the command ended first. Nothing was started.")
        self.pid = int(group)
        for number in self.requests:
            signal_group(self.pid, number)

    def pass_on(self, number, _):
        """Send a stop request to the command, or keep it until the command has a group."""
        if self.pid is None:
            self.requests.append(number)
        else:
            signal_group(self.pid, number)

    def line(self, seconds=None):
        """Return the next answer of the keeper, "" when it is gone, or None after SECONDS."""
        ready, _, _ = select.select([self.answers], [], [], seconds)
        try:
            return self.answers.readline().decode().strip() if ready else None
        except ConnectionError:
            return ""


def guard(job):
    """Watch the memory of the job until it ends. Return its exit code and its peak memory."""
    peak = 0
    while True:
        code = job.line(1)
        if code:
            return int(code), peak
        if code is None:
            held, sizes = measure(job.pid)
            peak = max(peak, held)
            reason, code = refusal(held, sizes), 75
        else:
            reason, code = KEEPER_GONE, 1
        if reason:
            print(f"heavy: stopped. {reason}", file=sys.stderr, flush=True)
            stop(job)
            return code, peak


def refuse(fault):
    """End this process with the one sentence that says how to start the alarm."""
    print(
        f"heavy: not started, because the memory alarm {fault}; start the alarm with "
        f"`python3 -B {ALARM} start`, then run this command again.",
        file=sys.stderr,
        flush=True,
    )
    sys.exit(UNWATCHED)


def refuse_unwatched():
    """End this process at once when no alarm runs, and after a few seconds without a good mark."""
    deadline = time.monotonic() + MARK_PATIENCE
    while fault := alarm_fault():
        if time.monotonic() > deadline or not alive(LOCK):
            refuse(fault)
        time.sleep(0.5)


def wait_for_look():
    """Wait for a mark that the alarm leaves from now on. End when the last one gets old."""
    before = WATCH.mark_time()
    deadline = time.monotonic() + 3 * round_seconds()
    while True:
        refuse_unwatched()
        if WATCH.mark_time() != before:
            return
        if time.monotonic() >= deadline:
            refuse("left its last mark before this slot was taken, three rounds ago")
        time.sleep(0.2)


def closed():
    """What to say about each gate file that exists. Empty while the gate is open."""
    said = []
    for name in shares.closed_gates(DIRECTORY):
        gate = DIRECTORY / name
        sentence = GATES[gate]
        try:
            said.append(f"{sentence} {gate.read_text(errors='replace').strip()}")
        except OSError:
            said.append(sentence)
    return " ".join(said)


def tell_gate(told):
    """Say why the gate is closed unless that was the last thing told. Return what is told now."""
    reason = closed()
    if reason and reason != told:
        print(
            f"heavy: {reason} Waiting here until it opens. Do not start this command another way.",
            file=sys.stderr,
            flush=True,
        )
    return reason


def still_ready(owner, settings):
    """Recheck the reservation after the alarm. The held slots now include our own."""
    held = shares.holders(DIRECTORY, {})
    return (
        room_for_job()
        and quiet_owner() == owner
        and settings_now() == settings
        and len(held) <= settings["queue"]["slots"]
        and not closed()
    )


def settings_now():
    """The settings as they are now, so that all waiting jobs count with the same shares, or None.

    Settings that turned wrong hold every waiting job back. Running ones go on.
    """
    try:
        return shares.read(FILE)
    except shares.Refused as error:
        say_once(f"{error}. Waiting here until they are right.")
        return None


def my_turn(ticket, settings):
    """Whether this job is the next one."""
    share = shares.shares(settings)
    held = shares.held_by(shares.holders(DIRECTORY, share).values())
    line = shares.line(DIRECTORY, share)
    found = shares.next_ticket(line, held, share, settings.get("first", ""))
    return found is not None and found.name == ticket.name


def held_back(owner, ticket, settings):
    if closed() or settings is None:
        return True
    if owner is not None and owner != os.getcwdb():
        return True
    return owner is None and not my_turn(ticket, settings)


def free_slot(owner, slots):
    # Count even higher slots left after a reduction.
    if len(shares.holders(DIRECTORY, {})) >= slots or not room_for_job():
        return None
    for index in range(slots):
        path = DIRECTORY / f"slot-{index}"
        handle = open(path, "a")  # noqa: SIM115 # direct write: a lock with the words of its job
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            handle.close()
            continue
        if quiet_owner() != owner:
            handle.close()
            return None
        return handle
    return None


def choose_slot(owner, ticket, settings):
    """Lock a free slot, then return it when it is the turn of this job, or None.

    The judgement comes after the lock. Before it, a slot that another job gives back in between
    would go to this job by the old count.
    """
    if settings is None:
        return None
    handle = free_slot(owner, settings["queue"]["slots"])
    if handle is None:
        return None
    # The words of a job that is gone must not count while this process holds its slot.
    handle.truncate(0)
    if held_back(owner, ticket, settings):
        handle.close()
        return None
    return handle


def slot_number(slot):
    """Return the number in the name of a slot, as text."""
    return slot.name.rpartition("-")[2]


def launch_commit():
    """Read the commit before the final checks of the slot and the alarm."""
    try:
        return subprocess.run(
            ["git", "rev-parse", "--verify", "HEAD"],
            capture_output=True,
            text=True,
            timeout=2,
            check=True,
        ).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return "unknown"


def take_turn(owner, ticket, command, words, started):
    """Choose the slot and start in it while no other job does. Return both, or None.

    A job that fills its share with this slot makes another job the next one, before it has started
    itself. Without the lock both would start on one look of the alarm.
    """
    with open(TURN, "a") as turn:  # direct write: a lock, nothing is written
        try:
            fcntl.flock(turn, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return None
        settings = settings_now()
        handle = choose_slot(owner, ticket, settings)
        if handle is None:
            return None
        words = words | {"since": time.time()}
        handle.write(json.dumps(words))
        handle.flush()
        waited = time.monotonic() - started
        said = f"heavy: slot {slot_number(handle)} after {waited:.0f}s"
        print(said, file=sys.stderr, flush=True)
        wait_for_look()
        commit = launch_commit()
        if not still_ready(owner, settings):
            handle.truncate(0)
            handle.close()
            return None
        refuse_unwatched()
        return handle, Job(command, handle, words, commit, started)


def wait_for_slot(ticket, command, words):
    started = time.monotonic()
    told = ""
    while True:
        told = tell_gate(told)
        owner = quiet_owner()
        if not held_back(owner, ticket, settings_now()) and room_for_job():
            found = take_turn(owner, ticket, command, words, started)
            if found:
                return found
        time.sleep(1)


def hand_over(slot, job, code):
    """Leave the slot to the keeper while the command has processes left. Return the exit code.

    A keeper that was ended holds nothing, so the rest of the command ends here.
    """
    try:
        ended = job.keeper.wait(LEFT_PATIENCE)
    except subprocess.TimeoutExpired:
        print(
            f"heavy: the command left processes behind in the group {job.pid}. Slot "
            f"{slot_number(slot)} stays taken until they end.",
            file=sys.stderr,
            flush=True,
        )
        return code
    if ended == 0 or not shares.answers(os.killpg, job.pid):
        return code
    print(f"heavy: stopped. {KEEPER_GONE}", file=sys.stderr, flush=True)
    stop(job)
    return code or 1


def main():
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    refuse_unwatched()
    command = ["nice", "-n", "5", *sys.argv[1:]]
    slot, job = acquire(command)
    with slot:
        code, peak = guard(job)
        ran = time.monotonic() - job.started
        code = hand_over(slot, job, code)
    command = " ".join(sys.argv[1:])[-160:].replace("\n", " ")
    try:
        safe_write.append(
            DIRECTORY / "finished.log",
            f"{time.strftime('%Y-%m-%d %H:%M')} exit {code} peak {peak / GIGABYTE:.1f}GB "
            f"ran {ran:.3f}s waited {job.waited:.3f}s commit {job.commit} "
            f"{os.getcwd()} {command}",
        )
    except OSError as error:
        say_once(f"Lost the finished.log record for exit {code}. Check the log directory: {error}")
    sys.exit(code if code >= 0 else 128 - code)


if __name__ == "__main__":
    main()
