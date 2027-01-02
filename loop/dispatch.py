"""Start the jobs of the queue in T3, each when its base is ready and its subscription has fuel.

usage: dispatch.py --settings FILE [--paths]
`queue.json` in `paths.folder` holds the jobs, `dispatched.json` what became of each. A file PAUSE
there stops new starts. The gauge of the settings says who builds, and which model at what effort
does each kind of work.
"""

import datetime
import fcntl
import json
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent), str(HERE.parent / "delegation")]
import rounds
from brief import complete
from job_rows import PROJECT_ID, held, job_of, numbered, project_threads, thread_of, worker_status

import factory_settings
import safe_write
from factory_settings import OTHERS, PLACE

FORM = {
    "state": PLACE,
    "checkout": PLACE,
    "paths": {"folder": PLACE, "goal": PLACE, OTHERS: str},
    "threads": {"gauge": [str], "word": str, OTHERS: str},
    "train": {"work": str, OTHERS: str},
}
SETTINGS = factory_settings.read(factory_settings.chosen(), FORM)
FOLDER = Path(SETTINGS["paths"]["folder"])
REPO = Path(SETTINGS["checkout"])
GOAL = Path(SETTINGS["paths"]["goal"])
PULSE = Path(SETTINGS["state"]) / "pulse.json"
GAUGE, WORD = SETTINGS["threads"]["gauge"], SETTINGS["threads"]["word"]
WORK = f"origin/{SETTINGS['train']['work']}"
LIVE = {"running", "queued", "starting", "pending", "preparing", "waiting"}
STATE = FOLDER / "dispatched.json"
LOCK = FOLDER / "dispatch.lock"
LAUNCH = FOLDER / "launch.lock"
LOG, FUEL = FOLDER / "dispatch.log", FOLDER / "fuel.json"
FREE_GIB = 58


def log(text):
    safe_write.append(LOG, f"{datetime.datetime.now():%H:%M} {text}")


def tell(text):
    safe_write.append(GOAL, f"- NEEDS LEAD {text}")


def listed():
    """Return the threads that T3 lists for the project of the checkout."""

    def ask(*args):
        done = subprocess.run(
            ["t3", "thread", *args, "--json"], capture_output=True, text=True, cwd=REPO, check=True
        )
        return json.loads(done.stdout)

    return project_threads(SETTINGS, ask)


def threads(done):
    """Only a recorded worker releases its base. Count live threads even before recovery."""
    rows = listed()
    statuses = {row["threadId"]: worker_status(row) for row in rows}
    seen = {num: statuses.get(thread_of(entry)) for num, entry in done.items()}
    running = {num for num, status in seen.items() if status in LIVE}
    for row in rows:
        if statuses[row["threadId"]] in LIVE and (number := job_of(row["title"], WORD)):
            running.add(number)
    return seen, running


def fuel():
    """Return what the gauge says now: who builds, all models, and the state of both weeks."""
    return json.loads(subprocess.run(GAUGE, capture_output=True, text=True, check=True).stdout)


def real_reserve(plan):
    """Return who is at the reserve for another reason than the project that goes first."""
    held = plan.get("waiting", [])
    return {lead for lead, now in plan["states"].items() if now == "reserve" and lead not in held}


def saved(text):
    """Return the saved plan, or nothing when the text is no whole plan."""
    try:
        plan = json.loads(text)
    except ValueError:
        return None
    parts = {"build", "review", "benchmarks", "states"}
    return plan if isinstance(plan, dict) and parts <= plan.keys() else None


def news(before, plan):
    """Return whether the lead has to act on the new plan or to know of it."""
    return (
        (plan["build"] == "none") != (before["build"] == "none")
        or plan["review"] == "none" != before["review"]
        or plan["benchmarks"] != before["benchmarks"]
        or bool(real_reserve(plan) - real_reserve(before))
        or bool(set(plan.get("expired", [])) - set(before.get("expired", [])))
    )


def announce(plan):
    """Log every change of the plan. Tell the lead of one that needs the lead."""
    known = {key: value for key, value in plan.items() if key != "week_files"}
    text = json.dumps(known, sort_keys=True)
    before = FUEL.read_text(errors="replace") if FUEL.exists() else ""
    if before == text:
        return
    line = (
        f"fuel: build {plan['build']} at {plan['effort']}, review {plan['review']} "
        f"({plan['why']}); {plan['states']}; benchmarks {plan['benchmarks']}"
    )
    log(line)
    old = saved(before)
    if old is None or news(old, plan):
        tell(line)
    safe_write.replace(FUEL, text)


