"""Tests of the garbage collector: a private repository, and stand-ins for T3, GitHub and Codex."""

import datetime
import fcntl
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
sys.path[:0] = [str(HERE), str(ROOT), *(str(ROOT / name) for name in ("machine", "delegation"))]
import fuel
import session_days
import sessions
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
    "codex": """#!{python}
import os, pathlib, sys
top = pathlib.Path(os.environ["TOP"])
with open(top / "calls", "a") as file:
    print("codex", *sys.argv[1:], file=file)
if (top / "codex-refuses").exists():
    sys.exit("failed to delete session")
for path in (top / ".codex").rglob(f"*{{sys.argv[-1]}}*"):
    path.unlink()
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
MACHINE = """
[queue]
folder = "{top}/queue"
slots = 2
[[projects]]
name = "shop"
checkout = "{top}/checkout"
settings = "{top}/project.toml"
slots = 1
"""
NAMES = [f"{n}0000000-0000-4000-8000-000000000000" for n in range(1, 10)]


def day(ago):
    """Return a day of UTC, so many days ago."""
    return str((datetime.datetime.now(datetime.UTC) - datetime.timedelta(days=ago)).date())


class World(unittest.TestCase):
    """One project, whose yesterday is counted. The user said yes to the times."""

    def setUp(self):
        self.top = Path(self.enterContext(tempfile.TemporaryDirectory(prefix="gc-"))).resolve()
        for name in ("bin", "state", "queue", "trees", "lead"):
            (self.top / name).mkdir()
        for name, text in FAKES.items():
            (self.top / "bin" / name).write_text(text.format(python=sys.executable))
            (self.top / "bin" / name).chmod(0o755)
        self.checkout, self.origin = self.top / "checkout", self.top / "made-up/shop"
        self.env = {key: one for key, one in os.environ.items() if key[:8] != "FACTORY_"}
        self.env |= {"HOME": str(self.top), "TOP": str(self.top)}
        self.env |= {"PATH": f"{self.top / 'bin'}:{os.environ['PATH']}"}
        self.env |= github(self.top, self.top) | {"FACTORY_MACHINE": str(self.top / "machine.toml")}
        for name in ("GIT_AUTHOR", "GIT_COMMITTER"):
            self.env |= {f"{name}_NAME": "t", f"{name}_EMAIL": "t@localhost"}
        self.origin.mkdir(parents=True)
        self.git(*INIT, "-q", "-b", "trunk", where=self.origin)
        (self.origin / "source").write_text("one\n")
        (self.origin / ".gitignore").write_text("build/\n*.local\n.cache/\n")
        self.git("add", "-A", where=self.origin)
        self.git("commit", "-qm", "start", where=self.origin)
        self.git(*CLONE, "-q", str(self.origin), str(self.checkout), where=self.top)
        self.git("remote", "set-url", "origin", "ssh://github.com/made-up/shop")
        (self.top / "project.toml").write_text(SETTINGS.format(top=self.top))
        (self.top / "machine.toml").write_text(MACHINE.format(top=self.top))
        self.threads, self.merged, self.opened = [self.thread("other")], [], []
        self.lines, self.opened_days = {}, [day(1)]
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
        zero = {"Claude": 0, "Codex": 0, "running": 0}
        rest = {"unpriced": {}, "unread": {}}
        rows = [{"day": one, "projects": ["shop"]} for one in self.opened_days]
        rows += [
            {"day": one, "project": "shop", "dollars": zero, "merged": 0} | rest
            for one in self.opened_days
        ]
        kept = {
            (one, "shop"): {"day": one, "project": "shop", "sessions": []}
            for one in self.opened_days
        }
        for name, every in (("cost", rows), ("session", (kept | self.lines).values())):
            text = "".join(json.dumps(row) + "\n" for row in every)
            (self.top / f"queue/{name}-days.jsonl").write_text(text)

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

    def test_a_merged_one_goes_at_once_with_its_branch_on_github_and_its_thread(self):
        folder = self.tree(age=0)
        self.git("push", "-q", "origin", "job")
        self.threads = [self.thread("t", folder, 0, settled=False, branch="job")]
        self.merged = [self.request(folder)]
        self.goes(folder)
        self.assertEqual(self.calls(), ["t3 settle t"])
        self.assertEqual(self.git("branch", "--list", "job", where=self.origin), "")
        self.assertIn("job", self.git("branch"))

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
                self.stays(folder, "no pull request")

    def test_one_day_too_early_it_stays(self):
        self.stays(self.tree(age=6.9), "it has no pull request and is not 7 days old")

    def test_each_late_sign_of_work_keeps_it(self):
        folder = self.tree()
        os.utime(folder / "source")
        self.stays(folder, "not 7 days old")
        self.age(folder, 20)
        self.git("commit", "-q", "--allow-empty", "-m", "more", where=folder)
        os.utime(folder / "source", (0, 0))
        self.stays(folder, "not 7 days old")
        self.age(folder, 20)
        self.threads = [self.thread("t", folder, age=3)]
        self.stays(folder, "not 7 days old")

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
            for where in ({"folder": folder}, {"branch": "job"}):
                with self.subTest(why, where=where):
                    self.threads = [self.thread("t", **where, **more)]
                    self.stays(folder, f"the thread 't' {why}")

    def test_a_pinned_thread_keeps_a_merged_one(self):
        folder = self.tree()
        self.merged = [self.request(folder)]
        self.threads = [self.thread("t", folder, pinned=True)]
        self.stays(folder, "the thread 't' is pinned")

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

    def test_one_inside_another_goes_only_with_that(self):
        folder = self.tree()
        inside = folder / "build/helper"
        self.git("worktree", "add", "-q", "--detach", str(inside))
        for one in (inside, folder):
            self.age(one, 20)
        self.threads = [self.thread("t", folder, status="running")]
        self.stays(inside, "it goes with the worktree around it")
        self.threads = [self.thread("other")]
        self.goes(folder)
        self.assertEqual(len(self.git("worktree", "list").splitlines()), 1)

    def test_what_changes_between_the_list_and_the_removal_stays(self):
        folder = self.tree()
        changes = {
            "uncommitted files": f"echo x > {folder}/new.txt",
            "the thread 't' works": f"cp {self.top}/later {self.top}/threads",
        }
        later = [self.thread("t", folder, status="running")]
        (self.top / "later").write_text(json.dumps(later))
        for why, change in changes.items():
            with self.subTest(why):
                (self.top / "hook").write_text(change)
                said = self.say("remove")
                self.assertIn("removed nothing", said)
                self.assertIn(why, said)
                self.assertTrue(folder.exists())
                (folder / "new.txt").unlink(missing_ok=True)

    def test_no_answer_of_t3_or_github_removes_nothing(self):
        folder = self.tree()
        self.threads = []
        self.assertIn("NOT JUDGED  worktree: T3 returned no threads", self.say())
        self.assertIn("removed nothing", self.say("remove"))
        self.threads = [self.thread("other")]
        (self.top / "bin/gh").write_text("#!/bin/sh\necho no network >&2; exit 1\n")
        self.assertIn("no network", self.say("remove"))
        self.assertTrue(folder.exists())


class Broken(World):
    """A removal that broke off, as Git leaves it: some files are gone, and its entry is there."""

    def setUp(self):
        super().setUp()
        self.folder = self.tree()
        admin = self.git("rev-parse", "--absolute-git-dir", where=self.folder)
        head = self.git("rev-parse", "HEAD", where=self.folder)
        path = self.top / "state/garbage.json"
        began = {"removing": {str(self.folder): {"head": head, "git": admin}}}
        path.write_text(json.dumps(json.loads(path.read_text()) | began))

    def ends(self):
        said = self.say("remove")
        self.assertFalse(self.folder.exists(), said)
        self.assertNotIn(str(self.folder), self.git("worktree", "list"))
        state = json.loads((self.top / "state/garbage.json").read_text())
        self.assertEqual(state["removing"], {})

    def test_some_files_are_gone(self):
        (self.folder / "source").unlink()
        self.ends()

    def test_the_link_to_git_is_gone_too(self):
        (self.folder / "source").unlink()
        (self.folder / ".git").unlink()
        self.ends()

    def test_the_whole_folder_is_gone(self):
        subprocess.run(["rm", "-r", str(self.folder)], check=True)
        self.ends()

    def test_a_file_that_somebody_wrote_since_then_stays(self):
        (self.folder / "source").unlink()
        (self.folder / "new.txt").write_text("only copy")
        self.assertIn("uncommitted files", self.say())
        self.say("remove")
        self.assertEqual((self.folder / "new.txt").read_text(), "only copy")

    def test_a_new_worktree_at_the_same_place_waits_its_days(self):
        self.git("worktree", "remove", str(self.folder))
        self.git("worktree", "add", "-q", str(self.folder), "job")
        self.say("remove")
        self.assertTrue(self.folder.exists())


class Gates(World):
    def setUp(self):
        super().setUp()
        self.folder = self.tree()

    def held(self, why):
        said = self.say("remove")
        self.assertIn("nothing was removed", said)
        self.assertRegex(said, why)
        self.assertEqual(said.count("\n"), 1)
        self.assertTrue(self.folder.exists())

    def test_before_a_yes_it_only_says_what_would_go(self):
        (self.top / "state/garbage.json").unlink()
        self.held("nobody agreed to these times. 1 worktree, up to .* would go.*garbage.py")

    def test_another_table_needs_a_new_yes(self):
        with (self.top / "project.toml").open("a") as file:
            file.write('[tidy]\ndisposable = ["build"]\n')
        self.held("nobody agreed to these times")
        self.agree()
        self.goes(self.folder)

    def test_a_yes_to_another_list_is_refused(self):
        done = self.run_it("yes", "00000000")
        self.assertEqual(done.returncode, 1)
        self.assertIn("is not the code of the times of now", done.stderr)

    def test_a_day_that_is_not_counted_holds_everything(self):
        self.opened_days = [day(2)]
        self.held(f"{day(1)} is not counted yet")
        self.opened_days = [day(3), day(1)]
        self.write()
        for name, line in (("cost", 2), ("session", 0)):
            with self.subTest(name):
                self.write()
                path = self.top / f"queue/{name}-days.jsonl"
                rows = path.read_text().splitlines(keepends=True)
                path.write_text("".join(row for place, row in enumerate(rows) if place != line))
                done = self.run_it("remove")
                self.assertIn(f"nothing was removed: {day(3)} is not counted yet", done.stdout)
                self.assertTrue(self.folder.exists())

    def test_one_call_at_a_time_removes(self):
        with (self.top / "state/garbage.lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            self.write()
            done = self.run_it("remove")
        self.assertIn("another call removes things now", done.stderr)
        self.assertTrue(self.folder.exists())


class Sessions(World):
    """Sessions of Codex with one step of 40 days ago, kept for the project."""

    def setUp(self):
        super().setUp()
        self.folder = self.top / "trees/gone"
        self.fill()

    def fill(self, count=fuel.CODEX_NEWEST):
        """Give the gauge newer logs, so that the old ones are not among those it reads."""
        for number in range(count):
            self.log(f"{number:08d}-aaaa-4000-8000-000000000000", age=0)

    def log(self, number, root=None, age=40, folder=None, output=5, **more):
        """Write the file of one session, and return its path."""
        at = (datetime.datetime.now(datetime.UTC) - datetime.timedelta(days=age)).isoformat()
        where = str(folder or self.folder)
        use = {"input_tokens": 3, "cached_input_tokens": 1, "output_tokens": output}
        info = {"last_token_usage": use, "total_token_usage": {"total_tokens": 1}}
        rows = [
            {"type": "session_meta", "payload": {"id": number, "session_id": root or number}},
            {"type": "turn_context", "payload": {"model": "m", "effort": "low"}},
            {"type": "event_msg", "payload": {"type": "token_count", "info": info}},
        ]
        rows[0]["payload"] |= {"cwd": where} | more
        path = self.top / f".codex/sessions/2026/rollout-2026-{number}.jsonl"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("".join(json.dumps({"timestamp": at} | row) + "\n" for row in rows))
        os.utime(path, (time.time() - age * DAY,) * 2)
        return path

    def keep(self, *paths, name="shop", running=False):
        """Keep the rows of some files as cost.py does."""
        found = [sessions.read_one(("Codex", str(path), "")) for path in paths]
        days = {(step.day, name) for one in found for step in one.steps.values()}
        places = [sessions.Place(name, running)] * len(found)
        self.lines |= session_days.lines(found, places, days, {})
        self.opened_days = sorted({*self.opened_days, *(one for one, _ in days)})

    def kept(self, path, why):
        number = re.search(r"2026-(.*)\.jsonl", path.name)[1]
        self.assertRegex(self.say(), rf"(?m)^stays  Codex session .* {number}  .*{why}")
        self.say("remove")
        self.assertTrue(path.exists())
        self.assertEqual(self.calls(), [])

    def test_a_counted_one_goes_with_its_helper_by_the_command_of_codex(self):
        root, helper = NAMES[:2]
        paths = self.log(root), self.log(helper, root)
        self.keep(*paths)
        said = self.say("remove")
        self.assertIn("removed 1 Codex session, up to", said)
        self.assertEqual(self.calls(), [f"codex delete --force {one}" for one in (helper, root)])
        self.assertFalse(any(path.exists() for path in paths))
        self.assertIn("removed nothing", self.say("remove"))

    def test_one_that_was_never_kept_or_is_of_others_is_not_even_named(self):
        mine, other = self.log(NAMES[0]), self.log(NAMES[1])
        self.keep(other, name="bakery")
        text = self.say()
        for name in NAMES[:2]:
            self.assertNotIn(name, text)
        self.say("remove")
        self.assertTrue(mine.exists() and other.exists())

    def test_a_helper_of_another_project_keeps_the_family(self):
        root, helper = self.log(NAMES[0]), self.log(NAMES[1], NAMES[0], age=41)
        self.keep(root)
        self.keep(helper, name="bakery")
        self.kept(root, "another project has a part of it")

    def test_one_day_too_early_it_stays(self):
        path = self.log(NAMES[0], age=29.9)
        self.keep(path)
        self.kept(path, "its last step is not 30 days ago")

    def test_a_late_helper_keeps_the_family(self):
        root, helper = self.log(NAMES[0]), self.log(NAMES[1], NAMES[0], age=10)
        self.keep(root, helper)
        self.kept(root, "its last step is not 30 days ago")

    def test_numbers_that_do_not_match_keep_it(self):
        path = self.log(NAMES[0])
        self.keep(path)
        self.log(NAMES[0], output=6)
        self.kept(path, "has other tokens on .* than are kept")

    def test_a_day_that_was_not_kept_keeps_it(self):
        path = self.log(NAMES[0])
        self.keep(path)
        early = self.log(NAMES[0], age=50).read_text().splitlines(keepends=True)
        path = self.log(NAMES[0])
        more = early[2].replace('"total_tokens": 1', '"total_tokens": 0')
        path.write_text(path.read_text() + more)
        os.utime(path, (time.time() - 40 * DAY,) * 2)
        self.kept(path, f"has other tokens on {day(50)}")

    def test_one_that_cannot_be_read_whole_stays(self):
        path = self.log(NAMES[0])
        self.keep(path)
        with path.open("a") as file:
            file.write('{"type": "token_count"\n')
        os.utime(path, (time.time() - 40 * DAY,) * 2)
        self.kept(path, "cannot be read whole")

    def test_one_outside_the_worktrees_stays(self):
        path = self.log(NAMES[0], folder=self.checkout)
        self.keep(path)
        self.kept(path, "it did not run in a worktree of this project")
        self.keep(path, running=True)
        self.kept(path, "it ran the factory")

    def test_a_thread_that_goes_on_in_its_folder_keeps_it(self):
        path = self.log(NAMES[0])
        self.keep(path)
        self.threads = [self.thread("t", self.folder, settled=False)]
        self.kept(path, "the thread 't' goes on in its folder")

    def test_what_the_gauge_of_codex_reads_stays(self):
        path = self.log(NAMES[0])
        self.keep(path)
        for log in (self.top / ".codex").rglob("*-aaaa-*0.jsonl"):
            log.unlink()
        self.fill(fuel.CODEX_NEWEST - 1)
        self.kept(path, "the gauge of the subscriptions reads it")

    def test_a_file_of_this_week_stays_for_the_readers_of_the_allowance(self):
        path = self.log(NAMES[0])
        self.keep(path)
        os.utime(path, (time.time() - 6 * DAY,) * 2)
        self.fill()
        self.kept(path, "the gauge of the subscriptions reads it")

    def test_a_refusal_of_codex_is_told_and_stops_no_other(self):
        path, folder = self.log(NAMES[0]), self.tree()
        self.keep(path)
        (self.top / "codex-refuses").touch()
        said = self.say("remove")
        self.assertIn("removed 1 worktree", said)
        self.assertIn(f"{NAMES[0]} stays: codex delete", said)
        self.assertFalse(folder.exists())

    def test_what_lies_there_from_before_is_counted_and_not_named(self):
        self.log(NAMES[0], age=60)
        text = self.say()
        self.assertRegex(text, rf"Before {day(1)}, .* left 1 sessions of Codex")
        self.assertNotIn(NAMES[0], text)


class Caches(World):
    """A cache of six files of a megabyte, one day older each, and a limit of three."""

    def setUp(self):
        super().setUp()
        self.cache = self.checkout / ".cache/artifacts"
        self.cache.mkdir(parents=True)
        for age in range(6):
            (self.cache / str(age)).write_bytes(os.urandom(10**6))
            os.utime(self.cache / str(age), (time.time() - age * DAY - 60,) * 2)
        self.limit(self.checkout / ".cache", 0.0032)

    def limit(self, folder, most):
        table = f'[[tidy.caches]]\nfolder = "{folder}"\nmost_gb = {most}\n'
        (self.top / "project.toml").write_text(SETTINGS.format(top=self.top) + table)
        self.agree()

    def left(self):
        return sorted(path.name for path in self.cache.iterdir())

    def test_the_least_recently_used_files_go_until_it_fits(self):
        self.assertRegex(self.say(), r"(?m)^GOES   build cache .*: its 3 oldest files go")
        self.assertEqual(len(self.left()), 6)
        self.assertIn("removed 1 build cache, up to 0.00 GB", self.say("remove"))
        self.assertEqual(self.left(), ["0", "1", "2"])
        self.assertIn("removed nothing", self.say("remove"))

    def test_a_late_read_counts_as_use(self):
        old = self.cache / "5"
        os.utime(old, (time.time() - 60, old.stat().st_mtime))
        self.say("remove")
        self.assertEqual(self.left(), ["0", "1", "5"])

    def test_what_was_used_today_stays_above_the_limit(self):
        self.limit(self.checkout / ".cache", 0.0001)
        self.say("remove")
        self.assertEqual(self.left(), ["0"])

    def test_nothing_goes_while_a_build_of_the_project_runs_or_starts(self):
        words = {"project": "shop", "folder": str(self.checkout), "pid": os.getpid(), "since": 1}
        runs, starts = "a build of this project runs", "a build starts"
        for name, said, why in (
            ("slot-0", words, runs),
            ("slot-0", {}, runs),
            ("turn", {}, starts),
            ("slot-0", words | {"project": "bakery"}, ""),
        ):
            with self.subTest(said, name=name), (self.top / "queue" / name).open("w") as held:
                fcntl.flock(held, fcntl.LOCK_EX)
                held.write(json.dumps(said))
                held.flush()
                self.assertIn(why, self.say("remove"))
                self.assertEqual(len(self.left()), 6 if why else 3)

    def test_a_folder_that_is_no_cache_of_the_project_stays(self):
        (self.checkout / "plain").mkdir()
        (self.checkout / "plain/file").write_text("x")
        self.git(*INIT, "-q", str(self.checkout / "build/other"))
        (self.top / "away").mkdir()
        for folder, why in (
            (self.top / "away", "it is not below"),
            (self.checkout, "it is not below"),
            (self.checkout / "plain", "git does not ignore it"),
            (self.checkout / "build", "a repository lies in it"),
            (self.checkout / "none", "there is no such folder"),
        ):
            with self.subTest(why):
                self.limit(folder, 0.0000001)
                self.assertRegex(self.say(), rf"(?m)^stays  build cache .*{why}")
        self.git("add", "-f", ".cache/artifacts/5")
        self.limit(self.checkout / ".cache", 0.0032)
        self.assertRegex(self.say(), r"(?m)^stays  build cache .*git keeps files of it")
        self.say("remove")
        self.assertEqual(len(self.left()), 6)


if __name__ == "__main__":
    unittest.main()
