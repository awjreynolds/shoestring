"""The garbage collector: list the worktrees that one project left behind, and remove merged ones.

usage: garbage.py --settings FILE [--paths | yes CODE | remove]
Without a word it only lists: size and place of each worktree, and why it is garbage or why it
stays. At the end stand the totals and the CODE of `[tidy]` in the settings.
  yes CODE  the user agrees. Another `[tidy]` has another code and needs a new yes
  remove    remove what the list calls garbage. cost.py calls it after the report of each morning.
            Without a yes it looks at nothing, and asks for one once for each code

A worktree goes when its branch and its exact commit are those of a merged pull request, and nothing
in it is nowhere else. All others stay. It looks at git, T3 and GitHub again directly before it
removes one. Branches and threads always stay, here and on GitHub.
"""

import collections
import concurrent.futures
import contextlib
import hashlib
import json
import operator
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

GIGABYTE = 10**9
LOOKS = 4
# GitHub gives no more rows than this for one question.
MOST = 1000
FORM = {"repository": str, "checkout": PLACE, "paths": {"worktrees": PLACE, OTHERS: str}}
# What a whole row of an answer has, each with its kinds. No text in it is empty.
COMMITS = ("headRefName", "headRefOid", "baseRefName")
REQUEST = {"number": [int], "isCrossRepository": [bool]} | {key: [str] for key in COMMITS}
THREAD = {key: [bool] for key in ("settled", "pinned", "snoozed")}
THREAD |= {key: [str] for key in ("threadId", "title", "status")}
PLACED = {"threadId": [str]} | {key: [str, type(None)] for key in ("worktreePath", "branch")}
# What git keeps in the git directory of a worktree until a merge, rebase or cherry-pick is over.
UNFINISHED = ("MERGE_HEAD", "CHERRY_PICK_HEAD", "sequencer", "rebase-merge", "rebase-apply")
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


def whole(rows, form, who):
    """Return the rows of an answer, or refuse when it is no list of whole rows."""
    if not isinstance(rows, list) or not all(
        isinstance(row, dict)
        and all(key in row and type(row[key]) in form[key] and row[key] != "" for key in form)
        for row in rows
    ):
        raise RuntimeError(f"{who} gave no list of whole rows")
    return rows


def each(look, rows):
    with concurrent.futures.ThreadPoolExecutor(LOOKS) as pool:
        return list(pool.map(look, rows))


def why_held(row):
    """Say why a thread still needs its folder, or nothing."""
    if job_rows.works(row):
        return "works"
    word = next((word for word in ("pinned", "snoozed") if row[word]), "")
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
        if place["threadId"] != row["threadId"]:
            raise RuntimeError(f"T3 gave another thread than {row['threadId']}")
        folder = place["worktreePath"]
        return row | {"folder": folder and Path(folder).resolve(), "branch": place["branch"]}

    return each(look, [row for row in rows if why_held(row)])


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
    """Return the bytes of a folder. A file with a second name elsewhere frees nothing here."""
    size = 0
    for place, _, files in os.walk(folder):
        for name in files:
            with contextlib.suppress(OSError):
                seen = os.lstat(os.path.join(place, name))
                size += seen.st_blocks * 512 if seen.st_nlink == 1 else 0
    return size


def fixed(tree, now):
    """Say what about the place of a worktree keeps it, or nothing."""
    top = tree.folder.resolve()
    if tree.locked is not None:
        return f"it is locked in git: {tree.locked or 'no reason given'}"
    if not (top / ".git").is_file():
        return "its folder or its link to git is gone, and git still lists it"
    if not top.is_relative_to(TREES):
        return f"it is not in {TREES}"
    if ROOT.is_relative_to(top):
        return "the factory runs from it"
    if tidy.twice(tree.branch, git):
        return f"the branch {tree.branch} is checked out in two folders"
    listed = [one.folder.resolve() for one in now.trees if one.folder != tree.folder]
    if inside := [one for one in listed if one.is_relative_to(top)] + tidy.inner(top):
        return f"a worktree or a repository lies in it: {inside[0]}"
    own = Path(git("rev-parse", "--absolute-git-dir", where=top))
    return next(
        (f"git is not finished in it: {one}" for one in UNFINISHED if (own / one).exists()), ""
    )


