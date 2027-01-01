"""Stand-ins for commands called on every look by the stream under test."""

import contextlib
import io
import json
import runpy
import subprocess
import sys
import time
import types
from pathlib import Path

run = subprocess.run


def install(top):
    """Keep the real watcher, ps and pulse writes, without a Python per read."""
    import runners
    import watch

    top, clock = Path(top), [0]
    # Their clock moves only with a slow answer of GitHub, so a test knows each limit exactly.
    runners.time = watch.time = types.SimpleNamespace(
        **vars(time) | {"monotonic": lambda: clock[0]}
    )

    def answer(command, **options):
        name, *words = command
        if name == "ps" and "-ax" in words:
            done = run(command, **options)
            for path in top.glob("*/facts"):
                for pid, line in json.loads(path.read_text())["programs"].items():
                    done.stdout += f"{pid} Thu Jan  1 00:00:00 2026 {line}\n"
            return done
        if name == sys.executable and words[0] == "-B":
            path = Path(words[1])
            if path.name in ("usage.py", "archive.py"):
                with contextlib.redirect_stdout(io.StringIO()) as out:
                    runpy.run_path(str(path))
                return subprocess.CompletedProcess(command, 0, out.getvalue(), "")
            if path.name == "pulse.py" and "--changes" in words:
                place = Path(words[words.index("--settings") + 1]).parent
                facts = json.loads((place / "facts").read_text())
                if (
                    path.is_file()
                    and not facts["pulse"]
                    and not facts.get("kill_by_pulse")
                    and "pulse.py" not in facts["dead"]
                ):
                    return subprocess.CompletedProcess(command, 0)
        if name == "gh" and words[0] == "api":
            _, _owner, repo, path = words[1].split("/", 3)
            facts = json.loads((top / repo / "facts").read_text())
            if facts.get("no_api"):
                raise AssertionError("unexpected API call")
            if seconds := facts.get("slow_api"):
                with (top / repo / "limits").open("a") as out:  # direct write: a log of the test
                    print(options["timeout"], file=out)
                clock[0] += min(seconds, options["timeout"])
                if seconds > options["timeout"]:
                    raise subprocess.TimeoutExpired(command, options["timeout"])
            answer = facts.get("api", {}).get(path)
            if answer is None:
                return subprocess.CompletedProcess(command, 1, "", "log unavailable")
            return subprocess.CompletedProcess(command, 0, answer, "")
        if name == "gh":
            place = top / words[words.index("-R") + 1].removeprefix("own/")
        elif name == "t3":
            place = Path(options["cwd"])
        else:
            return run(command, **options)
        facts = json.loads((place / "facts").read_text())
        if name in facts["dead"]:
            return subprocess.CompletedProcess(command, 1, "", "no answer\n")
        if name == "gh" and words[0] == "run":
            value = facts["runs"] if "checks.yml" in words else []
        elif name == "gh" and "statusCheckRollup" in words[-1]:
            value = facts.get("checks", {}).get(
                words[2],
                {
                    "headRefOid": "a" * 40,
                    "statusCheckRollup": [{"name": "test", "conclusion": "SUCCESS"}],
                },
            )
            value = {key: value[key] for key in words[-1].split(",") if key in value}
        elif name == "gh":
            value = {"baseRefName": facts["bases"].get(words[2], "next")}
        elif words[1] == "list":
            value = facts["threads"]
        elif words[2] == facts.get("missing"):
            return subprocess.CompletedProcess(command, 1, "", "no thread\n")
        else:
            said = [{"role": "assistant", "text": "I am done.\n\nNothing changed."}]
            value = {
                "thread": {"pendingRequestCount": facts["pending"]} | facts.get("shown", {}),
                "messages": said,
            }
        return subprocess.CompletedProcess(command, 0, json.dumps(value) + "\n", "")

    subprocess.run = answer


def overlap(stream):
    """Hold the first writer until the other has tried the same lock."""
    fcntl = stream.safe_write.fcntl
    lock = fcntl.flock
    waiting = stream.FOLDER / "waiting"

    def contend(file, operation):
        if file.name != str(stream.safe_write.beside(stream.STEPS)):
            return lock(file, operation)
        try:
            lock(file, operation | fcntl.LOCK_NB)
        except BlockingIOError:
            waiting.touch()
            return lock(file, operation)
        end = time.monotonic() + 30
        while not waiting.exists():
            if time.monotonic() >= end:
                raise AssertionError("the other writer did not try the lock")
            time.sleep(0.01)

    fcntl.flock = contend
