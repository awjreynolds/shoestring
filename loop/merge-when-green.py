"""Merge pull requests that the lead approved at one exact commit, once every check is green.

usage: merge-when-green.py --settings FILE [--paths] WORDS
  approve PR COMMIT --reviewer THREAD|"lead read it" [--read-checks] | run | go-on | dry [PR COMMIT]...
An approval holds the repository, the base and the commit. Another base or head, a red check or a
closed pull request ends it for good. Nothing else is merged, and nothing from a fork.
`approve` names the changed files that decide what the checks do. It refuses them without
--read-checks, which says that you read them. A pull request that changes such a file goes alone.
The settings name the bases, `work` and perhaps `release`, and the hosted runs that each needs:
[train] and [[machines.needs]]. A pull request into `release` goes alone and needs a green run of
each of its suites on its exact commit.
`run` joins all ready pull requests into `work` in the order of their approvals to one commit, a
train. It gets a branch and a pull request of its own, one hosted run when it changes the named
paths, and the required checks here. When all is green, that one pull request is merged. Later
approvals wait for the next train. A single one goes without a train.
An approved draft waits: nothing is joined, started or merged for it until it is ready for review.
A red train takes out the only member that changes a red file or what it imports, or else each one
goes alone.
When a merge is not in the approved base, or the base is not what was tested, nothing more is joined
or merged until you call `go-on`.
After a merge into `work`, `run` joins it into each other approved branch that conflicts with it
now, in its own folder. The approval moves to the joined commit only when it differs from a plain
merge in nothing but the digest files. Then `run` tidies up.
`run` also reads the log of each red check of every open pull request and tells the reason once.
`--paths` prints each path that this program would read or write, and does nothing.
`dry` looks once at the real state, with the given approvals added, and prints what `run` would do.
It says why a pull request goes alone.
It changes nothing.
Each call of git, gh and t3 names the repository or the folder of the settings.
"""

import contextlib
import datetime
import fcntl
import functools
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import grants
import red_runs
import rounds
import runners
import tidy
from own_repository import is_own, strangers
from red_runs import newest, results

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import factory_settings
import safe_write
from factory_settings import OTHERS, PATTERN, PLACE

# A table that is missing means that the project has none: no required checks here, no hosted runs.
FORM = {
    "repository": str,
    "checkout": PLACE,
    "paths": {"folder": PLACE, "goal": PLACE, "worktrees": PLACE, OTHERS: str},
    "train": {
        "work": str,
        "release?": str,
        "always": [str],
        "digests?": [str],
        "check_files": PATTERN,
    },
    "handover?": {
        "check": [str],
        "join?": [str],
        "statements?": {"command": [str], "file": str},
        OTHERS: str,
    },
    "machines?": {
        "workflow": str,
        "title": PATTERN,
        "needs": [{"base": str, "suites": [str], "changed": PATTERN}],
        OTHERS: str,
    },
}
NEVER = "(?!)"
FILE = factory_settings.chosen()
SETTINGS = factory_settings.read(FILE, FORM)
FOLDER = Path(SETTINGS["paths"]["folder"])
APPROVED = FOLDER / "approved.json"
STATE = FOLDER / "train.json"
ROUND = FOLDER / "merge-round"
LOCK = FOLDER / "merge.lock"
HALT = FOLDER / "merge-halt.txt"
JOIN = HERE / "join-push.sh"
LOG = Path(SETTINGS["paths"]["goal"])
REPO = SETTINGS["repository"]
CHECKOUT = Path(SETTINGS["checkout"])
WORK, RELEASE = SETTINGS["train"]["work"], SETTINGS["train"].get("release")
BASES = [base for base in (WORK, RELEASE) if base]
CHECKS = re.compile(SETTINGS["train"]["check_files"])
CHECK = [
    sys.executable if word == "python3" else word
    for word in SETTINGS.get("handover", {}).get("check", [])
]
MACHINES = SETTINGS.get("machines", {})
WORKFLOW, TITLE = MACHINES.get("workflow"), re.compile(MACHINES.get("title", NEVER))
DIGESTS = set(SETTINGS["train"].get("digests", []))
CONFLICT = "it conflicts with its base"
FORK = "it comes from a fork"
AWAY = "the base is now"
MERGED = "it is merged"
DRAFT = "it is a draft"
CHECKS_OF = "the checks of #"
STACK = "GitHub put it in a stack"
DONE = {"status": "completed"}
DRY = False
MINUTES = 15
JOIN_MINUTES = 60
FIND_MINUTES = 10
MERGED_MINUTES = 5
READY_MINUTES = 30
TRAIN_MINUTES = 100
TOLD = 500
ALWAYS = set(SETTINGS["train"]["always"])
FIELDS = "headRefOid,state,mergeable,mergeStateStatus,statusCheckRollup,baseRefName,isDraft"


def refuse(why):
    raise factory_settings.Refused(f"REFUSED: the settings {FILE} are refused: {why}")


def needs(rows):
    """Return what each base needs of the hosted runs.

    That is the one suite of `work` with the paths that need it, and the suites that each commit
    for `release` needs.
    """
    if not MACHINES:
        return "", re.compile(NEVER), []
    by_base = {row["base"]: row for row in rows}
    if len(rows) != len(BASES) or by_base.keys() != set(BASES):
        refuse(f"[[machines.needs]] must name {' and '.join(BASES)} once each")
    work, release = by_base[WORK], by_base.get(RELEASE, {"suites": []})
    if len(work["suites"]) != 1:
        refuse(f"{WORK} needs exactly one suite")
    if RELEASE and (not release["suites"] or release["changed"] != ".*"):
        refuse(f"{RELEASE} needs its suites for every path")
    return work["suites"][0], re.compile(work["changed"]), release["suites"]


def judge_settings():
    """Refuse settings with which git or gh would take the working folder, or nothing is tested."""
    if not re.fullmatch(r"[\w.-]+/[\w.-]+", REPO):
        refuse("repository must be OWNER/NAME")
    if not WORK or RELEASE in ("", WORK):
        refuse("train.work and train.release must be two branches. Without a release leave it out")
    if not ALWAYS and not CHECK:
        refuse("nothing would test a merge: train.always is empty and handover.check is missing")


def judge_title():
    """Refuse a title that does not accept the name of a run with its request at the end.

    Else no run of this program would ever count.
    """
    title, commit = MACHINES.get("title", ""), "0" * 40
    groups = re.match(r"(.*?)\((?!\?)[^()]*\)(.*?)\((?!\?)[^()]*\)", title)
    if not groups:
        refuse("machines.title needs a group for the suite and one for the commit")
    before, between = (re.sub(r"\\(.)", r"\1", text) for text in groups.groups())
    said = TITLE.fullmatch(f"{before.lstrip('^')}{SUITE}{between}{commit} {'0' * 16}")
    if not said or said.groups() != (SUITE, commit):
        refuse(
            "machines.title does not accept the request at the end of the name of a run. "
            f"Write: title = '{groups[0]}(?: \\S+)?'"
        )


judge_settings()
SUITE, LEAN, LONG = needs(MACHINES.get("needs", []))
if MACHINES:
    judge_title()
# With one of these git or gh would take another repository than that of the settings.
ELSEWHERE = "GIT_DIR GIT_WORK_TREE GIT_COMMON_DIR GIT_INDEX_FILE GIT_OBJECT_DIRECTORY GH_HOST"
for name in ELSEWHERE.split():
    os.environ.pop(name, None)


def output(*command):
    run = subprocess.run(
        command, check=False, capture_output=True, text=True, timeout=90, cwd=CHECKOUT
    )
    if run.returncode:
        raise RuntimeError(run.stderr.strip()[:300])
    return run.stdout


def gh(*args):
    return output("gh", *args, "-R", REPO)


def asked(kind, number, fields):
    """Return what GitHub says about one pull request (`pr`) or hosted run (`run`).

    An answer about another number or repository is an error, and so is one that leaves open
    whether a pull request is a draft.
    """
    row = json.loads(gh(kind, "view", str(number), "--json", f"{fields},url"))
    place = {"pr": "pull", "run": "actions/runs"}[kind]
    if made(place, row.get("url", "")) != str(number):
        raise RuntimeError(f"gh was asked for {kind} {number} of {REPO}, it gave {row.get('url')}")
    if "isDraft" in fields and not isinstance(row.get("isDraft"), bool):
        raise RuntimeError(f"GitHub does not say whether #{number} is a draft. Nothing was done")
    return row


