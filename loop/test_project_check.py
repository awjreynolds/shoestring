"""The check of a project ends with the line that a hand-over and a merge ask for."""

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import job_rows
import private_words
from git_for_tests import INIT

PROGRAM = Path(__file__).resolve().parent / "project-check.py"


class ProjectCheck(unittest.TestCase):
    def setUp(self):
        self.top = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.git(*INIT, "-q")
        self.git("commit", "-q", "--allow-empty", "-m", "Begin")

    def git(self, *words):
        name = ("-c", "user.name=T", "-c", "user.email=t@users.noreply.github.com")
        done = subprocess.run(
            ["git", "-C", self.top, *name, *words], check=True, capture_output=True, text=True
        )
        return done.stdout.strip()

    def check(self, *words, **env):
        """Return the code and the lines of a call."""
        done = subprocess.run(
            [sys.executable, "-B", PROGRAM, *words], cwd=self.top, text=True, check=False,
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, env=os.environ | env,
        )  # fmt: skip
        return done.returncode, done.stdout.splitlines()

    def test_the_project_gets_no_factory_settings(self):
        code, rows = self.check(
            'test -z "${FACTORY_SETTINGS+x}${FACTORY_MACHINE+x}"',
            "origin/trunk",
            FACTORY_SETTINGS="project.toml",
            FACTORY_MACHINE="machine.toml",
        )
        self.assertEqual(code, 0, rows)

    def test_a_command_without_a_word_ends_with_the_line_that_is_asked_for(self):
        head = self.git("rev-parse", "HEAD")
        for command in ("true", "echo fine", "printf 'no end'", 'test "$BASE" = origin/trunk'):
            with self.subTest(command):
                code, rows = self.check(command, "origin/trunk")
                self.assertEqual((code, rows[-1]), (0, f"REQUIRED CHECKS GREEN {head}"))

    def test_a_command_that_fails_anywhere_is_red(self):
        for command, words in (
            ("echo one; echo two; exit 3", "ended with code 3. Its last line: two"),
            ("false", "ended with code 1. Its last line: none"),
            ("false | cat", "ended with code 1"),
            ("false; echo later", "ended with code 1. Its last line: none"),
            ("no-such-command-here", "ended with code 127"),
            ("git -c user.name=T -c user.email=a@b.c commit -q --allow-empty -m x", "changed the"),
        ):
            with self.subTest(command):
                code, rows = self.check(command, "origin/trunk")
                self.assertEqual((code, rows[-1].startswith("REQUIRED CHECKS RED: ")), (1, True))
                self.assertIn(words, rows[-1])

    def test_a_call_without_a_command_gives_the_usage(self):
        for words in ((), ("true",), (" ", "origin/trunk")):
            code, rows = self.check(*words)
            self.assertEqual((code, "usage: project-check.py COMMAND BASE" in rows), (1, True))


class Rows(unittest.TestCase):
    def test_a_hold_says_its_reason_and_its_next_step(self):
        for base, told in {
            "HOLD: no key yet. NEXT: ask for the key.": ("no key yet", "ask for the key"),
            "HOLD waits for job 3\n NEXT: start it": ("waits for job 3", "start it"),
            "HOLD": None, "HOLD: no key yet": None, "HOLD: NEXT: ask": None,
            "HOLD: no key. NEXT:": None,
        }.items():  # fmt: skip
            with self.subTest(base):
                self.assertTrue(job_rows.held({"base": base}))
                self.assertEqual(job_rows.reason({"base": base}), told)
        for base in ("a" * 40, None, "job-1-on-HOLD"):
            self.assertFalse(job_rows.held({"base": base}))


class Words(unittest.TestCase):
    def test_a_name_is_found_as_whole_words_in_any_letters(self):
        found = private_words.pattern(["Maria Beispiel", "a.b@laden", "mb"]).search
        for text in ("by MARIA  beispiel.", "<a.b@laden>", "/data/mb/x", "mb"):
            self.assertTrue(found(text), text)
        for text in ("Maria", "axb@laden", "thumb", "mbx", ""):
            self.assertFalse(found(text), text)
        self.assertFalse(private_words.pattern([]).search("anything"))


if __name__ == "__main__":
    unittest.main()
