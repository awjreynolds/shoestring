"""The checkout of the factory: its git, its lock, and the move to another commit.

usage: python3 -B checkout.py finish
  finish   end a move that broke off. start.py and update.py say when that is needed

The programs of all projects run from one checkout. Each holds the lock file in its git folder,
shared, for its life (loop/rounds.py). A move takes the lock alone, so none begins meanwhile.
The lock file also holds the record of an open move. It is written before the move and emptied
after it. A record that is still there without a holder tells of a move that broke off.

Nothing here discards a change or deletes a file. Git itself refuses to run over an edit.
Half a move leaves files of two versions. So this file needs only one other, for `finish`.
"""

import contextlib
import fcntl
import json
import os
import shlex
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import NamedTuple

import factory_settings

ROOT = Path(__file__).resolve().parent
Refused = factory_settings.Refused
SECONDS = 300
LOCK = "factory-lock"
# The commit from before the last update. It belongs to this checkout, so it lies in its git.
BEFORE = "refs/factory/before"
FINISH = "python3 -B checkout.py finish"


class Move(NamedTuple):
    """An open move. `before` is the way back after it, or empty when there is none then."""

    old: str
    new: str
    before: str


class Standing(NamedTuple):
    """What stands in the middle of a move, by the names of the files that it changes."""

    head: str
    changed: set[str]
    # At the new version already: `placed` lies there, `gone` is no longer there, as it should.
    placed: set[str]
    gone: set[str]
    # There with another text than both versions, or not there although both have it.
    foreign: set[str]
    missing: set[str]

    def untouched(self, move):
        return self.head == move.old and not (self.placed or self.gone or self.missing)


def reason(error):
    """Return why something was refused, as one line without the first word."""
    return " ".join(str(error).removeprefix("REFUSED: ").split())


def git(*words, seconds=SECONDS, held=None, data=None, **more):
    """Return what git says about this checkout. A failure or a late answer is refused.

    It asks nobody for a password, runs no hook, and never takes a repository above this folder.

    Args:
        words: the words of the command.
        seconds: the time limit, or None.
        held: a file that git keeps open, so that its lock lasts as long as git runs.
        data: the text for the standard input.
        more: more variables for git.
    """
    drop = {"GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_COMMON_DIR"}
    clean = {key: value for key, value in os.environ.items() if key not in drop}
    clean |= {"GIT_TERMINAL_PROMPT": "0", "GIT_CEILING_DIRECTORIES": str(ROOT.parent)}
    settings = ("-c", "core.hooksPath=/dev/null", "-c", "core.fsmonitor=false")
    try:
        done = subprocess.run(
            ["git", *settings, *map(str, words)], cwd=ROOT, env=clean | more, input=data or "",
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=seconds,
            start_new_session=True, check=False, pass_fds=[held.fileno()] if held else [],
        )  # fmt: skip
    except (OSError, subprocess.TimeoutExpired) as error:
        raise Refused(f"REFUSED: git {words[0]}: {error}") from error
    if done.returncode:
        why = done.stderr.strip() or f"code {done.returncode}"
        raise Refused(f"REFUSED: git {words[0]}: {why}")
    return done.stdout.rstrip("\n")


def names(*words, **more):
    """Return the file names that a command of git gives, separated by zero bytes."""
    return {name for name in git(*words, "-z", **more).split("\0") if name}


def git_folder():
    return Path(git("rev-parse", "--absolute-git-dir"))


def write(lock, move):
    """Record an open move in the lock file, or none. It is on the disk when this returns.

    The lock belongs to this very file, so no other can take its name. An open move goes into an
    empty file with one write, and its end empties the file with one step.
    """
    lock.seek(0)
    lock.truncate()
    lock.write(json.dumps(move) if move else "")
    lock.flush()
    os.fsync(lock.fileno())


def recorded(text):
    """Return the open move that a lock file tells of, or nothing."""
    try:
        return Move(*json.loads(text)) if text else None
    except (ValueError, TypeError) as error:
        raise Refused(
            f"REFUSED: the record of a move cannot be read: {text!r}. Look at git status, then "
            f"empty the file {git_folder() / LOCK}"
        ) from error


def no_open_move():
    """Refuse while a move runs, and after one that broke off. Say what stands."""
    try:
        file = git_folder() / LOCK
    except Refused:
        return
    if not file.is_file():
        return
    with file.open(encoding="utf-8") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_SH | fcntl.LOCK_NB)
        except BlockingIOError:
            raise Refused(
                "REFUSED: the factory is being updated now. Start nothing before that has ended"
            ) from None
        if move := recorded(lock.read()):
            raise Refused(f"REFUSED: {told(move)}")


@contextlib.contextmanager
def alone(who_lives):
    """Hold the lock of this checkout alone. Refuse when a move is open already.

    Args:
        who_lives: called when somebody else holds it. It refuses with the names, if it knows them.
    """
    file = git_folder() / LOCK
    with file.open("a+") as lock:  # direct write: a lock and its record, see `write`
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            who_lives()
            no_open_move()
            raise Refused(
                "REFUSED: a program that is in no project of the list runs from this checkout, or "
                "another session reads its state. Try again, then look for the program"
            ) from None
        lock.seek(0)
        if move := recorded(lock.read()):
            raise Refused(f"REFUSED: {told(move)}")
        yield lock


