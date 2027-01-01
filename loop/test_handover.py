"""A hand-over does every step or refuses with the reason, and never holds another project."""

import fcntl
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

from git_for_tests import CLONE, INIT
from job_rows import HAND_OVER
from own_repository import leads_to
from project import HERE, LOCKF, Project, github, load
from world import PATIENCE

JOIN = """import subprocess, sys
from pathlib import Path
if subprocess.run(["git", "merge", "--no-edit", sys.argv[1]], capture_output=True).returncode:
    subprocess.run(["git", "merge", "--abort"]); sys.exit("NOT JOINED. these files conflict: a.txt")
print("joined")
if Path("stale").exists(): print("STALE RECORD docs/statements.txt: before you push, run it")
"""
STATEMENTS = """from pathlib import Path
Path("docs/statements.txt").write_text("new")
if Path("stale").read_text() == "statement": Path("b.txt").write_text("a changed statement")
"""
CHECKS = """import subprocess, sys
from pathlib import Path
asked = ["git", "rev-parse", "HEAD"]
head = subprocess.run(asked, capture_output=True, text=True).stdout.strip()
state = Path("state").read_text() if Path("state").exists() else "green"
Path("../base-seen").write_text(sys.argv[-1])
print("PASS a")
if state == "somebody pushes":
    new = "$(git commit-tree -m Theirs HEAD~1^{tree} -p origin/next)"
    push = f"git push -q ../origin.git {new}:refs/heads/mine"
    subprocess.run(push, shell=True, check=True)
    state = "green"
if state == "origin moves":
    push = "git config --worktree remote.origin.pushurl ssh://github.com/own/two"
    subprocess.run(push, shell=True, check=True)
    state = "green"
if state != "green": print("FAIL tests/test_a.py broken")
head = {"other head": "0" * 40}.get(state, head)
good = state in ("green", "other head", "green but exit")
print(f"REQUIRED CHECKS GREEN {head}" if good else "REQUIRED CHECKS NOT GREEN")
sys.exit(state in ("red", "green but exit"))
"""
# T3 answers for the project of the folder in which it is called.
T3 = """#!{python} -IS
import json, os, sys
if os.path.exists("../deaf") or not os.path.exists(".git"): sys.exit("no project here")
rows = json.load(open("../threads.json"))
if sys.argv[2] == "show":
    rows = {{"thread": next(row for row in rows if row["threadId"] == sys.argv[3])}}
print(json.dumps(rows))
"""
GH = """#!{python} -IS
import json, os, subprocess, sys
place, words = os.environ["PLACE"], sys.argv[2:]
repository = words[words.index("-R") + 1]
open(place + "/repositories", "a").write(words[0] + " " + repository + "\\n")
def keep(**row): json.dump(row, open(place + "/pull.json", "w"))
if words[0] == "list":
    rows = json.load(open(place + "/pulls.json"))
    for row in rows: keep(headRefName=words[words.index("--head") + 1], **row)
    print(json.dumps(rows)); sys.exit()
if words[0] == "view":
    row = json.load(open(place + "/pull.json"))
    asked = ["git", "ls-remote", "origin", "refs/heads/" + row["headRefName"]]
    row["headRefOid"] = subprocess.run(asked, capture_output=True, text=True).stdout[:40]
    row["url"] = "https://github.com/" + repository + "/pull/" + words[1]
    row["number"] = int(words[1])
    if os.path.exists(place + "/wrong.json"): row |= json.load(open(place + "/wrong.json"))
    print(json.dumps(row)); sys.exit()
open(place + "/gh.txt", "a").write(json.dumps([words, sys.stdin.read()]) + "\\n")
if words[0] == "create":
    keep(baseRefName=words[2], headRefName=words[4])
    said = place + "/create-says"
    url = "https://github.com/" + repository + "/pull/77"
    print(open(said).read() if os.path.exists(said) else url)
"""
CONFIG = """[user]
name = A
email = noreply@example.invalid
[init]
defaultBranch = next
templateDir =
"""
HOST = "@github.com"
OWN = "ssh://github.com/own/project.git"
TEXT = "Add a thing\n\nThe thing is there in version 2.2.\n"
HEAD = "[0-9a-f]{40}"
ZSH = "/bin/zsh -c source /x/shell-snapshots/snapshot-zsh-a.sh && eval '%s' < /dev/null && pwd"


def each(work, rows):
    """Run one check for each row, four at a time, and raise the first failure."""
    with ThreadPoolExecutor(4) as pool:
        list(pool.map(lambda row: work(*row), rows))


