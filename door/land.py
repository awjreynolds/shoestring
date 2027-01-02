"""Land one pull request that the lead has read: wait, check and merge it, move the checkout.

usage: python3 -B door/land.py --settings FILE NUMBER HEAD
HEAD is the full commit that was read. Run it as one background task. It waits for the checks on
GitHub and for a calm machine, and lets joined.py check and merge. When the checkout of the settings
is the one that this program runs from, it then moves that to the new main. It stops the own
programs first when one of their files changed. The goal file gets one line, and the last lines say
what is left to do. A refusal changes nothing and ends with 1.

A second call for the same request is safe at any time, also after a kill: it goes on where the
first one ended. WORK/land.json says that the own programs were stopped for a move. WORK is `folder`
under [paths], and WORK/land-NUMBER.log holds the words of joined.py.
"""

import contextlib
import fcntl
import json
import os
import re
import shlex
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import NamedTuple

ROOT = Path(__file__).resolve().parent.parent
sys.path += [str(ROOT), str(ROOT / "loop")]
import bounded
import own_repository
import red_runs
import rounds

import factory_settings
import project_list
import safe_write

PLACE, OTHERS = factory_settings.PLACE, factory_settings.OTHERS
FORM = {
    "repository": str,
    "checkout": PLACE,
    "paths": {"folder": PLACE, "goal": PLACE, OTHERS: str},
    "door?": factory_settings.DOOR["door"],
}
FILE = rounds.SETTINGS
SETTINGS = factory_settings.read(FILE, FORM)
CHECKOUT, REPOSITORY = Path(SETTINGS["checkout"]), SETTINGS["repository"]
WORK, GOAL = (Path(SETTINGS["paths"][name]) for name in ("folder", "goal"))
RECORD = WORK / "land.json"
MAIN = "refs/remotes/origin/main"
NO_REPLY = "@users.noreply.github.com"
FIELDS = "state,isDraft,baseRefName,headRefOid,isCrossRepository,mergeCommit,statusCheckRollup"
# In seconds. A push whose checks do not even appear within ten minutes has none.
LONGEST, APPEAR, PAUSE = 90 * 60, 10 * 60, 20
TRIES = 3
FIRST = "a first check"
git = bounded.git


class Done(NamedTuple):
    """What became of the checkout, what is left for the lead, and whether this call changed it."""

    said: str
    left: list[str]
    news: bool


def refuse(why):
    raise factory_settings.Refused(f"REFUSED: {why}")


def address():
    """Return the address for the merge commit."""
    email = SETTINGS.get("door", {}).get("author_email")
    if email is None:
        refuse(f"missing key: author_email under [door] in {FILE}. It ends with {NO_REPLY}")
    if not email.endswith(NO_REPLY):
        refuse(f"author_email under [door] in {FILE} does not end with {NO_REPLY}")
    return email


