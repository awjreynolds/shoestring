"""Show what waits for the user and what every project of this machine works on. No model is asked.

usage: python3 -B overview.py
First what waits for the user, by the inbox (inbox.py), then each project: its workstreams, which
are the numbered items of the order in its roadmap, with the jobs that run, wait for a merge or come
next.
What cannot be read is named, and the rest still prints. The settings of a project name its roadmap:
  [roadmap]
  file = "ROADMAP.md"           in the repository, read from the release branch
  heading = "What comes next"   the order stands under it
It writes only the time of each call, in `overview-calls` beside the settings of the machine.
"""

import concurrent.futures
import datetime
import json
import re
import sys
import textwrap
from pathlib import Path

import checkout
import factory_settings
import inbox
import project_list
import safe_write
import start
from factory_settings import OTHERS, PLACE
from orchestrator import kit

sys.path.append(str(Path(__file__).resolve().parent / "loop"))
import job_rows

WIDTH, SECONDS, CALLS = 60, 10, "overview-calls"
# So many rows of each kind that stand under no workstream.
MOST = 5
NOW, HANDED, NEXT, HELD, LOOSE = "now", "handed over", "next", "next, held:", "no job found:"
FORM = {
    "repository": str,
    "checkout": PLACE,
    "paths": {"folder": PLACE, OTHERS: str},
    "threads": {"word": str, OTHERS: str},
    "train": {"work": str, "release?": str, OTHERS: str},
    "roadmap?": {"file": str, "heading": str},
}
JOB = {"title": str, "branch": str, "base": str}
REQUEST = {"number": int, "title": str, "headRefName": str, "isDraft": bool}
REQUEST["isCrossRepository"] = bool
# The name of an item: its bold beginning, or else its first sentence.
NAME = re.compile(r"\*\*(.+?)\*\*|(.*?)(?:\. |$)")
FAULTS = (OSError, ValueError, TypeError, KeyError, factory_settings.Refused, kit.Silent)


def said(settings, *command):
    return kit.said(*command, where=settings["checkout"], seconds=SECONDS)


def key(name):
    """Return what is equal for two ways to write the name of a workstream."""
    return " ".join(str(name).split()).strip(" .:").casefold()


def workstreams(settings, _bad):
    """Return the name of each numbered item of the order in the roadmap. An unclear one fails."""
    if "roadmap" not in settings:
        raise ValueError("no roadmap named in the settings")
    file, heading = settings["roadmap"]["file"], settings["roadmap"]["heading"]
    branch = f"origin/{settings['train'].get('release') or settings['train']['work']}"
    text = said(settings, "git", "show", f"{branch}:{file}")
    found = list(re.finditer(rf"^(#+) +{re.escape(heading)} *$", text, re.MULTILINE))
    if len(found) != 1:
        raise ValueError(f"{file} has {len(found) or 'no'} headings {heading!r}, not one")
    part = re.split(rf"(?m)^#{{1,{len(found[0][1])}}} ", text[found[0].end() :])[0]
    items = map(str.strip, re.findall(r"^\d+\.(?!\S)(.*)$", part, re.MULTILINE))
    names = [(one[1] or one[2]).strip(" .:") for one in map(NAME.match, items)]
    if not names or "" in names or len(set(map(key, names))) < len(names):
        raise ValueError(f"unclear, {file} has no item, one without a name, or one twice")
    return names


def started(settings, _bad):
    """Return the thread of each job that was started."""
    entries = kit.load(Path(settings["paths"]["folder"], "dispatched.json"))
    return {number: job_rows.thread_of(entry) for number, entry in entries.items()}


def queue(settings, bad):
    """Return the good rows of the queue by their number."""
    file = Path(settings["paths"]["folder"], "queue.json")
    if not file.exists():
        raise ValueError("no list on file")
    rows = kit.load(file, list)
    for row in job_rows.numbered(rows):
        # The dispatcher starts a job with the base null from the work branch.
        row["base"] = "" if row.get("base", 0) is None else row.get("base")
    return {row["num"]: row for row in good(rows, JOB, "job {num} of the queue", bad)}


