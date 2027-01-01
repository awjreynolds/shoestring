"""The watcher of Dot tells each delivery once, loses none, and writes only where settings say."""

import json
import os
import shutil
import signal
import unittest
from pathlib import Path

from world import PATIENCE, World

KILLED_IN_THE_RECORD = """import os
rename = os.replace
def dying(new, file):
    if str(file).endswith("dot-seen.json"):
        os.truncate(new, 3)
        os.kill(os.getpid(), 9)
    rename(new, file)
os.replace = dying"""
# `happens(number)` runs in the wait for a quiet Dot, once in each of its rounds.
WHILE_QUIET = """import pathlib, rounds
rest, waits = rounds.rest, []
def busy(seconds):
    if seconds == 300:
        waits.append(1)
        happens(len(waits))
    elif waits:
        (drive / "goes-on").touch()
    rest(seconds)
rounds.rest = busy
drive = pathlib.Path({drive!r})
def happens(number):
{happens}
"""


class WatchDot(World):
    def setUp(self):
        super().setUp()
        self.program = self.code / "watch-dot.py"

    def files(self):
        paths = (path for path in self.top.rglob("*") if path.is_file())
        return {str(path): path.stat().st_mtime_ns for path in paths}

    def base(self):
        """Run it once without a delivery: what lies there now counts as seen."""
        if not self.seen.exists():
            out, error = self.quick(self.program).communicate(timeout=PATIENCE)
            self.assertRegex(out, "^ALREADY SEEN: ")
            self.assertEqual(error, "")
        child = self.quick(self.program)
        self.until(self.beat.exists)
        self.ask(child)
        self.assertEqual((child.communicate(timeout=PATIENCE), child.returncode), (("", ""), 0))

    def test_every_call_names_the_same_paths_and_does_nothing(self):
        before = self.files()
        reads = [self.settings, self.drive, self.loads, self.drive / "from-dot.md", self.seen]
        writes = [self.seen, self.state / "dot-seen.json.new", self.beat]
        writes += [self.state / "watch-dot.lock", self.lead / "rounds"]
        lines = sorted([*(f"read {path}" for path in reads), *(f"write {path}" for path in writes)])
        wanted = 0, "\n".join(lines) + "\n", ""
        bare = {"FACTORY_SETTINGS": ""}
        named = "--settings", self.settings, "--paths"
        self.assertEqual(self.call(self.program, *named, **bare), wanted)
        self.assertEqual(self.call(self.program, *named, folder=self.top, **bare), wanted)
        self.assertEqual(self.call(self.program, "--paths"), wanted)
        away = "--settings=../factory.toml", "--paths"
        self.assertEqual(self.call(self.program, *away, folder=self.state, **bare), wanted)
        self.assertEqual(self.files(), before)

    def test_the_call_goes_before_the_variable(self):
        other = self.top / "other"
        other.write_text(self.settings.read_text().replace(f"{self.top}/lead", "/other"))
        variable = {"FACTORY_SETTINGS": str(other)}
        for words, wanted in (((), "/other"), (("--settings", self.settings), self.lead)):
            with self.subTest(wanted=wanted):
                out = self.call(self.program, *words, "--paths", **variable)[1]
                self.assertIn(f"write {wanted}/rounds\n", out)

    def refused(self, code, why, *words, **more):
        """The program ends with one sentence and its code, and writes nothing."""
        ended, out, error = self.call(self.program, *words, **more)
        self.assertEqual((ended, out, error.count("\n")), (code, "", 1), error)
        self.assertRegex(error, why)
        self.assertEqual(list(self.state.iterdir()), [])

    def test_wrong_settings_are_named_in_one_sentence(self):
        text = self.settings.read_text()
        for bad, why in (
            (text.replace("order =", "ordr ="), "missing key: dot.order"),
            (text.replace('folder = "', 'folder = 1 #"'), "lead.folder must be a text"),
            (text.replace("command =", "comand ="), r"missing key: lead.children\[1\].command"),
            ("[lead", "cannot read the settings"),
            (
                text.replace(f'folder = "{self.top}/state', 'folder = "state'),
                "paths.folder must be",
            ),
            (text.replace(f'folder = "{self.top}/lead', 'folder = "~/lead'), "lead.folder must be"),
        ):
            with self.subTest(why):
                self.settings.write_text(bad)
                self.refused(1, f"^REFUSED: .*{why}")
        self.refused(1, "^REFUSED: no settings file. Name it", FACTORY_SETTINGS="")

    def test_a_missing_checkout_is_named_in_one_sentence(self):
        for folder in (self.code, self.code.parent):
            shutil.rmtree(folder)
            self.refused(2, "can't open file '.*watch-dot.py': .*No such file or directory")

    def test_a_delivery_is_told_once_with_a_heartbeat_of_its_own(self):
        (self.loads / "dot-1.json").write_text("{}")
        self.base()
        self.beat.unlink()
        child = self.quick(self.program)
        self.until(self.beat.exists)
        base, first = self.seen.stat().st_mtime_ns, self.beat.stat().st_mtime_ns
        names = ["Drive from-dot.md", "loads dot-1.json"]
        self.assertEqual(sorted(json.loads(self.seen.read_text())), names)
        self.until(lambda: self.beat.stat().st_mtime_ns > first)
        self.assertEqual(self.seen.stat().st_mtime_ns, base)
        (self.drive / "notes.txt").write_text("not from Dot")
        (self.drive / "dot-2.json").write_text("{}")
        said = child.communicate(timeout=PATIENCE)
        self.assertEqual((said, child.returncode), (("FROM DOT: Drive dot-2.json\n", ""), 0))
        self.assertIn("Drive dot-2.json", json.loads(self.seen.read_text()))
        self.beat.unlink()
        self.base()

    def test_a_delivery_is_told_before_it_counts_as_seen_also_of_two_like_names(self):
        self.base()
        for name in ("dot-3 a.md", "dot-3-a.md"):
            (self.drive / name).write_text("x")
            os.utime(self.drive / name, (1, 1))
        said = "FROM DOT: Drive dot-3 a.md, Drive dot-3-a.md\n"
        child = self.quick(self.program, more=KILLED_IN_THE_RECORD)
        out = child.communicate(timeout=PATIENCE)[0]
        self.assertEqual((out, child.returncode), (said, -signal.SIGKILL))
        self.assertEqual(self.quick(self.program).communicate(timeout=PATIENCE)[0], said)

    def test_a_file_that_comes_in_the_quiet_time_is_told_with_the_first(self):
        self.base()
        (self.drive / "dot-1.md").write_text("x")
        more = """    (drive / f"wait-{number}").touch()
    if number == 1:
        (drive / "dot-2.md").write_text("x")"""
        code = WHILE_QUIET.format(drive=str(self.drive), happens=more)
        said = self.quick(self.program, more=code).communicate(timeout=PATIENCE)
        self.assertEqual(said, ("FROM DOT: Drive dot-1.md, Drive dot-2.md\n", ""))
        self.assertEqual(len(list(self.drive.glob("wait-*"))), 2)
        self.beat.unlink()
        self.base()

    def test_nothing_left_after_the_quiet_time_is_no_delivery(self):
        page = self.drive / "from-dot.md"
        for name, text, happens in (
            ("dot-1.md", "x", '(drive / "dot-1.md").unlink(missing_ok=True)'),
            (
                "from-dot.md",
                "Which base?\n",
                'number > 1 or (drive / "from-dot.md").write_text("Done.")',
            ),
        ):
            with self.subTest(name):
                self.base()
                (self.drive / name).write_text(text)
                code = WHILE_QUIET.format(drive=str(self.drive), happens=f"    {happens}")
                child = self.quick(self.program, more=code)
                self.until((self.drive / "goes-on").exists)
                self.assertIsNone(child.poll())
                (self.drive / "dot-9.md").write_text("x")
                out, error = child.communicate(timeout=PATIENCE)
                self.assertRegex(out, r"^FROM DOT: Drive dot-9.md(, Drive from-dot.md)?\n$")
                self.assertEqual((out.count("\n"), error), (1, ""))
                for path in (self.drive / "dot-9.md", self.drive / "goes-on", self.beat):
                    path.unlink()
                page.write_text("fine\n")
                self.seen.unlink()

    def test_without_a_record_the_files_that_count_as_seen_are_named(self):
        (self.loads / "dot-5.patch").write_text("x")
        out, error = self.quick(self.program).communicate(timeout=PATIENCE)
        why = f"ALREADY SEEN: {self.seen} is missing. These files count as told: "
        self.assertEqual((out, error), (f"{why}Drive from-dot.md, loads dot-5.patch\n", ""))
        self.assertIn("loads dot-5.patch", json.loads(self.seen.read_text()))
        self.base()

    def test_an_empty_start_waits_for_the_first_delivery(self):
        (self.drive / "from-dot.md").unlink()
        child = self.quick(self.program)
        self.until(self.beat.exists)
        (self.drive / "dot-1.md").write_text("x")
        said = child.communicate(timeout=PATIENCE)
        self.assertEqual(said, ("FROM DOT: Drive dot-1.md\n", ""))

    def test_a_damaged_record_is_named_in_one_sentence_and_stays(self):
        for text in (b'{"D', b"", b"[]", b"\xff"):
            with self.subTest(text):
                self.seen.write_bytes(text)
                (self.drive / "dot-1.md").write_text("x")
                code, out, error = self.call(self.program)
                self.assertEqual((code, out, error.count("\n")), (1, "", 1), error)
                self.assertRegex(error, f"^REFUSED: {self.seen} is damaged")
                self.assertEqual(self.seen.read_bytes(), text)

    def test_two_folders_with_one_shown_name_are_refused(self):
        text = self.settings.read_text()
        for one, other, shown in (
            (f"{self.top}/a/inbox", f"{self.top}/b/inbox", "inbox"),
            (f"{self.top}/drive", f"{self.top}/b/Drive", "Drive"),
        ):
            for folder in (one, other):
                Path(folder).mkdir(parents=True, exist_ok=True)
            with self.subTest(shown):
                old = f'folders = ["{self.top}/drive", "{self.top}/loads"]'
                self.assertIn(old, text)
                self.settings.write_text(text.replace(old, f'folders = ["{one}", "{other}"]'))
                for words in ((), ("--paths",)):
                    self.refused(1, f"^REFUSED: .*{one}.*{other}.*{shown}", *words)

    def second_project(self):
        """Settings of another project, whose folders all lie in one of its own."""
        (self.top / "second").mkdir()
        shutil.copytree(self.drive, self.top / "second/drive")
        for name in ("loads", "state", "lead"):
            (self.top / "second" / name).mkdir()
        settings = self.top / "second/factory.toml"
        settings.write_text(
            self.settings.read_text().replace(f'"{self.top}/', f'"{self.top}/second/')
        )
        return settings

    def test_two_settings_files_in_one_call_are_refused_and_nothing_is_written(self):
        second = self.second_project()
        before = self.files()
        for words in (
            ("--settings", self.settings, f"--settings={second}"),
            (f"--settings={self.settings}", "--settings", second, "--paths"),
        ):
            self.refused(1, "^REFUSED: --settings", *words)
        self.assertEqual(self.files(), before)

    def test_two_projects_run_from_one_checkout_and_one_working_folder(self):
        second = self.second_project()
        for state in (self.state, second.parent / "state"):
            (state / "dot-seen.json").write_text(json.dumps({"Drive from-dot.md": "0"}))
        first = self.begin(self.program, "--settings", self.settings)
        other = self.start(self.program, "--settings", second)
        self.addCleanup(other.communicate)
        self.addCleanup(other.kill)
        journal = second.parent / f"lead/rounds/{other.pid}.txt"
        self.until(lambda: journal.exists() or other.poll() is not None)
        before = journal.read_text()
        self.assertEqual(before.splitlines()[1], "listens")
        for child, folder in ((first, self.top), (other, second.parent)):
            self.until((folder / "state/dot-round").exists)
            self.assertEqual((folder / "state/watch-dot.lock").read_text(), str(child.pid))
        self.ask(first)
        self.assertEqual((first.communicate(timeout=PATIENCE), first.returncode), (("", ""), 0))
        self.assertIsNone(other.poll())
        self.assertEqual(journal.read_text(), before)

    def test_a_request_ends_the_wait_for_a_quiet_dot(self):
        mark = self.top / "quiet"
        slow = f"""import rounds
rest = rounds.rest
def slowly(seconds):
    if seconds == 300:
        open({str(mark)!r}, "w").close()
        time.sleep = real
    rest(seconds)
rounds.rest = slowly"""
        self.base()
        self.beat.unlink()
        child = self.quick(self.program, more=slow)
        self.until(self.beat.exists)
        seen = self.seen.read_bytes()
        (self.drive / "dot-3.json").write_text("{}")
        self.until(mark.exists)
        self.ask(child)
        self.assertEqual(child.communicate(timeout=PATIENCE), ("", ""))
        self.assertEqual(self.seen.read_bytes(), seen)

    def test_a_changed_page_is_told_only_when_its_newest_part_asks(self):
        self.base()
        page = self.drive / "from-dot.md"
        page.write_text("All done.\n\nOld: which base?\n")
        self.beat.unlink()
        self.base()
        page.write_text("Which base do I take?\n\nAll done.\n")
        said = self.quick(self.program).communicate(timeout=PATIENCE)[0]
        self.assertEqual(said, "FROM DOT: Drive from-dot.md\n")

    def test_ten_failures_in_a_row_end_it_with_the_reason(self):
        self.loads.rmdir()
        child = self.quick(self.program)
        out, error = child.communicate(timeout=PATIENCE)
        self.assertEqual((child.returncode, out), (1, ""))
        self.assertRegex(error, r"^The folders failed 10 times in a row: .*loads'\n$")
        self.assertFalse(self.beat.exists())

    def test_a_request_is_answered_after_a_round_with_an_error(self):
        self.loads.rmdir()
        child = self.begin(self.program)
        self.ask(child)
        self.assertEqual((child.communicate(timeout=PATIENCE), child.returncode), (("", ""), 0))
        self.assertEqual(self.journal(child)[-1], "ended")
        self.assertFalse(self.beat.exists())


if __name__ == "__main__":
    unittest.main()
