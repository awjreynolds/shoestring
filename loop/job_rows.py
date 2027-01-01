"""How every program reads the two files of the dispatcher: `queue.json` and `dispatched.json`."""

import fcntl
import json
import os
import re
import tempfile
from pathlib import Path

THREAD = r"\S*[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}"
HELD = "HOLD"
REASONED = re.compile(rf"{HELD}\b[:\s]*(?P<why>[^:\s].*?)\s+NEXT:\s*(?P<step>\S.*)", re.DOTALL)
FORM = f"{HELD}: the reason. NEXT: the next step"
# What handover.py writes behind the number of a job. Its tests hold the two together.
HAND_OVER = re.compile(
    r": (?:PR #\d+ into \S+, head [0-9a-f]{40}|head [0-9a-f]{40} on \S+, not pushed)"
    r", (?:required checks green|REQUIRED CHECKS RED: )"
)
PROJECT_ID = "t3-project-id"
ENDED = {"completed", "interrupted", "failed", "idle"}


class WrongProject(ValueError):
    """T3 did not identify all threads as belonging to this project."""


def project_id(pin, ids, learn=True):
    """Read the first complete ID. Only a unanimous list may supply a missing one.

    Without `learn` it is supplied for this call alone, and no file is written.
    """
    if not learn:
        kept = pin.read_text().strip() if pin.exists() else ""
        return kept or (next(iter(ids)) if len(ids) == 1 else "")
    try:
        with pin.open() as old:
            expected = old.read().strip()
            if expected or len(ids) != 1:
                return expected
            # Two readers of an old empty file must not remove each other's replacement.
            fcntl.flock(old, fcntl.LOCK_EX)
            if expected := pin.read_text().strip():
                return expected
            pin.unlink()
    except FileNotFoundError:
        pass
    if len(ids) != 1:
        return ""
    with tempfile.NamedTemporaryFile(mode="w", dir=pin.parent, prefix=f".{pin.name}.") as note:
        note.write(next(iter(ids)) + "\n")
        note.flush()
        try:
            os.link(note.name, pin)
        except FileExistsError:
            pass
    return pin.read_text().strip()


def project_threads(settings, ask, learn=True):
    """Trust the first nonempty, unanimous answer for this checkout. Never mix projects.

    The dispatcher, watcher and merge program may learn the ID at the same time. Only the
    first creates the file. A partial or conflicting ID stops the round. Without `learn` the
    call only reads.
    """
    rows = ask("list", "--project", settings["checkout"])
    if not isinstance(rows, list):
        raise TypeError("T3 gave no thread list")
    if not rows:
        return []
    for row in rows:
        if (
            not isinstance(row, dict)
            or not isinstance(row.get("projectId"), str)
            or not row["projectId"].strip()
        ):
            raise WrongProject("T3 thread without a projectId, refusing the list")
    ids = {row["projectId"] for row in rows}
    paths = settings.get("paths", {})
    folder = (
        Path(paths["folder"]) if "folder" in paths else Path(settings["threads"]["queue"]).parent
    )
    expected = project_id(folder / PROJECT_ID, ids, learn)
    if ids != {expected}:
        started = Path(settings.get("threads", {}).get("started", folder / "dispatched.json"))
        entries = json.loads(started.read_text()) if started.exists() else {}
        refused = {row.get("threadId") for row in rows if row["projectId"] != expected}
        recorded = sorted(refused & {thread_of(value) for value in entries.values()} - {""})
        detail = f", review {started.name}: {', '.join(recorded)}" if recorded else ""
        why = f"differs from {expected}" if expected else "is unknown or mixed"
        raise WrongProject(f"T3 projectId {why}, refusing the list{detail}")
    return rows


def works(row):
    """A settled thread still works while a task, question or thread wait is open."""
    waits = ("pendingBackgroundTasks", "waitingForInput", "blockedOnThreadWait")
    return row["status"] not in ENDED or any(row.get(name) for name in waits)


def worker_status(row):
    """A completed turn with work pending will wake again."""
    if row["status"] in ENDED and works(row):
        return "waiting"
    return row["status"]


def numbered(queue):
    """Return the queue with each job number as text, as the entries and the titles name it.

    A number that is none is an error: its job could start again each round.
    """
    seen = set()
    for place, row in enumerate(queue, 1):
        number = str(row["num"]) if type(row["num"]) is int else row["num"]
        if not isinstance(number, str) or not re.fullmatch(r"0|[1-9][0-9]*", number):
            raise ValueError(f"job {place} of the queue has the number {row['num']!r}: write 7")
        if number in seen:
            raise ValueError(
                f"duplicate job number {number} in the queue: give each job its own number"
            )
        seen.add(number)
        row["num"] = number
    return queue


def thread_of(entry):
    """Return the thread ID that an entry names, as T3 or the lead wrote it, or nothing."""
    try:
        name = json.loads(entry)["threadId"]
    except (ValueError, TypeError, KeyError):
        name = entry if re.fullmatch(THREAD, str(entry)) else ""
    return name.strip() if isinstance(name, str) else ""


def job_of(title, word):
    """Return the number of the job that the title of a thread names, or nothing."""
    found = re.match(rf"{re.escape(word)} (\d+)", title)
    return found[1] if found else ""


def held(row):
    """Return whether a job waits for the lead."""
    return str(row["base"]).startswith(HELD)


def reason(row):
    """Return why a job is held and what its next step is, or nothing when one is missing."""
    found = REASONED.fullmatch(" ".join(str(row["base"]).split()))
    return (found["why"].rstrip(" .;,"), found["step"].rstrip(" .")) if found else None
