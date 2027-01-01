"""Ask for a long check on GitHub's free machines, run it there, and bring the result back.

usage: hosted.py --settings FILE ask COMMIT SUITE FOR [--critical] [--read PATCHSHA256]
       hosted.py --settings FILE run
       hosted.py --settings FILE status
             says who uses the machines, what waits, and how long ordinary checks waited today
       hosted.py --settings FILE --paths
             prints each path that it would read or write, and does nothing
FOR is `lead`, `WORD-NUMBER` or `ticket-NUMBER`. WORD is the word before a number in the titles of
the threads, in small letters. --critical goes before everything else of this project that waits.
--read is needed when the commit is only on a branch of Dot: it says that you read that exact patch.
Starts nothing but the workflow of the settings, for a commit on a branch of their repository.
A missing, skipped, cancelled or repeated part is a failure. How to ask: README.md in this folder.
Each start has a number of its own, the request, and its run is found by nothing else. A start
without an answer is never made again: it stays open until GitHub shows its run.
All listed projects of the same owner on GitHub share the machines: runners.py. A private
repository would cost money, so nothing starts there.
"""

import argparse
import contextlib
import fcntl
import hashlib
import json
import math
import os
import re
import sys
import tempfile
import traceback
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import red_runs
import rounds
import runners
from runners import (
    JOB_MINUTES,
    TOLD_AFTER,
    WAIT_MINUTES,
    Absent,
    Lost,
    Refused,
    ask_json,
    gh,
    minutes_since,
    moment,
    now,
)

import factory_settings
import safe_write
from factory_settings import OTHERS, PLACE
from safe_write import append

# Without [dot] the project has no Dot, and without [hosted] no long checks.
FORM = {
    "paths": {"folder": PLACE, "goal": PLACE, "dot_inbox?": PLACE, OTHERS: str},
    "threads": {"word": str, OTHERS: str},
    "dot?": {"order": PLACE, OTHERS: str},
}
FILE = factory_settings.chosen()
SETTINGS = factory_settings.read(FILE, runners.FORM | FORM)
FOLDER = Path(SETTINGS["paths"]["folder"])
GOAL = Path(SETTINGS["paths"]["goal"])
DRIVE = Path(SETTINGS["dot"]["order"]).parent if "dot" in SETTINGS else None
DOT_INBOX = Path(SETTINGS["paths"].get("dot_inbox", ""))
REPO = SETTINGS["repository"]
WORK, RELEASE = SETTINGS["train"]["work"], SETTINGS["train"].get("release")
ME = runners.project("", FILE) if {"hosted", "machines"} <= SETTINGS.keys() else None
HOSTED = SETTINGS.get("hosted", {})
NAME, SUITES = HOSTED.get("name"), HOSTED.get("suites", {})
RUNS_AT_ONCE = ME.runs_at_once if ME else 0
LONGEST = JOB_MINUTES + 15
FETCHES = 10
FULL = re.compile(r"[0-9a-f]{40}")
DIGEST = re.compile(r"[0-9a-f]{64}")
WORD = SETTINGS["threads"]["word"].lower()
for wrong, why in (
    ("hosted" in SETTINGS and not ME, "[hosted] needs the workflow under [machines]"),
    (DRIVE and "dot_inbox" not in SETTINGS["paths"], "[dot] needs paths.dot_inbox"),
    (WORD in ("lead", "ticket"), "threads.word must be another word than lead and ticket"),
):
    if wrong:
        raise factory_settings.Refused(f"REFUSED: the settings {FILE} are refused: {why}")
ASKER = re.compile(rf"lead|(?:{re.escape(WORD)}{'|ticket' if DRIVE else ''})-[1-9][0-9]{{0,5}}")
REQUEST = re.compile(r"run-([1-9][0-9]{0,5})\.json")
RUN_FIELDS = "attempt,conclusion,createdAt,displayTitle,event,headBranch,jobs,status,url"
PART_FIELDS = {"commit", "suite", "part", "parts", "commands", "minutes", "peakMemoryMiB"}
COMMAND_FIELDS = {"command", "exitCode", "minutes"}


def load(name, empty):
    path = FOLDER / name
    return json.loads(path.read_text()) if path.exists() else empty


def save(name, table):
    safe_write.replace(FOLDER / name, json.dumps(table, indent=1))


