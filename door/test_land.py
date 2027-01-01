"""Tests of a landing: a private factory with an origin. gh, the load and joined.py are stand-ins."""

import json
import os
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT / "loop")]
from git_for_tests import CLONE, INIT, git_path
from project import github

MAIL = "1+someone@users.noreply.github.com"
SECONDS = 120
COPIED = (
    *("factory_settings.py", "safe_write.py", "checkout.py", "project_list.py"),
    *("door/land.py", "door/bounded.py", "loop/rounds.py", "loop/state_owner.py"),
    *("loop/own_repository.py", "loop/red_runs.py", "loop/own_code.py"),
)
SETTINGS = """repository = "own/project"
checkout = "{checkout}"
[paths]
folder = "{top}/state"
goal = "{top}/goal.md"
[door]
words = "{top}/words.txt"
author_email = "{mail}"
[lead]
folder = "{top}/lead"
[[lead.children]]
name = "dispatcher"
command = ["python3", "-B", "{factory}/loop/dispatch.py", "--settings", "{top}/project.toml"]
[[lead.children]]
name = "not of the loop"
command = ["python3", "-B", "/elsewhere/other.py"]
"""
# At its end it runs the file `ending`: something that happens while a landing waits for it.
PROGRAM = """import atexit, os, subprocess, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent))
import rounds
ending = Path(os.environ["TOP"], "ending")
atexit.register(lambda: ending.exists() and subprocess.run(["sh", ending], check=True))
rounds.begin(Path(rounds.LEAD["folder"], "dispatch.lock"))
while True:
    rounds.rest(60)
"""
# Each call gets the next row of answers. The last one stays.
GH = """
import json, os, pathlib, sys
top = pathlib.Path(os.environ["TOP"])
with (top / "asked").open("a") as log:
    log.write(" ".join(sys.argv[1:]) + "\\n")
merged = top / "merged.json"
rows = json.loads((top / "answers.json").read_text())
row = rows.pop(0) if len(rows) > 1 else rows[0]
(top / "answers.json").write_text(json.dumps([row, *rows] if not rows else rows))
if "error" in row:
    sys.exit(row["error"])
print(json.dumps(row | (json.loads(merged.read_text()) if merged.exists() else {})))
"""
# The place of a merge: it waits while `hold` exists, and `kill` names a signal for its caller.
JOINED = """
import json, os, pathlib, signal, subprocess, sys, time
top = pathlib.Path(os.environ["TOP"])
with (top / "joined").open("a") as log:
    (top / "joined-pid").write_text(str(os.getpid()))
    log.write(json.dumps([os.getcwd(), os.environ["FACTORY_SETTINGS"], *sys.argv[1:]]) + "\\n")
while (top / "hold").exists():
    time.sleep(0.02)
if (top / "red").exists():
    print("much text")
    sys.exit("RED: test_size.py")
def git(*words):
    done = subprocess.run(["git", *words], check=True, capture_output=True, text=True)
    return done.stdout.strip()
git("fetch", "-q", "origin", "+refs/heads/*:refs/remotes/origin/*")
git("checkout", "-q", "--detach", "origin/main")
git("merge", "-q", "--no-ff", "-m", "Merge", sys.argv[1])
git("push", "-q", "origin", "HEAD:refs/heads/main")
merged = {"state": "MERGED", "mergeCommit": {"oid": git("rev-parse", "HEAD")}}
(top / "merged.json").write_text(json.dumps(merged))
if (top / "unchecked").exists():
    sys.exit("UNCHECKED MAIN: #7 is merged, but main has another tree")
if (top / "kill").exists():
    (top / "kill").unlink()
    os.kill(os.getppid(), signal.SIGKILL)
"""
# Waiting takes no time, but the clock of the program goes on. Each look at the load is told.
QUICK = """
import builtins, json, os, pathlib, runpy, signal, subprocess, sys, time
top, real, clock, late = pathlib.Path(os.environ["TOP"]), time.sleep, time.monotonic, [0]
def sleep(seconds):
    late[0] += seconds
    real(min(seconds, 0.01))
def load():
    rows = json.loads((top / "load.json").read_text())
    (top / "load.json").write_text(json.dumps(rows[1:] or rows))
    with (top / "asked").open("a") as log:
        log.write("load\\n")
    return rows[0], 0, 0
time.sleep, time.monotonic, os.getloadavg = sleep, lambda: clock() + late[0], load
os.cpu_count = lambda: 8
# A disk so slow that the move of the checkout outlives every time limit.
wait = subprocess.Popen.wait
def slow(job, timeout=None):
    if timeout is not None and "--ff-only" in job.args:
        raise subprocess.TimeoutExpired(job.args, timeout)
    return wait(job, timeout)
subprocess.Popen.wait = slow
say = print
def told(*words, **how):
    if str(words[0]).startswith("LANDED") and (top / "kill-late").exists():
        (top / "kill-late").unlink()
        os.kill(os.getpid(), signal.SIGKILL)
    say(*words, **how)
builtins.print = told
sys.argv = sys.argv[1:]
sys.path.insert(0, os.path.dirname(sys.argv[0]))
runpy.run_path(sys.argv[0], run_name="__main__")
"""
GOOD = {"name": "Door", "conclusion": "SUCCESS"}
BEGUN = {"name": "Door", "conclusion": "", "status": "IN_PROGRESS"}


