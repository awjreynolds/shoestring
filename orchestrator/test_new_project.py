"""The start of an orchestrator on a repository that the factory never saw."""

import concurrent.futures
import fcntl
import getpass
import json
import re
import shlex
import shutil
import subprocess
import sys
import tomllib
import unittest
from pathlib import Path

from stand_ins import CRASH, FACTORY, INIT, PROGRAMS, QUEUE, SUBSCRIPTIONS, Mac, Project

sys.path.insert(0, str(FACTORY / "loop"))
import grants

EMPTY = (
    "The roadmap is empty. Ask the user for the new direction.\nStart nothing before the answer."
)

# Tables of programs that a new project does not use yet.
INBOX = 'dot_inbox = "PLACE/inbox"\n'
TABLES = """[dot]
labels = ["x"]
order = "PLACE/to-dot.md"
named = "x"
folders = ["PLACE/inbox"]
files = "x"
[hosted]
name = "long-checks"
[hosted.suites]
build = 1
[machines]
workflow = "long.yml"
approved = "PLACE/approved.json"
title = '(\\S+) ([0-9a-f]{40})(?: \\S+)?'
run_minutes = 60
[machines.main_workflows]
[[machines.needs]]
base = "trunk"
suites = ["build"]
changed = ".*"
[door]
words = "PLACE/words.txt"
"""
# Programs that read the settings of a project without a word for it on the command line.
READERS = {
    "project_list.py": """import collections, sys, tomllib
sys.path.insert(0, sys.argv[1])
import project_list
row = {"name": "shop", "slots": 1, "settings": sys.argv[2]}
row["checkout"] = tomllib.load(open(sys.argv[2], "rb"))["checkout"]
found = project_list.project(row, 1, collections.Counter(["shop"]))
print(found)
sys.exit(found.why or None)
""",
    "orchestrator/kit.py": """import sys
sys.path[:0] = [sys.argv[1], sys.argv[1] + "/orchestrator"]
import kit
print(kit.read(sys.argv[2])["checkout"])
""",
    "door/door.py": """import sys
sys.path.insert(0, sys.argv[1])
import factory_settings
print(factory_settings.read(sys.argv[2], factory_settings.DOOR)["door"]["words"])
""",
}


class New(Mac):
    def refused(self, checkout, *texts, **more):
        """A refusal names its reason and leaves nothing behind."""
        before = self.files(self.home)
        code, said = self.new(checkout, **more)
        self.assertEqual(code, 1, said)
        for text in ("REFUSED", *texts):
            self.assertIn(str(text), said)
        self.assertNotIn("Traceback", said)
        self.assertEqual(self.files(self.home), before)
        self.assertFalse([*self.home.glob(".shoestring/.new-*")])


