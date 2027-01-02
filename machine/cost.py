"""Print what a merged pull request cost at list price, for each project of this machine.

usage: python3 -B machine/cost.py [--morning SETTINGS] [DAYS]
  DAYS       how many of the kept days it shows, up to yesterday. Without it: 7
  --morning  show the report once a day for all projects, and before it what the inbox holds.
             SETTINGS is the settings file of the project that asks. A later call of the same
             day says who showed it, and when. After the report the garbage collector removes
             what the user agreed to: loop/garbage.py

Each whole day of UTC is counted once and kept in the folder of the build queue, see cost_days.py.
The report only adds up what is kept. The first run counts yesterday, and nothing before it is ever
counted. A later run counts the days since the last one, and what an earlier run could not count.
session_days.py keeps what each session used on these days.

The list of projects is that of start.py. sessions.py says which session belongs to which project,
and delegation/prices.toml what a model costs. With --morning it leaves a mark beside the days.
"""

import argparse
import collections
import concurrent.futures
import contextlib
import datetime
import fcntl
import functools
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import NamedTuple

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path[:0] = [
    str(HERE),
    str(ROOT),
    *(str(ROOT / name) for name in ("door", "loop", "delegation")),
]
import bounded
import cost_days
import own_repository
import prices
import session_days
import sessions

import factory_settings
import inbox
import project_list
import safe_write

OTHERS, PLACE = factory_settings.OTHERS, factory_settings.PLACE
OWN = {
    "repository": str,
    "paths": {"folder": PLACE, "goal": PLACE, "worktrees?": PLACE, OTHERS: str},
    "merge?": {"branch?": factory_settings.PATTERN, OTHERS: str},
}
QUEUE = {"queue": {"folder": PLACE, OTHERS: str}}
VENDORS = ("Claude", "Codex")
# GitHub gives no more rows than this for one question.
MOST = 1000
READERS = 4
NAMED = 3
NO_DATA = "no data"
NO_DATA_MEANS = f'  "{NO_DATA}" means that no record exists for that day, not zero'
# The key of these reviews among what could not be read on a kept day. A change would lose them.
NO_VERDICT = "a review begins with no verdict"
# A reason is cut here.
WIDTH = 300
REVIEW = re.compile(r".*-review(-[0-9]+)?\.md")
VERDICT = re.compile(r"VERDICT: (no faults|1 fault|[1-9][0-9]* faults)")
MERGE_LINE = re.compile(r"- (\d\d \w{3} \d\d:\d\d): NEEDS LEAD merge: (.*)")
# How merge-when-green.py ends an approval for a red check: one on GitHub, those on the merged
# result, or those after a join, in the words of handover.py on a later line of the same entry.
RED_END = re.compile(
    r"PR \d+ at [0-9a-f]+: (?:red: |red together with |"
    r"not joined with (?s:.*)REFUSED: the required checks are not green)"
)
HEAD = (
    f"{'':10}  {'Claude':>8} {'Codex':>8} {'both':>9} {'of it running':>15} {'reviews with':>13} "
    f"{'approvals':>12}\n"
    f"{'day':>10}  {'':>8} {'':>8} {'':>9} {'the factory':>15} {'faults':>13} {'ended red':>12}"
)
LIST_PRICE = (
    "List price is what the tokens would cost through the API, not what the subscriptions cost."
)
TOO_LOW = ">"
GARBAGE = ROOT / "loop/garbage.py"
REMOVE_SECONDS = 3600
MILLION = 1_000_000


class Sheet(NamedTuple):
    """What the sessions of one day used in one project, or in none."""

    # By vendor, and "running" for the part that ran the factory.
    dollars: collections.Counter
    # The tokens without a price, by model.
    unpriced: collections.Counter
    # Only in no project: the dollars of each session, by reason.
    lost: dict


class Look(NamedTuple):
    """Where the sessions of a project lie, its other facts by day, or why it has none."""

    ground: sessions.Ground | None
    facts: dict
    why: str = ""
    # Finds the number of a job in the name of its branch.
    jobs: re.Pattern | None = None


def sheet():
    lost = collections.defaultdict(collections.Counter)
    return Sheet(collections.Counter(), collections.Counter(), lost)


def real(path):
    return Path(path).resolve()


def worktrees(checkout):
    """Return each worktree of a checkout that git still knows."""
    said = bounded.git(checkout, "worktree", "list", "--porcelain")
    found = [row.removeprefix("worktree ") for row in said.splitlines() if row[:9] == "worktree "]
    return [real(one) for one in found if real(one) != real(checkout)]


