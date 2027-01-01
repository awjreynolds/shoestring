"""A program that is killed after any of its writes leaves whole files, and the next start goes on."""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from stand_in import PLAN, DispatchProject, World, dispatch_home
from stops import Run, each_stop

ROOT = Path(__file__).resolve().parent
ONE_ROUND = """import glob, os, shutil, sys, time, types
shutil.disk_usage = lambda place: types.SimpleNamespace(free=2**40)
real = time.sleep
def asked(seconds):
    rows = open({journals!r} + f"/{{os.getpid()}}.txt", "a")
    print("stop", file=rows)
    rows.close()
    real(0)
time.sleep = asked
"""
FINISH = "python3 -B checkout.py finish"


def whole(folder):
    """Read each table. Half of one is no JSON."""
    for path in folder.rglob("*.json"):
        json.loads(path.read_text())


class Loop(unittest.TestCase):
    def setUp(self):
        self.top = Path(self.enterContext(tempfile.TemporaryDirectory(prefix="stops-"))).resolve()

    def project(self, name):
        project = DispatchProject(self.top / name)
        self.addCleanup(project.end)
        return project

    def once(self, project, program, check, *words):
        """Return the run of a program that somebody asks to end after its first round."""
        named = "--settings", str(project.settings)
        before = ONE_ROUND.format(journals=str(project.lead / "rounds"))
        command = [str(ROOT / "loop" / program), *named, *words]
        return Run(project.top, command, project.environment({}), check, before)

    def test_the_dispatcher_loses_no_entry_and_starts_no_job_twice(self):
        def prepare(name):
            one = self.project(name)
            dispatch_home(one.top)
            one.queue({})
            one.enters({"3": '{"threadId": "t3"}', "5": "exit 1: no"})
            (one.state / "fuel.json").write_text(json.dumps(PLAN | {"build": "none"}))

            def check():
                whole(one.state)
                self.assertEqual(one.started()["3"], '{"threadId": "t3"}')
                self.assertEqual(one.round(), ("", ""))
                self.assertNotIn("error", (one.state / "dispatch.log").read_text())
                rows, entries = one.goal.read_text().splitlines(), one.started()
                self.assertEqual([row for row in rows if not row.startswith("- NEEDS LEAD ")], [])
                self.assertTrue(any("NEEDS LEAD fuel: " in row for row in rows))
                self.assertTrue(any("of Job 5 is uncertain" in row for row in rows))
                self.assertEqual(entries["5"], "uncertain: exit 1: no")
                if entries["7"] == '{"threadId": "t7"}':
                    self.assertEqual(len(one.starts()), 1)
                else:
                    self.assertLessEqual(len(one.starts()), 1)
                    self.assertTrue(entries["7"].startswith("uncertain: T3 was asked at "))
                    self.assertTrue(any("of Job 7 is uncertain" in row for row in rows))
                self.assertEqual(json.loads((one.state / "fuel.json").read_text()), PLAN)

            return self.once(one, "dispatch.py", check)

        each_stop(self, prepare, least=20)

    def test_a_request_to_end_goes_on_after_a_stop(self):
        def prepare(name):
            one = self.project(name)
            child = one.real()

            def check():
                code, out, error = one.call("rounds.py", "stop")
                self.assertEqual((code, error), (0, ""), out)
                self.assertTrue(out.endswith("No program of the loop lives\n"), out)
                self.assertEqual((child.wait(timeout=20), child.communicate()), (0, ("", "")))
                self.assertEqual(list((one.lead / "rounds").iterdir()), [])

            command = [str(ROOT / "loop/rounds.py"), "--settings", str(one.settings), "stop"]
            return Run(one.top, command, one.environment({}), check)

        each_stop(self, prepare, least=3)

    def test_a_program_that_is_killed_at_its_start_or_end_starts_again(self):
        def prepare(name):
            one = self.project(name)

            def check():
                self.assertEqual(one.call("rounds.py"), (0, "No program of the loop lives\n", ""))
                left = set(one.lead.glob("rounds/*"))
                self.assertEqual(one.round(), ("", ""))
                self.assertEqual(left & set(one.lead.glob("rounds/*")), set())

            return self.once(one, "dispatch.py", check)

        each_stop(self, prepare, least=8)