class NewProject(New):
    def test_missing_listed_state_needs_an_explicit_fresh_start(self):
        shop = self.project()
        shop.write("queue.json", [{"num": 7}])
        away = self.top / "away"
        shop.state.rename(away)
        self.refused(shop.checkout, shop.state, "restore", "--fresh")
        self.assertFalse(shop.state.exists())
        self.assertEqual(self.new(shop.checkout, "--fresh")[0], 0)
        self.assertEqual(json.loads((shop.work / "queue.json").read_text()), [])
        self.assertIn("7", (away / "work/queue.json").read_text())

    def test_a_new_project_asks_for_the_right_to_merge(self):
        checkout = self.repository()
        code, said = self.call("new-project.py", checkout, "--check", "true")
        self.assertEqual(code, 0, said)
        questions = ("What comes first?", "What may no agent read or change?", "May I merge")
        places = [said.find(question) for question in (*questions, "copy from here")]
        self.assertNotIn(-1, places, said)
        self.assertEqual(places, sorted(places))
        self.assertIn("merge = false", said)
        for again in (said, self.call("new-project.py", checkout)[1]):
            self.assertIn('unless python3 -B start.py calls this project "working"', again)

    def test_it_reads_the_repository(self):
        project = self.project()
        settings = tomllib.loads(project.file.read_text())
        self.assertEqual(settings["repository"], "made-up/shop")
        self.assertEqual(settings["checkout"], str(project.checkout))
        self.assertEqual((settings["merge"]["base"], settings["train"]["work"]), ("trunk",) * 2)
        page = project.page.read_text()
        self.assertIn("Workflows on trunk: Checks (unit, Lint all)\n", page)
        self.assertIn("Rules of the project on trunk: AGENTS.md\n", page)
        self.assertIn("Read AGENTS.md first.", (project.work / "briefs/rules.md").read_text())

    def test_a_new_project_has_a_place_for_its_faults(self):
        project = self.project()
        faults = project.lead / "faults.md"
        template = FACTORY / "orchestrator/templates/faults.md"
        self.assertEqual(faults.read_text(), template.read_text())
        daily = (project.lead / "prompts/daily.md").read_text()
        page = self.factory / "orchestrator/improve.md"
        goal = project.state / "goal.md"
        self.assertEqual(
            daily,
            "cron: 47 7 * * *\n"
            f"Daily look at the factory in made-up/shop, settings {project.file}. "
            f"Faults {faults}, goal and log {goal}: do the daily look of {page}.\n",
        )
        for path in (faults, page, project.file, goal):
            self.assertTrue(path.is_file(), path)
        command = "`python3 -B FACTORY/machine/cost.py --morning FILE`"
        self.assertIn(command, page.read_text())
        self.assertTrue((FACTORY / "machine/cost.py").is_file())

    def test_readme_alone_gives_workers_a_first_step(self):
        checkout = self.repository(branch="main")
        self.git(checkout, "mv", "AGENTS.md", "README.md")
        self.git(checkout, "commit", "-qm", "Only a README")
        self.git(checkout, "update-ref", "refs/remotes/origin/main", "HEAD")
        code, said = self.new(checkout)
        self.assertEqual(code, 0, said)
        rules = (Project(self, "shop").work / "briefs/rules.md").read_text()
        self.assertIn("Read README.md first.", rules)

    def test_github_names_the_default_branch_when_the_checkout_does_not(self):
        checkout = self.repository()
        self.git(checkout, "symbolic-ref", "-d", "refs/remotes/origin/HEAD")
        ssh = self.top / "ssh"
        ssh.write_text(f"#!/bin/sh\nexec git upload-pack '{checkout}'\n")
        ssh.chmod(0o755)
        code, said = self.new(checkout, GIT_SSH_COMMAND=str(ssh))
        self.assertEqual(code, 0, said)
        self.assertIn("branch trunk.\n", said)
        ssh.write_text("#!/bin/sh\nexit 1\n")
        self.home.joinpath(".shoestring").rename(self.top / "away")
        self.list.write_text(QUEUE.format(self.top))
        self.refused(checkout, "nobody names the default branch", GIT_SSH_COMMAND=str(ssh))

    def test_the_repository_stays_as_it_is_and_nothing_starts(self):
        checkout = self.repository()
        before = self.files(checkout)
        code, said = self.new(checkout)
        self.assertEqual(code, 0, said)
        self.assertEqual(self.files(checkout), before)
        calls = (self.top / "says/calls").read_text().splitlines()
        self.assertEqual(calls, ["gh repo view made-up/shop --json visibility"])
        self.assertFalse(list(self.home.glob(".shoestring/shop/lead/rounds/*")))

    def test_a_second_run_changes_nothing(self):
        project = self.project()
        project.page.write_text(project.page.read_text().replace("Nothing yet", "One shelf"))
        before = self.files(self.top)
        for words in (("--check", "true"), ("--check", "another"), ()):
            code, said = self.call("new-project.py", project.checkout, *words)
            self.assertEqual(code, 0, said)
            self.assertIn("stays as it is", said)
            self.assertIn("project-check.py true\n", said)
            self.assertEqual(self.files(self.top), before)

    def test_a_new_project_without_a_check_is_refused(self):
        checkout = self.repository()
        asked = ("--check 'COMMAND'", "The workflows of the project: Checks (unit, Lint all)")
        for words in ((), ("--check", " ")):
            code, said = self.call("new-project.py", checkout, *words)
            self.assertEqual((code, "REFUSED: nobody named the command" in said), (1, True), said)
            for text in asked:
                self.assertIn(text, said)
            self.assertFalse((self.home / ".shoestring").exists())
        command = """npm test && echo "a 'b' {day}" """
        self.assertEqual(self.new(checkout, check=command)[0], 0)
        settings = tomllib.loads((self.home / ".shoestring/shop/project.toml").read_text())
        wrapper = f"{self.factory}/loop/project-check.py"
        self.assertEqual(settings["handover"]["check"], ["python3", "-B", wrapper, command.strip()])

    def test_each_name_in_a_template_is_filled_in(self):
        project = self.project()
        for path in project.state.rglob("*"):
            if path.is_file() and path.suffix != ".json":
                self.assertNotRegex(path.read_text(), r"(?<!\\)\{[a-z]", path)

    def test_the_settings_fit_the_programs_that_are_here(self):
        """Each program of the loop in this checkout takes the settings of a new project."""
        project = self.project()
        for path in [*(FACTORY / "loop" / name for name in PROGRAMS), FACTORY / "pulse/pulse.py"]:
            words = [] if path.name == "pulse.py" else ["--paths"]
            if path.exists():
                with self.subTest(path.name):
                    done = subprocess.run(
                        [sys.executable, "-B", path, "--settings", project.file, *words],
                        env=self.environment({}), capture_output=True, text=True, check=False,
                    )  # fmt: skip
                    self.assertEqual(done.returncode, 0, done.stderr)
                    self.assertNotIn("UNKNOWN", done.stdout)

    def readings(self, file):
        """Return what each program that reads the settings of a project makes of them."""
        loop, paths = FACTORY / "loop", ("--settings", file, "--paths")
        programs = sorted(path for path in loop.glob("*.*") if "--paths" in path.read_text())
        programs = [path for path in programs if path.suffix in {".py", ".sh"}]
        calls = {
            path.name: ("bash" if path.suffix == ".sh" else sys.executable, path, *paths)
            for path in programs
            if not path.name.startswith("test_") and not path.name.endswith("_faults.py")
        }
        # The help of the first does not name --paths, and the second has none: it only lists.
        calls["busy-folder.py"] = (sys.executable, loop / "busy-folder.py", *paths)
        calls["rounds.py"] = (sys.executable, loop / "rounds.py", *paths[:2])
        calls["pulse.py"] = (sys.executable, FACTORY / "pulse/pulse.py", "--check", file)
        for name, code in READERS.items():
            calls[name] = (sys.executable, "-c", code, FACTORY, file)
        with concurrent.futures.ThreadPoolExecutor(4) as pool:
            done = pool.map(
                lambda call: subprocess.run(
                    call, env=self.environment({"PYTHONDONTWRITEBYTECODE": "1"}),
                    capture_output=True, text=True, check=False,
                ),
                calls.values(),
            )  # fmt: skip
            return {
                name: (one.returncode, one.stdout, one.stderr)
                for name, one in zip(calls, done, strict=True)
            }

    def test_every_program_accepts_the_table_for_the_tidying(self):
        project = self.project()
        text = project.file.read_text().replace("[paths]\n", f"[paths]\n{INBOX}", 1)
        project.file.write_text(f"{text}\n{TABLES}".replace("PLACE", str(self.top)))
        before = self.readings(project.file)
        self.assertLessEqual({"tidy.py", "handover.py", "hosted.py", "watch.py"}, before.keys())
        for name, (code, _, error) in before.items():
            self.assertEqual(code, 0, f"{name}: {error}")
        with project.file.open("a") as file:
            file.write('[tidy]\ndisposable = ["build"]\n')
        for name, reading in self.readings(project.file).items():
            with self.subTest(name):
                self.assertEqual(reading, before[name])

    def test_the_merge_program_approves_nothing_without_the_grant(self):
        program = FACTORY / "loop/merge-when-green.py"
        project = self.project()
        words = ["--settings", project.file, "approve", "1", "a" * 40, "--reviewer", "mcp:reader"]
        done = subprocess.run(
            [sys.executable, "-B", program, *words],
            env=self.environment({}), capture_output=True, text=True, check=False,
        )  # fmt: skip
        self.assertNotEqual(done.returncode, 0)
        self.assertIn("grants.md", done.stdout + done.stderr)
        self.assertEqual(json.loads((project.work / "approved.json").read_text()), {})

    def test_the_first_prompt_asks_for_the_direction(self):
        checkout = self.repository()
        _, said = self.new(checkout)
        state = self.home / ".shoestring/shop"
        prompt = (
            f"You are the orchestrator of the repository made-up/shop.\nIts folder: {checkout}\n"
            f"Read these first, in full:\n- the settings: {state}/project.toml\n"
            f"- the state page: {state}/lead/place.md\n"
            f"- the rules: {self.factory}/orchestrator/rules.md\n"
            "Run this at every start and act on what it prints: "
            f"python3 -B {self.factory}/inbox.py mine {state}/project.toml\n{EMPTY}\n"
        )
        self.assertIn(f"\n{'-' * 30} copy from here\n{prompt}{'-' * 30} to here\n", said)
        self.assertEqual((state / "lead/continue.md").read_text(), prompt)

    def test_the_first_prompt_of_a_new_project_tells_a_damaged_inbox(self):
        (self.list.parent / "inbox.json").write_text("{")
        _, said = self.new(self.repository())
        self.assertIn("What waits in it is unknown, and nothing in it is a yes", said)
        self.assertNotIn(EMPTY, said)

    def test_only_a_public_repository_may_have_long_checks_on_github(self):
        """An answer that is missing, broken or unknown counts as private."""
        minutes = "use the included minutes of the account"
        for name, answer, public in (
            ("open", {"visibility": "PUBLIC"}, True),
            ("shut", {"visibility": "PRIVATE"}, False),
            ("inside", {"visibility": "INTERNAL"}, False),
            ("empty", {}, False),
            ("list", [], False),
            ("silent", None, False),
        ):
            with self.subTest(name):
                checkout = self.repository(name)
                if answer is not None:
                    Project(self, name).says("gh repo", answer)
                code, said = self.new(checkout)
                self.assertEqual(code, 0, said)
                file = self.home / f".shoestring/{name}/project.toml"
                self.assertFalse(tomllib.loads(file.read_text()).keys() & {"hosted", "machines"})
                self.assertIn(
                    f"gh repo view made-up/{name} ", (self.top / "says/calls").read_text()
                )
                kind = "Public" if public else "Private"
                (line,) = [row for row in said.splitlines() if f"{kind} repository: " in row]
                self.assertIn(f"# {line}\n", file.read_text())
                self.assertEqual(minutes in said, not public)
                self.assertEqual("on this Mac through the build queue" in said, not public)
                unread = name in ("empty", "list", "silent")
                self.assertEqual("so it counts as private" in line, unread)

    def test_nothing_of_a_project_lies_where_sessions_of_others_work(self):
        """All orchestrators work in the folder of the factory."""
        before = self.files(self.factory)
        checkout = self.repository()
        _, said = self.new(checkout)
        self.assertEqual(self.files(self.factory), before)
        state = self.home / ".shoestring/shop"
        self.assertFalse((state / ".claude").exists())
        self.assertIn(f"in a session in {self.factory} that leads no project yet", said)
        prompts = list((state / "lead/prompts").iterdir())
        self.assertEqual(len(prompts), 2)
        for path in prompts:
            first = path.read_text().splitlines()[1]
            self.assertIn(f"made-up/shop, settings {state}/project.toml.", first)

    def test_the_rule_for_builds_names_the_queue_of_the_factory(self):
        rules = (self.project().work / "briefs/rules.md").read_text()
        queue = f"{self.factory}/machine/heavy.py"
        self.assertIn(f"runs through `python3 -B {queue} COMMAND`.\n", rules)

    def test_what_is_no_checkout_of_github_is_refused(self):
        checkout = self.repository()
        self.git(checkout, "worktree", "add", "-q", self.top / "tree")
        self.refused(self.top / "tree", "is a worktree. Name the main checkout", checkout)
        self.refused(self.top / "bin", "is no checkout")
        self.git(checkout, "update-ref", "-d", "refs/remotes/origin/trunk")
        self.refused(checkout, "does not have origin/trunk", "git fetch origin")
        self.git(checkout, "remote", "set-url", "origin", "https://example.invalid/made-up/shop")
        self.refused(checkout, "is not on GitHub")
        self.git(checkout, "remote", "remove", "origin")
        self.refused(checkout, "has no remote named origin")

    def test_the_state_never_lies_in_the_repository(self):
        checkout = self.repository()
        before = self.files(checkout)
        (checkout / ".config").mkdir()
        self.config.rename(checkout / ".config/shoestring")
        before = self.files(checkout)
        self.refused(checkout, "lies inside of the repository", HOME=str(checkout))
        self.assertEqual(self.files(checkout), before)

    def test_no_link_leads_the_state_or_the_list_into_a_repository(self):
        checkout, other = self.repository(), self.project("bakery").checkout
        foreign = self.top / "notes"
        foreign.mkdir()
        self.git(foreign, *INIT, "-q")
        states, kept = self.home / ".shoestring", self.top / "kept"
        states.rename(kept)
        for place in (checkout, other, self.factory, foreign):
            with self.subTest(state=place):
                target = place / "private"
                target.mkdir()
                states.symlink_to(target)
                self.refused(checkout, f"{states}/shop lies inside of the repository {place}")
                self.assertEqual(list(target.iterdir()), [])
                states.unlink()
        kept.rename(states)
        for place in (checkout, other, self.factory, foreign):
            with self.subTest(list=place):
                away = place / "machine.toml"
                self.list.rename(away)
                self.list.symlink_to(away)
                self.refused(checkout, f"{self.list} lies inside of the repository {place}")
                self.list.unlink()
                away.rename(self.list)
        # A repository of the home folder that ignores the state carries it nowhere.
        self.git(self.home, *INIT, "-q")
        self.refused(checkout, f"lies inside of the repository {self.home}")
        (self.home / ".gitignore").write_text(".shoestring/\n.config/\n")
        self.assertEqual(self.new(checkout)[0], 0)

    def test_a_path_with_a_space_is_refused(self):
        (self.top / "my home").mkdir()
        self.refused(self.repository(), "a path with a space", HOME=str(self.top / "my home"))
        self.assertEqual(self.files(self.top / "my home"), {})

    def test_a_checkout_with_the_folder_name_of_another_one_gets_a_name_by_itself(self):
        places = [self.top / name for name in ("alpha/app", "beta/app", "far/beta/app")]
        for number, (place, name) in enumerate(
            zip(places, ("app", "beta-app", "beta-app-2"), strict=True)
        ):
            self.repository(f"app{number}", place=place)
            before = self.files(self.home)
            code, said = self.new(place, check="")
            self.assertEqual((code, self.files(self.home)), (1, before))
            self.assertIn(f"Its name here will be {name}. A project is named after the", said)
            code, said = self.new(place)
            self.assertEqual(code, 0, said)
            self.assertIn(f"The name of the project here is {name}. ", said)
        rows = tomllib.loads(self.list.read_text())["projects"]
        for row, place in zip(rows, places, strict=True):
            state = self.home / ".shoestring" / row["name"]
            self.assertEqual(row["checkout"], str(place))
            self.assertEqual(row["settings"], str(state / "project.toml"))
            self.assertEqual(json.loads((state / "owner.json").read_text())["checkout"], str(place))
        # Each one keeps its name, also when the first name is free again or the list was lost.
        shutil.rmtree(self.home / ".shoestring/app")
        self.list.write_text(QUEUE.format(self.top))
        before = self.files(self.home / ".shoestring")
        self.assertEqual(self.new(places[1])[0], 0)
        self.assertEqual(self.files(self.home / ".shoestring"), before)
        self.assertEqual(tomllib.loads(self.list.read_text())["projects"], [rows[1]])
        shutil.rmtree(self.home / ".shoestring/beta-app")
        self.assertEqual(self.new(places[1], "--fresh")[0], 0)
        self.assertTrue((self.home / ".shoestring/beta-app/owner.json").is_file())

    def test_a_second_checkout_of_one_repository_is_refused(self):
        self.project()
        other = self.repository("shop", "Made-Up", place=self.top / "other/shop")
        self.refused(other, "Made-Up/shop has a project already, shop, for", self.top / "shop")

    def test_a_folder_name_that_the_queue_does_not_take_gets_a_name_too(self):
        for name, place in (("shop", ".../---"), ("mill", "all/others")):
            self.assertEqual(self.new(self.repository(name, place=self.top / place))[0], 0)
        names = [row["name"] for row in tomllib.loads(self.list.read_text())["projects"]]
        self.assertEqual(names, ["project", "all-others"])

    def test_another_owner_on_github_is_another_project(self):
        project = self.project()
        self.git(project.checkout, "remote", "set-url", "origin", "github.com:somebody/shop.git")
        self.refused(project.checkout, "belongs to the project made-up/shop", "somebody/shop")

    def test_a_state_without_its_mark_or_with_another_one_is_refused(self):
        project, mark = self.project(), self.home / ".shoestring/shop/owner.json"
        told = {"repository": "made-up/shop", "checkout": str(project.checkout)}
        self.assertEqual(json.loads(mark.read_text()), told)
        mark.write_text(json.dumps(told | {"repository": "made-up/bakery"}))
        self.refused(project.checkout, "holds the state of made-up/bakery")
        mark.write_text("half")
        self.refused(project.checkout, "cannot be read")
        mark.unlink()
        self.refused(project.checkout, "has no mark owner.json")

    def test_a_mac_that_is_not_set_up_is_refused(self):
        checkout, guide = self.repository(), f"{self.factory}/setup.md"
        subscriptions = self.config / "delegation.toml"
        for file, text, reason in (
            (self.list, None, "cannot read"),
            (self.list, "[queue]\nslots = 6\n", "missing key: queue.folder"),
            (self.list, '[queue]\nfolder = "slots"\n', "queue.folder must be a full path"),
            (self.list, "[queue\n", "cannot read"),
            (self.list, "slots = 6\n", "missing key: queue"),
            (subscriptions, None, "cannot read"),
            (subscriptions, "[[changes]]\n", "missing key: subscriptions"),
            (subscriptions, '[[subscriptions]]\nlead = "a"\n', "subscriptions[1].worker"),
        ):
            with self.subTest(file=file.name, text=text):
                before = file.read_text()
                file.unlink()
                if text is not None:
                    file.write_text(text)
                self.refused(checkout, reason, file, guide)
                file.write_text(before)
        subscriptions.write_text("subscriptions = []\n")
        self.refused(checkout, "names no subscription", subscriptions)

    def test_a_list_that_is_gone_is_never_made_without_the_queue(self):
        """The build queue refuses a file with projects only, and then no project can build."""
        project = self.project()
        self.list.unlink()
        self.refused(project.checkout, "cannot read", self.list)

    def test_the_settings_hold_what_the_setup_wrote_for_this_mac(self):
        with self.list.open("a") as out:
            out.write("\n[alarm]\nround_seconds = 20\n")
        settings = tomllib.loads(self.project().file.read_text())
        self.assertEqual(settings["lead"]["closed"], f"{self.top}/slots/CLOSED")
        self.assertEqual(settings["lead"]["closed_for_work"], f"{self.top}/slots/CLOSED-FOR-WORK")
        self.assertNotIn("rules", settings["lead"])
        alarm = {"mark": f"{self.top}/memory-round", "round_seconds": 20}
        self.assertEqual(settings["alarm"], alarm)
        (mark,) = [row["mark"] for row in settings["programs"] if row["name"] == "memory alarm"]
        self.assertEqual(mark, alarm["mark"])
        self.assertEqual(settings["paths"]["refusals"], f"{self.config}/refusals.log")
        self.assertEqual(settings["paths"]["worktrees"], f"{self.home}/.t3/worktrees/shop")
        gauge = ["python3", "-B", str(self.gauge), "--json", "--folder", settings["checkout"]]
        self.assertEqual(settings["threads"]["gauge"], gauge)

    def test_no_text_orders_a_report_to_the_user_after_an_event(self):
        """Only an ask, damage, an answer and the report of the day reach the user unasked."""
        order = re.compile(
            r"(?i)in at most \w+ (short )?lines|say so (in one|each time)|^report in"
            r"|(tell|show)s? the user (that|which|what (repeated|happened)|its|the list|in)\b",
            re.MULTILINE,
        )
        for old in (
            "Report in at most five short lines, with numbers.",
            "When all goes on, say so in one short line.",
            "review it and tell the user that it waits",
            "run loop/garbage.py and show the user its list",
        ):
            self.assertRegex(old, order)
        places = [*(FACTORY / "orchestrator/templates").iterdir()]
        places += [FACTORY / f"orchestrator/{name}.md" for name in ("rules", "improve")]
        places += [FACTORY / "AGENTS.md", FACTORY / "delegation/research.md"]
        for folder in ("loop", "pulse", "delegation"):
            files = (FACTORY / folder).glob("*.py")
            places += [path for path in files if not path.name.startswith("test_")]
        for path in places:
            with self.subTest(path=path.name):
                self.assertEqual([one[0] for one in order.finditer(path.read_text())], [])
        hourly = (FACTORY / "orchestrator/templates/hourly.md").read_text()
        self.assertIn("one line into {goal.md} and nothing to the user", hourly)
        self.assertIn("`python3 -B {inbox.py} mine {project.toml}`", hourly)

    def test_the_hourly_command_names_a_checkout_with_a_space_as_one_word(self):
        checkout = self.repository("shop", place=self.top / "two words")
        self.assertEqual(self.new(checkout)[0], 0)
        text = (self.home / ".shoestring/two-words/lead/prompts/hourly.md").read_text()
        command = re.search(r"`(t3 thread list [^`]+)`", text)[1]
        words = ["t3", "thread", "list", "--project", str(checkout)]
        self.assertEqual(shlex.split(command), words)

    def test_t3_code_may_keep_its_worktrees_elsewhere(self):
        code, said = self.new(self.repository(), T3CODE_HOME="~/other")
        self.assertEqual(code, 0, said)
        settings = tomllib.loads((self.home / ".shoestring/shop/project.toml").read_text())
        self.assertEqual(settings["paths"]["worktrees"], f"{self.home}/other/worktrees/shop")

    def test_each_subscription_has_a_lane(self):
        for name, text, leads in (
            ("two", SUBSCRIPTIONS, ["claudeAgent", "codex"]),
            ("one", SUBSCRIPTIONS.split("\n\n")[1], ["codex"]),
        ):
            with self.subTest(name):
                (self.config / "delegation.toml").write_text(text)
                settings = tomllib.loads(self.project(name).file.read_text())
                lanes = [lane for lane in settings["lanes"] if lane["kind"] == "workers"]
                self.assertEqual([lane["fuel"] for lane in lanes], leads)
                for lane, worker in zip(lanes, ("claudeWorker", "codexWorker")[-len(leads) :]):
                    self.assertEqual(lane["instances"], [worker, lane["fuel"]])
                kinds = [lane["kind"] for lane in settings["lanes"][len(leads) :]]
                self.assertEqual(kinds, ["merge", "programs"])
                self.assertFalse(settings.keys() & {"dot", "machines"})
                self.assertNotIn("release", settings["train"])


