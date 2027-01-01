"""The settings of the machine, the project of a folder, and whose turn it is.

A share is a guarantee, not a ceiling. What a project does not use, the others may borrow. The
project that holds less than its share and waits gets the next free slot. Nothing is stopped.
A share can be zero. Such projects together take part as if they had one slot.
The settings may name one project that goes first. Each other project then keeps one slot.
"""

import collections
import fcntl
import json
import math
import os
import re
import subprocess
import sys
import time
from pathlib import Path
from typing import NamedTuple

sys.path.append(str(Path(__file__).resolve().parent.parent))
import factory_settings
from factory_settings import Refused

# Only the tests set it.
VARIABLE = "FACTORY_MACHINE"
# Outside every checkout, so no push carries it and no update touches it.
PLACE = "~/.config/shoestring-factory/machine.toml"
# The name of all folders that belong to no listed project, together.
OTHERS = "others"
# About four commands fill the fast cores. More slots let short commands pass beside long ones, and
# each one slows the others down. setup_kit/mac.py repeats the number for the old Python of Apple.
MOST_SLOTS = 10
GATES = ("CLOSED", "CLOSED-FOR-WORK", "CLOSED-FOR-MEMORY")
# What the memory alarm tells. loop/watch.py repeats the names.
HELD, GROWTH = "MEMORY-NOTICE", "MEMORY-GROWTH"
GIT = ("git", "rev-parse", "--path-format=absolute", "--git-common-dir")
SECONDS, TRIES = 5, 3
READ = ("alarm", "first", "github", "queue")
FORM = {
    "first?": str,
    "queue": {
        "folder": str,
        "slots": factory_settings.NUMBER,
        "job_gb?": factory_settings.NUMBER,
    },
}
ENTRY = {"name": str, "checkout": str, "slots": factory_settings.NUMBER, "settings?": str}


class Slow(Exception):
    """Git gave no answer in time, so nobody knows whose a folder is."""


class Ticket(NamedTuple):
    """A waiting job. `name` sorts as the line does: jobs named in FIRST, then the oldest."""

    name: str
    project: str | None
    folder: str = ""

    @property
    def since(self):
        """When the job came, in nanoseconds."""
        return int(self.name.partition("-")[0])


def named(words):
    """Return the settings file: the word after --settings, else the variable, else PLACE.

    Only the first word counts, and it is taken out. A later one belongs to the command.
    """
    name = os.environ.get(VARIABLE) or os.path.expanduser(PLACE)
    if words[1:2] == ["--settings"]:
        name = words[2] if len(words) > 2 else ""
        del words[1:3]
    if not name:
        raise Refused("REFUSED: --settings names no file")
    return Path(os.path.abspath(name))


def name_fault(name):
    good = re.fullmatch(r"[a-z0-9][a-z0-9-]{0,19}", name) and name != OTHERS
    return "" if good else f"the name {name!r} must be 1 to 20 of a-z, 0-9 and -, not {OTHERS!r}"


def entry(row, place):
    """Return one project of the list with every key, and in `fault` what is wrong with it.

    A wrong value becomes an empty text or a share of 0, so it harms no other project.
    """
    wrong = list(factory_settings.faults(row, ENTRY, f"projects[{place}]"))
    row = row if isinstance(row, dict) else {}
    texts = {key: row.get(key) for key in ("name", "checkout", "settings")}
    texts = {key: text if isinstance(text, str) else "" for key, text in texts.items()}
    slots = row.get("slots")
    if texts["name"] and (fault := name_fault(texts["name"])):
        wrong.append(fault)
    if texts["checkout"] and not (
        os.path.isabs(texts["checkout"]) and "\0" not in texts["checkout"]
    ):
        wrong.append(f"{texts['checkout']!r} must be a full path")
        texts["checkout"] = ""
    if type(slots) is float:
        wrong.append(f"projects[{place}].slots must be a whole number from 0")
    whole = type(slots) is int and slots >= 0
    return {**texts, "slots": slots if whole else 0, "fault": "; ".join(wrong)}


def entries(settings):
    """Return all projects of the list, also those with a fault."""
    rows = settings.get("projects", [])
    rows = rows if isinstance(rows, list) else []
    return [entry(row, place) for place, row in enumerate(rows, 1)]


