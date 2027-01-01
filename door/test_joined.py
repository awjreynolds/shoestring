"""Tests of the joined check: local bare repositories, and programs that stand in for gh and uvx."""

import json
import os
import shutil
import subprocess
import sys
import unittest

from test_door import AT, BAD_MAIL, CLONE, ENV, GOOD_MAIL, HERE, INIT, Repository
from world import PATIENCE

# It merges like GitHub: in its own clone, with the newest main. `mode` makes it misbehave.
GH = """
import json, os, subprocess, sys
top, words = os.environ["TOP"], sys.argv[1:]
with open(f"{top}/calls", "a") as log:
    log.write(json.dumps(words) + "\\n")
state = json.load(open(f"{top}/pull.json"))
if "heads" in state:
    state["headRefOid"] = state["heads"][words[2]]
    state["state"] = "OPEN"
if words[1] == "view":
    print(json.dumps(state))
    sys.exit()
mode = open(f"{top}/mode").read()
if mode == "silent":
    sys.exit()
if mode.startswith("main moves"):
    subprocess.run(["sh", f"{top}/move"], check=True)
if mode == "main moves, refused":
    open(f"{top}/mode", "w").write("")
    sys.exit("Base branch was modified")
if words[words.index("--match-head-commit") + 1] != state["headRefOid"]:
    sys.exit("Head branch was modified")
mail = words[words.index("--author-email") + 1]
def git(*rest):
    subprocess.run(["git", "-C", f"{top}/github", *rest], check=True, stdout=2)
git("fetch", "-q", "origin")
git("checkout", "-q", "--detach", "origin/main")
os.environ["GIT_AUTHOR_EMAIL"] = mail
git("merge", "-q", "--no-ff", "-m", "Merge", state["headRefOid"])
git("push", "-q", "origin", "HEAD:refs/heads/main")
json.dump(state | {"state": "MERGED"}, open(f"{top}/pull.json", "w"))
if mode == "merged, then fails":
    sys.exit("connection lost")
"""
# `ruff check` is a place in the middle of the checks: there a test can let something happen.
UVX = """
import os, pathlib, subprocess, sys
during = pathlib.Path(os.environ["TOP"], "during")
if "format" not in sys.argv and during.exists():
    subprocess.run(["sh", during], check=True)
sys.exit(any("UGLY" in file.read_text() for file in pathlib.Path().glob("*.py")))
"""
TEST = "import unittest\nimport size\n\nclass T(unittest.TestCase):\n    def test_it(self):\n"


