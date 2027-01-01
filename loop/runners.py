"""GitHub's free machines, shared by all listed projects of one owner on GitHub.

GitHub limits by account how many jobs run at the same time. So all projects of one owner count
together, with every job that runs or waits there: long checks and all others. The list is
`[[projects]]` in the settings file of the machine: FACTORY_MACHINE names it, else it is LIST_PLACE.
`machines` under [github] there is the limit of the account. Without the table it is 20. A long
check leaves SPARE of them free for ordinary checks. `first` there names a project that goes first.
GitHub is asked what runs. A start that it does not show stands with its request in the state of the
program that started it: hosted-queue.json, or train.json of the merge program.
Whoever starts a run holds `lock` from the count to the start, and starts it only with `start`.
After that one the project goes first whose last run is the longest ago. What waits for room is
passed only by runs that leave free what it needs.
"""

import concurrent.futures
import contextlib
import datetime
import fcntl
import json
import os
import re
import secrets
import statistics
import subprocess
import time
from pathlib import Path
from typing import NamedTuple

import factory_settings
import safe_write
from factory_settings import NUMBER, OTHERS, PLACE

VARIABLE = "FACTORY_MACHINE"
LIST_PLACE = "~/.config/shoestring-factory/machine.toml"
LIST = {
    "first?": str,
    "github?": {"machines": NUMBER},
    "projects": [{"name": str, "settings?": str, OTHERS: str}],
}
# What one project says about its long checks. Without [machines] it has none, and only its other
# jobs count.
FORM = {
    "repository": str,
    "paths": {"folder": PLACE, OTHERS: str},
    "train": {"work": str, "release?": str, OTHERS: str},
    "machines?": {"workflow": str, "needs?": [{"base": str, "suites": [str], OTHERS: str}]}
    | {OTHERS: str},
    "hosted?": {"name": str, "suites": {str: NUMBER}, "runs_at_once?": NUMBER, "ref?": str},
}
MACHINES = 20
SPARE = 1
JOB_MINUTES = 90
WAIT_MINUTES = 360
# After so many rounds without an answer the lead is told, once.
TOLD_AFTER = 10
# The states of a run before its end, in their order. A run that moves on while it is asked for is
# seen in the next one. `waiting` is left out: it waits for a person and takes no machine.
OPEN = ("requested", "pending", "queued", "in_progress")
# GitHub lists at most so many runs that fit a query.
MOST_RUNS = 1000
# The name of a job that is one part of a long check: SUITE PART of PARTS.
PART = re.compile(r"(.*) ([0-9]+) of ([0-9]+)")
# In seconds: so long one question to GitHub may take. A program that cannot wait so long sets
# LATEST, a moment of time.monotonic() at which all its questions end.
ANSWER, LATEST = 300, None
PRIVATE = "the repository is private, and GitHub's machines are free only for public ones"


class Lost(RuntimeError):
    """GitHub gave no usable answer. The same question is asked again later."""


class Absent(RuntimeError):
    """GitHub answered that the thing does not exist or is not allowed."""


class Refused(Exception):
    """A request that must not start."""


def gh(*args):
    left = ANSWER if LATEST is None else max(0, LATEST - time.monotonic())
    try:
        run = subprocess.run(
            ["gh", *args], capture_output=True, text=True, timeout=left, check=False
        )
    except (subprocess.TimeoutExpired, OSError) as error:
        raise Lost(f"gh {args[0]}: {error}") from error
    if run.returncode:
        kind = Absent if re.search(r"HTTP (404|422)", run.stderr) else Lost
        raise kind(f"gh {args[0]} {args[1]}: {' '.join(run.stderr.split())[:200]}")
    return run.stdout


def ask_json(*args):
    text = gh(*args)
    try:
        return json.loads(text)
    except ValueError as error:
        raise Lost(f"gh {args[0]} {args[1]}: the answer is not JSON") from error


def now():
    return datetime.datetime.now(datetime.UTC)