class Case:
    """One project with a repository, a worker folder and stand-ins for T3 and GitHub."""

    def __init__(self, top, model=None, **more):
        if model:
            shutil.copytree(model, top, symlinks=True)
            entry = Path(top).resolve() / "checkout/.git/worktrees/work"
            (entry / "gitdir").write_text(f"{Path(top).resolve()}/work/.git\n")
            (Path(top) / "work/.git").write_text(f"gitdir: {entry}\n")
            config = Path(top) / "checkout/.git/config"
            wanted = more.get("repository", "own/project")
            config.write_text(config.read_text().replace("own/project", wanted))
        self.project = Project(top, **more)
        self.top, self.state, self.goal = (
            getattr(self.project, name) for name in ("top", "state", "goal")
        )
        self.work, self.report = self.top / "work", self.state / "7-report.md"
        self.report.write_text("done\n")
        self.goal.write_text("- old\n")
        self.threads([])
        (self.top / "pulls.json").write_text("[]")
        stubs = {"t3": T3, "gh": GH} | ({} if shutil.which("lockf") else {"lockf": LOCKF})
        for name, text in stubs.items():
            (self.top / "bin" / name).write_text(text.format(python=sys.executable))
            (self.top / "bin" / name).chmod(0o755)
        (self.top / ".gitconfig").write_text(CONFIG)
        hub = self.top / "hub"
        for name in {"own/project", "own/one", "own/two", more.get("repository", "own/one")}:
            (hub / name).parent.mkdir(parents=True, exist_ok=True)
            (hub / name).unlink(missing_ok=True)
            (hub / name).symlink_to(self.top / "origin.git")
        self.environment = self.project.environment(
            github(self.top, hub)
            | {
                "PLACE": str(self.top),
                "T3CODE_THREAD_ID": "me",
                "GIT_CONFIG_GLOBAL": str(self.top / ".gitconfig"),
                "GIT_CONFIG_NOSYSTEM": "1",
            }
        )

    def git(self, *words, folder=None):
        done = subprocess.run(
            ["git", *words], cwd=folder or self.work, env=self.environment,
            capture_output=True, text=True, check=True,
        )  # fmt: skip
        return done.stdout.strip()

    def threads(self, rows):
        (self.top / "threads.json").write_text(json.dumps(rows))

    def commit(self, name="a.txt", text="mine\n", message="Add a thing", folder=None):
        folder = folder or self.work
        (folder / name).write_text(text)
        self.git("add", "-A", folder=folder)
        self.git("commit", "-qm", message, folder=folder)

    def on_next(self, name, text):
        other = self.top / "other"
        self.git(*CLONE, "-q", "origin.git", "other", "-b", "next", folder=self.top)
        self.commit(name, text, "Theirs", other)
        self.git("push", "-q", folder=other)

    def there(self, branch="mine"):
        asked = "for-each-ref", "--format=%(objectname)", f"refs/heads/{branch}"
        return self.git(*asked, folder=self.top / "origin.git")

    def head(self):
        return self.git("rev-parse", "HEAD")

    def gh(self):
        path = self.top / "gh.txt"
        rows = path.read_text().splitlines() if path.exists() else []
        return [json.loads(line) for line in rows]

    def command(self, *arguments):
        named = "--settings", str(self.project.settings)
        return [sys.executable, "-B", str(HERE / "handover.py"), *named, *arguments]

    def run(self, *arguments, folder=None):
        self.done = subprocess.run(
            self.command(*arguments), cwd=folder or self.work, env=self.environment,
            capture_output=True, text=True, check=False,
        )  # fmt: skip
        self.last = (self.done.stdout.strip().splitlines() or [""])[-1]
        return self.last

    def words(self, *more, text=TEXT):
        (self.top / "text.md").write_text(text)
        usual = "--pr", str(self.top / "text.md"), "--base", "next"
        return ["7", "--report", str(self.report), *(more or usual)]

    def hand(self, *more, text=TEXT):
        return self.run(*self.words(*more, text=text))