def ground(one, own):
    """Return where the sessions of a project lie."""
    trees = [real(own["paths"]["worktrees"])] if "worktrees" in own["paths"] else []
    return sessions.Ground(
        one.name,
        str(real(one.settings)),
        real(one.checkout),
        (*trees, *worktrees(one.checkout)),
        sessions.programs(one.commands),
    )


def merged(repository, day):
    """Return how many pull requests were merged on a day. A cut list is refused."""
    words = ["--state", "merged", "--search", f"merged:{day}..{day}", "--limit", str(MOST)]
    command = ["gh", "pr", "list", "-R", repository, *words, "--json", "mergedAt"]
    code, out, error = bounded.ask(command, ROOT)
    if code != 0:
        raise factory_settings.Refused(f"GitHub did not answer for {repository}: {error.strip()}")
    rows = json.loads(out)
    if len(rows) >= MOST:
        raise factory_settings.Refused(
            f"GitHub shows at most {MOST} merged pull requests of {repository} for {day}"
        )
    return sum(row["mergedAt"][:10] == day for row in rows)


def reviews(folder, days):
    """Return by day how many reviews there were, how many found faults, and the unreadable ones.

    A review lies as NUMBER-review.md in the folder of the jobs, a repeated one as
    NUMBER-review-2.md. Its first line is the verdict and nothing else. Its day is that of the file.
    """
    every, faulty = collections.Counter(), collections.Counter()
    odd = collections.defaultdict(list)
    for path in sorted(Path(folder).glob("*-review*.md")):
        if not REVIEW.fullmatch(path.name):
            continue
        stamp = path.stat().st_mtime
        day = str(datetime.datetime.fromtimestamp(stamp, datetime.UTC).date())
        if day not in days:
            continue
        with path.open(errors="replace") as file:
            found = VERDICT.fullmatch(file.readline().removesuffix("\n"))
        if found:
            every[day] += 1
            faulty[day] += found[1] != "no faults"
        else:
            odd[day].append(path.name)
    return every, faulty, odd


def moment(text, last):
    """Return when a line of the log was written. It gives local time, and never the year.

    It is the latest such time up to `last`, when the line after it was written.
    """
    for year in range(last.year + 1, last.year - 9, -1):
        with contextlib.suppress(ValueError):
            local = datetime.datetime.strptime(f"{year} {text}", "%Y %d %b %H:%M").astimezone()
            if local <= last + datetime.timedelta(days=1):
                return local
    return None


def merge_entries(goal):
    """Return the time and the whole text of each entry of the merge program, the newest first.

    The years are counted back from the last write of the log.
    """
    with open(goal, errors="replace") as file:
        last = datetime.datetime.fromtimestamp(os.fstat(file.fileno()).st_mtime).astimezone()
        # The later lines of an entry are indented.
        entries = re.sub(r"\n(?=[ \t])", "\r", file.read()).split("\n")
    found = []
    for entry in reversed(entries):
        line = MERGE_LINE.match(entry)
        if line and (at := moment(line[1], last)):
            last = at
            found.append((at, line[2]))
    return found


def ended_red(goal, days):
    """Return how many approvals the merge program ended for a red check, by day.

    Before the first line of that program in the log nothing was recorded.
    """
    try:
        entries = merge_entries(goal)
    except FileNotFoundError:
        return {}
    rows = [(str(at.astimezone(datetime.UTC).date()), text) for at, text in entries]
    if not rows:
        return {}
    first = min(day for day, _ in rows)
    count = collections.Counter(day for day, text in rows if RED_END.match(text))
    return {day: count[day] for day in days if day >= first}


def facts(own, days):
    """Return for each day the merged pull requests, and the reviews and approvals on record."""
    every, faulty, odd = reviews(own["paths"]["folder"], days)
    red = ended_red(own["paths"]["goal"], days)
    tables = {"reviews": every, "faulty": faulty, "red": red}
    return {
        day: {"merged": merged(own["repository"], day)}
        | {"unread": {NO_VERDICT: odd[day]} if day in odd else {}}
        | {name: table[day] for name, table in tables.items() if day in table}
        for day in days
    }


def look(one, days):
    """Return what is known of a project for the days that miss it. A fault stays with it."""
    place = None
    try:
        if one.why:
            raise factory_settings.Refused(one.why)
        own = factory_settings.read(one.settings, OWN)
        place = ground(one, own)
        branch = own.get("merge", {}).get("branch")
        jobs = re.compile(branch) if branch else None
        return Look(place, facts(own, days) if days else {}, jobs=jobs)
    except (factory_settings.Refused, OSError, ValueError, KeyError) as error:
        return Look(place, {}, project_list.reason(error))


