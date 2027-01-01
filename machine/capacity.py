"""Say who holds the build slots, who waits and who borrows, or let one project go first.

usage: python3 capacity.py [--settings FILE] status [--json]
       python3 capacity.py [--settings FILE] first NAME | --none
FILE names the projects and their shares. Without it:
~/.config/shoestring-factory/machine.toml.
status: at most 12 lines for a person, or the same facts as JSON.
first: from the next free slot on, this project goes before the others, or none does. It changes the
one line `first` of FILE. Nothing that runs is stopped, and nothing is started again.
"""

import json
import os
import re
import subprocess
import sys
import tempfile
import time
import tomllib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import keeper
import shares
from shares import OTHERS, Refused

import safe_write

MOST_LINES = 12
GIGABYTE = 2**30
JOB_GB = 14
MEMORY = os.sysconf("SC_PHYS_PAGES") * os.sysconf("SC_PAGE_SIZE")
ALARM_LEVEL = 25
# The upper quartile of 3,404 logged peaks was 2.4 GiB per job.
USUAL_PEAK = 24 * GIGABYTE // 10
AFTER_GROWTH = 40


def memory_left():
    """Percent of memory the system can still give."""
    level = int(subprocess.check_output(["sysctl", "-n", "kern.memorystatus_level"], timeout=1))
    if not 0 <= level <= 100:
        raise ValueError(f"the system says {level}% of the memory is free")
    return level


