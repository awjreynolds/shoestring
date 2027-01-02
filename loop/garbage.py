"""The garbage collector: list what one project left behind, and remove what is past its time.

usage: garbage.py --settings FILE [--paths | yes CODE | remove]
Without a word it only lists: one line for each thing with its kind, place, size, age, and why it is
garbage or why it stays. At the end stand the totals and the CODE of the times in DAYS and of
`[tidy]` in the settings.
  yes CODE  the user agrees to these times. Another table has another code and needs a new yes
  remove    remove what the list calls garbage. cost.py calls it after the report of each morning,
            when every day of the project is counted. Without a yes it says what would go

Three kinds: worktrees, sessions of Codex (garbage_sessions.py), and the caches of builds that
`[tidy] caches` names with a limit. It looks at each thing again just before it removes it. What it
cannot assign to this project stays. A local branch always stays, so no commit is lost.
"""

import concurrent.futures
import contextlib
import datetime
import fcntl
import functools
import hashlib
import json
import os
import subprocess
import sys
import time
from pathlib import Path
from typing import NamedTuple

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path[:0] = [str(HERE), str(ROOT), str(ROOT / "machine")]
import cost
import cost_days
import garbage_sessions
import job_rows
import session_days
import shares
import tidy
from own_repository import strangers
from state_owner import stranger

import factory_settings
import project_list
import safe_write
from factory_settings import OTHERS, PLACE

# The one table of times, in days. A worktree of a merged pull request goes at once.
DAYS = {"worktree": 7, "Codex session": garbage_sessions.DAYS}
# What a build read or wrote so lately stays, also above the limit of its cache.
CACHE_DAYS = 1
DAY = 86_400
GIGABYTE = 10**9
LOOKS = 4
# GitHub gives no more rows than this for one question.
MOST = 1000
FORM = {"repository": str, "checkout": PLACE, "paths": {"worktrees": PLACE, OTHERS: str}}
SETTINGS = factory_settings.read(tidy.FILE, tidy.FORM | FORM)
CHECKOUT, TREES = Path(SETTINGS["checkout"]), Path(SETTINGS["paths"]["worktrees"]).resolve()
STATE = tidy.FOLDER / "garbage.json"
LOCK = tidy.FOLDER / "garbage.lock"
CACHES = SETTINGS.get("tidy", {}).get("caches", [])


class Item(NamedTuple):
    """One thing of a kind. `goes`: it is garbage and past its time. `why` says so, or why not."""

    kind: str
    place: str
    size: int
    age: float
    why: str
    goes: bool = False


class Thread(NamedTuple):
    """A thread of T3 that can hold a folder. `holds` says why, or nothing when it is finished."""

    title: str
    holds: str
    settled: bool
    folder: Path | None
    branch: str
    updated: float


class Requests(NamedTuple):
    """The pull requests of the project, as GitHub lists them now."""

    opened: list
    merged: list


def output(*command, where=CHECKOUT):
    done = subprocess.run(
        command, cwd=where, capture_output=True, check=False, timeout=600, stdin=subprocess.DEVNULL
    )
    if done.returncode:
        said = os.fsdecode(done.stderr or done.stdout).strip()
        raise RuntimeError(f"{' '.join(command[:3])}: {said[-300:]}")
    return os.fsdecode(done.stdout)


def git(*args, where=None):
    """Return what git says in the checkout, or in another folder. It takes no lock to look."""
    folder = where or CHECKOUT
    if "origin" in args and (others := strangers(folder, SETTINGS["repository"])):
        raise RuntimeError(f"origin of {folder} is {', '.join(others)}")
    said = output("git", "--no-optional-locks", *args, where=folder)
    return said if "-z" in args else said.strip()


def holds(commit, tip):
    """Return whether a commit contains another one. An unknown one contains nothing."""
    command = ["git", "merge-base", "--is-ancestor", tip, commit]
    return not subprocess.run(command, cwd=CHECKOUT, capture_output=True, check=False).returncode


def t3(*args):
    return json.loads(output("t3", "thread", *args, "--json"))


def stamp(text):
    return datetime.datetime.fromisoformat(text).timestamp()


def why_held(row):
    """Say why a thread is not finished, or nothing."""
    words = ("pinned", "snoozed")
    return (
        "works" if job_rows.works(row) else next((f"is {one}" for one in words if row.get(one)), "")
    )


