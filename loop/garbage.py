"""The garbage collector: list the worktrees that one project left behind, and remove old ones.

usage: garbage.py --settings FILE [--paths | yes CODE | remove]
Without a word it only lists: size, age and place of each worktree, and why it is garbage or why it
stays. At the end stand the totals and the CODE of the time in DAYS and of `[tidy]` in the settings.
  yes CODE  the user agrees to these. Other ones have another code and need a new yes
  remove    remove what the list calls garbage. cost.py calls it after the report of each morning.
            Without a yes it looks at nothing, and asks for one once for each code

What it cannot judge stays. It looks at each worktree, at T3 and at GitHub again directly before it
removes one. Branches and threads always stay, here and on GitHub, so no commit is lost.
"""

import collections
import concurrent.futures
import contextlib
import datetime
import hashlib
import json
import os
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path[:0] = [str(HERE), str(ROOT), str(ROOT / "machine")]
import job_rows
import sessions
import tidy
from own_repository import strangers
from state_owner import stranger

import factory_settings
import project_list
import safe_write
from factory_settings import OTHERS, PLACE

# A worktree without a merged pull request waits so many days. That of a merged one goes at once.
DAYS = 7
DAY = 86_400
GIGABYTE = 10**9
LOOKS = 4
# GitHub gives no more rows than this for one question.
MOST = 1000
FORM = {"repository": str, "checkout": PLACE, "paths": {"worktrees": PLACE, OTHERS: str}}
# What a whole row of an answer has.
COMMITS = ("headRefName", "headRefOid", "baseRefName")
REQUEST = {"number": int, "isCrossRepository": bool} | dict.fromkeys(COMMITS, str)
THREAD = {"settled": bool} | dict.fromkeys(("threadId", "title", "status", "updatedAt"), str)
PLACED = dict.fromkeys(("worktreePath", "branch"), str | None)
SETTINGS = factory_settings.read(tidy.FILE, tidy.FORM | FORM)
CHECKOUT, TREES = Path(SETTINGS["checkout"]), Path(SETTINGS["paths"]["worktrees"]).resolve()
STATE = tidy.FOLDER / "garbage.json"
FAULTS = (RuntimeError, OSError, ValueError, TypeError, subprocess.TimeoutExpired)
World = collections.namedtuple("World", "trees threads opened merged")


def output(*command, where=CHECKOUT):
    done = subprocess.run(
        command, cwd=where, capture_output=True, check=False, timeout=600, stdin=subprocess.DEVNULL
    )
    if done.returncode:
        raise RuntimeError(f"{' '.join(command[:3])}: {os.fsdecode(done.stderr).strip()[-300:]}")
    return os.fsdecode(done.stdout)


def git(*args, where=None):
    """Return what git says in the checkout, or in another folder. It takes no lock to look."""
    said = output("git", "--no-optional-locks", *args, where=where or CHECKOUT)
    return said if "-z" in args else said.strip()


def holds(commit, tip):
    """Return whether a commit contains another one. An unknown one contains nothing."""
    command = ["git", "merge-base", "--is-ancestor", tip, commit]
    return not subprocess.run(command, cwd=CHECKOUT, capture_output=True, check=False).returncode


def whole(rows, form, who):
    """Return the rows of an answer, or refuse when it is no list of whole rows."""
    if not isinstance(rows, list) or not all(
        isinstance(row, dict)
        and all(key in row and isinstance(row[key], kind) for key, kind in form.items())
        for row in rows
    ):
        raise RuntimeError(f"{who} gave no list of whole rows")
    return rows


def each(look, rows):
    with concurrent.futures.ThreadPoolExecutor(LOOKS) as pool:
        return list(pool.map(look, rows))


def stamp(text):
    return datetime.datetime.fromisoformat(text).timestamp()


def why_held(row):
    """Say why a thread still needs its folder, or nothing."""
    if job_rows.works(row):
        return "works"
    word = next((word for word in ("pinned", "snoozed") if row.get(word)), "")
    return f"is {word}" if word else "" if row["settled"] else "is not settled"