def read_sessions(home, first):
    """Return every session since a day, each message once."""
    since = datetime.datetime.fromisoformat(first).replace(tzinfo=datetime.UTC).timestamp()
    jobs = list(sessions.files(home, since))
    with concurrent.futures.ProcessPoolExecutor(READERS) as pool:
        return sessions.once(list(pool.map(sessions.read_one, jobs, chunksize=4)))


def count(found, places, days, priced):
    """Return the sheet of each day and project. That of None has what fits no project."""
    sheets = collections.defaultdict(sheet)
    for session, place in zip(found, places, strict=True):
        for step in session.steps.values():
            if step.day not in days:
                continue
            mine = sheets[step.day, place.project]
            dollars = priced.dollars(step.model, step.tokens)
            if dollars is None:
                mine.unpriced[step.model] += sum(step.tokens)
                dollars = 0
            if not place.project:
                mine.lost[place.why][f"{session.vendor} {session.root}"] += dollars
                continue
            mine.dollars[session.vendor] += dollars
            mine.dollars["running"] += dollars if place.running else 0
    return sheets


def unread(found):
    """Return the sessions that could not be read whole, by reason."""
    broken = collections.defaultdict(list)
    for one in found:
        if one.why:
            broken[one.why].append(f"{one.vendor} {one.number}")
    return broken


def rows_of(ready, looked, priced, found, places):
    """Give the row of each day and project that can be counted."""
    sheets = count(found, places, {day for day, _ in ready}, priced)
    broken = unread(found)
    for day, name in ready:
        mine = sheets[day, name]
        millions = {model: tokens / MILLION for model, tokens in mine.unpriced.items()}
        rest = {"unpriced": millions, "unread": broken}
        if name is None:
            yield {"day": day, "nobody": mine.lost, **rest}
            continue
        dollars = {part: mine.dollars[part] for part in (*VENDORS, "running")}
        own = looked[name].facts[day]
        rest["unread"] = broken | own["unread"]
        yield {"day": day, "project": name, "dollars": dollars, **own, **rest}


def owed(kept, lines, names):
    """Return the kept days of the listed projects that have no line of their sessions yet."""
    return {key for key in kept.rows if key[1] in names and key not in lines}


def keep(file, listed, yesterday):
    """Count what is not kept yet. Return why a project could not be counted, by name.

    While the place of one project is unknown, its sessions would look like those of no project.
    So what is in no project waits too.
    """
    kept, names = cost_days.read(file), [one.name for one in listed]
    due = cost_days.due(kept, names, yesterday)
    beside = file.with_name(session_days.NAME)
    lines = session_days.read(beside)
    late = owed(kept, lines, names)
    if not due and not late:
        return {}
    with concurrent.futures.ThreadPoolExecutor() as side:
        asked = [[day for day in due if one.name in due[day]] for one in listed]
        looked = dict(zip(names, side.map(look, listed, asked), strict=True))
    known = all(one.ground for one in looked.values())
    ready = [
        (day, name)
        for day, missing in due.items()
        for name in missing
        if (known if name is None else not looked[name].why)
    ]
    rows = [{"day": day, "projects": names} for day in due if day not in kept.opened]
    late = [key for key in late if looked[key[1]].ground]
    found, places = [], []
    if ready or late:
        found = read_sessions(Path.home(), min(day for day, _ in (*ready, *late)))
        grounds = [one.ground for one in looked.values() if one.ground]
        places = sessions.places(found, grounds, factory_folders())
    if ready:
        rows += rows_of(ready, looked, prices.read(), found, places)
    wanted = {key for key in (*ready, *late) if key[1] and key not in lines}
    jobs = {name: one.jobs for name, one in looked.items()}
    fresh = session_days.lines(found, places, wanted, jobs)
    cost_days.add(file, rows)
    session_days.add(beside, fresh.values())
    return {name: one.why for name, one in looked.items()}


def recorded(rows, *parts):
    """Return the sums of the days with a record, such as "3 of 5", and how many days that are."""
    known = [row for row in rows if parts[-1] in row]
    if not known:
        return NO_DATA
    tail = f" ({len(known)}d)" if len(known) < len(rows) else ""
    return " of ".join(str(sum(row[part] for row in known)) for part in parts) + tail


