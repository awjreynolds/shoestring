"""The archive takes the finished Codex sessions of its own project and no other."""

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from git_for_tests import INIT
from world import PATIENCE

HERE = Path(__file__).resolve().parent
FAKE = """#!{python}
import json, sys
from pathlib import Path
name, words, top = Path(sys.argv[0]).name, sys.argv[1:], Path({top!r})
if name == "codex":
    with (top / "archived").open("a") as out:
        if (top / "refuses").exists():
            sys.exit("codex says no")
        out.write(words[1] + "\\n")
    if words[1] == "s1" and (top / "resume").exists():
        threads = top / "one/app/threads"
        rows = json.loads(threads.read_text())
        rows[0]["status"] = "running"
        threads.write_text(json.dumps(rows))
    if words[1] == "s1" and (top / "touch").exists():
        next(top.glob("home/.codex/sessions/**/rollout-s2.jsonl")).touch()
else:
    rows = json.loads((Path.cwd() / "threads").read_text())
    if words[1] == "show":
        (row,) = [row for row in rows if row["threadId"] == words[2]]
        rows = {{"thread": {{"worktreePath": row["place"]}}}}
    print(json.dumps(rows))
"""
SETTINGS = """repository = "own/{name}"
checkout = "{root}"
[threads]
word = "{word}"
[paths]
folder = "{root}/state"
goal = "{root}/goal.md"
worktrees = "{top}/trees/app"
[lead]
folder = "{root}/lead"
home = "{top}/home"
closed = "{root}/CLOSED"
"""
MARK = "this message came through T3 Code's tools"


def thread(number, status="running", settled=False, provider="codex", word="Task", **more):
    title = f"{word} {number}: x"
    row = {"title": title, "status": status, "settled": settled, "threadId": f"t{number}"}
    row["place"] = None
    row["projectId"] = "own"
    return row | {"providerInstanceId": provider} | more


class Machine(unittest.TestCase):
    """Two projects that share one home, so also the folder of the Codex sessions.

    Both checkouts are called `app`, so T3 puts the worktrees of both into one folder.
    """

    def setUp(self):
        self.top = Path(self.enterContext(tempfile.TemporaryDirectory(prefix="archive-"))).resolve()
        self.sessions = self.top / "home/.codex/sessions/2026/12/31"
        for folder in (self.top / "bin", self.sessions):
            folder.mkdir(parents=True)
        for name in ("t3", "codex"):
            (self.top / "bin" / name).write_text(
                FAKE.format(python=sys.executable, top=str(self.top))
            )
            (self.top / "bin" / name).chmod(0o755)
        self.one, self.two = self.project("one", "Task"), self.project("two", "Piece")

    def project(self, name, word):
        root = self.top / name / "app"
        (root / "state").mkdir(parents=True)
        self.git(root, *INIT, "-q", "-b", "trunk")
        self.git(root, "commit", "-q", "--allow-empty", "-m", "Begin")
        (root / "threads").write_text("[]")
        text = SETTINGS.format(name=name, root=root, word=word, top=self.top)
        (root / "factory.toml").write_text(text)
        return root

    def git(self, folder, *words):
        name = ("-c", "user.name=T", "-c", "user.email=t@users.noreply.github.com")
        subprocess.run(["git", "-C", folder, *name, *words], check=True, capture_output=True)

    def tree(self, root, name):
        """Make a worktree of a project. Its branch is called `name` too."""
        folder = self.top / "trees/app" / name
        self.git(root, "worktree", "add", "-q", "-b", name, folder)
        return folder

    def session(self, name, folder, text=MARK, age=3600, **more):
        path = self.sessions / f"rollout-{name}.jsonl"
        first = {"payload": {"id": name, "cwd": str(folder)} | more}
        path.write_text(json.dumps(first) + "\n" + text + "\n")
        os.utime(path, (1, path.stat().st_mtime - age))

    def run_it(self, root, *threads, program="archive.py", words=()):
        (root / "threads").write_text(json.dumps(threads))
        env = {key: value for key, value in os.environ.items() if key != "FACTORY_SETTINGS"}
        done = subprocess.run(
            [sys.executable, "-B", HERE / program, "--settings", root / "factory.toml", *words],
            env=env | {"PATH": f"{self.top}/bin:{env['PATH']}"},
            cwd=self.top,
            capture_output=True,
            text=True,
            timeout=PATIENCE,
            check=False,
        )
        return done.returncode, done.stdout + done.stderr

    def archived(self):
        path = self.top / "archived"
        return sorted(path.read_text().split()) if path.exists() else []


