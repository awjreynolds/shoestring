"""What stream.py looks at: T3 threads, the log, hosted runs and the health of the loop.

usage: watch.py --settings FILE [--paths]
stream.py decides what of it wakes the lead. A call of this file lists the threads.
"""

import datetime
import json
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent)]
import job_rows
import rounds
import runners

import factory_settings
from factory_settings import COMMAND, LIMIT, OTHERS, PLACE

# A table that may be absent means that the project has none of it.
FORM = {
    "repository": str,
    "checkout": PLACE,
    "state?": PLACE,
    "threads": {"word": str, OTHERS: str},
    "paths": {"folder": PLACE, "goal": PLACE, OTHERS: str},
    "lead": {
        "home": PLACE,
        "closed": PLACE,
        "closed_for_work?": PLACE,
        "children?": [COMMAND],
        OTHERS: str,
    },
    "programs?": [{"name": str, "minutes": LIMIT, "mark?": PLACE}],
    "train?": {"work": str, "release?": str, OTHERS: str},
    "machines?": {"workflow": str, OTHERS: str},
}
SETTINGS = factory_settings.read(factory_settings.chosen(), FORM)
WORD = SETTINGS["threads"]["word"]
TITLE = re.compile(rf"{re.escape(WORD)} (\d+)")
WORK_BRANCH = SETTINGS.get("train", {}).get("work")
RELEASE_BRANCH = SETTINGS.get("train", {}).get("release")
WORKFLOW = SETTINGS.get("machines", {}).get("workflow")
FOLDER = Path(SETTINGS["paths"]["folder"])
REPO = Path(SETTINGS["checkout"])
GOAL = Path(SETTINGS["paths"]["goal"])
TRAIN = FOLDER / "train.json"
CLOSED = Path(SETTINGS["lead"]["closed"])
WORK = Path(SETTINGS["lead"].get("closed_for_work", CLOSED.with_name("CLOSED-FOR-WORK")))
# The memory alarm writes them: a queue that memory holds, and programs that grow. A line, an alarm.
NOTICES = [CLOSED.with_name(name) for name in ("MEMORY-NOTICE", "MEMORY-GROWTH")]
ALARM = next(
    (
        row
        for row in SETTINGS.get("programs", [])
        if row["name"] == "memory alarm" and "mark" in row
    ),
    None,
)
GITHUB = SETTINGS["repository"]
READS = [REPO, GOAL, TRAIN, CLOSED, WORK, *NOTICES, HERE / "usage.py", HERE / "archive.py"]
PIN = FOLDER / job_rows.PROJECT_ID
STARTED = FOLDER / "dispatched.json"
READS.extend([PIN, STARTED])
if ALARM:
    READS.append(Path(ALARM["mark"]))
LIVE = {"running", "queued", "starting", "pending", "preparing", "waiting"}
QUIET_MINUTES = 110
ALLOWANCE = 97
DISK = 45
# In seconds: so long an event that is ready waits for the open hosted runs. So many are named.
OPEN_SECONDS, OPEN_RUNS = 6, 3
LINE = re.compile(r"(?:- )?(?:\d+ \w{3}(?: \d\d:\d\d)?:? )?NEEDS LEAD (\w+)")


def said(*command, seconds=120):
    """The output of a command. A failure or a late answer is an error."""
    run = subprocess.run(
        command, capture_output=True, text=True, cwd=REPO, timeout=seconds, check=False
    )
    if run.returncode:
        raise OSError(f"{' '.join(command[:3])}: {(run.stderr or run.stdout).strip()[-200:]}")
    return run.stdout


def threads(known=None):
    """The numbered threads of this project, which T3 knows by the folder of the call.

    One whose turn ended but whose background task will wake it is waiting.
    """

    def ask(*args):
        return json.loads(said("t3", "thread", *args, "--json"))

    if known is None:
        entries = json.loads(STARTED.read_text()) if STARTED.exists() else {}
        if not isinstance(entries, dict):
            raise ValueError(f"{STARTED} must hold the dispatched jobs by number")
        known = {job_rows.thread_of(value): task for task, value in entries.items()}
    found = []
    for row in job_rows.project_threads(SETTINGS, ask):
        task = known.get(row["threadId"])
        if task is None:
            title = TITLE.match(row["title"])
            if not title:
                continue
            task = title[1]
        found.append(row | {"job": task, "status": job_rows.worker_status(row)})
    return found


