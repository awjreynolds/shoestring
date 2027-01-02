"""A program of the loop whose code changes on disk starts itself anew, with real processes."""

import fcntl
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
import unittest.mock
from pathlib import Path

import own_code
from project import Project
from world import HERE, PATIENCE, Session, World, is_free

# It says once which words it loaded, as which process, and the signature that it noted: its first
# round never ends. `words` is loaded at once, `late` never.
PROGRAM = """import os, sys
from pathlib import Path
sys.path[:0] = [{code!r}]
import rounds
import words
STATE = Path({state!r})
def main():
    rounds.begin(STATE / "stream.lock")
    while True:
        (STATE / "says").write_text(
            f"{{words.TEXT}} {{os.getpid()}} {{rounds.CODE[0].runs}}"
        )
        rounds.rest(10**9)
def never():
    import late
if __name__ == "__main__":
    main()
"""
# New code that holds still when the process with the number in the file `who` loads it, or when
# another one does: the trial. `there` says so, and `go` lets it go on.
HOLDS = """import os, time
from pathlib import Path
STATE, TEXT = Path({state!r}), "new"
if (str(os.getpid()) == (STATE / "who").read_text()) is {itself}:
    (STATE / "there").touch()
    while not (STATE / "go").exists():
        time.sleep(0.01)
"""
# The first signature of each process is wrong, so no start anew is ever the right one.
NEVER_AGREES = """
REAL, CALLS = signature, []
def signature(script, root):
    CALLS.append(1)
    return "x" if len(CALLS) == 1 else REAL(script, root)
"""
# The looks of one program at made-up signatures. Only the second c is tried.
LOOKS = """import sys
sys.path.insert(0, {code!r})
import rounds, own_code
seen, tried = iter("aabcc"), []
own_code.changed_since = lambda *_: False
own_code.signature = lambda *_: next(seen)
own_code.trial = lambda *_: tried.append("trial") or "no"
code = rounds.Code("Thu Jan 1 00:00:00 2026", [])
rounds.JOURNAL.parent.mkdir(parents=True)
for _ in range(4):
    code.next = 0
    code.look()
    print(len(tried))
"""
# A start anew that is only noted. Something happens while the journal is written, the last thing
# before it.
LATE = """import os, sys
sys.path.insert(0, {code!r})
import rounds, own_code, safe_write
from pathlib import Path
real = safe_write.append
def append(file, line):
    real(file, line)
    {late}
safe_write.append = append
own_code.trial = lambda *_: ""
os.execve = lambda *_: print("started")
sys.argv = [{program!r}]
rounds.JOURNAL.parent.mkdir(parents=True, exist_ok=True)
rounds.JOURNAL.write_text("listens\\n")
code = rounds.Code("Thu Jan 1 00:00:00 2026", [])
code.compare()
code.compare()
print(rounds.JOURNAL.read_text(), end="")
"""
# A pause of 200 seconds by a made-up clock. Each trial takes 60 of them and ends badly.
SLOW = """import sys, types
sys.path.insert(0, {code!r})
import rounds, own_code
sys.argv = [{program!r}]
rounds.JOURNAL.parent.mkdir(parents=True)
code = rounds.Code("Thu Jan 1 00:00:00 2026", [])
now, trials = [1000], []
def passes(seconds):
    now[0] += seconds
def trial(*_):
    trials.append(now[0])
    passes(60)
    return "it hangs"
own_code.trial, rounds.LOOK = trial, 60
rounds.time = types.SimpleNamespace(monotonic=lambda: now[0], sleep=passes)
code.next, code.seen = 0, own_code.signature(code.script, code.root)
rounds.CODE.append(code)
rounds.rest(200)
print(round(now[0] - 1000), len(trials))
"""
# The ps of this system, but each start is some seconds off, as on Linux after the clock was set.
MOVED = """#!{python} -B
import datetime, re, subprocess, sys
form = "%a %b %d %H:%M:%S %Y"
def moved(found):
    start = datetime.datetime.strptime(" ".join(found[2].split()), form)
    return found[1] + (start + datetime.timedelta(seconds={seconds})).strftime(form)
done = subprocess.run([{ps!r}, *sys.argv[1:]], capture_output=True, text=True)
print(re.sub(r"(?m)^( *\\d+ +)(\\w+ +\\w+ +\\d+ [\\d:]+ \\d+)", moved, done.stdout), end="")
sys.exit(done.returncode)
"""
# One process that takes its journal twice, as after a start anew. The clock is set in between.
TWICE = """import os, sys
sys.path.insert(0, {code!r})
import rounds
rounds.begin(rounds.FOLDER.parent / "one.lock")
with rounds.JOURNAL.open("a") as file:
    file.write("anew other-code\\n")
os.environ["PATH"] = {path!r}
rounds.begin(rounds.FOLDER.parent / "two.lock")
print("anew other-code" in rounds.JOURNAL.read_text())
"""
LOADED = """import os, runpy, sys
sys.argv = sys.argv[1:]
sys.path[0] = os.path.dirname(sys.argv[0])
try:
    runpy.run_path(sys.argv[0], run_name="look")
except SystemExit:
    pass
print(*(getattr(one, "__file__", None) for one in list(sys.modules.values())), sep="\\n")
"""
SOON = (("\nLOOK, TRIES = 60, 2\n", "\nLOOK, TRIES = 0.1, 2\n"), ("min(1, seconds)", "0.02"))