def threads():
    """Return the threads that can hold a folder. T3 names the folder only for one at a time."""
    t3 = lambda *words: json.loads(output("t3", "thread", *words, "--json"))
    rows = whole(job_rows.project_threads(SETTINGS, t3, learn=False), THREAD, "T3")
    if not rows:
        raise RuntimeError("T3 returned no threads. Nothing can be judged without them")

    def look(row):
        told = t3("show", row["threadId"], "--messages", "1")
        (place,) = whole([told.get("thread") if isinstance(told, dict) else None], PLACED, "T3")
        folder = place["worktreePath"]
        found = {"folder": Path(folder).resolve() if folder else None, "branch": place["branch"]}
        return row | found

    late = time.time() - DAYS * DAY
    near = [row for row in rows if why_held(row) or stamp(row["updatedAt"]) > late]
    return each(look, near)


def requests(state):
    """Return the newest pull requests in a state."""
    words = ["--state", state, "--limit", str(MOST), "--json", ",".join(REQUEST)]
    rows = json.loads(output("gh", "pr", "list", "-R", SETTINGS["repository"], *words))
    return whole(rows, REQUEST, "GitHub")


def world():
    """Look at git, T3 and GitHub."""
    opened = requests("open")
    if len(opened) >= MOST:
        raise RuntimeError(f"GitHub shows at most {MOST} open pull requests, and all are needed")
    return World(tidy.worktrees(git), threads(), opened, requests("merged"))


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


def fixed(tree, now):
    """Say what about the place of a worktree keeps it, or nothing."""
    if tree.locked is not None:
        return f"it is locked in git: {tree.locked or 'no reason given'}"
    if not tree.link:
        return "its folder or its link to git is gone, and git still lists it"
    if not tree.folder.resolve().is_relative_to(TREES):
        return f"it is not in {TREES}"
    if ROOT.is_relative_to(tree.folder.resolve()):
        return "the factory runs from it"
    if tree.branch and [one.branch for one in now.trees].count(tree.branch) > 1:
        return f"the branch {tree.branch} is checked out in two folders"
    inside = tidy.inner(tree.folder)
    return f"a worktree or a repository lies in it: {inside[0]}" if inside else ""


def claimed(tree, now):
    """Say which open pull request or thread needs a worktree, or nothing. Then when one last did."""
    for row in now.opened:
        if {tree.head, tree.branch} & {row[name] for name in COMMITS}:
            return f"the pull request #{row['number']} is open", 0
    last = 0
    for row in now.threads:
        inside = row["folder"] and row["folder"].is_relative_to(tree.folder.resolve())
        if inside or tree.branch and row["branch"] == tree.branch:
            if why := why_held(row):
                return f"the thread '{row['title']}' {why}", 0
            last = max(last, stamp(row["updatedAt"]))
    return "", last


def merged_by(tree, now):
    """Return the number of the merged pull request that has the commit of a worktree, or None."""
    for row in now.merged:
        own = row["headRefName"] == tree.branch and not row["isCrossRepository"]
        if own and row["baseRefName"] in tidy.KEPT and holds(row["headRefOid"], tree.head):
            return row["number"]
    return None


def waits(tree, last):
    """Say why a worktree without a merged pull request has to wait, or nothing."""
    log = Path(git("rev-parse", "--absolute-git-dir", where=tree.folder)) / "logs/HEAD"
    if time.time() - max(last, log.stat().st_mtime if log.exists() else 0) < DAYS * DAY:
        return f"it has no merged pull request and is not {DAYS} days quiet"
    kept = tidy.kept(tree.folder, git)
    return "" if kept else f"no branch and no tag has its commit {tree.head[:12]}"


def judge(tree, now):
    """Return whether a worktree goes, its bytes, its age in days, its folder, and why.

    The look at its files is the last one.
    """
    size, newest = measure(tree.folder)
    request, last = None, 0
    try:
        why = fixed(tree, now)
        if not why:
            why, last = claimed(tree, now)
        if not why and not (request := merged_by(tree, now)):
            why = waits(tree, max(last, newest))
        why = why or tidy.obstacle(tree.folder, tree.head, git, holds, CHECKOUT)
    except FAULTS as error:
        why = f"it could not be judged: {error}"
    good = f"merged in #{request}" if request else f"quiet for {DAYS} days"
    return not why, size, (time.time() - newest) / DAY if newest else 0, tree, why or good