def show(thread):
    """One thread with its last message."""
    return json.loads(said("t3", "thread", "show", thread["threadId"], "--messages", "1", "--json"))


def number(thread):
    """The dispatched job number, or the title number for a thread started by hand."""
    return thread["job"]


def blocks():
    """The log in blocks: each line that is finished, with the indented lines below it."""
    text = GOAL.read_text(errors="replace")
    return re.split(r"\n(?! )", text[: text.rfind("\n") + 1].rstrip("\n"))


def child(program):
    """The words that start a program of the loop, or nothing when this project has none."""
    commands = [row["command"] for row in SETTINGS["lead"].get("children", [])]
    return next((c for c in commands if any(Path(word).name == program for word in c)), [])


def missing(program, live):
    """Whether this project has a program of the loop that does not run."""
    return bool(child(program)) and program not in live


def alarms():
    """What is wrong with memory, battery or their alarm.

    The alarm opens the gate that it closed for memory. A command that waits long there is in its
    notice, so that gate alone is no problem. With a line that a person added it is one.
    """
    gates = {"closed": CLOSED, "closed for work": WORK}
    texts = {word: gate.read_text() for word, gate in gates.items() if gate.exists()}
    problems = [
        f"the build gate is {word}: {text.strip()[:200]}"
        for word, text in texts.items()
        if word != "closed" or not re.fullmatch(r"Closed by the memory alarm at .*\n", text)
    ]
    for file in NOTICES:
        problems += file.read_text().splitlines() if file.exists() else []
    if not ALARM:
        return problems
    mark = Path(ALARM["mark"])
    age = time.time() - mark.stat().st_mtime if mark.exists() else -99
    return (
        problems
        if -5 <= age <= ALARM["minutes"] * 60
        else [*problems, "the memory and battery alarm is not running"]
    )


def used():
    """The used part of the Codex allowance in percent."""
    found = re.search(r"now ([\d.]+)%", said(sys.executable, "-B", str(HERE / "usage.py")))
    return float(found[1]) if found else 0.0


def quiet(thread):
    """The minutes since a thread did something."""
    last = datetime.datetime.fromisoformat(thread["updatedAt"])
    return (datetime.datetime.now(datetime.UTC) - last).total_seconds() / 60


def idle(found):
    """Say that no thread works, or nothing."""
    return "" if any(t["status"] in LIVE for t in found) else "no thread is running"


def thread_health(found, hold):
    """One failed lookup leaves the other threads visible."""
    problems = []
    for thread in [t for t in found if t["status"] in LIVE]:
        title = thread["title"]
        try:
            if quiet(thread) > QUIET_MINUTES:
                problems.append(f"{title} did nothing for {QUIET_MINUTES} minutes")
            if show(thread)["thread"]["pendingRequestCount"]:
                problems.append(f"{title} waits for an answer in T3")
        except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as error:
            hold(f"{title}: {error!r}", "no answer, asked again")
    return problems


def health():
    """Check programs, disk and allowance even when T3 gives no list."""
    problems = []
    running = set(rounds.live().values())
    if missing("dispatch.py", running):
        problems.append("the queue program is not running")
    commands = [row["command"] for row in SETTINGS["lead"].get("children", [])]
    if any(map(factory_settings.runs_long_checks, commands)) and "hosted.py" not in running:
        problems.append("the program for long checks is not running")
    if missing("merge-when-green.py", running):
        problems.append("the merge program is not running: nobody tells red checks")
    if shutil.disk_usage(REPO).free < DISK * 2**30:
        problems.append(f"less than {DISK} GiB of disk is free")
    if used() >= ALLOWANCE:
        problems.append(
            f"{ALLOWANCE}% of the Codex allowance is used: every thread commits and hands over now"
        )
    return problems


