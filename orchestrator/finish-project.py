"""End the orchestrator of one project, and print the prompt with which a fresh session goes on.

usage: python3 -B finish-project.py --settings FILE
It refuses while something is open and names each thing. What it cannot read counts as open. It
refuses without a state page that is newer than the log. Then it asks the programs of this project
to end, kills nothing, looks once more and puts what it counted into the page. A run on GitHub that
waits for a person is not open: the page and the prompt name it. The prompt stays in continue.md
beside the page. Other projects and the shared parts of this Mac go on. It works only
with the state of this project and in folders that belong to its checkout.
"""

import datetime
import fcntl
import hashlib
import json
import re
import sys
from contextlib import ExitStack
from pathlib import Path
from typing import NamedTuple

import kit
from kit import FACTORY, NOTHING, PAGE, WAITS, Refused, Silent, load, said

# In the order in which a run goes through them, so that none slips by between two questions. One that
# waits for a person can go on, and one that goes on can come to wait. The empty word asks for the
# newest runs of any state, so that a state with a new name is seen too.
WAITING = "waiting"
RUNS = (WAITING, "requested", "pending", "queued", "in_progress", WAITING, "")
# GitHub names no more runs of one state than this.
MOST_RUNS, NEWEST = 1000, 100
THREAD = {
    "threadId": str,
    "title": str,
    "status": str,
    "settled": bool,
    "pendingBackgroundTasks": list,
    "waitingForInput": bool,
    "blockedOnThreadWait": bool,
}
RUN = {"databaseId": int, "status": str, "displayTitle": str}
PULL = {"number": int, "title": str, "headRefOid": str}
FOR_LEAD = re.compile(r"(?:- )?(?:\d+ \w{3}(?: \d\d:\d\d)?:? )?NEEDS LEAD (\w+)")
END = "<!-- the end of what the program counted -->"
SECTION = re.compile(rf"^## {kit.COUNTED}[^\n]*\n(?:(?!## )[^\n]*\n)*?{END}\n?", re.MULTILINE)
STOP_SECONDS = 600


class Look(NamedTuple):
    """What one look found that is not open: the ended threads, the runs that wait for a person."""

    threads: list
    waits: list


def workers(settings):
    """Return the threads of the jobs of this project.

    One that the dispatcher wrote down is a worker with any title, and so is each other one with the
    title of a job.
    """
    file = settings["threads"]["started"]
    entries = load(file)
    known = {number: kit.job_rows.thread_of(entry) for number, entry in entries.items()}

    def ask(*args):
        rows = kit.rows(THREAD, "t3", "thread", *args, "--json")
        listed = {row["threadId"] for row in rows}
        for number, name in known.items():
            if name and name not in listed:
                row = missing_worker(settings, number, name, entries[number])
                if row:
                    rows.append(row)
                    listed.add(name)
        return rows

    recorded = set(known.values())
    return [
        row
        for row in kit.job_rows.project_threads(settings, ask)
        if row["threadId"] in recorded or re.search(settings["threads"]["title"], row["title"])
    ]


def missing_worker(settings, number, name, entry):
    """A deleted thread needs an explicit decision. Keep its ID to prevent redispatch."""
    command = ("t3", "thread", "show", name, "--messages", "1", "--json")
    try:
        row = json.loads(said(*command, where=settings["checkout"]))["thread"]
        kit.check_row(row, THREAD | {"projectId": str}, "t3 thread show")
        if row["threadId"] != name:
            raise Silent("T3 returned a different thread")
        return row
    except (Silent, ValueError, KeyError, TypeError) as error:
        confirmed = {"threadId": name, "confirmedDeleted": name}
        if entry.lstrip().startswith("{") and json.loads(entry) == confirmed:
            return None
        line = f"{json.dumps(number)}: {json.dumps(json.dumps(confirmed))}"
        file = settings["threads"]["started"]
        raise Refused(
            f"REFUSED: no evidence for thread {name} ({error}). The page stays unchanged. "
            f"Retry t3 thread show {name}. Only after verifying deletion, replace job "
            f"{number} in {file} with this entry and repeat Finish: {line}"
        ) from error