def made(place, said):
    """Return the number in the address that gh prints for something new here, or ""."""
    found = re.search(rf"https://github\.com/{re.escape(REPO)}/{place}/(\d+)", said, re.IGNORECASE)
    return found[1] if found else ""


def api(path):
    return output("gh", "api", f"repos/{REPO}/{path}")


def t3(*args):
    return json.loads(output("t3", "thread", *args, "--json"))


def act(text, do):
    """Change something outside this program, or only print it in a dry run."""
    if DRY:
        print("WOULD", text)
    else:
        do()


def git(*args, where=None):
    """Return what git says in the checkout, or in another folder.

    What reaches GitHub first asks where `origin` leads from that folder.
    """
    if "origin" in args and (others := strangers(where or CHECKOUT, REPO)):
        raise RuntimeError(f"origin of {where or CHECKOUT} is {', '.join(others)}, not {REPO}")
    run = subprocess.run(
        ["git", *args],
        check=False,
        cwd=where or CHECKOUT,
        capture_output=True,
        text="-z" not in args,
        timeout=300,
    )
    if run.returncode:
        raise RuntimeError(f"git {args[0]}: {os.fsdecode(run.stderr).strip()[:300]}")
    return os.fsdecode(run.stdout) if "-z" in args else run.stdout.strip()


def judge_checkout():
    """Refuse a checkout whose `origin` is not the repository of the settings."""
    if not CHECKOUT.is_dir():
        refuse(f"checkout {CHECKOUT} is no folder")
    if others := strangers(CHECKOUT, REPO):
        refuse(f"origin of {CHECKOUT} is {', '.join(others)}, not {REPO} on GitHub")


# own_code.py asks it before new code takes over.
may_start = judge_checkout


def tip_of(base):
    """Return the newest commit of a branch on GitHub."""
    return git("ls-remote", "--exit-code", "origin", f"refs/heads/{base}").split()[0]


def fetch(number, base, commit):
    """Get the head and the base of a pull request and return the newest commit of the base."""
    tip = tip_of(base)
    git(
        "fetch",
        "-q",
        "--no-write-fetch-head",
        "origin",
        f"refs/heads/{base}",
        f"refs/pull/{number}/head",
    )
    git("cat-file", "-e", f"{commit}^{{commit}}")
    return tip


def holds(commit, tip):
    run = subprocess.run(
        ["git", "merge-base", "--is-ancestor", tip, commit],
        check=False,
        cwd=CHECKOUT,
        capture_output=True,
    )
    if run.returncode > 1:
        raise RuntimeError(f"git merge-base: {run.stderr.decode().strip()[:300]}")
    return run.returncode == 0


def plain(ours, theirs):
    """Return the tree and the exact names of any conflicting files."""
    merged = subprocess.run(
        ["git", "merge-tree", "--write-tree", "--name-only", "--no-messages", "-z", ours, theirs],
        check=False,
        cwd=CHECKOUT,
        capture_output=True,
        text=True,
        timeout=300,
    )
    if merged.returncode not in (0, 1):
        raise RuntimeError(f"git merge-tree: {merged.stderr.strip()[:300]}")
    result, *files = merged.stdout.rstrip("\0").split("\0")
    if merged.returncode and not files:
        raise RuntimeError("git merge-tree did not name the conflicts")
    return result, set(files)


def joined(tip, commit, words="Join an approved commit"):
    """Return the merge of a commit into a tip, or None when they conflict.

    Nothing outside the object store changes.
    """
    result, conflicts = plain(tip, commit)
    return (
        git("commit-tree", result, "-p", tip, "-p", commit, "-m", words) if not conflicts else None
    )


def tree(commit):
    return git("rev-parse", f"{commit}^{{tree}}")


def fault(result, tip):
    """Run the required checks on a merged result.

    Return "" when they are green, or what is wrong.
    """
    with tempfile.TemporaryDirectory(prefix="merged-result-") as folder:
        place = Path(folder) / "tree"
        try:
            git("worktree", "add", "-q", "--detach", str(place), result)
            run = subprocess.run(
                [*CHECK, tip],
                check=False,
                cwd=place,
                capture_output=True,
                text=True,
                timeout=60 * MINUTES,
            )
        except subprocess.TimeoutExpired:
            return f"No result in {MINUTES} minutes"
        finally:
            if place.exists():
                git("worktree", "remove", "--force", str(place))
    if run.returncode == 0 and f"REQUIRED CHECKS GREEN {result}" in run.stdout.splitlines():
        return ""
    lines = [
        line
        for line in (run.stdout + run.stderr).splitlines()
        if line.startswith(("FAIL", "NOT RUN"))
    ]
    return "; ".join(lines[:3]) or f"exit {run.returncode}"


def between(commit, tip):
    titles = git("log", "--first-parent", "--format=%s", f"{commit}..{tip}")
    return ", ".join(re.findall(r"^Merge pull request (#\d+)", titles, re.MULTILINE)) or tip


def changed(*between):
    return git("diff", "--name-only", "-z", "--no-renames", *between).split("\0")[:-1]


def check_files(commit, tip):
    """Return the files of the checks that a pull request changes."""
    return [name for name in changed(f"{tip}...{commit}") if CHECKS.fullmatch(name)]


def grant(base, commit):
    """Return an approval: this commit, into this base of this repository."""
    return {"repository": REPO, "base": base, "commit": commit}


def approve(number, commit, read, reviewer):
    rounds.own_state()
    if not grants.merges(rounds.LEAD["folder"]):
        raise SystemExit("REFUSED: grants.md says `merge = false`. Only the user allows merges")
    view = asked("pr", number, "baseRefName,isCrossRepository,isDraft")
    base = view["baseRefName"]
    if view["isCrossRepository"]:
        raise SystemExit(f"REFUSED: #{number} is not approved, {FORK}")
    if base not in BASES:
        raise SystemExit(f"REFUSED: #{number} is not approved, it goes into {base}")
    tip = fetch(number, base, commit)
    if found := check_files(commit, tip):
        print("This pull request changes files of the checks themselves:", *found, sep="\n  ")
        if not read:
            raise SystemExit("Read them, then approve again with the extra word --read-checks")
    with approvals() as table:
        table[number] = grant(base, commit) | {"reviewer": reviewer}
    if view["isDraft"]:
        print(f"#{number} is a draft. It is approved, and waits until it is ready for review")


def covered(checks):
    """Every result must be final, with a success for each required name."""
    done = all(state in red_runs.FINISHED for v in checks.values() for state in v)
    return done and {name for name, states in checks.items() if "SUCCESS" in states} >= ALWAYS


def judge(view, commit, base):
    """Return `merge`, `wait`, DRAFT, CONFLICT, or the reason that ends the approval."""
    if view["state"] != "OPEN":
        return f"it is {view['state'].lower()}"
    if view["headRefOid"] != commit:
        return f"the head is now {view['headRefOid']}"
    if view["baseRefName"] != base or base not in BASES:
        return f"{AWAY} {view['baseRefName']}, it was approved for {base}"
    checks, red = results(view)
    if red:
        return f"red: {', '.join(red)}"
    if view["isDraft"]:
        return DRAFT
    if view["mergeable"] == "CONFLICTING":
        return CONFLICT
    ready = view["mergeable"] == "MERGEABLE" and view["mergeStateStatus"] == "CLEAN"
    return "merge" if covered(checks) and ready else "wait"


def hindrance(view):
    """Return what a pull request without a red check still waits for."""
    rows = [
        (row.get("name") or row.get("context"), row.get("conclusion") or row.get("state"))
        for row in newest(view["statusCheckRollup"])
    ]
    late = sorted(
        {name for name, result in rows if result not in red_runs.FINISHED}
        | ALWAYS - {name for name, result in rows if result == "SUCCESS"}
    )
    return (
        f"without a result: {', '.join(late)}"
        if late
        else f"GitHub calls it {view['mergeable']}, {view['mergeStateStatus']}"
    )


def granted():
    """Return the approvals by number, each with its repository, base and commit."""
    table = json.loads(APPROVED.read_text()) if APPROVED.exists() else {}
    for number, row in table.items():
        if not isinstance(row, dict) or row.keys() - {"reviewer"} != grant("", "").keys():
            raise RuntimeError(
                f"{APPROVED}: #{number} has no base. Take it out and approve it again"
            )
    return table