def usable(row):
    """Whether the queue can tell the folders and the share of this project."""
    return bool(row["checkout"]) and not name_fault(row["name"])


def first_fault(name, rows):
    """Say why nobody knows which project goes first. The order in the file must not decide."""
    count = sum(row["name"] == name for row in rows)
    if not count:
        return f"first names {name!r}, which is no project of its list"
    return f"{name!r} stands there {count} times, and it goes first" if count > 1 else ""


def wrong_numbers(settings):
    """Say which numbers cannot be kept: shares are promises, so together they fit the total."""
    total, promised = settings["queue"]["slots"], sum(shares(settings).values())
    if type(total) is not int or not 1 <= total <= MOST_SLOTS:
        yield f"queue.slots must be a whole number from 1 to {MOST_SLOTS}"
    elif promised > total:
        yield f"the shares are {promised} slots together, and there are {total}"
    size = settings["queue"].get("job_gb", 1)
    if type(size) is not int or size < 1:
        yield "queue.job_gb must be a whole number from 1"


def wrong_list(settings, listed):
    """Say what makes the whole file unclear, not one project of it."""
    if not isinstance(listed, list):
        yield "projects must be a list"
    for table in settings.keys() - {*READ, "projects", "entries", "warnings"}:
        yield f"unknown table: {table}"
    if "first" in settings and (fault := first_fault(settings["first"], settings["entries"])):
        yield fault
    names = {row["name"] for row in settings["projects"]}
    checkouts = {os.path.realpath(row["checkout"]) for row in settings["projects"]}
    if min(len(names), len(checkouts)) < len(settings["projects"]):
        yield "two projects have the same name or checkout"
    if not os.path.isabs(settings["queue"]["folder"]):
        yield f"{settings['queue']['folder']} must be a full path"


def github_fault(settings):
    """Say what is wrong with the table [github], or return an empty text.

    The table belongs to the program for GitHub's machines, so a fault in it holds no build.
    """
    table = settings.get("github", {"machines": 2})
    number = table.get("machines") if isinstance(table, dict) else None
    if type(number) is int and number >= 2:
        return ""
    return "github.machines must be a whole number from 2. Builds go on"


def read(file):
    """Return the settings of the machine, or raise Refused with all that makes them unclear.

    `projects` holds the projects that the queue can use, `entries` all of the list. What is wrong
    with one of them stands in `warnings` and holds nobody else. A new machine has no project yet.
    """
    return checked(factory_settings.read(file, {}), file)


def checked(settings, file):
    """Apply the same queue rules to a setup preview and to a file on disk."""
    if wrong := sorted(factory_settings.faults(settings, FORM)):
        raise Refused(f"REFUSED: the settings {file} are refused: {'; '.join(wrong)}")
    listed, rows = settings.get("projects", []), entries(settings)
    faults = [f"{row['name'] or 'a project'}: {row['fault']}" for row in rows if row["fault"]]
    faults += [fault for fault in [github_fault(settings)] if fault]
    good = [row for row in rows if usable(row)]
    settings |= {"projects": good, "entries": rows, "warnings": faults}
    if wrong := [*wrong_numbers(settings), *wrong_list(settings, listed)]:
        raise Refused(f"REFUSED: the settings {file} are refused: {'; '.join(wrong)}")
    if settings.get("first", "") not in ["", *(row["name"] for row in good)]:
        faults.append(f"{settings.pop('first')} does not go first, because its entry is wrong")
    return settings


def settings_fault(path):
    """Say what is wrong with the path of the settings of one project, or return an empty text."""
    if not path:
        return "the list names no settings file for it"
    if not os.path.isabs(path):
        return f"{path} must be a full path"
    return "" if os.path.isfile(path) else f"there is no settings file {path}"


def projects(file):
    """Return the list of projects for other programs, in the order of the file.

    A project stays in the list after its end, and the list does not say which ones work.

    Args:
        file: The settings of the machine, as `named` returns it.

    Returns:
        One table for each project: `name`, `checkout`, `slots`, `settings` and `fault`, what is
        wrong with it. A wrong text is empty and a wrong share is 0.

    Raises:
        Refused: The file cannot be read, or the queue could not work with it.
    """
    rows = read(file)["entries"]
    return [row | {"fault": row["fault"] or settings_fault(row["settings"])} for row in rows]