def tidy():
    """Archive finished Codex sessions. Return what went wrong."""
    run = subprocess.run(
        [sys.executable, "-B", str(HERE / "archive.py")],
        capture_output=True,
        text=True,
        check=False,
    )
    return [f"archive.py: {(run.stderr or run.stdout).strip()[-200:]}"] if run.returncode else []


def hosted():
    """The ended hosted long checks, oldest first: attempt, name and result.

    GitHub without an answer is an error.
    """
    if not WORKFLOW:
        return {}
    rows = json.loads(
        said(
            "gh",
            "run",
            "list",
            "-R",
            GITHUB,
            "--workflow",
            WORKFLOW,
            "-L",
            "50",
            "--json",
            "databaseId,attempt,displayTitle,status,conclusion,updatedAt",
            seconds=60,
        )
    )
    return {
        f"{row['databaseId']} {row['attempt']}": (
            row["displayTitle"],
            row["conclusion"],
            row.get("updatedAt"),
        )
        for row in reversed(rows)
        if row["status"] == "completed"
    }


def open_hosted():
    """One line for each of the oldest long checks that have not ended, or why nobody knows.

    An event waits for this. So nothing is raised, and every question has the same end.
    """
    if "hosted" not in SETTINGS or not WORKFLOW:
        return []
    runners.LATEST = time.monotonic() + OPEN_SECONDS
    try:
        one = runners.project("", factory_settings.chosen())
        found = {}
        for state in runners.OPEN:
            fields = ".run_started_at", ".run_attempt", ".display_title", ".status"
            found |= runners.listed_runs(one, f"status={state}", *fields)
        rows = sorted((row[0], number, *row[1:]) for number, row in found.items())
        rows = [row[:-1] for row in rows if row[-1] == one.workflow]
        oldest = {f"{row[1]}/attempts/{row[2]}": row for row in rows[:OPEN_RUNS]}
        working = [name for name, row in oldest.items() if row[-1] == "in_progress"]
        jobs = runners.side_by_side(
            lambda name: runners.jobs_of(one, name, ".status", '.started_at // ""'), working
        )
        lines = [open_line(*row, jobs.get(name, [])) for name, row in oldest.items()]
    except (Exception, factory_settings.Refused) as error:  # noqa: BLE001 - it may stop no event
        return [f"HOSTED open: unknown, no answer: {' '.join(str(error).split())[:200]}"]
    if len(rows) > OPEN_RUNS:
        lines[-1] += f", and {len(rows) - OPEN_RUNS} more"
    return lines


def open_line(asked, number, attempt, title, state, jobs):
    """Say how long a run waits or works.

    A job that an attempt does not repeat keeps its old start, which does not count.
    """
    begun = [
        start for status, start in jobs if status in ("in_progress", "completed") and start >= asked
    ]
    minutes = max(0, int(runners.minutes_since(min(begun, default=asked))))
    said = f"queued {minutes} min"
    if state == "in_progress":
        done = sum(status == "completed" for status, _ in jobs)
        said = f"in progress {minutes} min, {done} of {len(jobs)} jobs done"
    return f"HOSTED open: {number}/{attempt} {title[:150]}: {said}"


def base(pull):
    """The branch that a pull request goes into. GitHub without an answer is an error."""
    return json.loads(
        said("gh", "pr", "view", pull, "-R", GITHUB, "--json", "baseRefName", seconds=60)
    )["baseRefName"]


def judged():
    """The hosted runs that merge-when-green.py judges. It tells the lead about them."""
    return json.loads(TRAIN.read_text())["runs"] if TRAIN.exists() else {}


if __name__ == "__main__":
    if factory_settings.wants_paths():
        sys.exit(factory_settings.show(READS, [PIN]))
    try:
        for row in threads():
            print(row["status"], row["title"], row["threadId"])
    except job_rows.WrongProject as error:
        sys.exit(str(error))