def load():
    """Return the approved commit of each number."""
    return {number: row["commit"] for number, row in granted().items()}


def approved(number, base, commit, over=False):
    """Whether the approval of a pull request is exactly this repository, base and commit.

    Each join, recovery, merge and clean-up asks this first. `over` is for what is merged: its
    approval has been taken out, but another one in that place still forbids the act.
    """
    wanted = grant(base, commit)
    row = granted().get(number, wanted if over else {})
    return wanted.items() <= row.items()


@contextlib.contextmanager
def approvals():
    """Hold the one lock of the approvals and give the table.

    Its changes are saved at the end, never after an error.
    """
    path = APPROVED.with_suffix(".lock")
    with path.open("a") as lock:  # direct write: a lock, one act of GitHub can lie inside it
        fcntl.flock(lock, fcntl.LOCK_EX)
        table = granted()
        yield table
        if table != granted():
            write(APPROVED, table)


def write(path, table):
    safe_write.replace(path, json.dumps(table, indent=1))


def state():
    """Return what the program must still do and what it already told.

    join: approved pull requests that wait for a join.
    clean: merged ones that are not tidied up.
    runs: the hosted runs that this program judges, each with its pull requests.
    joining: the head before a join whose end is not noted yet.
    moved: the head before a join.
    repeated: when the failed jobs of a hosted run were asked for again, by run and attempt.
    trains: for each base what is tested and merged next, see `board`.
    ended: trains that are not cleared from GitHub yet.
    requests: each run of SUITE that this program asked for, by the commit it tests.
    alone: pull requests that a red train without a culprit left, each goes alone.
    waiting: approved ones that are not ready, with commit, time and whether the lead knows.
    drafts: approved pull requests that are drafts, each is told once.
    told: red checks that the lead knows, or None before the first look.
    """
    empty = {
        "join": [],
        "clean": {},
        "runs": {},
        "joining": {},
        "moved": {},
        "repeated": {},
        "told": None,
        "trains": {},
        "ended": [],
        "requests": {},
        "alone": [],
        "waiting": {},
        "drafts": [],
    }
    kept = json.loads(STATE.read_text()) if STATE.exists() else {}
    return {key: kept.get(key, value) for key, value in empty.items()}


def keep(base, **changes):
    """Note changes of the train of a base."""
    trains = state()["trains"]
    note(trains=trains | {base: trains[base] | changes})


def note(**changes):
    write(STATE, state() | changes)


def report(text):
    stamp, text = f"{datetime.datetime.now():%d %b %H:%M}", text.replace("\n", "\n    ")
    safe_write.append(LOG, f"- {stamp}: NEEDS LEAD merge: {text}")


def tested(run):
    """Return the suite and the commit that a hosted run tests, or nothing for another run."""
    title = TITLE.fullmatch(run["displayTitle"])
    return title.groups() if title else ()


def latest(runs, suite, commit):
    """Select the newest exact run regardless of the order GitHub returned."""
    exact = (run for run in runs if tested(run) == (suite, commit))
    return max(exact, key=lambda run: run["databaseId"], default=None)


def proofs(commit):
    """Each release suite needs a completed green run on this commit."""
    runs = newest_runs()
    verdict = "merge"
    for suite in LONG:
        run = latest(runs, suite, commit)
        if run and run["status"] != "completed":
            verdict = "wait"
        elif not run or run["conclusion"] != "success":
            return f"no green run of {suite} on this commit"
    return verdict


def heed(number, view):
    """Note whether an approved pull request is a draft, tell the lead once, and return the view."""
    known, own, draft = state()["drafts"], load(), view["isDraft"]
    if number in own and draft != (number in known):
        if draft:
            report(f"#{number} is approved and a draft. It waits until it is ready for review")
        kept = [other for other in known if other != number and other in own]
        note(drafts=[*kept, number] if draft else kept)
    return view


def draft_in(train):
    """Return which member of a train is a draft, or "". Then no new step of it may begin."""
    drafts = state()["drafts"]
    return next((f"#{number} is a draft" for number, _ in train["members"] if number in drafts), "")


def look(number, commit, base, view=None):
    view = view or heed(number, asked("pr", number, FIELDS))
    verdict = judge(view, commit, base)
    if verdict == "merge" and base == RELEASE and LONG:
        verdict = proofs(commit)
    return verdict


def strike(table, number, commit, why):
    """Tell why an approval ends and take it out, unless another commit is approved by now."""
    if table.get(number, {}).get("commit") == commit:
        report(f"PR {number} at {commit}: {why}")
        del table[number]


def end(number, commit, why):
    """End an approval, and forget that it goes alone."""
    with approvals() as table:
        strike(table, number, commit, why)
    note(alone=[other for other in state()["alone"] if other != number])


def conflict(number, commit, base):
    """Let a conflict with `work` be joined. A conflict with `release` ends the approval."""
    if base != WORK:
        end(number, commit, CONFLICT)
    elif number not in (waiting := state()["join"]):
        note(join=[*waiting, number])


def lean_changed(*between):
    return any(LEAN.fullmatch(name) for name in changed(*between))


def same_lean(old, commit):
    """Whether a tested commit is this one, or an ancestor of it with the same Lean files."""
    if old == commit:
        return True
    if subprocess.run(
        ["git", "cat-file", "-e", f"{old}^{{commit}}"],
        check=False,
        cwd=CHECKOUT,
        capture_output=True,
    ).returncode:
        return False
    return holds(commit, old) and not lean_changed(old, commit)


def restart(run, attempt):
    """Ask once for the failed jobs of one attempt again. Say whether the next one may still come.

    It is noted before, so that a restart of this program never asks twice.
    """
    asked_for, key = state()["repeated"], f"{run} {attempt}"
    if key not in asked_for:
        note(repeated=dict([*asked_for.items(), (key, time.time())][-TOLD:]))
        act(
            f"start the failed jobs of the hosted run {run} again",
            lambda: gh("run", "rerun", str(run), "--failed"),
        )
    return time.time() - state()["repeated"][key] < 60 * FIND_MINUTES


def again(base, train, run, attempt):
    """Ask for the failed jobs of a run of SUITE again, when its project may have one more.

    It waits for its room like a start, and never happens in a private repository. With a draft
    aboard nothing is asked for, and `lean` ends the train.
    """
    if f"{run} {attempt}" in state()["repeated"]:
        return restart(run, attempt)
    if draft_in(train):
        return True
    try:
        with door(base, train) as why:
            if why:
                return True
            keep(base, waits="")
            return not runners.is_private(REPO) and restart(run, attempt)
    except runners.Refused:
        return False


def every_run():
    """Return each run of the long checks, on all pages, in the form of `gh run list`."""
    fields = ("displayTitle", "status", "conclusion")
    rows = runners.every_run(REPO, WORKFLOW).items()
    return [{"databaseId": number} | dict(zip(fields, row)) for number, row in rows]


def newest_runs():
    """Return the newest runs of the long checks."""
    return json.loads(
        gh(
            "run",
            "list",
            "--workflow",
            WORKFLOW,
            "--limit",
            "200",
            "--json",
            "databaseId,displayTitle,status,conclusion",
        )
    )


def runs_for(commit, runs):
    """Return the runs of SUITE that count for a commit, each with the commit it tested."""
    rows = [(tested(run)[1], run) for run in runs if tested(run)[:1] == (SUITE,)]
    return [(old, run) for old, run in rows if same_lean(old, commit)]


def seek():
    """Look for each run that this program asked for, by its request and nothing else.

    What GitHub does not show stays open and is never asked for again, also when its list is not
    complete. After ten rounds the lead is told, once.
    """
    left = {key: row for key, row in state()["requests"].items() if not row["ended"]}
    for look_at in (newest_runs, every_run):
        try:
            runs = look_at() if left else []
        except runners.Lost:
            runs = []
        for commit, row in list(left.items()):
            for run in runs:
                if runners.has(run["displayTitle"], row["request"]):
                    seen(left.pop(commit), commit, run)
                    break
    for commit, row in left.items():
        mark(commit, missed=row["missed"] + 1)
        if row["missed"] + 1 == runners.TOLD_AFTER:
            report(
                f"{runners.TOLD_AFTER} times in a row GitHub did not show the run of {SUITE} on "
                f"{commit}, request {row['request']}. It is not started again and keeps its "
                "machines. What to do: loop/README.md, A start without an answer"
            )