class Anew(World):
    def setUp(self):
        super().setUp()
        self.goal = self.top / "goal.md"
        text = (HERE / "rounds.py").read_text()
        for old, new in SOON:
            self.assertEqual(text.count(old), 1, old)
            text = text.replace(old, new)
        (self.code / "rounds.py").write_text(text)
        self.program = self.code / "stream.py"
        self.program.write_text(PROGRAM.format(code=str(self.code), state=str(self.state)))
        self.words("old")
        for name in ("late.py", "other.py"):
            (self.code / name).write_text("")
        self.git = self.code.parent / ".git"
        self.git.mkdir()

    def words(self, text):
        (self.code / "words.py").write_text(f"TEXT = {text!r}\n")

    def holds(self, child, *, itself):
        """Put new code there that holds still in this process, or in its trial."""
        (self.state / "who").write_text(str(child.pid))
        text = HOLDS.format(state=str(self.state), itself=itself)
        (self.code / "words.py").write_text(text)
        self.until((self.state / "there").exists)

    def runs(self, text="old"):
        """Start the program and wait for its first round, in which it knows its code.

        Its files are new, so it may start itself anew once before that. Whether it does depends on
        the system: Linux can tell the start of a process two seconds too early.
        """
        child = self.begin(self.program, "--settings", self.settings, "--once")
        self.says(child, text)
        self.loaded = self.code_of(child)
        return child

    def says(self, child, text):
        """It loaded this text, and noted the signature of it. Nothing of a start anew is left."""
        file = self.state / "says"
        self.until(
            lambda: (
                self.code_of(child)
                and file.exists()
                and file.read_text() == f"{text} {child.pid} {self.code_of(child)}"
            )
        )

    def status(self):
        """Return what the list says of the code of the one program."""
        code, out, error = self.call(self.code / "rounds.py")
        self.assertEqual((code, error, out.count("LIVE: ")), (0, "", 1))
        return out.split(": ", 2)[2].strip()

    def rows(self, child, word):
        return [row for row in self.journal(child) if row.startswith(word)]

    def code_of(self, child):
        rows = self.file(child).read_text().splitlines()
        return next(json.loads(row[5:])[0] for row in rows if row.startswith("code "))

    def stays_old(self, child):
        """The program had time for some looks and did not start anew."""
        time.sleep(0.8)
        self.assertIsNone(child.poll())
        self.assertEqual((self.code_of(child), self.rows(child, "anew")), (self.loaded, []))

    def refuses(self, child, times=1):
        """It lives on and noted so many times that it cannot go over."""
        self.until(lambda: child.poll() is not None or len(self.rows(child, "cannot")) >= times)
        self.assertEqual((child.poll(), len(self.rows(child, "cannot"))), (None, times))

    def ends(self, child):
        self.assertEqual((child.communicate(timeout=PATIENCE), child.returncode), (("", ""), 0))

    def test_a_changed_module_starts_the_same_process_anew(self):
        child = self.runs()
        self.assertEqual(self.status(), "current")
        # More often than a start that never agrees is tried.
        for text in ("new", "newer", "newest"):
            self.words(text)
            self.says(child, text)
        self.assertEqual(self.status(), "current")
        self.assertEqual(self.rows(child, "anew"), [])
        self.assertFalse(self.goal.exists())
        self.ask(child)
        self.ends(child)

    def session(self):
        """Start the program from a session of its own, and wait for its first round."""
        words = [self.program, "--settings", self.settings, "--once"]
        environ = os.environ | {"HOME": str(self.top)}
        session = Session(self, sys.executable, "-B", *words, env=environ, cwd=self.old)
        self.until(self.file(session).exists)
        self.says(session, "old")
        return session

    def lost(self, session):
        """It ended because its session is gone, and said so in the file of its run."""
        self.until(lambda: not session.lives())
        self.assertTrue(is_free(self.state / "stream.lock"))
        reason = "the session that started it is gone, so this program ends"
        self.assertEqual(self.journal(session)[-2:], [reason, "ended"])

    def test_a_start_anew_loses_no_session(self):
        session = self.session()
        self.words("new")
        self.says(session, "new")
        time.sleep(0.5)
        self.assertTrue(session.lives())
        session.kill()
        self.lost(session)

    def test_a_session_that_is_lost_during_a_start_anew_counts(self):
        session = self.session()
        (self.state / "who").write_text(str(session.pid))
        # rounds.py loads this file before it asks for its parent.
        with (self.code / "own_code.py").open("a") as out:
            out.write(HOLDS.format(state=str(self.state), itself=True))
        self.until((self.state / "there").exists)
        session.kill()
        (self.state / "says").unlink()
        (self.state / "go").touch()
        self.lost(session)
        self.assertFalse((self.state / "says").exists(), "it began one more round")

    def test_the_script_and_a_module_that_is_not_loaded_yet_count(self):
        child = self.runs()
        for path in (self.code / "late.py", self.program):
            with self.subTest(path.name):
                (self.state / "says").unlink()
                with path.open("a") as out:
                    out.write("# changed\n")
                self.says(child, "old")

    def test_a_text_a_test_and_another_program_start_nothing(self):
        child = self.runs()
        for name in ("loop/other.py", "loop/test_words.py", "rules.md"):
            (self.code.parent / name).write_text("changed = 1\n")
        os.utime(self.code / "words.py")
        (self.state / "says").unlink()
        self.stays_old(child)
        self.assertFalse((self.state / "says").exists())
        self.assertEqual(self.status(), "current")

    def test_broken_new_code_leaves_the_old_one_running_and_is_told_once(self):
        child = self.runs()
        cases = {
            "TEXT = (": "words.py: ",
            "import nothing_of_this_name": "ModuleNotFoundError",
            "import sys; sys.exit('REFUSED: missing key: x')": "REFUSED: missing key: x",
        }
        for told, (code, why) in enumerate(cases.items(), 1):
            (self.code / "words.py").write_text(f"{code}\n")
            self.refuses(child, told)
            self.stays_old(child)
            self.refuses(child, told)
            lines = self.goal.read_text().splitlines()
            self.assertEqual(len(lines), told)
            self.assertIn(f"- NEEDS LEAD code: stream.py, process {child.pid}, ", lines[-1])
            self.assertIn(why, lines[-1])
            self.assertRegex(self.status(), f"^old and cannot: .*{why}")
        self.words("repaired")
        self.says(child, "repaired")

    def test_a_state_that_each_start_refuses_keeps_the_old_code(self):
        child = self.runs()
        (self.lead / "owner.json").write_text("half")
        self.words("new")
        self.refuses(child)
        self.assertIn("cannot be read", self.goal.read_text())
        self.stays_old(child)

    def test_a_half_moved_checkout_is_waited_for(self):
        for name in ("index.lock", "factory-lock"):
            self.words("old")
            child = self.runs()
            (self.git / name).write_text("a move")
            self.words("half")
            self.stays_old(child)
            self.assertEqual(self.status(), "old, restarts by itself")
            self.words("whole")
            os.truncate(self.git / name, 0)
            if name == "index.lock":
                (self.git / name).unlink()
            self.says(child, "whole")
            self.ask(child)
            self.ends(child)

    def test_an_old_lock_of_git_is_told(self):
        child = self.runs()
        lock = self.git / "index.lock"
        lock.touch()
        os.utime(lock, (1, 1))
        self.words("new")
        self.refuses(child)
        self.assertIn(str(lock), self.goal.read_text())
        self.assertRegex(self.status(), "^old and cannot: ")

    def test_two_looks_must_agree_before_a_trial(self):
        said = self.call("-c", LOOKS.format(code=str(self.code)))
        self.assertEqual(said, (0, "0\n0\n0\n1\n", ""))

    def test_stop_during_the_trial_ends_it(self):
        child = self.runs()
        self.holds(child, itself=False)
        self.ask(child)
        (self.state / "go").touch()
        self.ends(child)
        self.assertEqual(self.journal(child), ["listens", "stop", "ended"])

    def test_stop_while_the_new_code_loads_ends_it(self):
        child = self.runs()
        self.holds(child, itself=True)
        self.ask(child)
        (self.state / "says").unlink()
        (self.state / "go").touch()
        self.until(lambda: child.poll() is not None or (self.state / "says").exists())
        self.assertFalse((self.state / "says").exists())
        self.ends(child)
        self.assertEqual(self.journal(child)[-2:], ["stop", "ended"])

    def test_after_finish_it_does_not_start_anew(self):
        child = self.runs()
        (self.lead / "start.lock").write_text("finished\n")
        self.words("new")
        self.stays_old(child)
        self.ask(child)
        self.ends(child)

    def test_two_programs_never_hold_one_lock(self):
        """Another one takes the lock while the new code loads. Then the first one ends."""
        child = self.runs()
        self.holds(child, itself=True)
        second = self.runs("new")
        (self.state / "go").touch()
        _, error = child.communicate(timeout=PATIENCE)
        self.assertEqual(child.returncode, 1)
        self.assertIn(f"stream.py runs already as process {second.pid}.", error)
        self.assertIsNone(second.poll())
        self.assertEqual((self.state / "stream.lock").read_text(), str(second.pid))

    def test_no_update_comes_in_while_the_new_code_loads(self):
        def update():
            """Take the lock of the checkout alone, as an update does."""
            with (self.git / "factory-lock").open("a+") as file:
                fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)

        child = self.runs()
        self.holds(child, itself=True)
        self.assertRaises(BlockingIOError, update)
        (self.state / "go").touch()
        self.says(child, "new")
        self.assertRaises(BlockingIOError, update)
        self.ask(child)
        self.ends(child)
        update()

    def test_the_last_look_before_the_start_anew_sees_a_move(self):
        changes = {
            "pass": "started\n",
            f"Path({str(self.code / 'words.py')!r}).write_text('half')": "",
            f"Path({str(self.git / 'index.lock')!r}).touch()": "",
        }
        for late, said in changes.items():
            with self.subTest(late):
                text = LATE.format(code=str(self.code), program=str(self.program), late=late)
                self.assertEqual(self.call("-c", text), (0, f"{said}listens\n", ""))

    def test_a_slow_trial_neither_repeats_at_once_nor_makes_the_pause_longer(self):
        shutil.copy(HERE / "rounds.py", self.code)
        text = SLOW.format(code=str(self.code), program=str(self.program))
        self.assertEqual(self.call("-c", text), (0, "200 2\n", ""))

    def test_code_that_never_agrees_is_tried_twice(self):
        child = self.runs()
        with (self.code / "own_code.py").open("a") as out:
            out.write(NEVER_AGREES)
        self.until(lambda: self.rows(child, "cannot") or len(self.rows(child, "anew")) > 2)
        time.sleep(0.5)
        self.assertIsNone(child.poll())
        self.assertEqual(len(self.rows(child, "anew")), 2)
        told = self.goal.read_text()
        self.assertEqual(told.count("NEEDS LEAD"), 1)
        self.assertIn("it started itself anew 2 times", told)

    def test_a_file_that_changed_while_the_program_began(self):
        """Nobody knows which text it loaded. So it starts anew once, and then it is current."""
        new = "import os\nos.utime(__file__)\n"
        time.sleep(1.01 - time.time() % 1)
        (self.code / "words.py").write_text(f"{new}TEXT = 'old'\n")
        child = self.begin(self.program, "--settings", self.settings)
        self.assertEqual(self.code_of(child), "")
        self.until(lambda: self.code_of(child))
        self.assertIsNone(child.poll())
        self.assertEqual(self.status(), "current")

    def test_a_journal_from_before_is_unknown(self):
        child = self.runs()
        rows = self.file(child).read_text().splitlines()
        self.file(child).write_text("\n".join([rows[0], "listens", ""]))
        self.assertEqual(self.status(), "unknown")

    def noted(self, *command, rows="stop\n"):
        """Start a command that is no program of the loop and note it as a run with a stop."""
        child = subprocess.Popen(command, stdin=subprocess.PIPE)
        self.addCleanup(child.communicate)
        self.addCleanup(child.kill)
        code = f"import sys; sys.path.insert(0, {str(self.code)!r}); import rounds; "
        code += f"print(rounds.processes('-p', '{child.pid}')['{child.pid}'][0])"
        start = self.call("-c", code)[1].strip()
        path = self.lead / f"rounds/{child.pid}.txt"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f"run {child.pid} {start}\nlistens\n{rows}")
        return child, path

    def test_a_process_without_a_command_is_still_its_run(self):
        """So it looks in the moment of a start anew. Its file, with a stop in it, stays."""
        bare, file = self.noted("cat")
        row = json.dumps(["x", "/some/loop/dispatch.py", "/some"])
        known, _ = self.noted("cat", rows=f"code {row}\n")
        other, _ = self.noted("sleep", str(2 * PATIENCE))
        self.runs()
        self.assertTrue(file.exists())
        said = self.call(self.code / "rounds.py")[1]
        # The readers of this list take the one word before the number.
        self.assertRegex(said, rf"(LIVE: |; )[\w.-]+, process {bare.pid}: ")
        # Who looks for the dispatcher finds it, and starts no second one.
        self.assertIn(f"dispatch.py, process {known.pid}: old, restarts by itself", said)
        self.assertNotIn(f"process {other.pid}", said)
        bare.kill()
        os.waitid(os.P_PID, bare.pid, os.WEXITED | os.WNOWAIT)
        self.assertNotIn(f"process {bare.pid}", self.call(self.code / "rounds.py")[1])

    def moved(self, seconds):
        """Return a search path whose ps tells each start so many seconds later."""
        folder = self.top / f"moved {seconds}"
        folder.mkdir()
        text = MOVED.format(python=sys.executable, seconds=seconds, ps=shutil.which("ps"))
        (folder / "ps").write_text(text)
        (folder / "ps").chmod(0o755)
        return f"{folder}{os.pathsep}{os.environ['PATH']}"

    def test_a_clock_that_is_set_loses_no_run(self):
        child = self.runs()
        bare, _ = self.noted("cat", rows="")
        clean = f"import sys; sys.path.insert(0, {str(self.code)!r}); import rounds; rounds.clean()"
        for seconds in (-1, 1):
            with self.subTest(seconds):
                path = self.moved(seconds)
                code, out, error = self.call(self.code / "rounds.py", PATH=path)
                self.assertEqual((code, error), (0, ""))
                self.assertIn(f"stream.py, process {child.pid}: current", out)
                self.assertIn(f"process {bare.pid}: ", out)
                self.assertEqual(self.call("-c", clean, PATH=path), (0, "", ""))
                self.assertTrue(self.file(child).exists())
                twice = TWICE.format(code=str(self.code), path=path)
                self.assertEqual(self.call("-c", twice), (0, "True\n", ""))
        bare.kill()
        bare.wait()
        out = self.call(self.code / "rounds.py", "stop", PATH=path)[1]
        self.assertIn(f"ended: stream.py, process {child.pid}\n", out)
        self.assertEqual(child.wait(timeout=PATIENCE), 0)