class Archive(Machine):
    def test_a_resumed_worker_or_fresh_file_stops_the_next_archive(self):
        for change in ("resume", "touch"):
            with self.subTest(change):
                for session in ("s1", "s2"):
                    self.session(session, self.one, age=36 * 60)
                (self.top / change).touch()
                (self.top / "archived").write_text("")
                result = self.run_it(self.one, thread(2, "completed"))
                (self.top / change).unlink()
                self.assertEqual((result, self.archived()), ((0, "archived 1\n"), ["s1"]))

    def test_renamed_live_worker_keeps_its_session(self):
        place = self.tree(self.one, "work")
        self.session("live", place)
        started = {"7": json.dumps({"threadId": "t7"})}
        (self.one / "state/dispatched.json").write_text(json.dumps(started))
        row = thread(7, title="Renamed", place=str(place))
        self.assertEqual(self.run_it(self.one, row, words=("--one",)), (0, "archived 0\n"))
        self.assertEqual(self.archived(), [])

    def test_only_finished_sessions_of_the_own_project_go(self):
        self.session("done", self.tree(self.one, "task-1"))
        live = self.tree(self.one, "renamed-by-its-worker")
        self.session("live", live)
        self.session("queued", self.tree(self.one, "task-3"))
        self.session("reader", self.one)
        self.session("tidy", self.one, f"{MARK} Archive finished T3 Code threads")
        self.session("fresh", self.tree(self.one, "task-4"), age=60)
        self.session("by-hand", self.tree(self.one, "task-5"), "no mark")
        self.session("child", self.tree(self.one, "task-6"), source={"subagent": 1})
        self.session("foreign-reader", self.two)
        self.session("gone", self.top / "trees/app/gone")
        queue = [{"num": 3, "branch": "task-3"}]
        (self.one / "state/queue.json").write_text(json.dumps(queue))
        rows = thread(2, place=str(live)), thread(3, place="/elsewhere"), thread(1, "completed")
        said = self.run_it(self.one, *rows)
        self.assertEqual((said, self.archived()), ((0, "archived 2\n"), ["done", "reader"]))
        self.assertEqual(self.run_it(self.two), (0, "archived 1\n"))
        self.assertEqual(self.archived(), ["done", "foreign-reader", "reader"])

    def test_the_state_of_another_project_archives_nothing(self):
        self.session("reader", self.one)
        mark = {"repository": "own/two", "checkout": str(self.two)}
        (self.one / "state/owner.json").write_text(json.dumps(mark))
        code, said = self.run_it(self.one)
        self.assertEqual((code, self.archived()), (1, []))
        self.assertIn(f"holds the state of own/two in {self.two}", said)

    def test_the_running_job_of_another_project_in_the_same_folder_of_worktrees_stays(self):
        """Two checkouts of one name share this folder, and only git knows whose a worktree is."""
        folder = self.tree(self.two, "piece-1")
        self.session("beta-running", folder)
        self.assertEqual(self.run_it(self.one), (0, "archived 0\n"))
        row = thread(1, word="Piece", place=str(folder))
        self.assertEqual(self.run_it(self.two, row), (0, "archived 0\n"))
        self.assertEqual(self.run_it(self.two), (0, "archived 1\n"))
        self.assertEqual(self.archived(), ["beta-running"])

    def test_a_thread_whose_folder_nobody_knows_stops_it(self):
        self.session("done", self.tree(self.one, "task-1"))
        code, said = self.run_it(self.one, thread(7) | {"place": 7})
        self.assertEqual((code, self.archived()), (1, []))
        self.assertIn("T3 does not say where Task 7: x works, nothing archived", said)

    def test_a_failed_archive_is_an_error_and_stays_to_be_done(self):
        self.session("done", self.tree(self.one, "task-1"))
        (self.top / "refuses").touch()
        said = "archived 0\nFAILED done task-1 codex says no\n"
        self.assertEqual((self.run_it(self.one), self.archived()), ((1, said), []))
        (self.top / "refuses").unlink()
        self.assertEqual(self.run_it(self.one), (0, "archived 1\n"))
        self.assertEqual(self.archived(), ["done"])

    def test_the_session_of_a_thread_that_waits_for_its_background_task_stays(self):
        folder = self.tree(self.one, "task-1")
        self.session("waits", folder)
        for settled in (False, True):
            more = {"pendingBackgroundTasks": 1, "place": str(folder)}
            row = thread(1, "completed", settled, **more)
            self.assertEqual(self.run_it(self.one, row), (0, "archived 0\n"))
        self.assertEqual(self.run_it(self.one, thread(1, "completed")), (0, "archived 1\n"))

    def test_a_project_with_a_dispatcher_needs_its_queue(self):
        self.session("reader", self.one)
        with (self.one / "factory.toml").open("a") as out:
            out.write('[[lead.children]]\nname = "x"\ncommand = ["python3", "/x/dispatch.py"]\n')
        code, said = self.run_it(self.one)
        self.assertEqual((code, self.archived()), (1, []))
        self.assertIn("queue.json is missing, but this project has a dispatcher", said)
        (self.one / "state/queue.json").write_text("[]")
        self.assertEqual(self.run_it(self.one), (0, "archived 1\n"))

    def test_the_calls_that_only_look_archive_nothing(self):
        self.session("done", self.tree(self.one, "task-1"))
        code, said = self.run_it(self.one, words=["--list"])
        self.assertEqual((code, said), (0, "1\n('done', 'task-1')\n"))
        reads = [self.one, self.one / "factory.toml", self.one / "state/queue.json"]
        reads += [
            self.top / "home/.codex/sessions",
            self.one / "state/dispatched.json",
            self.one / "state/t3-project-id",
        ]
        wanted = "".join(f"{line}\n" for line in sorted(f"read {path}" for path in reads))
        wanted += f"write {self.one}/state/t3-project-id\n"
        self.assertEqual(self.run_it(self.one, words=["--paths"]), (0, wanted))
        self.assertEqual(self.archived(), [])