def mark(commit, **changes):
    """Note changes of a request. Of the ended ones the newest TOLD stay."""
    table = state()["requests"]
    table[commit] = table.get(commit, {}) | changes
    old = [key for key, row in table.items() if row["ended"]][:-TOLD]
    note(requests={key: row for key, row in table.items() if key not in old})


def seen(row, commit, run):
    """Note the number and the end of a run that this program asked for."""
    number, ended = run["databaseId"], run["status"] == "completed"
    if row["missed"] or [row["run"], row["ended"]] != [number, ended]:
        mark(commit, run=number, ended=ended, missed=0)
    for base, train in state()["trains"].items():
        if train["commit"] == commit and train["run"] != number:
            keep(base, run=number)


def room(base, train, listed):
    """Return why the run of a train waits for machines, or nothing. It needs the lock of `runners`.

    Without a list of projects nobody shares the machines, and only `runs_at_once` counts. Raises
    Refused when the run can never start.
    """
    own, why = runners.project("", FILE), ""
    runs, still = runners.runs_of(own), runners.open_runs(own)
    load = runners.load_of(own, runs, still, runners.MACHINES)
    since = train.get("waits") or runners.now().isoformat()
    if listed:
        others = runners.look_around(own, report)
        size = own.suites.get(SUITE, others.limit)
        if size > others.limit:
            raise runners.Refused(f"it needs {size} machines, and the limit is {others.limit}")
        load = runners.load_of(own, runs, still, others.limit)
        turn = (runners.turn(own, runs), since)
        ahead = [need for place, asked, need in others.line if (place, asked) < turn]
        why = runners.hindrance(others, runners.joined(others.load, load), size, ahead)
    if len(load.long) >= own.runs_at_once:
        why = f"{len(load.long)} of {own.runs_at_once} long checks of this project run"
    if why:
        keep(base, waits=since)
    return why


@contextlib.contextmanager
def door(base, train):
    """Give why a run of a train waits, or nothing. Until the end nobody else counts or starts."""
    listed = runners.place().exists()
    try:
        with runners.lock() if listed else contextlib.nullcontext():
            yield room(base, train, listed)
    except factory_settings.Refused as error:
        raise RuntimeError(str(error)) from error


def begin(base, train):
    """Start the run of a train when there is room for it.

    Return what it waits for, or the line of a refusal.
    """
    try:
        with door(base, train) as why:
            if why:
                return f"{SUITE} waits: {why}"
            start(base, train["commit"])
    except runners.Refused as error:
        return [f"the {SUITE} run was not started: {error}"]
    return f"{SUITE} is not listed yet"


def hosted(number):
    """Return a hosted run by its number, or None when GitHub does not know it."""
    try:
        return asked("run", number, "databaseId,displayTitle,status,conclusion")
    except RuntimeError as error:
        if "HTTP 404" in str(error):
            return None
        raise


def start(base, commit):
    """Start SUITE on a commit, once and never again.

    Its request is noted before. Its number is noted too, so that only this one is ever cancelled.
    """

    def written(request):
        mark(commit, request=request, run=0, missed=0, ended=False)
        keep(base, waits="")

    try:
        number = runners.start(REPO, WORKFLOW, WORK, written, commit=commit, suite=SUITE)
    except runners.Refused:
        note(requests={key: row for key, row in state()["requests"].items() if key != commit})
        raise
    if number:
        mark(commit, run=number)
        keep(base, run=number)


def runs_of(commit):
    """Prefer the latest exact run. Only fall back to ancestors after checking all pages."""
    row, own = state()["requests"].get(commit), []
    if row and row["run"] and (run := hosted(row["run"])):
        seen(row, commit, run)
        own.append(run)
    for look_at in (newest_runs, every_run):
        runs = look_at()
        if exact := latest([*own, *runs], SUITE, commit):
            return [(commit, exact)]
    return runs_for(commit, runs)


def lean(base, train):
    """Return "" when the Lean files of a train are proved or untouched.

    Else return what it waits for, or the lines of a red run.
    """
    if base != WORK or not lean_changed(train["tip"], train["result"]):
        return ""
    commit = train["commit"]
    try:
        own = runs_of(commit)
    except runners.Lost:
        return f"nobody knows whether {SUITE} ran on {commit}, GitHub does not list every run"
    label = f"{train['pull']} (train of {names(train)})" if train["ref"] else train["pull"]
    note(runs=state()["runs"] | {str(run["databaseId"]): label for _, run in own})
    if any(run["status"] == "completed" and run["conclusion"] == "success" for _, run in own):
        return ""
    if going := [run["status"] for _, run in own if run["status"] != "completed"]:
        return f"{SUITE} is {going[0]}"
    exact = [run["databaseId"] for old, run in own if old == commit]
    if exact:
        lines = red_runs.explain(exact[0], api, functools.partial(again, base, train))
        if lines is not None:
            return [f"red: {SUITE}", *lines]
        if why := draft_in(train):
            return why
        waits = state()["trains"][base].get("waits")
        return f"{SUITE} waits for room to run again" if waits else f"{SUITE} runs again"
    known = state()["requests"]
    if commit in known and known[commit]["ended"]:
        mark(commit, ended=False)
    still = [old for old, row in known.items() if old == commit or not row["ended"]]
    if any(same_lean(old, commit) for old in still):
        return f"{SUITE} is not listed yet"
    return draft_in(train) or begin(base, train)


def imported(files, commit):
    """Return Lean files with everything of the repository that they import, directly or not."""
    every = set(git("ls-tree", "-r", "--name-only", commit).splitlines())
    found, left = set(), list(files)
    while left:
        if (name := left.pop()) not in found:
            found.add(name)
            text = git("show", f"{commit}:{name}") if name in every else ""
            modules = re.findall(
                r"^(?:public )?(?:meta )?import (?:all )?([\w.]+)", text, re.MULTILINE
            )
            left += [module.replace(".", "/") + ".lean" for module in modules]
    return found


def names(train):
    return ", ".join(f"#{number}" for number, _ in train["members"])


def scrap(base, why, **changes):
    """Forget the train of a base, with other changes in the same step.

    `sweep` clears it from GitHub and says why it ended.
    """
    now = state()
    train = now["trains"].pop(base)
    note(
        trains=now["trains"],
        ended=[*now["ended"], train | {"why": why}] if train["ref"] else now["ended"],
        **changes,
    )


def leave(base, train, why):
    """End a train whose members are not at fault.

    A single pull request is simply looked at again.
    """
    if train["ref"]:
        report(f"train {names(train)} ends, {why}. What is still approved waits for a new test")
    elif why == STACK:
        end(*train["members"][0], f"{STACK}. Close it and open a new one with the same commit")
    scrap(base, why)


def derail(base, train, lines):
    """End a red train and the approval of the only member that touches what is red.

    Without such a one each goes alone.
    """
    members, tip = train["members"], train["tip"]
    red = imported(re.findall(r"[\w./-]+\.lean\b", "\n".join(lines)), train["commit"])
    guilty = [
        row
        for row in members
        if len(members) == 1
        or any(
            name in red or red and LEAN.fullmatch(name) and not name.endswith(".lean")
            for name in changed(f"{tip}...{row[1]}")
        )
    ]
    why = "\n".join([lines[0], *red_runs.short(lines[1:])])
    alone = []
    if train.get("regenerated"):
        guilty = []
    if len(guilty) == 1:
        end(*guilty[0], why)
    else:
        report(f"train {names(train)}: {why}\nNo single one is at fault, each goes alone now")
        alone = [number for number, _ in members]
    scrap(base, "a check of it was red", alone=[*state()["alone"], *alone])


def sweep():
    """Clear ended trains from GitHub.

    That is the open pull request, the run that this program started and the unmoved branch.
    """
    for train in state()["ended"]:
        pull, run, ref = train["pull"], train["run"], train["ref"]
        if train["why"] and pull and asked("pr", pull, "state")["state"] == "OPEN":
            act(
                f"close #{pull}",
                lambda pull=pull, said=f"This train was not merged: {train['why']}.": gh(
                    "pr", "close", pull, "--comment", said
                ),
            )
        if train["why"] and run and (hosted(run) or DONE)["status"] != "completed":
            act(f"cancel the hosted run {run}", lambda run=run: gh("run", "cancel", str(run)))
        there = git("ls-remote", "origin", ref).split()[:1]
        if there == [train["commit"]]:
            act(
                f"delete {ref} on GitHub",
                lambda ref=ref, commit=train["commit"]: tidy.drop_remote(ref, commit, git),
            )
        elif there:
            report(f"{ref} stays on GitHub, it is at {there[0]} and that is not from this program")
        note(ended=state()["ended"][1:])