def unread(settings, told):
    """Yield each line for the orchestrator that the watcher did not tell yet.

    The names of the lines are those of the watcher: its file watch-place.json holds what it told.
    """
    text = Path(settings["paths"]["goal"]).read_text(encoding="utf-8", errors="replace")
    whole, _, half = text.rpartition("\n")
    if told.get("pending"):
        yield "worker events waiting for checks. Start the watcher and read them before Finish"
    seen, found = {}, list(told.get("outbox", []))
    for block in filter(FOR_LEAD.match, re.split(r"\n(?! )", whole.rstrip("\n"))):
        name = hashlib.sha256(block.encode()).hexdigest()[:16]
        seen[name] = seen.get(name, 0) + 1
        if f"{name}:{seen[name]}" not in told.get("lines", []):
            found.append(block)
    for line in found:
        first = str(line).splitlines()[0][:200]
        yield f"nobody read this hand-over: {first}. The watcher tells it: start it once"
    if half.strip():
        yield f"the last line of the log has no end, somebody may write it now: {half[:200]}"


def jobs(settings):
    """Yield each job that did not start, or of which nobody knows whether or why not."""
    file = settings["threads"]["started"]
    started = load(file)
    for number, entry in started.items():
        if not kit.job_rows.thread_of(entry):
            yield (
                f"nobody knows whether job {number} started: {entry}. Look for its thread: write "
                f"the ID into {file}, or take the entry out"
            )
    for row in kit.jobs(settings):
        if row["num"] in started:
            continue
        if not kit.job_rows.held(row):
            yield f"a job waits for its start: {row['title']}. Let it run, or put it on hold"
        elif kit.job_rows.reason(row) is None:
            yield (
                f"a job is on hold without a reason and a next step: {row['title']}. Write as its "
                f"base: {kit.job_rows.FORM}"
            )


def ask_runs(settings, most, *words):
    """Return the runs on GitHub that fit some words."""
    asked = ("gh", "run", "list", "-R", settings["repository"], "--all", *words, "-L", str(most))
    return kit.rows(RUN, *asked, "--json", ",".join(RUN))


def runs(settings):
    """Return the runs on GitHub that go on, and the numbers of those that wait for a person.

    What is neither ended nor waits goes on. An answer that can be cut off is an error.
    """
    goes, waits = {}, set()
    for state in RUNS:
        words = ("--status", state) if state else ()
        rows = ask_runs(settings, MOST_RUNS if state else NEWEST, *words)
        if state and len(rows) >= MOST_RUNS:
            raise ValueError(f"GitHub names {len(rows)} runs that are {state}, perhaps not all")
        for row in rows:
            now = state or row["status"]
            if now == WAITING:
                waits.add(row["databaseId"])
            elif now != "completed":
                goes[row["databaseId"]] = row["displayTitle"]
    return goes, sorted(waits)


def permits(settings, requests):
    """Return the runs that never began, because a person must allow them for a pull request.

    GitHub calls such a run completed. For a pull request that is closed nobody waits.
    """
    found = set()
    for pull in requests:
        words = ("--commit", pull["headRefOid"], "--status", "action_required")
        found |= {row["databaseId"] for row in ask_runs(settings, MOST_RUNS, *words)}
    return sorted(found)


def refuse_open(settings, when):
    """Return what one look found, or refuse with each thing that is open.

    The threads come first: a worker that ended pushes nothing and writes no line any more.
    """
    if why := kit.state_owner.stranger(settings, marked=True):
        raise Refused(f"REFUSED {when}: {why}")
    threads = workers(settings)
    told = kit.watcher(settings)
    found = [f"a worker runs: {row['title']}" for row in threads if kit.job_rows.works(row)]
    for row in threads:
        status, run = row["status"], row.get("latestRunId")
        if status in ("failed", "interrupted") and (
            not run or told.get("threads", {}).get(row["threadId"]) != [status, run]
        ):
            found.append(
                f"{row['title']} {status} in run {run}. Start the watcher once, "
                "read the event and decide who takes over before finishing"
            )
    found += jobs(settings)
    found += kit.pending(settings, kit.factory_settings.chosen())
    for number in load(Path(settings["paths"]["folder"]) / "approved.json"):
        found.append(f"an approved pull request is not merged: #{number}. Merge it or take it out")
    goes, waits = runs(settings)
    found += [f"a run on GitHub goes on: {number} {title}" for number, title in goes.items()]
    found += unread(settings, told)
    if found:
        raise Refused("\n- ".join([f"REFUSED, still open {when}:", *found]))
    return Look(threads, waits)