def threads():
    """Return the threads that can hold a folder. T3 names the folder only for one at a time."""
    rows = job_rows.project_threads(SETTINGS, t3, learn=False)
    if not rows:
        raise RuntimeError("T3 returned no threads. Nothing can be judged without them")
    late = time.time() - DAYS["worktree"] * DAY
    near = [
        row for row in rows if why_held(row) or not row["settled"] or stamp(row["updatedAt"]) > late
    ]

    def look(row):
        told = t3("show", row["threadId"], "--messages", "1")["thread"]
        folder = Path(told["worktreePath"]).resolve() if told["worktreePath"] else None
        times = row["settled"], folder, told["branch"] or "", stamp(row["updatedAt"])
        return Thread(row["title"], why_held(row), *times)

    with concurrent.futures.ThreadPoolExecutor(LOOKS) as pool:
        return list(pool.map(look, near))


def listed(state):
    """Return the newest pull requests in a state."""
    fields = "number,headRefName,headRefOid,baseRefName,isCrossRepository"
    words = ["--state", state, "--limit", str(MOST), "--json", fields]
    return json.loads(output("gh", "pr", "list", "-R", SETTINGS["repository"], *words))


@functools.cache
def merged():
    """Return the last merged pull requests. None of them is ever open again."""
    return listed("merged")


def requests():
    """Return the pull requests that are open now, and the last merged ones."""
    opened = listed("open")
    if len(opened) >= MOST:
        raise RuntimeError(f"GitHub shows at most {MOST} open pull requests, and all are needed")
    return Requests(opened, merged())


def measure(folder):
    """Return the bytes of a folder and when a file in it was last written.

    A file with a second name elsewhere frees nothing here, so it counts no bytes.
    """
    size, newest = 0, 0
    for place, _, files in os.walk(folder):
        for name in files:
            with contextlib.suppress(FileNotFoundError):
                seen = os.lstat(os.path.join(place, name))
                newest = max(newest, seen.st_mtime)
                size += seen.st_blocks * 512 if seen.st_nlink == 1 else 0
    return size, newest


def merged_by(branch, head, asked):
    """Return the merged pull request of a worktree, when GitHub merged the commit that it has."""
    for row in asked.merged:
        own = row["headRefName"] == branch and not row["isCrossRepository"]
        if own and row["baseRefName"] in tidy.KEPT and holds(row["headRefOid"], head):
            return row
    return None


def fixed(row, folder):
    """Say why a worktree never is garbage, or nothing."""
    if "locked" in row:
        return f"it is locked in git: {row['locked'] or 'no reason given'}"
    if not folder.is_dir():
        return "its folder is gone, and git still lists it"
    if not folder.is_relative_to(TREES):
        return f"it is not in {TREES}"
    if any((one / ".git").exists() for one in folder.parents if one.is_relative_to(TREES)):
        return "it goes with the worktree around it"
    return "the factory runs from it" if ROOT.is_relative_to(folder) else ""


def claimed(branch, head, folder, seen, asked):
    """Say which thread or open pull request still needs a worktree, or nothing."""
    for one in seen:
        inside = one.folder and one.folder.is_relative_to(folder)
        if one.holds and (inside or branch and one.branch == branch):
            return f"the thread '{one.title}' {one.holds}"
    for row in asked.opened:
        if head == row["headRefOid"] or branch in (row["headRefName"], row["baseRefName"]):
            return f"the pull request #{row['number']} is open"
    return ""


def waits(branch, head, folder, seen, since):
    """Say why a worktree without a merged pull request has to wait, or nothing."""
    for one in seen:
        if (one.folder == folder or branch and one.branch == branch) and not one.settled:
            return f"the thread '{one.title}' is not settled"
        if one.folder == folder:
            since = max(since, one.updated)
    if not tidy.kept(folder, git):
        return f"no branch and no tag has its commit {head[:12]}"
    if time.time() - since < DAYS["worktree"] * DAY:
        return f"it has no pull request and is not {DAYS['worktree']} days old"
    return ""