def good(rows, form, who, bad):
    """Return the rows with each field of the form, and name the others in `bad`."""
    if not isinstance(rows, list):
        raise TypeError("no list")
    found = []
    for row in rows:
        try:
            kit.check_row(row, form, who.format_map(row))
            found.append(row)
        except kit.Silent as error:
            bad.append(str(error))
    return found


def threads(settings, bad):
    """Return each thread that T3 lists for the project."""

    def ask(*words):
        return json.loads(said(settings, "t3", "thread", *words, "--json"))

    rows = job_rows.project_threads(settings, ask, learn=False)
    return good(rows, {"threadId": str, "title": str, "status": str}, "a thread of T3", bad)


def requests(settings, bad):
    """Return the open requests on GitHub."""
    command = ["gh", "pr", "list", "-L", "1000", "--json", ",".join(REQUEST), "-R"]
    rows = json.loads(said(settings, *command, settings["repository"]))
    return good(rows, REQUEST, "a request on GitHub", bad)


READERS = {
    "workstreams": (workstreams, "workstreams"),
    "started": (started, "next is not known"),
    "queue": (queue, "next"),
    "threads": (threads, "what runs is not known, T3 gives no answer"),
    "requests": (requests, "what waits for a merge is not known, GitHub gives no answer"),
}


def facts(project):
    """Read one project. What fails is named in `missing`, and the rest is there."""
    standing = {}
    one = {
        "name": project.name,
        "state": start.facts(project, standing),
        "unknown": set(READERS),
        "standing": standing,
    }
    one |= {"word": "", "started": {}, "queue": {}}
    one |= {name: [] for name in ("missing", "workstreams", "threads", "requests")}
    if project.why:
        return one
    try:
        settings = factory_settings.read(project.settings, FORM)
    except factory_settings.Refused as error:
        return one | {"missing": [project_list.reason(error)]}
    one["repository"] = settings["repository"]
    one["word"] = settings["threads"]["word"]
    for name, (read, without) in READERS.items():
        bad = []
        try:
            one[name] = read(settings, bad)
        except FAULTS as error:
            bad = [f"{without}: {project_list.reason(error)}"]
        one["missing"] += bad[:2] + [f"and {len(bad) - 2} more like these"] * (len(bad) > 2)
        if not bad:
            one["unknown"].remove(name)
    return one


def of_branch(own):
    """Return the numbers of the open requests from a branch of the project."""
    names = ", ".join(f"#{row['number']}{' draft' * row['isDraft']}" for row in own)
    return f"({names}) " * bool(own)


def entries(one):
    """Keep job identity, title, workstream and matching requests together for both views."""
    word, rows = one["word"], one["queue"]
    numbers = {row["threadId"]: job_rows.job_of(row["title"], word) for row in one["threads"]}
    numbers |= {thread: number for number, thread in one["started"].items() if thread in numbers}
    begun = {*one["started"], *numbers.values()}
    live = [row for row in one["threads"] if job_rows.works(row)]
    runs = {numbers[row["threadId"]]: row["title"] for row in live if numbers[row["threadId"]]}
    found = []
    for number in [*rows, *(number for number in runs if number not in rows)]:
        row = rows.get(number, {"title": runs.get(number), "branch": None})
        pulls = [
            pr
            for pr in one["requests"]
            if pr["headRefName"] == row["branch"] and not pr["isCrossRepository"]
        ]
        kind = NOW if number in runs else HANDED if pulls else ""
        if not kind and number not in begun and "started" not in one["unknown"]:
            kind = HELD if job_rows.held(row) else NEXT
        title = row["title"].removeprefix(f"{word} {number}: ")
        found.append((kind, number, title, key(row.get("workstream", "")), pulls))
    found += [
        (LOOSE, "", f"thread {row['title']}", "", [])
        for row in live
        if not numbers[row["threadId"]]
    ]
    branches = {job["branch"] for job in rows.values()}
    found += [
        (LOOSE, "", "", "", [row])
        for row in one["requests"]
        if row["isCrossRepository"] or row["headRefName"] not in branches
    ]
    return [entry for entry in found if entry[0]]


def jobs(one):
    """Return the kind, text and workstream of all that is not over, the held jobs last."""
    found = []
    for kind, number, title, stream, pulls in entries(one):
        if number:
            title = f"{number} {of_branch(pulls)}{title}"
        elif pulls:
            row = pulls[0]
            title = f"{'draft ' * row['isDraft']}request #{row['number']} {row['title']}"
        found.append((kind, title, stream))
    return sorted(found, key=lambda job: job[0] == HELD)