def entries():
    """Return what is known of each start.

    A file that is missing or half written ends the round: without it old jobs start again.
    """
    return json.loads(STATE.read_text())


def record(number, text):
    """Change the entry of one job in the file as it is now, so that an edit by hand stays."""
    with safe_write.change(STATE) as draft:
        draft.text = json.dumps(json.loads(draft.text) | {number: text}, indent=1)


def shown(name):
    """Return whether T3 lists a thread. A new one gets a few seconds."""
    for pause in (0, 2, 4):
        time.sleep(pause)
        if name in {row["threadId"] for row in listed()}:
            return True
    return False


def tell_uncertain():
    """Tell the lead once about each entry without a thread. Its first word says that it is told."""
    for number, entry in entries().items():
        if thread_of(entry) or str(entry).startswith("uncertain: "):
            continue
        tell(
            f"dispatch: the start of {WORD} {number} is uncertain: {entry}. It is not started "
            f"again. Look for its thread: write the ID into {STATE.name}, or take entry {number} "
            f"out: the job starts when T3 lists no thread of {WORD} {number}"
        )
        record(number, f"uncertain: {entry}")


def known(item):
    """Return whether a job has an entry or a thread in any state.

    A thread without an entry gets its entry back.
    """
    if item["num"] in entries():
        return True
    found = [row for row in listed() if job_of(row["title"], WORD) == item["num"]]
    if found:
        thread = min(found, key=lambda row: row["title"] != item["title"])
        record(item["num"], json.dumps({"threadId": thread["threadId"]}))
        log(f"no start of {item['title']}: T3 lists {thread['threadId']}")
    return bool(found)


def launch(item, command, text):
    """Start one job in T3. It counts only when T3 names its thread and lists it."""
    asked = f"T3 was asked at {datetime.datetime.now():%d %b %H:%M} and confirmed no thread"
    # A finish writer taking this same lock cannot overlap the final check and T3 start.
    with LAUNCH.open("a") as lock:  # direct write: serializes starts with Finish
        fcntl.flock(lock, fcntl.LOCK_EX)
        if (FOLDER / "PAUSE").exists():
            return None
        record(item["num"], asked)
        run = subprocess.run(
            command, cwd=REPO, text=True, capture_output=True, input=text, check=False
        )
    name = "" if run.returncode else thread_of(run.stdout.strip())
    if name and shown(name):
        record(item["num"], run.stdout.strip())
        return run
    said = run.stderr.strip() or run.stdout.strip() or "it said nothing"
    said = " ".join(said[-400:].split())
    hidden = ", but T3 does not list this thread" if name else ""
    record(item["num"], f"exit {run.returncode}: {said}{hidden}")
    tell_uncertain()
    return run


def watch_pulse(told):
    """Tell the lead once when the pulse has not run for 30 minutes. Return whether it is late."""
    late = PULSE.exists() and time.time() - PULSE.stat().st_mtime > 30 * 60
    if late and not told:
        tell("pulse: the pulse check has not run for 30 minutes. Start the watcher again")
    return late


def branch_ready(name, live, queue):
    """Return whether a base is a full commit, or the branch of a job that is completed."""
    owner = next((row["num"] for row in queue if row["branch"] == name), None)
    return live.get(owner) == "completed" or bool(re.fullmatch(r"[0-9a-f]{40}", name))


def coder(item, plan):
    """Keep a pinned account. A hard proof falls back to the builder unless marked only."""
    wanted = item.get("provider") or plan["build"]
    fallback = item.get("proof") and not item.get("only") and plan["build"] != "none"
    if fallback and plan["states"].get(wanted) == "reserve":
        return plan["build"]
    return wanted


def choice(item, provider, plan):
    """Return the model and the effort of a start from the gauge, or nothing when it names none.

    `hard`, `small`, `risky` and `proof` are marks of the item.
    """
    if item.get("risky") or item.get("proof"):
        work = "risky review" if item.get("risky") else "hard proof"
    elif plan["build"] != provider:
        work = "review"
    elif plan["states"][provider] == "burn":
        work = "hard"
    else:
        work = next((mark for mark in ("small", "hard") if item.get(mark)), "coding")
    return plan["models"][provider].get(work)