class ListOfProjects(New):
    """The settings of the machine hold every project, also one that ended."""

    def test_the_first_project_stands_behind_the_queue(self):
        project = self.project()
        self.assertEqual(
            tomllib.loads(self.list.read_text()),
            {
                "queue": {"folder": f"{self.top}/slots", "slots": 6},
                "projects": [
                    {
                        "name": "shop",
                        "checkout": str(project.checkout),
                        "slots": 0,
                        "settings": str(project.file),
                    }
                ],
            },
        )

    def test_comments_and_other_projects_stay(self):
        for end in ("", "\n"):
            with self.subTest(end=end):
                name = f"shop{len(end)}"
                old = f'[[projects]] # mine\nname = "old"\ncheckout = "/old"\n\n[queue]\nfolder = "/q"\nslots = 6{end}'
                self.list.write_text(old)
                self.project(name)
                text = self.list.read_text()
                self.assertTrue(text.startswith(old))
                names = [row["name"] for row in tomllib.loads(text)["projects"]]
                self.assertEqual(names, ["old", name])
                self.assertEqual(tomllib.loads(text)["queue"], {"folder": "/q", "slots": 6})

    def test_a_list_that_cannot_take_the_project_is_refused(self):
        checkout = self.repository()
        queue = QUEUE.format(self.top)
        for text in (f"projects = []\n{queue}", f'{queue}[[projects]]\nname = "x"\n'):
            with self.subTest(text):
                self.list.write_text(text)
                self.refused(checkout, "cannot add to the list", self.list)

    def test_an_entry_without_the_settings_of_the_project_is_refused(self):
        checkout = self.repository()
        for more, named in (
            ("", "(none)"),
            ('settings = "/old/project.toml"\n', "/old/project.toml"),
        ):
            with self.subTest(named):
                text = QUEUE.format(self.top)
                text += f'[[projects]]\nname = "x"\ncheckout = "{checkout}"\nslots = 2\n{more}'
                self.list.write_text(text)
                self.refused(checkout, named, "Restore the original state folder")
                self.assertEqual(self.list.read_text(), text)

    def test_the_build_queue_reads_the_list_with_a_new_project(self):
        """A list that the queue refuses would stop the builds of every project."""
        program = FACTORY / "machine/shares.py"
        self.list.write_text(program.with_name("machine.toml").read_text())
        self.project()
        code = "import runpy, sys; runpy.run_path(sys.argv[1])['read'](sys.argv[2])"
        done = subprocess.run(
            [sys.executable, "-B", "-c", code, program, self.list],
            env=self.environment({}), capture_output=True, text=True, check=False,
        )  # fmt: skip
        self.assertEqual(done.returncode, 0, done.stderr)

    def test_the_factory_itself_becomes_a_project_with_the_name_that_the_list_has(self):
        """The programs run from its checkout, and its entry was written before its settings."""
        checkout = self.repository("shoestring", place=self.factory)
        file = self.home / ".shoestring/shoestring/project.toml"
        text = QUEUE.format(self.top)
        text += f'[[projects]]\nname = "factory"\ncheckout = "{checkout}"\nslots = 1\n'
        text += f'settings = "{file}"\n'
        self.list.write_text(text)
        code, said = self.call("new-project.py", checkout)
        self.assertEqual((code, "factory, as the list says" in said), (1, True), said)
        code, said = self.new(
            checkout, "--fresh", check="grep -q Checks .github/workflows/checks.yml"
        )
        self.assertEqual(code, 0, said)
        self.assertIn("The name of the project here is factory, as the list says.\n", said)
        self.assertEqual(self.list.read_text(), text)
        self.assertEqual(tomllib.loads(file.read_text())["checkout"], str(checkout))
        self.assertEqual(self.git(checkout, "status", "--porcelain"), "")
        self.assertIn("stays as it is", self.new(checkout)[1])
        project = Project(self, "shoestring", checkout)
        for call in ("t3 thread", "gh run", "gh pr"):
            project.says(call, [])
        code, said = project.check()
        self.assertEqual(code, 1, said)
        self.assertIn("check.patch", said)
        (project.work / "check.patch").write_text(
            "--- a/.github/workflows/checks.yml\n+++ b/.github/workflows/checks.yml\n"
            "@@ -1,2 +1,2 @@\n-name: Checks\n+name: Broken\n on: push\n"
        )
        code, said = project.check()
        self.assertEqual(code, 0, said)

    def test_settings_that_another_project_has_already_are_never_taken(self):
        """The entry counts, also while its settings file is not there."""
        file = self.home / ".shoestring/shop/project.toml"
        text = QUEUE.format(self.top)
        text += f'[[projects]]\nname = "x"\ncheckout = "/old"\nslots = 0\nsettings = "{file}"\n'
        self.list.write_text(text)
        checkout = self.repository("shop", place=self.top / "new/shop")
        self.assertEqual(self.new(checkout)[0], 0)
        self.assertEqual(tomllib.loads(self.list.read_text())["projects"][1]["name"], "new-shop")
        self.assertFalse(file.exists())
        # A project that is there keeps its name. What a person wrote against it is refused.
        text = text.replace(str(file), str(file.parent.with_name("new-shop") / "project.toml"))
        self.list.write_text(text)
        self.refused(checkout, "for /old. One settings file belongs to one project")
        self.list.write_text(text.replace('"x"', '"new-shop"').replace("settings", "note"))
        self.refused(checkout, "has the name new-shop for /old")

    def together(self, *checkouts):
        """Add projects at the same time. Each call stands in its question to GitHub until all do."""
        here = self.top / "here"
        here.unlink(missing_ok=True)
        (self.top / "bin/gh").write_text(f"""#!/bin/sh
echo here >> {here}
while [ "$(wc -l < {here})" -lt {len(checkouts)} ]; do sleep 0.02; done
echo '{{"visibility": "PRIVATE"}}'
""")
        with concurrent.futures.ThreadPoolExecutor() as pool:
            found = list(pool.map(self.new, checkouts))
        self.assertFalse([*self.home.glob(".shoestring/.new-*")])
        rows = tomllib.loads(self.list.read_text()).get("projects", [])
        for row in rows:
            self.assertTrue(self.top.joinpath(row["settings"]).is_file(), row)
        return found, rows

    def test_projects_that_come_at_the_same_time_all_stand_in_the_list(self):
        names = [f"shop{number}" for number in range(5)]
        found, rows = self.together(*map(self.repository, names))
        self.assertEqual([code for code, _ in found], [0] * 5, found)
        self.assertEqual(sorted(row["name"] for row in rows), names)

    def test_two_that_want_one_name_at_the_same_time_do_not_both_get_it(self):
        places = [self.top / f"a/{name}" for name in ("one_repo", "one-repo")]
        for place in places:
            self.repository(place.name, place=place)
        found, rows = self.together(*places)
        self.assertEqual([code for code, _ in found], [0, 0], found)
        self.assertEqual({row["name"] for row in rows}, {"one-repo", "a-one-repo"})
        for row in rows:
            settings = tomllib.loads(self.top.joinpath(row["settings"]).read_text())
            self.assertEqual(settings["checkout"], row["checkout"])

    def test_one_project_that_two_calls_add_stands_there_once(self):
        shop = self.repository()
        found, rows = self.together(shop, shop)
        self.assertEqual([code for code, _ in found], [0, 0], found)
        self.assertEqual(len(rows), 1)
        self.assertEqual(sum("stays as it is" in said for _, said in found), 1)

    def test_a_change_of_the_list_by_another_program_is_waited_for(self):
        """The setup and the queue hold the same lock from their reading to their writing."""
        checkout, lock = self.repository(), self.list.with_name("machine.toml.new")
        with lock.open("a") as held, concurrent.futures.ThreadPoolExecutor() as pool:
            fcntl.flock(held, fcntl.LOCK_EX)
            call = pool.submit(self.new, checkout)
            with self.assertRaises(TimeoutError):
                call.result(2)
            text = self.list.read_text() + '\n[[projects]]\nname = "x"\ncheckout = "/x"\n'
            self.list.write_text(text)
            lock.unlink()
            fcntl.flock(held, fcntl.LOCK_UN)
            self.assertEqual(call.result()[0], 0)
        self.assertTrue(self.list.read_text().startswith(text))
        self.assertEqual(len(tomllib.loads(self.list.read_text())["projects"]), 2)

    def test_the_variable_names_another_list(self):
        away, before = self.top / "machine.toml", self.list.read_text()
        away.write_text(f"{before}\n[alarm]\nround_seconds = 20\n")
        code, said = self.new(self.repository(), FACTORY_MACHINE=str(away))
        self.assertEqual((code, self.list.read_text()), (0, before), said)
        self.assertEqual(tomllib.loads(away.read_text())["projects"][0]["name"], "shop")
        settings = tomllib.loads((self.home / ".shoestring/shop/project.toml").read_text())
        self.assertEqual(settings["alarm"]["round_seconds"], 20)

    def test_the_name_fits_the_form_of_the_list(self):
        checkout = self.repository("My_Shop.of-long-Wooden-things")
        self.assertEqual(self.new(checkout)[0], 0)
        name = tomllib.loads(self.list.read_text())["projects"][0]["name"]
        self.assertEqual(name, "my-shop-of-long-wood")