def judge_page(settings, file, before=None):
    """Refuse a page that is missing, older than the log or against the open questions."""
    lead = Path(settings["lead"]["folder"])
    path, goal = lead / PAGE, Path(settings["paths"]["goal"])
    if not path.is_file():
        raise Refused(f"REFUSED: there is no state page {path}: write it")
    parts = kit.page(path)
    data = goal.read_bytes()
    stamp = f"<!-- Log {len(data)} bytes sha256 {hashlib.sha256(data).hexdigest()} -->"
    saved = next((line for line in kit.counted(parts) if line.startswith("<!-- Log ")), None)

    # For unstamped pages prefer the filesystem's change order. On a coarse
    # clock, use modification time to break ties. A complete tie proves nothing.
    def order(file):
        info = file.stat()
        return info.st_ctime_ns, info.st_mtime_ns

    stale = saved != stamp if saved else order(path) <= order(goal)
    if stale or (before and before != stamp):
        raise Refused(
            f"REFUSED: {path} does not confirm the last line in {goal}. "
            "Read the log and rewrite the page without the old count. Then repeat Finish"
        )
    asked = kit.inbox.still_open(file)
    if asked and parts[WAITS] == NOTHING:
        raise Refused(
            f"REFUSED: the inbox holds {len(asked)} open questions, and {path} says that "
            "nothing waits for the user"
        )
    return stamp


def stop(settings, file, locks):
    """Ask the programs of this project to end, and look whether they did."""
    # Take each program's own rounds.begin lock as soon as it is free. A running
    # program keeps its lock until rounds.stop lets it complete its last round.
    busy = []
    for name in kit.LOOP_LOCKS:
        path = Path(settings["paths"]["folder"]) / name
        lock = locks.enter_context(path.open("a"))  # direct write: block starts during Finish
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            busy.append(lock)
    rounds = [sys.executable, "-B", str(FACTORY / "loop/rounds.py"), "--settings", str(file)]
    try:
        print(said(*rounds, "stop", seconds=STOP_SECONDS), end="", flush=True)
        for lock in busy:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        after = said(*rounds)
    except BlockingIOError as error:
        raise Refused(
            f"REFUSED: {lock.name} is still held. PAUSE stays. Run Finish again"
        ) from error
    except Silent as error:
        raise Refused(f"REFUSED: {error}. Run this again, and start nothing") from error
    if "No program of the loop lives" not in after:
        raise Refused(f"REFUSED: a program still runs: {after.strip()}")


def pulls(settings):
    """Return the open pull requests."""
    asked = ("gh", "pr", "list", "-R", settings["repository"], "-L", "1000")
    return kit.rows(PULL, *asked, "--json", ",".join(PULL))


def counted(settings, file, look, requests):
    """Return what the page gets from the programs themselves, one line each.

    A run stands there without its title: on GitHub a stranger can choose it, and the prompt repeats
    this line.
    """
    page = f"https://github.com/{settings['repository']}/actions/runs"
    asked = kit.inbox.still_open(file)
    return [
        f"- Threads of jobs, all ended: {len(look.threads)}",
        *(
            f"- Open pull request #{p['number']} at {p['headRefOid']}: {p['title']}"
            for p in requests
        ),
        *(
            f"{kit.ON_GITHUB}run {number}. Next step: approve or reject it at {page}/{number}"
            for number in look.waits
        ),
        *(f"- On hold: {kit.why_held(job)}" for job in kit.held(settings)),
        *(f"- Open question: {line.removeprefix('- ')}" for line in asked),
        kit.checkpoint(settings, asked),
    ]


