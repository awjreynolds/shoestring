"""Check a commit joined with the current main, and merge exactly what was checked.

usage: python3 -B door/joined.py HEAD [--merge PR --author-email NO-REPLY-ADDRESS]
       python3 -B door/joined.py NUMBER:SHA ... --author-email NO-REPLY-ADDRESS
       python3 -B door/joined.py REF --fetched | --alone      (the calls of door.yml)
It joins HEAD with origin/main in a temporary clone and runs every test file, ruff and the private
words there. With a conflict it checks HEAD alone, and the result is red all the same. It is red
too when a check changes a file of the clone, because the others then saw another state. With --merge it then merges the pull request, only if its head is still HEAD and main
still the commit that was checked, and looks whether main has the checked tree. When main moved, it
starts again, at most twice.
--fetched takes origin/main as this clone knows it and asks nobody. --alone checks REF without main.
"""

import argparse
import json
import os
import re
import sys
import tempfile
import time
from concurrent.futures import as_completed
from pathlib import Path
from typing import NamedTuple

import recorded
from bounded import ENV, ask, git, run, workers

import door
import factory_settings

RUFF, GREEN = "ruff@0.17.8", "green"
# The time limit ends a test that hangs. A healthy one can need 5 minutes on a busy laptop.
JOBS, SECONDS, STARTS = 4, 900, 3
MAIN, CONFLICT = "refs/remotes/origin/main", "conflict with main"
# The join must not depend on the settings of a person, and its commit names nobody.
PLAIN = ENV | {"GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_SYSTEM": os.devnull}
for _who in ("AUTHOR", "COMMITTER"):
    PLAIN |= {f"GIT_{_who}_NAME": "Door", f"GIT_{_who}_EMAIL": "door@users.noreply.github.com"}


class State(NamedTuple):
    head: str
    main: str
    tree: str


def refuse(why):
    raise factory_settings.Refused(f"REFUSED: {why}")


def commit(root, name):
    return git(root, "rev-parse", "--verify", "--end-of-options", f"{name}^{{commit}}")


def fetch(root):
    """Fetch the branches of origin and return its main."""
    git(root, "fetch", "-q", "origin", "+refs/heads/*:refs/remotes/origin/*")
    return commit(root, MAIN)


def main_now(root):
    return git(root, "ls-remote", "--exit-code", "origin", "refs/heads/main").split()[0]


def join(root, place, head, main):
    """Make a clone with HEAD joined with main, or with HEAD alone. Return False at a conflict."""
    git(root, "clone", "-q", "--shared", "--no-checkout", ".", str(place), env=PLAIN)
    git(place, "remote", "remove", "origin")
    git(place, "checkout", "-q", "--detach", main or head, env=PLAIN)
    if main:
        words = ["merge", "-q", "--no-ff", "-m", "Join with main", head]
        code, _, err = ask(["git", *words], place, PLAIN)
        if code != 0:
            files = git(place, "diff", "--name-only", "--diff-filter=U").split("\n")
            if not files[0]:
                refuse(f"{head} cannot be joined with main {main}: {err}")
            print(f"{CONFLICT} {main}: {', '.join(files)}. Only HEAD is checked.", flush=True)
            git(place, "reset", "-q", "--hard", env=PLAIN)
            git(place, "clean", "-q", "-ffdx", env=PLAIN)
            git(place, "checkout", "-q", "--detach", head, env=PLAIN)
            return False
    return True


def private_list(root):
    """Return the settings file that names the private list of this machine, or nothing."""
    named = os.environ.get("FACTORY_SETTINGS")
    named = named or ask(["git", "config", "--type=path", "factory.settings"], root)[1]
    return str(root / named) if named else ""


def checks(place, ref, settings):
    """Return the one list of checks: what each is called and its command. A test file has none."""
    python = [sys.executable, "-B"]
    words = [*python, "door/door.py", ref, *(["--settings", settings] if settings else [])]
    found = {f"private words, {'private list' if settings else 'general forms'}": words}
    found["ruff check"] = ["uvx", RUFF, "check", "--no-cache", "."]
    found["ruff format"] = ["uvx", RUFF, "format", "--no-cache", "--check", "."]
    tests = git(place, "ls-files", "-z", "--", "*test_*.py").split("\0")[:-1]
    if not tests:
        refuse("the checked state has no test file")
    # The large files take longest. Started last, they would run alone at the end.
    for test in sorted(map(Path, tests), key=lambda test: -(place / test).stat().st_size):
        found[str(test)] = None
    return found