@contextlib.contextmanager
def state():
    """The list, held by one process at a time and written back when the block ends well."""
    with (FOLDER / "hosted-queue.lock").open(
        "a"
    ) as lock:  # direct write: locks the whole queue operation
        fcntl.flock(lock, fcntl.LOCK_EX)
        table = load("hosted-queue.json", {"asked": [], "letters": [], "requests": {}})
        yield table
        save("hosted-queue.json", table)


def find(table, key):
    return next((row for row in table["asked"] if [row["commit"], row["suite"]] == key), None)


def change(entry, **values):
    with state() as table:
        find(table, [entry["commit"], entry["suite"]]).update(values)
    entry.update(values)


def summary(record):
    good = sum(p["passed"] for p in record["parts"])
    parts = good if record["passed"] else SUITES.get(record["suite"], "?")
    done = f"{good} of {parts} parts passed"
    facts = [
        done,
        f"{record['minutes']} machine minutes",
        f"{record['wallMinutes']} min by the clock",
    ]
    if record["peakMemoryMiB"]:
        facts.append(f"peak {record['peakMemoryMiB']} MiB")
    reasons = "; ".join(record["reasons"][:4])
    verdict = "PASSED" if record["passed"] else f"FAILED ({reasons})"
    link = record["url"] or "no run"
    first = f"{verdict} {record['suite']} on {record['commit']}: {', '.join(facts)}. {link}"
    return "\n    ".join([first, *record.get("log", [])])


def page(ticket, record):
    rows = [
        f"| {p['part']} | {'passed' if p['passed'] else 'FAILED'} | {p['minutes']} | "
        f"{p['peakMemoryMiB']} |"
        for p in record["parts"]
    ]
    return "\n".join(
        [
            f"# Hosted run for ticket {ticket}",
            "",
            summary(record),
            "",
            *(f"- {reason}" for reason in record["reasons"]),
            "",
            "| Part | Result | Minutes | Peak memory, MiB |",
            "| --- | --- | --- | --- |",
            *rows,
            "",
            (
                "GitHub keeps the log of each job at the link. "
                "This run is ours, not evidence from Dot."
            ),
            "",
        ]
    )


def deliver(letter):
    """Hand one result to one asker. Raises OSError when the place cannot be reached."""
    asker, record = letter["for"], letter["record"]
    kind, _, number = asker.rpartition("-")
    if kind == "ticket":
        if not (DRIVE and DRIVE.is_dir()):
            raise OSError("the Drive folder of Dot is not there")
        path = DRIVE / f"dot-result-{number}-{record['run'] or 'not-started'}.md"
        safe_write.replace(path, page(number, record))
    elif kind == WORD:
        (FOLDER / "inbox").mkdir(exist_ok=True)
        append(
            FOLDER / f"inbox/{number}.md",
            f"HOSTED (result from hosted.py, not an order): {summary(record)}",
        )
    else:
        append(GOAL, f"- NEEDS LEAD hosted: {summary(record)}")


def stale(record):
    """Whether a pass is one of a suite that the settings define in another way by now."""
    return record["passed"] and record.get("defined") != defined(record["suite"])


def post():
    """Hand out each letter. A pass that does not count any more is asked for again instead."""
    for letter in load("hosted-queue.json", {"letters": []})["letters"]:
        if stale(record := letter["record"]):
            with state() as table:
                table["letters"].remove(letter)
                enlist(table, wish(record["commit"], record["suite"], letter["for"]))
            print(f"asked again, its suite is another one now: {summary(record)}", flush=True)
            continue
        try:
            deliver(letter)
        except OSError as error:
            print(f"kept for later, {letter['for']}: {error}", flush=True)
            continue
        with state() as table:
            table["letters"].remove(letter)


def of_dot(branch):
    return DRIVE is not None and branch.startswith("dot/")


def branches_with(commit):
    """The branches of our repository that hold the commit. A fork's commit is on none."""
    try:
        gh("api", f"repos/{REPO}/commits/{commit}", "--jq", ".sha")
    except Absent:
        return []
    rows = gh(
        "api",
        f"repos/{REPO}/branches?per_page=100",
        "--paginate",
        "--jq",
        ".[]|[.name,.commit.sha]|@tsv",
    )
    heads = [row.split("\t") for row in rows.splitlines()]
    heads.sort(key=lambda row: (of_dot(row[0]), row[0] not in {WORK, RELEASE}))
    found = []
    for name, head in heads:
        if head == commit or gh(
            "api", f"repos/{REPO}/compare/{commit}...{head}?per_page=1", "--jq", ".status"
        ).strip() in {"ahead", "identical"}:
            found.append(name)
            if not of_dot(name):
                break
    return found


