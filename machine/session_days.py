"""Keep what each session used on each whole day, in one file in the folder of the build queue.

cost.py calls this under its lock, for the days and projects that cost_days.py keeps too. Each line
of session-days.jsonl is one day of one project, with a short row for each session: its project,
the number of its job, vendor, model, effort, tokens by kind, first and last time. It holds no text
of a session and no path, and no line is ever changed.

Why it is kept: a later release shall add up what each line of a goal cost, and by then the sessions
are gone. Nothing adds it up yet. The garbage collector removes a session only when each of its days
stands here with the same tokens.
"""

import collections
import datetime
import json

from sessions import Tokens

import factory_settings
import safe_write

NAME = "session-days.jsonl"
WORK, RUNNING = "work", "running the factory"
# A count of tokens can be above the limit that NUMBER has, so whole() judges it.
USED = {"model": str, "effort?": str, "tokens": {str: object}}
ROW = {
    "session": str,
    "root": str,
    "vendor": str,
    "part": str,
    "job?": str,
    "first": str,
    "last": str,
    "used": [USED],
}
FORM = {"day": str, "project": str, "sessions": [ROW]}


def added(every):
    """Return the sum of some tokens, kind by kind."""
    return Tokens(*map(sum, zip(*every, strict=True))) if every else Tokens(0, 0, 0, 0, 0)


def used(steps):
    """Return the tokens of some steps by model and effort."""
    groups = collections.defaultdict(list)
    for step in steps:
        groups[step.model, step.effort].append(step.tokens)
    return [
        {"model": model}
        | ({"effort": effort} if effort else {})
        | {"tokens": added(every)._asdict()}
        for (model, effort), every in sorted(groups.items())
    ]


def row_of(session, place, steps, jobs):
    """Return the row of one session on one day. `jobs` finds the number of a job in a branch."""
    found = jobs.search(session.branch) if jobs else None
    times = sorted(step.at for step in steps)
    return {
        "session": session.number,
        "root": session.root,
        "vendor": session.vendor,
        "part": RUNNING if place.running else WORK,
        **({"job": found[1]} if found and found.groups() else {}),
        "first": times[0],
        "last": times[-1],
        "used": used(steps),
    }


def lines(found, places, wanted, jobs):
    """Return the line of each wanted (day, project). `jobs` has the pattern of each project."""
    made = {key: {"day": key[0], "project": key[1], "sessions": []} for key in wanted}
    for session, place in zip(found, places, strict=True):
        days = collections.defaultdict(list)
        for step in session.steps.values():
            days[step.day].append(step)
        for day, steps in sorted(days.items()):
            if line := made.get((day, place.project)):
                line["sessions"].append(row_of(session, place, steps, jobs.get(place.project)))
    return made


def tokens(row):
    """Return the tokens of a kept session, by model, kind by kind."""
    groups = collections.defaultdict(list)
    for part in row["used"]:
        groups[part["model"]].append(Tokens(**part["tokens"]))
    return {model: added(every) for model, every in groups.items()}


def whole(line):
    """Return whether each session of a line names each kind of tokens with a whole number."""
    every = [part["tokens"] for row in line["sessions"] for part in row["used"]]
    return all(
        set(one) == set(Tokens._fields) and all(type(n) is int and n >= 0 for n in one.values())
        for one in every
    )


def read(file):
    """Return the kept lines by day and project. A file with one wrong line is refused."""
    kept = {}
    try:
        text = file.read_text(encoding="utf-8")
    except FileNotFoundError:
        return kept
    for number, said in enumerate(text.splitlines(), 1):
        try:
            line = json.loads(said)
            wrong = next(factory_settings.faults(line, FORM), None)
            if not wrong:
                datetime.date.fromisoformat(line["day"])
                wrong = None if whole(line) else "tokens must be whole numbers of each kind"
        except (ValueError, KeyError) as error:
            wrong = error
        if wrong or (line["day"], line["project"]) in kept:
            raise factory_settings.Refused(
                f"REFUSED: the kept sessions in {file} cannot be read, and nothing was changed: "
                f"line {number}: {wrong or 'the same day stands there twice'}"
            )
        kept[line["day"], line["project"]] = line
    return kept


def add(file, rows):
    """Add lines in one step. The caller holds the lock since it read the file."""
    with safe_write.change(file) as kept:
        kept.text += "".join(json.dumps(row) + "\n" for row in rows)