class Update(World):
    def setUp(self):
        super().setUp()
        self.publish("0.2.0", "News.", loop__new_py="1\n")
        self.commit_of = self.git("rev-parse", "v0.2.0^{commit}", where=self.source)
        self.model = self.factory

    def prepare(self, name, words, check):
        """Return the run of update.py in a copy of the factory with a home of its own."""
        top = self.top / "runs" / name
        shutil.copytree(self.model, top / "factory", symlinks=True)
        shutil.copytree(self.list.parent, top / ".config/shoestring-factory")
        environment = self.environment(HOME=str(top))
        command = [str(top / "factory/update.py"), *words]

        def call(program, *more):
            """Return the code and both outputs of a program of this copy."""
            run = Run(top, [str(top / "factory" / program), *more], environment, None)
            command = [sys.executable, "-B", *run.command]
            return self.said(command, run)

        return Run(top, command, environment, lambda: check(top, call))

    def said(self, command, run):
        done = subprocess.run(
            command, cwd=run.folder, env=run.environment, capture_output=True, text=True,
            timeout=60, check=False,
        )  # fmt: skip
        return done.returncode, done.stdout, done.stderr

    def finished(self, call):
        """End a move that broke off, as the next start says it. Return the version then."""
        code, out, error = call("update.py", "check")
        if code:
            self.assertIn(FINISH, error)
            self.assertEqual(call("start.py")[0], 1)
            self.assertEqual(call("checkout.py", "finish")[::2], (0, ""))
            code, out, error = call("update.py", "check")
        self.assertEqual((code, error), (0, ""))
        return json.loads(out)["local"]

    def test_an_update_goes_on_and_keeps_the_way_back(self):
        words = "apply", "v0.2.0", self.commit_of

        def check(top, call):
            if self.finished(call) == "0.1.0":
                self.assertEqual(call("update.py", *words)[::2], (0, ""))
            self.assertEqual((top / "factory/VERSION").read_text(), "0.2.0\n")
            self.assertEqual(self.git("status", "--porcelain", where=top / "factory"), "")
            self.assertEqual(call("update.py", "back")[::2], (0, ""))
            self.assertEqual((top / "factory/VERSION").read_text(), "0.1.0\n")

        each_stop(self, lambda name: self.prepare(name, words, check), least=4)

    def test_the_way_back_goes_on(self):
        code, _, error = self.call("update.py", "apply", "v0.2.0", self.commit_of)
        self.assertEqual((code, error), (0, ""))

        def check(top, call):
            if self.finished(call) == "0.2.0":
                self.assertEqual(call("update.py", "back")[::2], (0, ""))
            self.assertEqual((top / "factory/VERSION").read_text(), "0.1.0\n")
            self.assertEqual(self.git("status", "--porcelain", where=top / "factory"), "")
            self.assertIn("nothing to go back", call("update.py", "back")[2])

        each_stop(self, lambda name: self.prepare(name, ("back",), check), least=4)

    def test_a_no_to_a_version_is_the_old_one_or_the_new_one(self):
        self.list.with_name("update-dismissed").write_text("v0.1.5\n")

        def check(top, call):
            mark = top / ".config/shoestring-factory/update-dismissed"
            self.assertIn(mark.read_text(), ("v0.1.5\n", "v0.2.0\n"))
            self.assertEqual(call("update.py", "check")[::2], (0, ""))
            self.assertEqual(call("update.py", "dismiss", "v0.2.0")[::2], (0, ""))
            self.assertEqual(json.loads(call("update.py", "check")[1])["status"], "dismissed")
            self.assertEqual(sorted(os.listdir(mark.parent)), ["update-dismissed"])

        each_stop(self, lambda name: self.prepare(name, ("dismiss", "v0.2.0"), check), least=2)


class Watch(unittest.TestCase):
    """The watch itself: it sees the moment in which a bare write has lost the text."""

    def test_a_bare_write_is_caught_and_a_whole_one_is_not(self):
        texts = {
            "write_text": "path.write_text('new')",
            "open": "out = open(path, 'w'); out.write('new'); out.close()",
            "dump": "import json\nwith path.open('w') as out: json.dump('new', out)",
            "copy": "import shutil; shutil.copyfile(path.with_name('other'), path)",
            "helper": "import safe_write; safe_write.replace(path, 'new')",
        }
        for name, text in texts.items():
            with self.subTest(name), tempfile.TemporaryDirectory() as folder:
                found = self.kept(Path(folder), text)
                self.assertEqual("" in found, name != "helper", found)

    def kept(self, top, text):
        """Return each text that a file has after a stop of a program."""
        found = []

        def prepare(name):
            folder = top / name
            folder.mkdir()
            (folder / "state").write_text("old")
            (folder / "other").write_text("new")
            first = f"import sys, pathlib\nsys.path.insert(0, {str(ROOT)!r})\n"
            program = top / f"{name}.py"
            program.write_text(f"{first}path = pathlib.Path('state')\n{text}\n")
            check = lambda: found.append((folder / "state").read_text())
            return Run(folder, [str(program)], dict(os.environ), check)

        each_stop(self, prepare, least=2)
        return found


if __name__ == "__main__":
    unittest.main()
