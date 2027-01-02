"""One merge program for several projects: no call and no state leaves the project of its settings.

The program runs as a command, from a folder that is another repository. gh and t3 are stand-ins on
the PATH that note each call with its folder; git is the real one, behind a stand-in that notes it.
"""

import ast
import io
import json
import os
import runpy
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

import merge_faults
from git_for_tests import CLONE, INIT
from project import github
from world import PATIENCE, Session, is_free, waited_for

HERE = Path(__file__).resolve().parent
PROGRAMS = ("merge-when-green.py", "red_runs.py", "tidy.py", "rounds.py", "join-push.sh")
PROGRAMS += ("own_repository.py", "runners.py", "grants.py", "state_owner.py", "job_rows.py")
PROGRAMS += ("own_code.py",)
# The smallest settings, as the page of the loop shows them: one base, one check of GitHub.
SMALLEST = (HERE / "README.md").read_text().split("```toml\n")[1].split("```")[0]
FILLED = {"OWNER/NAME": "{name}", "/FULL/PATH": "{top}", "BRANCH": "trunk"}
FILLED["NAME OF THE CHECK"] = "Tests"
for word, value in FILLED.items():
    SMALLEST = SMALLEST.replace(word, value)
HOST = "@github.com"
NOTE = """#!{python} -IS
import json, os, sys, time
from pathlib import Path
name, words = Path(sys.argv[0]).name, sys.argv[1:]
with open({calls!r}, "a") as out:
    out.write(json.dumps([os.environ.get("FACTORY_SETTINGS"), os.getcwd(), name, *words]) + "\\n")
"""
# Record each Git argument verbatim without starting Python before every Git command.
GIT = r"""#!/bin/sh
printf '%s\0' "$FACTORY_SETTINGS" "$PWD" git "$@" > "{calls}-git-$$"
exec "{git}" "$@"
"""
# GitHub: `pulls.json` beside the bare repository holds its pull requests.
GH = """
import subprocess
place = words[words.index("-R") + 1] if "-R" in words else "/".join(words[1].split("/")[1:3])
folder = Path({hub!r}) / place
if not folder.is_dir():
    sys.exit(f"no repository {{place}}")
file = folder / "pulls.json"
pulls = json.loads(file.read_text())
# Only the merge program changes the table. An approval can read it at any point.
def save():
    new = file.with_suffix(".new")
    new.write_text(json.dumps(pulls))
    new.replace(file)
def git(*more):
    return subprocess.run([{git!r}, "-C", str(folder), "-c", "user.name=t", "-c", "user.email=t@l",
                           *more], check=True, capture_output=True, text=True).stdout.strip()
if words[:2] == ["pr", "view"]:
    print(json.dumps(pulls[words[2]]))
elif words[:2] == ["pr", "list"]:
    head = words[words.index("--head") + 1] if "--head" in words else None
    rows = [pull for pull in pulls.values() if head in (None, pull["headRefName"])]
    if "--base" in words:
        rows = [row for row in rows if row["baseRefName"] == words[words.index("--base") + 1]]
    print(json.dumps([row for row in rows if "all" in words or row["state"] == "OPEN"]))
elif words[:2] == ["pr", "create"]:
    base, head = (words[words.index(name) + 1] for name in ("--base", "--head"))
    number = str(900 + len(pulls))
    commit = git("rev-parse", f"refs/heads/{{head}}")
    git("update-ref", f"refs/pull/{{number}}/head", commit)
    first = next(iter(pulls.values()))
    url = f"https://github.com/{{place}}/pull/{{number}}"
    pulls[number] = first | dict(number=int(number), headRefName=head, headRefOid=commit, url=url)
    save()
    print(url)
elif words[:2] == ["pr", "merge"]:
    pull = pulls[words[2]]
    # What somebody else does on GitHub just before the merge.
    late = folder / "just-before.json"
    if late.exists():
        pull |= json.loads(late.read_text())
        late.unlink()
    flag = "--match-head-commit"
    wanted = words[words.index(flag) + 1:][:1] if flag in words else []
    if wanted and wanted != [pull["headRefOid"]]:
        save()
        sys.exit("Head branch was modified. Review and try the merge again.")
    base = f"refs/heads/{{pull['baseRefName']}}"
    tree = git("merge-tree", "--write-tree", base, pull["headRefOid"]).split()[0]
    new = git("commit-tree", tree, "-p", base, "-p", pull["headRefOid"], "-m",
              f"Merge pull request #{{words[2]}} from x")
    git("update-ref", base, new)
    for other in pulls.values():
        inside = subprocess.run([{git!r}, "-C", str(folder), "merge-base", "--is-ancestor",
                                 other["headRefOid"], base]).returncode == 0
        other["state"] = "MERGED" if inside else other["state"]
    save()
    # An answer that comes late: the merge is done, and the program does not know it yet.
    while (folder / "late").exists():
        (folder / "merged").touch()
        time.sleep(0.01)
else:
    sys.exit(f"unexpected call: {{words}}")
"""
T3 = """
print(json.dumps([dict(projectId=os.getcwd(), threadId="done", status="completed", settled=True)]))
"""


