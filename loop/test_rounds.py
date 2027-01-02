"""One of each program, and an end on request, whichever path started it.

The watcher of Dot is the real one. The other three are stand-ins that use the real rounds.py.
"""

import json
import shutil
import subprocess
import time
import unittest

from project import Project
from world import HERE, LOOP, PATIENCE, World, ended

# A program begins right after the look at the processes, and has half written its file.
BEGINS = """import rounds
rounds.FOLDER.mkdir(parents=True)
half, real = rounds.FOLDER / "99999999.txt.new", rounds.processes
def processes(*which):
    found = real(*which)
    half.touch()
    return found
rounds.processes = processes
rounds.clean()
print(half.exists())
"""
# Another process takes a file away right after this step of a look.
GONE = """import sys; sys.path.insert(0, {code!r})
from pathlib import Path
import rounds
real = rounds.{step}
def step(*words):
    found = real(*words)
    # Other programs of this machine are looked at too: only the call that saw the file counts.
    if {step!r} == "processes" or found[1] == Path({path!r}):
        Path({path!r}).unlink(missing_ok=True)
    return found
rounds.{step} = step
print(rounds.live())
"""
# Another program takes the file away during a look, and a new one writes it before the clean.
REPLACED = """import sys; sys.path.insert(0, {code!r})
from pathlib import Path
import rounds
path, processes, look = Path({path!r}), rounds.processes, rounds.look
def gone(*words):
    found = processes(*words)
    path.unlink(missing_ok=True)
    return found
def replaced():
    found = look()
    path.write_text("new\\n")
    return found
rounds.processes, rounds.look = gone, replaced
rounds.clean()
print(path.read_text())
"""
# The file goes away right after `stop` saw it.
ASKED = """import sys; sys.path.insert(0, {code!r})
from pathlib import Path
import rounds
path, exists = Path({path!r}), Path.exists
def seen(self, **more):
    found = exists(self, **more)
    if self == path and found and sys._getframe(1).f_code.co_name == "stop":
        path.unlink()
    return found
Path.exists = seen
print(sorted(rounds.stop().values()), exists(path))
"""

# A program whose starter is gone before it begins, as with launchd: its parent is process 1.
ORPHAN = """import os, sys, time
sys.path.insert(0, {code!r})
if os.fork():
    os._exit(0)
while os.getppid() != 1:
    time.sleep(0.01)
from pathlib import Path
import rounds
state, parent = Path({state!r}), os.getppid()
rounds.begin(state / "orphan.lock")
for _ in range(20):
    rounds.rest(0.01)
(state / "orphan").write_text(f"20 rounds under {{parent}}")
"""


