"""Keep what each whole day cost, in one file in the folder of the build queue.

cost.py calls this under its lock. Each line of cost-days.jsonl is one row, and no row is ever
changed: one opens a day and names the projects of then, one holds the day of a project, and one
holds what the day cost outside every project. A row that is missing in an opened day could not be
counted yet. All rows of a run appear in the file at the same moment, or none does.
"""

import datetime
import json
from typing import NamedTuple

import factory_settings
import safe_write

NAME = "cost-days.jsonl"
NUMBER = factory_settings.NUMBER
# Tokens without a price are kept in millions, by model. Files that could not be read, by reason.
REST = {"unpriced": {str: NUMBER}, "unread": {str: [str]}}
OPENED = {"day": str, "projects": [str]}
# Reviews and approvals that were not recorded are absent.
SHARE = {
    "day": str,
    "project": str,
    "dollars": {"Claude": NUMBER, "Codex": NUMBER, "running": NUMBER},
    "merged": NUMBER,
    "reviews?": NUMBER,
    "faulty?": NUMBER,
    "red?": NUMBER,
    **REST,
}
# The dollars of each session, by the reason why it is in no project.
NOBODY = {"day": str, "nobody": {str: {str: NUMBER}}, **REST}


class Kept(NamedTuple):
    """The projects of each opened day, and the rows by day and project. None is no project."""

    opened: dict
    rows: dict


def fault(row, kept):
    """Return what is wrong with a row after those before it, or nothing."""
    if not isinstance(row, dict):
        return "it is no table"
    form = OPENED if "projects" in row else SHARE if "project" in row else NOBODY
    for one in factory_settings.faults(row, form):
        return one
    datetime.date.fromisoformat(row["day"])
    if form is not OPENED and row["day"] not in kept.opened:
        return f"no line before it opens the day {row['day']}"
    if row["day"] in kept.opened if form is OPENED else place(row) in kept.rows:
        return f"the same day stands there twice: {row['day']}"
    return None


def place(row):
    return row["day"], row.get("project")


def read(file):
    """Return the kept rows. A file with one wrong line is refused, and stays as it is."""
    kept = Kept({}, {})
    try:
        text = file.read_text(encoding="utf-8")
    except FileNotFoundError:
        return kept
    except (OSError, ValueError) as error:
        raise refused(file, error) from error
    if not text.endswith("\n"):
        raise refused(file, "its last line is not whole")
    for number, line in enumerate(text.splitlines(), 1):
        try:
            row = json.loads(line)
            wrong = fault(row, kept)
        except ValueError as error:
            wrong = error
        if wrong:
            raise refused(file, f"line {number}: {wrong}")
        if "projects" in row:
            kept.opened[row["day"]] = row["projects"]
        else:
            kept.rows[place(row)] = row
    return kept


def refused(file, why):
    return factory_settings.Refused(
        f"REFUSED: the kept days in {file} cannot be read, and nothing was changed: {why}"
    )


def due(kept, names, yesterday):
    """Return what is to be counted: by day the projects, and None for what is in no project.

    Without a kept day that is yesterday. Else it is each day after the last one, and what is
    missing in an earlier one.
    """
    last = datetime.date.fromisoformat(max(kept.opened)) if kept.opened else None
    new = (yesterday - last).days if last else 1
    later = [str(yesterday - datetime.timedelta(days=n)) for n in reversed(range(new))]
    found = {}
    for day in [*sorted(kept.opened), *later]:
        then = [name for name in kept.opened.get(day, names) if name in names]
        missing = [name for name in (*then, None) if (day, name) not in kept.rows]
        if missing:
            found[day] = missing
    return found


def add(file, rows):
    """Add rows in one step. The caller holds the lock since it read the file."""
    with safe_write.change(file) as kept:
        kept.text += "".join(json.dumps(row) + "\n" for row in rows)
