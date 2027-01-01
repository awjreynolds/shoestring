"""Whether an orchestrator can start: each thing that can be missing gives its own line NO."""

import json
import os
import re
import shlex
import shutil
import subprocess
import tomllib
import unittest

from stand_ins import FACTORY, INIT, PROGRAMS, STAND_IN, Mac, Project

# A check that notices the planted fault without the start of another Python.
QUICK = "grep -q 10 price.py"


class Start(Mac):
    def no(self, *texts):
        """Exactly one line says NO, and no program may be started."""
        code, said = self.shop.check()
        bad = [row for row in said.splitlines() if row.startswith("NO ")]
        self.assertEqual((code, len(bad)), (1, 1), said)
        for text in texts:
            self.assertIn(str(text), bad[0])
        self.assertNotIn("START", said)
        self.assertNotIn("Traceback", said)

    def hook(self, body, folder="hooks"):
        """Commit a hook at a relative core.hooksPath. Return it."""
        checkout = self.shop.checkout
        hook = checkout / folder / "pre-push"
        hook.parent.mkdir(exist_ok=True)
        hook.write_text(f"#!/bin/sh\n{body}\n")
        hook.chmod(0o755)
        self.git(checkout, "config", "core.hooksPath", folder)
        self.git(checkout, "add", folder)
        self.git(checkout, "commit", "-qm", "Add a push hook")
        self.git(checkout, "update-ref", "refs/remotes/origin/trunk", "HEAD")
        return hook


