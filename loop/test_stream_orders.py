"""Play many random orders of events against the real watcher, and kill it in between.

The stand-ins are those of test_stream.py. Here the watcher runs in this process, a kill is an
exception that it never catches, and its clock moves one minute with each look. A failure names
the seed and the shortest order that still shows it.
"""

import os
import random
import re
import runpy
import subprocess
import sys
import time
import types
import unittest
from collections import Counter
from unittest import mock

from test_stream import START, Machine, Project

ORDERS, STEPS = 80, 30
# So many verdicts the orders must compare at least, so that the test never passes on nothing.
LEAST = 100
KILLS = ["before the first look", "after the first runs", "found", "kept", "printing", "printed"]
HANDS = ["hand", "hand", "hand without commit", "hand unchanged", "hand unchanged without commit"]
WORK = ["again", "push", "end", "end", "green", "red", "late"]
EVENTS = [*HANDS, *WORK, *KILLS, *["look"] * 6]
# The dice meet this order too rarely: a report without a commit comes while an older one waits.
KNOWN = ["hand", "end", "look", "hand unchanged without commit", "end", "look"]
VERDICT = re.compile(
    r"checks (green) at (\w{40})|Checks (red): Door (\w{40})|head is not the (newest): (\w{40})"
    r"|checks (still) running|checks (unknown)"
)


class Killed(BaseException):
    """The end of a watcher at one of its points."""


class Rested(BaseException):
    """The watcher has nothing to tell and waits for its next look."""