def cut(text, indent=1):
    return " " * indent + project_list.short(text, WIDTH - indent)


def placed(project, name):
    """Give a workstream with its project in front. Only the workstream is cut, at a word."""
    head = f" {project_list.short(project, WIDTH)} : "
    return head + textwrap.shorten(name, max(2, WIDTH - len(head)), placeholder=" …")


def wrapped(text):
    """Give a text in at most three lines, cut at a word."""
    return textwrap.wrap(
        project_list.short(text, len(text)), WIDTH, initial_indent=" ", subsequent_indent="   ",
        max_lines=3, placeholder=" …",
    )  # fmt: skip


def listed(rows, most, indent=3):
    """Give the first rows and the count of the others."""
    yield from (cut(row, indent) for row in rows[:most])
    if len(rows) > most:
        yield cut(f"and {len(rows) - most} more", indent)


def work(found, most):
    """Give the lines of some jobs: what runs, what waits for a merge, and what comes next."""
    for kinds, limit in (((NOW,), most), ((HANDED,), most), ((NEXT, HELD), 1), ((LOOSE,), MOST)):
        rows = [
            text if kind == HANDED else f"{kind} {text}" for kind, text, _ in found if kind in kinds
        ]
        if handed := kinds == (HANDED,) and bool(rows):
            yield cut("handed over, not merged:", 3)
        yield from listed(rows, limit, 5 if handed else 3)


def waiting(projects):
    """Give what the inbox says, and each old list that nobody reads any more."""
    try:
        count, *rest = inbox.listed(most=1)
        yield count
        for line in rest:
            yield from wrapped(line)
    except (factory_settings.Refused, OSError) as error:
        yield "WAITS FOR YOU: unknown"
        yield from wrapped(project_list.reason(error))
        return
    for one in projects:
        try:
            found = [] if one.why else inbox.leftover(one)
        except OSError as error:
            found = [f"decisions.md cannot be read: {project_list.reason(error)}"]
        for text in found:
            yield from wrapped(f"{one.name}: {text}")


def shown(one):
    """Give the lines of one project."""
    state, name, unknown, found = one["state"], one["name"], one["unknown"], jobs(one)
    count = sum(map(job_rows.works, one["threads"]))
    text = "" if "threads" in unknown else f", threads at work: {count}"
    yield ""
    yield cut(f"{name.upper()} {state['state']}{text}", 0)
    for text in [*([state["why"]] if "why" in state else []), *one["missing"]]:
        yield from wrapped(text)
    for item in one["workstreams"]:
        yield placed(name, item)
        yield from work([job for job in found if job[2] == key(item)], 2)
    names, kinds = set(map(key, one["workstreams"])), {job[0] for job in found}
    if others := [job for job in found if job[2] not in names]:
        yield cut(f"NOT PLACED: {len(others)}")
        yield from work(others, MOST)
    if "threads" not in unknown and not count:
        yield cut("now: nothing")
    if not unknown & {"queue", "started"} and not kinds & {NEXT, HELD}:
        yield cut("next: nothing in the queue")


def main():
    if len(sys.argv) > 1:
        sys.exit(__doc__)
    checkout.no_open_move()
    file, now = project_list.place(None), datetime.datetime.now()
    if not file.parent.is_dir():
        sys.exit(f"not set up yet: {start.SETUP}")
    projects = project_list.read(file)
    with concurrent.futures.ThreadPoolExecutor(max(1, len(projects))) as side:
        told = list(side.map(facts, projects))
    first = next((f" {one.name} goes first." for one in projects if one.first), "")
    lines = [cut(f"Overview, {now:%a} {now.day} {now:%b %H:%M}.{first}", 0), ""]
    lines += waiting(projects)
    for one in told:
        lines += shown(one)
    try:
        safe_write.append(file.parent / CALLS, f"{now:%Y-%m-%d %H:%M}")
    except OSError as error:
        lines += ["", *wrapped(f"this call is not counted: {error}")]
    print("\n".join(lines))


if __name__ == "__main__":
    main()