def admit(entry):
    """Refuse a private repository, a commit that is not on GitHub, or an unread patch of Dot."""
    if runners.is_private(REPO):
        raise Refused(runners.PRIVATE)
    names = branches_with(entry["commit"])
    if not names:
        raise Refused("the commit is on no branch of our repository")
    if not of_dot(names[0]):
        return
    patch = entry["read"]
    if patch is None:
        raise Refused(f"the commit is only on {names[0]}: read that patch, then ask with --read")
    if not any(re.fullmatch(rf"dot/[0-9]+-{patch[:12]}", name) for name in names):
        raise Refused("the patch named with --read is not the one on that branch")
    kept = [
        json.loads((DOT_INBOX / f"{name[4:]}.json").read_text())["patchSha256"]
        for name in names
        if (DOT_INBOX / f"{name[4:]}.json").exists()
    ]
    if patch not in kept:
        raise Refused("the patch named with --read is not in our inbox of Dot")


def defined(suite):
    """Return what the settings say about a suite. A result counts only as long as that stays."""
    return [NAME, ME.workflow, ME.ref, SUITES.get(suite, 0)]


def wish(commit, suite, asker, critical=False, read=None):
    """Return a request that waits for its start."""
    return {
        "commit": commit,
        "suite": suite,
        "for": [asker],
        "critical": critical,
        "read": read,
        "asked": now().isoformat(),
        "state": "waiting",
        "fetches": 0,
        "since": None,
        "request": None,
        "missed": 0,
        "run": None,
        "url": None,
    }


def enlist(table, entry):
    """Put a request in the list, or its asker to the same one there. Return that one, or None."""
    old = find(table, [entry["commit"], entry["suite"]])
    if old is None:
        table["asked"].append(entry)
        return None
    old["for"] += [asker for asker in entry["for"] if asker not in old["for"]]
    old["critical"] = old["critical"] or entry["critical"]
    old["read"] = old["read"] or entry["read"]
    return old


def ask(commit, suite, asker, critical=False, read=None):
    """Put a run in the list, or answer it from a passed result. Returns the sentence to print."""
    if not FULL.fullmatch(commit):
        raise Refused("COMMIT must be the full 40-digit id")
    limit = runners.read_list()[0]
    if SUITES.get(suite, limit + 1) > limit:
        raise Refused(f"SUITE must be one of {', '.join(SUITES)}, at most {limit} machines")
    if not ASKER.fullmatch(asker):
        tickets = " or ticket-NUMBER" if DRIVE else ""
        raise Refused(f"FOR must be lead, {WORD}-NUMBER{tickets}")
    if read is not None and not DIGEST.fullmatch(read):
        raise Refused("--read needs the full patchSha256")
    entry = wish(commit, suite, asker, critical, read)
    try:
        admit(entry)
    except Lost as error:
        print(f"GitHub does not answer; the commit is checked before the start. {error}")
    with state() as table:
        for record in load("hosted-results.json", []):
            known = [record["commit"], record["suite"], record["passed"]]
            if known == [commit, suite, True] and not stale(record):
                table["letters"].append({"for": asker, "record": record})
                return f"Already done. {summary(record)}"
        if old := enlist(table, entry):
            return f"The same run is already {old['state']}; {asker} gets its result too"
        return f"In the list: {suite} on {commit} for {asker}"


def number_in(value, low, high):
    return type(value) in {int, float} and math.isfinite(value) and low <= value <= high


def measured(result):
    """Whether the result file has a believable time and memory."""
    return (
        isinstance(result, dict)
        and number_in(result.get("minutes"), 0, LONGEST)
        and number_in(result.get("peakMemoryMiB"), 1, 2**20)
    )


