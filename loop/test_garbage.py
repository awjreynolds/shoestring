"""Tests of the garbage collector: a private repository, and stand-ins for T3 and GitHub."""

import datetime
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path[:0] = [str(HERE), str(ROOT)]
from git_for_tests import CLONE, INIT
from project import github

DAY = 86_400
# Each answers from files in the folder TOP. A file `hook` runs once, at the call of gh that looks
# for open pull requests for the second time: that is after the list and before the first removal.
FAKES = {
    "t3": """#!{python}
import json, os, pathlib, sys
top = pathlib.Path(os.environ["TOP"])
rows = json.loads((top / "threads").read_text())
if sys.argv[2] == "list":
    print(json.dumps(rows))
elif sys.argv[2] == "show":
    print(json.dumps({{"thread": next(row for row in rows if row["threadId"] == sys.argv[3])}}))
else:
    with open(top / "calls", "a") as file:
        print("t3", *sys.argv[2:4], file=file)
    print("{{}}")
""",
    "gh": """#!{python}
import os, pathlib, subprocess, sys
top = pathlib.Path(os.environ["TOP"])
state = sys.argv[sys.argv.index("--state") + 1]
count, hook = top / "looks", top / "hook"
looks = len(count.read_text()) if count.exists() else 0
if state == "open":
    count.write_text("x" * (looks + 1))
    if looks == 1 and hook.exists():
        subprocess.run(["sh", hook], check=True)
print((top / state).read_text())
""",
}
SETTINGS = """
repository = "made-up/shop"
checkout = "{top}/checkout"
[lead]
folder = "{top}/lead"
[paths]
folder = "{top}/state"
goal = "{top}/goal.md"
worktrees = "{top}/trees"
[train]
work = "trunk"
"""


class World(unittest.TestCase):
    """One project. The user said yes to the times."""

    def setUp(self):
        self.top = Path(self.enterContext(tempfile.TemporaryDirectory(prefix="gc-"))).resolve()
        for name in ("bin", "state", "trees", "lead"):
            (self.top / name).mkdir()
        for name, text in FAKES.items():
            (self.top / "bin" / name).write_text(text.format(python=sys.executable))
            (self.top / "bin" / name).chmod(0o755)
        self.checkout, self.origin = self.top / "checkout", self.top / "made-up/shop"
        self.env = {key: one for key, one in os.environ.items() if key[:8] != "FACTORY_"}
        self.env |= {"HOME": str(self.top), "TOP": str(self.top)}
        self.env |= {"PATH": f"{self.top / 'bin'}:{os.environ['PATH']}"}
        self.env |= github(self.top, self.top)
        for name in ("GIT_AUTHOR", "GIT_COMMITTER"):
            self.env |= {f"{name}_NAME": "t", f"{name}_EMAIL": "t@localhost"}
        self.origin.mkdir(parents=True)
        self.git(*INIT, "-q", "-b", "trunk", where=self.origin)
        (self.origin / "source").write_text("one\n")
        (self.origin / ".gitignore").write_text("build/\n*.local\n")
        self.git("add", "-A", where=self.origin)
        self.git("commit", "-qm", "start", where=self.origin)
        self.git(*CLONE, "-q", str(self.origin), str(self.checkout), where=self.top)
        self.git("remote", "set-url", "origin", "ssh://github.com/made-up/shop")
        (self.top / "project.toml").write_text(SETTINGS.format(top=self.top))
        self.threads, self.merged, self.opened = [self.thread("other")], [], []
        self.agree()

    def git(self, *words, where=None):
        done = subprocess.run(
            ["git", *words], cwd=where or self.checkout, env=self.env, check=True,
            capture_output=True, text=True,
        )  # fmt: skip
        return done.stdout.strip()

    def thread(self, name, folder=None, age=20, **more):
        at = datetime.datetime.now(datetime.UTC) - datetime.timedelta(days=age)
        row = {"threadId": name, "projectId": "own", "title": name, "status": "completed"}
        row |= {"settled": True, "updatedAt": at.isoformat(), "pinned": False, "snoozed": False}
        return row | {"worktreePath": folder and str(folder), "branch": None} | more

    def tree(self, name="job", age=20, commit=True):
        """Make a worktree whose files and log are so many days old, with a commit of its own."""
        folder = self.top / "trees" / name
        self.git("worktree", "add", "-q", "-b", name, str(folder))
        if commit:
            (folder / f"{name}.txt").write_text("work\n")
            self.git("add", "-A", where=folder)
            self.git("commit", "-qm", name, where=folder)
        self.age(folder, age)
        return folder

    def age(self, folder, days):
        then = time.time() - days * DAY
        admin = Path(self.git("rev-parse", "--absolute-git-dir", where=folder))
        for path in (
            *folder.rglob("*"),
            folder / ".git",
            folder / ".gitignore",
            admin / "logs/HEAD",
        ):
            os.utime(path, (then, then))

    def request(self, folder, number=7, **more):
        """Return a pull request at the commit of a worktree, as GitHub lists it."""
        row = {"number": number, "headRefOid": self.git("rev-parse", "HEAD", where=folder)}
        row |= {"headRefName": folder.name, "baseRefName": "trunk", "isCrossRepository": False}
        return row | more

    def write(self):
        for name in ("threads", "merged"):
            (self.top / name).write_text(json.dumps(getattr(self, name)))
        (self.top / "open").write_text(json.dumps(self.opened))

    def run_it(self, *words):
        command = [sys.executable, "-B", str(HERE / "garbage.py"), "--settings"]
        return subprocess.run(
            [*command, str(self.top / "project.toml"), *words],
            env=self.env, cwd=self.top, capture_output=True, text=True, timeout=120, check=False,
        )  # fmt: skip

    def say(self, *words):
        self.write()
        (self.top / "looks").unlink(missing_ok=True)
        done = self.run_it(*words)
        self.assertEqual((done.returncode, done.stderr), (0, ""))
        return done.stdout

    def agree(self):
        self.say("yes", re.search(r"yes ([0-9a-f]{8})$", self.say(), re.MULTILINE)[1])

    def calls(self):
        path = self.top / "calls"
        return path.read_text().splitlines() if path.exists() else []

    def goes(self, folder):
        self.assertRegex(self.say(), rf"(?m)^GOES .* {folder} ")
        said = self.say("remove")
        self.assertFalse(folder.exists(), said)
        self.assertIn("removed 1 worktree, up to", said)
        return said

    def stays(self, folder, why):
        """The list says why, and the removal leaves it."""
        self.assertRegex(self.say(), rf"(?m)^stays .* {folder}  .*{why}")
        self.say("remove")
        self.assertTrue(folder.exists())


