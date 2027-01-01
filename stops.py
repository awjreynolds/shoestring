"""For the tests: kill a program after each of its writes in turn, and look at what it leaves.

The program runs in this Python beside a watch of its folder. After each call that can write, also
after the end of a child, the watch compares the folder with the picture from before. A difference
is a write. So a file that is emptied and then filled counts twice, and between the two a text is
lost.
"""

import os
import runpy
import signal
import subprocess
import sys
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import NamedTuple

# The names of the calls in C after which the folder can look different.
WRITES = (
    *("open", "write", "writelines", "truncate", "ftruncate", "flush", "close", "__exit__"),
    *("replace", "rename", "unlink", "remove", "mkdir", "rmdir", "symlink", "link", "waitpid"),
    *("chmod", "fchmod", "utime"),
)
KILLED = "killed after the write "


class Run(NamedTuple):
    """One run of a program in a fresh folder, and the check of what a stop left there.

    `before` is code that runs first. `check` raises when something is lost or does not go on.
    """

    folder: Path
    command: list[str]
    environment: dict[str, str]
    check: Callable[[], None]
    before: str = ""


def start(run, stop):
    """Run a program until its write number `stop`, or to its end with 0. Return how it ended."""
    words = [sys.executable, "-B", __file__, run.folder, stop, run.before, *run.command]
    return subprocess.run(
        list(map(str, words)), cwd=run.folder, env=run.environment, capture_output=True, text=True,
        timeout=60, check=False,
    )  # fmt: skip


def each_stop(case, prepare, least):
    """Kill a program after each of its writes, each time in a fresh folder, and check the folder.

    Args:
        case: the test that fails when one check fails.
        prepare: returns the Run for a name. The folder must be a new one for each name.
        least: so many writes the program has at least. Fewer mean that the watch is blind.
    """
    run = prepare("whole")
    whole = start(run, 0)
    case.assertEqual(whole.returncode, 0, whole.stderr)
    run.check()
    count = int(whole.stderr.splitlines()[-1].removeprefix("writes: "))
    case.assertGreaterEqual(count, least)

    def one(number):
        run = prepare(f"stop-{number}")
        done = start(run, number)
        place = done.stderr.partition(KILLED)[2].strip() or f"{number}: {done.stderr}"
        # Another program can write there too, so one run has a few writes more than the next.
        ended = done.returncode == 0 and number > least
        if done.returncode != -signal.SIGKILL and not ended:
            return f"it was not killed after {place}"
        try:
            run.check()
        except Exception as error:  # noqa: BLE001 - every failure is told with its place
            return f"after the write {place}: {type(error).__name__}: {error}"
        return ""

    with ThreadPoolExecutor(4) as pool:
        wrong = list(filter(None, pool.map(one, range(1, count + 1))))
    case.assertEqual(wrong, [], "\n".join(wrong))


def picture(folder):
    """Return what can be seen of each file below a folder without reading it."""
    rows = set()
    for top, folders, files in os.walk(folder):
        for name in (*folders, *files):
            path = os.path.join(top, name)
            try:
                facts = os.lstat(path)
            except FileNotFoundError:
                continue
            # A folder changes with the names in it, and those are here already.
            state = () if name in folders else (facts.st_ino, facts.st_size, facts.st_mtime_ns)
            rows.add((path, facts.st_mode, *state))
    return rows


def watched(folder, stop, before, program):
    """Run a program in this process and kill it after a write."""
    monitor, seen, writes = sys.monitoring, picture(folder), 0

    def returned(code, _offset, called, _first):
        nonlocal seen, writes
        name = getattr(called, "__name__", "")
        if name not in WRITES or (now := picture(folder)) == seen:
            return
        seen, writes = now, writes + 1
        if writes == stop:
            place = f"{writes}: {name} in {code.co_name}, {Path(code.co_filename).name}"
            os.write(2, f"{KILLED}{place}\n".encode())
            os.kill(os.getpid(), signal.SIGKILL)

    monitor.use_tool_id(monitor.PROFILER_ID, "stops")
    monitor.register_callback(monitor.PROFILER_ID, monitor.events.C_RETURN, returned)
    # The end of a call in C is told with the calls.
    monitor.set_events(monitor.PROFILER_ID, monitor.events.CALL)
    sys.path[0] = str(Path(program).parent)
    try:
        exec(before, {})  # noqa: S102 - the test gives this code
        runpy.run_path(program, run_name="__main__")
    finally:
        monitor.set_events(monitor.PROFILER_ID, 0)
        sys.stdout.flush()
        print(f"writes: {writes}", file=sys.stderr)


if __name__ == "__main__":
    _, place, number, first, *sys.argv = sys.argv
    watched(place, int(number), first, sys.argv[0])