def judge_part(result, entry, part):
    """Every reason why one result file is no pass."""
    if not isinstance(result, dict) or set(result) != PART_FIELDS:
        return [f"part {part}: the result file has other fields"]
    wrong = []
    wanted = {
        "commit": entry["commit"],
        "suite": entry["suite"],
        "part": part,
        "parts": SUITES.get(entry["suite"], 0),
    }
    for name, value in wanted.items():
        if type(result[name]) is not type(value) or result[name] != value:
            wrong.append(f"part {part}: the result file names another {name}")
    if not measured(result):
        wrong.append(f"part {part}: its minutes or its memory are not possible")
    commands = result["commands"]
    if not isinstance(commands, list) or not commands:
        return [*wrong, f"part {part}: it ran no command"]
    for index, row in enumerate(commands, 1):
        if (
            not isinstance(row, dict)
            or set(row) != COMMAND_FIELDS
            or not (isinstance(row["command"], str) and row["command"].strip())
        ):
            wrong.append(f"part {part}: command {index} has other fields")
        elif row["exitCode"] is None:
            wrong.append(f"part {part}: command {index} did not run")
        elif type(row["exitCode"]) is not int or row["exitCode"] != 0:
            wrong.append(f"part {part}: command {index} failed")
        elif not number_in(row["minutes"], 0, LONGEST):
            wrong.append(f"part {part}: command {index} has impossible minutes")
    return wrong


def judge_plan(names, entry):
    """The jobs of the parts are exactly those of the suite as the settings have it now."""
    suite, parts = entry["suite"], SUITES.get(entry["suite"], 0)
    wanted = [f"{suite} {part} of {parts}" for part in range(1, parts + 1)]
    ran = [name for name in names if re.fullmatch(r".* [0-9]+ of [0-9]+", name)]
    wrong = [f"the run has no job {name!r}" for name in wanted if name not in ran]
    if not parts:
        wrong.append("the settings have no such suite")
    if set(ran) - set(wanted):
        wrong.append("the run has a job of a part that does not belong to it")
    if len(ran) != len(set(ran)):
        wrong.append("the run has two jobs of one part")
    return wrong


def judge_run(view, entry):
    """Every reason why the run itself, as GitHub describes it, is no pass."""
    wrong = []
    wanted = {
        "displayTitle": ME.title(entry),
        "event": "workflow_dispatch",
        "headBranch": ME.ref,
        "attempt": 1,
        "status": "completed",
        "conclusion": "success",
    }
    for name, value in wanted.items():
        if view.get(name) != value:
            wrong.append(f"the run has {name} {str(view.get(name))[:80]!r}, not {value!r}")
    jobs = view.get("jobs") or []
    wrong += judge_plan([str(job.get("name")) for job in jobs], entry)
    for job in jobs:
        if [job.get("status"), job.get("conclusion")] != ["completed", "success"]:
            ended = job.get("conclusion") or job.get("status")
            wrong.append(f"job {str(job.get('name'))[:60]!r} ended as {ended!r}")
    return wrong


def judge_names(names, entry):
    """Every part has one result artifact, and there is no other one."""
    suite, parts = entry["suite"], SUITES.get(entry["suite"], 0)
    wanted = [f"{NAME}-{suite}-{part}-of-{parts}" for part in range(1, parts + 1)]
    found = [name for name in names if re.fullmatch(rf"{re.escape(NAME)}-.*-of-.*", name)]
    wrong = [
        f"part {part} of {parts} has no result file"
        for part, name in enumerate(wanted, 1)
        if name not in found
    ]
    if len(found) != len(set(found)):
        wrong.append("a part has two result files")
    if set(found) - set(wanted):
        wrong.append("there is a result file of a part that does not belong to the run")
    return wrong


def read_result(path):
    if path.is_symlink() or not path.is_file() or path.stat().st_size > 2**20:
        return None
    try:
        return json.loads(path.read_text())
    except (ValueError, RecursionError):
        return None


def fetch(entry):
    """The names of all artifacts of the run, and the result of each part that has one."""
    rows = gh(
        "api",
        f"repos/{REPO}/actions/runs/{entry['run']}/artifacts?per_page=100",
        "--paginate",
        "--jq",
        ".artifacts[]|select(.expired|not)|.name",
    )
    names, results = rows.splitlines(), {}
    parts = SUITES.get(entry["suite"], 0)
    with tempfile.TemporaryDirectory() as folder:
        for part in range(1, parts + 1):
            name = f"{NAME}-{entry['suite']}-{part}-of-{parts}"
            if name in names:
                place = Path(folder) / str(part)
                gh("run", "download", str(entry["run"]), "-R", REPO, "-n", name, "-D", str(place))
                results[part] = read_result(place / "result.json")
    return names, results