def required_level(jobs, limit, memory):
    """Count the incoming job once, with no group yet. Never credit one job for another's growth."""
    peak = min(USUAL_PEAK, limit)
    growth = 0
    for row in jobs:
        used = keeper.group_memory(row["group"]) if "group" in row else 0
        growth += max(0, peak - used)
    full = ALARM_LEVEL + (100 * limit + memory - 1) // memory
    return max(full, AFTER_GROWTH + (100 * growth + memory - 1) // memory)


def blocked(folder, queue, running, waiting, closed):
    """Explain a free slot with a queue. Closed gates already have their own lines."""
    if closed or not waiting or len(running) >= queue["slots"]:
        return ""
    if shares.alive(folder / "turn"):
        return "Free slot waiting for the current reservation to finish"
    if os.path.lexists(folder / "QUIET"):
        return "Free slot reserved for the measurement in QUIET"
    if all(row["project"] == OTHERS for row in waiting) and any(
        row.get("project") == OTHERS for row in running
    ):
        return "Jobs outside listed projects already hold their one slot"
    limit = queue.get("job_gb", JOB_GB) * GIGABYTE
    try:
        needed = required_level([*running, {}], limit, MEMORY)
        level = memory_left()
    except (OSError, ValueError, subprocess.SubprocessError):
        return "Free slot waiting for a valid memory reading"
    if level < needed:
        return f"Free slot waiting for memory: {level}% free, need {needed}%"
    return ""


def members(group):
    """Return the name and the number of each process of a group."""
    said = subprocess.check_output(["ps", "-axo", "pgid=,pid=,comm="], text=True, timeout=10)
    rows = [row.split(None, 2) for row in said.splitlines()]
    return [f"{os.path.basename(row[2])} {row[1]}" for row in rows if row[0] == str(group)]


def left_text(row):
    names = row["processes"]
    more = f" and {len(names) - 2} more" if len(names) > 2 else ""
    return f"slot {row['slot']} by {', '.join(names[:2])}{more}"


def facts(settings, now):
    """Return who holds which slot, who waits and who borrows, as plain data."""
    folder, share = Path(settings["queue"]["folder"]), shares.shares(settings)
    running = [{"slot": slot} | row for slot, row in shares.holders(folder, share).items()]
    for row in running:
        if row.get("left"):
            row["processes"] = members(row["group"])
    waiting = [
        {"project": ticket.project, "folder": ticket.folder, "since": ticket.since / 10**9}
        for ticket in shares.line(folder, share)
    ]
    held, wait = shares.held_by(running), shares.held_by(waiting)
    closed = shares.closed_gates(folder)
    return {
        "at": now,
        "first": settings.get("first", ""),
        "slots": settings["queue"]["slots"],
        "closed": closed,
        "blocked": blocked(folder, settings["queue"], running, waiting, closed),
        "warnings": settings.get("warnings", []),
        "projects": [
            {
                "name": name,
                "share": share.get(name, 0),
                "held": held[name],
                "borrowed": max(0, held[name] - share.get(name, 0)),
                "waiting": wait[name],
            }
            for name in [*share, OTHERS]
        ],
        "running": running,
        "waiting": waiting,
    }


def project_line(told, project):
    """Return the line of one project: its slots and its waiting jobs."""
    name = project["name"]
    slots = [
        f"{row['slot']} {os.path.basename(row['folder'])[:24]}"
        for row in told["running"]
        if row.get("project") == name
    ]
    text = f"{name}: goes first, " if name == told["first"] else f"{name}: "
    text += f"holds {project['held']}, share {project['share']}"
    text += f", borrows {project['borrowed']}" if project["borrowed"] else ""
    text += f" (slots {', '.join(slots)})" if slots else ""
    since = [row["since"] for row in told["waiting"] if row["project"] == name]
    if since:
        oldest = (told["at"] - min(since)) / 60
        text += f"; {len(since)} waiting, the oldest for {oldest:.0f} min"
    return text


def table(told):
    """Return at most MOST_LINES lines. Projects without a line are counted in the last one."""
    clock = time.strftime("%d %b %H:%M", time.localtime(told["at"]))
    held, waiting = len(told["running"]), len(told["waiting"])
    lines = [f"{clock}: {held} of {told['slots']} slots held, {waiting} jobs waiting"]
    lines += [f"{gate}: nothing new starts" for gate in told["closed"]]
    if told["blocked"]:
        lines.append(told["blocked"])
    if told["warnings"]:
        lines.append(f"warning: {'; '.join(told['warnings'])}")
    if left := [left_text(row) for row in told["running"] if row.get("left")]:
        lines.append(f"left behind by a job whose queue program has ended: {', '.join(left)}")
    old = [str(row["slot"]) for row in told["running"] if "project" not in row]
    if old:
        lines.append(f"held slots with no project recorded: {', '.join(old)}")
    projects, room = told["projects"], MOST_LINES - len(lines)
    if len(projects) > room:
        projects = sorted(
            projects,
            key=lambda row: (row["name"] != told["first"], not row["held"], not row["waiting"]),
        )
        projects, left = projects[: room - 1], projects[room - 1 :]
        jobs = sum(row["waiting"] for row in left)
        more = [f"{len(left)} more projects hold nothing, {jobs} of their jobs waiting"]
    else:
        more = []
    return "\n".join([*lines, *(project_line(told, project) for project in projects), *more])


def with_first(text, name):
    """Return the settings with this project as the first, or with none. Only its line changes."""
    row = f'first = "{name}"\n' if name else ""
    top = re.search(r"^\s*\[|\Z", text, re.MULTILINE).start()
    old = re.search(r"^first\s*=.*\n?", text[:top], re.MULTILINE)
    return text[: old.start()] + row + text[old.end() :] if old else row + text


def let_first(file, name):
    """Write which project goes first. No other change of the settings is lost.

    Raises:
        Refused: The file cannot be read or changed, or the list has no such project.
    """
    if not Path(file).is_file():
        raise Refused(f"REFUSED: cannot read the settings {file}: there is no such file")
    try:
        with safe_write.change(file) as draft:
            draft.text = accepted(Path(os.path.realpath(file)), name)
    except OSError as error:
        raise Refused(f"REFUSED: cannot change the settings {file}: {error}") from error


def accepted(file, name):
    """Return the settings with this project as the first, after the queue has accepted them."""
    try:
        text = file.read_text(encoding="utf-8")
        before = tomllib.loads(text)
    except (OSError, ValueError) as error:
        raise Refused(f"REFUSED: cannot read the settings {file}: {error}") from error
    changed = with_first(text, name)
    with tempfile.TemporaryDirectory(prefix=".first-", dir=file.parent) as folder:
        new = Path(folder) / file.name
        new.write_text(changed, encoding="utf-8")  # direct write: a try that only the queue reads
        try:
            taken = shares.read(new).get("first", "")
        except Refused as error:
            raise Refused(str(error).replace(str(new), str(file))) from error
    if taken != name:
        raise Refused(f"REFUSED: the entry of {name} in {file} is wrong, see: status")
    after = tomllib.loads(changed)
    if before | {"first": name} != after | {"first": after.get("first", "")}:
        raise Refused(f"REFUSED: cannot find the line `first` in {file}. Change it by hand")
    return changed


def main():
    file = shares.named(sys.argv)
    if len(sys.argv) == 3 and sys.argv[1] == "first" and sys.argv[2]:
        name = "" if sys.argv[2] == "--none" else sys.argv[2]
        let_first(file, name)
        print(f"{name or 'No project'} goes first from the next free slot on. Nothing is stopped.")
        return
    if sys.argv[1:] not in (["status"], ["status", "--json"]):
        sys.exit(__doc__)
    told = facts(shares.read(file), time.time())
    print(json.dumps(told) if "--json" in sys.argv else table(told))


if __name__ == "__main__":
    main()