def line(name, rows):
    """Return the line of one day, or of all."""
    pulls = sum(row["merged"] for row in rows)
    tail = f"{recorded(rows, 'faulty', 'reviews'):>13} {recorded(rows, 'red'):>12}"
    if not pulls:
        return f"{name:>10}  {'nothing merged':<{8 + 1 + 8 + 1 + 9 + 1 + 15}} {tail}"
    *each, running = (
        sum(row["dollars"][part] for row in rows) / pulls for part in (*VENDORS, "running")
    )
    low = TOO_LOW if any(row["unpriced"] for row in rows) else ""
    both = f"{low}{sum(each):.2f}"
    part = f"{running:.2f} ({100 * running / (sum(each) or 1):.0f}%)"
    return f"{name:>10}  {each[0]:>8.2f} {each[1]:>8.2f} {both:>9} {part:>15} {tail}"


def models(rows):
    """Return the models without a price, each with its tokens."""
    millions = collections.Counter()
    for row in rows:
        millions.update(row["unpriced"])
    return ", ".join(f"{name} ({n * MILLION:,.0f} tokens)" for name, n in millions.most_common())


def notes(rows):
    """Give the lines below a table that say what its words mean and what it leaves out."""
    if any(part not in row for row in rows for part in ("reviews", "red")):
        yield NO_DATA_MEANS
    if odd := [name for row in rows for name in row["unread"].get(NO_VERDICT, ())]:
        text = f"{len(odd)} review{'s' if len(odd) > 1 else ''} not counted, the first line is no verdict"
        yield "  " + project_list.short(f"{text}: {some(odd)}", WIDTH)
    if text := models(rows):
        yield f"  {TOO_LOW} is too low. Without a price, not counted: {text}"


def table(name, days, kept, why):
    """Give the lines of one project. A day on which it was not in the list yet has none."""
    days = [day for day in days if name in kept.opened[day]]
    rows = [kept.rows[day, name] for day in days if (day, name) in kept.rows]
    if not days:
        yield f"{name}: new in the list. The next whole day is its first one"
        return
    if not rows:
        yield project_list.short(f"{name}: NOT REPORTED: {why}", WIDTH)
        return
    yield f"{name}: average list price of a merged pull request, in dollars"
    yield HEAD
    for day in days:
        row = kept.rows.get((day, name))
        missing = project_list.short(f"not counted, the next run tries again: {why}", WIDTH)
        yield line(day, [row]) if row else f"{day}  {missing}"
    yield line("all days", rows)
    yield from notes(rows)


def some(names):
    """Return the first names, and how many more there are."""
    more = f" and {len(names) - NAMED} more" if len(names) > NAMED else ""
    return ", ".join(names[:NAMED]) + more


def uncounted(days, kept):
    """Give a line for each reason why sessions are in no number above."""
    lost = collections.defaultdict(collections.Counter)
    rows = [kept.rows[day, None] for day in days if (day, None) in kept.rows]
    for row in rows:
        for why, dollars in row["nobody"].items():
            lost[why].update(dollars)
    for why, sums in sorted(lost.items()):
        names = [f"{name} (${dollars:.2f})" for name, dollars in sums.most_common()]
        yield f"Counted for no project, ${sum(sums.values()):.2f}, {why}:\n  {some(names)}"
    if text := models(rows):
        yield f"Of these, without a price and not in the dollars: {text}"
    if late := [day for day in days if (day, None) not in kept.rows]:
        yield (
            "Sessions of no project are not counted yet, until each project can be read:\n"
            f"  {some(late)}"
        )
    broken = collections.defaultdict(dict)
    for (day, _), row in kept.rows.items():
        for why, names in row["unread"].items() if day in days else ():
            broken[why].update(dict.fromkeys(names))
    # These stand below the table of their project.
    broken.pop(NO_VERDICT, None)
    for why, names in sorted(broken.items()):
        yield f"A number above may be wrong, {why}:\n  {some(list(names))}"


def astray(days, kept):
    """Give a line when more than a tenth of the dollars of a day is in no project.

    A day on which a project is not counted yet is left out: its share is not known.
    """
    found = []
    for day in days:
        names = (*kept.opened[day], None)
        if any((day, name) not in kept.rows for name in names):
            continue
        *projects, nobody = (kept.rows[day, name] for name in names)
        lost = sum(sum(dollars.values()) for dollars in nobody["nobody"].values())
        total = lost + sum(row["dollars"][vendor] for row in projects for vendor in VENDORS)
        if lost * 10 > total:
            found.append(f"{day} ${lost:.2f} of ${total:.2f} ({100 * lost / total:.0f}%)")
    if found:
        yield f"The numbers per project may be too low. In no project: {', '.join(found)}"