class Pull:
    """The pull request, at the one commit that the lead read."""

    def __init__(self, number, head):
        self.number, self.head = number, head

    def row(self):
        """Ask GitHub. One lost answer does not end a long wait."""
        words = ["gh", "pr", "view", self.number, "-R", REPOSITORY, "--json", FIELDS]
        for left in reversed(range(TRIES)):
            code, out, err = bounded.ask(words, CHECKOUT)
            if code == 0:
                return json.loads(out)
            if left:
                time.sleep(PAUSE)
        return refuse(f"gh pr view {self.number}: {err}")

    def look(self):
        """Return the facts. Refuse a request that is not the one that was read, or cannot land."""
        row, name = self.row(), f"#{self.number}"
        if row["headRefOid"] != self.head:
            refuse(f"the head of {name} is {row['headRefOid']}, not {self.head}")
        if row["baseRefName"] != "main":
            refuse(f"{name} goes into {row['baseRefName']}, not into main")
        if row["isCrossRepository"]:
            refuse(f"{name} comes from another repository")
        if row["state"] not in ("OPEN", "MERGED"):
            refuse(f"{name} is {row['state'].lower()}")
        if row["isDraft"]:
            refuse(f"{name} is a draft")
        return row

    def late(self, row):
        """Return the checks without a result. Refuse a red one."""
        results, red = red_runs.results(row)
        if red:
            refuse(f"red on GitHub: {', '.join(red)}")
        late = [name for name, said in results.items() if set(said) - red_runs.FINISHED]
        return late if results else [FIRST]

    def good(self):
        """Return whether it is open and every check on GitHub is good now."""
        row = self.look()
        return row["state"] == "OPEN" and not self.late(row)

    def wait_for_checks(self):
        """Wait until every check is good. Return False when somebody merged it."""
        begin, told = time.monotonic(), None
        while (row := self.look())["state"] == "OPEN":
            if not (late := self.late(row)):
                return True
            waited, names = time.monotonic() - begin, ", ".join(late)
            if waited > (APPEAR if late == [FIRST] else LONGEST):
                refuse(f"no result of: {names}, after {waited / 60:.0f} minutes")
            if late != told:
                print(f"Waiting on GitHub for: {names}", flush=True)
                told = late
            time.sleep(PAUSE)
        return False


def wait_for_calm():
    """Wait until fewer tasks want to run than the machine has cores."""
    cores, end, told = os.cpu_count(), time.monotonic() + LONGEST, False
    while (load := os.getloadavg()[0]) >= cores:
        if time.monotonic() > end:
            refuse(f"the load is {load:.0f} on {cores} cores, after {LONGEST // 60} minutes")
        if not told:
            print(f"Waiting until the load of {load:.0f} is below {cores}", flush=True)
            told = True
        time.sleep(PAUSE)


@contextlib.contextmanager
def turn():
    """Let one landing of this project run at a time. The next one waits."""
    with (WORK / "land.lock").open("a") as file:  # direct write: a lock
        try:
            fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            print("Another landing runs. This one waits for its end", flush=True)
            fcntl.flock(file, fcntl.LOCK_EX)
        yield file


def log_of(pull):
    return WORK / f"land-{pull.number}.log"


def unchecked(pull):
    """Refuse when joined.py merged, and main then had another tree than the checked one."""
    log = log_of(pull)
    text = log.read_text(encoding="utf-8", errors="replace") if log.exists() else ""
    if said := re.search("^UNCHECKED MAIN.*", text, re.MULTILINE):
        check = ["env", f"FACTORY_SETTINGS={FILE}", "python3", "-B", ROOT / "door/joined.py"]
        refuse(
            f"{said[0]}\nThe checkout is not moved. First check main, in {CHECKOUT}: "
            f"{shlex.join(map(str, [*check, 'origin/main']))}\nRed: repair main first. "
            f"When it is green, remove {log} and go on with: {again(pull)}"
        )


def check_and_merge(pull, email, lock):
    """Let joined.py do both, in a clone that goes away with this call.

    joined.py keeps the lock too. So when only this program is killed, the next landing waits for it.
    """
    log = log_of(pull)
    words = [pull.head, "--merge", pull.number, "--author-email", email]
    print(f"joined.py checks #{pull.number}. Its words: {log}", flush=True)
    with tempfile.TemporaryDirectory(prefix="land-", ignore_cleanup_errors=True) as top:
        place = Path(top).resolve() / "clone"
        git(CHECKOUT, "clone", "-q", "--shared", "--no-checkout", ".", str(place))
        origin = git(CHECKOUT, "remote", "get-url", "origin")
        git(place, "remote", "set-url", "origin", origin)
        with log.open("wb") as said:  # direct write: child output for this run
            child = subprocess.Popen(
                [sys.executable, "-B", str(ROOT / "door/joined.py"), *words], cwd=place,
                stdin=subprocess.DEVNULL, stdout=said, stderr=subprocess.STDOUT,
                pass_fds=[lock.fileno()],
            )  # fmt: skip
            try:
                code = child.wait()
            finally:
                if child.poll() is None:
                    child.terminate()
                    child.wait()
    unchecked(pull)
    if code:
        rows = log.read_text(encoding="utf-8", errors="replace").strip().splitlines()
        last = rows[-1] if rows else f"it ended with {code}"
        refuse(f"joined.py: {last}\nThe checkout and the programs are as before. Read {log}")