class Broken(New):
    """An exit at any write leaves nothing that the next call does not finish or clean."""

    def home_of(self, number):
        """Make one more home as the setup leaves it."""
        home = self.top / f"homes/{number}"
        config = home / ".config/shoestring"
        config.mkdir(parents=True)
        for path in self.config.iterdir():
            (config / path.name).write_text(path.read_text())
        return home

    def broken(self, checkout, number):
        """End a call at its step `number`, call again and return whether it came so far."""
        home = self.home_of(number)
        listed = home / ".config/shoestring/machine.toml"
        words = [self.factory / "orchestrator/new-project.py", checkout, "--check", "true"]
        first = subprocess.run(
            [sys.executable, "-B", "-c", CRASH, str(number), *words],
            env=self.environment({"HOME": str(home)}), capture_output=True, text=True, check=False,
        )  # fmt: skip
        self.assertIn(first.returncode, (0, 9), first.stderr)
        # Nobody ever reads half a list.
        tomllib.loads(listed.read_text())
        code, said = self.new(checkout, HOME=str(home))
        self.assertEqual(code, 0, f"{number}: {said}")
        self.assertEqual(self.found(home), self.whole, number)
        return first.returncode == 9

    def found(self, home):
        """Return the text of each file of a home, with one name for the home."""
        paths = [path for path in home.rglob("*") if path.is_file()]
        return {str(p.relative_to(home)): p.read_text().replace(str(home), "~") for p in paths}

    def test_an_exit_at_any_write_is_repaired_by_the_next_call(self):
        checkout, home = self.repository(), self.home_of("whole")
        self.assertEqual(self.new(checkout, HOME=str(home))[0], 0)
        self.whole = self.found(home)
        self.assertIn(".shoestring/shop/owner.json", self.whole)
        with concurrent.futures.ThreadPoolExecutor(6) as pool:
            steps = list(pool.map(lambda number: self.broken(checkout, number), range(1, 46)))
        self.assertGreater(sum(steps), 25)
        self.assertFalse(steps[-1], "there are more writes than this test breaks")

    def test_a_prompt_that_is_empty_or_old_is_written_again(self):
        project = self.project()
        file = project.lead / "continue.md"
        whole = file.read_text()
        for text in ("", whole[:40], None):
            file.unlink()
            if text is not None:
                file.write_text(text)
            self.assertEqual(self.new(project.checkout)[0], 0)
            self.assertEqual(file.read_text(), whole)

    def test_a_project_with_a_name_like_a_new_folder_stays(self):
        first = self.repository(".new-client")
        self.assertEqual(self.new(first)[0], 0)
        state = Path(tomllib.loads(self.list.read_text())["projects"][0]["settings"]).parent
        before = self.files(state)
        self.project("client")
        self.project("bakery")
        self.assertTrue(before)
        self.assertEqual(self.files(state), before)

    def test_only_what_this_very_project_left_is_cleaned(self):
        states = self.home / ".shoestring"
        for name in (".new-shop", ".new-bakery"):
            (states / name).mkdir(parents=True)
            (states / name / "note.md").write_text("half")
        self.project("shop")
        self.assertFalse((states / ".new-shop").exists() or (states / "shop/note.md").exists())
        self.assertEqual((states / ".new-bakery/note.md").read_text(), "half")