class Joined(Repository):
    def setUp(self):
        super().setUp()
        for name in ("door/door.py", "factory_settings.py"):
            self.put(name, (HERE.parent / name).read_bytes())
        self.put("size.py", "SIZE = 1\n")
        self.put("test_size.py", TEST + "        self.assertTrue(size.SIZE)\n")
        self.commit("Add the size")
        self.git(*INIT, "-q", "--bare", "-b", "main", str(self.top / "origin"), folder=self.top)
        self.git("remote", "add", "origin", str(self.top / "origin"))
        self.git("push", "-q", "origin", "main")
        for name in ("github", "other"):
            self.git(*CLONE, "-q", str(self.top / "origin"), str(self.top / name))
            for key, value in (("name", "Someone"), ("email", GOOD_MAIL)):
                self.git("config", f"user.{key}", value, folder=self.top / name)
        self.git("checkout", "-q", "-b", "work")
        self.programs()

    def programs(self):
        for name, text in (("gh", GH), ("uvx", UVX)):
            file = self.top / "bin" / name
            file.parent.mkdir(exist_ok=True)
            file.write_text(f"#!{sys.executable} -B\n{text}")
            file.chmod(0o755)
        (self.top / "mode").write_text("")
        # Each call puts one more commit on main.
        (self.top / "move").write_text(
            f"cd '{self.top}/other' && git pull -q && echo x >> more.txt && git add -A"
            " && git commit -q -m More && git push -q\n"
        )

    def head(self, name, text):
        """Commit a file to the branch of the pull request and return the commit."""
        self.put(name, text)
        self.commit("Change it")
        head = self.git("rev-parse", "HEAD")
        self.git("push", "-q", "origin", "work")
        self.pull(headRefOid=head)
        return head

    def pull(self, **change):
        row = {"state": "OPEN", "baseRefName": "main", "headRefOid": ""}
        (self.top / "pull.json").write_text(json.dumps(row | change))

    def on_main(self, name, text):
        """Somebody else brings a file to main."""
        other = self.top / "other"
        (other / name).write_text(text)
        self.git("add", "-A", folder=other)
        self.git("commit", "-q", "-m", "Other work", folder=other)
        self.git("push", "-q", folder=other)

    def main(self, what="refs/heads/main"):
        return self.git("rev-parse", what, folder=self.top / "origin")

    def merges(self):
        calls = self.top / "calls"
        rows = map(json.loads, calls.read_text().splitlines()) if calls.exists() else ()
        return [row for row in rows if row[1] == "merge"]

    def joined(self, *words, code=0, **env):
        path = f"{self.top / 'bin'}{os.pathsep}{ENV['PATH']}"
        said = self.top / "said"
        with said.open("wb") as out:
            done = subprocess.run(
                [sys.executable, "-B", str(HERE / "joined.py"), *words], cwd=self.root,
                env=ENV | {"PATH": path, "TOP": str(self.top), "FACTORY_SETTINGS": ""} | env,
                stdout=out, stderr=subprocess.STDOUT, timeout=PATIENCE, check=False,
            )  # fmt: skip
        self.assertEqual(done.returncode, code, said.read_text())
        self.assertEqual(self.git("status", "--porcelain"), "")
        return said.read_text()

    def merge(self, head, **how):
        return self.joined(head, "--merge", "7", "--author-email", GOOD_MAIL, **how)


