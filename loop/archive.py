"""Archive the Codex sessions of finished threads. Undo one with: codex unarchive ID

usage: archive.py --settings FILE [--list | --one | --paths]
It takes only sessions that ran in the checkout or in a worktree of this project, as git says it: two
projects may keep their worktrees in one folder.
"""

import functools
import json
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent)]
import job_rows
import watch
from own_repository import is_own
from state_owner import stranger

import factory_settings

SESSIONS = Path(watch.SETTINGS["lead"]["home"]) / ".codex/sessions"
QUEUE = watch.FOLDER / "queue.json"
MARK = "this message came through T3 Code's tools"
TIDY = "Archive finished T3 Code threads"
HEAD = 400_000
QUIET_SECONDS = 30 * 60


def all_sessions():
    """Return the file and the first row of each session."""
    for path in sorted(SESSIONS.rglob("rollout-*.jsonl")):
        with path.open(errors="replace") as file:
            try:
                first = json.loads(file.readline())
            except ValueError:
                continue
        yield path, first.get("payload", first)


def live_threads(known):
    """Return the Codex threads that are not finished.

    One that waits for its background task lives, even when somebody settled it.
    """
    return [
        t
        for t in watch.threads(known)
        if t["providerInstanceId"].startswith("codex")
        and (t["status"] in watch.LIVE or t["status"] != "completed" and not t["settled"])
    ]


def works_in(thread):
    """Return the folder in which a thread works, as T3 names it: its worktree or the checkout."""
    try:
        return Path(watch.show(thread)["thread"]["worktreePath"] or watch.REPO).resolve()
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as error:
        why = f"T3 does not say where {thread['title']} works, nothing archived: {error!r}"
        sys.exit(why)


@functools.cache
def own(folder):
    """Return whether a folder is one of this project. Its name says nothing: git does."""
    return is_own(watch.REPO, folder)


def ours(path, meta):
    """Return whether T3 started this session for this project and it is quiet now."""
    if isinstance(meta.get("source"), dict) or not own(meta.get("cwd") or ""):
        return False
    late = time.time() - path.stat().st_mtime >= QUIET_SECONDS
    return late and MARK in path.read_text(errors="replace")[:HEAD]


def activity():
    """Return the folders and branches in use now."""
    entries = json.loads(watch.STARTED.read_text()) if watch.STARTED.exists() else {}
    known = {job_rows.thread_of(value): number for number, value in entries.items()}
    live = live_threads(known)
    if watch.child("dispatch.py") and not QUEUE.exists():
        sys.exit(f"{QUEUE} is missing, but this project has a dispatcher: nothing archived")
    queue = job_rows.numbered(json.loads(QUEUE.read_text())) if QUEUE.exists() else []
    numbers = {known[t["threadId"]] for t in live if t["threadId"] in known}
    numbers.update(watch.number(t) for t in live if watch.TITLE.match(t["title"]))
    places = {works_in(t) for t in live}
    busy = {row["branch"] for row in queue if row["num"] in numbers}
    return places, busy


def finished():
    """Return candidates with their paths for a last check before each archive."""
    places, busy = activity()
    for path, meta in all_sessions():
        if not ours(path, meta):
            continue
        folder = Path(meta["cwd"]).resolve()
        if places & {folder, *folder.parents}:
            continue
        if folder == watch.REPO.resolve():
            if TIDY not in path.read_text(errors="replace")[:HEAD]:
                yield meta["id"], "reader", path, folder
            continue
        asked = ["git", "-C", str(folder), "branch", "--show-current"]
        branch = subprocess.run(asked, capture_output=True, text=True, check=False).stdout.strip()
        if branch and branch not in busy:
            yield meta["id"], branch, path, folder


def archive(limit=None):
    """Archive the finished sessions and count them. The first failure ends the program."""
    done = 0
    for session, branch, path, folder in list(finished())[:limit]:
        places, busy = activity()
        if places & {folder, *folder.parents} or (
            folder != watch.REPO.resolve() and branch in busy
        ):
            continue
        if not path.is_file() or time.time() - path.stat().st_mtime < QUIET_SECONDS:
            continue
        run = subprocess.run(
            ["codex", "archive", session],
            capture_output=True,
            text=True,
            stdin=subprocess.DEVNULL,
            timeout=60,
            check=False,
        )
        if run.returncode:
            print("archived", done)
            sys.exit(f"FAILED {session} {branch} {(run.stderr or run.stdout).strip()[-200:]}")
        done += 1
    return done


def main():
    if factory_settings.wants_paths():
        factory_settings.show([watch.REPO, QUEUE, SESSIONS, watch.STARTED, watch.PIN], [watch.PIN])
    elif why := stranger(watch.SETTINGS):
        sys.exit(f"REFUSED: {why}. Correct the settings. Nothing was archived")
    elif "--list" in sys.argv:
        found = [(session, branch) for session, branch, _, _ in finished()]
        print(len(found), *found[-4:], sep="\n")
    else:
        print("archived", archive(1 if "--one" in sys.argv else None))


if __name__ == "__main__":
    try:
        main()
    except job_rows.WrongProject as error:
        sys.exit(str(error))
