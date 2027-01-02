"""The sessions of Codex for the garbage collector. Codex itself deletes them, file by file never.

A session is found only by its number in session-days.jsonl, so nobody else's is ever opened. It
goes with its helpers, when each of its days is kept there with the same tokens as in its file.

Sessions of Claude Code need nothing here: its own setting `cleanupPeriodDays` removes old ones.
"""

import collections
import datetime
import os
import re
import subprocess
import time
from pathlib import Path

import fuel
import session_days
import sessions

DAYS = 30
DAY = 86_400
# delegation/fuel.py and loop/usage.py read the use of the current week in files of these days.
WEEK = 7
NUMBER = re.compile(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}(?=\.jsonl)")


def logs(home):
    """Return each file of a session of Codex."""
    return [
        path
        for place in sessions.CODEX
        for path in (home / place).rglob("rollout-*.jsonl*")
        if path.suffix in (".jsonl", ".zst")
    ]


def early(home, first):
    """Say how much lies there from before the first kept day. Nobody counted it, so it stays."""
    start = session_time(f"{first}T00:00:00+00:00")
    old = [found.st_size for path in logs(home) if (found := path.stat()).st_mtime < start]
    size = sum(old) / 10**9
    return (
        f"Before {first}, the first kept day, all projects and the user left {len(old)} sessions "
        f"of Codex, {size:.1f} GB. They were never counted, so they stay and the user decides"
    )


class Sessions:
    """The sessions of one project by family: a session with its helpers, under its number."""

    def __init__(self, home, ground, lines, held):
        """Sort the kept rows. `held` has the folder and title of each thread that goes on."""
        self.home, self.ground, self.held = home, ground, held
        self.families, self.foreign = collections.defaultdict(dict), set()
        for (day, name), line in lines.items():
            for row in line["sessions"]:
                if row["vendor"] != "Codex":
                    continue
                if name != ground.name:
                    self.foreign.add(row["root"])
                    continue
                self.families[row["root"]].setdefault(row["session"], {})[day] = row
        self.files = collections.defaultdict(list)
        for path in logs(home):
            if number := NUMBER.search(path.name):
                self.files[number[0]].append(path)
        plain = [path for path in logs(home) if path.suffix == ".jsonl"]
        plain.sort(key=lambda path: path.stat().st_mtime)
        self.newest = set(plain[-fuel.CODEX_NEWEST :])
        # What is deleted already is no item any more.
        for root in [root for root, family in self.families.items() if not self.left(family)]:
            del self.families[root]

    def left(self, family):
        """Return the files of a family that are still there."""
        return [path for number in family for path in self.files.get(number, [])]

    def judge(self, root):
        """Return the bytes of a family, its age in days, why it goes or stays, and whether."""
        family = self.families[root]
        size = sum(path.stat().st_size for path in self.left(family))
        last = max(row["last"] for days in family.values() for row in days.values())
        age = (time.time() - session_time(last)) / DAY
        if why := self.stays(root, age):
            return size, age, why, False
        return size, age, f"each day is kept, and the last step is {DAYS} days ago", True

    def stays(self, root, age):
        """Say why a family stays, or nothing. Only an old one is opened."""
        family = self.families[root]
        rows = [row for days in family.values() for row in days.values()]
        if age < DAYS:
            return f"its last step is not {DAYS} days ago"
        if root in self.foreign:
            return "another project has a part of it"
        if any(row["part"] != session_days.WORK for row in rows):
            return "it ran the factory, and not in a worktree"
        for path in self.left(family):
            if path in self.newest or time.time() - path.stat().st_mtime < WEEK * DAY:
                return "the gauge of the subscriptions reads it"
        return next(filter(None, (self.differs(number, root) for number in family)), "")

    def differs(self, number, root):
        """Say what of one file does not fit its kept rows, or nothing."""
        paths = self.files.get(number, [])
        if not paths:
            return ""
        if len(paths) > 1:
            return f"{number} lies there twice"
        found = sessions.read_one(("Codex", str(paths[0]), str(self.home)))
        if found.why or (found.number, found.root) != (number, root):
            return f"{number} cannot be read whole: {found.why or 'it has another number inside'}"
        folder = Path(os.path.realpath(found.folder or "/"))
        if sessions.worktree_of(folder, [self.ground]) != {self.ground.name}:
            return "it did not run in a worktree of this project"
        for place, title in self.held:
            if place and (folder.is_relative_to(place) or place.is_relative_to(folder)):
                return f"the thread '{title}' goes on in its folder"
        days = collections.defaultdict(list)
        for step in found.steps.values():
            days[step.day].append(step)
        kept = self.families[root][number]
        for day in sorted(days.keys() | kept.keys()):
            counted = session_days.tokens({"used": session_days.used(days[day])})
            if day not in kept or session_days.tokens(kept[day]) != counted:
                return f"{number} has other tokens on {day} than are kept"
        return ""

    def delete(self, root):
        """Let Codex delete a family, the helpers first. It refuses one that another one needs."""
        family = self.families[root]
        for number in sorted(family, key=lambda number: number == root):
            if not self.files.get(number):
                continue
            done = subprocess.run(
                ["codex", "delete", "--force", number],
                cwd=self.home, stdin=subprocess.DEVNULL, capture_output=True, text=True,
                timeout=120, check=False,
            )  # fmt: skip
            if done.returncode:
                said = (done.stderr or done.stdout).strip()
                raise RuntimeError(f"codex delete {number}: {said[-200:]}")


def session_time(text):
    """Return the seconds of a time of a step, which is in UTC."""
    return datetime.datetime.fromisoformat(text).timestamp()