def moment(text):
    return datetime.datetime.fromisoformat(text)


def minutes_since(text):
    return (now() - moment(text)).total_seconds() / 60


class Project(NamedTuple):
    """The long checks of one project. `ref` is the branch that their workflow starts from."""

    name: str
    file: Path
    repository: str
    workflow: str
    folder: Path
    ref: str
    label: str
    suites: dict[str, int]
    train_suite: str
    runs_at_once: int

    def load(self, name, empty):
        path = self.folder / name
        return json.loads(path.read_text()) if path.exists() else empty

    def asked(self):
        return self.load("hosted-queue.json", {"asked": []})["asked"]

    def title(self, entry):
        """Return the name of a run. A request that waits has no number in it yet."""
        words = [self.label, entry["suite"], entry["commit"], entry.get("request")]
        return " ".join(word for word in words if word)


class Load(NamedTuple):
    """What the runs of one project hold.

    `held` has the machines of each run that has not ended, `long` the long checks among them.
    """

    held: dict[str, int]
    long: set[str]


class Crowd(NamedTuple):
    """What all other projects of an owner hold and wait for.

    `limit` is what all may use when a long check starts. `line` has the turn, the time of the
    request and the machines of what each project starts next. `troubles` says for each project that
    could not be asked what counts in its place. `complete` is false when an answer of GitHub is
    missing. Then nothing may start.
    """

    limit: int
    load: Load
    line: list[tuple[str, str, int]]
    troubles: dict[str, str]
    complete: bool


def place():
    """Return the settings file of the machine."""
    return Path(os.path.abspath(os.environ.get(VARIABLE) or Path(LIST_PLACE).expanduser()))


def lock_file():
    return place().with_name("github.lock")


@contextlib.contextmanager
def lock():
    """Let one program of this machine count and start at a time. It ends with the process.

    Nobody deletes the file: another one would be another lock.
    """
    with lock_file().open("a") as file:  # direct write: lock held across count and start
        fcntl.flock(file, fcntl.LOCK_EX)
        yield


def read_list():
    """Return what all may use with a long check, and the listed projects as they are written."""
    settings = factory_settings.read(place(), LIST)
    limit = settings.get("github", {}).get("machines", MACHINES)
    if type(limit) is not int or limit <= SPARE:
        raise factory_settings.Refused(
            f"REFUSED: the settings {place()} are refused: "
            f"github.machines must be a whole number from {SPARE + 1}"
        )
    first = settings.get("first")
    return limit - SPARE, [row | {"first": row["name"] == first} for row in settings["projects"]]


def whole(file, numbers):
    """Refuse settings where one of the numbers is not a whole number from 1."""
    if wrong := [name for name, size in numbers.items() if type(size) is not int or size < 1]:
        raise factory_settings.Refused(
            f"REFUSED: the settings {file} are refused: "
            f"[hosted] needs whole numbers from 1: {', '.join(wrong)}"
        )


def project(name, file):
    """Return what a project says about its runs on GitHub."""
    settings = factory_settings.read(file, FORM)
    hosted, train = settings.get("hosted", {}), settings["train"]
    machines = settings.get("machines", {})
    at_once = hosted.get("runs_at_once", 1)
    whole(file, {**hosted.get("suites", {}), "runs_at_once": at_once})
    suite = ""
    for row in machines.get("needs", []):
        if row["base"] != train["work"]:
            continue
        if len(row["suites"]) != 1 or not row["suites"][0].strip():
            raise factory_settings.Refused(
                f"REFUSED: the settings {file} are refused: "
                f"machines.needs for {train['work']} needs exactly one suite"
            )
        suite = row["suites"][0]
        break
    return Project(
        name,
        Path(file),
        settings["repository"],
        machines.get("workflow", ""),
        Path(settings["paths"]["folder"]),
        hosted.get("ref") or train.get("release") or train["work"],
        hosted.get("name", ""),
        hosted.get("suites", {}),
        suite,
        at_once,
    )