def beyond(commit, new):
    """Return what a commit has beyond a plain merge of `work` into an approved one, or None."""
    parents = git("show", "-s", "--format=%P", new).split()
    if (
        len(parents) != 2
        or parents[0] != commit
        or not holds(f"refs/remotes/origin/{WORK}", parents[1])
    ):
        return f"it is not one merge of {WORK} into the approved commit"
    other = sorted(set(changed(plain(*parents)[0], new)) - DIGESTS)
    return f"it differs from a plain merge in {', '.join(other[:5])}" if other else None


def run_join(folder):
    """Run join-push.sh in a folder. Return "" when it pushed, or its last lines."""
    with subprocess.Popen(
        ["bash", str(JOIN), "--settings", str(FILE), str(folder)],
        cwd=folder,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        start_new_session=True,
    ) as run:
        try:
            said, _ = run.communicate(timeout=60 * JOIN_MINUTES)
        except subprocess.TimeoutExpired:
            os.killpg(run.pid, signal.SIGTERM)
            return f"no result in {JOIN_MINUTES} minutes"
    return (
        ""
        if run.returncode == 0
        else "\n".join(said.strip().splitlines()[-5:]) or f"exit {run.returncode}"
    )


def join(number, commit, branch):
    """Join `work` into one approved branch. Move the approval to the result, or end it."""
    if not approved(number, WORK, commit):
        return
    tip = fetch(number, WORK, commit)
    if holds(commit, tip):
        return
    folder = tidy.folder_of(branch, git)
    if not folder:
        if joined(tip, commit) is None:
            end(number, commit, f"{CONFLICT}, and no folder has the branch {branch}")
        return
    if not is_own(CHECKOUT, folder):
        end(number, commit, f"{WORK} is newer, and {folder} is no worktree of {CHECKOUT}")
        return
    if git("rev-parse", "HEAD", where=folder) != commit:
        end(number, commit, f"{WORK} is newer, and {folder} is not at the approved commit")
        return
    if others := strangers(folder, REPO):
        end(number, commit, f"{WORK} is newer, and origin of {folder} is {', '.join(others)}")
        return
    if DRY:
        act(f"join {WORK} into #{number} in {folder}", None)
        return
    rounds.between()
    note(joining=state()["joining"] | {number: commit})
    why = run_join(folder)
    new = git("rev-parse", "HEAD", where=folder)
    if why:
        unpushed = "" if new == commit else f", {new} is only in its folder"
        end(number, commit, f"not joined with {WORK}{unpushed}: {why}")
    else:
        settle(number, commit, new)


def settle(number, commit, new):
    """Move an approval to the pushed head of its join when that is a plain merge, or end it."""
    if not approved(number, WORK, commit):
        return
    if reason := beyond(commit, new):
        end(number, commit, f"joined with {WORK} as {new}, read it: {reason}")
        return
    note(moved=state()["moved"] | {number: commit})
    with approvals() as table:
        if approved(number, WORK, commit):
            table[number]["commit"] = new


def riding():
    return {number for train in state()["trains"].values() for number, _ in train["members"]}


def joins():
    """Do the joins that wait, one after the other. A member of a train keeps its head.

    None begins for a draft: `approved_ones` finds its conflict again when it is ready for review.
    A join that was cut off after its push is found by the head of its branch on GitHub.
    """
    for number in state()["join"]:
        commit = load().get(number, "")
        if not approved(number, WORK, commit):
            commit = ""
        if commit and number in riding():
            continue
        if commit:
            fields = "state,headRefOid,baseRefName,headRefName,isCrossRepository,isDraft"
            view = heed(number, asked("pr", number, fields))
            if view["isCrossRepository"]:
                end(number, commit, f"it is not joined with {WORK}, {FORK}")
            elif (view["state"], view["baseRefName"]) == ("OPEN", WORK):
                branch, head = view["headRefName"], commit
                if state()["joining"].get(number) == commit:
                    head = git("ls-remote", "origin", f"refs/heads/{branch}")[:40] or commit
                if head != commit:
                    fetch(number, WORK, commit)
                    settle(number, commit, head)
                elif view["headRefOid"] == commit and not view["isDraft"]:
                    join(number, commit, branch)
        now = state()
        note(
            join=[other for other in now["join"] if other != number],
            joining={other: old for other, old in now["joining"].items() if other != number},
        )


def strange(number, commit, base):
    report(
        f"PR {number} at {commit} is in {base}. "
        f"NOT CLEANED UP: the approval of #{number} is another one"
    )


def landed(members, base):
    """Take merged ones out of the approvals.

    Return what is to be noted: they need tidying up, the conflicting ones a join.
    """
    own = []
    with approvals() as table:
        for number, commit in members:
            if not approved(number, base, commit, over=True):
                strange(number, commit, base)
                continue
            table.pop(number, None)
            own.append((number, commit))
    now, gone = state(), dict(members)
    late = [
        other
        for other, commit in load().items()
        if base == WORK
        and approved(other, WORK, commit)
        and not regenerates(base)
        and joined(f"refs/remotes/origin/{WORK}", commit) is None
    ]
    waiting = [*now["join"], *(other for other in late if other not in now["join"])]
    return {
        "clean": now["clean"] | {number: [commit, base, time.time()] for number, commit in own},
        "join": waiting,
        "alone": [number for number in now["alone"] if number not in gone],
    }


def tidied(view, number, commit, base):
    """Tidy up after a merge. Return what is gone, or why it stays."""
    if view["isCrossRepository"]:
        return f"NOT CLEANED UP: {FORK}"
    branch = view["headRefName"]
    try:
        used = [
            f"#{row['number']}"
            for side in ("--head", "--base")
            for row in json.loads(
                gh("pr", "list", side, branch, "--limit", "1", "--json", "number")
            )
        ]
        tip = fetch(number, base, commit)
        return tidy.clean(branch, tip, used, git, t3, holds, act, CHECKOUT)
    except (RuntimeError, OSError, subprocess.TimeoutExpired, TypeError, ValueError) as error:
        return f"NOT CLEANED UP: {error}"


def carried(commit, base, known):
    """Return the other pull requests that came into the base inside this one, as rows to clean.

    The head of a stacked one is a commit of the approved one, so GitHub calls both merged. Only
    those with a folder here count, and none of `known`.
    """
    folders = {row.get("branch", "").removeprefix("refs/heads/") for row in tidy.worktrees(git)}
    fields = "number,state,headRefName,headRefOid,isCrossRepository"
    asked_for = ("--state", "all", "--base", base, "--limit", "300", "--json", fields)
    rows = [
        row
        for row in json.loads(gh("pr", "list", *asked_for))
        if row["headRefName"] in folders - {""}
        and str(row["number"]) not in known
        and not row["isCrossRepository"]
        and row["state"] != "CLOSED"
    ]
    inside = set(git("rev-list", commit).split()) if rows else set()
    return {
        str(row["number"]): [row["headRefOid"], base, time.time()]
        for row in rows
        if row["headRefOid"] in inside
    }


def finish():
    """Tidy up after each merge and tell the lead in one line.

    GitHub gets MERGED_MINUTES to call a member merged. What a member carried gets its turn in the
    next round.
    """
    members = state()["clean"]
    for number, (commit, base, since) in members.items():
        more = {}
        ours = approved(number, base, commit, over=True)
        view = asked("pr", number, "headRefName,state,isCrossRepository") if ours else {}
        if not ours:
            strange(number, commit, base)
        elif view["state"] == "MERGED":
            more = carried(commit, base, members)
            report(f"PR {number} at {commit}: MERGED. {tidied(view, number, commit, base)}")
        elif time.time() - since < 60 * MERGED_MINUTES:
            continue
        else:
            known = "still open, close it" if view["state"] == "OPEN" else "closed, tidy up"
            report(f"PR {number} at {commit} is in {base}, but its pull request is {known} by hand")
        left = {key: value for key, value in state()["clean"].items() if key != number}
        note(clean=more | left)