def again(pull):
    words = ["python3", "-B", ROOT / "door/land.py", "--settings", FILE, pull.number, pull.head]
    return shlex.join(map(str, words))


def record():
    """Return the move for which the own programs were stopped, when it did not come to its end."""
    return json.loads(RECORD.read_text(encoding="utf-8")) if RECORD.exists() else None


def contains(new, old):
    return bounded.ask(["git", "merge-base", "--is-ancestor", old, new], CHECKOUT)[0] == 0


def hindrance(new):
    """Return why the checkout cannot move forward to a commit, or nothing."""
    if (branch := git(CHECKOUT, "rev-parse", "--abbrev-ref", "HEAD")) != "main":
        return f"it is on {'no branch' if branch == 'HEAD' else branch}, not on main"
    if rows := git(CHECKOUT, "status", "--porcelain").splitlines():
        more = f" and {len(rows) - 5} more" if len(rows) > 5 else ""
        return f"it has uncommitted changes: {', '.join(row[3:] for row in rows[:5])}{more}"
    return "" if contains(new, "HEAD") else "its main has commits that origin does not have"


def programs(old, new):
    """Return the changed files that a live program can have loaded."""
    names = git(CHECKOUT, "diff", "--name-only", "--no-renames", "-z", old, new).split("\0")
    return [
        name
        for name in names
        if name.endswith(".py")
        and not Path(name).name.startswith("test_")
        and not name.startswith("setup_kit/")
    ]


def others():
    """Say what lives of the other projects on this machine. Nothing of them is stopped."""
    try:
        projects = project_list.read(project_list.place(None))
    except factory_settings.Refused as error:
        return [str(error)]
    rows = []
    for one in projects:
        if one.settings and project_list.same(one.settings) == project_list.same(FILE):
            continue
        try:
            found = {} if one.why else project_list.live(one)
        except factory_settings.Refused as error:
            one = one._replace(why=str(error))
        if one.why:
            rows.append(f"LIVE OR NOT, unknown: {one.name}, {one.why}")
        elif found:
            names = ", ".join(f"{name}, process {pid}" for pid, name in found.items())
            rows.append(f"LIVE with the old files, tell the lead of {one.name}: {names}")
    return rows


def move(new):
    """Move the checkout. A request to stop waits for the end of this, or half the files moved."""
    signal.pthread_sigmask(signal.SIG_BLOCK, bounded.STOPS)
    try:
        git(CHECKOUT, "merge", "-q", "--ff-only", "--no-overwrite-ignore", new, seconds=None)
    finally:
        signal.pthread_sigmask(signal.SIG_UNBLOCK, bounded.STOPS)


def stop_programs(pull, old):
    """Write down from where the move begins, then ask the own programs to end."""
    safe_write.replace(RECORD, json.dumps({"number": pull.number, "head": pull.head, "old": old}))
    if left := rounds.stop():
        names = ", ".join(f"{name}, process {pid}" for pid, name in left.items())
        sys.exit(
            f"STILL BUSY: {names}. #{pull.number} is merged, the checkout is not moved. "
            f"Start nothing, and go on with: {again(pull)}"
        )


def bring(pull, old, new, stopped):
    """Move the checkout when it is not there yet. Much can happen while the programs end."""
    try:
        if old != new:
            if why := hindrance(new):
                refuse(why)
            if (now := git(CHECKOUT, "rev-parse", "HEAD")) != old:
                refuse(f"somebody moved it from {old} to {now}")
            move(new)
    except factory_settings.Refused as error:
        state = "The own programs are stopped: start none before it moved. " if stopped else ""
        sys.exit(
            f"{error}\n#{pull.number} is merged, but the checkout is not moved. {state}"
            f"Settle that, then go on with: {again(pull)}"
        )