def judge_tree(row, seen, asked, again=False):
    """Return a worktree as an item.

    `again`: a removal of it broke off, and bringing it back wrote its files anew. So only the log
    of git says how old it is.
    """
    folder, head = Path(row["worktree"]).resolve(), row["HEAD"]
    branch = row.get("branch", "").removeprefix("refs/heads/")
    size, newest = measure(folder)
    make = functools.partial(
        Item, "worktree", str(folder), size, (time.time() - newest) / DAY if newest else 0
    )
    if why := fixed(row, folder) or claimed(branch, head, folder, seen, asked):
        return make(why)
    request = merged_by(branch, head, asked)
    try:
        tip = request["headRefOid"] if request else head
        if why := tidy.obstacle(folder, tip, git, holds, CHECKOUT):
            return make(why)
        if request:
            return make(f"merged in #{request['number']}", goes=True)
        since = max(0 if again else newest, log_time(folder))
        if why := waits(branch, head, folder, seen, since):
            return make(why)
    except (RuntimeError, OSError, subprocess.TimeoutExpired) as error:
        return make(f"it could not be judged: {error}")
    return make(f"no pull request, quiet for {DAYS['worktree']} days", goes=True)


def log_time(folder):
    """Return when the HEAD of a worktree last moved."""
    log = Path(git("rev-parse", "--absolute-git-dir", where=folder)) / "logs/HEAD"
    return log.stat().st_mtime if log.exists() else 0


def judge_trees():
    rows, seen, asked = tidy.worktrees(git), threads(), requests()
    began = state().get("removing", {})

    def look(row):
        again = str(Path(row["worktree"]).resolve()) in began
        return judge_tree(row, seen, asked, again)

    with concurrent.futures.ThreadPoolExecutor(LOOKS) as pool:
        return list(pool.map(look, rows))


def state():
    return json.loads(STATE.read_text()) if STATE.exists() else {}


def note(**changes):
    with safe_write.change(STATE) as file:
        file.text = json.dumps((json.loads(file.text) if file.text else {}) | changes) + "\n"


def mend(path, began):
    """Bring a worktree back whose removal broke off, so that it can be judged like any other.

    Git deletes the files first and its own entry last. Nothing but deletions of files that are in
    the commit is undone. Everything else stays for the eyes of the judge.
    """
    folder = Path(path)
    if not folder.is_dir():
        git("worktree", "remove", "--force", path)
        return
    if not (folder / ".git").exists() and Path(began["git"]).is_dir():
        safe_write.replace(folder / ".git", f"gitdir: {began['git']}\n")
    changes = output(
        "git", "--no-optional-locks", "status", "--porcelain", "-z", where=folder
    ).split("\0")
    gone = all(line.startswith(" D ") for line in changes if line)
    if gone and any(changes) and git("rev-parse", "HEAD", where=folder) == began["head"]:
        git("checkout", "--", ".", where=folder)


def remove_tree(item):
    """Look at a worktree again and remove it. Return why it stays, or nothing."""
    places = {str(Path(row["worktree"]).resolve()): row for row in tidy.worktrees(git)}
    row, began, asked = places.get(item.place), state().get("removing", {}), requests()
    if not row:
        return "git does not list it any more"
    now = judge_tree(row, threads(), asked, again=item.place in began)
    if not now.goes:
        return now.why
    folder = Path(item.place)
    entry = {"head": row["HEAD"], "git": git("rev-parse", "--absolute-git-dir", where=folder)}
    note(removing=began | {item.place: entry})
    branch = row.get("branch", "").removeprefix("refs/heads/")
    act = lambda _, do: do()
    said = ""
    if now.why.startswith("merged"):
        tip = merged_by(branch, row["HEAD"], asked)["headRefOid"]
        said = tidy.clean(branch, tip, [], git, t3, holds, act, CHECKOUT)
    else:
        tidy.drop_folder(folder, git, act)
    note(removing={path: one for path, one in began.items() if path != item.place})
    return said if folder.exists() else ""


def cache_files(folder):
    """Return the files of a cache, the least recently used first: time, bytes and path.

    A Mac notes a read only now and then, so the last write or a noted read counts.
    """
    found = []
    for place, _, files in os.walk(folder):
        for name in files:
            path = os.path.join(place, name)
            with contextlib.suppress(FileNotFoundError):
                seen = os.lstat(path)
                found.append((max(seen.st_atime, seen.st_mtime), seen.st_blocks * 512, path))
    return sorted(found)


def over(files, limit):
    """Return the files that go so that a cache fits its limit."""
    left, gone = sum(size for _, size, _ in files), []
    for used, size, path in files:
        if left <= limit or time.time() - used < CACHE_DAYS * DAY:
            break
        gone.append((used, size, path))
        left -= size
    return gone


def cache_fault(folder):
    """Say why a folder is no cache of this project, or nothing."""
    if not folder.is_dir():
        return "there is no such folder"
    if CHECKOUT.resolve() not in folder.parents:
        return f"it is not below {CHECKOUT}"
    if git("ls-files", "--", str(folder)):
        return "git keeps files of it"
    if not git("ls-files", "-oi", "--exclude-standard", "--directory", "--", str(folder)):
        return "git does not ignore it"
    return "a repository lies in it" if tidy.inner(folder) else ""