class Files(unittest.TestCase):
    """What counts as the code of the real programs."""

    def test_each_file_that_a_real_program_loads_counts(self):
        # Without good settings a program stops where it reads them. By then its imports are done.
        for name in ("dispatch.py", "hosted.py", "merge-when-green.py", "stream.py"):
            with self.subTest(name):
                script, root = HERE / name, HERE.parent
                done = subprocess.run(
                    [sys.executable, "-B", "-c", LOADED, script, "--settings", "/dev/null"],
                    capture_output=True, text=True, check=True, cwd="/",
                )  # fmt: skip
                there = {row for row in done.stdout.splitlines() if row.startswith(f"{root}/")}
                self.assertIn(str(root / "factory_settings.py"), there)
                self.assertLessEqual(there, set(map(str, own_code.files(script, root))))

    def test_what_the_dispatcher_loads_late_counts_and_other_programs_do_not(self):
        names = {path.name for path in own_code.files(HERE / "dispatch.py", HERE.parent)}
        self.assertLessEqual({"dispatch.py", "rounds.py", "thread.py", "policy.py"}, names)
        self.assertFalse(names & {"stream.py", "merge-when-green.py", "hosted.py", "land.py"})


class MayStart(unittest.TestCase):
    """A trial asks what the program itself asks before it begins."""

    def setUp(self):
        self.top = Path(self.enterContext(tempfile.TemporaryDirectory(prefix="trial-"))).resolve()
        self.project = Project(self.top / "project")
        text = self.project.settings.read_text()
        more = '[train]\nalways = ["Tests"]\ncheck_files = "^checks/"\n'
        self.project.settings.write_text(text.replace("[train]\n", more))

    def trial(self, script, *words):
        environ = self.project.environment({"FACTORY_SETTINGS": str(self.project.settings)})
        with unittest.mock.patch.dict(os.environ, environ):
            return own_code.trial(str(script), str(script.parents[1]), words)

    def test_the_merge_program_refuses_the_checkout_of_another_repository(self):
        origin = ["git", "-C", self.project.top / "checkout", "remote"]
        for words, why in (
            (("add", "origin", "https://github.com/own/project"), ""),
            (("set-url", "origin", "https://github.com/else/where"), "else/where, not own/project"),
        ):
            subprocess.run([*origin, *words], check=True)
            self.assertIn(why, said := self.trial(HERE / "merge-when-green.py", "run"))
            self.assertEqual(bool(why), bool(said), said)

    def test_the_dispatcher_loads_what_it_needs_for_the_first_job(self):
        code = self.top / "factory"
        for folder in ("loop", "delegation", "machine"):
            shutil.copytree(HERE.parent / folder, code / folder)
        for name in ("disk.py", "factory_settings.py", "safe_write.py"):
            shutil.copy(HERE.parent / name, code)
        self.assertEqual(self.trial(code / "loop/dispatch.py"), "")
        (code / "delegation/thread.py").unlink()
        self.assertIn("No module named 'thread'", self.trial(code / "loop/dispatch.py"))

    def test_the_watcher_refuses_a_call_that_it_does_not_know(self):
        self.assertNotEqual(self.trial(HERE / "stream.py", "--other"), "")