class Landing(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(prefix="land-test-", ignore_cleanup_errors=True)
        self.top = Path(self.enterContext(folder)).resolve()
        self.hub, self.factory = self.top / "hub/own/project", self.top / "factory"
        for name in ("hub/own", "state", "lead", "bin", "tmp"):
            (self.top / name).mkdir(parents=True)
        self.file, self.goal = self.top / "project.toml", self.top / "goal.md"
        self.goal.write_text("# Log\n")
        shell = github(self.top, self.top / "hub")
        self.env = {
            key: value
            for key, value in os.environ.items()
            if not key.startswith(("GIT_", "FACTORY_"))
        }
        self.env |= {
            "HOME": str(self.top),
            "HUB": shell["HUB"],
            "TOP": str(self.top),
            "TMPDIR": str(self.top / "tmp"),
            "PATH": f"{self.top / 'bin'}{os.pathsep}{git_path()}",
            "GIT_CONFIG_SYSTEM": os.devnull,
        }
        (self.top / ".gitconfig").write_text(
            f'[core]\nsshCommand = "{shell["GIT_SSH_COMMAND"]}"\n[ssh]\nvariant = simple\n'
            "[user]\nname = Someone\nemail = nobody@users.noreply.github.com\n"
        )
        (self.top / "bin/gh").write_text(f"#!{sys.executable} -B\n{GH}")
        (self.top / "bin/gh").chmod(0o755)
        self.put("load.json", [1])
        self.settings()
        self.repository()

    def repository(self):
        self.git(*INIT, "-q", "--bare", "-b", "main", self.hub, where=self.top)
        self.git(*INIT, "-q", "-b", "main", self.factory, where=self.top)
        for name in COPIED:
            self.write(name, (ROOT / name).read_text())
        self.write("door/joined.py", JOINED)
        self.write("loop/dispatch.py", PROGRAM)
        self.write("text.md", "one\n")
        self.write(".gitignore", "ignored\n")
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "Start")
        self.git("remote", "add", "origin", "ssh://github.com/own/project.git")
        self.git("push", "-q", "origin", "main")
        self.before = self.git("rev-parse", "HEAD")
        self.work = self.top / "work"
        self.git(*CLONE, "-q", self.hub, self.work, where=self.top)

    def settings(self, **change):
        told = {"top": self.top, "factory": self.factory, "checkout": self.factory, "mail": MAIL}
        self.file.write_text(SETTINGS.format(**told | change))

    def put(self, name, value):
        (self.top / name).write_text(json.dumps(value))

    def write(self, name, text, where=None):
        path = (where or self.factory) / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)

    def git(self, *words, where=None):
        done = subprocess.run(
            ["git", *map(str, words)], cwd=where or self.factory, env=self.env,
            capture_output=True, text=True, check=False,
        )  # fmt: skip
        self.assertEqual(done.returncode, 0, done.stderr)
        return done.stdout.strip()

    def pull(self, *names, **change):
        """Push a request that changes these files, and let GitHub show it."""
        for name in names or ("text.md",):
            self.write(name, "changed = 1\n", self.work)
        self.git("checkout", "-q", "-b", "change", where=self.work)
        self.git("add", "-A", where=self.work)
        self.git("commit", "-q", "-m", "Change", where=self.work)
        self.git("push", "-q", "origin", "change", where=self.work)
        self.head = self.git("rev-parse", "HEAD", where=self.work)
        self.answers(change)
        return self.head

    def answers(self, *changes):
        row = {"state": "OPEN", "isDraft": False, "baseRefName": "main", "headRefOid": self.head}
        row |= {"isCrossRepository": False, "mergeCommit": None, "statusCheckRollup": [GOOD]}
        self.put("answers.json", [row | change for change in changes])

    def start(self, *words):
        said = (self.top / "said").open("w")
        self.addCleanup(said.close)
        words = words or ("7", self.head)
        child = subprocess.Popen(
            [sys.executable, "-B", "-c", QUICK, str(self.factory / "door/land.py"),
             "--settings", str(self.file), *words],
            cwd=self.top, env=self.env, stdout=said, stderr=subprocess.STDOUT,
        )  # fmt: skip
        self.addCleanup(child.wait)
        self.addCleanup(child.kill)
        return child

    def land(self, *words, code=0):
        child = self.start(*words)
        child.wait(SECONDS)
        said = (self.top / "said").read_text()
        self.assertEqual(child.returncode, code, said)
        return said

    def own(self, settings=None):
        """Start the program of a project and wait until it listens."""
        words = [str(self.factory / "loop/dispatch.py"), "--settings", str(settings or self.file)]
        child = subprocess.Popen([sys.executable, "-B", *words], env=self.env)
        self.addCleanup(child.wait)
        self.addCleanup(child.kill)
        folder = (settings or self.file).parent / "lead/rounds"
        self.until(lambda: (folder / f"{child.pid}.txt").exists())
        return child

    def until(self, check):
        end = time.time() + SECONDS
        while not check():
            self.assertLess(time.time(), end, "it did not happen")
            time.sleep(0.02)

    def joined(self):
        file = self.top / "joined"
        return list(map(json.loads, file.read_text().splitlines())) if file.exists() else []

    def at(self, name="HEAD"):
        return self.git("rev-parse", name)

    def log(self):
        return self.goal.read_text().splitlines()[1:]

    def untouched(self, said, *words):
        """Expect a refusal with these words, and that nothing was merged, moved or written."""
        for word in ("REFUSED: ", *words):
            self.assertIn(word, said)
        self.assertEqual(self.git("rev-parse", "main", where=self.hub), self.before)
        self.assertEqual((self.at(), self.log()), (self.before, []))
        self.assertFalse((self.top / "state/land.json").exists())
        self.assertEqual(list((self.top / "tmp").glob("land-*")), [])

    def refused(self, *words):
        """Expect a refusal before joined.py began."""
        self.untouched(self.land(code=1), *words)
        self.assertEqual(self.joined(), [])

    def moved(self, said, end):
        """Expect that the checkout stands at the new main, and one line in the goal file."""
        self.assertNotEqual(self.at(), self.before)
        self.assertEqual(self.at(), self.git("rev-parse", "main", where=self.hub))
        line = f"land: #7 merged as {self.at()[:7]}, checkout at {self.at()[:7]}, {end}"
        self.assertEqual(len(self.log()), 1, self.log())
        self.assertRegex(self.log()[0], rf"^- \d\d \w+ \d\d:\d\d {line}$")
        self.assertIn("LANDED: #7", said)
        self.assertFalse((self.top / "state/land.json").exists())
        self.assertEqual(len(self.joined()), 1)