class Checks(Joined):
    def test_ordered_merges_stop_on_the_first_refusal(self):
        one = self.head("one", "one")
        two = self.head("two", "two")
        self.pull(heads={"7": one, "8": two})
        out = self.joined(f"7:{one}", f"8:{one}", f"9:{two}", "--author-email", GOOD_MAIL, code=1)
        self.assertIn("the head of #8", out)
        self.assertIn("Merged: #7. Not merged: #8, #9", out)
        self.assertEqual([row[2] for row in self.merges()], ["7"])

    def test_each_merge_checks_the_new_main(self):
        one = self.head("one", "one")
        two = self.head("two", "two")
        self.pull(heads={"7": one, "8": two})
        out = self.joined(f"7:{one}", f"8:{two}", "--author-email", GOOD_MAIL)
        self.assertIn("Merged: #7, #8. Not merged: none", out)
        self.assertEqual([row[2] for row in self.merges()], ["7", "8"])
        first = self.main("main^1")
        self.assertIn(f"HEAD {two}\nmain {first}", out)

    def test_two_heads_that_are_green_alone_and_red_together(self):
        head = self.head("size.py", "SIZE = 2\n")
        self.on_main("test_one.py", TEST + "        self.assertEqual(size.SIZE, 1)\n")
        self.git("fetch", "-q", "origin")
        for alone in (head, "refs/remotes/origin/main"):
            self.assertIn("GREEN: tree", self.joined(alone, "--alone"))
        before = self.main()
        said = self.merge(head, code=1)
        self.assertIn(f"HEAD {head}\nmain {before}\ntree ", said)
        self.assertTrue(said.endswith("RED: test_one.py\n"), said)
        self.assertEqual((self.merges(), self.main()), ([], before))

    def test_all_red_checks_are_named_and_the_others_still_run(self):
        self.put("test_a.py", TEST + "        self.fail('first')\n")
        self.put("test_b.py", TEST.replace("import size", "import nothing_here"))
        self.put("test_c.py", "")
        self.put("notes.txt", BAD_MAIL)
        head = self.head("ugly.py", "UGLY = 1\n")
        said = self.joined(head, code=1)
        words = "private words, general forms, ruff check, ruff format"
        self.assertTrue(said.endswith(f"RED: {words}, test_a.py, test_b.py, test_c.py\n"), said)
        self.assertIn("green: test_size.py", said)
        self.assertIn("AssertionError: first", said)

    def test_with_a_conflict_the_head_alone_is_checked_and_stays_red(self):
        self.put("test_a.py", TEST + "        self.fail('first')\n")
        head = self.head("size.py", "SIZE = 2\n")
        self.on_main("size.py", "SIZE = 3\n")
        said = self.joined(head, code=1)
        self.assertTrue(said.startswith(f"conflict with main {self.main()}: size.py."), said)
        self.assertIn(f"main not joined\ntree {self.git('rev-parse', 'HEAD^{tree}')}\n", said)
        self.assertIn("green: test_size.py", said)
        self.assertTrue(said.endswith("RED: conflict with main, test_a.py\n"), said)
        self.git("rm", "-q", "test_a.py")
        self.assertIn("RED: conflict with main\n", self.merge(self.head("a.txt", "a"), code=1))
        self.assertEqual(self.merges(), [])

    def test_a_check_that_changes_the_checked_files(self):
        write = "        import pathlib, subprocess\n        pathlib.Path({!r}).write_text('SIZE = 1')\n"
        self.put(".gitignore", "made.py\n")
        cases = (
            (write.format("size.py"), "size.py"),
            (write.format("made.py"), "made.py"),
            (write.format("new.py"), "new.py"),
            (
                write.format("size.py") + "        subprocess.run(['git', 'add', 'size.py'])\n"
                "        subprocess.run(['git', 'checkout-index', '-f', 'size.py'])\n",
                "size.py in the index",
            ),
            (
                "        import subprocess\n        subprocess.run(['git', 'checkout', '-q', 'HEAD^'])\n",
                "HEAD",
            ),
        )
        for text, name in cases:
            with self.subTest(name):
                self.put("test_writes.py", TEST + text)
                said = self.merge(self.head("a.txt", name), code=1)
                self.assertIn("green: test_writes.py", said)
                self.assertRegex(
                    said, f"RED, the checked files changed: .*{name}.* while these ran: "
                )
                self.assertRegex(said, "while these ran: .*test_writes.py")
                self.assertRegex(said, f"\nRED: changed files: .*{name}")
        self.assertEqual(self.merges(), [])

    def test_a_test_file_that_does_not_come_to_its_end_or_runs_nothing(self):
        self.put("test_ends.py", TEST + "        import os\n        os._exit(0)\n")
        skipped = TEST.replace("    def", "    @unittest.skip('no')\n    def")
        self.put("test_skipped.py", skipped + "        pass\n")
        said = self.merge(self.head("a.txt", "a"), code=1)
        self.assertIn("RED, the tests did not come to their end: test_ends.py", said)
        self.assertIn("RED, no test ran: test_skipped.py", said)
        self.assertEqual(self.merges(), [])

    def test_the_door_asks_nobody_and_checks_the_name_of_the_branch(self):
        self.head("a.txt", "a")
        known = self.git("rev-parse", "origin/main")
        shutil.rmtree(self.top / "origin")
        self.assertIn(f"main {known}\n", self.joined("refs/heads/work", "--fetched"))
        name = f"refs/heads/kim{AT}example.org"
        self.git("branch", name.removeprefix("refs/heads/"))
        said = self.joined(name, "--fetched", code=1)
        self.assertIn("name refs/heads/***: e-mail address", said)

    def test_the_private_list_of_this_machine_is_used(self):
        head = self.head("a.txt", "zebra")
        self.joined(head)
        said = self.joined(head, code=1, FACTORY_SETTINGS=str(self.settings))
        self.assertIn("RED: private words, private list\n", said)

    def test_the_projects_of_the_caller_do_not_reach_a_test(self):
        text = TEST.replace("import size", "import os")
        self.put("test_own.py", text + "        self.assertNotIn('FACTORY_MACHINE', os.environ)\n")
        self.joined(self.head("a.txt", "a"), FACTORY_MACHINE="/machine.toml")

    def test_a_state_without_tests_is_refused(self):
        self.git("rm", "-q", "test_size.py")
        self.assertIn("no test file", self.joined(self.head("a.txt", "a"), "--alone", code=1))