class LiveThreads(Machine):
    """The session of a live thread stays, wherever it works."""

    def live(self, *rows):
        """Return whether the session of these threads stays."""
        if not self.top.joinpath("trees").exists():
            self.session("own", self.tree(self.one, "task-1"))
        place = {"place": str(self.top / "trees/app/task-1")}
        return self.run_it(self.one, *(row | place for row in rows), words=["--list"])[1] == "0\n"

    def test_a_settled_failed_thread_is_not_live(self):
        self.assertFalse(self.live(thread(389, "failed", settled=True)))

    def test_a_slim_codex_worker_is_live(self):
        self.assertTrue(self.live(thread(477, provider="codexWorker")))

    def test_a_failed_thread_that_nobody_settled_is_live(self):
        self.assertTrue(self.live(thread(390, "failed")))

    def test_finished_claude_and_foreign_threads_are_not_live(self):
        claude = thread(2, provider="claudeWorker")
        self.assertFalse(self.live(thread(1, "completed"), claude, thread(3, word="Piece")))

    def test_a_reader_that_works_in_the_checkout_keeps_the_sessions_there(self):
        self.session("reader", self.one)
        self.assertEqual(self.run_it(self.one, thread(8)), (0, "archived 0\n"))
        self.assertEqual(self.run_it(self.one), (0, "archived 1\n"))


class Usage(Machine):
    def limit(self, used, reset):
        limits = {"rate_limits": {"primary": {"used_percent": used, "resets_at": reset}}}
        return json.dumps({"timestamp": "2026-12-31T08:00:00Z", "payload": limits})

    def test_the_last_value_until_the_reset_and_none_without_a_session(self):
        self.assertEqual(
            self.run_it(self.one, program="usage.py"),
            (0, "no Codex session names its allowance in the last 5 days\n"),
        )
        (self.sessions / "a.jsonl").write_text(self.limit(97.5, 4e9) + "\n")
        self.assertIn("now 97.5% after 0.00 h", self.run_it(self.one, program="usage.py")[1])
        (self.sessions / "a.jsonl").write_text(self.limit(97.5, 5) + "\n")
        self.assertIn("now 0.0% after 0.00 h", self.run_it(self.one, program="usage.py")[1])


if __name__ == "__main__":
    unittest.main()
