"""Two projects run from one factory at once, and neither sees or stops anything of the other."""

import json
import unittest

from stand_in import TwoProjects


class Apart(TwoProjects):
    def setUp(self):
        super().setUp()
        self.both = {"north": self.north, "south": self.south}
        self.running = {
            name: {
                "dispatch.py": one.real("dispatch.py"),
                "stream.py": one.real("stream.py", "--once"),
            }
            for name, one in self.both.items()
        }

    def numbers(self, name):
        """Return the programs of a project as start.py tells them."""
        return {str(child.pid): program for program, child in self.running[name].items()}

    def rounds_more(self, one):
        """Wait until the dispatcher and the watcher of a project did two more rounds."""
        marks = one.state / "dispatch-round", one.state / "watch-place.json"

        def times():
            return [mark.stat().st_mtime_ns if mark.exists() else None for mark in marks]

        def advanced(before):
            for child in one.children:
                if child.poll() is not None:
                    self.fail(f"{child.args} exited during a round: {child.communicate()}")
            return all(
                now is not None and now != old for now, old in zip(times(), before, strict=True)
            )

        for _ in range(2):
            before = times()
            one.until(lambda before=before: advanced(before))

    def listed(self, **more):
        code, out, error = self.call("start.py", "--json", **more)
        self.assertEqual((code, error), (0, ""))
        return {row["name"]: row for row in json.loads(out).get("projects", [])}

    def alive(self, name):
        self.assertEqual([child.poll() for child in self.running[name].values()], [None, None])
        for child in self.running[name].values():
            self.assertEqual(self.both[name].journal(child), ["listens"])

    def test_each_starts_its_own_job_once(self):
        for one in self.both.values():
            self.rounds_more(one)
        for name, one in self.both.items():
            with self.subTest(name):
                self.assertEqual(one.started(), {"7": json.dumps({"threadId": f"{name}-7"})})
                self.assertEqual(len(one.starts()), 1)
                self.assertIn(f"--title Job 7: {name} --", one.starts()[0])
                self.assertEqual(one.goal.read_text(), "")
                log = (one.state / "dispatch.log").read_text()
                self.assertIn(f"start Job 7: {name} on claudeAgent", log)
                self.assertNotIn("error", log)
                self.alive(name)

    def test_an_event_wakes_only_its_own_watcher(self):
        with self.north.goal.open("a") as out:
            out.write("- NEEDS LEAD 3: may I go on?\n")
        child = self.running["north"]["stream.py"]
        out, error = child.communicate(timeout=20)
        self.assertEqual((child.returncode, error), (0, ""))
        self.assertIn("Job 3: north, north-3\n   - NEEDS LEAD 3: may I go on?", out)
        self.assertNotIn("south", out)
        self.rounds_more(self.south)
        self.alive("south")
        self.assertNotIn("NEEDS LEAD", (self.south.state / "watch-quiet.log").read_text())

    def test_each_is_shown_with_its_own_programs(self):
        rows = self.listed()
        self.assertEqual(list(rows), ["north", "south"])
        for name, one in self.both.items():
            with self.subTest(name):
                row = rows[name]
                self.assertEqual((row["state"], row["programs"]), ("working", self.numbers(name)))
                self.assertEqual(row["page"], f"The work of {name}.")
                self.assertEqual(row["checkout"], str(one.top / "checkout"))
                code, out, error = one.call("rounds.py")
                self.assertEqual((code, error), (0, ""))
                for number, program in self.numbers(name).items():
                    self.assertIn(f"{program}, process {number}", out)
                self.assertEqual(out.count("process"), 2)

    def test_the_stop_of_one_leaves_the_other(self):
        # A file with the number of a program of the other says nothing about it.
        for number in self.numbers("south"):
            (self.north.lead / f"rounds/{number}.txt").write_text("listens\n")
        code, out, error = self.north.call("rounds.py", "stop")
        self.assertEqual((code, error), (0, ""), out)
        ended = {f"ended: {p}, process {n}" for n, p in self.numbers("north").items()}
        self.assertEqual({*out.splitlines()}, {*ended, "No program of the loop lives"})
        for child in self.running["north"].values():
            self.assertEqual((child.wait(timeout=20), child.communicate()), (0, ("", "")))
        self.rounds_more(self.south)
        self.alive("south")
        rows = self.listed()
        self.assertEqual((rows["north"]["state"], rows["north"]["programs"]), ("stopped", {}))
        self.assertEqual(rows["south"]["programs"], self.numbers("south"))

    def test_another_home_shows_only_its_own_projects(self):
        home = self.top / "another"
        folder = home / ".config/shoestring-factory"
        self.assertEqual(self.listed(HOME=str(home)), {})
        folder.mkdir(parents=True)
        self.assertEqual(self.listed(HOME=str(home)), {})
        entry = self.list.read_text().rpartition("[[projects]]")[2]
        (folder / "machine.toml").write_text(f"[[projects]]{entry}")
        rows = self.listed(HOME=str(home))
        self.assertEqual(list(rows), ["south"])
        self.assertEqual(rows["south"]["programs"], self.numbers("south"))


if __name__ == "__main__":
    unittest.main()