class Fault(Start):
    def setUp(self):
        super().setUp()
        checkout = self.repository()
        (checkout / "price.py").write_text("price = 10\n")
        (checkout / "test_price.py").write_text(
            "import unittest, price\n"
            "class Price(unittest.TestCase):\n"
            "    def test_price(self): self.assertEqual(price.price, 10)\n"
        )
        self.git(checkout, "add", ".")
        self.git(checkout, "commit", "-qm", "Test the price")
        self.git(checkout, "update-ref", "refs/remotes/origin/trunk", "HEAD")
        code, said = self.new(checkout)
        self.assertEqual(code, 0, said)
        self.shop = Project(self, "shop")
        self.shop.says("t3 thread", [])
        self.settings = self.shop.file.read_text()
        self.patch = self.shop.work / "check.patch"
        self.patch.write_text(
            "--- a/price.py\n+++ b/price.py\n@@ -1 +1 @@\n-price = 10\n+price = 0\n"
        )
        self.ran = self.top / "ran"

    def set_check(self, words):
        self.shop.file.write_text(self.settings.replace('"true"]', f'"{words}"]'))

    def ready(self):
        code, said = self.shop.check()
        self.assertEqual(code, 0, said)
        self.assertIn("START ", said)
        return said

    def test_true(self):
        self.no("does not notice a broken behaviour", "true", "REQUIRED CHECKS GREEN")

    def test_zero_tests(self):
        self.set_check("python3 -m unittest discover -p missing.py || true")
        self.no("does not notice a broken behaviour", "missing.py", "Ran 0 tests")

    def test_only_repeat_the_fault_for_a_new_command_or_patch(self):
        shop = self.shop
        before = self.git(shop.checkout, "worktree", "list")
        (shop.checkout / "AGENTS.md").write_text("my edit\n")
        command = f"echo $BASE $(cat price.py) >> {self.ran}; python3 -m unittest"
        self.set_check(command)
        self.ready()
        self.ready()
        self.set_check(command + " test_price")
        self.ready()
        self.patch.write_text(self.patch.read_text().replace("+price = 0", "+price = 1"))
        self.ready()
        self.assertEqual(
            self.ran.read_text().splitlines(),
            [f"origin/trunk price = {price}" for price in (0, 10, 10, 0, 10, 1, 10)],
        )
        self.assertEqual((shop.checkout / "AGENTS.md").read_text(), "my edit\n")
        self.assertEqual(self.git(shop.checkout, "worktree", "list"), before)
        self.git(shop.checkout, "update-ref", "refs/remotes/origin/trunk", "HEAD^")
        self.no("check.patch", "does not apply", "origin/trunk")
        self.patch.unlink()
        self.no("check.patch")

    def test_red_twice_proves_nothing(self):
        self.set_check(f"cat price.py >> {self.ran}; echo FAIL setup; exit 1")
        self.no("FAIL setup")
        self.no("FAIL setup")
        self.assertEqual(self.ran.read_text(), "price = 0\nprice = 10\n" * 2)
        self.patch.write_text(self.patch.read_text().replace("-price = 10", "-price = 9"))
        self.no("check.patch", "does not apply", "origin/trunk")
        self.patch.unlink()
        self.no("check.patch")

    def test_a_changed_commit_is_not_a_failed_test(self):
        self.set_check("if grep -q '= 0' price.py; then git reset --soft HEAD^; fi")
        self.no("changed the commit")

    def test_a_command_changed_during_the_check_needs_its_own_proof(self):
        saved = self.top / "original"
        saved.write_text(self.settings)
        self.set_check(f"cp {saved} {self.shop.file}; python3 -m unittest")
        self.no("changed during the check")
        self.no("does not notice a broken behaviour", "true")

    def test_a_relative_push_hook_is_found_in_the_worktree_of_the_check(self):
        self.set_check("touch prepared; python3 -m unittest")
        self.hook(f"pwd >> {self.ran}; test -f prepared || exit 1; echo no list; exit 1")
        self.no("the push hook", "no list")
        tree = self.ran.read_text().strip()
        self.assertTrue(tree.endswith("/tree"), tree)
        self.assertNotEqual(tree, str(self.shop.checkout))
        self.hook(f"test -f prepared && echo green >> {self.ran}")
        self.ready()
        self.assertTrue(self.ran.read_text().endswith("green\n"))

    def test_a_push_hook_that_refuses(self):
        self.set_check(QUICK)
        self.hook("echo first; echo missing key: door >&2; exit 3")
        self.no("the push hook", "exit 3", "first | missing key: door", self.shop.file)
        self.hook("exit 1")
        self.no("the push hook", "it said nothing")

    def test_a_push_hook_reads_what_a_push_gives_it_and_nothing_is_pushed(self):
        self.set_check(QUICK)
        checkout, remote = self.shop.checkout, self.top / "remote.git"
        self.git(self.top, *INIT, "-q", "--bare", remote)
        self.git(checkout, "remote", "set-url", "--push", "origin", remote)
        self.hook(
            '{ echo "$@"; basename "$PWD"; git symbolic-ref HEAD; echo "$FACTORY_SETTINGS"; '
            f"env | grep ^GIT_ | sort; cat; }} > {self.ran}"
        )
        self.ready()
        self.assertTrue(self.ran.exists(), "the hook did not run")
        heard = self.ran.read_text()
        self.assertEqual(self.git(remote, "for-each-ref"), "")
        # A real push, as loop/handover.py does it, is the judge of what a hook is given.
        tree, branch = self.top / "again/tree", "job-0-start-check"
        self.git(checkout, "worktree", "add", "-q", "-b", branch, tree)
        head = self.git(tree, "rev-parse", "HEAD")
        subprocess.run(
            ["git", "push", "-q", "origin", f"{head}:refs/heads/{branch}"],
            cwd=tree, check=True, capture_output=True,
            env=self.environment({"FACTORY_SETTINGS": str(self.shop.file)}),
        )  # fmt: skip
        self.assertEqual(heard, self.ran.read_text())
        self.assertNotEqual(self.git(remote, "for-each-ref"), "")

    def test_a_green_push_hook_or_none_starts(self):
        self.set_check(QUICK)
        hook = self.hook("exit 0")
        self.assertIn("\nok  the push hook lets a branch pass\n", self.ready())
        self.git(self.shop.checkout, "rm", "-q", hook)
        self.git(self.shop.checkout, "commit", "-qm", "No hook")
        self.git(self.shop.checkout, "update-ref", "refs/remotes/origin/trunk", "HEAD")
        self.assertNotIn("push hook", self.ready())

    def test_without_a_patch_no_push_hook_runs_in_the_checkout(self):
        self.patch.unlink()
        (self.shop.work / "check-proof.json").unlink()
        self.hook("echo changed > price.py")
        said = self.ready()
        self.assertEqual((self.shop.checkout / "price.py").read_text(), "price = 10\n")
        self.assertIn("a pre-push hook is not tried either", said)

    def test_a_push_hook_reads_the_commit_of_its_folder(self):
        # A fetch can move the work branch while the check runs.
        self.set_check(f"{QUICK} && git update-ref refs/remotes/origin/trunk HEAD^")
        self.hook("read -r name commit rest; test $commit = $(git rev-parse HEAD)")
        self.ready()

    def test_a_push_hook_runs_on_a_branch_that_goes_away(self):
        self.set_check(QUICK)
        checkout = self.shop.checkout
        name = f"git symbolic-ref HEAD >> {self.ran} || exit 1"
        self.hook(name)
        self.git(checkout, "branch", "job-0-start-check", "HEAD^")
        self.git(checkout, "branch", "job-0-start-check-2/other", "HEAD^")
        before = self.git(checkout, "for-each-ref", "refs/heads/job-0*")
        self.ready()
        self.hook(f"{name}; exit 1")
        self.no("the push hook")
        program = self.factory / "orchestrator/check-project.py"
        text = program.read_text()
        program.write_text(text.replace("CHECK_SECONDS = 3300", "CHECK_SECONDS = 3"))
        self.hook(f"{name}; exec sleep 4")
        self.no("timed out after 3 seconds")
        self.assertEqual(self.ran.read_text(), "refs/heads/job-0-start-check-3\n" * 3)
        self.assertEqual(self.git(checkout, "for-each-ref", "refs/heads/job-0*"), before)

    def test_a_push_hook_that_is_the_check_does_not_repeat_it(self):
        command = f"cat price.py >> {self.ran}; {QUICK}"
        self.set_check(command)
        for setup in ("set -e", "set -eu", "set -euo pipefail"):
            self.hook(f"# Same as the check\n\n{setup}\n{command}")
            self.assertIn("only repeats the check", self.ready())
        self.assertEqual(self.ran.read_text(), "price = 0\n" + "price = 10\n" * 3)

    def test_a_push_hook_with_more_than_the_check_runs(self):
        self.set_check(QUICK)
        for more in ("set -e && exit 7", "set -x; exit 7"):
            self.hook(f"{more}\n{QUICK}")
            self.no("the push hook", "exit 7")

    def test_a_push_hook_has_no_base(self):
        command = f"{QUICK} && test -n $BASE && test $BASE = origin/trunk"
        self.set_check(command)
        self.hook(command)
        self.no("the push hook")

    def test_an_empty_check_cannot_prove_a_fault(self):
        self.shop.file.write_text(re.sub(r"(?m)^check = .*", "check = []", self.settings))
        self.no("handover.check")


