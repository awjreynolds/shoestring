"""Say for each lane of the factory whether it works, stands still although work waits, or is empty.

usage: python3 pulse.py [--changes] [--settings FILE] | --check FILE
Without --changes: the table for a person. With --changes: only what the lead must know since the
last call, and nothing when all is well. A caller may ask at any time: within `every_minutes`
of the last pulse it does nothing. FILE defaults to the variable FACTORY_SETTINGS.
With --check: judge a new settings file before it replaces the live one, and write nothing.
The program reads. It starts, stops and repairs nothing.
"""

import argparse
import datetime
import json
import os
import re
import shlex
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import NamedTuple

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT / "loop"), str(ROOT)]
import grants
import job_rows
import state_owner

import factory_settings
import safe_write

WORKS, QUIET, EMPTY, UNKNOWN = "WORKS", "QUIET", "EMPTY", "UNKNOWN"
NOT_STARTED = {"queued", "starting", "pending", "preparing"}
LIVE = NOT_STARTED | {"running", "waiting"}
BAD = {"FAILURE", "ERROR", "CANCELLED", "TIMED_OUT", "ACTION_REQUIRED", "STARTUP_FAILURE", "STALE"}
GOOD = {"SUCCESS", "SKIPPED", "NEUTRAL"}
QUEUED = {"queued", "waiting", "requested", "pending"}
READ_SECONDS, GIT_SECONDS = 12, 1.5
SLACK = 10
# The most rows of one list, the most runs of one workflow on main, the most checks that gh gives.
LIMIT, MAIN_LIMIT, CHECKS_LIMIT = 300, 100, 100
REFUSED_MINUTES, SEEN_DAYS, RUN_DAYS = 60, 30, 3
# A program may touch its mark while the pulse reads. A later mark than this is no proof.
FUTURE_SECONDS = 60
PULL_FIELDS = "number,headRefName,headRefOid,baseRefName,isDraft,mergeStateStatus,createdAt,"
PULL_FIELDS += "updatedAt,statusCheckRollup,isCrossRepository"
RUN_FIELDS = "databaseId,name,event,displayTitle,status,conclusion,createdAt,updatedAt"
RUNS = "[.[]|{id:.databaseId,name,event,display_title:.displayTitle,status,conclusion,"
RUNS += "created_at:.createdAt,updated_at:.updatedAt}]"
ISSUES = "[.[]|{number,created_at:.createdAt}]"


class Unreadable(Exception):
    """A source gave no usable answer. The text says why."""


class Facts(NamedTuple):
    """What a lane shows. `faults` says what stands still, by a key that stays the same.

    `unknown` says in the same way what could not be judged. It hides no fault.
    """

    last: float | None = None
    running: int = 0
    waiting: int = 0
    faults: dict[str, str] = {}  # noqa: RUF012 - never changed
    empty: str = ""
    unknown: dict[str, str] = {}  # noqa: RUF012 - never changed


def plain(lane, facts, unread=""):
    """Return a lane as plain data. The table, the news and the state file all come from it."""
    told = facts.faults | facts.unknown
    if unread:
        answer, text = UNKNOWN, unread
    elif told:
        answer = QUIET if facts.faults else UNKNOWN
        text = "; ".join(dict.fromkeys(told.values()))
    elif facts.running or facts.waiting:
        answer, text = WORKS, ""
    else:
        answer, text = EMPTY, facts.empty
    return {
        "name": lane["name"],
        "answer": answer,
        "text": text,
        "last": facts.last,
        "running": facts.running,
        "waiting": facts.waiting,
        "limit_minutes": lane["quiet_minutes"],
        "faults": told,
    }


def run(command, seconds=READ_SECONDS):
    """Return the output of a command, or raise Unreadable with the reason."""
    name = " ".join(command[:2])
    try:
        done = subprocess.run(command, capture_output=True, text=True, timeout=seconds, check=False)
    except subprocess.TimeoutExpired:
        raise Unreadable(f"{name} gave no answer in {seconds} s") from None
    if done.returncode:
        why = (done.stderr.strip().splitlines() or [f"exit {done.returncode}"])[-1][:120]
        refused = "HTTP 401" in why or "gh auth login" in done.stderr
        raise Unreadable(
            "GitHub refuses the login: run gh auth login" if refused else f"{name} failed: {why}"
        )
    return done.stdout