class Handover(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        held = tempfile.TemporaryDirectory(prefix="hand-")
        cls.addClassCleanup(held.cleanup)
        cls.top = Path(held.name).resolve()
        cls.model = cls.top / "model"
        case = Case(cls.model)
        case.git(*INIT, "-q", "--bare", "origin.git", folder=case.top)
        checkout = case.top / "checkout"
        case.git("symbolic-ref", "HEAD", "refs/heads/next", folder=checkout)
        case.git("remote", "add", "origin", OWN, folder=checkout)
        scripts = {"join.py": JOIN, "checks.py": CHECKS, "statements.py": STATEMENTS}
        for folder in ("scripts", "docs"):
            (checkout / folder).mkdir()
        for name, text in scripts.items():
            (checkout / "scripts" / name).write_text(text)
        (checkout / "docs/statements.txt").write_text("old")
        case.commit(message="Start", text="start\n", folder=checkout)
        case.git("push", "-q", "origin", "next", folder=checkout)
        case.git("switch", "-q", "--detach", folder=checkout)
        case.git("worktree", "add", "-q", "-b", "mine", str(case.work), folder=checkout)
        case.commit("b.txt")

    def case(self, **more):
        return Case(Path(tempfile.mkdtemp(dir=self.top)) / "x", self.model, **more)

    def refused(self, case, words, rule):
        self.assertRegex(case.last, rf"^REFUSED: .*{words}.* Next: .+\.$", case.done)
        self.assertEqual((case.done.returncode, case.gh()), (1, []))
        self.assertEqual(case.goal.read_text(), "- old\n")
        row = (case.top / "refusals.log").read_text().split("\t")
        self.assertRegex(row[0], r"^\d{4}-\d\d-\d\d \d\d:\d\d:\d\d UTC$")
        self.assertEqual(row[1:4], ["refused", "handover", rule])
        self.assertEqual(len(row), 5)


class Steps(Handover):
    def test_a_commit_after_the_check_stops_the_hand_over_and_the_join(self):
        for mode in ("worker", "local", "join"):
            with self.subTest(mode):
                case = self.case()
                if mode == "join":
                    case.git("push", "-q", "origin", "mine")
                before = case.there()
                program = load("handover.py", case.project.settings)
                check = program.check

                def move(*args, check=check, case=case):
                    green = check(*args)
                    case.commit("state", "red")
                    return green

                with (
                    patch.dict("os.environ", case.environment),
                    patch.object(program, "check", move),
                    self.assertRaisesRegex(program.Refused, "HEAD moved"),
                ):
                    if mode == "join":
                        program.join_push(case.work)
                    else:
                        words = case.words("--local") if mode == "local" else case.words()
                        program.hand_over(program.read_call(words), case.work)
                self.assertEqual(
                    (case.there(), case.gh(), case.goal.read_text()), (before, [], "- old\n")
                )

    def test_git_push_receives_the_checked_commit_even_if_head_moves(self):
        case = self.case()
        checked = case.head()
        program = load("handover.py", case.project.settings)
        run = program.run

        def move(folder, *command, **more):
            if command[:2] == ("git", "push"):
                case.commit("state", "red")
            return run(folder, *command, **more)

        with patch.dict("os.environ", case.environment), patch.object(program, "run", move):
            program.hand_over(program.read_call(case.words()), case.work)
        self.assertNotEqual(case.head(), checked)
        self.assertEqual(case.there(), checked)
        self.assertIn(f"head {checked}, required checks green", case.goal.read_text())

    def test_the_green_line_must_name_the_joined_commit(self):
        case = self.case()
        script = "scripts/checks.py"
        case.commit(script, CHECKS.replace("GREEN {head}", "GREEN {head}0"))
        case.hand()
        self.refused(case, "required checks are not green", "required checks")
        self.assertEqual(case.there(), "")

    def test_a_ready_branch_is_handed_over(self):
        case = self.case()
        case.on_next("c.txt", "c\n")
        self.assertRegex(case.hand(), rf"^HANDED OVER 7, head {HEAD}, #77$")
        self.assertEqual((case.done.returncode, case.there()), (0, case.head()))
        self.assertTrue((case.work / "c.txt").exists())
        [[words, body]] = case.gh()
        wanted = ["create", "--base", "next", "--head", "mine", "--title", "Add a thing"]
        self.assertEqual(words[:7], wanted)
        self.assertEqual(words[-2:], ["-R", "own/project"])
        self.assertEqual(body, "The thing is there in version 2.2.\n")
        line = f"- NEEDS LEAD 7: PR #77 into next, head {case.head()}, required checks green. "
        self.assertEqual(case.goal.read_text(), f"- old\n{line}Report: 7-report.md\n")
        self.assertTrue(HAND_OVER.match(line.removeprefix("- NEEDS LEAD 7")))
        self.assertIn(f"GREEN {case.head()}", (case.state / "7-checks.txt").read_text())

    def test_the_state_of_another_project_gets_no_hand_over(self):
        case = self.case()
        mark = {"repository": "own/other", "checkout": str(case.top)}
        (case.state / "owner.json").write_text(json.dumps(mark))
        case.hand()
        self.refused(case, "holds the state of own/other", "other state")

    def test_every_call_of_gh_names_the_repository_of_the_settings(self):
        def one(repository, pulls, second):
            case = self.case(repository=repository)
            (case.top / "pulls.json").write_text(pulls)
            self.assertIn("HANDED OVER", case.hand(), case.done)
            rows = (case.top / "repositories").read_text().splitlines()
            self.assertEqual(rows, [f"{word} {repository}" for word in ("list", second, "view")])

        there = '[{"number": 5, "baseRefName": "next"}]'
        each(one, [("own/one", "[]", "create"), ("other/two", there, "edit")])

    def test_only_the_pull_request_of_this_push_is_a_success(self):
        def one(says, wrong, words):
            case = self.case()
            if says is not None:
                (case.top / "create-says").write_text(says)
            (case.top / "wrong.json").write_text(json.dumps(wrong))
            case.hand()
            self.assertRegex(case.last, rf"^REFUSED: .*{words}.* Next: .+\.$", case.done)
            self.assertEqual((case.done.returncode, case.goal.read_text()), (1, "- old\n"))

        rows = [(says, {}, "named no pull request") for says in ("", "done\n", "x/pull/0\n")]
        url = "https://github.com/other/project/pull/77"
        rows += [
            (None, {"url": url}, "its url is .*other/project"),
            (None, {"baseRefName": "main"}, "its baseRefName is main, not next"),
            (None, {"headRefName": "theirs"}, "its headRefName is theirs, not mine"),
            (None, {"headRefOid": "0" * 40}, "its headRefOid is 0{40}, not"),
        ]
        each(one, rows)

    def test_an_open_pull_request_is_updated(self):
        def one(branch, *more):
            case = self.case()
            (case.top / "pulls.json").write_text('[{"number": 5, "baseRefName": "next"}]')
            self.assertTrue(case.hand(*more).endswith("#5"), case.done)
            self.assertEqual(case.there(branch), case.head())
            self.assertEqual(len(case.gh()), "--pr" in more)
            if case.gh():
                self.assertEqual(case.gh()[0][0][:4], ["edit", "5", "--title", "Add a thing"])

        each(one, [("mine", "--pr", "../text.md"), ("theirs", "--branch", "theirs")])

    def test_local_pushes_nothing(self):
        case = self.case()
        self.assertRegex(case.hand("--local"), rf"^HANDED OVER 7, head {HEAD}, not pushed$")
        self.assertEqual((case.there(), case.gh()), ("", []))
        wanted = f"head {case.head()} on mine, not pushed, required checks green"
        self.assertIn(wanted, case.goal.read_text())

    def test_the_base_goes_into_the_join_the_checks_and_the_pull_request(self):
        case = self.case()
        case.git("branch", "main", "next", folder=case.top / "origin.git")
        text = str(case.top / "text.md")
        self.assertIn("HANDED OVER", case.hand("--pr", text, "--base", "main"))
        self.assertEqual((case.top / "base-seen").read_text(), "origin/main")
        self.assertEqual(case.gh()[0][0][1:3], ["--base", "main"])

    def test_a_project_without_a_release_branch_and_statements_uses_its_own_base(self):
        case = self.case(work="trunk")
        text = case.project.settings.read_text().split("[handover.statements]")[0]
        text = text.replace('release = "main"\n', "").replace("refusals = ", "another = ")
        case.project.settings.write_text(text)
        case.git("branch", "trunk", "next", folder=case.top / "origin.git")
        self.assertIn("HANDED OVER", case.hand("--pr", str(case.top / "text.md")))
        self.assertEqual((case.top / "base-seen").read_text(), "origin/trunk")
        self.assertEqual(case.gh()[0][0][1:3], ["--base", "trunk"])
        case.commit("stale", "digest")
        case.run(*case.words("--local"))
        self.assertRegex(case.last, "^REFUSED: .*no table handover.statements. Next: read what")
        self.assertFalse((case.top / "refusals.log").exists())

    def test_red_checks(self):
        def one(state):
            case = self.case()
            case.commit("state", state)
            case.hand()
            self.refused(case, "required checks are not green", "required checks")
            self.assertIn("FAIL tests/test_a.py broken", case.done.stdout)
            self.assertEqual(case.there(), "")

        each(one, [("red",), ("not green",), ("other head",), ("green but exit",)])

    def test_red_checks_do_not_stop_a_local_hand_over(self):
        case = self.case()
        case.commit("state", "red")
        wanted = rf"^HANDED OVER 7, head {HEAD}, not pushed, checks red$"
        self.assertRegex(case.hand("--local"), wanted)
        line = rf"NEEDS LEAD 7: head {case.head()} on mine, not pushed, REQUIRED CHECKS RED: "
        self.assertRegex(case.goal.read_text(), line + ".*FAIL tests/test_a.py broken")
        told = case.goal.read_text().splitlines()[-1]
        self.assertTrue(HAND_OVER.match(told.removeprefix("- NEEDS LEAD 7")))
        self.assertEqual((case.there(), case.gh()), ("", []))

    def test_a_push_during_the_checks_is_not_overwritten(self):
        case = self.case()
        case.commit("state", "somebody pushes")
        case.hand()
        self.refused(case, "git push -q", "push")
        asked = "log", "-1", "--format=%s", "mine"
        self.assertEqual(case.git(*asked, folder=case.top / "origin.git"), "Theirs")

    def test_a_conflict_stops_and_leaves_the_branch(self):
        case = self.case()
        case.commit()
        case.on_next("a.txt", "theirs\n")
        before = case.head()
        case.hand()
        self.refused(case, "these files conflict: a.txt", "join")
        self.assertEqual((case.head(), case.there()), (before, ""))
        self.assertFalse((case.state / "7-checks.txt").exists())


class Refusals(Handover):
    def test_a_project_can_check_the_current_commit_by_folder_and_base(self):
        case = self.case()
        case.git("fetch", "-q", "origin")
        program = load("handover.py", case.project.settings)
        with patch.dict("os.environ", case.environment):
            program.nothing_private(case.work, "next")
            case.commit("d.txt", "Job 7")
            with self.assertRaisesRegex(program.Refused, "the branch adds private words"):
                program.nothing_private(case.work, "next")

    def test_the_joined_commit_gets_the_same_private_word_check(self):
        case = self.case()
        case.commit("stale", "digest")
        case.commit("scripts/statements.py", STATEMENTS.replace('"new"', '"Job " + "7"'))
        case.on_next("c.txt", "c\n")
        case.hand()
        self.refused(case, "the branch adds private words", "private words")
        self.assertEqual(case.there(), "")

    def test_private_words(self):
        def in_text(words):
            case = self.case()
            case.hand(text=f"Title\n\n{words}\n")
            self.refused(case, "private words in", "private words")
            self.assertIn(f"line 3: {words}", case.done.stdout)

        def in_commit(text, message, words):
            case = self.case()
            case.commit("d.txt", text, message)
            case.hand()
            self.refused(case, words, "private words")

        each(in_text, [("See /private-place/x",), ("Job 7 did it",), ("x@mail",)])
        added = "path /private-place/x\n", "Add d", "the branch adds private words"
        each(in_commit, [added, ("d\n", "Join Job 7", "in the message or the address of")])

    def test_a_private_address_of_a_commit_stops_before_the_checks(self):
        def one(who):
            case = self.case()
            named = "-c", f"{who}.name=t", "-c", f"{who}.email=x@mail"
            case.git(*named, "commit", "-q", "--allow-empty", "-m", "Work")
            case.hand()
            self.refused(case, "private words in the message or the address of", "private words")
            self.assertFalse((case.state / "7-checks.txt").exists())

        each(one, [("author",), ("committer",)])

    def named(self, text):
        """Make a case whose settings name a file with words of this Mac."""
        case = self.case()
        words = case.top / "private.txt"
        if text is not None:
            words.write_text(text)
        self.name(case, words)
        return case

    def name(self, case, words):
        old = case.project.settings.read_text()
        new = old.replace("[handover]\n", f'[handover]\nprivate_words = "{words}"\n')
        self.assertNotEqual(old, new)
        case.project.settings.write_text(new)

    def test_the_words_of_this_mac_are_private_too(self):
        listed = "# mine\nMaria Beispiel\nmb\n"

        def one(change, words):
            case = self.named(listed)
            text = change(case) or TEXT
            case.hand(text=text)
            self.refused(case, words, "private words")

        def in_text(_):
            return "Title\n\nAsk maria  beispiel\n"

        def in_message(case):
            case.commit("d.txt", "d\n", "Thank Maria Beispiel")

        def in_line(case):
            case.commit("d.txt", "see ~mb/notes\n", "Add d")

        rows = [
            (in_text, "private words in"),
            (in_message, "in the message or the address of"),
            (in_line, "the branch adds private words"),
        ]
        each(one, rows)
        case = self.named(listed)
        case.commit("d.txt", "a thumb\n", "Add d")
        self.assertIn("HANDED OVER", case.hand(), case.done)

    def test_the_address_of_the_user_is_judged_in_the_text_and_not_in_who_made_a_commit(self):
        case = self.named("noreply@example.invalid\n")
        self.assertIn("HANDED OVER", case.hand(), case.done)
        case = self.named("noreply@example.invalid\n")
        case.commit("d.txt", "d\n", "Add d\n\nSigned-off-by: A <noreply@example.invalid>")
        case.hand()
        self.refused(case, "in the message or the address of", "private words")

    def test_a_file_of_private_words_must_be_there_and_outside_of_the_repository(self):
        case = self.named(None)
        case.hand()
        self.refused(case, "cannot read the private words", "private words")
        for place in ("checkout", "work"):
            case = self.case()
            self.name(case, case.top / place / "a.txt")
            case.hand()
            self.refused(case, "a.txt lies in the repository", "private words")

    def test_what_is_not_ready(self):
        def dirty(case):
            (case.work / "a.txt").write_text("x")

        def on_next(case):
            case.git("switch", "-q", "next")

        def no_report(case):
            case.report.unlink()

        def nothing(case):
            case.git("reset", "-q", "--hard", "origin/next")

        def pushed(case):
            case.git("push", "-q", "origin", "mine")
            case.git("commit", "-q", "--amend", "-m", "Again")

        def other_base(case):
            (case.top / "pulls.json").write_text('[{"number": 5, "baseRefName": "main"}]')

        def one(change, words, rule, *arguments, text=TEXT):
            case = self.case()
            if change:
                change(case)
            case.run(*arguments) if arguments else case.hand(text=text)
            self.refused(case, words, rule)

        def form(text):
            one(None, "line 1 of", "text form", text=text)

        def branch(name):
            case = self.case()
            case.hand("--branch", name)
            self.refused(case, f"nobody pushes to {name}", "branch")

        each(form, [("",), ("Title only\n",), ("Title\nno empty line\nx\n",)])
        each(branch, [("main",), ("next",)])
        rows = [
            (dirty, "uncommitted files", "uncommitted files"),
            (on_next, "on next", "branch"),
            (no_report, "missing or empty", "report"),
            (nothing, "has nothing that next", "no commits"),
            (pushed, "commits that are not here", "other commits"),
            (other_base, "#5 goes into main", "base"),
            (None, "name your number", "call", "7"),
            (None, "unrecognized", "call", "7", "--report", "r", "--what"),
        ]
        each(one, rows)
        case = self.case()
        case.run("7", "--report", str(case.report))
        self.refused(case, "no open pull request", "pull request")

    def test_background_tasks_and_other_threads(self):
        def row(name, **more):
            usual = {"status": "running", "pendingBackgroundTasks": []}
            return {"threadId": name, "title": f"Job {name}", **usual, **more}

        def one(rows, words, rule):
            case = self.case()
            place = {"worktreePath": str(case.work)}
            case.threads([row(name, **(place | more)) for name, more in rows])
            case.hand()
            if rule:
                self.refused(case, words, rule)
            else:
                self.assertIn(words, case.last)

        task = {"pendingBackgroundTasks": [{"taskId": "watcher"}]}
        away = [("me", {**task, "worktreePath": None}), ("8", {"status": "completed"})]
        rows = [
            ([("me", task)], "still runs: watcher", "background task"),
            ([("me", {}), ("8", {})], "'Job 8' still works", "busy folder"),
            ([*away, ("9", {"worktreePath": "/elsewhere"})], "HANDED OVER", ""),
        ]
        each(one, rows)

    def test_t3_does_not_answer(self):
        case = self.case()
        (case.top / "deaf").touch()
        case.hand()
        self.refused(case, "T3 does not say who works here", "t3")
        self.assertIn("no project here", case.done.stdout)


class TwoProjects(Handover):
    def setUp(self):
        self.one = self.case(repository="own/one")
        self.two = self.case(repository="own/two")
        self.pairs = (self.one, self.two), (self.two, self.one)

    def test_a_hand_over_never_touches_the_repository_of_another_project(self):
        for case in (self.one, self.two):
            case.git("push", "-q", "origin", "mine")
            case.commit("own.txt", case.top.parent.name)
            case.on_next("c.txt", "c\n")
        for own, other in self.pairs:
            before = other.there(), other.git("rev-parse", "origin/next"), other.head()
            for words in (own.words(), own.words("--local"), ["--join", str(other.work)]):
                (own.top / "refusals.log").unlink(missing_ok=True)
                own.run(*words, folder=other.work)
                self.refused(own, "is no folder of the repository", "other repository")
                now = other.there(), other.git("rev-parse", "origin/next"), other.head()
                self.assertEqual(now, before)
                for case in (own, other):
                    self.assertFalse((case.top / "repositories").exists())
                    self.assertEqual(list(case.state.glob("*-checks.txt")), [])

    def test_a_folder_whose_origin_leads_elsewhere_is_never_fetched_or_pushed(self):
        case, there = self.one, self.top / "elsewhere"
        case.git(*INIT, "-q", "--bare", str(there), folder=self.top)
        case.git("config", "extensions.worktreeConfig", "true")
        for place in (
            str(there),
            f"{there}/own/one.git",
            "ssh://github.com/own/two",
            "ssh://localhost/own/one",
            "https://github.com.localhost/own/one",
            "https://localhost/github.com/own/one",
            "ssh://github.com/own/one/more",
            "ssh://github.com:2222/own/one",
        ):
            for key in ("pushurl", "url"):
                for words in (case.words(), ["--join", str(case.work)]):
                    with self.subTest(place=place, key=key, words=words):
                        (case.top / "refusals.log").unlink(missing_ok=True)
                        case.git("config", "--worktree", f"remote.origin.{key}", place)
                        case.run(*words)
                        self.refused(case, "leads to .*, not to own/one", "other repository")
                        case.git("config", "--worktree", "--unset", f"remote.origin.{key}")
        self.assertEqual((case.there(), self.two.there()), ("", ""))

    def test_an_origin_that_changes_during_the_checks_is_not_pushed(self):
        case = self.one
        case.git("config", "extensions.worktreeConfig", "true")
        case.commit("state", "origin moves")
        self.assertRegex(
            case.hand(), "^REFUSED: .* leads to ssh://github.com/own/two, not to own/one"
        )
        self.assertEqual((case.there(), self.two.there(), case.gh()), ("", "", []))

    def test_each_form_of_the_own_address_is_taken(self):
        for place in (
            "https://github.com/own/one",
            "https://github.com/Own/One.git/",
            f"https://name:word{HOST}/own/one.git",
            "ssh://github.com/own/one",
            f"git{HOST}:own/one.git",
            "github.com:own/one",
        ):
            self.assertEqual(leads_to(place), "own/one", place)
        self.one.git("remote", "set-url", "origin", f"https://name:word{HOST[0]}localhost/own/one")
        self.one.hand()
        self.assertIn("https://localhost/own/one", self.one.last)
        self.assertNotIn("word", self.one.last)

    def test_a_checkout_that_is_no_repository_refuses(self):
        for gone in ("checkout/.git", "checkout"):
            shutil.rmtree(self.one.top / gone)
            (self.one.top / "refusals.log").unlink(missing_ok=True)
            self.one.run(*self.one.words(), folder=self.two.work)
            self.refused(self.one, "is no folder of the repository", "other repository")

    def test_busy_folder_asks_t3_from_the_checkout_of_its_settings(self):
        for own, other in self.pairs:
            own.threads([{"threadId": "8", "title": "Job 8", "status": "running"}])
            row = json.loads((own.top / "threads.json").read_text())[0]
            own.threads([row | {"worktreePath": str(own.work)}])
            other.threads([])
            for place in (own.work, other.work, self.top):
                command = own.command(str(own.work))
                command[2] = str(HERE / "busy-folder.py")
                done = subprocess.run(
                    command, cwd=place, env=other.environment, capture_output=True, text=True,
                    check=False,
                )  # fmt: skip
                said = "refused: the thread 'Job 8' still works in this folder\n"
                self.assertEqual((done.returncode, done.stderr), (1, said), place)


class Joins(Handover):
    """What the merge program calls."""

    def join(self, case):
        return case.run("--join", str(case.work), folder=case.top)

    def test_a_join_compares_the_statements_when_the_record_is_stale(self):
        def one(stale):
            case = self.case()
            case.commit("stale", stale)
            case.git("push", "-q", "origin", "mine")
            before = case.head()
            case.on_next("c.txt", "c\n")
            self.join(case)
            return case, before

        (digest, before), (statement, there) = one("digest"), one("statement")
        self.assertEqual((digest.done.returncode, digest.there()), (0, digest.head()), digest.done)
        parents = digest.git("show", "-s", "--format=%P", "HEAD").split()
        self.assertEqual((len(parents), parents[0]), (2, before))
        self.assertEqual(digest.git("show", "HEAD:docs/statements.txt"), "new")
        self.refused(statement, "not only docs/statements.txt", "statements")
        self.assertEqual(statement.there(), there)

    def test_the_join_for_the_merge_program(self):
        def one(prepare):
            case = self.case()
            prepare(case)
            self.join(case)
            self.assertEqual((case.gh(), case.goal.read_text()), ([], "- old\n"))
            return case

        def on_github(case):
            case.git("push", "-q", "origin", "mine")

        def behind(case):
            on_github(case)
            case.on_next("c.txt", "c\n")

        def red(case):
            case.commit("state", "red")
            on_github(case)

        with ThreadPoolExecutor(3) as pool:
            only_here, joined, broken = pool.map(one, (lambda case: None, behind, red))
        self.refused(only_here, "is not the commit on GitHub", "other commits")
        self.assertEqual(joined.last, f"pushed {joined.head()} to mine", joined.done)
        self.assertEqual((joined.done.returncode, joined.there()), (0, joined.head()))
        self.assertTrue((joined.work / "c.txt").exists())
        self.refused(broken, "required checks are not green", "required checks")
        checks = (broken.state / "join-mine-checks.txt").read_text()
        self.assertIn("FAIL tests/test_a.py broken", checks)
        self.assertIn("FAIL tests/test_a.py", broken.done.stdout)

    def test_two_projects_check_at_once_and_one_project_one_at_a_time(self):
        one, two = self.case(), self.case()
        with (one.top / "checks.lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            waiting = subprocess.Popen(
                one.command(*one.words("--local")), cwd=one.work, env=one.environment,
                stdout=subprocess.PIPE, text=True,
            )  # fmt: skip
            self.addCleanup(waiting.kill)
            one.project.until((one.state / "7-checks.txt").exists)
            self.assertRegex(two.hand("--local"), "^HANDED OVER 7")
            self.assertIsNone(waiting.poll())
            self.assertEqual((one.state / "7-checks.txt").read_text(), "")
        self.assertRegex(waiting.communicate(timeout=PATIENCE)[0], "HANDED OVER 7")
        self.assertEqual(one.goal.read_text().count("NEEDS LEAD 7"), 1)
        self.assertEqual(two.goal.read_text().count("NEEDS LEAD 7"), 1)

    def test_the_paths(self):
        case, names = self.case(), ("goal.md", "goal.md.new", "checks.lock", "refusals.log")
        names += "state/NUMBER-checks.txt", "state/join-BRANCH-checks.txt"
        before = case.project.files()
        reads = [f"read {case.top}/checkout", f"read {case.project.settings}"]
        rows = [*reads, *(f"write {case.top}/{name}" for name in names)]
        case.run("--paths")
        self.assertEqual(case.done.stdout.splitlines(), sorted(rows))
        busy = case.project.call("busy-folder.py", "--paths")
        self.assertEqual(busy, (0, "\n".join(reads) + "\n", ""))
        self.assertEqual(case.project.files(), before)


class Shells(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with tempfile.TemporaryDirectory() as folder:
            cls.program = load("handover.py", Project(folder).settings)

    def test_words_that_only_look_private(self):
        words = "version 2.2, a jobs 3, private-places/a, mail/"
        self.assertIsNone(self.program.PRIVATE.search(words))

    def test_a_background_shell_beside_this_command(self):
        def row(pid, parent, words):
            return f"{pid} {parent} {words}\n"

        shell, shells = ZSH % "sleep 60", self.program.shells
        own = row(1, 0, "launchd") + row(5, 1, "t3") + row(10, 5, "claude")
        own += row(11, 10, ZSH % "python3 handover.py") + row(12, 11, "python3 handover.py")
        other = row(20, 10, "node some-server") + row(30, 5, "claude other") + row(31, 30, shell)
        self.assertEqual(shells(own + other, 12)[0], [])
        beside = row(20, 10, shell) + row(21, 20, "sleep 60")
        self.assertEqual(shells(own + beside, 12)[0], ["sleep 60"])

    def test_the_own_background_task_is_no_reason_to_stop(self):
        def seen(tasks, command, beside):
            quoted = command.replace("'", "'\"'\"'").replace("\n", "\\012")
            table = f"1 0 launchd\n10 1 claude\n11 10 {ZSH % quoted}\n12 11 python3 handover.py\n"
            table += f"20 10 {ZSH % beside}\n" if beside else ""
            return self.program.still_running(tasks, table, 12)

        first, plain = "sed -i '' 's/a/b/' x; ls", "python3 -B handover.py 7"
        own = f"{first}\n{plain}"
        prefix = "python3 /" + "x" * 55
        for tasks, command, beside, left in (
            ([first], own, "", []),
            ([plain], plain, "", []),
            ([first, "watcher"], own, "", ["watcher"]),
            (["watcher"], own, "", ["watcher"]),
            ([""], own, "", ["a task without a name"]),
            ([plain] * 2, plain, "", [plain]),
            ([prefix + "/other.py"], prefix + "/handover.py", "", [prefix + "/other.py"]),
            ([plain], plain, "sleep 60", ["sleep 60"]),
        ):
            with self.subTest(tasks=tasks, command=command, beside=beside):
                self.assertEqual(seen(tasks, command, beside), left)


if __name__ == "__main__":
    unittest.main()