def claimed(tree, now):
    """Say which open pull request or thread needs a worktree, or nothing."""
    for row in now.opened:
        if {tree.head, tree.branch} & {row[name] for name in COMMITS}:
            return f"the pull request #{row['number']} is open"
    for row in now.threads:
        inside = row["folder"] and row["folder"].is_relative_to(tree.folder.resolve())
        if inside or row["branch"] == tree.branch:
            return f"the thread '{row['title']}' {why_held(row)}"
    return ""


def merged_by(tree, now):
    """Return the numbers of the merged pull requests with this branch and exactly this commit."""
    return [
        row["number"]
        for row in now.merged
        if (row["headRefName"], row["headRefOid"]) == (tree.branch, tree.head)
        and not row["isCrossRepository"]
        and row["baseRefName"] in tidy.KEPT
    ]


def judge(tree, now):
    """Return whether a worktree goes, its bytes, itself, and why.

    The look at its files is the last one.
    """
    merged = merged_by(tree, now)
    try:
        why = "" if merged else "no merged pull request"
        why = why or fixed(tree, now) or claimed(tree, now)
        why = why or tidy.obstacle(tree.folder, tree.head, git, operator.eq, CHECKOUT)
    except FAULTS as error:
        why = f"it could not be judged: {error}"
    return not why, measure(tree.folder), tree, why or f"merged in #{merged[0]}"


def remove_one(tree):
    """Look at everything again and remove a worktree that was judged. Say why it stays."""
    now = world()
    if tree not in now.trees:
        return "it is not the worktree of the list any more"
    goes, *_, why = judge(tree, now)
    if goes:
        git("worktree", "remove", str(tree.folder))
    return "" if goes else why


def agreed():
    """Return whether the user said yes to the code of now. This only reads."""
    return STATE.exists() and json.loads(STATE.read_text()).get("yes") == code()


def note(key):
    """Keep the code of now as the `yes`, or with those `asked`. Return whether it is new there."""
    with safe_write.change(STATE) as file:
        said = {"asked": []} | (json.loads(file.text) if file.text else {})
        new = code() not in said["asked"]
        said[key] = code() if key == "yes" else sorted({*said["asked"], code()})
        file.text = json.dumps(said) + "\n"
    return new


def code():
    """Return the code of what the settings give up."""
    return hashlib.sha256(json.dumps(tidy.SETTINGS.get("tidy")).encode()).hexdigest()[:8]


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
    for goes, size, tree, why in items:
        word = "GOES " if goes else "stays"
        print(f"{word} {size / GIGABYTE:>7.2f} GB  {tree.folder}  {why}")
    for word, wanted in (("\nGarbage", True), ("Stays", False)):
        print(f"{word}: {count([size for goes, size, *_ in items if goes is wanted])}")
    logs = (path for one in sessions.CODEX for path in (Path.home() / one).rglob("rollout-*"))
    seen = [path.stat() for path in logs]
    old = [one.st_size / GIGABYTE for one in seen if time.time() - one.st_mtime > 30 * 86_400]
    print(f"Sessions of Codex older than 30 days, all projects: {len(old)}, {sum(old):.1f} GB")
    yes = "You agreed. The next report of a morning removes what goes"
    print(yes if agreed() else f"Nothing is removed before you agree: {command('yes', code())}")


def remove():
    """Remove what is garbage and return the one line that says what went."""
    if not agreed():
        ask = f"off. Make one `delete` ask of the inbox as improve.md says, ask once: {command()}"
        return ask if note("asked") else "off, nobody agreed to it"
    gone, wrong, now = [], [], world()
    items = each(lambda tree: judge(tree, now), now.trees)
    for size, tree in [(size, tree) for goes, size, tree, _ in items if goes]:
        try:
            why = remove_one(tree)
        except FAULTS as error:
            why = project_list.reason(error)
        if why:
            wrong.append(f"{tree.folder}: {why}")
        else:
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
        note("yes")
        print("The next report of a morning removes what the list calls garbage")
    elif words[0] == "yes":
        sys.exit(f"REFUSED: this is not the code of now. See the list: {command()}")
    else:
        sys.exit(__doc__)


if __name__ == "__main__":
    try:
        main()
    except FAULTS as error:
        sys.exit(f"Nothing was removed: {error}")