def stamp(text):
    return datetime.datetime.fromisoformat(text).timestamp()


def age(seconds):
    return f"{seconds / 60:.0f} min" if seconds < 2 * 3600 else f"{seconds / 3600:.1f} h"


def load(path):
    """Return a table that this program wrote. Without it the program only says things again."""
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return {}


def save(path, table):
    path.parent.mkdir(parents=True, exist_ok=True)
    safe_write.replace(path, json.dumps(table, indent=1))


def side_by_side(jobs):
    """Run all jobs at once. Return for each its value, or an Unreadable when it failed or hangs."""
    found = {name: Unreadable(f"{name}: no answer in {READ_SECONDS} s") for name in jobs}

    def work(name, job):
        try:
            found[name] = job()
        except Unreadable as error:
            found[name] = error
        except Exception as error:  # noqa: BLE001 - every failure becomes the reason of its lane
            found[name] = Unreadable(f"{name}: {type(error).__name__}: {error}"[:200])

    threads = [threading.Thread(target=work, args=pair, daemon=True) for pair in jobs.items()]
    for thread in threads:
        thread.start()
    end = time.monotonic() + READ_SECONDS + 0.5
    for thread in threads:
        thread.join(max(0, end - time.monotonic()))
    return dict(found)


def dot_files(dot):
    """Return the order for Dot and the time of its newest file."""
    files = [path for folder in dot["folders"] for path in Path(folder).iterdir()]
    times = [path.stat().st_mtime for path in files if re.search(dot["files"], path.name)]
    return Path(dot["order"]).read_text(), max(times, default=None)


def read(settings, now):
    """Read every source side by side and return a function that gives one of them or raises.

    A project without the table `dot` or `machines` has no such lane, and nothing is read for it.
    """
    work, repo = settings["threads"], settings["repository"]
    dot, rules = settings.get("dot"), settings.get("machines")
    issues = f"gh issue list -R {repo} -L {LIMIT} --json number,createdAt --jq".split()
    runs = ["gh", "run", "list", "-R", repo, "--json", RUN_FIELDS, "--jq", RUNS, "-w"]
    young = f">={datetime.datetime.fromtimestamp(now - RUN_DAYS * 86400, datetime.UTC):%Y-%m-%d}"
    ended = f"-b main -s completed -L {MAIN_LIMIT}".split()
    commands = {
        "pulls": f"gh pr list -R {repo} -L {LIMIT} --json {PULL_FIELDS}".split(),
        "fuel": work["gauge"],
    }
    if dot:
        labels = [word for label in dot["labels"] for word in ("--label", label)]
        commands["tickets"] = [*issues, ISSUES, *labels]
    if rules:
        commands |= {f"main {name}": [*runs, name, *ended] for name in rules["main_workflows"]}
        long_runs = [*runs, rules["workflow"], "-L", str(LIMIT), "--created", young]
        commands["long runs"] = long_runs
    queue, started = Path(work["queue"]), Path(work["started"])
    approved = Path(rules["approved"]) if rules else queue.with_name("approved.json")
    jobs: dict[str, Callable[[], object]] = {
        name: lambda c=command: json.loads(run(c)) for name, command in commands.items()
    }
    if dot:
        jobs["dot files"] = lambda: dot_files(dot)
    jobs["threads"] = lambda: job_rows.project_threads(
        settings, lambda *args: json.loads(run(["t3", "thread", *args, "--json"]))
    )
    jobs["queue"] = lambda: (
        job_rows.numbered(json.loads(queue.read_text())),
        json.loads(started.read_text()),
    )
    jobs["approved"] = lambda: json.loads(approved.read_text())
    found = side_by_side(jobs)

    def need(name):
        if isinstance(found[name], Unreadable):
            raise found[name]
        return found[name]

    return need


def crew(settings, need):
    """Return each worker thread with its number and whether it is alive or will wake by itself."""
    found = []
    for row in need("threads"):
        if title := re.search(settings["threads"]["title"], row["title"]):
            wakes = row["status"] == "completed" and bool(row["pendingBackgroundTasks"])
            found.append((title[1], row, row["status"] in LIVE or wakes))
    return found


def queued_for(fuel, build, need, now):
    """Return each item of the queue that this lane can start and when the pulse first saw it."""
    found, (queue, started) = {}, need("queue")
    for item in queue:
        held = item["num"] in started or job_rows.held(item)
        if not held and (item.get("provider") or build) == fuel:
            found[item["num"]] = need("seen").setdefault(f"queued {item['num']}", now)
    return found