def differences(place, state, index):
    """Name what is not as in the checked tree: HEAD, the index, a file, or a file too many.

    A new index has no memory of the files, so each one is read again.
    """
    own = PLAIN | {"GIT_INDEX_FILE": str(index)}
    git(place, "read-tree", state.tree, env=own)
    git(place, "add", "-u", env=own)
    names = ["diff-index", "--cached", "--name-only", state.tree]
    found = [] if git(place, "rev-parse", "HEAD^{tree}") == state.tree else ["HEAD"]
    found += [f"{name} in the index" for name in git(place, *names).splitlines()]
    found += git(place, *names, env=own).splitlines()
    # The clone began without any. Also an ignored file can be imported by a later check.
    return {*found, *git(place, "ls-files", "--others", env=own).splitlines()}


def judge(code, record):
    """Return the word for a check. `record` is what its tests wrote, or empty for no tests."""
    if code is None:
        return "TIME LIMIT"
    if code != 0:
        return f"RED, exit {code}"
    if record is None:
        return "RED, the tests did not come to their end"
    if record and not (record["ran"] and record["good"]):
        return "RED, no test ran"
    return GREEN


class Checks:
    """All checks of one state, side by side in one clone."""

    def __init__(self, place, state, listed):
        self.place, self.state, self.listed = place, state, listed
        self.started, self.settled, self.changed = {}, set(), set()

    def one(self, name):
        self.started[name] = time.monotonic()
        log = self.place.parent / f"{name.replace(os.sep, '_')}.log"
        record, command = log.with_suffix(".json"), self.listed[name]
        code = run(command or recorded.command(record, name), self.place, SECONDS, log)
        word = judge(code, {} if command else recorded.read(record))
        return word, log, time.monotonic() - self.started[name]

    def look(self, ended):
        """Say which files changed since the last look, and which checks ran since then."""
        beside = sorted(set(self.started) - self.settled)
        found = differences(self.place, self.state, self.place.parent / "index")
        if new := sorted(found - self.changed):
            said = f"{', '.join(new)}, while these ran: {', '.join(beside)}"
            print(f"RED, the checked files changed: {said}", flush=True)
            self.changed |= found
        self.settled |= ended

    def run(self):
        """Run every check, also after a red one, and return the names of the red ones."""
        red, ended = [], set()
        with workers(JOBS) as pool:
            runs = {pool.submit(self.one, name): name for name in self.listed}
            for done in as_completed(runs):
                name, (word, log, seconds) = runs[done], done.result()
                print(f"{word}: {name} ({seconds:.0f} s)", flush=True)
                if word != GREEN:
                    red.append(name)
                    print(log.read_text(encoding="utf-8", errors="replace"), flush=True)
                ended.add(name)
                self.look(ended)
        changed = [f"changed files: {', '.join(sorted(self.changed))}"] if self.changed else []
        return sorted(red) + changed


def check(root, given, head, main):
    """Run all checks on HEAD joined with main. Return the state, or stop when one is red."""
    with tempfile.TemporaryDirectory(prefix="joined-", ignore_cleanup_errors=True) as top:
        place = Path(top).resolve() / "clone"
        joined = join(root, place, head, main)
        state = State(head, main if joined else "", git(place, "rev-parse", "HEAD^{tree}"))
        print(f"HEAD {head}\nmain {state.main or 'not joined'}\ntree {state.tree}", flush=True)
        # The name of a branch is checked too. In the clone it stands for the joined commit.
        ref = given if given.startswith(("refs/heads/", "refs/tags/")) else "HEAD"
        if ref.startswith("refs/heads/"):
            git(place, "update-ref", ref, "HEAD")
        red = [] if joined else [CONFLICT]
        red += Checks(place, state, checks(place, ref, private_list(root))).run()
    if red:
        sys.exit(f"RED: {', '.join(red)}")
    print(f"GREEN: tree {state.tree}", flush=True)
    return state