class Refusals(Landing):
    def test_an_address_that_is_wrong_or_missing_is_told_before_anything_else(self):
        self.pull()
        self.settings(mail="someone at home")
        self.refused("author_email", "does not end with @users.noreply.github.com")
        text = self.file.read_text().replace("author_email", "#")
        self.file.write_text(text)
        self.refused("missing key: author_email under [door]")
        self.assertFalse((self.top / "asked").exists())

    def test_a_request_that_cannot_land(self):
        self.pull()
        cases = {
            "#7 is closed": {"state": "CLOSED"},
            "#7 is a draft": {"isDraft": True},
            "#7 goes into next, not into main": {"baseRefName": "next"},
            "#7 comes from another repository": {"isCrossRepository": True},
            f"is {'1' * 40}, not {self.head}": {"headRefOid": "1" * 40},
        }
        for words, change in cases.items():
            with self.subTest(words):
                self.answers(change)
                self.refused(words)

    def test_a_short_commit_and_another_origin(self):
        self.pull()
        self.untouched(self.land("7", self.head[:9], code=1), "the full commit")
        self.git("remote", "set-url", "origin", "ssh://github.com/own/other.git")
        self.refused("not own/project")

    def test_github_gives_no_answer(self):
        self.pull(error="no network")
        self.refused("gh pr view 7: no network")

    def test_a_red_check_on_github_is_named(self):
        self.pull()
        red = {"name": "Long tests", "conclusion": "FAILURE"}
        self.answers({"statusCheckRollup": [BEGUN]}, {"statusCheckRollup": [GOOD, red]})
        self.refused("red on GitHub: Long tests")

    def test_checks_that_never_end_or_never_appear(self):
        self.pull(statusCheckRollup=[BEGUN])
        self.refused("no result of: Door, after 90 minutes")
        self.answers({"statusCheckRollup": []})
        self.refused("no result of: a first check, after 10 minutes")

    def test_a_machine_that_stays_busy(self):
        self.pull()
        self.put("load.json", [8])
        self.refused("the load is 8 on 8 cores, after 90 minutes")

    def test_the_head_moves_while_it_waits_for_the_checks(self):
        self.pull()
        begun = {"statusCheckRollup": [BEGUN]}
        self.answers(begun, begun, {"headRefOid": "2" * 40})
        self.refused(f"the head of #7 is {'2' * 40}")

    def test_the_head_moves_while_it_waits_for_a_calm_machine(self):
        self.pull()
        self.put("load.json", [64, 64, 1])
        self.answers({}, {}, {"headRefOid": "2" * 40})
        self.refused(f"the head of #7 is {'2' * 40}")
        self.assertIn("load\nload\nload\npr view", (self.top / "asked").read_text())

    def test_a_check_turns_red_while_it_waits_for_a_calm_machine(self):
        self.pull()
        red = {"name": "Door", "conclusion": "FAILURE"}
        self.answers({}, {}, {"statusCheckRollup": [red]})
        self.refused("red on GitHub: Door")

    def test_a_red_joined_check(self):
        self.pull("loop/dispatch.py")
        (self.top / "red").touch()
        own = self.own()
        said = self.land(code=1)
        self.untouched(said, "joined.py: RED: test_size.py", "state/land-7.log")
        self.assertNotIn("much text", said)
        self.assertIsNone(own.poll())