def workers(settings, need, now, lane):
    limit = lane["quiet_minutes"] * 60
    rows = [r for r in crew(settings, need) if r[1]["providerInstanceId"] in lane["instances"]]
    faults, unknown = {}, {}
    completed = (stamp(row["updatedAt"]) for _, row, live in rows if not live)
    last = max((when for when in completed if when <= now + FUTURE_SECONDS), default=None)
    running = [(number, row) for number, row, live in rows if live]
    for number, row in running:
        still = now - stamp(row["updatedAt"])
        if still < -FUTURE_SECONDS:
            unknown[f"time {number}"] = f"{number} updated in the future: check the clock"
        if row["waitingForInput"]:
            faults[f"asks {number}"] = f"{number} waits for an answer: give it"
        elif still > limit:
            faults[f"thread {number}"] = f"{number} made no step for {age(still)}: read its thread"
    fuel, build = "unknown", None
    try:
        plan = need("fuel")
        fuel, build = plan["states"][lane["fuel"]], plan["build"]
        if fuel == "unknown":
            unknown["fuel"] = plan.get("unread", {}).get(lane["fuel"]) or "fuel unknown"
    except (Unreadable, KeyError, TypeError, AttributeError) as error:
        unknown["fuel"] = f"fuel: {error}"
    try:
        waiting = queued_for(lane["fuel"], build, need, now)
    except (Unreadable, KeyError, TypeError, AttributeError) as error:
        unknown["queue"] = f"queue: {error}"
        waiting = {}
    if fuel == "reserve":
        said = "fuel at the reserve: wait for the reset"
        if lane["fuel"] in plan.get("waiting", []):
            gauge = [str(ROOT / "delegation/fuel.py"), "--folder", settings["checkout"]]
            said = (
                "fuel on hold: another project goes first, or the usage reading is too old. "
                f"`python3 -B {shlex.join(gauge)}` tells which"
            )
        return Facts(last, len(running), 0, faults, said, unknown)
    late = [number for number, since in waiting.items() if now - max(since, last or 0) > limit]
    if late and not running:
        faults["queue"] = f"not started: {', '.join(late)}: read the log of the dispatcher"
    task = "only critical work" if fuel == "save" else "the next piece"
    empty = f"no thread runs, fuel {fuel}: give it {task}"
    return Facts(last, len(running), len(waiting), faults, empty if not unknown else "", unknown)


def cut(rows, name):
    """Return the fault of a list that reached the limit of one read, or nothing."""
    text = f"only the newest {LIMIT} {name} were read: the pulse sees no more"
    return {f"cut {name}": text} if len(rows) >= LIMIT else {}


def dot(settings, need, now, lane):
    rules, (order, last) = settings["dot"], need("dot files")
    tickets = {str(row["number"]): stamp(row["created_at"]) for row in need("tickets")}
    named = set(re.findall(rules["named"], order))
    hidden = sorted(tickets.keys() - named, key=int)
    known = [when for number, when in tickets.items() if number in named]
    text = f"{len(hidden)} tickets not named in {Path(rules['order']).name}: {', '.join(hidden)}"
    faults = {f"hidden {number}": text for number in hidden}
    still = now - max(last or 0, min(known, default=now))
    if still > lane["quiet_minutes"] * 60:
        waits = f"{len(known)} named tickets wait, no file for {age(still)}"
        faults["no file"] = f"{waits}: start a session of Dot"
    unknown = cut(need("tickets"), "tickets")
    empty = "no ticket is open: write the next one"
    return Facts(last, 0, len(tickets), faults, empty, unknown)