def red_rows(view, commit):
    """Return the red checks by hosted run, each with a key.

    A check that only sums up others is left out beside them.
    """
    found = {}
    for row in newest(view["statusCheckRollup"]):
        name, result = (
            row.get("name") or row.get("context"),
            row.get("conclusion") or row.get("state") or "",
        )
        if result.upper() in red_runs.RED:
            run = re.search(r"/runs/(\d+)/job/", row.get("detailsUrl") or "")
            key = f"{commit} {name} {row.get('completedAt') or ''}"
            found.setdefault(run and run[1], {})[key] = name
    return {
        run: {key: name for key, name in rows.items() if name not in red_runs.SUMMARIES} or rows
        for run, rows in found.items()
    }


def reds(view, commit, *, optional=False, repeat=restart):
    """Return the reasons of the red checks that are news, and their keys for `heard`.

    The keys are None while one of them runs again and nothing else is news.
    """
    lines, keys, again = [], [], False
    for run, rows in red_rows(view, commit).items():
        told = state()["told"] or []
        if rows.keys() <= set(told):
            continue
        try:
            reasons = red_runs.explain(run, api, repeat) if run else list(rows.values())
        except (RuntimeError, subprocess.TimeoutExpired, json.JSONDecodeError) as error:
            if not optional:
                raise
            reasons = [f"Cannot read run {run}: {error}. Check the failed jobs on GitHub"]
        if reasons is None:
            again = True
            continue
        lines += reasons
        keys += rows
    return red_runs.short(lines), None if again and not keys else keys


def heard(keys):
    """Note red checks that the lead was told, only after the line: a notice may come twice."""
    told = state()["told"] or []
    if new := [key for key in keys if key not in told]:
        note(told=[*told, *new][-TOLD:])


def others():
    """Tell the reason of each new red check of the open pull requests.

    Those that are approved or a train are left out.
    """
    fields = "number,headRefName,isCrossRepository,headRefOid,statusCheckRollup"
    pulls = [
        pull
        for pull in json.loads(gh("pr", "list", "--limit", "100", "--json", fields))
        if str(pull["number"]) not in load()
        and (pull["isCrossRepository"] or not pull["headRefName"].startswith("train/"))
    ]
    if state()["told"] is None:
        note(
            told=[
                key
                for pull in pulls
                for rows in red_rows(pull, pull["headRefOid"]).values()
                for key in rows
            ]
        )
    for pull in pulls:
        lines, keys = reds(pull, pull["headRefOid"], optional=True)
        if lines := [line for line in lines if not line.endswith(f": {red_runs.CANCELLED}")]:
            report(
                "\n".join(
                    [f"PR {pull['number']} at {pull['headRefOid']}, not approved: red", *lines]
                )
            )
        heard(keys or [])


def regenerates(base):
    hand = SETTINGS.get("handover", {})
    return bool(
        base == WORK and DIGESTS and hand.get("join") and hand.get("statements", {}).get("command")
    )


def generate(folder, command):
    done = subprocess.run(
        command, cwd=folder, timeout=60 * JOIN_MINUTES, capture_output=True, text=True, check=False
    )
    if done.returncode:
        raise RuntimeError(f"{command[0]} failed: {(done.stdout + done.stderr).strip()[-300:]}")


def regenerate(rows, tip, folder):
    """Join in order, permitting differences only in declared generated files."""
    hand = SETTINGS["handover"]
    previous = tip
    chosen = []
    for number, commit in rows:
        expected, conflicts = plain(previous, commit)
        if previous != tip:
            conflicts |= plain(tip, commit)[1]
        if other := conflicts - DIGESTS:
            end(
                number,
                commit,
                f"conflicts in {', '.join(sorted(other))}. Resolve and approve again",
            )
            continue
        rounds.between()
        generate(folder, [*hand["join"], commit])
        result = git("rev-parse", "HEAD", where=folder)
        if other := set(changed(expected, result)) - DIGESTS:
            raise RuntimeError(f"join changed {', '.join(sorted(other))}")
        if git("status", "--porcelain", where=folder):
            raise RuntimeError(f"join left uncommitted files at #{number}")
        fast_forward = result == commit and holds(commit, previous)
        if not fast_forward and git("show", "-s", "--format=%P", result).split() != [
            previous,
            commit,
        ]:
            raise RuntimeError(f"unexpected parents after joining #{number}")
        chosen.append((number, commit, result))
        previous = result
    if len(chosen) < 2:
        return []
    statements = hand["statements"]
    generate(folder, statements["command"])
    if git("rev-parse", "HEAD", where=folder) != result:
        raise RuntimeError("comparison moved HEAD")
    git("add", "-A", where=folder)
    tree = git("write-tree", where=folder)
    if other := set(changed(result, tree)) - {statements["file"]}:
        raise RuntimeError(f"comparison changed {', '.join(sorted(other))}")
    if tree != git("rev-parse", f"{result}^{{tree}}"):
        result = git("commit-tree", tree, "-p", result, "-m", "Compare statements")
        chosen[-1] = (*chosen[-1][:2], result)
    return chosen


def together(rows, tip):
    """Keep each worker's branch intact. A failed join leaves the approvals for single runs."""
    if not DRY:
        try:
            with tempfile.TemporaryDirectory(prefix="train-") as top:
                folder = Path(top) / "tree"
                git("worktree", "add", "-q", "--detach", str(folder), tip)
                try:
                    if chosen := regenerate(rows, tip, folder):
                        return chosen
                finally:
                    git("worktree", "remove", "--force", str(folder))
        except (RuntimeError, OSError, subprocess.TimeoutExpired) as error:
            report(f"Train not pushed: {error}. Each goes alone now")
    approved_now = load()
    note(alone=[*state()["alone"], *(n for n, _ in rows if n in approved_now)])
    return []


def group(ready, tip, base):
    """Choose what is tested together.

    Return each (number, commit, result), without those that conflict with the base.
    """
    chosen, result = [], tip
    candidates = [(n, c) for n, c in ready if not check_files(c, tip)] if regenerates(base) else []
    for number, commit in ready:
        if joined(tip, commit) is None:
            if len(candidates) > 1 and (number, commit) in candidates:
                return together(candidates, tip), True
            conflict(number, commit, base)
            continue
        alone = bool(check_files(commit, tip))
        if chosen and alone:
            continue
        following = joined(result, commit, f"Merge #{number} into the train")
        if not following and len(candidates) > 1 and (number, commit) in candidates:
            return together(candidates, tip), True
        if following:
            chosen.append((number, commit, following))
            result = following
        if alone:
            break
    return chosen, False


def outdated(number, commit, result, tip):
    """Whether a single one would land with Lean files that no run on its head can prove.

    It is joined first, or ends.
    """
    if not lean_changed(tip, result) or not lean_changed(commit, result):
        return False
    branch = asked("pr", number, "headRefName")["headRefName"]
    if tidy.folder_of(branch, git):
        note(join=[*state()["join"], number])
    else:
        end(
            number,
            commit,
            f"{WORK} has other Lean files, and no folder has the branch {branch} to join them",
        )
    return True


def apart(number, base):
    """Return why a pull request joins no train whatever it changes, or ""."""
    if base != WORK:
        return f"{base} takes no trains"
    if number in state()["alone"]:
        return "its last train was red without a culprit or could not be built"
    return ""


def board(ready, base):
    """Choose what goes together into a base and note it as its train.

    Conflicting generated files are rebuilt in a temporary worktree.

    A train has members, the tip of the base, the tested commit and the result that lands. Two or
    more members get a commit, a branch (ref) and a pull request (pull) of their own. A single one
    goes as its own pull request.
    """
    alone = [row for row in ready if apart(row[0], base)][:1]
    rows = alone or ready
    for number, commit in rows:
        tip = fetch(number, base, commit)
    chosen, regenerated = group(rows, tip, base) if rows else ([], False)
    if not chosen or len(chosen) == 1 and base == WORK and outdated(*chosen[0], tip):
        return
    number, commit, result = chosen[-1]
    own = (
        {"pull": number, "commit": commit, "ref": ""}
        if len(chosen) == 1
        else {"pull": "", "commit": result, "ref": f"refs/heads/train/{base}-{result[:12]}"}
    )
    train = {
        "members": [row[:2] for row in chosen],
        "tip": tip,
        "result": result,
        "run": 0,
        "stage": "",
        "since": time.time(),
        "told": False,
    }
    if regenerated:
        train["regenerated"] = True
    note(trains=state()["trains"] | {base: train | own})