def remove_one(tree):
    """Look at everything again and remove the one worktree that was judged. Say why it stays."""
    now = world()
    if tree not in now.trees:
        return "it is not the worktree of the list any more"
    goes, *_, why = judge(tree, now)
    if goes:
        git("worktree", "remove", str(tree.folder))
    return "" if goes else why


def state(**changes):
    """Return the kept codes: `yes`, and `asked` for the last question. Change them first."""
    with safe_write.change(STATE) as file:
        said = (json.loads(file.text) if file.text else {}) | changes
        file.text = json.dumps(said) + "\n" if changes else file.text
    return said


def code():
    """Return the code of the time and of what the settings give up."""
    return hashlib.sha256(json.dumps([DAYS, tidy.SETTINGS.get("tidy")]).encode()).hexdigest()[:8]


def count(sizes):
    """Return how many, and their size. Shared blocks make it a most, not a sum."""
    return f"{len(sizes)} worktree{'s' * (len(sizes) != 1)}, up to {sum(sizes) / GIGABYTE:.2f} GB"


def command(*words):
    return " ".join(["python3 -B", str(HERE / "garbage.py"), "--settings", str(tidy.FILE), *words])


def show():
    """Print the list with its totals, and the old sessions of Codex, which nothing removes yet."""
    now = world()
    items = each(lambda tree: judge(tree, now), now.trees)
    items.sort(key=lambda item: (not item[0], -item[1]))
    for goes, size, age, tree, why in items:
        word = "GOES " if goes else "stays"
        print(f"{word} {size / GIGABYTE:>7.2f} GB {age:>4.0f} d  {tree.folder}  {why}")
    for word, wanted in (("\nGarbage", True), ("Stays", False)):
        print(f"{word}: {count([size for goes, size, *_ in items if goes is wanted])}")
    logs = (path for one in sessions.CODEX for path in (Path.home() / one).rglob("rollout-*"))
    seen = [path.stat() for path in logs]
    old = [one.st_size / GIGABYTE for one in seen if time.time() - one.st_mtime > 30 * DAY]
    print(f"Sessions of Codex older than 30 days, all projects: {len(old)}, {sum(old):.1f} GB")
    agreed = "You agreed to these times. The next report of a morning removes what goes"
    ask = f"Nothing is removed before you agree to these times: {command('yes', code())}"
    print(agreed if state().get("yes") == code() else ask)


def remove():
    """Remove what is garbage and return the one line that says what went."""
    if state().get("yes") != code():
        if state().get("asked") == code():
            return "off, nobody agreed to its times"
        state(asked=code())
        return f"off. Show the user the list and ask once: {command()}"
    gone, wrong, now = [], [], world()
    for goes, size, _, tree, _ in each(lambda tree: judge(tree, now), now.trees):
        try:
            why = remove_one(tree) if goes else ""
        except FAULTS as error:
            why = project_list.reason(error)
        if why:
            wrong.append(f"{tree.folder}: {why}")
        elif goes:
            gone.append(size)
    tail = f". {len(wrong)} stayed: {'; '.join(wrong)}" if wrong else ""
    return project_list.short(f"removed {count(gone)}{tail}", 600)


def main():
    words = sys.argv[1:]
    if factory_settings.wants_paths():
        factory_settings.show([tidy.PIN, CHECKOUT, TREES, STATE], [CHECKOUT, TREES, STATE])
    elif why := stranger(SETTINGS) or ", ".join(strangers(CHECKOUT, SETTINGS["repository"])):
        sys.exit(f"REFUSED: {why}. Nothing was removed")
    elif not words:
        show()
    elif words == ["remove"]:
        print(remove())
    elif words == ["yes", code()]:
        state(yes=code())
        print("The next report of a morning removes what the list calls garbage")
    elif words[0] == "yes":
        sys.exit(f"REFUSED: this is not the code of the times of now. See the list: {command()}")
    else:
        sys.exit(__doc__)


if __name__ == "__main__":
    try:
        main()
    except FAULTS as error:
        sys.exit(f"Nothing was removed: {error}")