def condition(pull, seen, now):
    """Return what a pull request is (red, conflict, unknown, checks or ready) and since when.

    GitHub does not say when a conflict began or how long the list of checks is missing. For both
    the time when the pulse first saw it counts.
    """
    checks, rows = pull["statusCheckRollup"] or [], {}
    for row in sorted(checks, key=lambda row: row["startedAt"]):
        rows[row.get("workflowName"), row.get("name") or row.get("context")] = row
    red, going, ended = [], [], [stamp(pull["createdAt"])]
    for row in rows.values():
        end = row.get("conclusion") or row.get("state")
        if end in BAD:
            red.append(stamp(row.get("completedAt") or row["startedAt"]))
        elif end in GOOD:
            ended.append(stamp(row.get("completedAt") or row["startedAt"]))
        else:
            going.append(stamp(row["startedAt"]))
    if red:
        return "red", min(red)
    if pull["mergeStateStatus"] == "DIRTY":
        return "conflict", seen.setdefault(f"conflict {pull['headRefOid']}", now)
    if not 0 < len(checks) < CHECKS_LIMIT:
        return "unknown", seen.setdefault(f"unknown {pull['headRefOid']}", now)
    return ("checks", max(min(going), ended[0])) if going else ("ready", max(ended))


def git(settings, *words):
    return run(["git", "-C", settings["checkout"], *words], GIT_SECONDS)


class Tested(NamedTuple):
    """A long run that is green or not at its end: what it tests and whether it left the queue."""

    suite: str
    commit: str
    started: bool
    when: float


def tested(rules, runs):
    found = []
    for row in runs:
        title = re.fullmatch(rules["title"], row["display_title"])
        if title and (row["status"] != "completed" or row["conclusion"] == "success"):
            started = row["status"] not in QUEUED
            found.append(Tested(title[1], title[2], started, stamp(row["created_at"])))
    return found


def touched(settings, rule, *ends):
    """Return whether a path that needs the suites of a rule differs between two commits."""
    words = ["-c", "core.quotePath=false", "diff", "--name-only", "--no-renames"]
    names = git(settings, *words, *ends).splitlines()
    return any(re.fullmatch(rule["changed"], name) for name in names)


def about(settings, rule, commit, tests):
    """Return the tests that say something about a commit, by the rule of the merge program.

    They tested the commit itself, or one before it when no path that needs them changed since.
    """
    old = {row.commit for row in tests if row.suite in rule["suites"]} - {commit}
    if old:
        old &= set(git(settings, "rev-list", commit).split())
    same = {commit} | {one for one in old if not touched(settings, rule, one, commit)}
    return [row for row in tests if row.commit in same]


def have(settings, commit):
    """Fetch a commit that was pushed since the last fetch. No branch and no FETCH_HEAD changes."""
    try:
        git(settings, "cat-file", "-e", f"{commit}^{{commit}}")
    except Unreadable:
        words = ["fetch", "-q", "--no-tags", "--no-write-fetch-head", "origin", commit]
        run(["git", "-C", settings["checkout"], *words])


def untested(settings, pull, tests):
    """Return the long suites that a commit needs and that did not start, and those in the queue."""
    missing, queued, commit = [], set(), pull["headRefOid"]
    for rule in settings["machines"]["needs"]:
        if rule["base"] != pull["baseRefName"]:
            continue
        own = {row.suite for row in tests if row.commit == commit and row.started}
        if own.issuperset(rule["suites"]):
            continue
        have(settings, commit)
        if not touched(settings, rule, f"origin/{rule['base']}...{commit}"):
            continue
        rows = about(settings, rule, commit, tests)
        started = {row.suite for row in rows if row.started}
        missing += [suite for suite in rule["suites"] if suite not in started]
        queued |= {row.suite for row in rows if not row.started}
    return missing, queued


def main_faults(rules, need, now):
    """Return each scheduled or required workflow whose last run on main is red or too old.

    Return also each one that cannot be judged.
    """
    faults, unknown = {}, {}
    for name, days in rules["main_workflows"].items():
        key = f"main {name}"
        try:
            runs = need(key)
        except Unreadable as error:
            unknown[key] = f"{name}: {error}"
            continue
        own = [row for row in runs if row["event"] != "pull_request"]
        newest = max(own, key=lambda row: row["created_at"], default=None)
        old = now - stamp(newest["created_at"]) if newest else 0
        if newest is None and len(runs) >= MAIN_LIMIT:
            unknown[key] = f"{name}: the newest {MAIN_LIMIT} runs are all of pull requests"
        elif newest is None:
            faults[key] = f"{name} has no run on main: start it"
        elif newest["conclusion"] != "success":
            faults[key] = f"{name} is red on main since {age(old)}: repair it"
        elif days and old > days * 86400:
            faults[key] = f"{name} did not run on main for {age(old)}: start it"
    return faults, unknown