class CheckProject(Start):
    def setUp(self):
        super().setUp()
        self.shop = self.project()

    def test_wrong_before_push(self):
        file = self.shop.file
        original = file.read_text()
        for value in ('"check"', '["check", 1]', "[]"):
            with self.subTest(value=value):
                file.write_text(f"before_push = {value}\n" + original)
                self.no(file, "before_push", "nonempty list of strings")
        file.write_text(original + '\n[extra]\nbefore_push = ["check"]\n')
        self.no(file, "before_push", "first table")

    def test_absent_before_push(self):
        code, said = self.shop.check()
        self.assertEqual(code, 0, said)
        self.assertEqual(said.count("before_push"), 1, said)
        self.assertIn("no before_push", said)

    def hosted_tables(self):
        return [
            "[machines]",
            'workflow = "checks.yml"',
            f"approved = {json.dumps(str(self.shop.work / 'approved.json'))}",
            "title = '(\\S+) ([0-9a-f]{40})(?: \\S+)?'",
            "run_minutes = 60",
            "main_workflows = {}",
            'needs = [{base = "trunk", suites = ["unit"], changed = ".*"}]',
            '[hosted]\nname = "x"\nsuites = {unit = 1}\n',
        ]

    def test_long_checks_need_their_program(self):
        file = self.shop.file
        original = file.read_text() + "\n".join(["", *self.hosted_tables()])
        other = ["python3", str(FACTORY / "loop/hosted.py"), "ask", "abc", "run", "lead"]
        file.write_text(
            f'{original}[[lead.children]]\nname = "asks"\ncommand = {json.dumps(other)}\n'
        )
        code, said = self.shop.check()
        self.assertEqual(code, 1, said)
        self.assertNotIn("START", said)
        lines = said.split(f"Add these lines to {file}:\n")[1].splitlines()[:3]
        added = "\n".join(line.strip() for line in lines)
        self.assertIn('hosted.py", "--settings"', added)
        file.write_text(f"{original}{added}\n")
        code, said = self.shop.check()
        self.assertEqual(code, 0, said)
        self.assertIn("START long checks: ", said)

    def test_the_lines_for_long_checks_can_always_be_pasted(self):
        file = self.shop.file
        none = re.sub(r"(?m)^\[\[lead\.children\]\]\n(?:[^\[\n].*\n|\n)*", "", file.read_text())
        none += "\n".join(["", *self.hosted_tables()])
        odd = file.with_name("shop \U0001f4e6 \x7f.toml")
        empty = none.replace("[lead]\n", "[lead]\nchildren = []\n")
        for path, text in ((odd, none), (file, empty)):
            with self.subTest(path.name):
                path.write_text(text)
                code, said = self.call("check-project.py", "--settings", path)
                self.assertEqual(code, 1, said)
                self.assertIn("take out a line `children = []`", said)
                self.assertIn("add the program inside", said)
                lines = said.split(f"Add these lines to {path}:\n")[1].splitlines()[:3]
                added = "\n".join(line.strip() for line in lines)
                pasted = tomllib.loads(text.replace("children = []\n", "") + added)
                self.assertEqual(pasted["lead"]["children"][0]["command"][-2], str(path))
                path.write_text(text.replace("children = []\n", "") + added + "\n")
                code, said = self.call("check-project.py", "--settings", path)
                self.assertEqual(code, 0, said)
                self.assertRegex(said, r"(?m)^START long checks: .* run$")

    def test_all_is_there(self):
        before = self.files(self.home)
        code, said = self.shop.check()
        self.assertEqual(code, 0, said)
        self.assertNotIn("NO ", said)
        self.assertIn("open point", said)
        self.assertIn("check.patch", said)
        head = self.git(self.shop.checkout, "rev-parse", "HEAD")
        self.assertIn(
            f"\nok  the check of the project ends with: REQUIRED CHECKS GREEN {head}\n", said
        )
        for line in (
            "T3 knows the project", "the gauge answers: a builds, b reviews",
            "the memory alarm answers", "pull requests are only prepared",
        ):  # fmt: skip
            self.assertIn(line, said)
        starts = [row for row in said.splitlines() if row.startswith("START ")]
        for name, line in zip(PROGRAMS, starts, strict=True):
            self.assertIn(f"{self.factory}/loop/{name} --settings {self.shop.file}", line)
        after = self.files(self.home)
        (log,) = self.shop.work.glob("check-project-*.log")
        self.assertIn("REQUIRED CHECKS GREEN", log.read_text())
        after.pop(str(log))
        self.assertEqual(after, before)

    def test_an_older_project_with_a_rules_page_starts(self):
        """Its settings may keep `rules` under [lead]. Nobody reads it, so nobody edits."""
        file = self.shop.file
        line = f'[lead]\nrules = "{self.top}/gone.md"\n'
        file.write_text(file.read_text().replace("[lead]\n", line))
        self.assertEqual(tomllib.loads(file.read_text())["lead"]["rules"], f"{self.top}/gone.md")
        before = file.read_bytes()
        code, said = self.shop.check()
        self.assertEqual(file.read_bytes(), before)
        self.assertEqual(code, 0, said)
        self.assertIn("START ", said)

    def test_an_older_project_without_faults_starts(self):
        (self.shop.lead / "faults.md").unlink()
        code, said = self.shop.check()
        self.assertEqual(code, 0, said)
        self.assertIn("START ", said)

    def test_failure_before_a_final_ok_keeps_the_whole_log(self):
        script = self.shop.checkout / "checks.sh"
        script.write_text("echo begin\necho FAIL alpha >&2\necho ERROR beta\necho OK\nexit 1\n")
        file = self.shop.file
        file.write_text(file.read_text().replace('"true"]', '"bash checks.sh"]'))
        self.no("FAIL alpha", "ERROR beta", self.shop.work)
        (log,) = self.shop.work.glob("check-project-*.log")
        self.assertIn("begin\nFAIL alpha\nERROR beta\nOK\n", log.read_text())
        self.assertIn("REQUIRED CHECKS RED", log.read_text())

    def told(self, *lines):
        """Return what a red check that prints these lines says between its code and its last line."""
        (self.shop.checkout / "checks.sh").write_text(
            "cat <<'END'\n" + "\n".join(lines) + "\nEND\nexit 1\n"
        )
        file = self.shop.file
        file.write_text(file.read_text().replace('"true"]', '"bash checks.sh"]'))
        code, said = self.shop.check()
        self.assertEqual(code, 1, said)
        (row,) = (row for row in said.splitlines() if row.startswith("NO "))
        found = re.search(r"exit 1: (.*) \| REQUIRED CHECKS RED", row)
        self.assertIsNotNone(found, row)
        return found[1].split(" | ")

    NOISE = (
        "..The server does not answer: error connecting to example.org",
        "FAILED (not started: no such commit) build: 0 of 1 parts passed",
        "FAILED (not started: no such branch) build: 0 of 1 parts passed",
        "ERROR: the part (2 of 3) has no result",
    )

    def test_a_failed_test_comes_before_what_programs_under_test_print(self):
        tests = (
            "FAIL: test_price (test_shop.Shop.test_price) (turn=0)",
            "ERROR: setUpModule (test_stock)",
            "FAILED tests/test_cart.py::test_empty[no item] - assert 1 == 0",
        )
        self.assertEqual(
            self.told(*self.NOISE, tests[0], *tests, "FAIL: test_late (test_shop.Shop)", "end"),
            list(tests),
        )

    def test_one_failed_test_stands_alone(self):
        test = "FAIL: test_price (test_shop.Shop.test_price)"
        self.assertEqual(self.told(*self.NOISE, test, "FAILED (failures=1)"), [test])

    def test_without_a_test_runner_the_first_three_failure_lines_are_told(self):
        self.assertEqual(self.told("begin", *self.NOISE, "end"), list(self.NOISE[:3]))

    def test_an_error_with_a_word_in_brackets_is_no_failed_test(self):
        lines = ["ERROR: timeout (expected)", "FATAL: missing compiler"]
        self.assertEqual(self.told(*lines), lines)

    def test_a_test_that_cannot_be_imported_is_a_failed_test(self):
        test = "ERROR: shop.test_cart (unittest.loader._FailedTest.shop.test_cart)"
        self.assertEqual(self.told(*self.NOISE, test), [test])

    def test_a_repeated_failure_line_leaves_room_for_others(self):
        self.assertEqual(self.told(*self.NOISE[:1] * 3, *self.NOISE[1:]), list(self.NOISE[:3]))

    def test_a_program_that_does_not_answer(self):
        path = self.factory / "loop/dispatch.py"
        path.write_text("raise SystemExit('missing key: x')")
        self.no("the program dispatcher does not answer", "missing key: x")
        path.write_text("print('read /another/project.toml')")
        self.no("the program dispatcher reads another settings file")
        path.unlink()
        self.no("the program dispatcher does not answer")
        path.write_text(STAND_IN.format("dispatch.py"))
        self.assertEqual(self.shop.check()[0], 0)

    def test_the_check_of_the_project_runs_once_and_must_be_green(self):
        shop, ran = self.shop, self.top / "ran"
        text = shop.file.read_text()

        def command(words):
            self.assertEqual(text.count('project-check.py", "true"]'), 1)
            shop.file.write_text(text.replace('"true"]', f'"{words}"]'))

        command(f"echo $BASE >> {ran}; git rev-parse --show-toplevel >> {ran}; echo two tests")
        self.assertEqual(shop.check()[0], 0)
        self.assertEqual(ran.read_text(), f"origin/trunk\n{shop.checkout}\n")
        command("echo one; echo 2 tests failed; exit 4")
        self.no("`echo one; echo 2 tests failed; exit 4` ended with code 4", "2 tests failed")
        # A check that says nothing of its own needs the wrapper: a hand-over would refuse it too.
        shop.file.write_text(re.sub(r"(?m)^check = .*", 'check = ["git", "diff", "--check"]', text))
        self.no("the check of the project ends with: nothing")
        # While something else is missing the check does not run.
        ran.unlink()
        command(f"echo x >> {ran}")
        (shop.lead / "holds.md").unlink()
        self.no("missing:")
        self.assertFalse(ran.exists())

    def test_a_finish_that_goes_on_or_another_pause(self):
        pause = self.shop.work / "PAUSE"
        for text, told in (("finish\n", "(finish)"), ("", "(it is empty)")):
            pause.write_text(text)
            self.no("no job can start", pause, told)

    def test_a_finish_during_the_branch_check_prevents_start(self):
        file = self.shop.file
        pause = self.shop.work / "PAUSE"
        file.write_text(file.read_text().replace('"true"]', f'"echo finish > {pause}"]'))
        self.no("no job can start", pause)

    def test_a_completed_finish_during_the_branch_check_keeps_the_gate_closed(self):
        shop = self.shop
        shop.state_page()
        finish = self.factory / "orchestrator/finish-project.py"
        command = f"python3 -B {finish} --settings {shop.file}"
        shop.file.write_text(shop.file.read_text().replace('"true"]', f'"{command}"]'))
        code, text = shop.check()
        self.assertEqual(code, 1, text)
        self.assertNotIn("START ", text)
        self.assertIn("Finish ran during the check", text)

    def test_a_state_of_another_project_or_of_nobody(self):
        other = self.project("bakery")
        text = self.shop.file.read_text()
        self.shop.file.write_text(text.replace(str(self.shop.lead), str(other.lead)))
        before = self.files(self.home)
        (self.top / "says/calls").unlink()
        code, said = self.shop.check()
        self.assertEqual(code, 1)
        self.assertIn("holds the state of made-up/bakery", said)
        self.shop.file.write_text(text)
        (self.shop.state / "owner.json").unlink()
        code, said = self.shop.check()
        self.assertEqual(code, 1)
        self.assertIn("has no mark owner.json", said)
        self.assertFalse((self.top / "says/calls").exists())
        self.assertEqual(
            self.files(other.state),
            {k: v for k, v in before.items() if k in self.files(other.state)},
        )

    def test_a_state_of_another_clone_of_the_same_repository(self):
        mark = {"repository": "made-up/shop", "checkout": str(self.top / "second/shop")}
        (self.shop.state / "owner.json").write_text(json.dumps(mark))
        code, said = self.shop.check()
        self.assertEqual(code, 1)
        self.assertIn(f"holds the state of made-up/shop in {self.top}/second/shop", said)

    def test_the_command_that_adds_the_project_to_t3_holds_a_space(self):
        checkout = self.repository("mill", place=self.top / "two words")
        self.assertEqual(self.new(checkout)[0], 0)
        _, said = Project(self, "two-words", checkout).check()
        (line,) = [row for row in said.splitlines() if "t3 project add" in row]
        command = line.partition("): ")[2]
        self.assertEqual(shlex.split(command), ["t3", "project", "add", str(checkout)])

    def test_a_note_or_a_prompt_is_missing(self):
        names = ("lead/holds.md", "lead/prompts/daily.md", "work/briefs/rules.md", "goal.md")
        for name in (*names, "work/watch-place.json"):
            path = self.shop.state / name
            with self.subTest(name):
                text = path.read_text()
                path.unlink()
                self.no("missing:", path)
                path.write_text(text)

    def test_the_build_queue_is_missing_in_the_factory(self):
        queue = self.factory / "machine/heavy.py"
        queue.unlink()
        self.no("missing:", queue)

    def test_the_checkout_is_another_repository(self):
        url = "https://github.com/made-up/shopping.git"
        self.git(self.shop.checkout, "remote", "set-url", "origin", url)
        self.no("is not made-up/shop")

    def test_the_checkout_lies_inside_of_another_repository(self):
        shutil.rmtree(self.shop.checkout)
        self.git(self.top, *INIT, "-q")
        self.shop.checkout.mkdir()
        self.no(f"{self.shop.checkout} is no checkout of its own", f"inside of {self.top}")

    def test_a_variable_of_git_does_not_change_the_repository(self):
        other = self.repository("bakery")
        words = ("--settings", self.shop.file)
        code, said = self.call("check-project.py", *words, GIT_DIR=str(other / ".git"))
        self.assertEqual(code, 0, said)

    def test_mixed_threads_block_start(self):
        self.shop.says("t3 thread", [{"threadId": name, "projectId": name} for name in ("a", "b")])
        self.no("projectId")

    def test_t3_does_not_know_the_project(self):
        (self.top / "says/t3 thread shop.json").unlink()
        self.no("T3 does not know", f"t3 project add {self.shop.checkout}")
        self.shop.says("t3 thread", {})
        self.no("T3 does not know", "gave no list")

    def test_the_gauge_is_silent(self):
        self.gauge.write_text("raise SystemExit('no login')")
        self.no("the gauge does not answer: python3 ended with code 1: no login")
        for text in ("print('{}')", "print('half')"):
            with self.subTest(text):
                self.gauge.write_text(text)
                self.no("the answer of the gauge names nobody for the work")

    def test_fresh_mark_without_alarm_lock(self):
        self.alarm.close()
        self.no("memory alarm", "watch-memory.py start")

    def test_the_alarm_is_old_or_closed_the_builds(self):
        self.alarm_running = False
        mark = self.top / "memory-round"
        old = mark.stat().st_mtime - 60
        os.utime(mark, (old, old))
        self.no(
            "the memory alarm left its last mark",
            f"python3 -B {self.factory}/machine/watch-memory.py start",
        )
        mark.unlink()
        self.no("the memory alarm left no mark")
        mark.touch()
        (self.top / "slots/CLOSED").write_text("memory was full")
        self.no("only the user opens them: memory was full")

    def test_the_gate_for_memory_is_no_fault(self):
        (self.top / "slots/CLOSED-FOR-MEMORY").write_text("24% free")
        code, said = self.shop.check()
        self.assertEqual(code, 0, said)
        self.assertIn("ok  builds wait for memory: CLOSED-FOR-MEMORY opens by itself", said)

    def test_an_approval_without_the_grant(self):
        shutil.copy(FACTORY / "loop/merge-when-green.py", self.factory / "loop")
        approval = {"repository": "made-up/shop", "base": "trunk", "commit": "a" * 40}
        self.shop.write("approved.json", {"7": approval})
        self.no("grants.md allows no merge, but approved.json holds #7")
        (self.shop.lead / "grants.md").write_text("merge = true\n")
        self.shop.write("approved.json", {"7": "a" * 40})
        self.no("approved.json", "approve it again")
        self.shop.write("approved.json", {"7": approval})
        code, said = self.shop.check()
        self.assertEqual(code, 0, said)
        self.assertIn("grants.md allows merges", said)

    def test_an_orchestrator_leads_already(self):
        self.shop.start()
        self.no("an orchestrator leads already", "stream.py", "dispatch.py", "merge-when-green.py")

    def test_settings_that_miss_a_key(self):
        text = self.shop.file.read_text()
        self.shop.file.write_text(text.replace("closed = ", "open = "))
        code, said = self.shop.check()
        self.assertEqual(code, 1)
        self.assertIn("missing key: lead.closed", said)


if __name__ == "__main__":
    unittest.main()