class Private(New):
    """The filter of a new project, used by the real hand-over on real commits."""

    def judge(self, project, checkout):
        """Return whether handover.py takes the last commit of a checkout."""
        code = (
            "import sys; from pathlib import Path; import handover\n"
            "handover.nothing_private(Path(sys.argv.pop()), 'trunk')\n"
        )
        done = subprocess.run(
            [sys.executable, "-B", "-c", code, "--settings", project.file, checkout],
            env=self.environment({"PYTHONPATH": f"{self.factory}/loop"}),
            capture_output=True, text=True, check=False,
        )  # fmt: skip
        self.assertEqual("private words" in done.stderr, done.returncode == 1, done.stderr)
        return done.returncode == 0

    def test_what_names_this_mac_or_its_people_never_leaves_it(self):
        self.git(self.home, "config", "--global", "user.name", "Maria Beispiel")
        self.git(self.home, "config", "--global", "user.email", "maria@laden")
        project = self.project()
        words = (project.state / "private.txt").read_text()
        for word in (self.home, getpass.getuser(), "Maria Beispiel", "maria@laden"):
            self.assertIn(f"\n{word}\n", words)
        with (project.state / "private.txt").open("a") as out:
            out.write("Kunde Muster\n")
        checkout = project.checkout
        for text, good in {
            "a plain line": True, "a thumbnail of the jobs": True,
            f"see {self.home}/x": False, f"for {getpass.getuser()}": False,
            "ask maria beispiel": False, "maria@laden": False, "for Kunde  Muster": False,
            "/Volumes/TestOnly/Customer/notes.md": False, "as Job 2 says": False,
            "in .shoestring/shop": False,
        }.items():  # fmt: skip
            with self.subTest(text):
                self.git(checkout, "switch", "-qC", "job-1-x", "origin/trunk")
                self.git(checkout, "commit", "-q", "--allow-empty", "-m", f"Add\n\n{text}")
                self.assertEqual(self.judge(project, checkout), good, "in the message")
                self.git(checkout, "reset", "-q", "--hard", "origin/trunk")
                (checkout / "new.txt").write_text(f"{text}\n")
                self.git(checkout, "add", ".")
                self.git(checkout, "commit", "-qm", "Add")
                self.assertEqual(self.judge(project, checkout), good, "in a file")

    def test_a_name_that_github_shows_anyway_is_no_private_word(self):
        self.git(self.home, "config", "--global", "user.name", "Made-Up")
        address = "1+made-up@users.noreply.github.com"
        self.git(self.home, "config", "--global", "user.email", address)
        words = (self.project().state / "private.txt").read_text().lower()
        self.assertNotIn("made-up", words)