class Landed(Landing):
    def test_a_changed_program_stops_the_own_ones(self):
        self.pull("loop/watch.py", "text.md")
        other = self.top / "other/project.toml"
        for name in ("other/lead", ".config/shoestring-factory"):
            (self.top / name).mkdir(parents=True)
        other.write_text(self.file.read_text().replace(f"{self.top}/lead", f"{other.parent}/lead"))
        rows = (("mine", self.file), ("theirs", other))
        (self.top / ".config/shoestring-factory/machine.toml").write_text(
            "".join(
                f'[[projects]]\nname = "{name}"\ncheckout = "{self.factory}"\n'
                f'settings = "{file}"\nslots = 0\n'
                for name, file in rows
            )
        )
        own, their = self.own(), self.own(other)
        said = self.land()
        self.assertIn(f"ended: dispatch.py, process {own.pid}\n", said)
        self.assertEqual(own.wait(SECONDS), 0)
        self.assertIsNone(their.poll())
        self.moved(said, "restart")
        self.assertIn("Changed programs: loop/watch.py\n", said)
        command = f"python3 -B {self.factory}/loop/dispatch.py --settings {self.file}"
        self.assertIn(f"START AGAIN, each as a background task:\n  {command}\n", said)
        self.assertNotIn("other.py", said)
        self.assertIn(f"tell the lead of theirs: dispatch.py, process {their.pid}\n", said)
        self.assertNotIn("the lead of mine", said)

    def test_text_tests_and_the_setup_stop_nothing(self):
        self.pull("text.md", "loop/test_watch.py", "setup_kit/apply.py", "loop/x.sh")
        own = self.own()
        said = self.land()
        self.moved(said, "no restart")
        self.assertIsNone(own.poll())
        self.assertNotIn("START AGAIN", said)

    def test_joined_gets_the_commit_in_a_folder_that_goes_away(self):
        self.pull()
        self.land()
        [(place, settings, *words)] = self.joined()
        self.assertEqual(words, [self.head, "--merge", "7", "--author-email", MAIL])
        self.assertEqual(settings, str(self.file))
        self.assertTrue(Path(place).is_relative_to(self.top / "tmp"), place)
        self.assertEqual(list((self.top / "tmp").glob("land-*")), [])

    def test_it_waits_for_the_checks_and_for_a_calm_machine(self):
        self.pull()
        self.put("load.json", [64, 8, 7.9])
        begun = {"statusCheckRollup": [BEGUN]}
        self.answers({"error": "lost"}, begun, begun, {"statusCheckRollup": []}, begun, {})
        said = self.land()
        self.moved(said, "no restart")
        self.assertIn("Waiting on GitHub for: Door\n", said)
        self.assertEqual((self.top / "asked").read_text().count("load\n"), 3)

    def test_a_check_that_runs_again_meanwhile_is_waited_for(self):
        self.pull()
        begun = {"statusCheckRollup": [BEGUN]}
        self.answers({}, {}, begun, begun, {})
        said = self.land()
        self.moved(said, "no restart")
        self.assertIn("Waiting on GitHub for: Door\n", said)
        self.assertEqual((self.top / "asked").read_text().count("load\n"), 2)

    def test_a_checkout_that_changes_while_the_programs_end(self):
        self.pull("loop/watch.py")
        cases = (
            ("git switch -q -c mine", "it is on mine, not on main", "git switch -q main"),
            ("echo x > text.md", "uncommitted changes: text.md", "git checkout -q text.md"),
            ("git reset -q --hard origin/main^2", f"from {self.before} to {self.head}", "true"),
        )
        ending = self.top / "ending"
        for command, words, back in cases:
            with self.subTest(command):
                ending.write_text(f"cd '{self.factory}' && {command}")
                own = self.own()
                said = self.land(code=1)
                self.assertIn(words, said)
                self.assertIn("start none before it moved", said)
                self.assertEqual((own.wait(SECONDS), self.log()), (0, []))
                subprocess.run(["sh", "-c", back], cwd=self.factory, env=self.env, check=True)
        ending.unlink()
        self.moved(self.land(), "restart")

    def test_a_local_commit_on_top_of_the_merge(self):
        self.pull()
        self.land()
        self.git("commit", "-q", "--allow-empty", "-m", "Own")
        self.assertIn("its main has commits that origin does not have", self.land())

    def test_a_checkout_that_must_stay_as_it_is(self):
        self.pull("loop/watch.py")
        own = self.own()
        self.write("text.md", "an edit\n")
        said = self.land()
        self.assertIn("it has uncommitted changes: text.md", said)
        self.assertEqual((self.at(), own.poll()), (self.before, None))
        self.assertEqual((self.factory / "text.md").read_text(), "an edit\n")
        self.assertEqual(len(self.log()), 1)
        self.assertIn("checkout not moved", self.log()[0])
        self.git("checkout", "-q", "text.md")
        self.git("switch", "-q", "-c", "mine")
        self.assertIn("it is on mine, not on main", self.land())
        self.git("switch", "-q", "--detach")
        self.assertIn("it is on no branch, not on main", self.land())
        self.git("switch", "-q", "main")
        self.git("commit", "-q", "--allow-empty", "-m", "Own")
        self.assertIn("its main has commits that origin does not have", self.land())
        self.assertIsNone(own.poll())
        self.git("reset", "-q", "--hard", self.before)
        self.assertIn("START AGAIN", self.land())
        self.assertEqual((own.wait(SECONDS), len(self.joined())), (0, 1))
        self.assertIn(", restart", self.log()[-1])

    def test_git_refuses_to_run_over_an_ignored_file(self):
        self.write("ignored", "mine", self.work)
        self.git("add", "-f", "ignored", where=self.work)
        self.pull("loop/watch.py")
        self.write("ignored", "precious")
        said = self.land(code=1)
        self.assertIn("The own programs are stopped: start none before it moved", said)
        self.assertEqual((self.factory / "ignored").read_text(), "precious")
        (self.factory / "ignored").unlink()
        self.moved(self.land(), "restart")

    def test_the_checkout_of_another_repository_is_not_moved(self):
        self.pull("loop/watch.py")
        checkout = self.top / "checkout"
        self.git(*CLONE, "-q", self.hub, checkout, where=self.top)
        address = "ssh://github.com/own/project.git"
        self.git("remote", "set-url", "origin", address, where=checkout)
        self.settings(checkout=checkout)
        self.assertIn("no checkout to move, no restart\nNothing is left to do\n", self.land())
        self.assertEqual(self.git("rev-parse", "HEAD", where=checkout), self.before)
        self.assertEqual(self.at(), self.before)