def owner(repository):
    return repository.partition("/")[0].lower()


def rows_of(path, key, *fields, most=None):
    """Return these fields of each row of a list on all its pages, by the id of the row.

    Each page says how many rows there are. With fewer the answer is not usable. `most` is the
    number at which GitHub cuts off.
    """
    query = f'["all",.total_count],(.{key}[]|[.id,{",".join(fields)}])|@tsv'
    answer = gh("api", path, "--paginate", "--jq", query)
    rows = [row.split("\t") for row in answer.split("\n") if row]
    counts = [int(row[1]) for row in rows if row[0] == "all"]
    found = {row[0]: row[1:] for row in rows if row[0] != "all"}
    wanted = max(counts, default=None)
    if wanted is None or len(found) < min(wanted, most or wanted):
        raise Lost(f"GitHub listed {len(found)} of {wanted} rows of {path}")
    return found


def runs_of(one):
    """Return the newest runs of the long checks of a project, by their number."""
    if not one.workflow:
        return {}
    fields = "createdAt,databaseId,displayTitle,event,headBranch,status,url"
    words = ["-R", one.repository, "--workflow", one.workflow, "--limit", "100", "--json", fields]
    return {row["databaseId"]: row for row in ask_json("run", "list", *words)}


def every_run(repository, workflow):
    """Return title, status and conclusion of each run of a workflow by its number, on all pages."""
    path = f"repos/{repository}/actions/workflows/{workflow}/runs?per_page=100"
    rows = rows_of(path, "workflow_runs", ".display_title", ".status", '.conclusion // ""')
    return {int(number): row for number, row in rows.items()}


def listed_runs(one, query, *fields):
    """Return these fields of each run of a repository that fits a query, the workflow last."""
    path = f"repos/{one.repository}/actions/runs?{query}&per_page=100"
    rows = rows_of(path, "workflow_runs", *fields, ".path", most=MOST_RUNS)
    return {
        number: [*row, os.path.basename(path.partition("@")[0])]
        for number, (*row, path) in rows.items()
    }


def jobs_of(one, number, *fields):
    """Return these fields of each job of a run."""
    path = f"repos/{one.repository}/actions/runs/{number}/jobs?per_page=100"
    return list(rows_of(path, "jobs", *fields).values())


def side_by_side(question, numbers):
    """Ask GitHub the same about several runs at once. Return each answer by its number."""
    with concurrent.futures.ThreadPoolExecutor(8) as pool:
        return dict(zip(numbers, pool.map(question, numbers), strict=True))


def open_runs(one):
    """Return each run of a repository that has not ended: title, workflow, its jobs.

    Each job has its state and its name.
    """
    found = {}
    for state in OPEN:
        rows = listed_runs(one, f"status={state}", ".display_title")
        found |= {int(number): row for number, row in rows.items()}
    jobs = side_by_side(lambda number: jobs_of(one, number, ".status", ".name"), found)
    return {number: [*row, jobs[number]] for number, row in found.items()}


def has(title, request):
    """Whether the title of a run carries this request. Nothing else says whose run it is."""
    return bool(request) and request in title.split()


def unseen(one, runs, still, limit):
    """Return the machines of each start that GitHub does not show, by its number or its request.

    It counts until the program that started it saw its end.
    """
    starts = [
        (entry["run"], entry["request"], entry["suite"])
        for entry in one.asked()
        if entry["state"] != "waiting"
    ]
    starts += [
        (row["run"], row["request"], one.train_suite)
        for row in one.load("train.json", {}).get("requests", {}).values()
        if not row["ended"]
    ]
    titles = [row["displayTitle"] for row in runs.values()] + [
        title for title, *_ in still.values()
    ]
    return {
        number or request: one.suites.get(suite, limit)
        for number, request, suite in starts
        if number not in {*runs, *still} and not any(has(title, request) for title in titles)
    }


def suite_size(one, title):
    """Return the parts of the long check with this title, or nothing for an unknown suite."""
    return one.suites.get((title.split() + ["", ""])[1])