def factory_folders():
    """Return this checkout, and the one that it is a worktree of."""
    shared = own_repository.common(ROOT)
    return {ROOT, *([shared.parent] if shared else [])}


def report(file, number, listed, yesterday):
    """Count what is not kept yet. Return the text of the last kept days.

    Without one project in the last day, it failed.
    """
    if not listed:
        raise factory_settings.Refused(
            "REFUSED: no project in the list. start.py says how to add one"
        )
    whys = keep(file, listed, yesterday)
    kept = cost_days.read(file)
    days = sorted(kept.opened)[-number:]
    tables = ["\n".join(table(one.name, days, kept, whys.get(one.name))) for one in listed]
    parts = [*astray(days, kept), *tables]
    if len(days) < number:
        parts.append(f"Kept days: {len(days)} of the {number} asked for. The first is {days[0]}.")
    parts.append("\n".join([LIST_PRICE, *uncounted(days, kept)]))
    text = "\n\n".join(parts)
    then = [one.name for one in listed if one.name in kept.opened[days[-1]]]
    if then and not any((days[-1], name) in kept.rows for name in then):
        raise factory_settings.Refused(f"{text}\nREFUSED: no project could be reported")
    return text


@contextlib.contextmanager
def turn(folder):
    """Hold the lock of the kept days and the mark. Who comes meanwhile waits."""
    folder.mkdir(parents=True, exist_ok=True)
    with (folder / "cost-shown.lock").open("a") as lock:  # direct write: a lock, it stays empty
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield


def asker(settings, listed):
    """Return the name of the project with this settings file."""
    for one in listed:
        if one.settings and real(one.settings) == real(settings):
            return one.name
    raise factory_settings.Refused(f"REFUSED: no project of the list has the settings {settings}")


def questions():
    """Return what the inbox holds. One that cannot be read holds back no other number."""
    try:
        return inbox.digest()
    except (factory_settings.Refused, OSError) as error:
        why = project_list.reason(error)
    except (OverflowError, ValueError) as error:
        why = project_list.reason(inbox.damaged(error))
    return f"Questions for you, and your answers: unknown. {project_list.short(why, WIDTH)}"


def morning(folder, name, text):
    """Print a report once a day. Return whether this call printed it. The caller holds the lock.

    The mark is written after the print, so a call that failed leaves none.
    """
    mark = folder / "cost-shown.json"
    now = datetime.datetime.now()
    try:
        shown = json.loads(mark.read_text(encoding="utf-8"))
    except (FileNotFoundError, ValueError):
        shown = {}
    if shown.get("day") == str(now.date()):
        print(f"The cost report of today was shown at {shown['at']} by {shown['by']}.")
        return False
    numbers = text()
    print(f"{questions()}\n\n{numbers}", flush=True)
    row = {"day": str(now.date()), "at": f"{now:%H:%M}", "by": name}
    safe_write.replace(mark, json.dumps(row) + "\n")
    return True


def collected(one):
    """Let the garbage collector remove what it may in a project. Return its line."""
    if one.why:
        return project_list.short(f"removed nothing: {one.why}", WIDTH)
    command = [sys.executable, "-B", GARBAGE, "--settings", one.settings, "remove"]
    try:
        done = subprocess.run(
            command,
            capture_output=True,
            text=True,
            errors="replace",
            timeout=REMOVE_SECONDS,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return f"it was stopped after {REMOVE_SECONDS // 60} minutes. The next report goes on"
    if done.returncode:
        return project_list.short(f"it stopped: {done.stderr.strip()[-WIDTH:]}", WIDTH)
    return done.stdout.strip()


def arguments():
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("days", nargs="?", type=int, default=7)
    parser.add_argument("--morning", metavar="SETTINGS")
    words = parser.parse_args()
    if words.days < 1:
        parser.error("DAYS must be 1 or more")
    return words


def main():
    words = arguments()
    file = project_list.place(None)
    listed = project_list.read(file)
    name = asker(words.morning, listed) if words.morning else None
    folder = Path(factory_settings.read(file, QUEUE)["queue"]["folder"])
    with turn(folder):
        yesterday = datetime.datetime.now(datetime.UTC).date() - datetime.timedelta(days=1)
        text = functools.partial(report, folder / cost_days.NAME, words.days, listed, yesterday)
        if not name:
            print(text())
            return
        fresh = morning(folder, name, text)
    if fresh:
        print("\nGarbage collector:")
        for one in listed:
            print(f"  {one.name}: {collected(one)}", flush=True)


if __name__ == "__main__":
    main()