def open_pull(base, train):
    """Give a train its new branch and its pull request.

    Return the number, or "" when the name of the branch is taken.
    """
    ref, commit = train["ref"], train["commit"]
    branch = ref.removeprefix("refs/heads/")
    there = git("ls-remote", "origin", ref).split()[:1]
    if there and there != [commit]:
        return ""
    if not there:
        git("push", "-q", f"--force-with-lease={ref}:", "origin", f"{commit}:{ref}")
    rows = json.loads(
        gh("pr", "list", "--head", branch, "--state", "all", "--json", "number,isCrossRepository")
    )
    found = [str(row["number"]) for row in rows if not row["isCrossRepository"]]
    if not found:
        text = "\n".join(f"- #{number} at {head}" for number, head in train["members"])
        said = gh(
            "pr",
            "create",
            "--base",
            base,
            "--head",
            branch,
            "--title",
            f"Merge train: {names(train)}",
            "--body",
            text,
        )
        found = [made("pull", said)]
        if not found[0]:
            raise RuntimeError(f"gh names no new pull request for {branch}: {said.strip()!r}")
    if (head := asked("pr", found[0], "headRefName")["headRefName"]) != branch:
        raise RuntimeError(f"#{found[0]} is of the branch {head}, not of {branch}")
    keep(base, pull=found[0])
    return found[0]


def broken(base, train):
    """Return why a train is no longer what was approved on top of its base, or ""."""
    if lost := [number for number, head in train["members"] if not approved(number, base, head)]:
        return f"#{lost[0]} is no longer approved at that commit"
    return "" if tip_of(base) == train["tip"] else f"{base} changed"


def unfit(number, commit, base, table):
    """Return why a member may not land now, or "". Another base ends its approval at once."""
    view = asked("pr", number, "state,headRefOid,baseRefName,statusCheckRollup,isDraft")
    if (view["state"], view["headRefOid"]) != ("OPEN", commit):
        return f"#{number} changed on GitHub"
    if (into := view["baseRefName"]) != base:
        strike(table, number, commit, f"{AWAY} {into}, it was approved for {base}")
        return f"#{number} goes into {into} now"
    if view["isDraft"]:
        return f"#{number} is a draft"
    checks, red = results(view)
    if red:
        return f"#{number} is red: {', '.join(red)}"
    return "" if covered(checks) else CHECKS_OF + number


def land(base, train):
    """Merge a tested train while no approval can change.

    Return "", the checks that it waits for (`CHECKS_OF`), or why it cannot be merged. The pull
    request that is merged is looked at last. GitHub itself only refuses another head.
    """
    with approvals() as table:
        for number, commit in train["members"]:
            if why := unfit(number, commit, base, table):
                return why
        if why := broken(base, train):
            return why
        verdict = look(train["pull"], train["commit"], base)
        if verdict.startswith(AWAY):
            strike(table, train["pull"], train["commit"], verdict)
            return verdict
        if verdict != "merge":
            return CHECKS_OF + train["pull"]
        if not grants.merges(rounds.LEAD["folder"]):
            why = "grants.md no longer allows merges. Ask the user before approving again"
            for number, commit in train["members"]:
                strike(table, number, commit, why)
            return why
        keep(base, landing=time.time())
        try:
            gh("pr", "merge", train["pull"], "--merge", "--match-head-commit", train["commit"])
        except RuntimeError as error:
            if "Head branch was modified" in str(error):
                keep(base, landing=None)
            if "part of a stack" not in str(error):
                raise
            return STACK
        keep(base, landed=True)
    return ""


def halt(text):
    """Stop all joins and merges until the lead calls `go-on`."""
    safe_write.replace(HALT, text + "\n")
    tell_halt("STOPPED")


def tell_halt(word):
    report(
        f"{word}: {HALT.read_text().strip()}. "
        f"Nothing is merged until you read it and call: {Path(__file__).name} go-on"
    )


def missing(base, train):
    """Return True when a lost merge call should go through the checks once more.

    Only an unchanged open pull after the full wait permits a retry. A confirmed
    merge into the right base gets the same time for the branch to catch up.
    """
    train = state()["trains"][base]
    view = asked("pr", train["pull"], "state,baseRefName,headRefOid")
    into = view["baseRefName"]
    waiting = time.time() - train["landing"] < 60 * MERGED_MINUTES
    if view["state"] != "MERGED" and not train.get("landed"):
        if into == base and waiting:
            return False
        if (
            view["state"] == "OPEN"
            and into == base
            and view["headRefOid"] == train["commit"]
            and not train.get("retried")
        ):
            report(
                f"#{train['pull']} is still open into {base} at {train['commit']}. "
                "Keeping approvals for one retry after the checks and grant are verified again"
            )
            keep(base, landing=None, retried=True)
            return True
        halt(
            f"the result of merging #{train['pull']} into {base} is unknown. "
            f"GitHub names {into} as its base. Check both on GitHub"
        )
        for number, commit in train["members"]:
            end(number, commit, f"check the merge into {base} before approving again")
        scrap(base, "")
        return False
    if into == base and waiting:
        linger(base, train, f"GitHub calls it merged, but {base} does not show it")
        return False
    halt(
        f"#{train['pull']} at {train['commit']} was merged for {names(train)} and is not in {base}. "
        f"GitHub names {into} as its base"
    )
    for number, commit in train["members"]:
        end(number, commit, f"its merge is not in {base}, look for it in {into}")
    scrap(base, "")
    return False


def arrive(base, train):
    """Whether a train is in its base.

    Then note that, and stop all merges when the base is not what was tested.
    """
    new = fetch(train["pull"], base, train["commit"])
    if not holds(new, train["commit"]):
        return False
    if tree(new) != tree(train["result"]):
        halt(f"{base} at {new} differs from the tested result {train['result']} of {names(train)}")
    scrap(base, "", **landed(train["members"], base))
    return True


def linger(base, train, stage):
    """Note what a train waits for. Tell the lead once when that is the same for TRAIN_MINUTES."""
    if stage != train["stage"]:
        keep(base, stage=stage, since=time.time(), told=False)
    elif not train["told"] and time.time() - train["since"] > 60 * TRAIN_MINUTES:
        report(f"train {names(train)} did not move for {TRAIN_MINUTES} minutes: {stage}")
        keep(base, told=True)


def ride(base, green, tested):
    """Take a train as far as it goes now: its pull request, its tests side by side, its merge."""
    train = state()["trains"][base]
    if HALT.exists():
        return
    if any(row.get("landing") for row in state()["trains"].values()):
        return
    if DRY:
        act(f"test and merge into {base}: {names(train)}", None)
        return
    if tip_of(base) != train["tip"] and train["pull"] and arrive(base, train):
        return
    if why := broken(base, train) or (not train["pull"] and draft_in(train)):
        leave(base, train, why)
        return
    if not train["pull"] and not open_pull(base, train):
        leave(base, train, f"somebody else has the branch {train['ref']}")
        return
    train = state()["trains"][base]
    verdict, keys = look(train["pull"], train["commit"], base), []
    if train["ref"]:
        verdict, keys = reasons_of(train["pull"], train["commit"], verdict)
        verdict = twice(train["pull"], verdict, green)
    if verdict == MERGED:
        linger(base, train, f"GitHub calls it merged, but {base} does not show it")
    elif verdict in ("merge", "wait") or train["ref"] and verdict.startswith("red: "):
        decide(base, train, verdict, tested)
    else:
        leave(base, train, verdict.splitlines()[0])
    heard(keys)


def decide(base, train, verdict, tested):
    """Merge a train that is green everywhere, end one that is red anywhere, else wait.

    With a draft aboard a run of SUITE is awaited. Then the train ends instead of a next step.
    """
    lines = (
        verdict.splitlines() if train["ref"] and verdict.startswith("red: ") else lean(base, train)
    )
    draft = draft_in(train)
    if not isinstance(lines, list) and not draft and (red := local(train, tested)):
        lines = [red]
    if isinstance(lines, list):
        derail(base, train, lines)
        return
    checks = CHECKS_OF + train["pull"] if verdict == "wait" else ""
    why = lines or draft or checks or land(base, train)
    if not why and not arrive(base, train):
        missing(base, train)
    elif not why:
        return
    elif why != draft and (lines or why.startswith(CHECKS_OF)):
        linger(base, train, why)
    else:
        leave(base, train, why)