class Session(unittest.TestCase):
    """What a session finds in the folder of the factory."""

    def test_the_folder_sets_the_limits_that_the_rules_ask_for_and_nothing_else(self):
        ten_days = "864000000"
        self.assertEqual(
            json.loads((FACTORY / ".claude/settings.json").read_text()),
            {
                "autoCompactWindow": 250000,
                "env": {
                    "BASH_DEFAULT_BACKGROUND_TIMEOUT_MS": ten_days,
                    "BASH_MAX_TIMEOUT_MS": ten_days,
                },
            },
        )
        self.assertIn(
            f"It must be {ten_days} ms or more.", (FACTORY / "orchestrator/rules.md").read_text()
        )

    def test_what_a_session_leaves_in_the_folder_is_never_committed(self):
        names = [
            f".claude/{name}.json" for name in ("settings.local", "scheduled_tasks", "settings")
        ]
        asked = ["git", "-C", str(FACTORY), "check-ignore", "--no-index", *names]
        done = subprocess.run(asked, capture_output=True, text=True, check=False)
        self.assertEqual(done.stdout.split(), names[:2], done.stderr)


class Grants(Mac):
    def test_only_the_word_true_allows_merges(self):
        note = self.top / "grants.md"
        for text, allowed in {
            "merge = false": False, "merge = true": True, "merge=TRUE": True, "Merge = yes": False,
            "merge = true, but ask": False, "merge =": False, "merge = true\nmerge = false": False,
            "# merge = false": True, "He may merge = no": True, "": True,
        }.items():  # fmt: skip
            with self.subTest(text):
                note.write_text(f"# Notes\n{text}\n")
                self.assertEqual(grants.merges(self.top), allowed)

    def test_a_project_of_the_kit_needs_the_word_itself(self):
        """Without a mark of the kit a note without the word allows it, as before the kit."""
        lead = self.project().lead
        for text, allowed in {
            "merge = true": True, "merge = false": False, "# merge = true": False, "": False,
            "merge = true\nmerge = false": False, "You may merge": False,
        }.items():  # fmt: skip
            with self.subTest(text):
                (lead / "grants.md").write_text(f"# Notes\n{text}\n")
                self.assertEqual((grants.merges(lead), grants.advises(lead)), (allowed,) * 2)

    def test_a_new_project_only_prepares(self):
        self.assertFalse(grants.merges(self.project().lead))

    def test_a_note_that_is_missing_is_an_error(self):
        with self.assertRaises(FileNotFoundError):
            grants.merges(self.top)


if __name__ == "__main__":
    unittest.main()