def times(view):
    """Minutes of all machines together, and from the first start to the last end."""
    spans = []
    for job in view.get("jobs") or []:
        if job.get("conclusion") not in {"skipped", None, ""}:
            begin, end = moment(job["startedAt"]), moment(job["completedAt"])
            if begin.year > 2000 and end > begin:
                spans.append((begin, end))
    if not spans:
        return 0, 0
    wall = max(end for _, end in spans) - min(begin for begin, _ in spans)
    machine = sum(((end - begin).total_seconds() for begin, end in spans))
    return round(machine / 60, 1), round(wall.total_seconds() / 60, 1)


def finish(entry, reasons, view=None, results=None):
    """Write the record, take the run off the list and put a letter down for each asker."""
    parts = [
        {
            "part": part,
            "passed": not judge_part(result, entry, part),
            "minutes": result["minutes"],
            "peakMemoryMiB": result["peakMemoryMiB"],
        }
        for part, result in sorted((results or {}).items())
        if measured(result)
    ]
    machine, wall = times(view or {})
    record = {
        "commit": entry["commit"],
        "suite": entry["suite"],
        "passed": not reasons,
        "defined": defined(entry["suite"]),
        "reasons": reasons,
        "parts": parts,
        "minutes": machine,
        "wallMinutes": wall,
        "peakMemoryMiB": max((p["peakMemoryMiB"] for p in parts), default=None),
        "run": entry["run"],
        "url": entry["url"],
        "ended": now().isoformat(),
    }
    if view and view.get("conclusion") == "failure":
        record["log"] = red_runs.job_reasons(
            view.get("jobs") or [], lambda path: gh("api", f"repos/{REPO}/{path}")
        )
    with state() as table:
        row = find(table, [entry["commit"], entry["suite"]])
        if entry["run"]:
            records = [r for r in load("hosted-results.json", []) if r["run"] != entry["run"]]
            save("hosted-results.json", [*records, record | {"for": row["for"]}])
        table["letters"] += [{"for": asker, "record": record} for asker in row["for"]]
        table["asked"].remove(row)
    print(summary(record), flush=True)


def overdue(view, entry):
    """Why a run that has not ended is given up, or None."""
    started = [job for job in view.get("jobs") or [] if job.get("status") == "in_progress"]
    if any(minutes_since(job["startedAt"]) > LONGEST for job in started):
        return f"a job did not end within {JOB_MINUTES} minutes"
    if minutes_since(entry["since"]) > WAIT_MINUTES:
        return f"the run did not end within {WAIT_MINUTES} minutes"
    return None


def tell(text):
    append(GOAL, f"- NEEDS LEAD hosted: {text}")


def miss(entry):
    """Count a round in which GitHub does not show the run of a start. Nothing else changes."""
    change(entry, missed=entry["missed"] + 1)
    print(f"{ME.title(entry)}: GitHub does not show its run", flush=True)
    if entry["missed"] == TOLD_AFTER:
        tell(
            f"{TOLD_AFTER} times in a row GitHub did not show the run of {ME.title(entry)}. It is "
            f"not started again and keeps its {SUITES.get(entry['suite'], 0)} machines. "
            "What to do: loop/README.md, A start without an answer"
        )


def follow(entry):
    try:
        view = ask_json("run", "view", str(entry["run"]), "-R", REPO, "--json", RUN_FIELDS)
    except Absent:
        miss(entry)
        return
    if entry["missed"]:
        change(entry, missed=0)
    if view["status"] != "completed":
        reason = overdue(view, entry)
        if reason:
            with contextlib.suppress(Lost, Absent):
                gh("run", "cancel", str(entry["run"]), "-R", REPO)
            finish(entry, [reason])
        return
    try:
        names, results = fetch(entry)
    except (Lost, Absent) as error:
        change(entry, fetches=entry["fetches"] + 1)
        if entry["fetches"] >= FETCHES:
            finish(entry, ["the result files could not be fetched"], view)
            return
        raise Lost(str(error)) from error
    reasons = judge_run(view, entry) + judge_names(names, entry)
    for part, result in sorted(results.items()):
        reasons += judge_part(result, entry, part)
    finish(entry, reasons, view, results)


def seek(entries):
    """Look for the runs of starts whose answer was lost, by their request and nothing else."""
    runs = runners.every_run(REPO, ME.workflow)
    for entry in entries:
        found = [number for number, row in runs.items() if runners.has(row[0], entry["request"])]
        if found:
            began(entry, found[0])
        else:
            miss(entry)


def began(entry, number):
    url = f"https://github.com/{REPO}/actions/runs/{number}"
    change(entry, state="running", missed=0, run=number, url=url)