def late_runs(runs, now, start, end):
    """Return each run that waits in the queue or is open for longer than its limit."""
    faults = {}
    for row in runs:
        still, name = now - stamp(row["created_at"]), f"run {row['id']}"
        if row["status"] in QUEUED and still > start:
            faults[name] = f"{name} waits in the queue for {age(still)}: free a machine"
        elif row["status"] not in QUEUED | {"completed"} and still > end:
            faults[name] = f"{name} is open for {age(still)}: read its log"
    return faults


def agreed(settings, approved, pull):
    """Whether the merge program would act on a pull request now. Another base or head has no approval.

    A merge program from before the base was noted writes the commit alone.
    """
    base, commit = pull["baseRefName"], pull["headRefOid"]
    whole = {"repository": settings["repository"], "base": base, "commit": commit}
    return approved.get(str(pull["number"])) in (whole, commit)


def train(pull):
    """Whether the merge program opened this pull request to merge several approved ones at once."""
    return pull["headRefName"].startswith("train/") and not pull.get("isCrossRepository")


def machines(settings, need, now, lane):
    """A commit waits for its long check since the pulse first saw it, whatever ends in between.

    While a train is open, its one run stands for its members, and later ones wait for the next.
    """
    rules, runs, approved = settings["machines"], need("long runs"), need("approved")
    faults, unknown = main_faults(rules, need, now)
    unknown |= cut(runs, "long runs")
    tests = tested(rules, runs)
    limit, waiting = lane["quiet_minutes"] * 60, 0
    faults |= late_runs(runs, now, limit, rules["run_minutes"] * 60)
    ended = [stamp(row["updated_at"]) for row in runs if row["status"] == "completed"]
    oldest = min((stamp(row["created_at"]) for row in runs), default=now)
    ridden = {pull["baseRefName"] for pull in need("pulls") if train(pull)}
    for pull in need("pulls"):
        if pull["baseRefName"] in ridden:
            continue
        (what, since), number = condition(pull, need("seen"), now), pull["number"]
        commit = pull["headRefOid"]
        finished = what == "ready" or agreed(settings, approved, pull)
        if pull["isDraft"] or not finished:
            continue
        suites, queued = untested(settings, pull, tests)
        if not suites:
            continue
        waiting += 1
        first = min(since, need("seen").setdefault(f"untested {commit}", now))
        unproved = not queued and len(runs) >= LIMIT and oldest > stamp(pull["createdAt"])
        if now - first > limit and not unproved:
            step = "its run waits, free a machine" if queued.issuperset(suites) else "start it"
            text = f"#{number} at {commit[:9]} has no green {', '.join(suites)}: {step}"
            faults[f"untested {commit}"] = text
    empty = "no long run and no commit waits: start a long check if one is due"
    running = len(runs) - len(ended)
    return Facts(max(ended, default=None), running, waiting, faults, empty, unknown)


STEPS = {
    "red": "repair it",
    "conflict": "join its base",
    "checks": "start its checks again",
    "ready": "review and approve it",
    "approved": "read the log of the merge program",
}
PREPARED = 'review it, then ask by the inbox, see "Merges" in rules.md: grants.md allows no merge'


def step_of(settings, what):
    """Return the next step of a pull request. No approval is named while the user allows none."""
    lead = settings.get("lead", {}).get("folder")
    if what == "ready" and lead and not grants.advises(lead):
        return PREPARED
    return STEPS[what]


def progress(settings, need, pull, now):
    """Return when a worker or a long run last did something for a pull request.

    A new commit starts its checks again, so `condition` sees it. Here count a worker that runs, the
    start of another one, its report beside the queue, and the start of a long run. A worker in the
    queue has not started, and one that waits for an answer does nothing.
    """
    number, folder = f"#{pull['number']}", Path(settings["threads"]["queue"]).parent
    author = re.search(settings["merge"]["branch"], pull["headRefName"])
    names = {author[1]} if author else set()
    rules = settings.get("machines")
    tests = tested(rules, need("long runs")) if rules else []
    times = [row.when for row in tests if row.commit == pull["headRefOid"] and row.started]
    for worker, row, _ in crew(settings, need):
        if worker in names or number in re.findall(r"#\d+", row["title"]):
            names.add(worker)
            if row["status"] not in NOT_STARTED and not row["waitingForInput"]:
                when = row["updatedAt"] if row["status"] == "running" else row["createdAt"]
                times.append(stamp(when))
    reports = [folder / f"{name}-report.md" for name in names]
    times += [path.stat().st_mtime for path in reports if path.exists()]
    return max((when for when in times if when <= now + FUTURE_SECONDS), default=0)