class Worktrees(World):
    def test_a_quiet_one_without_a_request_goes_and_its_branch_stays(self):
        folder = self.tree()
        commit = self.git("rev-parse", "HEAD", where=folder)
        self.goes(folder)
        self.assertEqual(self.git("rev-parse", "job"), commit)
        self.assertNotIn(str(folder), self.git("worktree", "list"))

    def test_the_list_removes_nothing(self):
        folder = self.tree()
        self.say()
        self.assertTrue(folder.exists())
        self.assertEqual(self.calls(), [])

    def test_a_merged_one_goes_at_once_and_its_branches_and_thread_stay(self):
        folder = self.tree(age=0)
        self.git("push", "-q", "origin", "job")
        self.threads = [self.thread("t", folder, 0, branch="job")]
        self.merged = [self.request(folder)]
        self.goes(folder)
        self.assertEqual(self.calls(), [])
        for where in (self.origin, self.checkout):
            self.assertIn("job", self.git("branch", "--list", "job", where=where))

    def test_only_a_merge_of_this_commit_in_this_project_counts(self):
        folder = self.tree(age=0)
        for more in (
            {"headRefOid": self.git("rev-parse", "trunk")},
            {"headRefOid": "b" * 40},
            {"isCrossRepository": True},
            {"baseRefName": "elsewhere"},
            {"headRefName": "another"},
        ):
            with self.subTest(more):
                self.merged = [self.request(folder, **more)]
                self.stays(folder, "no merged pull request")

    def test_one_day_too_early_it_stays(self):
        self.stays(self.tree(age=6.9), "it has no merged pull request and is not 7 days quiet")

    def test_each_late_sign_of_work_keeps_it(self):
        folder = self.tree()
        os.utime(folder / "source")
        self.stays(folder, "not 7 days quiet")
        self.age(folder, 20)
        self.git("commit", "-q", "--allow-empty", "-m", "more", where=folder)
        os.utime(folder / "source", (0, 0))
        self.stays(folder, "not 7 days quiet")
        self.age(folder, 20)
        self.threads = [self.thread("t", folder, age=3)]
        self.stays(folder, "not 7 days quiet")

    def test_work_that_is_nowhere_else_keeps_it(self):
        folder = self.tree()
        for name, why in (("note.txt", "uncommitted files"), ("note.local", "ignored file")):
            with self.subTest(name):
                (folder / name).write_text("only copy")
                self.age(folder, 20)
                self.stays(folder, why)
                self.assertEqual((folder / name).read_text(), "only copy")
                (folder / name).unlink()
        self.age(folder, 20)
        self.goes(folder)

    def test_a_commit_that_no_branch_has_keeps_it(self):
        folder = self.tree()
        self.git("checkout", "-q", "--detach", where=folder)
        self.git("commit", "-q", "--allow-empty", "-m", "loose", where=folder)
        self.age(folder, 20)
        self.stays(folder, "no branch and no tag has its commit")
        self.git("tag", "kept", where=folder)
        self.goes(folder)

    def test_a_thread_that_is_not_finished_keeps_it(self):
        folder = self.tree()
        cases = {
            "works": {"status": "running"},
            "is pinned": {"pinned": True},
            "is snoozed": {"snoozed": True},
            "is not settled": {"settled": False},
        }
        for why, more in cases.items():
            for where in ({"folder": folder}, {"folder": folder / "deep"}, {"branch": "job"}):
                with self.subTest(why, where=where):
                    self.threads = [self.thread("t", **where, **more)]
                    self.stays(folder, f"the thread 't' {why}")

    def test_a_thread_keeps_a_merged_one_too(self):
        folder = self.tree()
        self.merged = [self.request(folder)]
        for why, more in (("is pinned", {"pinned": True}), ("is not settled", {"settled": False})):
            with self.subTest(why):
                self.threads = [self.thread("t", folder / "deep", **more)]
                self.stays(folder, f"the thread 't' {why}")

    def test_an_open_request_keeps_it(self):
        folder = self.tree()
        for more in ({}, {"headRefName": "x"}, {"headRefOid": "", "baseRefName": "job"}):
            with self.subTest(more):
                self.opened = [self.request(folder, **more)]
                self.stays(folder, "the pull request #7 is open")

    def test_places_that_are_not_for_the_collector_stay(self):
        folder = self.tree()
        self.git("worktree", "lock", "--reason", "mine", str(folder))
        self.stays(folder, "it is locked in git: mine")
        self.git("worktree", "unlock", str(folder))
        away = self.top / "by-hand"
        self.git("worktree", "move", str(folder), str(away))
        self.age(away, 20)
        self.stays(away, "it is not in ")

    def test_what_lies_inside_goes_first_and_an_open_request_of_it_keeps_both(self):
        folder = self.tree()
        inside = folder / "build/helper"
        self.git("worktree", "add", "-q", "-b", "helper", str(inside))
        for one in (inside, folder):
            self.age(one, 20)
        self.opened = [self.request(inside, headRefOid="")]
        self.stays(folder, f"a worktree or a repository lies in it: {inside}")
        self.stays(inside, "the pull request #7 is open")
        self.opened = []
        self.goes(inside)
        self.age(folder, 20)
        self.goes(folder)

    def test_two_worktrees_with_one_branch_both_stay(self):
        folder, other = self.tree(), self.top / "trees/twice"
        self.git("worktree", "add", "-q", "--force", str(other), "job")
        self.age(other, 20)
        self.merged = [self.request(folder)]
        for one in (folder, other):
            self.stays(one, "the branch job is checked out in two folders")

    def test_a_file_whose_changes_git_hides_keeps_it(self):
        folder = self.tree()
        for word in ("assume-unchanged", "skip-worktree"):
            with self.subTest(word):
                self.git("update-index", f"--{word}", "source", where=folder)
                (folder / "source").write_text("only copy")
                self.age(folder, 20)
                self.stays(folder, "git does not show changes of .*/source")
                self.assertEqual((folder / "source").read_text(), "only copy")
                self.git("update-index", f"--no-{word}", "source", where=folder)
                self.git("checkout", "-q", "source", where=folder)

    def test_a_removal_that_broke_off_is_named_and_left(self):
        folder = self.tree()
        (folder / "source").unlink()
        self.stays(folder, "uncommitted files")
        (folder / ".git").unlink()
        self.stays(folder, "its folder or its link to git is gone")

    def test_what_changes_between_the_list_and_the_removal_stays(self):
        folder = self.tree()
        old = "touch -t 202001010000"
        other = f"git -C {self.checkout} worktree"
        changes = {
            "uncommitted files": f"echo x > {folder}/new.txt; {old} {folder}/new.txt",
            "ignored file": f"echo x > {folder}/new.local; {old} {folder}/new.local",
            "the thread 't' works": f"cp {self.top}/later {self.top}/threads",
            "#7 is open": f"cp {self.top}/now {self.top}/open",
            "not the worktree of the list": f"{other} remove {folder}; {other} add -q -f {folder} x",
        }
        self.git("branch", "x", "job")
        (self.top / "now").write_text(json.dumps([self.request(folder)]))
        later = [self.thread("t", folder, status="running")]
        (self.top / "later").write_text(json.dumps(later))
        for why, change in changes.items():
            with self.subTest(why):
                (self.top / "hook").write_text(change)
                said = self.say("remove")
                self.assertIn("removed 0 worktrees", said)
                self.assertIn(why, said)
                self.assertTrue(folder.exists())
                for name in ("new.txt", "new.local"):
                    (folder / name).unlink(missing_ok=True)

    def test_an_answer_that_is_not_whole_removes_nothing(self):
        folder, good = self.tree(), self.request(self.top / "trees/job")
        row = self.thread("t", age=3)
        for name, answers in (
            ("threads", ({}, [], [row | {"title": None}], [row | {"worktreePath": 7}])),
            ("open", ({}, [good | {"headRefName": None}], [{"number": 7}], ["x"])),
            ("merged", ({}, [good | {"isCrossRepository": None}])),
        ):
            for answer in answers:
                with self.subTest(name, answer=answer):
                    self.write()
                    (self.top / name).write_text(json.dumps(answer))
                    done = self.run_it("remove")
                    self.assertEqual((done.returncode, done.stdout), (1, ""))
                    self.assertTrue(folder.exists())
        self.goes(folder)

    def test_an_answer_that_breaks_before_the_removal_stops_it(self):
        folder = self.tree()
        for name in ("threads", "open", "merged"):
            with self.subTest(name):
                (self.top / "hook").write_text(f"echo '{{}}' > {self.top}/{name}")
                said = self.say("remove")
                self.assertRegex(said, "removed 0 worktrees.* gave no ")
                self.assertTrue(folder.exists())