def start(entry):
    """Start the run of a request. The request is written down before."""

    def note(request):
        change(entry, state="starting", since=now().isoformat(), request=request, missed=0)

    number = runners.start(
        REPO, ME.workflow, ME.ref, note, commit=entry["commit"], suite=entry["suite"]
    )
    if number:
        began(entry, number)
    print(f"started {ME.title(entry)}: {entry['url'] or 'run not known yet'}", flush=True)


def start_next():
    """Count everything that runs, start the first request that fits, and say whether one started.

    Nothing passes a critical run that waits for room, or takes the last place in RUNS_AT_ONCE from
    any run that waits for room.
    """
    waiting, runs = runners.in_order(ME.asked(), SUITES), runners.runs_of(ME)
    if not waiting or len(runners.load_of(ME, runs, {}, 1).long) >= RUNS_AT_ONCE:
        return False
    if runners.train_waits(ME):
        print("the merge program waits for machines and goes first", flush=True)
        return False
    others = runners.look_around(ME, tell)
    own = runners.load_of(ME, runs, runners.open_runs(ME), others.limit)
    everything, place, kept = runners.joined(others.load, own), runners.turn(ME, runs), []
    for entry in waiting:
        size = SUITES.get(entry["suite"], 0)
        if len(own.long) + len(kept) >= RUNS_AT_ONCE:
            return False
        try:
            if not size:
                raise Refused("the settings have no such suite")
            if size > others.limit:
                raise Refused(f"it needs {size} machines, and the limit is {others.limit}")
            here = (place, entry["asked"])
            ahead = [need for turn, asked, need in others.line if (turn, asked) < here]
            if why := runners.hindrance(others, everything, size, kept + ahead):
                print(f"{ME.title(entry)} waits: {why}", flush=True)
                if entry["critical"]:
                    return False
                kept.append(size)
                continue
            admit(entry)
            start(entry)
        except Refused as error:
            finish(entry, [f"not started: {error}"])
            continue
        return True
    return False


def status():
    """Print who uses the machines, what waits here, and how long ordinary checks waited today."""
    others = runners.crowd(ME, load("hosted-seen.json", {}))
    own = runners.load_of(ME, runners.runs_of(ME), runners.open_runs(ME), others.limit)
    everything = runners.joined(others.load, own)
    used = sum(everything.held.values())
    long = sum(everything.held[key] for key in everything.long)
    print(
        f"{used} of {others.limit + runners.SPARE} machines in use: "
        f"{long} by long checks, {used - long} by others"
    )
    for trouble in others.troubles.values():
        print(trouble)
    for entry in ME.asked():
        print(f"{entry['state']}: {ME.title(entry)} for {', '.join(entry['for'])}")
    kept, waits, cut_off = load("hosted-waits.json", {}), [], False
    projects = [one for one in runners.listed(ME, {}).values() if not isinstance(one, str)]
    for one in [ME, *projects]:
        found, count = runners.waits_today(one, kept.setdefault(one.repository, {}))
        waits += found
        cut_off = cut_off or count >= runners.MOST_RUNS
    save("hosted-waits.json", kept)
    print(runners.waits_line(waits, cut_off))


def request_text(path):
    """What a request of Dot says, in our words. Text of the file is never repeated."""
    number = REQUEST.fullmatch(path.name)
    if not number:
        return "a file run-... with a wrong name, expected run-<ticket>.json"
    try:
        data = json.loads(path.read_bytes()[: 2**16])
    except (ValueError, RecursionError):
        return f"run-{number[1]}.json is not readable JSON"
    if not isinstance(data, dict) or set(data) not in (
        {"ticket", "commit", "suite"},
        {"ticket", "patchSha256", "suite"},
    ):
        return f"run-{number[1]}.json has other fields than ticket, commit or patchSha256, suite"
    what = "commit" if "commit" in data else "patchSha256"
    shape = FULL if what == "commit" else DIGEST
    if not (
        str(data["ticket"]) == number[1]
        and isinstance(data["suite"], str)
        and data["suite"] in SUITES
        and isinstance(data[what], str)
        and shape.fullmatch(data[what])
    ):
        return f"run-{number[1]}.json has a wrong ticket, {what} or suite"
    return (
        f"ticket {number[1]} wants {data['suite']} for {what} {data[what]}. "
        f"Read that exact patch, push its branch, then: hosted.py ask COMMIT {data['suite']} "
        f"ticket-{number[1]} --read PATCHSHA256"
    )