class Texts(World):
    """The texts that the orchestrator follows from memory."""

    def setUp(self):
        super().setUp()
        self.kit = self.code.parent / "orchestrator"
        (self.kit / "templates").mkdir(parents=True)
        self.lead.mkdir()
        self.page = self.top / "models.md"
        self.files = [self.page, self.kit / "rules.md"]
        self.files += [self.kit / "templates" / name for name in ("hourly.md", "daily.md")]
        for path in self.files:
            path.write_text("old\n")
        text = self.settings.read_text()
        self.settings.write_text(text.replace("[lead]\n", f'[lead]\nrules = "{self.page}"\n'))

    def named(self):
        code, out, error = self.call(self.code / "rounds.py")
        self.assertEqual((code, error), (0, ""))
        line = next((row for row in out.splitlines() if row.startswith("READ AGAIN")), "")
        return [path for path in self.files if str(path) in line]

    def read(self):
        code, out, error = self.call(self.code / "rounds.py", "read")
        self.assertEqual((code, error, out.count("\n")), (0, "", 1))

    def test_a_changed_text_is_named_until_it_is_read(self):
        self.assertEqual(self.named(), self.files)
        self.read()
        self.assertEqual(self.named(), [])
        for path in self.files:
            with self.subTest(path.name):
                path.write_text("new\n")
                self.assertEqual(self.named(), [path])
                self.read()
        (self.lead / "read.json").write_text("half")
        self.assertEqual(self.named(), self.files)

    def test_a_project_without_rules_of_the_kit_hears_nothing(self):
        text = self.settings.read_text()
        self.settings.write_text(text.replace(f'rules = "{self.page}"\n', ""))
        self.assertEqual(self.named(), [])


if __name__ == "__main__":
    unittest.main()