def lying(commit, place):
    """Return the files of a commit, and those of them that lie in the checkout as they are in it.

    An index of its own in `place` serves for the comparison. The one of the checkout stays.
    """
    index = {"GIT_INDEX_FILE": str(Path(place) / commit)}
    git("read-tree", commit, **index)
    known = names("ls-files", **index)
    return known, known - names("diff", "--name-only", "--no-ext-diff", "--no-renames", **index)


def standing(move):
    """Look at each file that a move changes."""
    with tempfile.TemporaryDirectory(prefix="factory-") as place:
        old, at_old = lying(move.old, place)
        new, at_new = lying(move.new, place)
    changed = names("diff", "--name-only", "--no-renames", move.old, move.new)
    absent = {name for name in changed if not os.path.lexists(ROOT / name)}
    return Standing(
        head=git("rev-parse", "HEAD"),
        changed=changed,
        placed=changed & at_new,
        gone=absent - new,
        foreign=changed - absent - at_old - at_new,
        missing=absent & old & new,
    )


def version_at(commit):
    return "v" + git("show", f"{commit}:VERSION").strip()


def told(move):
    """Say what stands after a move that broke off, and the one command that ends it."""
    now = standing(move)
    old, new = version_at(move.old), version_at(move.new)
    text = f"the move from {old} to {new} broke off. "
    if now.head == move.new:
        return f"{text}Every file is at {new}, only the record is open. Close it: {FINISH}"
    if now.head != move.old:
        return f"{text}Somebody moved the checkout to {now.head} since. Close the record: {FINISH}"
    done, lost, edited = len(now.placed | now.gone), len(now.missing), len(now.foreign)
    rest = len(now.changed) - done - lost - edited
    text += f"{len(now.changed)} files differ. At {new}: {done}, at {old}: {rest}, "
    text += f"at neither: {edited}, missing: {lost}. Start no program. "
    if now.foreign:
        text += (
            f"At neither, so an edit or half a file: {', '.join(sorted(now.foreign))}. Look at "
            "each and move it out of the checkout. Then finish the move: "
        )
    else:
        text += "Finish the move: "
    if (left := git_folder() / "index.lock").exists():
        text += f"when no git runs here any more, rm {shlex.quote(str(left))} && "
    return text + FINISH


def way_back():
    """Return the commit from before the last update, or nothing."""
    try:
        return git("rev-parse", "--verify", "--quiet", BEFORE)
    except Refused:
        return ""


def settle(lock, move):
    """Keep the way back and close the record. The files stand at the new commit already."""
    try:
        if move.before:
            git("update-ref", BEFORE, move.before)
        elif way_back():
            git("update-ref", "-d", BEFORE)
    except Refused as error:
        raise Refused(f"REFUSED: {reason(error)}. So {told(move)}") from error
    write(lock, None)


def switch(lock, move):
    """Let git move the files. It refuses where it would run over an edit or an ignored file."""
    words = ("switch", "--quiet", "--detach", "--no-overwrite-ignore", move.new)
    git(*words, seconds=None, held=lock)


def go(lock, move):
    """Move the checkout. The record, with the way back, is written before the first file moves."""
    write(lock, move)
    try:
        switch(lock, move)
    except BaseException as error:
        now = standing(move)
        half = now.foreign and (git_folder() / "index.lock").exists()
        if now.untouched(move) and not half:
            write(lock, None)
            raise Refused(f"REFUSED: git refused, and nothing moved: {reason(error)}") from error
        raise Refused(f"REFUSED: {reason(error)}. So {told(move)}") from error
    settle(lock, move)


def finish():
    """End a move that broke off, and say where the checkout stands then."""
    file = git_folder() / LOCK
    with file.open("a+") as lock:  # direct write: a lock and its record, see `write`
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise Refused("REFUSED: the move still runs, or a program of the loop lives") from None
        lock.seek(0)
        if not (move := recorded(lock.read())):
            raise Refused("REFUSED: no move is open, so there is nothing to finish")
        now = standing(move)
        if now.head not in (move.old, move.new):
            write(lock, None)
            print(f"The record is closed. The checkout stays at {now.head}")
            return
        if now.head == move.old:
            if now.foreign or (git_folder() / "index.lock").exists():
                raise Refused(f"REFUSED: {told(move)}")
            go_on(lock, move, now)
        settle(lock, move)
        print(f"The factory is {version_at(move.new)} now")


def go_on(lock, move, now):
    """Move the files that are left. The index says of each file which version it is."""
    git("read-tree", move.old)
    if now.placed:
        words = ("--literal-pathspecs", "add", "--force", "--pathspec-from-file=-")
        git(*words, "--pathspec-file-nul", data="\0".join(sorted(now.placed)))
    try:
        switch(lock, move)
    except Refused as error:
        raise Refused(f"REFUSED: {reason(error)}. So {told(move)}") from error


if __name__ == "__main__":
    if sys.argv[1:] != ["finish"]:
        raise SystemExit(__doc__)
    finish()