def judge_cache(row):
    """Return a cache of builds as an item with what is above its limit."""
    folder, limit = Path(row["folder"]).resolve(), row["most_gb"] * GIGABYTE
    if why := cache_fault(folder):
        return Item("build cache", str(folder), 0, 0, why)
    files = cache_files(folder)
    gone, size = over(files, limit), sum(size for _, size, _ in files)
    age = (time.time() - files[0][0]) / DAY if files else 0
    if not gone:
        return Item(
            "build cache", str(folder), size, age, f"at most {row['most_gb']} GB, or in use"
        )
    why = f"above {row['most_gb']} GB: its {len(gone)} oldest files go"
    return Item("build cache", str(folder), sum(one[1] for one in gone), age, why, goes=True)


@contextlib.contextmanager
def no_build():
    """Hold the turn of the build queue, so that no build starts, and refuse while one runs."""
    machine = shares.read(project_list.place(None))
    folder = Path(machine["queue"]["folder"])
    with (folder / "turn").open("a") as turn:  # direct write: a lock, nothing is written
        try:
            fcntl.flock(turn, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as error:
            raise RuntimeError("a build starts just now") from error
        held = shares.holders(folder, shares.shares(machine)).values()
        # A slot that does not say yet whose it is can be the slot of this project.
        if any(row.get("project") in (None, project().name) for row in held):
            raise RuntimeError("a build of this project runs")
        yield


def remove_cache(item):
    """Make a cache fit its limit while no build of the project runs."""
    row = next(one for one in CACHES if str(Path(one["folder"]).resolve()) == item.place)
    with no_build():
        if why := cache_fault(Path(item.place)):
            return why
        for _, _, path in over(cache_files(item.place), row["most_gb"] * GIGABYTE):
            Path(path).unlink(missing_ok=True)
    return ""


@functools.cache
def project():
    """Return this project as the list of the machine names it."""
    listed = project_list.read(project_list.place(None))
    name = cost.asker(tidy.FILE, listed)
    return next(one for one in listed if one.name == name)


def kept_days():
    """Return the kept days of all projects, and the lines of their sessions."""
    machine = factory_settings.read(project_list.place(None), cost.QUEUE)
    folder = Path(machine["queue"]["folder"])
    return cost_days.read(folder / cost_days.NAME), session_days.read(folder / session_days.NAME)


def not_counted():
    """Say which day of the project is not counted, or nothing. Then nothing may go."""
    (kept, lines), name = kept_days(), project().name
    yesterday = datetime.datetime.now(datetime.UTC).date() - datetime.timedelta(days=1)
    if name not in kept.opened.get(str(yesterday), []):
        return f"{yesterday} is not counted yet"
    for day, names in kept.opened.items():
        if name in names and not ((day, name) in kept.rows and (day, name) in lines):
            return f"{day} is not counted yet"
    return ""


def sessions_now():
    """Return the sessions of Codex in this project, judged by what is kept and live now."""
    one, own = project(), factory_settings.read(tidy.FILE, cost.OWN)
    held = [(seen.folder, seen.title) for seen in threads() if seen.holds or not seen.settled]
    return garbage_sessions.Sessions(Path.home(), cost.ground(one, own), kept_days()[1], held)


def judge_sessions():
    now = sessions_now()
    return [Item("Codex session", root, *now.judge(root)) for root in now.families]


def remove_session(item):
    """Look at a session again and let Codex delete it with its helpers."""
    now = sessions_now()
    if item.place not in now.families:
        return "it is not kept as one of this project"
    *_, why, goes = now.judge(item.place)
    if goes:
        now.delete(item.place)
    return "" if goes else why


KINDS = {
    "worktree": (judge_trees, remove_tree),
    "Codex session": (judge_sessions, remove_session),
    "build cache": (lambda: [judge_cache(row) for row in CACHES], remove_cache),
}
FAULTS = (
    RuntimeError,
    OSError,
    ValueError,
    KeyError,
    TypeError,
    subprocess.SubprocessError,
    factory_settings.Refused,
)


def found():
    """Return every item, and why a kind could not be judged. One kind stops no other."""
    items, wrong = [], []
    for kind, (judge, _) in KINDS.items():
        try:
            items += judge()
        except FAULTS as error:
            wrong.append(f"{kind}: {project_list.reason(error)}")
    return items, wrong


def code():
    """Return the code of the times and of what the settings give up."""
    table = json.dumps([DAYS, CACHE_DAYS, SETTINGS.get("tidy", {})], sort_keys=True)
    return hashlib.sha256(table.encode()).hexdigest()[:8]


def gigabytes(size):
    return f"{size / GIGABYTE:.2f} GB"


def count(items):
    """Return how many of each kind, and their size. Shared blocks make it a most, not a sum."""
    number = [(kind, sum(one.kind == kind for one in items)) for kind in KINDS]
    parts = [f"{many} {kind}{'s' * (many != 1)}" for kind, many in number if many]
    return f"{', '.join(parts) or 'nothing'}, up to {gigabytes(sum(one.size for one in items))}"


def command(*words):
    return " ".join(["python3 -B", str(HERE / "garbage.py"), "--settings", str(tidy.FILE), *words])


def show():
    """Print the list with its totals."""
    items, wrong = found()
    for one in sorted(items, key=lambda one: (one.kind, not one.goes, -one.size)):
        word = "GOES " if one.goes else "stays"
        size, age = gigabytes(one.size), f"{one.age:.0f} d"
        print(f"{word}  {one.kind:<13} {size:>9} {age:>6}  {one.place}  {one.why}")
    for why in wrong:
        print(f"NOT JUDGED  {why}")
    goes, stays = ([one for one in items if one.goes is word] for word in (True, False))
    print(f"\nGarbage: {count(goes)}\nStays: {count(stays)}")
    if opened := kept_days()[0].opened:
        print(garbage_sessions.early(Path.home(), min(opened)))
    agreed = state().get("yes") == code()
    print(
        "You agreed to these times. The next report of a morning removes what goes"
        if agreed
        else f"Nothing is removed before you agree to these times: {command('yes', code())}"
    )


def agree(given):
    """Keep the yes of the user to the times of the list that they saw."""
    if given != code():
        raise factory_settings.Refused(
            f"REFUSED: {given} is not the code of the times of now. See the list: {command()}"
        )
    note(yes=given)
    print("The next report of a morning removes what the list calls garbage")


def mended():
    """Bring back what an earlier removal left half done. Return what could not be."""
    began, wrong = state().get("removing", {}), []
    for path, one in began.items():
        try:
            if path in {str(Path(row["worktree"]).resolve()) for row in tidy.worktrees(git)}:
                mend(path, one)
        except FAULTS as error:
            wrong.append(f"{path}: {project_list.reason(error)}")
    still = {path: one for path, one in began.items() if Path(path).is_dir()}
    if still != began:
        note(removing=still)
    return wrong


def remove():
    """Remove what is garbage and return the one line that says what went."""
    if why := not_counted():
        return f"nothing was removed: {why}"
    agreed = state().get("yes") == code()
    wrong = mended() if agreed else []
    items, more = found()
    wrong, goes = wrong + more, [one for one in items if one.goes]
    if not agreed:
        ask = f"Show the user the list and ask: {command()}"
        return f"nothing was removed, nobody agreed to these times. {count(goes)} would go. {ask}"
    gone = []
    for one in goes:
        try:
            why = KINDS[one.kind][1](one)
        except FAULTS as error:
            why = project_list.reason(error)
        if why:
            wrong.append(f"{one.place} stays: {why}")
        else:
            gone.append(one)
    tail = f". {len(wrong)} could not go or be judged: {'; '.join(wrong)}" if wrong else ""
    return project_list.short(f"removed {count(gone)}{tail}", 600)


@contextlib.contextmanager
def alone():
    """Let one call at a time remove things."""
    with LOCK.open("a") as lock:  # direct write: a lock, it stays empty
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as error:
            raise factory_settings.Refused("REFUSED: another call removes things now") from error
        yield


def main():
    words = sys.argv[1:]
    if factory_settings.wants_paths():
        places = [CHECKOUT, TREES, *(row["folder"] for row in CACHES), STATE, LOCK]
        factory_settings.show([tidy.PIN, *places], places)
    elif why := stranger(SETTINGS):
        sys.exit(f"REFUSED: {why}. Nothing was removed")
    elif not words:
        show()
    elif words[0] == "yes" and len(words) == 2:
        agree(words[1])
    elif words == ["remove"]:
        with alone():
            print(remove())
    else:
        sys.exit(__doc__)


if __name__ == "__main__":
    main()