class Merge(Joined):
    def test_the_checked_tree_is_merged(self):
        head = self.head("size.py", "SIZE = 2\n")
        self.on_main("b.txt", "b")
        said = self.merge(head)
        self.assertIn(f"MERGED: #7. main {self.main()} has exactly the checked tree", said)
        self.assertEqual(self.main("main^2"), head)
        call = ["pr", "merge", "7", "-R", str(self.top / "origin"), "--merge"]
        call += ["--match-head-commit", head, "--author-email", GOOD_MAIL]
        self.assertEqual(self.merges(), [call])

    def test_main_moves_once_during_the_checks(self):
        head = self.head("size.py", "SIZE = 2\n")
        (self.top / "during").write_text(f"mv '{self.top}/during' '{self.top}/done'\n")
        with (self.top / "during").open("a") as file:
            file.write((self.top / "move").read_text())
        before = self.main()
        said = self.merge(head)
        self.assertIn(f"main moved from {before} to {self.main('main^1')}\n", said)
        self.assertEqual((said.count("GREEN"), len(self.merges())), (2, 1))

    def test_main_moves_during_every_check(self):
        head = self.head("size.py", "SIZE = 2\n")
        shutil.copy(self.top / "move", self.top / "during")
        said = self.merge(head, code=1)
        self.assertIn("main moved during each of 3 checks. #7 is not merged", said)
        self.assertEqual((said.count("GREEN"), self.merges()), (3, []))

    def test_main_moves_and_github_refuses(self):
        (self.top / "mode").write_text("main moves, refused")
        said = self.merge(self.head("size.py", "SIZE = 2\n"))
        self.assertEqual((said.count("GREEN"), said.count("MERGED")), (2, 1))

    def test_main_moves_right_before_the_merge(self):
        (self.top / "mode").write_text("main moves, merged")
        said = self.merge(self.head("size.py", "SIZE = 2\n"), code=1)
        self.assertIn(f"UNCHECKED MAIN: #7 is merged, but main {self.main()} has the tree", said)

    def test_a_merge_without_an_answer_is_still_verified(self):
        (self.top / "mode").write_text("merged, then fails")
        said = self.merge(self.head("size.py", "SIZE = 2\n"))
        self.assertIn("connection lost\nMERGED: #7.", said)

    def test_a_merge_that_did_not_happen(self):
        (self.top / "mode").write_text("silent")
        self.assertIn("NOT MERGED", self.merge(self.head("size.py", "SIZE = 2\n"), code=1))

    def test_another_head_during_the_checks(self):
        head = self.head("size.py", "SIZE = 2\n")
        new = json.dumps({"state": "OPEN", "baseRefName": "main", "headRefOid": "0" * 40})
        (self.top / "during").write_text(f"echo '{new}' > '{self.top}/pull.json'\n")
        said = self.merge(head, code=1)
        self.assertIn(f"the head of #7 is {'0' * 40}, not {head}", said)
        self.assertEqual((said.count("GREEN"), self.merges()), (1, []))

    def test_a_wrong_pull_request_is_refused_before_the_checks(self):
        head = self.head("size.py", "SIZE = 2\n")
        for change in ({"state": "CLOSED"}, {"baseRefName": "next"}, {"headRefOid": "1" * 40}):
            self.pull(**({"headRefOid": head} | change))
            self.assertNotIn("green", self.merge(head, code=1))
        self.assertEqual(self.merges(), [])

    def test_an_address_that_the_door_refuses(self):
        for mail in (BAD_MAIL, "nobody"):
            said = self.joined("HEAD", "--merge", "7", "--author-email", mail, code=2)
            self.assertIn("no no-reply address", said)
        self.joined("HEAD", "--merge", "7", code=2)


class OneList(unittest.TestCase):
    def test_the_door_has_no_checks_of_its_own(self):
        text = (HERE.parent / ".github/workflows/door.yml").read_text()
        self.assertEqual(text.count("door/joined.py"), 2)
        for word in ("unittest", "ruff", "door/door.py"):
            self.assertNotIn(word, text.replace("Tests, ruff, private words", ""))


if __name__ == "__main__":
    unittest.main()