class Yes(World):
    def setUp(self):
        super().setUp()
        self.folder = self.tree()

    def test_before_a_yes_it_looks_at_nothing_and_asks_once_for_each_code(self):
        (self.top / "state/garbage.json").unlink()
        for name in ("gh", "t3"):
            (self.top / "bin" / name).write_text("#!/bin/sh\ntouch $TOP/calls\n")
        for table in ("", '[tidy]\ndisposable = ["build"]\n'):
            with (self.top / "project.toml").open("a") as file:
                file.write(table)
            self.assertIn("off. Show the user the list and ask once: python3", self.say("remove"))
            for _ in range(2):
                self.assertEqual(self.say("remove"), "off, nobody agreed to its times\n")
        self.assertEqual(self.calls(), [])
        self.assertTrue(self.folder.exists())

    def test_another_table_needs_a_new_yes(self):
        with (self.top / "project.toml").open("a") as file:
            file.write('[tidy]\ndisposable = ["build"]\n')
        self.assertIn("off. ", self.say("remove"))
        self.assertTrue(self.folder.exists())
        self.agree()
        self.goes(self.folder)

    def test_a_yes_to_another_list_is_refused(self):
        done = self.run_it("yes", "00000000")
        self.assertEqual(done.returncode, 1)
        self.assertIn("is not the code of the times of now", done.stderr)

    def test_the_list_counts_the_old_sessions_of_codex(self):
        logs = self.top / ".codex/sessions/2026"
        logs.mkdir(parents=True)
        for name, age in (("old", 31), ("new", 29)):
            (logs / f"rollout-{name}.jsonl").write_text("x")
            os.utime(logs / f"rollout-{name}.jsonl", (time.time() - age * DAY,) * 2)
        self.assertIn("older than 30 days, all projects: 1, 0.0 GB", self.say())


if __name__ == "__main__":
    unittest.main()
