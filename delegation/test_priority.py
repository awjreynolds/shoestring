"""The project that goes first: its line, its folders, and what the others may still start."""

import datetime
import json
import os
import shlex
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

import fuel
import policy
import priority
import shares
import thread
from fuel import Reading, Tank
from priority import NOBODY, Turn

from loop.git_for_tests import INIT
from stand_in import ASTRA, CLAUDE, CODEX, HOUR, OPUS, World, machine

NOW = 1_000_000.0
# Says of a project what the file `lives` beside its settings says: the answers of loop/rounds.py.
ROUNDS = """
import pathlib, sys
settings = pathlib.Path(sys.argv[sys.argv.index("--settings") + 1])
lives = settings.with_name("lives").read_text()
sys.exit(lives[1:]) if lives.startswith("!") else print(lives)
"""
APP = Turn("app")
LIVE, STOPPED = "LIVE: dispatch.py, process 41", "No program of the loop lives"
WRONG_PATHS = ("42", '""', "[]", '"/a\\u0000b"', '"app"')
CLOCK = r"\d\d \w{3} \d\d:\d\d UTC"


def git(folder, *words):
    who = ("-c", "user.name=x", "-c", "user.email=x@users.noreply.github.com")
    subprocess.run(["git", *who, "-C", folder, *words], check=True, capture_output=True)