def start(item, provider, plan):
    """Start one job in its own worktree. A job without a base starts from the work branch."""
    import policy
    import thread

    worker = plan["workers"].get(provider)
    if not worker:
        return waiting(item, f"check the subscription for {provider} or correct the queue")
    found = choice(item, provider, plan)
    if not found:
        return waiting(item, f"the gauge names no model of {provider} for this work")
    model, effort = found
    ref = item["base"] or WORK
    asked = ["git", "rev-parse", "--verify", "--end-of-options", f"{ref}^{{commit}}"]
    done = subprocess.run(asked, cwd=REPO, capture_output=True, text=True, check=False)
    if done.returncode:
        return waiting(item, f"restore base {ref} or correct the queue")
    base = done.stdout.strip()
    try:
        text = (FOLDER / item["file"]).read_text()
        if not text.strip():
            return waiting(item, f"fill the empty brief {item['file']}")
        brief = complete(text, item["num"])
    except (OSError, UnicodeError) as error:
        return waiting(item, f"restore the brief or rules ({error})")
    command = [
        *("t3", "thread", "start", ".", "-", "--title", item["title"]),
        *("--provider", worker, "--model", model, "--option", effort),
        *("--worktree", base, "--branch", item["branch"], "--json"),
    ]
    try:
        # The JSON names who is held and gives no sentences.
        tell_why = f"`python3 -B {policy.HERE / 'fuel.py'} --folder {REPO}` tells which"
        why = "another project goes first, or its usage reading is too old"
        held = {
            lead: f"{lead} is on hold for this project: {why}. {tell_why}"
            for lead in plan.get("waiting", [])
        }
        refused = thread.refusal(command[3:], plan | {"waiting": held}, policy.machine())
    except factory_settings.Refused as error:
        refused = str(error).removeprefix("REFUSED: ")
    if refused:
        return waiting(item, refused)
    run = launch(item, command, brief)
    if run is None:
        return False
    log(f"start {item['title']} on {provider} from {base[:9]}: exit {run.returncode}")
    return True


def waiting(item, reason):
    """A missing input holds one job. The log keeps its notice across restarts."""
    text = f"dispatch: {WORD} {item['num']} did not start and will retry: {reason}"
    if f"- NEEDS LEAD {text}" not in GOAL.read_text(errors="replace").splitlines():
        tell(text)
    return False


def one_round():
    """Start every job that is ready. The fuel decides how many run, no number does.

    A job without a proper number ends the round before any start.
    """
    queue = numbered(json.loads((FOLDER / "queue.json").read_text()))
    tell_uncertain()
    done = entries()
    seen, running = threads(done)
    free = shutil.disk_usage(REPO).free / 2**30
    heavy = {row["num"] for row in queue if row["cargo"]}
    try:
        plan = fuel()
    except subprocess.CalledProcessError as error:
        if not error.stderr.startswith("REFUSED: "):
            raise
        for item in queue:
            if item["num"] not in done and not held(item):
                waiting(item, error.stderr.strip().removeprefix("REFUSED: "))
        return
    announce(plan)
    for item in queue:
        if item["num"] in done or held(item):
            continue
        provider = coder(item, plan)
        if provider == "none" or (FOLDER / "PAUSE").exists():
            continue
        if item["cargo"] and (running & heavy or free < FREE_GIB):
            continue
        if item["base"] and not branch_ready(item["base"], seen, queue) or known(item):
            continue
        if start(item, provider, plan):
            running.add(item["num"])


def show_paths():
    names = "queue.json", "dispatched.json", "PAUSE", "briefs/NUMBER.md", "briefs/rules.md"
    kept = [STATE, LOG, FUEL, GOAL]
    writes = [
        *kept,
        *map(safe_write.beside, kept),
        LOCK,
        LAUNCH,
        FOLDER / PROJECT_ID,
        FOLDER / "dispatch-round",
        rounds.FOLDER,
    ]
    gauge = (word for word in GAUGE if word.startswith("/"))
    reads = [
        REPO,
        GOAL,
        PULSE,
        *gauge,
        FUEL,
        FOLDER / PROJECT_ID,
        *(FOLDER / name for name in names),
    ]
    factory_settings.show(reads, writes)


def may_start():
    """Load what `start` needs. Without it every job would fail, one after the other."""
    import policy  # noqa: F401 - only whether it loads
    import thread  # noqa: F401 - only whether it loads


def main():
    if factory_settings.wants_paths():
        show_paths()
        return
    may_start()
    rounds.begin(LOCK)
    log("dispatcher started")
    late = False
    while True:
        try:
            late = watch_pulse(late)
            one_round()
            (FOLDER / "dispatch-round").touch()
        except Exception as error:  # noqa: BLE001 - one bad round must not end the dispatcher
            log(f"error {type(error).__name__}: {str(error)[:300]}")
        rounds.rest(60)


if __name__ == "__main__":
    main()