def merge_line(settings, need, now, lane):
    """A pull request moves while its last progress is within the limit. A train has its own alarm."""
    rules, approved, limit = settings["merge"], need("approved"), lane["quiet_minutes"] * 60
    pulls = [pull for pull in need("pulls") if not pull["isDraft"] and not train(pull)]
    faults, unknown, moving = {}, cut(need("pulls"), "pull requests"), 0
    for pull in pulls:
        (what, since), number = condition(pull, need("seen"), now), pull["number"]
        if what == "ready" and agreed(settings, approved, pull):
            what = "approved"
        if what == "unknown" and since == now:
            continue  # GitHub lists the checks of a new commit some seconds after the push.
        if what == "unknown":
            unknown[f"pull {number}"] = f"#{number} has no full list of its checks: open its page"
        elif now - progress(settings, need, pull, now) < limit:
            moving += 1
        elif now - since > limit:
            faults[f"pull {number} {what}"] = (
                f"#{number} {what} for {age(now - since)}: {step_of(settings, what)}"
            )
    last = float(git(settings, "log", "-1", "--format=%ct", f"origin/{rules['base']}"))
    empty = "no pull request is open: hand over the next finished branch"
    return Facts(last, moving, len(pulls) - moving, faults, empty, unknown)


def programs(settings, need, now, lane):
    """Judge each program by the mark of its last round. Without `mark` it is the pulse's caller."""
    faults, unknown, times = {}, {}, []
    for program in settings["programs"]:
        name, mark = program["name"], Path(program.get("mark", ""))
        if "mark" in program:
            try:
                last = mark.stat().st_mtime
            except FileNotFoundError:
                last = None
        else:
            last = need("caller")
        if last is None:
            faults[name] = f"{name} left no mark of a round: start it again"
            continue
        if last > now + FUTURE_SECONDS:
            unknown[name] = f"{name} has a mark in the future: look whether it runs"
            continue
        times.append(last)
        if now - last > program["minutes"] * 60:
            faults[name] = f"{name} did its last round {age(now - last)} ago: start it again"
    running = len(settings["programs"]) - len(faults) - len(unknown)
    empty = "no program is named: name them"
    return Facts(min(times, default=None), running, 0, faults, empty, unknown)


KINDS = {
    "workers": workers,
    "dot": dot,
    "machines": machines,
    "merge": merge_line,
    "programs": programs,
}


def look(settings, now, caller, seen):
    """Return every lane as plain data.

    `caller` is when the program that calls the pulse did so last. `seen` says when the pulse first
    saw a thing that has no time of its own. The lanes add to it.
    """
    source, own = read(settings, now), {"caller": caller, "seen": seen}

    def need(name):
        return own[name] if name in own else source(name)

    lanes = []
    for lane in settings["lanes"]:
        facts, why = Facts(), ""
        try:
            facts = KINDS[lane["kind"]](settings, need, now, lane)
        except Unreadable as error:
            why = str(error)
        except Exception as error:  # noqa: BLE001 - an answer of an unknown form is unreadable too
            why = f"{type(error).__name__}: {error}"[:200]
        lanes.append(plain(lane, facts, why))
    return lanes


def news(lane, old, now, repeat):
    """Return whether the lead must hear of a lane now, and what to remember of it."""
    answer = lane["answer"]
    kept = old if answer == UNKNOWN else {answer: old[answer]} if answer in old else {}
    if answer == WORKS:
        return False, {}
    keys = [lane["text"]] if answer == EMPTY else list(lane["faults"]) or ["unreadable"]
    before = kept.get(answer)
    tell = (
        before is None
        or bool(set(keys) - set(before["keys"]))
        or (answer != EMPTY and now - before["said"] >= repeat * 60 - SLACK)
    )
    return tell, kept | {answer: {"keys": keys, "said": now if tell else before["said"]}}


def clock(when):
    return time.strftime("%d %b %H:%M", time.gmtime(when)) if when else "-"


