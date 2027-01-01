"""A brief gets the hand-over of its own project and the rules once. And the two small readers."""

import re
import subprocess
import tempfile
import unittest
from pathlib import Path

from project import HERE, Project, load

SHOWN = """#!/bin/sh
[ "$2 $4" = "show --json" ] || exit 1
echo '{{"messages": [{{"role": "assistant", "text": "early"}},'
echo '{{"role": "user", "text": "no"}}, {{"role": "assistant", "text": "last of '"$3"'"}}]}}'
"""


class Case(unittest.TestCase):
    def setUp(self):
        self.top = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.one = Project(self.top / "one")
        self.rules = self.one.state / "briefs/rules.md"
        self.rules.write_text("RULES. Be kind.\n")


class Brief(Case):
    def setUp(self):
        super().setUp()
        self.complete = load("brief.py", self.one.settings).complete

    def test_a_brief_gets_the_rules_once(self):
        whole = self.complete("Do x.\n", "418")
        self.assertTrue(whole.startswith("Do x.\n\nWHEN YOU FINISH."))
        self.assertTrue(whole.endswith("\n\nRULES. Be kind.\n"))
        state = self.one.state
        for words in (
            f"write {state}/418-report.md, stop your background tasks",
            f"handover.py --settings {self.one.settings} 418 --report {state}/418-report.md --pr",
            "418-report.md --pr TEXTFILE --base next`",
            "The command joins next, runs",
            f"`- NEEDS LEAD 418: ...` in {self.one.goal} instead.",
        ):
            self.assertIn(words, whole)
        self.assertNotRegex(whole, r"\{\w+\}")
        self.assertEqual(self.complete(whole, "418"), whole)

    def test_own_rules_stay_as_they_are(self):
        for text in ("Do x.\nRULES. Mine.\n", "RULES.. a", "a\nRULES\nb"):
            self.assertEqual(self.complete(text, "1"), text)
        self.assertNotEqual(self.complete("The RULES of x", "1"), "The RULES of x")

    def test_two_projects_get_two_commands(self):
        two = Project(self.top / "two words", work="trunk")
        (two.state / "briefs/rules.md").write_text("RULES. Be brave.")
        whole = load("brief.py", two.settings).complete("Do x.", "7")
        self.assertNotIn(str(self.one.top), whole)
        self.assertNotIn(str(two.top), self.complete("Do x.", "7"))

    def test_a_shell_reads_the_command_of_the_hand_over_as_it_is_meant(self):
        for name, work in (("plain", "next"), ("two words; it's $HOME", "a;b$c'd&e")):
            project = Project(self.top / name, work=work)
            whole = load("brief.py", project.settings).complete("Do x.", "7")
            command = re.search("^`(python3 .*)`$", whole, re.MULTILINE)[1]
            shell = 'python3() { printf "%s\\n" "$@"; }\n' + command
            done = subprocess.run(["bash", "-c", shell], capture_output=True, text=True, check=True)
            wanted = ["-B", str(HERE / "handover.py"), "--settings", str(project.settings), "7"]
            wanted += ["--report", f"{project.state}/7-report.md", "--pr", "TEXTFILE"]
            self.assertEqual(done.stdout.splitlines(), [*wanted, "--base", work])

    def test_the_command_of_the_lead(self):
        (self.top / "a.md").write_text("Do x.\n")
        (self.top / "empty.md").write_text("\n")
        said = self.one.call("brief.py", "418", "a.md", folder=self.top)
        self.assertEqual(said, (0, self.complete("Do x.\n", "418"), ""))
        for words in ((), ("x",), ("418", "empty.md"), ("418", "missing.md")):
            code, out, _ = self.one.call("brief.py", *words, folder=self.top)
            self.assertEqual((bool(code), out), (True, ""), words)
        (self.one.state / "briefs/7.md").write_text("Do y.")
        self.assertTrue(self.one.call("brief.py", "7")[1].startswith("Do y.\n\nWHEN"))

    def test_the_paths(self):
        names = "factory.toml", "state/briefs/7.md", "state/briefs/rules.md"
        rows = sorted(f"read {self.one.top}/{n}".replace("/7.md", "/NUMBER.md") for n in names)
        self.assertEqual(self.one.call("brief.py", "--paths"), (0, "\n".join(rows) + "\n", ""))


class Done(Case):
    def test_done_reads_the_folder_of_its_settings(self):
        (self.one.top / "bin/t3").write_text(SHOWN.format())
        (self.one.state / "dispatch.log").write_text("1\n2\n3\n4\n5\n")
        (self.one.state / "told.txt").write_text("the event of mcp:0a-1\n")
        code, out, error = self.one.call("done.sh", "told.txt")
        self.assertEqual((code, error), (0, ""))
        wanted = ["the event of mcp:0a-1", "== mcp:0a-1", "last of mcp:0a-1", *"2345"]
        self.assertEqual(out.splitlines()[1:8], wanted)

    def test_the_paths_and_no_settings(self):
        out = self.one.call("done.sh", "--paths")[1]
        self.assertIn(f"read {self.one.state}/dispatch.log\n", out)
        self.assertEqual(self.one.call("last.sh", "--paths"), (0, "", ""))
        code, out, error = self.one.call("done.sh", "told.txt", settings=False)
        self.assertEqual((code, out), (1, ""))
        self.assertRegex(error, "^REFUSED: no settings file")


if __name__ == "__main__":
    unittest.main()