def add(settings, facts):
    """Put the counted facts into the page, in place of the earlier ones and of nothing else."""
    path = Path(settings["lead"]["folder"]) / PAGE
    day = f"{datetime.datetime.now(datetime.UTC):%d %b %Y, %H:%M} UTC"
    part = "\n".join([f"## {kit.COUNTED}, {day}", *facts, END, ""])
    with kit.safe_write.change(path) as draft:
        if SECTION.search(draft.text):
            draft.text = SECTION.sub(lambda _: part, draft.text, count=1)
        else:
            draft.text = f"{draft.text.rstrip()}\n\n{part}"
    return path


def folders(settings):
    """Yield what to do with the worktree of each job that started. No other one is named."""
    started = load(settings["threads"]["started"])
    queue = kit.jobs(settings)
    branches = {row["branch"] for row in queue if row["num"] in started and "branch" in row}
    listed = said("git", "-C", settings["checkout"], "worktree", "list", "--porcelain")
    for piece in listed.strip().split("\n\n")[1:]:
        row = dict(line.partition(" ")[::2] for line in piece.splitlines())
        branch, place = row.get("branch", "").removeprefix("refs/heads/"), row["worktree"]
        if branch not in branches:
            continue
        # Git lists a worktree by its path, also when another repository lies there now.
        there = Path(place).exists()
        if there and (why := kit.foreign(settings, place)):
            yield f"leave the folder of {branch} alone: {why}"
        elif there and said("git", "--no-optional-locks", "-C", place, "status", "--porcelain"):
            yield f"leave the worktree of {branch} alone, it has unsaved changes: {place}"
        else:
            yield f"look whether the worktree of {branch} can go: {place}"


def tasks(schedules, threads):
    """Yield what the orchestrator has to clean up itself: its prompts and its threads."""
    for name, when in schedules.items():
        yield f"delete the scheduled prompt {name} ({when})"
    for row in threads:
        if not row["settled"]:
            yield f"settle the thread {row['title']}: t3 thread settle {row['threadId']}"


def finish(settings, file, locks):
    """Look, stop, look again and write. Return the page, the tasks and the prompt."""
    refuse_open(settings, "before the stop")
    schedules = kit.schedules(settings)
    stamp = judge_page(settings, file)
    stop(settings, file, locks)
    refuse_open(settings, "after the stop, and no program runs now")
    trees, requests = list(folders(settings)), pulls(settings)
    asks = permits(settings, requests)
    # All that is written and said comes from this last look.
    look = refuse_open(settings, "at the last look, and no program runs now")
    judge_page(settings, file, stamp)
    look = look._replace(waits=sorted({*look.waits, *asks}))
    path = add(settings, [*counted(settings, file, look, requests), stamp])
    text = kit.present(settings, file)
    kit.leave(settings, text)
    return path, [*tasks(schedules, look.threads), *trees], text


def end_pause(settings):
    """Take away the pause that belongs to this finish. Another one stays."""
    file = Path(settings["paths"]["folder"]) / kit.PAUSE
    if file.exists() and file.read_text(errors="replace").strip() == "finish":
        file.unlink()


def main():
    """Judge the settings and the folders, then finish and print."""
    file = kit.factory_settings.chosen()
    if sys.argv[1:]:
        raise SystemExit(__doc__)
    settings = kit.own(file)
    if why := kit.foreign(settings, settings["checkout"]):
        raise Refused(f"REFUSED: {why}. Nothing was asked and nothing ended")
    try:
        import rounds

        with rounds.gate(exclusive=True) as gate, ExitStack() as locks:
            path, todo, text = finish(settings, file, locks)
            # Keep late launches out after the locks go away, until the next green check.
            gate.write("finished\n")
            gate.flush()
            end_pause(settings)
    except (Silent, OSError, ValueError, KeyError, TypeError, AttributeError) as error:
        raise Refused(f"REFUSED: something cannot be read, so it can be open: {error!r}") from error
    print(f"FINISHED: {settings['repository']}. The state page: {path}")
    print("\n".join(["Now do this:", *(f"- {task}" for task in todo)]))
    print("Then print this as your last words, and do nothing more:\n")
    print(kit.block(text))


if __name__ == "__main__":
    main()