class Orders(Machine):
    def setUp(self):
        super().setUp()
        self.own, self.kill, self.count = Project(self, "project", more=""), [""], Counter()
        for patch in (
            mock.patch.dict(sys.modules),
            mock.patch.dict(os.environ),
            mock.patch.object(sys, "path", [*sys.path]),
            mock.patch.object(sys, "argv", ["stream.py", "--settings", str(self.own.settings)]),
            mock.patch.object(subprocess, "run", subprocess.run),
            mock.patch.object(os, "kill", mock.Mock(side_effect=Killed)),
            mock.patch.object(os, "fsync"),
        ):
            self.enterContext(patch)
        names = {"code": str(self.code), "top": str(self.top), "here": str(self.own.here)}
        text = START.format(**names, patience=600, kill="NOW", slow=False, look=60)
        program = self.own.root / "stream.py"
        program.write_text(text.replace("'NOW'", "KILL[0]"))
        stand_ins = runpy.run_path(str(program), {"KILL": self.kill})
        self.stream, self.at = stand_ins["stream"], stand_ins["at"]
        self.stream.print, self.stream.hold = self.hear, lambda *_: None
        self.stream.rounds.rest = mock.Mock(side_effect=Rested)
        self.stream.time = types.SimpleNamespace(
            time=lambda: self.now, monotonic=time.monotonic, strftime=time.strftime
        )
        self.checked, self.stream.checked = self.stream.checked, self.ask
        for source in ("health", "thread_health", "memory", "tidy", "pulse"):
            setattr(self.stream.Watcher, source, lambda _: None)

    def ask(self, target, *more):
        """Note the head that this look sees. A print that is repeated still tells of it."""
        self.seen[target[1]] = self.jobs[target[1]]["head"]
        return self.checked(target, *more)

    def hear(self, text, **_):
        """Judge what the lead reads. A kill can come just before it."""
        self.at("printing")
        if self.owed not in ("", text):
            self.wrong.append("a print before a kill is not repeated")
        self.owed, self.heard = "", text
        for block in re.split(r"\n(?! )", text):
            if not (number := re.search(r"hand-over (\d+)", block)):
                continue
            number = int(number[1])
            job, commit, named = self.handed[number]
            if number < self.told.get(job, 0):
                self.wrong.append(f"hand-over {number} is told after {self.told[job]}")
            self.told[job] = number
            if not (found := VERDICT.search(block)):
                continue
            word, judged = [*filter(None, found.groups()), ""][:2]
            self.count[word] += 1
            right = judged == commit and self.ends[judged] == word
            if word == "newest":
                right = judged == self.seen[job] != commit
            if judged and not right:
                self.wrong.append(f"hand-over {number} of {commit[:2]}: {word} for {judged[:2]}")
            if judged or word == "unknown" and not named:
                self.final.add(number)

    def look(self):
        """Look once, or print and end. The next look after an end is that of a new watcher."""
        self.now += 60
        self.show()
        try:
            self.watcher = self.watcher or self.stream.Watcher()
            self.watcher.next()
        except Rested:
            return True
        except Killed:
            self.count[self.kill[0]] += 1
            self.owed = self.heard if self.kill[0] == "printed" else self.owed
            self.kill[0] = ""
        self.watcher = None
        return False

    def push(self, job):
        self.ends[commit := f"{len(self.ends) + 1:02x}" * 20] = ""
        job["head"] = commit

    def happen(self, event, name):
        """Change the world of one job. What cannot happen now does nothing."""
        job = self.jobs[name]
        if event in KILLS:
            self.kill[0] = event
        elif event == "late":
            self.now += 1800
        elif event == "push":
            self.push(job)
        elif event == "again" and job["status"] == "completed":
            job |= {"status": "running", "run": job["run"] + 1}
        elif event == "end":
            job["status"] = "completed"
        elif event in ("green", "red"):
            self.ends[job["head"]] = self.ends[job["head"]] or event
        elif event.startswith("hand"):
            self.happen("again", name)
            if "unchanged" not in event and any(
                commit == job["head"] for _, commit, _ in self.handed.values()
            ):
                self.push(job)
            number, named = len(self.handed) + 1, "without" not in event
            self.handed[number] = name, job["head"], named
            form = f" into next, head {job['head']}, required checks green." if named else " ready,"
            self.lines.append(f"- NEEDS LEAD {name}: PR #{name}{form} hand-over {number}")

    def show(self):
        """Write what the jobs did since the last look where the watcher reads it."""
        states = {"": None, "green": "SUCCESS", "red": "FAILURE"}
        checks = {}
        for name, job in self.jobs.items():
            row = {"name": f"Door {job['head']}", "conclusion": states[self.ends[job["head"]]]}
            checks[name] = {"headRefOid": job["head"], "statusCheckRollup": [row]}
        threads = [self.own.thread(n, job["status"], job["run"]) for n, job in self.jobs.items()]
        self.own.world(*self.lines, threads=threads, checks=checks)
        self.lines = []

    def play(self, steps):
        """Play one order from the beginning and let everything end. Return what went wrong."""
        for path in self.own.here.iterdir():
            path.unlink()
        self.own.goal.write_text("- start\n")
        self.now, self.watcher, self.kill[0] = 2_000_000_000, None, ""
        self.handed, self.told, self.ends, self.final, self.wrong = {}, {}, {}, set(), []
        self.lines, self.seen, self.owed = [], {}, ""
        self.jobs = {name: {"status": "running", "run": 1} for name in "12"}
        for job in self.jobs.values():
            self.push(job)
        for event, name in [("look", "1"), *steps]:
            self.look() if event == "look" else self.happen(event, name)
        self.kill[0] = ""
        for name in self.jobs:
            self.happen("end", name)
            self.happen("green", name)
        if not any(self.look() for _ in range(8)):
            self.wrong.append("the watcher never comes to rest")
        if self.owed:
            self.wrong.append("the print before the last kill is not repeated")
        last = {job: number for number, (job, *_) in self.handed.items()}
        lost = [f"no verdict for hand-over {n}" for n in last.values() if n not in self.final]
        return self.wrong + lost

    def shortest(self, steps):
        """Leave out each step that the failure does not need."""
        for place in reversed(range(len(steps))):
            fewer = steps[:place] + steps[place + 1 :]
            steps = fewer if self.play(fewer) else steps
        return f"{self.play(steps)} after {steps}"

    def test_each_last_hand_over_gets_the_verdict_of_its_own_commit(self):
        known = [(event, "1") for event in KNOWN]
        self.assertEqual(self.play(known), [], known)
        for seed in range(ORDERS):
            dice = random.Random(seed)
            steps = [(dice.choice(EVENTS), dice.choice("12")) for _ in range(STEPS)]
            if self.play(steps):
                self.fail(f"seed {seed}: {self.shortest(steps)}")
        verdicts = sum(self.count[word] for word in ("green", "red", "newest", "unknown"))
        self.assertGreaterEqual(verdicts, LEAST, self.count)
        self.assertEqual([point for point in KILLS if not self.count[point]], [])


if __name__ == "__main__":
    unittest.main()