class Pull:
    """One pull request in the repository of origin."""

    def __init__(self, root, number, email):
        self.root, self.number, self.email = root, number, email
        self.where = ["-R", git(root, "remote", "get-url", "origin")]

    def row(self):
        fields = "state,baseRefName,headRefOid"
        words = ["gh", "pr", "view", self.number, *self.where, "--json", fields]
        code, out, err = ask(words, self.root)
        if code != 0:
            refuse(f"gh pr view {self.number}: {err}")
        return json.loads(out)

    def look(self, head):
        """Refuse unless the pull request is open, goes into main and still has this head."""
        row = self.row()
        if (row["state"], row["baseRefName"]) != ("OPEN", "main"):
            refuse(f"#{self.number} is {row['state']} and goes into {row['baseRefName']}")
        if row["headRefOid"] != head:
            refuse(f"the head of #{self.number} is {row['headRefOid']}, not {head}")

    def merge(self, state):
        """Merge the checked state. Return False when main moved before the merge."""
        self.look(state.head)
        if moved(state.main, main_now(self.root)):
            return False
        words = ["gh", "pr", "merge", self.number, *self.where, "--merge"]
        words += ["--match-head-commit", state.head, "--author-email", self.email]
        code, _, err = ask(words, self.root)
        after = fetch(self.root)
        if code != 0:
            print(f"gh pr merge {self.number}: {err}", flush=True)
        # A call that failed or got no answer can have merged all the same.
        if code != 0 and self.row()["state"] != "MERGED":
            self.look(state.head)
            if moved(state.main, after):
                return False
            refuse(f"#{self.number} is not merged")
        self.verify(state, after)
        return True

    def verify(self, state, after):
        if after == state.main:
            sys.exit(f"NOT MERGED: gh reported success, but main is still {after}")
        tree = git(self.root, "rev-parse", f"{after}^{{tree}}")
        if tree != state.tree:
            sys.exit(
                f"UNCHECKED MAIN: #{self.number} is merged, but main {after} has the tree {tree}, "
                f"not the checked tree {state.tree}. Check it now: door/joined.py origin/main"
            )
        print(f"MERGED: #{self.number}. main {after} has exactly the checked tree {tree}")


def moved(before, now):
    if before != now:
        print(f"main moved from {before} to {now}", flush=True)
    return before != now


def merge(root, given, pull):
    """Check and merge. Start again when main moved meanwhile."""
    head = None
    for _ in range(STARTS):
        main = fetch(root)
        head = head or commit(root, given)
        pull.look(head)
        if pull.merge(check(root, given, head, main)):
            return
    refuse(f"main moved during each of {STARTS} checks. #{pull.number} is not merged")


def batch(root, pairs, email):
    """Check and merge each head in order, leaving the rest alone on the first refusal."""
    merged, left = [], ["#" + number for number, _ in pairs]
    unknown = []
    try:
        for number, head in pairs:
            pull = Pull(root, number, email)
            try:
                merge(root, head, pull)
            except (SystemExit, OSError, ValueError, KeyError):
                # A lost answer or an unexpected tree may follow a successful merge.
                try:
                    row = pull.row()
                    if row["state"] == "MERGED" and row["headRefOid"] == head:
                        merged.append(left.pop(0))
                except (SystemExit, OSError, ValueError, KeyError):
                    unknown.append(left.pop(0))
                raise
            merged.append(left.pop(0))
    finally:
        print(
            f"Merged: {', '.join(merged) or 'none'}. Not merged: {', '.join(left) or 'none'}",
            flush=True,
        )
        if unknown:
            print(
                f"Check {unknown[0]} on GitHub before trying again. Its merge is unknown.",
                flush=True,
            )


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("heads", nargs="+", help="a commit, or the full name of a branch or tag")
    how = parser.add_mutually_exclusive_group()
    how.add_argument("--merge", metavar="PR", help="merge this pull request when all is green")
    how.add_argument("--fetched", action="store_true", help="take origin/main as this clone has it")
    how.add_argument("--alone", action="store_true", help="do not join with main")
    parser.add_argument("--author-email", help="the no-reply address for the merge commit")
    words = parser.parse_args()
    pairs = []
    if len(words.heads) > 1 or re.match(r"^\d+:", words.heads[0]):
        if words.merge or words.fetched or words.alone:
            parser.error("NUMBER:SHA takes only --author-email")
        for item in words.heads:
            if not re.fullmatch("[1-9][0-9]*:[0-9a-f]{40}", item):
                parser.error("give each pull request as NUMBER:SHA with the full commit")
            pairs.append(item.split(":"))
        if len({n for n, _ in pairs}) != len(pairs):
            parser.error("name each pull request once")
    if bool(words.merge or pairs) != bool(words.author_email):
        parser.error(
            "--merge and --author-email go together, or give NUMBER:SHA with --author-email"
        )
    email = words.author_email or ""
    if email and ("@" not in email or re.search(door.EMAIL, email)):
        parser.error("--author-email is no no-reply address, so the Door would refuse the merge")
    head = words.heads[0]
    root = Path(git(Path.cwd(), "rev-parse", "--show-toplevel"))
    if pairs:
        return batch(root, pairs, email)
    if words.merge:
        merge(root, head, Pull(root, words.merge, email))
        return
    main = "" if words.alone else commit(root, MAIN) if words.fetched else fetch(root)
    check(root, head, commit(root, head), main)


if __name__ == "__main__":
    main()