class Again(Landing):
    """A second call, beside the first one or after its end."""

    def test_after_a_kill_between_the_merge_and_the_move(self):
        self.pull("loop/watch.py")
        (self.top / "kill").touch()
        own = self.own()
        self.land(code=-signal.SIGKILL)
        self.assertEqual((self.at(), self.log(), own.poll()), (self.before, [], None))
        # What is left needs no calm machine.
        self.put("load.json", [64])
        self.moved(self.land(), "restart")
        self.assertEqual(own.wait(SECONDS), 0)

    def test_after_a_kill_behind_the_move_the_restart_is_not_forgotten(self):
        self.pull("loop/watch.py")
        (self.top / "kill").touch()
        self.land(code=-signal.SIGKILL)
        self.git("pull", "-q", "--ff-only", "origin", "main")
        row = {"number": "7", "head": self.head, "old": self.before}
        self.put("state/land.json", row)
        said = self.land("8", self.head, code=1)
        self.assertIn("the move after #7 is not at its end", said)
        self.assertIn(f"project.toml 7 {self.head}", said)
        self.assertIn("START AGAIN", said := self.land())
        self.moved(said, "restart")
        self.assertIn("Changed programs: loop/watch.py\n", said)

    def test_after_a_kill_before_the_last_lines(self):
        self.pull("loop/watch.py")
        (self.top / "kill-late").touch()
        self.assertNotIn("START AGAIN", self.land(code=-signal.SIGKILL))
        said = self.land()
        self.assertIn("START AGAIN", said)
        self.moved(said, "restart")

    def test_stopped_programs_start_again_when_main_took_the_change_back(self):
        self.pull("text.md")
        (self.top / "kill").touch()
        self.land(code=-signal.SIGKILL)
        self.put("state/land.json", {"number": "7", "head": self.head, "old": self.before})
        said = self.land()
        self.assertIn("START AGAIN", said)
        self.moved(said, "restart")

    def test_an_unchecked_main_is_not_taken_in(self):
        self.pull("loop/watch.py")
        (self.top / "unchecked").touch()
        own = self.own()
        for _ in range(2):
            said = self.land(code=1)
            self.assertIn("UNCHECKED MAIN: #7 is merged", said)
            self.assertIn("door/joined.py origin/main\n", said)
            self.assertEqual((self.at(), self.log(), own.poll()), (self.before, [], None))
        # Somebody else merged since, and the lead found main green.
        self.git("pull", "-q", "origin", "main", where=self.work)
        self.git("commit", "-q", "--allow-empty", "-m", "Later", where=self.work)
        self.git("push", "-q", "origin", "HEAD:main", where=self.work)
        (self.top / "state/land-7.log").unlink()
        self.assertIn("START AGAIN", self.land())
        self.assertEqual(self.at(), self.git("rev-parse", "main", where=self.hub))

    def test_a_program_that_does_not_end_keeps_the_checkout_where_it_is(self):
        self.pull("loop/watch.py")
        path = self.factory / "loop/rounds.py"
        path.write_text(path.read_text().replace("\nWAIT = 540\n", "\nWAIT = 1\n"))
        self.git("commit", "-q", "-am", "Wait less")
        self.git("push", "-q", "origin", "main")
        before, own = self.at(), self.own()
        os.kill(own.pid, signal.SIGSTOP)
        said = self.land(code=1)
        self.assertIn(f"STILL BUSY: dispatch.py, process {own.pid}. #7 is merged", said)
        self.assertEqual((self.at(), self.log()), (before, []))
        os.kill(own.pid, signal.SIGCONT)
        self.moved(self.land(), "restart")

    def test_a_repeated_call_writes_no_second_line(self):
        self.pull("loop/watch.py")
        self.land()
        self.moved(self.land(), "restart")

    def test_two_at_once(self):
        self.pull()
        (self.top / "hold").touch()
        first = self.start()
        self.until(self.joined)
        second = self.start()
        said = self.top / "said"
        self.until(lambda: "Another landing runs" in said.read_text())
        # Only the first one is gone. Its joined.py goes on, and the second one waits for that.
        first.kill()
        first.wait()
        time.sleep(0.3)
        self.assertIsNone(second.poll())
        self.assertEqual(len(self.joined()), 1)
        (self.top / "hold").unlink()
        self.assertEqual(second.wait(SECONDS), 0, said.read_text())
        self.moved(said.read_text(), "no restart")

    def test_a_request_to_stop_ends_joined_too(self):
        self.pull()
        (self.top / "hold").touch()
        child = self.start()
        self.until(self.joined)
        child.terminate()
        self.assertEqual(child.wait(SECONDS), 128 + signal.SIGTERM)
        with self.assertRaises(ProcessLookupError):
            os.kill(int((self.top / "joined-pid").read_text()), 0)
        (self.top / "hold").unlink()
        self.assertEqual(list((self.top / "tmp").glob("land-*")), [])
        self.moved(self.land_again(), "no restart")

    def land_again(self):
        """The first joined.py was ended before it merged, so a second one does it."""
        self.assertEqual(self.git("rev-parse", "main", where=self.hub), self.before)
        (self.top / "joined").unlink()
        return self.land()


if __name__ == "__main__":
    unittest.main()