def table(lanes, last, now):
    form = "{:<16} {:<8} {:<13} {:>3} {:>4} {:>6}  {}".format
    lines = [f"Last pulse: {clock(last)} UTC, {age(now - last)} ago" if last else "No pulse yet"]
    lines.append(form("LANE", "ANSWER", "LAST RESULT", "RUN", "WAIT", "LIMIT", "WHAT TO DO"))
    for lane in lanes:
        counts = clock(lane["last"]), lane["running"], lane["waiting"], f"{lane['limit_minutes']}m"
        lines.append(form(lane["name"], lane["answer"], *counts, lane["text"]).rstrip())
    return "\n".join(lines)


def remembered(path, now):
    """Return what the last pulse saved, without each time in the future: a clock was corrected."""
    old = load(path)
    told = {
        name: {answer: row for answer, row in rows.items() if row["said"] <= now}
        for name, rows in old.get("told", {}).items()
    }
    first = now - SEEN_DAYS * 86400
    seen = {key: when for key, when in old.get("seen", {}).items() if first < when <= now}
    return {"at": old["at"] if old.get("at", now + 1) <= now else None, "told": told, "seen": seen}


def pulse(settings, now, changes):
    """Return what to print, and the table to save after it is printed, or None."""
    old = remembered(Path(settings["state"]) / "pulse.json", now)
    if changes and now - (old["at"] or 0) < settings["every_minutes"] * 60 - SLACK:
        return "", None
    lanes = look(settings, now, now if changes else old["at"], old["seen"])
    if not changes:
        return table(lanes, old["at"], now), None
    told, lines = {}, []
    for lane in lanes:
        name, before = lane["name"], old["told"].get(lane["name"], {})
        tell, told[name] = news(lane, before, now, settings["repeat_minutes"])
        if tell:
            lines.append(f"{lane['answer']} {name}: {lane['text']}")
    return "\n".join(lines), {"at": now, "lanes": lanes, "told": told, "seen": old["seen"]}


def refuse(path, text, now):
    """Print the line for the lead about a pulse that cannot run: at once, then each hour.

    What was said lies beside the settings, because refused settings name no folder for the state.
    It is written after the line is out, so a line that was lost comes again.
    """
    old = load(path)
    wait = REFUSED_MINUTES * 60 - SLACK
    if old.get("text") == text and 0 <= now - old["said"] < wait:
        return
    print(text, flush=True)
    try:
        save(path, {"text": text, "said": now})
    except OSError as error:
        print(f"{path} cannot be written, so this comes at each call: {error}", file=sys.stderr)


def tell(settings, changes):
    if why := state_owner.stranger(settings):
        raise factory_settings.Refused(f"REFUSED: {why}. Correct the settings of the pulse")
    state = Path(settings["state"])
    if changes:
        state.mkdir(parents=True, exist_ok=True)
        if not os.access(state, os.W_OK):
            raise PermissionError(f"cannot write in the folder state = {state}")
    text, after = pulse(settings, time.time(), changes)
    if text:
        print(text, flush=True)
    if after:
        save(state / "pulse.json", after)


def changes(path):
    """Tell the lead what is new. Every failure becomes one line on stdout: a caller reads no other.

    A caller that gets a bad exit code can lose the line, so the exit code is 0.
    """
    told = Path(f"{path}.refused")
    try:
        tell(factory_settings.read(path, factory_settings.PULSE), changes=True)
        if told.is_file():
            told.unlink()
    except factory_settings.Refused as error:
        refuse(told, str(error), time.time())
    except Exception as error:  # noqa: BLE001 - see above
        text = " ".join(str(error).split())
        refuse(told, f"BROKEN: the pulse stopped: {type(error).__name__}: {text}", time.time())


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--changes", action="store_true", help="only what is new for the lead")
    parser.add_argument("--settings", default=os.environ.get("FACTORY_SETTINGS"))
    parser.add_argument("--check", metavar="FILE", help="judge a new settings file, write nothing")
    words = parser.parse_args()
    if words.check:
        factory_settings.read(
            words.check, factory_settings.PULSE | {"door?": factory_settings.DOOR["door"]}
        )
        print(f"{words.check} can replace the live settings of the pulse")
        return
    if not words.settings:
        parser.error("name the settings file with --settings or FACTORY_SETTINGS")
    if words.changes:
        changes(words.settings)
    else:
        tell(factory_settings.read(words.settings, factory_settings.PULSE), changes=False)


if __name__ == "__main__":
    sys.exit(main())