def shows_all_parts(jobs):
    """Whether the jobs of a long check that has not ended are all that can still run together.

    GitHub lists a job behind `needs` only when it can start, and then all parts of a matrix at
    once. The name of each part says how many there are, and all begin alike. With every listed job
    ended, what comes next is not listed yet.
    """
    parts = [match.groups() for _, name in jobs if (match := PART.fullmatch(name))]
    total = len(parts)
    wanted = {(parts[0][0], str(part), str(total)) for part in range(1, total + 1)}
    return bool(parts) and set(parts) == wanted and any(state != "completed" for state, _ in jobs)


def machines_of(one, title, workflow, jobs, limit):
    """Return the machines that a run holds or waits for.

    Until GitHub shows all parts of a long check, it counts with the size in the settings, and with
    all machines when its suite is unknown.
    """
    busy = max(1, sum(state not in ("completed", "waiting") for state, _ in jobs))
    if workflow != one.workflow or shows_all_parts(jobs):
        return busy
    return max(busy, suite_size(one, title) or limit)


def load_of(one, runs, still, limit):
    """Return what a project holds, whoever started it. `still` has what `open_runs` says."""
    missing = unseen(one, runs, still, limit)
    alive = {number for number, row in runs.items() if row["status"] != "completed"}
    held = {number: suite_size(one, runs[number]["displayTitle"]) or limit for number in alive}
    held |= {number: machines_of(one, *row, limit) for number, row in still.items()}
    held |= missing
    long = {*alive, *missing, *(n for n, row in still.items() if row[1] == one.workflow)}
    key = f"{one.repository.lower()} {{}}".format
    return Load(
        {key(number): size for number, size in held.items()}, {key(number) for number in long}
    )


def in_order(asked, suites):
    """Return the waiting requests of a project: critical, waited too long, then by their suite."""
    order = list(suites)
    waiting = [entry for entry in asked if entry["state"] == "waiting"]
    waiting.sort(
        key=lambda e: (
            not e["critical"],
            minutes_since(e["asked"]) <= WAIT_MINUTES,
            order.index(e["suite"]) if e["suite"] in order else len(order),
            e["asked"],
        )
    )
    return waiting


def last_turn(one, runs):
    """Return when a project last had its turn: its last start, or the last end that is known."""
    starts = [entry["since"] for entry in one.asked() if entry["since"]]
    starts += [row["createdAt"] for row in runs.values()]
    ends = [record["ended"] for record in one.load("hosted-results.json", [])]
    return max(map(moment, [*starts, *ends])).isoformat() if starts or ends else ""


def goes_first(one):
    """Whether the list names this project as the one that goes before all others."""
    files = [row.get("settings", "") for row in read_list()[1] if row["first"]]
    return os.path.realpath(one.file) in map(os.path.realpath, files)


def turn(one, runs):
    """Return a word for the place of a project: the smallest goes before the others."""
    return "" if goes_first(one) else f"after {last_turn(one, runs)}"


def lives(one, lock="hosted-run.lock"):
    """Whether the program of a project that holds this lock lives. Only then it uses its room."""
    try:
        with (one.folder / lock).open() as file:
            fcntl.flock(file, fcntl.LOCK_SH | fcntl.LOCK_NB)
    except FileNotFoundError:
        return False
    except BlockingIOError:
        return True
    return False


def train_waits(one):
    """Return since when the merge program waits for machines, or nothing."""
    trains = one.load("train.json", {}).get("trains", {}).values()
    times = [train["waits"] for train in trains if train.get("waits")]
    return min(times) if times and lives(one, "merge.lock") else ""