class Projects(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(prefix="merge-projects-")
        self.top = Path(self.enterContext(folder)).resolve()
        self.code, self.hub, self.bin = (self.top / name for name in ("factory", "hub", "bin"))
        (self.code / "loop").mkdir(parents=True)
        self.bin.mkdir()
        for name in ("factory_settings.py", "safe_write.py"):
            shutil.copy(HERE.parent / name, self.code)
        for name in PROGRAMS:
            shutil.copy(HERE / name, self.code / "loop")
        # Rounds follow each other at once.
        rounds = self.code / "loop/rounds.py"
        text = rounds.read_text().replace("time.sleep(min(1, seconds))", "time.sleep(0.002)")
        rounds.write_text(text)
        self.calls, git = self.top / "calls", shutil.which("git")
        for name, more in (("git", GIT), ("gh", GH), ("t3", T3)):
            text = more if name == "git" else NOTE + more
            values = {"python": sys.executable, "calls": str(self.calls), "git": git}
            (self.bin / name).write_text(text.format(hub=str(self.hub), **values))
            (self.bin / name).chmod(0o755)
        self.elsewhere = self.top / "elsewhere"
        self.git(self.top, *INIT, "-q", str(self.elsewhere))
        kept = {key: value for key, value in os.environ.items() if key != "FACTORY_SETTINGS"}
        self.environment = (
            kept
            | {
                "PATH": f"{self.bin}:{os.environ['PATH']}",
                "HOME": str(self.top),
                "GIT_CONFIG_GLOBAL": os.devnull,
                "GIT_CONFIG_SYSTEM": os.devnull,
                # No guess at a name: a machine without one must fail here as it does on GitHub.
                "GIT_CONFIG_COUNT": "1",
                "GIT_CONFIG_KEY_0": "user.useConfigOnly",
                "GIT_CONFIG_VALUE_0": "true",
                "GIT_DIR": str(self.elsewhere / ".git"),
                "GIT_WORK_TREE": str(self.elsewhere),
                "GH_REPO": "someone/else",
            }
            | github(self.top, self.hub)
        )

    def git(self, folder, *words):
        who = ("-c", "user.name=t", "-c", "user.email=t@l")
        command = [shutil.which("git"), "-C", str(folder), *who, *words]
        when = {"GIT_AUTHOR_DATE": "2026-01-01T00:00Z", "GIT_COMMITTER_DATE": "2026-01-01T00:00Z"}
        done = subprocess.run(
            command, capture_output=True, text=True, check=True, env=os.environ | when
        )
        return done.stdout.strip()

    def project(self, name, settings=SMALLEST, pulls=("5",), text=None):
        """Make a repository with pull requests, a checkout and settings. Return its folder.

        Two projects with the same text have the same commits, as a fork and its source have.
        """
        text = text or name
        top, bare = self.top / name.replace("/", "-"), self.hub / name
        work = top / "work"
        for folder in (top / "state", top / "lead", work / ".github"):
            folder.mkdir(parents=True)
        (top / "lead/grants.md").touch()
        self.git(self.top, *INIT, "-q", "--bare", "-b", "trunk", str(bare))
        self.git(top, *INIT, "-q", "-b", "trunk", str(work))
        (work / "start").write_text(text)
        self.git(work, "add", "-A")
        self.git(work, "commit", "-qm", "start")
        self.git(work, "push", "-q", str(bare), "trunk")
        rows = {}
        for number in pulls:
            self.git(work, "checkout", "-q", "-b", f"change-{number}", "trunk")
            (work / f"file-{number}").write_text(text)
            self.git(work, "add", "-A")
            self.git(work, "commit", "-qm", f"change {number}")
            commit = self.git(work, "rev-parse", "HEAD")
            refs = (f"HEAD:refs/heads/change-{number}", f"HEAD:refs/pull/{number}/head")
            self.git(work, "push", "-q", str(bare), *refs)
            rows[number] = {
                "number": int(number),
                "url": f"https://github.com/{name}/pull/{number}",
                "state": "OPEN",
                "baseRefName": "trunk",
                "headRefName": f"change-{number}",
                "headRefOid": commit,
                "isCrossRepository": False,
                "isDraft": False,
                "mergeable": "MERGEABLE",
                "mergeStateStatus": "CLEAN",
                "statusCheckRollup": [{"name": "Tests", "conclusion": "SUCCESS"}],
            }
        (bare / "pulls.json").write_text(json.dumps(rows))
        self.git(top, *CLONE, "-q", str(bare), str(top / "checkout"))
        self.origin(top, name)
        for key, value in {"user.name": "t", "user.email": "t@localhost"}.items():
            self.git(top / "checkout", "config", key, value)
        (top / "factory.toml").write_text(settings.format(name=name, top=top))
        return top

    def origin(self, top, name, *words):
        """Let `origin` of a checkout lead to a repository on GitHub."""
        address = f"ssh://github.com/{name}"
        self.git(top / "checkout", "remote", "set-url", *words, "origin", address)

    def start(self, top, *words, **more):
        """Start the program for a project, from a folder that is another repository."""
        program = self.code / "loop/merge-when-green.py"
        child = subprocess.Popen(
            [sys.executable, "-B", program, "--settings", top / "factory.toml", *words],
            cwd=self.elsewhere,
            env=self.environment | more,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        self.addCleanup(self.end, top, child)
        return child

    def end(self, top, child):
        """Ask a program for its end. After a kill its last git would still write in the folder."""
        journal = top / f"lead/rounds/{child.pid}.txt"
        if child.poll() is None and journal.exists():
            with journal.open("a") as out:
                out.write("\nstop\n")
        try:
            child.communicate(timeout=PATIENCE)
        finally:
            child.kill()

    def call(self, top, *words, **more):
        child = self.start(top, *words, **more)
        said = child.communicate(timeout=PATIENCE)
        return child.returncode, *said

    def pulls(self, name):
        return json.loads((self.hub / name / "pulls.json").read_text())

    def approve(self, top, name, *numbers):
        for number in numbers:
            commit = self.pulls(name)[number]["headRefOid"]
            result = self.call(top, "approve", number, commit, "--reviewer", "mcp:reader")
            self.assertEqual(result, (0, "", ""), result[2])

    def told(self, top):
        return (top / "goal.md").read_text() if (top / "goal.md").exists() else ""

    def approved(self, top):
        return json.loads((top / "state/approved.json").read_text())

    def until(self, check, *children):
        end = time.time() + PATIENCE
        while not check():
            for child in children:
                self.assertIsNone(child.poll(), "a program ended")
            if time.time() >= end:
                self.fail(f"after {PATIENCE} s it did not happen: {waited_for(check)}")
            time.sleep(0.05)

    def noted(self):
        rows = [json.loads(line) for line in self.calls.read_text().splitlines()]
        return rows + [p.read_text().split("\0")[:-1] for p in self.top.glob("calls-git-*")]

    def foreign(self):
        """Return the calls that do not name the repository or a folder of their own settings."""
        wrong = []
        for settings, folder, name, *words in self.noted():
            top = Path(settings).parent
            repository = top.name.replace("-", "/", 1)
            theirs = {path.name for path in self.hub.glob("*/*") if path != self.hub / repository}
            named = name != "gh" or words[-2:] == ["-R", repository]
            named = named or words[:1] == ["api"] and words[1].startswith(f"repos/{repository}/")
            other = any(there in word for there in theirs for word in words)
            if not Path(folder).is_relative_to(top) or not named or other:
                wrong.append([folder, name, *words])
        return wrong

    def test_the_smallest_settings_merge_what_was_approved_and_nothing_else(self):
        top = self.project("one/alpha", pulls=("5", "6", "7"))
        self.approve(top, "one/alpha", "5", "6")
        child = self.start(top, "run")
        self.until(lambda: self.told(top).count("MERGED") == 2, child)
        states = {number: row["state"] for number, row in self.pulls("one/alpha").items()}
        self.assertEqual(states, {"5": "MERGED", "6": "MERGED", "7": "OPEN", "903": "MERGED"})
        files = self.git(self.hub / "one/alpha", "ls-tree", "--name-only", "trunk").split()
        self.assertEqual(files, ["file-5", "file-6", "start"])
        self.assertEqual(
            self.told(top).count("Folder, branch on GitHub and thread are cleaned up"), 2
        )
        self.assertEqual(self.approved(top), {})
        self.assertEqual(self.foreign(), [])
        self.assertFalse([row for row in self.noted() if row[2:4] == ["gh", "run"]])

    def test_each_call_names_its_project_wherever_the_program_starts(self):
        top = self.project("one/alpha")
        self.approve(top, "one/alpha", "5")
        code, out, error = self.call(top, "dry")
        self.assertEqual((code, error), (0, ""))
        self.assertIn("WOULD test and merge into trunk: #5", out)
        self.assertTrue(any(row[2] == "git" for row in self.noted()))
        self.assertEqual(self.foreign(), [])

    def test_no_process_starts_without_a_folder(self):
        for name in ("merge-when-green.py", "red_runs.py", "tidy.py"):
            for node in ast.walk(ast.parse((HERE / name).read_text())):
                if isinstance(node, ast.Call) and ast.unparse(node.func).startswith("subprocess."):
                    folders = [word for word in node.keywords if word.arg == "cwd"]
                    self.assertTrue(folders, f"{name}:{node.lineno}: a call without a folder")

    def test_a_head_that_moves_at_the_merge_call_is_not_merged(self):
        top = self.project("one/alpha")
        self.approve(top, "one/alpha", "5")
        bare = self.hub / "one/alpha"
        old = self.pulls("one/alpha")["5"]["headRefOid"]
        words = ("commit-tree", "-p", old, "-m", "x", f"{old}^{{tree}}")
        newer = self.git(bare, *words)
        (bare / "just-before.json").write_text(json.dumps({"headRefOid": newer}))
        before = self.git(bare, "rev-parse", "trunk")
        child = self.start(top, "run")
        self.until(
            lambda: (
                "the head is now" in self.told(top)
                or self.git(bare, "rev-parse", "trunk") != before
            ),
            child,
        )
        self.assertEqual(self.git(bare, "rev-parse", "trunk"), before)
        # The program tells why an approval ends before it takes the approval out.
        self.until(lambda: not self.approved(top), child)
        self.assertIn("the head is now", self.told(top))
        self.assertEqual(self.pulls("one/alpha")["5"]["state"], "OPEN")
        self.assertEqual(self.approved(top), {})

    def test_a_base_that_changes_at_the_merge_call_stops_every_merge(self):
        top = self.project("one/alpha", pulls=("5", "6"))
        bare = self.hub / "one/alpha"
        self.git(bare, "branch", "stable", "trunk")
        self.approve(top, "one/alpha", "5")
        (bare / "just-before.json").write_text(json.dumps({"baseRefName": "stable"}))
        child = self.start(top, "run")
        self.until(lambda: "look for it in stable" in self.told(top), child)
        self.assertIn("is not in trunk. GitHub names stable as its base", self.told(top))
        self.approve(top, "one/alpha", "6")
        mark = top / "state/merge-round"
        for _ in range(3):
            mark.unlink()
            self.until(mark.exists, child)
        self.assertEqual(self.pulls("one/alpha")["6"]["state"], "OPEN")

    def test_the_local_check_runs_when_no_check_on_github_covers_a_head(self):
        for green in (False, True):
            with self.subTest(green=green):
                self.setUp()
                top = self.project("one/alpha")
                file, noted = top / "factory.toml", top / "checked"
                code = f"import subprocess; open({str(noted)!r}, 'w').write('x');"
                code += "head = subprocess.check_output(['git', 'rev-parse', 'HEAD'], text=True);"
                code += f"print('REQUIRED CHECKS GREEN ' + head if {green} else 'FAIL a')"
                check = f"[handover]\ncheck = {json.dumps(['python3', '-c', code])}\n"
                file.write_text(file.read_text().replace('["Tests"]', "[]") + check)
                self.approve(top, "one/alpha", "5")
                child = self.start(top, "run")
                self.until(lambda top=top: "PR 5" in self.told(top), child)
                self.assertTrue(noted.exists())
                state = self.pulls("one/alpha")["5"]["state"]
                self.assertEqual(state, "MERGED" if green else "OPEN")

    def test_approve_while_the_round_lists_pull_requests(self):
        name = "one/alpha"
        top = self.project(name)
        commit = self.pulls(name)["5"]["headRefOid"]
        gh = str(self.bin / "gh")
        original = Path.open
        results = []

        def during_open(path, *args, **kwargs):
            stream = original(path, *args, **kwargs)
            # A write opens the file empty. Run the real approval before the first byte.
            if path == self.hub / name / "pulls.json":
                results.append(self.call(top, "approve", "5", commit, "--reviewer", "mcp:reader"))
            return stream

        with (
            mock.patch.object(Path, "open", during_open),
            mock.patch.object(sys, "argv", [gh, "pr", "list", "-R", name]),
            mock.patch.object(sys, "stdout", io.StringIO()),
        ):
            runpy.run_path(gh)
        self.assertEqual(results, [(0, "", "")], "".join(error for _, _, error in results))

    def test_two_projects_run_side_by_side_and_stop_on_their_own(self):
        names = ("one/alpha", "two/beta")
        tops = [self.project(name) for name in names]
        children = [self.start(top, "run") for top in tops]
        marks = [top / "state/merge-round" for top in tops]

        def ready():
            for name in ("merge.lock", "merge-round"):
                shared = self.code / "loop" / name
                self.assertFalse(shared.exists(), f"project state in the shared code: {shared}")
            return all(mark.exists() for mark in marks)

        self.until(ready, *children)
        self.approve(tops[0], names[0], "5")
        self.assertFalse((self.code / "loop/approved.lock").exists(), "shared approval lock")
        self.until(lambda: "MERGED" in self.told(tops[0]), *children)
        self.assertEqual(self.pulls(names[1])["5"]["state"], "OPEN")
        self.assertEqual(self.told(tops[1]), "")
        for top, child in zip(tops, children, strict=True):
            self.assertEqual((top / "state/merge.lock").read_text(), str(child.pid))
            code, _, error = self.call(top, "run")
            self.assertEqual(code, 1)
            self.assertIn(f"runs already as process {child.pid}.", error)
        with (tops[0] / f"lead/rounds/{children[0].pid}.txt").open("a") as out:
            out.write("stop\n")
        self.assertEqual(children[0].wait(timeout=PATIENCE), 0)
        marks[1].unlink()
        self.until(marks[1].exists, children[1])
        self.assertEqual(self.foreign(), [])

    def test_it_ends_with_its_session_after_the_round_it_is_in(self):
        top, bare = self.project("one/alpha"), self.hub / "one/alpha"
        self.approve(top, "one/alpha", "5")
        (bare / "late").touch()
        program = self.code / "loop/merge-when-green.py"
        words = [sys.executable, "-B", program, "--settings", top / "factory.toml", "run"]
        session = Session(self, *words, cwd=self.elsewhere, env=self.environment)
        self.until((bare / "merged").exists)
        session.kill()
        time.sleep(0.5)
        self.assertTrue(session.lives(), "it ended between a merge and its note")
        self.assertNotIn("MERGED", self.told(top))
        (top / "state/merge-round").unlink(missing_ok=True)
        (bare / "late").unlink()
        self.until(lambda: not session.lives())
        self.assertTrue(is_free(top / "state/merge.lock"))
        self.assertTrue((top / "state/merge-round").exists(), "it did not finish its round")
        told = self.told(top)
        self.assertEqual(told.count("MERGED"), 1, told)
        self.assertEqual(told.count("the session that started it is gone"), 1, told)

    def test_an_approval_in_the_wrong_project_changes_nothing(self):
        one, two = self.project("one/alpha"), self.project("two/beta")
        commit = self.pulls("one/alpha")["5"]["headRefOid"]
        code, _, error = self.call(two, "approve", "5", commit, "--reviewer", "mcp:reader")
        self.assertEqual(code, 1)
        self.assertIn("git cat-file", error)
        for top in (one, two):
            self.assertFalse((top / "state/approved.json").exists())

    def test_go_on_leaves_another_projects_halt_alone(self):
        one, two = self.project("one/app"), self.project("two/app")
        for name, top in (("one/app", one), ("two/app", two)):
            mark = {"repository": name, "checkout": str(top / "checkout")}
            (top / "state/owner.json").write_text(json.dumps(mark))
            (top / "state/merge-halt.txt").write_text(name)
        settings = one / "factory.toml"
        settings.write_text(settings.read_text().replace(f"{one}/state", f"{two}/state"))
        code, _, error = self.call(one, "go-on")
        self.assertEqual(code, 1)
        self.assertIn("holds the state of two/app", error)
        self.assertEqual((one / "state/merge-halt.txt").read_text(), "one/app")
        self.assertEqual((two / "state/merge-halt.txt").read_text(), "two/app")

    def test_no_approval_goes_into_the_state_of_another_project(self):
        top = self.project("one/alpha")
        mark = {"repository": "two/beta", "checkout": str(self.top)}
        (top / "state/owner.json").write_text(json.dumps(mark))
        code, _, error = self.call(
            top,
            "approve",
            "5",
            self.pulls("one/alpha")["5"]["headRefOid"],
            "--reviewer",
            "mcp:reader",
        )
        self.assertEqual(code, 1)
        self.assertIn("holds the state of two/beta", error)
        self.assertFalse((top / "state/approved.json").exists())

    def swapped(self, mine, other):
        """Put a worktree of another project where a project had its own. Return its folder."""
        place = mine / "trees/change-5"
        for top in (mine, other):
            command = ("worktree", "add", "-q", "-B", "change-5", str(place), "origin/change-5")
            self.git(top / "checkout", *command)
            if top == mine:
                shutil.rmtree(place)
        return place

    def fork(self):
        """Two projects with the same commits, each with its own name and origin."""
        names = ("one/alpha", "two/beta")
        tops = [self.project(name, text="the same") for name in names]
        heads = {self.pulls(name)["5"]["headRefOid"] for name in names}
        self.assertEqual(len(heads), 1)
        return names, tops

    def joins_nothing(self, name, mine, other_name, other):
        """Let a pull request of `mine` need a join while its folder is of the other project."""
        (self.code / "loop/handover.py").write_text(
            "import pathlib, subprocess, sys\n"
            "place = sys.argv[-1]\n"
            "pathlib.Path(__file__).with_name('joins').open('a').write(place)\n"
            "for words in (['commit', '--allow-empty', '-qm', 'x'], ['push', '-q', 'origin',"
            " 'HEAD']):\n"
            "    subprocess.run(['git', '-C', place, *words], check=True)\n"
        )
        place, work = self.swapped(mine, other), mine / "work"
        self.git(work, "checkout", "-q", "trunk")
        (work / "file-5").write_text("in conflict")
        self.git(work, "add", "-A")
        self.git(work, "commit", "-qm", "moved")
        self.git(work, "push", "-q", str(self.hub / name), "trunk")
        pulls = self.pulls(name)
        pulls["5"]["mergeable"] = "CONFLICTING"
        (self.hub / name / "pulls.json").write_text(json.dumps(pulls))
        before = self.git(self.hub / other_name, "for-each-ref")
        self.approve(mine, name, "5")
        child = self.start(mine, "run")
        # The program tells why an approval ends before it takes the approval out.
        self.until(lambda: "PR 5" in self.told(mine) and not self.approved(mine), child)
        self.assertEqual(self.git(self.hub / other_name, "for-each-ref"), before)
        self.assertFalse((self.code / "loop/joins").exists())
        self.assertIn(
            f"trunk is newer, and {place} is no worktree of {mine / 'checkout'}", self.told(mine)
        )
        self.assertEqual(self.git(place, "rev-parse", "HEAD"), pulls["5"]["headRefOid"])
        self.assertEqual(self.approved(mine), {})

    def test_a_worktree_of_another_project_is_never_joined_or_pushed(self):
        for turn in (0, 1):
            with self.subTest(turn=turn):
                self.setUp() if turn else None
                names, tops = self.fork()
                self.joins_nothing(names[turn], tops[turn], names[1 - turn], tops[1 - turn])

    def test_a_worktree_of_another_project_is_never_removed(self):
        for turn in (0, 1):
            with self.subTest(turn=turn):
                self.setUp() if turn else None
                names, tops = self.fork()
                mine, other = tops[turn], tops[1 - turn]
                place = self.swapped(mine, other)
                self.approve(mine, names[turn], "5")
                child = self.start(mine, "run")
                self.until(lambda top=mine: "MERGED" in self.told(top), child)
                self.end(mine, child)
                self.assertIn(
                    f"NOT CLEANED UP: {place} stays, it is no worktree of {mine / 'checkout'}",
                    self.told(mine),
                )
                self.assertTrue((place / "file-5").exists())
                self.assertIn(str(place), self.git(other / "checkout", "worktree", "list"))
                for name in names:
                    self.git(self.hub / name, "rev-parse", "refs/heads/change-5")

    def test_a_checkout_of_another_repository_is_refused(self):
        one = self.project("one/alpha")
        self.project("two/beta")
        file = one / "factory.toml"
        text = file.read_text()
        commit = self.pulls("one/alpha")["5"]["headRefOid"]
        for bad in (
            text.replace('"one/alpha"', '"two/beta"'),
            text.replace("one-alpha/checkout", "two-beta/checkout"),
            text.replace('"one/alpha"', '"one/alph"'),
            text.replace("one-alpha/checkout", "nowhere"),
        ):
            self.assertNotEqual(bad, text)
            file.write_text(bad)
            for words in (("run",), ("dry",), ("approve", "5", commit, "--reviewer", "mcp:reader")):
                with self.subTest(settings=bad, words=words):
                    code, out, error = self.call(one, *words)
                    self.assertEqual((code, out), (1, ""))
                    self.assertRegex(error, r"^REFUSED: .*factory\.toml are refused: ")
        file.write_text(text)
        checkout = one / "checkout"
        self.origin(one, "two/beta", "--push")
        # A missed refusal would make run wait forever. Check the same gate on a single call first.
        self.assertIn("not one/alpha", self.call(one, "dry")[2])
        self.assertIn("not one/alpha", self.call(one, "run")[2])
        self.git(checkout, "remote", "remove", "origin")
        self.assertIn("is unknown (error: No such remote", self.call(one, "run")[2])

    def test_the_forms_of_an_origin(self):
        top = self.project("one/alpha")
        for url, good in (
            ("https://github.com/one/alpha.git", True),
            ("https://github.com/One/Alpha/", True),
            (f"git{HOST}:one/alpha.git", True),
            (f"ssh://git{HOST}/one/alpha", True),
            ("git@localhost:one/alpha.git", False),
            ("ssh://localhost/one/alpha", False),
            (str(self.hub / "one/alpha"), False),
            ("https://github.com/one/alpha-old.git", False),
            ("https://github.com/someone/alpha.git", False),
            ("https://github.com/xone/alpha.git", False),
        ):
            with self.subTest(url=url):
                self.git(top / "checkout", "remote", "set-url", "origin", url)
                code, _, error = self.call(top, "go-on")
                self.assertEqual((code, "REFUSED" in error), (0, False) if good else (1, True))

    def test_settings_that_leave_the_project_open_are_refused(self):
        top = self.project("one/alpha")
        file = top / "factory.toml"
        text = file.read_text()
        machines = '[machines]\nworkflow = "x"\ntitle = "x"\n'
        groups = r"long-checks (\S+) ([0-9a-f]{40})"
        long = machines.replace('title = "x"', f"title = '{groups}'")
        need = '[[machines.needs]]\nbase = "{}"\nsuites = {}\nchanged = "{}"\n'
        release = text.replace("[train]\n", '[train]\nrelease = "stable"\n')
        work = need.format("trunk", '["a"]', "x")
        for bad, why in (
            (text.replace('"one/alpha"', '""'), "OWNER/NAME"),
            (text.replace('"one/alpha"', '"alpha"'), "OWNER/NAME"),
            (text.replace(f'"{top}/checkout"', '""'), "checkout must be a full path"),
            (text.replace(f'"{top}/state"', '"state"'), "paths.folder must be a full path"),
            (text.replace('["Tests"]', "[]"), "nothing would test a merge"),
            (
                text.replace('["Tests"]', "[]") + "[handover]\ncheck = []\n",
                "nothing would test a merge",
            ),
            (text.replace('work = "trunk"\n', ""), "missing key: train.work"),
            (text.replace("[train]\n", '[train]\nrelase = "x"\n'), "unknown key: train.relase"),
            (text.replace("[train]\n", '[train]\nrelease = "trunk"\n'), "two branches"),
            (text.replace("check_files = ", "check_file = "), "missing key: train.check_files"),
            (text + machines, "missing key: machines.needs"),
            (text + machines + need.format("trunk", '["a", "b"]', "x"), "exactly one suite"),
            (text + machines + need.format("stable", '["a"]', "x"), "must name trunk once"),
            (release + machines + work, "must name trunk and stable once"),
            (release + machines + work + need.format("stable", '["b"]', "y"), "every path"),
            (release + machines + work + need.format("stable", "[]", ".*"), "every path"),
            (text + machines + work, "a group for the suite and one for the commit"),
            (text + long + work, f"Write: title = '{groups}(?: \\S+)?'"),
        ):
            with self.subTest(why=why):
                self.assertNotEqual(bad, text)
                file.write_text(bad)
                code, out, error = self.call(top, "--paths")
                self.assertEqual((code, out), (1, ""))
                self.assertIn(why, error)
        for good in (rf"{groups}(?: \S+)?", rf"^{groups} \S+", rf"{groups}.*"):
            with self.subTest(good=good):
                file.write_text(text + long.replace(groups, good) + work)
                self.assertEqual(self.call(top, "--paths")[0], 0)

    def test_no_settings_no_program(self):
        for name in ("merge-when-green.py", "red_runs.py", "tidy.py"):
            command = [sys.executable, "-B", self.code / "loop" / name, "--paths"]
            done = subprocess.run(
                command, env=self.environment, capture_output=True, text=True, check=False
            )
            self.assertEqual((done.returncode, done.stdout), (1, ""))
            self.assertIn("REFUSED: no settings file", done.stderr)

    def test_paths_are_those_of_the_settings_and_nothing_happens(self):
        top = self.project("one/alpha")
        before = sorted(path for path in top.rglob("*") if ".git/" not in str(path))
        code, out, error = self.call(top, "--paths")
        state = (
            "approved.json",
            "approved.json.new",
            "approved.lock",
            "merge-halt.txt",
            "merge-halt.txt.new",
        )
        state += ("merge-round", "t3-project-id")
        state += (
            "merge.lock",
            "train.json",
            "train.json.new",
            "hosted-seen.json",
            "hosted-seen.json.new",
        )
        wanted = [f"read {top}/{name}" for name in ("factory.toml", "state/approved.json")]
        wanted += [
            f"read {top}/state/{name}"
            for name in ("hosted-queue.json", "train.json", "t3-project-id", "dispatched.json")
        ]
        machine = f"{self.top}/.config/shoestring"
        wanted += [f"read {machine}/machine.toml", f"write {machine}/github.lock"]
        wanted += [
            f"write {top}/{name}" for name in ("checkout", "goal.md", "goal.md.new", "lead/rounds")
        ]
        wanted += [f"write {top}/state/{name}" for name in state] + [f"write {top}/trees"]
        self.assertEqual((code, out.splitlines(), error), (0, sorted(wanted), ""))
        after = sorted(path for path in top.rglob("*") if ".git/" not in str(path))
        self.assertEqual((after, self.calls.exists()), (before, False))
        self.assertFalse(list(self.top.glob("calls-git-*")))

    def test_the_join_names_the_settings_and_the_folder(self):
        top = self.project("one/alpha")
        noted = top / "noted"
        handover = self.code / "loop/handover.py"
        handover.write_text(
            f"import os, sys\nopen({str(noted)!r}, 'w').write(repr(sys.argv[1:]))\n"
        )
        for name in ("join-push.sh",):
            settings = str(top / "factory.toml")
            command = ["bash", self.code / "loop" / name, "--settings", settings, "FOLDER"]
            subprocess.run(command, cwd=self.elsewhere, check=True)
            self.assertEqual(noted.read_text(), repr(["--join", "--settings", settings, "FOLDER"]))


class Faults(unittest.TestCase):
    def test_each_fault_can_still_be_planted_and_has_its_test(self):
        for name, file, good, bad, part in merge_faults.FAULTS:
            with self.subTest(fault=name):
                source = (HERE / file).read_text()
                self.assertEqual(source.count(good), 1)
                if file.endswith(".py"):
                    compile(source.replace(good, bad), file, "exec")
                self.assertNotEqual(good, bad)
                module, group, test = merge_faults.test_of(part).split(".")
                tree = ast.parse((HERE / f"{module}.py").read_text())
                tests = next(node for node in tree.body if getattr(node, "name", "") == group)
                self.assertIn(test, [getattr(node, "name", "") for node in tests.body])


if __name__ == "__main__":
    unittest.main()