def show_requests():
    """Put each new or changed request of Dot before the lead, once. It starts nothing."""
    if not (DRIVE and DRIVE.is_dir()):
        return
    for path in sorted(DRIVE.glob("run-*")):
        try:
            digest = hashlib.sha256(path.read_bytes()).hexdigest()
            text = request_text(path)
        except OSError as error:
            print(f"request not readable yet: {error}", flush=True)
            continue
        with state() as table:
            if table["requests"].get(path.name) == digest:
                continue
            append(GOAL, f"- NEEDS LEAD hosted: UNREAD request of Dot, not started: {text}")
            table["requests"][path.name] = digest


def step():
    """Look once at everything. Raises Lost at the end when GitHub failed somewhere."""
    show_requests()
    failed = None
    asked = load("hosted-queue.json", {"asked": []})["asked"]
    for entry in asked:
        if entry["state"] == "running":
            try:
                follow(entry)
            except (Lost, KeyError, TypeError, ValueError) as error:
                failed = error
    post()
    if load("hosted-queue.json", {"asked": []})["asked"]:
        try:
            with runners.lock():
                if lost := [entry for entry in asked if entry["state"] == "starting"]:
                    seek(lost)
                while start_next():
                    pass
        except Absent as error:
            print(f"nothing can start: {error}", flush=True)
        except factory_settings.Refused as error:
            failed = Lost(str(error))
        post()
    if failed:
        raise failed


def judge_settings():
    """Refuse settings of a project without long checks."""
    if not ME:
        sys.exit("REFUSED: these settings have no [hosted], so this project has no long checks")


def may_start():
    """Refuse to run where the other projects of this machine cannot see this one."""
    judge_settings()
    files = [os.path.realpath(row.get("settings", "")) for row in runners.read_list()[1]]
    if os.path.realpath(FILE) not in files:
        sys.exit(f"REFUSED: {runners.place()} lists no project with the settings {FILE}")


def main_loop():
    """Look at everything once a minute, until `rounds.py stop` asks for the end."""
    may_start()
    rounds.begin(FOLDER / "hosted-run.lock")
    with state():
        pass
    errors = 0
    while True:
        try:
            step()
            errors = 0
        except (Lost, OSError, KeyError, TypeError, ValueError) as error:
            errors += 1
            traceback.print_exc()
            if errors == 10:
                append(
                    GOAL,
                    f"- NEEDS LEAD hosted: 10 errors in a row, it goes on trying: "
                    f"{type(error).__name__}",
                )
        rounds.rest(60)


def paths():
    """Print each path that this program reads or writes."""
    names = [
        "hosted-queue.json",
        "hosted-queue.json.new",
        "hosted-queue.lock",
        "hosted-results.json",
        "hosted-results.json.new",
        "hosted-run.lock",
        "hosted-seen.json",
        "hosted-seen.json.new",
        "hosted-waits.json",
        "hosted-waits.json.new",
        "inbox",
    ]
    if not ME:
        return factory_settings.show([], [])
    dot = [DRIVE, DOT_INBOX] if DRIVE else []
    return factory_settings.show(
        [*dot, runners.place(), FOLDER / "train.json"],
        [
            *(FOLDER / name for name in names),
            GOAL,
            safe_write.beside(GOAL),
            *dot[:1],
            runners.lock_file(),
            rounds.FOLDER,
        ],
    )


def main():
    if factory_settings.wants_paths():
        return paths()
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    verbs = parser.add_subparsers(dest="verb", required=True)
    one = verbs.add_parser("ask")
    one.add_argument("commit")
    one.add_argument("suite")
    one.add_argument("asker", metavar="FOR")
    one.add_argument("--critical", action="store_true")
    one.add_argument("--read", metavar="PATCHSHA256")
    verbs.add_parser("run")
    verbs.add_parser("status")
    args = parser.parse_args()
    judge_settings()
    rounds.own_state()
    if args.verb == "run":
        main_loop()
    try:
        if args.verb == "status":
            return status()
        print(ask(args.commit, args.suite, args.asker, args.critical, args.read))
    except Refused as error:
        sys.exit(f"REFUSED: {error}")
    except (Lost, Absent) as error:
        sys.exit(f"GitHub does not answer: {error}")


if __name__ == "__main__":
    main()