class Rounds(World):
    def setUp(self):
        super().setUp()
        self.seen.write_text('{"Drive from-dot.md": "0"}')

    def wait_at_most(self, seconds):
        path = self.code / "rounds.py"
        text = (HERE / "rounds.py").read_text()
        self.assertIn("\nWAIT = 540\n", text)
        path.write_text(text.replace("\nWAIT = 540\n", f"\nWAIT = {seconds}\n"))

    def assert_one(self, said, name, child):
        """Exactly this program lives. Its files are so new that it can want a start anew."""
        code, out, error = said
        self.assertEqual((code, error), (0, ""))
        word = "(current|old, restarts by itself)"
        self.assertRegex(out, rf"^LIVE: {name}, process {child.pid}: {word}\n$")

    def stranger(self, *words):
        """Start a program of the old folder that knows nothing of requests."""
        (self.old / "stream.py").write_text(f"import time\ntime.sleep({2 * PATIENCE})\n")
        child = self.start(self.old / "stream.py", *words)
        self.addCleanup(child.communicate)
        self.addCleanup(child.kill)
        return child

    def test_a_program_that_ends_before_it_listens_fails_the_test_with_its_words(self):
        project = Project(self.top / "project")
        self.addCleanup(project.end)
        cases = {
            "world": lambda: self.begin("-c", "import sys; sys.exit('no luck')"),
            "short pauses": lambda: project.begin("no-such.py"),
            "real pauses": lambda: project.real("no-such.py"),
        }
        for name, start in cases.items():
            said = "(?s)ended with code [12]:.*(no luck|no-such.py)"
            with self.subTest(name), self.assertRaisesRegex(AssertionError, said):
                start()

    def look_while_gone(self, step, path):
        """Look at the programs while `path` goes away after `step`."""
        code = GONE.format(code=str(self.code), step=step, path=str(path))
        self.assertEqual(self.call("-c", code), (0, "{}\n", ""))
        self.assertFalse(path.exists())

    def test_settings_of_another_project_that_go_away_during_the_look(self):
        other = self.top / "other.toml"
        other.write_text(self.settings.read_text())
        self.elsewhere("--settings", other)
        self.look_while_gone("settings_of", other)

    def test_a_file_of_a_run_that_goes_away_during_the_look(self):
        """Another program can clean it after this one listed the files."""
        cases = {
            "of a program": self.elsewhere(),
            "of a number that is used again": subprocess.Popen(["sleep", str(2 * PATIENCE)]),
        }
        self.addCleanup(cases["of a number that is used again"].wait)
        self.addCleanup(cases["of a number that is used again"].kill)
        for name, child in cases.items():
            with self.subTest(name):
                path = self.reused(child, f"run {child.pid} Thu Jan 1 00:00:00 2026")
                self.look_while_gone("processes", path)

    def test_a_link_to_the_settings_that_goes_away_during_the_look(self):
        """The file of its run still says that the program is ours."""
        link = self.top / "link.toml"
        link.symlink_to(self.settings)
        child = self.begin(self.path("dispatch.py"), "--settings", link)
        code = GONE.format(code=str(self.code), step="settings_of", path=str(link))
        said = self.call("-c", code.replace("rounds.live()", "rounds.clean()"))
        self.assertEqual(said, (0, f"{{'{child.pid}': 'dispatch.py'}}\n", ""))
        self.assertEqual(self.journal(child), ["listens"])

    def test_a_new_file_of_a_number_outlives_the_clean_that_missed_the_old_one(self):
        cases = {
            "of a program": self.elsewhere(),
            "of a number that is used again": subprocess.Popen(["sleep", str(2 * PATIENCE)]),
        }
        self.addCleanup(cases["of a number that is used again"].wait)
        self.addCleanup(cases["of a number that is used again"].kill)
        for name, child in cases.items():
            with self.subTest(name):
                path = self.reused(child, f"run {child.pid} Thu Jan 1 00:00:00 2026")
                code = REPLACED.format(code=str(self.code), path=str(path))
                self.assertEqual(self.call("-c", code), (0, "new\n\n", ""))

    def test_stop_leaves_a_file_missing_that_goes_away_before_the_request(self):
        self.wait_at_most(1)
        child = self.stranger()
        path = self.reused(child)
        code = ASKED.format(code=str(self.code), path=str(path))
        said = self.call("-c", code)
        self.assertEqual(said, (0, "['stream.py (reads no request)'] False\n", ""))

    def test_a_program_that_never_had_a_session_goes_on(self):
        code = ORPHAN.format(code=str(self.code), state=str(self.state))
        # Its outputs close with the program itself, not with its starter.
        self.assertEqual(self.call("-c", code), (0, "", ""))
        self.assertEqual((self.state / "orphan").read_text(), "20 rounds under 1")

    def test_a_second_program_is_refused_and_names_the_first(self):
        for program, words in LOOP.items():
            with self.subTest(program):
                first = self.begin(self.path(program), *words)
                self.assertEqual(self.journal(first), ["listens"])
                second = self.begin(self.path(program), *words, refused=True)
                _, error = second.communicate(timeout=PATIENCE)
                self.assertEqual((second.returncode, self.journal(second)), (1, []))
                self.assertEqual(
                    error,
                    f"{program} runs already as process {first.pid}. "
                    "This one ends, nothing is lost\n",
                )
                self.assertIsNone(first.poll())
                first.kill()
                first.communicate()
                again = self.begin(self.path(program), *words)
                self.assertEqual(self.journal(again), ["listens"])

    def test_a_program_that_begins_during_the_look_keeps_its_half_file(self):
        """The list of processes is older than that program."""
        code = f"import sys; sys.path.insert(0, {str(self.code)!r})\n" + BEGINS
        self.assertEqual(self.call("-c", code), (0, "True\n", ""))

    def test_two_checkouts_share_one_lock_and_one_list(self):
        away = self.top / "elsewhere/loop"
        shutil.copytree(self.code.parent, away.parent)
        for one, other in ((away, self.code), (self.code, away)):
            with self.subTest(one=one.parent.name):
                first = self.begin(one / "watch-dot.py")
                code, _, error = self.call(other / "watch-dot.py")
                self.assertEqual(code, 1)
                self.assertIn(f"runs already as process {first.pid}.", error)
                for place in (one, other):
                    said = self.call(place / "rounds.py")
                    self.assert_one(said, "watch-dot.py", first)
                code, out, _ = self.call(other / "rounds.py", "stop")
                self.assertEqual((code, first.wait(timeout=PATIENCE)), (0, 0))
                self.assertIn(f"ended: watch-dot.py, process {first.pid}\n", out)

    def test_stop_ends_each_after_its_round_and_names_the_busy_one(self):
        self.wait_at_most(4)
        (self.state / "long").touch()
        children = {name: self.begin(self.path(name), *words) for name, words in LOOP.items()}
        merger = children.pop("merge-when-green.py")
        # `listens` is written before the start is over, so it can still die before its round.
        self.until(lambda: (self.state / "busy").exists() or merger.poll() is not None)
        if merger.poll() is not None:
            self.fail(ended(merger))
        other = subprocess.Popen(["sleep", str(2 * PATIENCE)])
        self.addCleanup(other.wait)
        self.addCleanup(other.kill)
        for number in (other.pid, 99999999):
            (self.lead / f"rounds/{number}.txt").write_text("listens\n")
        code, out, error = self.call(self.code / "rounds.py", "stop")
        self.assertEqual(code, 1)
        busy = f"^STILL BUSY: merge-when-green.py, process {merger.pid}\\. Nothing was cut off"
        self.assertRegex(error, busy)
        for name, child in children.items():
            self.assertIn(f"ended: {name}, process {child.pid}\n", out)
            self.assertEqual(
                (child.wait(timeout=PATIENCE), child.communicate()), (0, ("", "")), name
            )
        self.assertIsNone(merger.poll())
        self.assertIsNone(other.poll())
        left = [path.stem for path in (self.lead / "rounds").iterdir()]
        self.assertEqual(left, [str(merger.pid)])
        self.assertFalse((self.state / "merge-when-green-round").exists())
        (self.state / "long").unlink()
        code, out, _ = self.call(self.code / "rounds.py", "stop")
        self.assertIn("No program of the loop lives\n", out)
        self.assertEqual((code, merger.wait(timeout=PATIENCE)), (0, 0))
        self.assertTrue((self.state / "merge-when-green-round").exists())

    def test_a_request_after_a_half_written_line_is_read_at_once(self):
        child = self.begin(self.path("watch-dot.py"))
        with self.file(child).open("a") as out:
            out.write("sto")
        self.wait_at_most(5)
        code, out, error = self.call(self.code / "rounds.py", "stop")
        self.assertEqual((code, error), (0, ""), out)
        self.assertEqual((child.communicate(timeout=PATIENCE), child.returncode), (("", ""), 0))

    def test_a_program_that_reads_no_request_is_named_and_lives(self):
        self.wait_at_most(1)
        old = self.stranger("--once")
        code, _, error = self.call(self.code / "rounds.py", "stop")
        self.assertEqual(code, 1)
        self.assertIn(f"stream.py (reads no request), process {old.pid}", error)
        self.assertIsNone(old.poll())
        said = self.call(self.code / "rounds.py")
        self.assertEqual(said, (0, f"LIVE: stream.py, process {old.pid}: unknown\n", ""))

    def test_a_short_call_and_a_program_from_elsewhere_are_not_of_the_loop(self):
        self.stranger("--after", "1", "x")
        away = self.top / "away"
        away.mkdir()
        (away / "stream.py").write_text(f"import time\ntime.sleep({2 * PATIENCE})\n")
        other = self.start(away / "stream.py", "--once")
        self.addCleanup(other.communicate)
        self.addCleanup(other.kill)
        said = self.call(self.code / "rounds.py")
        self.assertEqual(said, (0, "No program of the loop lives\n", ""))

    def reused(self, child, *rows):
        """Put a file there that an earlier run with the number of this process left."""
        path = self.file(child)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("\n".join([*rows, "listens", ""]))
        return path

    def elsewhere(self, *words, **more):
        """Start a program of the loop from a folder that this project does not name."""
        folder = self.top / "away"
        folder.mkdir(exist_ok=True)
        (folder / "stream.py").write_text(f"import time\ntime.sleep({2 * PATIENCE})\n")
        child = self.start(folder / "stream.py", *words, **more)
        self.addCleanup(child.communicate)
        self.addCleanup(child.kill)
        return child

    def test_a_number_that_another_project_uses_again(self):
        """A journal of this project never makes a program of another one ours."""
        self.wait_at_most(1)
        other = self.top / "other.toml"
        other.write_text(self.settings.read_text().replace("/lead", "/other-lead"))
        old = "run {0.pid} Thu Jan 1 00:00:00 2026".format
        cases = {
            "it names its settings": (("--settings", other), {}, lambda _: ["ended"]),
            "in one word": ((f"--settings={other}",), {}, lambda _: []),
            "it inherits them": ((), {"FACTORY_SETTINGS": str(other)}, lambda c: [old(c)]),
            "an ended run without a start": ((), {}, lambda _: ["ended"]),
        }
        for name, (words, more, rows) in cases.items():
            for call in ((), ("stop",)):
                with self.subTest(name, call=call):
                    child = self.elsewhere(*words, **more)
                    path = self.reused(child, *rows(child))
                    said = self.call(self.code / "rounds.py", *call)
                    self.assertEqual(said, (0, "No program of the loop lives\n", ""))
                    self.assertEqual(path.exists(), not call)
                    self.assertIsNone(child.poll())

    def test_the_status_changes_nothing_and_a_start_takes_old_files_away(self):
        old = self.lead / "rounds/99999999.txt"
        old.parent.mkdir(parents=True)
        old.write_text("listens\n")
        said = self.call(self.code / "rounds.py")
        self.assertEqual(said, (0, "No program of the loop lives\n", ""))
        self.assertTrue(old.exists())
        child = self.begin(self.path("watch-dot.py"))
        self.until(lambda: not old.exists())
        self.assertEqual(self.journal(child), ["listens"])

    def mark(self, folder, name):
        text = json.dumps({"repository": f"own/{name}", "checkout": f"{self.top}/{name}"})
        (folder / "owner.json").write_text(text)

    def test_the_state_of_another_project_is_not_read_stopped_or_written(self):
        child = self.begin(self.path("watch-dot.py"))
        self.mark(self.lead, "other")
        settings = self.settings.read_text()
        head = f'repository = "own/mine"\ncheckout = "{self.top}/mine"\n'
        self.settings.write_text(head + settings)
        for words in (("rounds.py",), ("rounds.py", "stop"), ("watch-dot.py",)):
            with self.subTest(words):
                before = self.file(child).read_text()
                code, out, error = self.call(self.code / words[0], *words[1:])
                self.assertEqual((code, out, child.poll()), (1, "", None))
                self.assertIn(f"holds the state of own/other in {self.top}/other", error)
                self.assertEqual(self.file(child).read_text(), before)
        self.mark(self.lead, "mine")
        self.assertEqual(self.call(self.code / "rounds.py", "stop")[0], 0)
        (self.lead / "owner.json").write_text("half")
        self.assertIn("cannot be read", self.call(self.code / "rounds.py")[2])

    def test_a_number_that_a_foreign_program_uses_again(self):
        child = subprocess.Popen(["sleep", str(2 * PATIENCE)])
        self.addCleanup(child.wait)
        self.addCleanup(child.kill)
        path = self.reused(child, f"run {child.pid} Thu Jan 1 00:00:00 2026")
        said = self.call(self.code / "rounds.py", "stop")
        self.assertEqual(said, (0, "No program of the loop lives\n", ""))
        self.assertEqual((path.exists(), child.poll()), (False, None))

    def test_a_number_that_the_same_project_uses_again(self):
        """The new run is ours, but the old file does not say that it reads requests."""
        self.wait_at_most(1)
        for words in ((), ("--settings", self.settings)):
            with self.subTest(words=words):
                child = self.stranger(*words)
                path = self.reused(child, f"run {child.pid} Thu Jan 1 00:00:00 2026")
                code, out, error = self.call(self.code / "rounds.py", "stop")
                self.assertEqual((code, out, path.exists()), (1, "", False))
                self.assertIn(f"stream.py (reads no request), process {child.pid}.", error)
                child.kill()
                child.communicate()
        self.wait_at_most(30)
        child = self.begin(self.path("watch-dot.py"))
        self.assertEqual(self.file(child).read_text().count("run "), 1)
        code, out, error = self.call(self.code / "rounds.py", "stop")
        self.assertEqual(code, 0, error)
        self.assertEqual(child.wait(timeout=PATIENCE), 0, out)

    def test_the_run_is_the_same_in_every_language_and_time_zone(self):
        child = self.begin(self.path("watch-dot.py"))
        for more in ({"TZ": "Asia/Tokyo"}, {"LC_ALL": "de_DE.UTF-8", "TZ": "America/New_York"}):
            said = self.call(self.code / "rounds.py", **more)
            self.assert_one(said, "watch-dot.py", child)

    def test_a_program_from_before_the_files_held_a_run_still_ends_on_request(self):
        child = self.begin(self.path("watch-dot.py"))
        self.file(child).write_text("listens\n")
        code, out, _ = self.call(self.code / "rounds.py", "stop")
        self.assertEqual((code, child.wait(timeout=PATIENCE)), (0, 0), out)

    def test_a_link_to_the_settings_is_the_same_file(self):
        link = self.top / "link.toml"
        link.symlink_to(self.settings)
        child = self.elsewhere("--settings", link)
        said = self.call(self.code / "rounds.py")
        self.assertEqual(said, (0, f"LIVE: stream.py, process {child.pid}: unknown\n", ""))

    def test_stop_reaches_only_the_dispatcher_with_the_full_settings_path(self):
        first, second = (Project(self.top / name) for name in ("Client", "Client Work"))
        self.addCleanup(first.end)
        self.addCleanup(second.end)
        other, ours = first.real(), second.real()
        status = second.call("rounds.py")
        stopped = second.call("rounds.py", "stop")
        self.assertEqual(status, (0, f"LIVE: dispatch.py, process {ours.pid}: current\n", ""))
        self.assertEqual(stopped[0], 0, stopped)
        self.assertIn(f"ended: dispatch.py, process {ours.pid}", stopped[1])
        self.assertEqual(ours.wait(timeout=PATIENCE), 0)
        self.assertEqual((other.poll(), first.journal(other)), (None, ["listens"]))

    def test_a_settings_file_is_not_the_start_of_another_file_name(self):
        other = self.top / "factory.toml copy"
        other.write_text(self.settings.read_text().replace("/lead", "/other-lead"))
        child = self.elsewhere(f"--settings={other}", "--once")
        self.reused(child, f"run {child.pid} Thu Jan 1 00:00:00 2026")
        self.assertEqual(
            self.call(self.code / "rounds.py"), (0, "No program of the loop lives\n", "")
        )

    def test_an_ambiguous_settings_path_needs_the_run_of_this_process(self):
        other = self.top / "factory.toml --once"
        other.write_text(self.settings.read_text().replace("/lead", "/other-lead"))
        child = self.elsewhere("--settings", self.settings, "--once")
        self.reused(child, f"run {child.pid} Thu Jan 1 00:00:00 2026")
        said = self.call(self.code / "rounds.py")
        self.assertEqual(said, (0, "No program of the loop lives\n", ""))

    def test_a_long_step_after_settings_cannot_block_another_project(self):
        self.elsewhere("--settings", self.settings, "--after", "4", "x" * 400)
        self.assertEqual(
            self.call(self.code / "rounds.py"), (0, "No program of the loop lives\n", "")
        )

    def test_a_word_in_the_settings_path_is_not_a_short_call(self):
        other = self.top / "our dry run"
        other.mkdir()
        link = other / "factory.toml"
        link.symlink_to(self.settings)
        child = self.begin(self.path("dispatch.py"), "--settings", link)
        said = self.call(self.code / "rounds.py")
        self.assert_one(said, "dispatch.py", child)

    def test_the_script_name_must_be_complete(self):
        script = self.old / "stream.py copy"
        script.write_text(f"import time\ntime.sleep({2 * PATIENCE})\n")
        child = self.start(script, "--settings", self.settings)
        self.addCleanup(child.communicate)
        self.addCleanup(child.kill)
        said = self.call(self.code / "rounds.py")
        self.assertEqual(said, (0, "No program of the loop lives\n", ""))

    def test_a_request_waits_for_the_end_of_a_round(self):
        (self.state / "long").touch()
        child = self.begin(self.old / "merge-when-green.py", "run")
        self.until((self.state / "busy").exists)
        self.ask(child)
        time.sleep(0.5)
        self.assertIsNone(child.poll())
        self.assertFalse((self.state / "merge-when-green-round").exists())
        (self.state / "long").unlink()
        self.assertEqual((child.communicate(timeout=PATIENCE), child.returncode), (("", ""), 0))
        self.assertTrue((self.state / "merge-when-green-round").exists())
        self.assertEqual(self.journal(child), ["listens", "stop", "ended"])

    def test_another_word_gives_the_usage(self):
        code, out, error = self.call(self.code / "rounds.py", "end")
        self.assertEqual((code, out), (1, ""))
        self.assertIn("usage: rounds.py", error)


if __name__ == "__main__":
    unittest.main()