def first(file):
    """Return the table of the project that goes first, as in `projects`, or None without one.

    It reads only the list, so it also answers when the queue has no settings yet.

    Args:
        file: The settings of the machine, as `named` returns it.

    Raises:
        Refused: The file cannot be read, or it is unclear which project goes first.
    """
    settings = factory_settings.read(file, {"first?": str})
    if "first" not in settings:
        return None
    name, rows = settings["first"], entries(settings)
    if fault := first_fault(name, rows):
        raise Refused(f"REFUSED: {file}: {fault}")
    found = next(row for row in rows if row["name"] == name)
    if not found["checkout"]:
        raise Refused(f"REFUSED: {file}: {name} has no checkout as a full path, and it goes first")
    return found


def common_folder(folder):
    """Return the folder of Git that all worktrees of a checkout share, or None without one.

    Raises:
        Slow: Git gave no answer in time.
    """
    clean = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
    try:
        done = subprocess.run(
            GIT, cwd=folder, env=clean, capture_output=True, text=True, timeout=SECONDS, check=False
        )
    except subprocess.TimeoutExpired as error:
        raise Slow(f"git gave no answer about {folder} in {SECONDS} seconds") from error
    except (OSError, ValueError):
        return None
    return os.path.realpath(done.stdout.rstrip("\n")) if done.returncode == 0 else None


def ask_project(folder, settings):
    """Return the project of a folder. A slow answer about one checkout counts only at the end."""
    own, late = common_folder(folder), None
    for project in settings["projects"]:
        try:
            if own and own == common_folder(project["checkout"]):
                return project["name"]
        except Slow as error:
            late = error
    if late:
        raise late
    return OTHERS


def project_of(folder, settings):
    """Return the name of the project that a folder belongs to, or OTHERS.

    Raises:
        Slow: Git was too slow each of TRIES times.
    """
    for left in reversed(range(TRIES)):
        try:
            return ask_project(folder, settings)
        except Slow:
            if not left:
                raise


def shares(settings):
    """Return how many slots each project is promised."""
    return {project["name"]: project["slots"] for project in settings["projects"]}


def alive(path):
    """Whether a process holds the lock on a file. The system releases it when the process ends."""
    try:
        with open(path) as handle:
            fcntl.flock(handle, fcntl.LOCK_SH | fcntl.LOCK_NB)
    except FileNotFoundError:
        return False
    except BlockingIOError:
        return True
    return False


class Alarm:
    """The files and round length shared by the queue and the setup check."""

    def __init__(self, file, settings):
        folder = Path(settings["queue"]["folder"])
        self.mark = folder.with_name("memory-round")
        self.lock = folder.with_name("memory-alarm.lock")
        self.log = folder.with_name("memory-alarm.log")
        self.file, self.table = file, settings.get("alarm", {})

    def round_seconds(self):
        """The table may name the files of the alarm, never move them."""
        rest = dict(self.table) if isinstance(self.table, dict) else {"alarm": self.table}
        seconds = rest.pop("round_seconds", 15)
        named = {"mark": str(self.mark), "lock": str(self.lock), "log": str(self.log)}
        if not rest.items() <= named.items() or type(seconds) is not int or not 1 <= seconds <= 30:
            raise Refused(
                f"REFUSED: nothing starts, the table [alarm] in {self.file} is wrong. It may hold "
                "round_seconds, a whole number from 1 to 30, and mark, lock and log "
                f"with exactly these values: {named}. Tell the lead."
            )
        return seconds

    def mark_time(self):
        """When the alarm left its last mark, in nanoseconds. 0 without a mark."""
        try:
            return self.mark.stat().st_mtime_ns
        except FileNotFoundError:
            return 0

    def fault(self):
        """A fresh mark counts only while the alarm holds its lock."""
        seconds = self.round_seconds()
        if not alive(self.lock):
            return "does not run"
        mark = self.mark_time()
        if not mark:
            return "has left no mark"
        age = (time.time_ns() - mark) / 10**9
        if age > 3 * seconds:
            return f"left its last mark {age:.0f} seconds ago"
        return "left a mark that lies in the future" if age < 0 else None