def next_of(one, runs, long, limit):
    """Return the place in the line of a project that could start a run now, or nothing.

    The project that goes first has all there that it could start together. Each of its rows counts
    the machines of those before it too.
    """
    place, left = turn(one, runs), one.runs_at_once - len(long)
    if left < 1:
        return []
    if since := train_waits(one):
        return [(place, since, one.suites.get(one.train_suite, limit))]
    if not lives(one):
        return []
    line, need = [], 0
    for entry in in_order(one.asked(), one.suites):
        size = one.suites.get(entry["suite"], limit)
        if need + size <= limit:
            need += size
            line.append((place, entry["asked"], need))
    return line[: left if place == "" else 1]


def listed(own, seen):
    """Return each other project of an owner, or why it cannot be asked, by its name."""
    found = {}
    for row in read_list()[1]:
        name, file = row["name"], row.get("settings", "")
        if file and os.path.realpath(file) == os.path.realpath(own.file):
            continue
        try:
            if not os.path.isabs(file):
                raise factory_settings.Refused("the list has no full path in `settings` for it")
            one = project(name, file)
        except factory_settings.Refused as error:
            known = seen.get(name, {}).get("owner")
            if known in (None, owner(own.repository)):
                found[name] = str(error).removeprefix("REFUSED: ")
            continue
        if owner(one.repository) == owner(own.repository):
            found[name] = one
    return found


def answered(one, known):
    """Return the runs of another project. A workflow that is not there yet has no runs."""
    try:
        return runs_of(one)
    except Absent:
        if "runs" in known:
            raise
        gh("api", f"repos/{one.repository}", "--jq", ".full_name")
        return {}


def last_known(name, one, known, limit):
    """Return what a project that cannot be asked held at its last answer."""
    if "runs" not in known:
        return Load({name: limit}, set())
    runs, still = ({int(n): row for n, row in known[key].items()} for key in ("runs", "still"))
    try:
        return load_of(one, runs, still, limit)
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return Load(known["held"], set())


def without_names(still):
    """Return open runs for a later round without an answer: no long check shows its parts."""
    return {
        number: [*row, [(state, "") for state, _ in jobs]] for number, (*row, jobs) in still.items()
    }


def crowd(own, seen):
    """Count the other projects of the owner. `seen` keeps the last answer for each, by its name,
    and how often it did not answer since.

    A project whose settings or repository are gone counts with its last known runs, and with all
    machines when none are known. Its long checks then count with the size in the settings. When an
    answer of GitHub is missing, the count is not complete.
    """
    limit = read_list()[0]
    total, line, troubles, complete = Load({}, set()), [], {}, True
    for name, one in listed(own, seen).items():
        known = seen.setdefault(name, {"missed": 0})
        try:
            if isinstance(one, str):
                raise Absent(one)
            runs, still = answered(one, known), open_runs(one)
            load = load_of(one, runs, still, limit)
            live = {str(key): row for key, row in runs.items() if row["status"] != "completed"}
            known |= {"owner": owner(own.repository), "asked": now().isoformat(), "missed": 0}
            kept = without_names(still)
            known |= {"runs": live, "still": kept, "held": load_of(one, runs, kept, limit).held}
            line += next_of(one, runs, load.long, limit)
        except (Lost, Absent, OSError, ValueError, KeyError, TypeError) as error:
            load = last_known(name, one, known, limit)
            complete = complete and not isinstance(error, Lost)
            known["missed"] += 1
            since = f"of {known['asked'][:16]}" if "runs" in known else "are unknown, so they"
            troubles[name] = (
                f"{name} cannot be asked, its last runs {since} count as "
                f"{sum(load.held.values())} machines: {' '.join(str(error).split())[:200]}"
            )
        total = joined(total, load)
    return Crowd(limit, total, line, troubles, complete)


def look_around(own, tell):
    """Count what the other projects hold. `tell` tells the lead once who does not answer.

    Both programs of a project count together how often that was.
    """
    file = own.folder / "hosted-seen.json"
    seen = json.loads(file.read_text()) if file.exists() else {}
    others = crowd(own, seen)
    safe_write.replace(file, json.dumps(seen, indent=1))
    for name, trouble in others.troubles.items():
        print(trouble, flush=True)
        if seen[name]["missed"] == TOLD_AFTER:
            tell(f"{TOLD_AFTER} times in a row: {trouble}")
    return others


