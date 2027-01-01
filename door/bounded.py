"""Run commands that cannot hold their caller: a time limit, an own process group, output in a file.

A child that a failing test leaves behind keeps a pipe open, and whoever reads that pipe waits for
it. A file has no such reader, and the group of a command is ended as soon as the command is.
A child that makes its own session leaves the group. It holds nobody up, but it is not ended.
"""

import contextlib
import os
import signal
import subprocess
import sys
import tempfile
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import factory_settings

# A hook names its own repository in these, and the build queue its own projects. A test that gets
# them has another result here than on GitHub.
OWN = ("GIT_", "FACTORY_")
ENV = {key: value for key, value in os.environ.items() if not key.startswith(OWN)}
# Python would write its compiled files into the checked files.
ENV["PYTHONDONTWRITEBYTECODE"] = "1"
ASK_SECONDS = 120
STOPS = (signal.SIGTERM, signal.SIGHUP, signal.SIGINT)
LOCK, GROUPS, CLOSED = threading.Lock(), set(), threading.Event()


def end(group):
    # A Mac answers PermissionError for a group in which every process has ended already.
    with contextlib.suppress(ProcessLookupError, PermissionError):
        os.killpg(group, signal.SIGKILL)


def wait(command, folder, seconds, env, out, err):
    """Return the exit code, or None when the time limit ended the command."""
    with LOCK:
        if CLOSED.is_set():
            raise InterruptedError("this program was told to stop")
        job = subprocess.Popen(
            command, cwd=folder, env=env, start_new_session=True,
            stdin=subprocess.DEVNULL, stdout=out, stderr=err,
        )  # fmt: skip
        GROUPS.add(job.pid)
    try:
        return job.wait(seconds)
    except subprocess.TimeoutExpired:
        return None
    finally:
        with LOCK:
            end(job.pid)
            GROUPS.discard(job.pid)
        job.wait()


def run(command, folder, seconds, log):
    """Run a long command. The file `log` gets all its words."""
    with log.open("wb") as said:  # direct write: child output for this run
        return wait(command, folder, seconds, ENV, said, subprocess.STDOUT)


def ask(command, folder, env=ENV, seconds=ASK_SECONDS):
    """Run a short command. Return its exit code, its output and its errors. None: no limit."""
    with tempfile.TemporaryFile() as out, tempfile.TemporaryFile() as err:
        env = env | {"GIT_TERMINAL_PROMPT": "0"}
        code = wait(command, folder, seconds, env, out, err)
        said = []
        for file in (out, err):
            file.seek(0)
            said.append(file.read().decode(errors="surrogateescape").strip("\n"))
    if code is None:
        said[1] += f" no answer in {seconds} seconds"
    return code, *said


def git(folder, *words, env=ENV, seconds=ASK_SECONDS):
    code, out, err = ask(["git", *words], folder, env, seconds)
    if code != 0:
        raise factory_settings.Refused(f"REFUSED: git {words[0]}: {err.strip()}")
    return out


def stop(number, _):
    raise SystemExit(128 + number)


@contextlib.contextmanager
def workers(size):
    """Give a pool of threads. When this program is told to stop, all their commands end too."""
    before = {number: signal.signal(number, stop) for number in STOPS}
    try:
        with ThreadPoolExecutor(size) as pool:
            try:
                yield pool
            except BaseException:
                pool.shutdown(wait=False, cancel_futures=True)
                with LOCK:
                    CLOSED.set()
                    for group in GROUPS:
                        end(group)
                raise
    finally:
        for number, handler in before.items():
            signal.signal(number, handler)
