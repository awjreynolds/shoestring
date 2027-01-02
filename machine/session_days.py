"""Keep what each session used on each whole day, in one file in the folder of the build queue.

cost.py calls this under its lock, for the days and projects that cost_days.py keeps too. Each line
of session-days.jsonl is one day of one project, with a short row for each session: its project,
the number of its job, vendor, model, effort, tokens by kind, first and last time. It holds no text
of a session and no path, and no line is ever changed. `left_out` counts sessions whose numbers made
no sense.

Why it is kept: a later release shall add up what each line of a goal cost, and by then the sessions
are gone. Nothing adds it up yet.
"""

import collections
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
FORM = {"day": str, "project": str, "sessions": [ROW], "left_out?": factory_settings.NUMBER}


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
        **({"job": found[1]} if found and found.groups() and found[1] else {}),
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


def good(line):
    """Return whether a line has its form, with a whole number for each kind of tokens."""
    if not isinstance(line, dict) or any(factory_settings.faults(line, FORM)):
        return False
    every = [part["tokens"] for row in line["sessions"] for part in row["used"]]
    return all(
        set(one) == set(Tokens._fields) and all(type(n) is int and n >= 0 for n in one.values())
        for one in every
    )


def read(file):
    """Return the day and project of each kept line.

    A line that is wrong counts as not there, so its day is counted again while its logs are left.
    """
    kept = set()
    for said in file.read_text(errors="replace").splitlines() if file.exists() else ():
        try:
            line = json.loads(said)
        except ValueError:
            continue
        if good(line):
            kept.add((line["day"], line["project"]))
    return kept


def add(file, rows):
    """Add lines. Only what can be read again is written. After half a line a new one begins."""
    for row in rows:
        sound = [one for one in row["sessions"] if good(row | {"sessions": [one]})]
        lost = len(row["sessions"]) - len(sound)
        row = row | {"sessions": sound} | ({"left_out": lost} if lost else {})
        safe_write.append(file, json.dumps(row))
