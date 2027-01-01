"""A file of state is whole at any moment, and no change of two programs is lost."""

import json
import os
import signal
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import safe_write

HERE = Path(__file__).resolve().parent
FULL = OSError("no space left")
MANY = 40
# Four programs at once do one of these again and again.
COUNTS = """import json, sys
import safe_write
file, who = sys.argv[1:]
for number in range({many}):
    {work}
"""
ADDS = "safe_write.append(file, f'{who}-{number}')"
CHANGES = """with safe_write.change(file) as draft:
        draft.text = json.dumps([*json.loads(draft.text or '[]'), f'{who}-{number}'])"""


class SafeWrite(unittest.TestCase):
    def setUp(self):
        self.top = Path(self.enterContext(tempfile.TemporaryDirectory(prefix="write-"))).resolve()
        self.file = self.top / "state.json"

    def put(self, text):
        with safe_write.change(self.file) as draft:
            draft.text = text

    def names(self):
        return sorted(os.listdir(self.top))

    def test_each_way_writes_a_new_file_and_leaves_nothing_beside_it(self):
        for write, text in (
            (lambda: safe_write.replace(self.file, "one\n"), "one\n"),
            (lambda: self.put("two\n"), "two\n"),
            (lambda: safe_write.append(self.file, "three"), "three\n"),
        ):
            with self.subTest(text):
                self.file.unlink(missing_ok=True)
                write()
                self.assertEqual((self.file.read_text(), self.names()), (text, ["state.json"]))

    def test_the_mode_stays_and_a_new_file_has_the_usual_one(self):
        for mode in (0o600, 0o755):
            self.file.write_text("old")
            self.file.chmod(mode)
            for write in (safe_write.replace, safe_write.append):
                write(self.file, "new")
                self.assertEqual(stat.S_IMODE(self.file.stat().st_mode), mode)
            self.put("other")
            self.assertEqual(stat.S_IMODE(self.file.stat().st_mode), mode)
            self.file.unlink()
        (self.top / "usual").touch()
        safe_write.replace(self.file, "new")
        self.assertEqual(self.file.stat().st_mode, (self.top / "usual").stat().st_mode)

    def test_a_link_stays_and_its_target_gets_the_text(self):
        (self.top / "far").mkdir()
        target = self.top / "far/target"
        target.write_text("old\n")
        self.file.symlink_to("far/target")
        safe_write.append(self.file, "more")
        self.assertEqual(target.read_text(), "old\nmore\n")
        self.put("changed\n")
        self.assertEqual(target.read_text(), "changed\n")
        safe_write.replace(self.file, "new\n")
        self.assertEqual((target.read_text(), self.file.is_symlink()), ("new\n", True))
        self.assertEqual(
            (self.names(), os.listdir(target.parent)), (["far", "state.json"], ["target"])
        )

    def test_an_error_leaves_the_old_text_and_no_other_file(self):
        self.file.write_text("old")
        with self.assertRaises(ValueError), safe_write.change(self.file) as draft:
            draft.text = "half"
            raise ValueError
        for name in ("fsync", "replace"):
            with mock.patch.object(os, name, side_effect=FULL):
                self.assertRaisesRegex(OSError, "no space", safe_write.replace, self.file, "new")
                self.assertRaisesRegex(OSError, "no space", self.put, "new")
            self.assertEqual((self.file.read_text(), self.names()), ("old", ["state.json"]))

    def test_a_change_that_changes_nothing_does_not_write(self):
        self.file.write_text("old")
        before = self.file.stat()
        self.put("old")
        after = self.file.stat()
        self.assertEqual((after.st_mtime_ns, after.st_ino), (before.st_mtime_ns, before.st_ino))
        self.file.unlink()
        self.put("")
        self.assertEqual(self.names(), [])

    def test_bytes_that_are_no_text_stay(self):
        self.file.write_bytes(b"\xff\r\n")
        with safe_write.change(self.file) as draft:
            draft.text += "more"
        self.assertEqual(self.file.read_bytes(), b"\xff\r\nmore")

    def test_a_line_after_half_a_line_stands_alone(self):
        self.file.write_text("one\nhal")
        safe_write.append(self.file, "stop")
        safe_write.append(self.file, "end")
        self.assertEqual(self.file.read_text(), "one\nhal\nstop\nend\n")

    def test_a_part_of_a_line_is_told(self):
        with mock.patch.object(os, "write", return_value=2):
            self.assertRaisesRegex(OSError, "only a part", safe_write.append, self.file, "stop")

    def start(self, code, *words):
        command = [sys.executable, "-B", "-c", code, str(self.file), *words]
        child = subprocess.Popen(command, cwd=HERE, stdout=subprocess.PIPE, text=True)
        self.addCleanup(child.communicate)
        self.addCleanup(child.kill)
        return child

    def test_what_a_killed_program_left_beside_the_file_stops_nobody(self):
        self.file.write_text("old")
        dies = """import os, sys, safe_write
os.replace = lambda *names: os.kill(os.getpid(), 9)
safe_write.replace(sys.argv[1], 'a text that is longer')"""
        self.assertEqual(self.start(dies).wait(timeout=20), -signal.SIGKILL)
        self.assertEqual((self.file.read_text(), len(self.names())), ("old", 2))
        self.put("new")
        self.assertEqual((self.file.read_text(), self.names()), ("new", ["state.json"]))

    def test_a_program_that_keeps_the_turn_too_long_is_told(self):
        with safe_write.change(self.file), mock.patch.object(safe_write, "SECONDS", 0.1):
            for write in (safe_write.replace, safe_write.append):
                with self.assertRaisesRegex(TimeoutError, "another program changes .*state.json"):
                    write(self.file, "late")
        self.assertFalse(self.file.exists())

    def test_programs_at_once_lose_no_change(self):
        for name, work in {"append": ADDS, "change": CHANGES}.items():
            with self.subTest(name):
                self.file.unlink(missing_ok=True)
                code = COUNTS.format(many=MANY, work=work)
                children = [self.start(code, who) for who in "abcd"]
                self.assertEqual([child.wait(timeout=60) for child in children], [0] * 4)
                text = self.file.read_text()
                found = text.splitlines() if name == "append" else json.loads(text)
                wanted = {f"{who}-{number}" for who in "abcd" for number in range(MANY)}
                self.assertEqual((set(found), len(found)), (wanted, len(wanted)))
                self.assertEqual(self.names(), ["state.json"])

    def test_a_line_that_is_added_in_a_change_is_not_lost(self):
        self.file.write_text("one\n")
        with safe_write.change(self.file) as draft:
            child = self.start("import sys, safe_write\nsafe_write.append(sys.argv[1], 'three')")
            with self.assertRaises(subprocess.TimeoutExpired):
                child.wait(timeout=1)
            draft.text += "two\n"
        self.assertEqual(child.wait(timeout=20), 0)
        self.assertEqual(self.file.read_text(), "one\ntwo\nthree\n")


if __name__ == "__main__":
    unittest.main()