def local(train, tested):
    """Return why the required checks are red on what a train would land, or "".

    A single one that holds its base needs them only when no check on GitHub covers its head.
    """
    tip, commit, result = train["tip"], train["commit"], train["result"]
    key = tip, tree(result)
    if not CHECK or key in tested or ALWAYS and not train["ref"] and holds(commit, tip):
        return ""
    if why := fault(result, tip):
        return (
            f"red: {why}"
            if train["ref"]
            else f"red together with its base. Merged in between: {between(commit, tip)}. {why}"
        )
    tested.add(key)
    return ""


def reasons_of(number, commit, verdict):
    """Add the reasons of a red check to a verdict. Return it with their keys for `heard`.

    The old head after a join only waits, and so does a draft whose failed jobs could run again.
    """
    moved = state()["moved"]
    if number in moved:
        if verdict == f"the head is now {moved[number]}":
            return "wait", []
        note(moved={key: old for key, old in moved.items() if key != number})
    if verdict.startswith("red: "):
        trains = [train for train in state()["trains"].values() if train["pull"] == number]
        draft = number in state()["drafts"] or any(map(draft_in, trains))
        repeat = (lambda *_: True) if draft else restart
        lines, keys = reds(asked("pr", number, FIELDS), commit, repeat=repeat)
        return ("wait", []) if keys is None else ("\n".join([verdict, *lines]), keys)
    return verdict, []


def twice(number, verdict, green):
    """Return the verdict, but `wait` at the first `merge`: GitHub lists some checks late."""
    known = number in green
    (green.add if verdict == "merge" else green.discard)(number)
    return "wait" if verdict == "merge" and not known else verdict


def overdue(number, commit, late):
    """Tell the lead once what an approved commit for `work` waits for after READY_MINUTES."""
    waiting = state()["waiting"]
    old, since, told = waiting.get(number, ("", 0, False))
    if not late:
        waiting.pop(number, None)
    elif old != commit:
        waiting[number] = [commit, time.time(), False]
    elif not told and time.time() - since > 60 * READY_MINUTES:
        why = hindrance(asked("pr", number, FIELDS))
        report(
            f"#{number} is approved and not ready for {READY_MINUTES} minutes, {why}. "
            "The others go on without it"
        )
        waiting[number][2] = True
    note(waiting={key: row for key, row in waiting.items() if key in load()})


def approved_ones(green, seen):
    """Look once at each approval. Return those that were ready at two looks in a row, by base."""
    ready = {base: [] for base in BASES}
    for number, row in granted().items():
        commit, base = row["commit"], row["base"]
        if row["repository"] != REPO:
            end(number, commit, f"it was approved for {row['repository']}")
            continue
        verdict, keys = reasons_of(number, commit, look(number, commit, base, seen.get(number)))
        if verdict == CONFLICT and regenerates(base) and number not in state()["alone"]:
            verdict = "merge"
        verdict = twice(number, verdict, green)
        overdue(number, commit, verdict == "wait" and base == WORK)
        if verdict == "merge":
            ready[base].append((number, commit))
        elif verdict == CONFLICT:
            conflict(number, commit, base)
        elif verdict not in ("wait", DRAFT) and (verdict != MERGED or number not in riding()):
            end(number, commit, verdict)
        heard(keys)
    return ready


def step(green, tested):
    """Take each train on, look at each approval, and start a train for each base that has none.

    `green` holds the pull requests that were ready at the last look, `tested` each base with the
    tree that passed on it.
    """
    # Reconcile interrupted merges before a changed tip or approval can discard the train.
    for base, train in state()["trains"].items():
        if not train.get("landing") or DRY or HALT.exists():
            continue
        if not arrive(base, train):
            if missing(base, train):
                green.discard(train["pull"])
                tested.discard((train["tip"], tree(train["result"])))
            return
    finish()
    if not HALT.exists():
        joins()
    others()
    if WORKFLOW:
        seek()
    seen = {number: heed(number, asked("pr", number, FIELDS)) for number in riding()}
    for base in state()["trains"]:
        ride(base, green, tested)
    seen = {number: seen[number] for number in riding()}
    for base, rows in approved_ones(green, seen).items():
        if base not in state()["trains"]:
            board(rows, base)
            if base in state()["trains"]:
                ride(base, green, tested)
    sweep()
    finish()


def solitary(view, number, commit, base):
    """Return the words of `dry` for a pull request that joins no train, or "".

    It reads and fetches nothing for one that is a draft or no longer what was approved.
    """
    if view["state"] != "OPEN" or view["isDraft"]:
        return ""
    if view["headRefOid"] != commit or view["baseRefName"] != base:
        return ""
    why = apart(number, base)
    if not why and (found := check_files(commit, fetch(number, base, commit))):
        more = f" and {len(found) - 3} more" if len(found) > 3 else ""
        why = f"it changes files of the checks: {', '.join(found[:3])}{more}"
    return f", goes alone: {why}" if why else ""


def dry(pairs):
    """Look once at copies of the approvals and the state and print what would be done and told."""
    global DRY, APPROVED, STATE, LOG
    DRY = True
    with tempfile.TemporaryDirectory(prefix="dry-train-") as folder:
        copies = [Path(folder) / name for name in ("approved.json", "train.json", "log")]
        for old, new in zip((APPROVED, STATE), copies):
            if old.exists():
                shutil.copy(old, new)  # direct write: a copy for this look only
        APPROVED, STATE, LOG = copies
        LOG.touch()
        with approvals() as table:
            for number, commit in pairs:
                table[number] = grant(asked("pr", number, "baseRefName")["baseRefName"], commit)
        for number, row in granted().items():
            commit, base = row["commit"], row["base"]
            view = heed(number, asked("pr", number, FIELDS))
            verdict = look(number, commit, base, view)
            alone = solitary(view, number, commit, base)
            print(f"#{number} into {base} at {commit}: {verdict}{alone}")
            if verdict == CONFLICT and base == WORK:
                conflict(number, commit, base)
        step(set(load()), set())
        print(LOG.read_text() or "nothing to tell\n", end="")


def paths():
    """Print each path that this program reads or writes.

    Its throwaway worktrees lie in the folder for temporary files.
    """
    state = [
        *(
            path
            for kept in (APPROVED, STATE, HALT, LOG)
            for path in (kept, safe_write.beside(kept))
        ),
        APPROVED.with_suffix(".lock"),
        FOLDER / "hosted-seen.json",
        FOLDER / "hosted-seen.json.new",
        runners.lock_file(),
        ROUND,
    ]
    factory_settings.show(
        reads=[
            APPROVED,
            STATE,
            runners.place(),
            FOLDER / "hosted-queue.json",
            FOLDER / "dispatched.json",
            tidy.PIN,
        ],
        writes=[
            *state,
            tidy.PIN,
            LOCK,
            rounds.FOLDER,
            CHECKOUT,
            SETTINGS["paths"]["worktrees"],
        ],
    )


def run():
    """Go round until somebody asks for the end. Ten errors in a row end it too."""
    rounds.begin(LOCK)
    if HALT.exists():
        tell_halt("STILL STOPPED")
    green, tested, errors = set(), set(), 0
    while True:
        try:
            step(green, tested)
            ROUND.touch()
            errors = 0
        except (RuntimeError, subprocess.TimeoutExpired, ValueError) as error:
            errors += 1
            if errors == 3:
                report(f"3 errors in a row: {error}")
            if errors == 10:
                report(f"stopped after 10 errors: {error}")
                raise
        rounds.rest(45)


def main():
    if factory_settings.wants_paths():
        return paths()
    words = sys.argv[1:]
    judge_checkout()
    if words[:1] == ["approve"] and len(words) >= 3 and re.fullmatch("[0-9a-f]{40}", words[2]):
        options = words[3:]
        read = "--read-checks" in options
        if read:
            options.remove("--read-checks")
        if len(options) != 2 or options[0] != "--reviewer":
            raise SystemExit(__doc__)
        reviewer = options[1]
        if reviewer != "lead read it" and (
            reviewer == "THREAD" or not re.fullmatch(r"[\w][\w:.-]*", reviewer)
        ):
            raise SystemExit('REFUSED: no approval. Give --reviewer a thread id or "lead read it"')
        approve(str(int(words[1])), words[2], read, reviewer)
    elif words[:1] == ["dry"] and len(words) % 2:
        dry(zip(words[1::2], words[2::2]))
    elif words == ["run"]:
        run()
    elif words == ["go-on"]:
        rounds.own_state()
        HALT.unlink(missing_ok=True)
    else:
        raise SystemExit(__doc__)


if __name__ == "__main__":
    main()