def answers(send, number):
    """Whether a process, or a group of processes, lives. A group of only ended ones does not."""
    try:
        send(number, 0)
    except OSError:
        return False
    return True


def valid_pid(number):
    return type(number) is int and 0 < number < 2**31


def written(path):
    """Return what a job wrote about itself, or an empty table when it said nothing.

    `left` says that the program of the queue has ended and processes of its job still live.
    """
    try:
        said = json.loads(path.read_text())
        if not valid_pid(said["pid"]) or ("group" in said and not valid_pid(said["group"])):
            return {}
        project, folder = said["project"], said["folder"]
        if not isinstance(project, str) or (project != OTHERS and name_fault(project)):
            return {}
        if not isinstance(folder, str) or not os.path.isabs(folder) or "\0" in folder:
            return {}
        # Tickets have no start time. A reserved slot has no group until the keeper starts it.
        if path.name.startswith("slot-"):
            since = said["since"]
            if type(since) not in (int, float) or not math.isfinite(since):
                return {}
        left = not answers(os.kill, said["pid"])
        if left and not answers(os.killpg, said["group"]):
            return {}
    except (OSError, ValueError, TypeError, KeyError, OverflowError):
        return {}
    return said | {"left": left}


def closed_gates(folder):
    """Return the names of the gate files that stand in the folder, also as a broken link."""
    found = []
    for name in GATES:
        try:
            (folder / name).lstat()
        except FileNotFoundError:
            continue
        found.append(name)
    return found


def line(folder, share):
    """Return the live jobs in the line. A job that names no project came with the old queue."""
    found = []
    for path in (folder / "line").glob("*-*"):
        if alive(path):
            said = written(path)
            project = said.get("project")
            if project is not None and project not in share:
                project = OTHERS
            found.append(Ticket(path.name, project, said.get("folder", "")))
    return sorted(found)


def holders(folder, share):
    """Return what each held slot says about its job, by the number of the slot."""
    found = {}
    for path in folder.glob("slot-*"):
        if alive(path):
            said = written(path)
            if said and said["project"] not in share:
                said["project"] = OTHERS
            found[int(path.name.partition("-")[2])] = said
    return dict(sorted(found.items()))


def held_by(rows):
    """Count rows by their project."""
    return collections.Counter(row.get("project") for row in rows)


def next_projects(waiting, held, share, first):
    """Return the listed projects of which the oldest job goes next. All arguments are by name."""
    # Together they count as one project with one slot. Without this a project with no share would
    # wait forever behind projects below theirs, and many of them would take every slot.
    poor = {project for project in share if not share[project]}
    poor -= {first} & set(waiting)
    kept = poor if any(held.get(project, 0) for project in poor) else set()
    if first in waiting:
        empty = [name for name in waiting if not held.get(name, 0) and name not in kept]
        return empty or [first]
    short = [name for name in waiting if held.get(name, 0) < share[name]]
    return short + [name for name in waiting if name in poor - kept] or waiting


def next_ticket(tickets, held, share, first=""):
    """Return the waiting job that gets the next free slot, or None when none may start.

    Every waiting job asks this with the same facts, so they agree without talking.

    Args:
        tickets: The live jobs in the line.
        held: How many slots each project holds now.
        share: The slots that each listed project is promised. It can be zero.
        first: The project that goes first, or an empty text.
    """
    line = sorted(tickets)
    if not line:
        return None
    # A job of the queue before the shares names no project. It looks only at the names in the
    # line, so it is let through when it is the first and cannot start when it is not.
    if line[0].project is None:
        return line[0]
    groups = {}
    for ticket in line:
        if ticket.project is not None:
            project = ticket.project if ticket.project in share else OTHERS
            groups.setdefault(project, []).append(ticket)
    listed = [project for project in groups if project != OTHERS]
    pool = next_projects(listed, held, share, first)
    pool = pool or ([] if held.get(OTHERS, 0) else [OTHERS])
    if not pool:
        return None
    return min((groups[project][0] for project in pool), key=lambda ticket: ticket.since)