def joined(one, other):
    return Load(one.held | other.held, one.long | other.long)


def hindrance(others, load, size, needs):
    """Return why a run of this size must wait for machines, or nothing.

    `load` is that of all projects. `needs` has the machines of each run that waits and goes before
    this one. They stay free for it.
    """
    if not others.complete:
        return "GitHub did not say everything that runs: " + "; ".join(others.troubles.values())
    used, limit = sum(load.held.values()), others.limit
    if used + size > limit:
        return (
            f"it needs {size} machines, {used} of {limit} are in use, and {SPARE} more stays free"
        )
    if needs and used + size + max(needs) > limit:
        return f"it needs {size} machines, and {max(needs)} of {limit} are kept for a run before it"
    return ""


def is_private(repository):
    said = gh("api", f"repos/{repository}", "--jq", ".private").strip()
    if said not in ("true", "false"):
        raise Lost(f"GitHub does not say whether {repository} is private")
    return said == "true"


def start(repository, workflow, ref, note, **inputs):
    """Start a run and return its number, or nothing when GitHub does not name it.

    Every long check starts here. The repository is asked last whether it is private. `note` writes
    the number of the request down before the start, and the run is found by that alone. Raises
    Refused when surely nothing started. After Lost nobody knows, so the request stays open.
    """
    if is_private(repository):
        raise Refused(PRIVATE)
    request = secrets.token_hex(8)
    note(request)
    words = [word for key in inputs for word in ("-f", f"{key}={inputs[key]}")]
    try:
        said = gh(
            *("workflow", "run", workflow, "-R", repository, "--ref", ref),
            *(*words, "-f", f"request={request}"),
        )
    except (Lost, Absent) as error:
        if re.search(r"HTTP 4(?!08)[0-9]{2}\b", str(error)):
            raise Refused(f"GitHub refused it: {error}") from error
        raise Lost(str(error)) from error
    place = rf"https://github\.com/{re.escape(repository)}/actions/runs/([0-9]+)"
    found = re.search(place, said, re.IGNORECASE)
    return int(found[1]) if found else None


def waits_of(one, number):
    """Return the seconds that each job of a run waited for a machine, or waits by now."""
    waits = []
    fields = (".status", '.conclusion // ""', ".created_at", '.started_at // ""')
    for state, ended, made, begin in jobs_of(one, number, *fields):
        if state == "waiting" or ended in ("skipped", "cancelled"):
            continue
        end = moment(begin) if state in ("in_progress", "completed") else now()
        waits.append(max(0, round((end - moment(made)).total_seconds())))
    return waits


def waits_today(one, kept):
    """Return how long each job of today waited that is no long check. `kept` has ended runs."""
    today = now().astimezone().replace(hour=0, minute=0, second=0, microsecond=0)
    since = today.astimezone(datetime.UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    if kept.get("since") != since:
        kept.clear()
        kept |= {"since": since, "runs": {}}
    rows = listed_runs(one, f"created=%3E%3D{since}", ".status")
    other = {
        number: state for number, (state, workflow) in rows.items() if workflow != one.workflow
    }
    left = [number for number in other if number not in kept["runs"]]
    found = side_by_side(lambda number: waits_of(one, number), left)
    kept["runs"] |= {
        number: waits for number, waits in found.items() if other[number] == "completed"
    }
    return [wait for number in other for wait in (found | kept["runs"])[number]], len(rows)


def waits_line(waits, cut_off):
    """Say how long the jobs waited for a machine."""
    if not waits:
        return "Ordinary checks today: none"
    middle, longest = statistics.median(waits), max(waits)
    said = f"Ordinary checks today: {len(waits)} jobs waited {middle:.0f} s for a machine in the "
    said += f"median, {longest} s at most"
    if cut_off:
        said += f". GitHub lists only {MOST_RUNS} runs"
    return said
