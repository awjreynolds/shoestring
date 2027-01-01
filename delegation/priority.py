"""The project that goes first on this machine, and whether a folder has to wait for it.

`first = "NAME"` at the top of machine.toml names one of its `[[projects]]`. Without that line or
that file no project goes first. A worktree belongs to its checkout. A folder of no listed project
belongs to the others. Nobody waits for a project that does not work: loop/rounds.py says so when
none of its programs lives. Nobody waits either while that or Git gives no answer.
"""

import os
import re
import subprocess
import sys
from pathlib import Path
from typing import NamedTuple

sys.path.append(str(Path(__file__).resolve().parent.parent / "machine"))
import shares
from shares import Refused, Slow, common_folder

FACTORY = Path(__file__).resolve().parent.parent
ROUNDS = FACTORY / "loop/rounds.py"
SECONDS = 5


class Turn(NamedTuple):
    """The project that goes before the one that asks. With a `doubt` nobody waits for it."""

    before: str = ""
    doubt: str = ""


NOBODY = Turn()


def first():
    """Return the table of the project that goes first, or None without that line or that file."""
    file = shares.named([])
    return shares.first(file) if os.environ.get(shares.VARIABLE) or file.exists() else None


def lives(settings):
    """Return whether a program of the loop of a project lives, or raise ValueError with why not."""
    if not isinstance(settings, str) or not settings:
        raise ValueError("the list names no settings file for it")
    command = [sys.executable, "-B", ROUNDS, "--settings", settings]
    try:
        done = subprocess.run(command, capture_output=True, text=True, timeout=SECONDS, check=False)
    except (OSError, subprocess.TimeoutExpired) as error:
        raise ValueError(f"rounds.py gives no answer: {type(error).__name__}") from error
    if done.returncode:
        last = (done.stderr.strip() or "it said nothing").splitlines()[-1]
        raise ValueError(f"rounds.py: {last.removeprefix('REFUSED: ')}")
    return bool(re.search(r"[\w.-]+, process \d+", done.stdout))


def before(folder):
    """Return which project the one of this folder has to wait for."""
    found = first()
    if not found:
        return NOBODY
    name, checkout = found["name"], found["checkout"]
    try:
        goes = common_folder(checkout)
        if not goes:
            raise Refused(
                f"REFUSED: {name} goes first, but its checkout {checkout} is no repository"
            )
        if common_folder(folder) == goes:
            return NOBODY
        if not found.get("settings"):
            raise ValueError("the list names no settings file for it")
        import project_list

        project = project_list.project(found, 1, {name: 1})
        if project.why:
            raise ValueError(project.why)
        return Turn(name) if lives(project.settings) else NOBODY
    except Slow as error:
        return Turn(name, f"nobody waits, because {error}")
    except ValueError as error:
        return Turn(name, f"nobody waits, because nobody knows whether it works ({error})")