class Projects(World):
    """Two projects with a checkout each, a worktree of the first, and a folder of neither."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.enterClassContext(mock.patch.dict(os.environ))
        for key in [key for key in os.environ if key.startswith("GIT_")]:
            del os.environ[key]
        top = Path(cls.enterClassContext(tempfile.TemporaryDirectory())).resolve()
        cls.app, cls.large = top / "app", top / "large"
        cls.worktree, cls.loose = top / "trees/a b", top / "loose"
        for folder in (cls.app, cls.large):
            folder.mkdir()
            git(folder, *INIT, "-q")
        git(cls.app, "commit", "-q", "--allow-empty", "-m", "x")
        git(cls.app, "worktree", "add", "-q", "--detach", cls.worktree)
        cls.loose.mkdir()

    def setUp(self):
        super().setUp()
        self.file = self.home / shares.PLACE.removeprefix("~/")
        self.factory = self.home / "factory"
        (self.factory / "loop").mkdir(parents=True)
        (self.factory / "loop/rounds.py").write_text(ROUNDS)
        rounds = mock.patch.object(priority, "ROUNDS", self.factory / "loop/rounds.py")
        rounds.start()
        self.addCleanup(rounds.stop)
        self.lives(LIVE)
        change = mock.patch.dict(os.environ, {"HOME": str(self.home)})
        change.start()
        self.addCleanup(change.stop)
        os.environ.pop(shares.VARIABLE, None)

    def lives(self, text):
        (self.home / "lives").write_text(text)

    def first(self, line):
        """Write the settings of the machine with this line at the top."""
        for folder in (self.large, self.app):
            (self.home / f"{folder.name}.toml").write_text(
                f'checkout = "{folder}"\n[lead]\nfolder = "{self.home}"\n'
            )
        projects = [
            f'[[projects]]\nname = "{folder.name}"\ncheckout = "{folder}"\nslots = 1\n'
            f'settings = "{self.home}/{folder.name}.toml"\n'
            for folder in (self.large, self.app)
        ]
        self.file.write_text(f"{line}\n[queue]\nslots = 6\n{''.join(projects)}")


class Folder(Projects):
    def test_swapped_settings_hold_nobody(self):
        self.first('first = "app"')
        self.file.write_text(self.file.read_text().replace("/app.toml", "/large.toml"))
        with mock.patch.object(priority, "lives") as lives:
            self.assertIn("belong to the checkout", priority.before(self.large).doubt)
            lives.assert_not_called()

    def test_no_file_and_no_line_put_nobody_first(self):
        self.assertEqual(priority.before(self.large), NOBODY)
        self.first("")
        self.assertEqual(priority.before(self.large), NOBODY)

    def test_a_worktree_belongs_to_its_checkout(self):
        self.first('first = "app"')
        for folder in (self.app, self.worktree):
            self.assertEqual(priority.before(folder), NOBODY, folder)
        for folder in (self.large, self.loose, self.home / "missing", "a project id"):
            self.assertEqual(priority.before(folder), Turn("app"), folder)

    def test_the_line_counts_at_once(self):
        self.first('first = "app"')
        self.assertEqual(priority.before(self.app), NOBODY)
        self.first('first = "large"')
        self.assertEqual(priority.before(self.app), Turn("large"))

    def test_nobody_waits_for_a_project_that_does_not_work(self):
        self.first('first = "app"')
        self.lives(STOPPED)
        self.assertEqual(priority.before(self.large), NOBODY)
        self.lives(LIVE)
        self.assertEqual(priority.before(self.large), Turn("app"))

    def test_a_doubt_about_its_work_is_said_and_holds_nobody(self):
        self.first('first = "app"')
        self.lives("!REFUSED: missing key: lead.folder")
        turn = priority.before(self.large)
        self.assertEqual(turn.before, "app")
        self.assertIn("nobody waits", turn.doubt)
        self.assertIn("rounds.py: missing key: lead.folder", turn.doubt)
        self.file.write_text(self.file.read_text().replace("settings =", "other ="))
        self.assertIn("names no settings file", priority.before(self.large).doubt)
        self.first('first = "app"')
        with mock.patch.object(priority, "ROUNDS", self.home / "missing.py"):
            self.assertIn("rounds.py: ", priority.before(self.large).doubt)
        late = subprocess.TimeoutExpired("rounds.py", 5)
        with (
            mock.patch.object(priority, "common_folder", side_effect=str),
            mock.patch.object(subprocess, "run", side_effect=late),
        ):
            self.assertIn("TimeoutExpired", priority.before(self.large).doubt)

    def test_two_projects_with_the_name_are_refused_in_any_order(self):
        self.first('first = "app"')
        head, large, app = self.file.read_text().split("[[projects]]")
        twin = app.replace(f"{self.home}/app.toml", f"{self.home}/idle/app.toml")
        (self.home / "idle").mkdir()
        (self.home / "idle/lives").write_text(STOPPED)
        for rows in ((app, twin, large), (twin, large, app)):
            self.file.write_text("[[projects]]".join([head, *rows]))
            for folder in (self.loose, self.app):
                with self.assertRaisesRegex(policy.Refused, "'app' stands there 2 times"):
                    priority.before(folder)

    def test_a_git_that_is_too_slow_holds_nobody(self):
        self.first('first = "app"')
        real = subprocess.run
        for slow in (self.app, self.worktree):

            def run(command, slow=slow, **more):
                if command[0] == "git" and more["cwd"] in (slow, str(slow)):
                    raise subprocess.TimeoutExpired("git", 5)
                return real(command, **more)

            with mock.patch.object(subprocess, "run", side_effect=run):
                turn = priority.before(self.worktree)
            self.assertEqual(turn.before, "app")
            wanted = f"nobody waits, because git gave no answer about {slow} in 5 seconds"
            self.assertEqual(turn.doubt, wanted)

    def test_the_first_project_never_asks_whether_it_works(self):
        self.first('first = "app"')
        self.lives("!broken")
        self.assertEqual(priority.before(self.app), NOBODY)

    def test_a_git_variable_of_the_caller_changes_nothing(self):
        self.first('first = "app"')
        with mock.patch.dict(os.environ, {"GIT_DIR": str(self.app / ".git")}):
            self.assertEqual(priority.before(self.large), Turn("app"))

    def test_the_variable_names_another_file(self):
        self.first('first = "app"')
        other = self.file.rename(self.home / "other.toml")
        self.assertEqual(priority.before(self.large), NOBODY)
        with mock.patch.dict(os.environ, {shares.VARIABLE: str(other)}):
            self.assertEqual(priority.before(self.large), Turn("app"))
            other.unlink()
            with self.assertRaisesRegex(policy.Refused, "cannot read"):
                priority.before(self.large)

    def test_a_wrong_file_is_said_and_never_guessed(self):
        for line, words in (
            ('first = "gone"', "'gone', which is no project"),
            ("first = 1", "first must be a text"),
            ("first = ", "cannot read"),
        ):
            self.first(line)
            with self.assertRaisesRegex(policy.Refused, words):
                priority.before(self.large)
        self.file.write_text('first = "app"\nprojects = 1\n')
        with self.assertRaisesRegex(policy.Refused, "no project of its list"):
            priority.before(self.large)
        for checkout, words in (
            *((wrong, "app has no checkout as a full path") for wrong in WRONG_PATHS),
            *((wrong, "is no repository") for wrong in (f'"{self.loose}"',)),
        ):
            self.first('first = "app"')
            text = self.file.read_text().replace(
                f'checkout = "{self.app}"', "checkout = " + checkout
            )
            self.file.write_text(text)
            with self.assertRaisesRegex(policy.Refused, words):
                priority.before(self.large)
        self.file.write_text(self.file.read_text().replace("checkout = ", "folder = "))
        with self.assertRaisesRegex(policy.Refused, "app has no checkout"):
            priority.before(self.large)


class Pace(unittest.TestCase):
    """What the gauge says to the others. With half of a week to go, 37.5 is the limit."""

    def plan(self, claude, codex, turn=APP, now=NOW, **table):
        tanks = {"claudeAgent": claude, "codex": codex}
        read = {
            lead: Reading(Tank(left, NOW + hours * HOUR)) for lead, (left, hours) in tanks.items()
        }
        return fuel.plan(machine(CLAUDE, CODEX, **table), read, now, turn)

    def test_at_three_quarters_of_the_even_pace_or_better_all_start(self):
        for claude in ((37.5, 84), (49, 84), (60, 84), (40, 40), (100, 168), (76, 168)):
            others, own = self.plan(claude, (90, 84)), self.plan(claude, (90, 84), NOBODY)
            self.assertEqual(others, own)
            self.assertEqual(others["waiting"], {})

    def test_below_it_the_others_wait_and_the_first_goes_on(self):
        others = self.plan((37.4, 84), (90, 84))
        own = self.plan((37.4, 84), (90, 84), NOBODY)
        self.assertEqual((own["build"], own["review"]), ("claudeAgent", "codex"))
        self.assertEqual((others["build"], others["review"]), ("codex", "codex"))
        self.assertTrue(others["same_vendor"])
        self.assertEqual(others["states"], {"claudeAgent": "reserve", "codex": "normal"})
        self.assertIn("app goes first, claudeAgent below 75% of the even pace", others["why"])

    def test_a_review_of_the_others_goes_where_the_week_allows_it(self):
        others = self.plan((90, 84), (37, 84))
        self.assertEqual((others["build"], others["review"]), ("claudeAgent", "claudeAgent"))

    def test_both_below_give_the_others_nobody_and_the_reason(self):
        others = self.plan((37, 84), (30, 84))
        self.assertEqual((others["build"], others["review"]), ("none", "none"))
        wanted = "app goes first, claudeAgent and codex below 75% of the even pace"
        self.assertEqual(others["why"], wanted)

    def test_a_doubt_holds_nobody_and_stands_in_the_reason(self):
        own = self.plan((37, 84), (90, 84), NOBODY)
        others = self.plan((37, 84), (90, 84), Turn("app", "nobody knows"))
        self.assertEqual({**others, "why": ""}, {**own, "why": ""})
        self.assertTrue(others["why"].endswith("below 75% of the even pace: nobody knows"))
        at_pace = self.plan((60, 84), (90, 84), Turn("app", "nobody knows"))
        self.assertNotIn("nobody knows", at_pace["why"])

    def test_the_sentence_names_the_time_of_that_pace_and_the_reset(self):
        # 25 percent are even 42 hours before the reset, and three quarters of it 56 hours before.
        said = self.plan((25, 84), (90, 84))["waiting"]["claudeAgent"]
        for hours in (84 - 56, 84):
            self.assertIn(fuel.clock(NOW + hours * HOUR), said)
        at_pace = self.plan((25, 84), (90, 84), now=NOW + (84 - 56) * HOUR)
        self.assertEqual(at_pace["waiting"], {})

    def test_the_sentence_names_the_last_hours_when_they_begin_first(self):
        # 2 percent are three quarters of an even pace only 4.5 hours before the reset.
        end = NOW + 13 * HOUR
        last = end - fuel.LAST_HOURS * HOUR
        table = machine(CLAUDE, CODEX)
        text = datetime.datetime.fromtimestamp(end, datetime.UTC).isoformat()
        claude, codex = table.subscriptions
        table = table._replace(subscriptions=(claude, codex._replace(announced=text)))
        read = {
            "claudeAgent": Reading(Tank(80, NOW + 100 * HOUR)),
            "codex": Reading(Tank(2, NOW + 100 * HOUR)),
        }
        said = fuel.plan(table, read, NOW, APP)["waiting"]["codex"]
        self.assertIn(f"start there again from {fuel.clock(last)}", said)
        at_last = fuel.plan(table, read, last, APP)
        self.assertEqual((at_last["build"], at_last["waiting"]), ("codex", {}))

    def test_the_reserve_and_the_burn_down_hold_for_all_as_before(self):
        for claude in ((9, 100), (8, 1), (3, 1), (0, -1)):
            others, own = self.plan(claude, (90, 84)), self.plan(claude, (90, 84), NOBODY)
            self.assertEqual(others, own, claude)

    def test_the_page_and_the_policy_name_the_same_part(self):
        self.assertEqual(policy.shipped().first["pace"], 0.75)
        self.assertIn("below three quarters", (policy.HERE / "README.md").read_text())


def start(folder, title="Build: x"):
    return (
        f'start {folder} - --title "{title}" --provider claudeWorker '
        f"--model {OPUS} --option effort=low"
    )


class Where(unittest.TestCase):
    """The project of a start is its first word that is no option and no value of one."""

    def test_words(self):
        for command, wanted in (
            (start("."), "."),
            (start("'/b c'"), "/b c"),
            ("start --wait --title x --model=y /b -", "/b"),
            ("start", ""),
        ):
            self.assertEqual(thread.first(shlex.split(command)[1:]), wanted, command)


class Programs(Projects):
    """The gauge and the start as programs, in a copy with stand-ins for the loop and t3."""

    def setUp(self):
        super().setUp()
        self.first('first = "app"')
        self.weeks(35, 90)
        ignored = shutil.ignore_patterns("test_*", "__pycache__")
        shutil.copytree(policy.HERE, self.factory / "delegation", ignore=ignored)
        for name in ("project_list.py", "checkout.py", "loop/state_owner.py"):
            shutil.copy(policy.HERE.parent / name, self.factory / name)
        for name in ("factory_settings.py", "safe_write.py"):
            shutil.copy(policy.HERE.parent / name, self.factory)
        (self.factory / "machine").mkdir()
        shutil.copy(shares.__file__, self.factory / "machine")
        self.stand_in("t3", "exit 0")

    def weeks(self, claude, codex):
        end = time.time() + 84 * HOUR
        (self.home / ".claude").mkdir(exist_ok=True)
        (self.home / ".claude/week-left.txt").write_text(str(claude))
        (self.home / ".claude/week-reset.txt").write_text(str(end))
        limits = {"primary": {"used_percent": 100 - codex, "resets_at": end}}
        event = {"timestamp": "2026-12-30T06:00:00Z", "payload": {"rate_limits": limits}}
        (self.home / ".codex/sessions").mkdir(parents=True, exist_ok=True)
        (self.home / ".codex/sessions/a.jsonl").write_text(json.dumps(event) + "\n")

    def run_program(self, module, *words, cwd=None):
        return subprocess.run(
            [sys.executable, "-B", self.factory / "delegation" / f"{module.__name__}.py", *words],
            env=os.environ | {"PATH": f"{self.bin}:{os.environ['PATH']}"},
            capture_output=True, text=True, check=False, cwd=cwd or self.home,
        )  # fmt: skip

    def ask(self, command, cwd):
        return self.run_program(thread, *shlex.split(command), cwd=cwd)

    def test_the_gauge_answers_for_the_folder(self):
        for words, cwd, wanted in (
            (("--folder", self.app), None, "claudeAgent"),
            (("--folder", self.worktree), None, "claudeAgent"),
            (("--folder", self.large), None, "codex"),
            ((), self.app, "claudeAgent"),
            ((), self.large, "codex"),
        ):
            done = self.run_program(fuel, "--json", *words, cwd=cwd)
            self.assertEqual(json.loads(done.stdout)["build"], wanted, (words, cwd))

    def test_the_json_holds_no_time_that_moves(self):
        done = self.run_program(fuel, "--json", "--folder", self.large)
        self.assertNotRegex(done.stdout, CLOCK)
        self.assertRegex(self.run_program(fuel, "--folder", self.large).stdout, CLOCK)

    def test_when_the_first_project_stops_the_others_start(self):
        self.assertEqual(self.ask(start("."), self.large).returncode, 2)
        self.lives(STOPPED)
        self.assertEqual(self.ask(start("."), self.large).returncode, 0)

    def test_the_others_are_refused_in_one_sentence(self):
        self.assertEqual(self.ask(start("."), self.app).returncode, 0)
        self.assertEqual(self.ask(start(f"'{self.worktree}'"), "/").returncode, 0)
        done = self.ask(start("."), self.large)
        self.assertEqual(done.returncode, 2)
        self.assertRegex(
            done.stderr,
            "app goes first and claudeAgent is below 75% of its even pace, so the other projects "
            f"start there again from {CLOCK} if nobody uses it until then, and at the "
            f"reset on {CLOCK} at the latest",
        )

    def test_a_start_from_another_folder_counts_for_its_target(self):
        self.assertEqual(self.ask(start(self.large), self.app).returncode, 2)
        self.assertEqual(self.ask(start(self.app), self.large).returncode, 0)

    def test_the_others_build_where_the_week_is_at_pace(self):
        command = (
            f"start . - --title 'Build: x' --provider codexWorker --model {ASTRA} "
            "--option reasoningEffort=medium"
        )
        self.assertEqual(self.ask(command, self.large).returncode, 0)
        self.assertEqual(self.ask(command, self.app).returncode, 2)

    def test_an_order_of_the_user_and_the_end_of_the_priority_let_them_start(self):
        order = f"{start('.')} --order 'the user: now'"
        self.assertEqual(self.ask(order, self.large).returncode, 0)
        self.first("")
        self.assertEqual(self.ask(start("."), self.large).returncode, 0)

    def test_a_wrong_line_refuses_and_says_why(self):
        self.first('first = "gone"')
        done = self.ask(start("."), self.app)
        self.assertEqual(done.returncode, 2)
        self.assertIn("first names 'gone', which is no project of its list", done.stderr)
        self.assertEqual(self.run_program(fuel, "--json").returncode, 1)


if __name__ == "__main__":
    unittest.main()