def advance(pull, commit):
    """Move the checkout to the new main, and stop the own programs before when they changed."""
    if not CHECKOUT.is_dir() or not CHECKOUT.samefile(ROOT):
        return Done("no checkout to move, no restart", [], False)
    rounds.stay()
    git(CHECKOUT, "fetch", "-q", "origin", f"+refs/heads/main:{MAIN}")
    old, new = (git(CHECKOUT, "rev-parse", name) for name in ("HEAD", MAIN))
    if not contains(new, commit):
        refuse(f"origin does not show the merge {commit} yet. Go on with: {again(pull)}")
    broken = record()
    begin = broken["old"] if broken else old
    why = hindrance(new) if old != new else ""
    if why and not broken:
        left = f"The checkout is not moved, {why}. Settle that, then run: {again(pull)}"
        return Done(f"checkout not moved, {why}, no restart", [left], True)
    changed = programs(begin, new)
    # After a move that broke off they are stopped, also when main took the change back since.
    restart = bool(changed or broken)
    rows = others() if changed else []
    if restart and not why:
        stop_programs(pull, begin)
    bring(pull, old, new, restart)
    if not restart:
        return Done(f"checkout at {new[:7]}, no restart", [], old != new)
    print(f"Changed programs: {', '.join(changed) or 'none any more'}", flush=True)
    return Done(f"checkout at {new[:7]}, restart", [*starts(), *rows], True)


def starts():
    """Return the commands of the programs that were asked to end."""
    commands = [child["command"] for child in rounds.LEAD.get("children", [])]
    own = [f"  exec {shlex.join(words)}" for words in commands if rounds.program(" ".join(words))]
    return ["START AGAIN, each as a background task:", *own] if own else []


def write_log(pull, commit, done):
    """Add the line to the goal file. A call that only repeats adds none."""
    begin = f"land: #{pull.number} merged as {commit[:7]},"
    text = GOAL.read_text(encoding="utf-8", errors="replace") if GOAL.exists() else ""
    if f"{begin} {done.said}" not in text and (done.news or begin not in text):
        safe_write.append(GOAL, f"- {time.strftime('%d %b %H:%M')} {begin} {done.said}")


def land(pull, email):
    """Do all steps in their order."""
    pull.look()
    with turn() as lock:
        if (open_one := record()) and open_one["number"] != pull.number:
            first = again(Pull(open_one["number"], open_one["head"]))
            refuse(f"the move after #{open_one['number']} is not at its end. First run: {first}")
        while pull.wait_for_checks():
            wait_for_calm()
            if pull.good():
                check_and_merge(pull, email, lock)
                break
        row = pull.look()
        if row["state"] != "MERGED" or not row["mergeCommit"]:
            refuse(f"GitHub does not show the merge yet. Go on with: {again(pull)}")
        unchecked(pull)
        commit = row["mergeCommit"]["oid"]
        done = advance(pull, commit)
        write_log(pull, commit, done)
        print(f"LANDED: #{pull.number} merged as {commit[:7]}, {done.said}")
        print("\n".join(done.left or ["Nothing is left to do"]), flush=True)
        # Only now. A kill before this line makes the next call tell the restart again.
        RECORD.unlink(missing_ok=True)


def main():
    email = address()
    words = sys.argv[1:]
    if len(words) != 2 or not re.fullmatch("[1-9][0-9]* [0-9a-f]{40}", " ".join(words)):
        refuse(f"give the number and the full commit that you read\n{__doc__}")
    rounds.own_state()
    if found := own_repository.strangers(CHECKOUT, REPOSITORY):
        refuse(f"origin of {CHECKOUT} is {', '.join(found)}, not {REPOSITORY}")
    for number in bounded.STOPS:
        signal.signal(number, bounded.stop)
    land(Pull(*words), email)


if __name__ == "__main__":
    main()
