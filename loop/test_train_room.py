"""The run of a merge train shares GitHub's machines with the other listed projects."""

import contextlib
import fcntl
import importlib.util
import io
import json
import os
import re
import threading
import time
import unittest
import unittest.mock

from merge_world import HERE, OWN, H, Train, m
from world import PATIENCE

runners = m.runners


class Room(Train):
    def setUp(self):
        super().setUp()
        self.listed, self.lost, self.asks = {"owner/name": [], "owner/other": []}, (), []
        old = {name: getattr(runners, name) for name in ("gh", "place", "hindrance")}
        self.addCleanup(lambda: [setattr(runners, name, value) for name, value in old.items()])
        folder = m.FOLDER
        self.addCleanup(setattr, m, "FOLDER", folder)
        m.FOLDER = self.top
        runners.gh, runners.place = self.answer, lambda: self.top / "machine.toml"
        text = (OWN / "factory.toml").read_text().replace(str(OWN / "state"), str(self.top))
        more = '[threads]\nword = "Job"\n[hosted]\nname = "long-checks"\n'
        more += "[hosted.suites]\nlong-files = 12\nbuild = 1\n"
        rows = []
        for name in ("name", "other"):
            file, place = self.top / f"{name}.toml", self.top / f"state-{name}"
            place.mkdir()
            file.write_text(text.replace("owner/name", f"owner/{name}") + more)
            rows.append(f'[[projects]]\nname = "{name}"\nsettings = "{file}"\n')
        other = self.top / "other.toml"
        paths = f'folder = "{self.top}/state-other"'
        other.write_text(other.read_text().replace(f'folder = "{self.top}"', paths))
        runners.place().write_text("".join(rows))
        self.addCleanup(setattr, m, "FILE", m.FILE)
        m.FILE = self.top / "name.toml"

    def answer(self, *words):
        self.asks.append(" ".join(words))
        repository = re.search("owner/(?:name|other)", self.asks[-1])[0]
        if words[0] == "workflow" or "/workflows/" in words[1]:
            return self.machines(*words) if repository == "owner/name" else self.other(words)
        if words[0] == "api":
            path = words[1].removeprefix(f"repos/{repository}")
            if path.startswith("/branches"):
                return f"topic\t{H}\n"
            return "all\t0\n" if "actions/runs?" in path else H if path else self.private
        if repository in self.lost:
            raise runners.Lost("no answer")
        return json.dumps(self.listed[repository])

    def other(self, words):
        """The other project starts a run."""
        self.busy("long-files", "queued")
        return "https://github.com/owner/other/actions/runs/9\n"

    def busy(self, suite, status="in_progress", place="owner/other"):
        title = f"long-checks {suite} {'c' * 40}"
        row = {"databaseId": 9, "displayTitle": title, "status": status, "url": "u"}
        row |= {"createdAt": "2026-01-01T00:00:00Z", "event": "push", "headBranch": "x"}
        self.listed[place] = [row]

    def test_it_waits_for_its_room_and_starts_then(self):
        self.busy("long-files")
        self.ready()
        self.look(3)
        train = m.state()["trains"]["trunk"]
        self.assertEqual((self.started, m.state()["requests"]), ([], {}))
        self.assertIn("needs 12 machines, 12 of 19 are in use", train["stage"])
        since = train["waits"]
        self.look(2)
        self.assertEqual(m.state()["trains"]["trunk"]["waits"], since)
        self.busy("build")
        self.look(3)
        self.assertEqual(len(self.started), 1)
        self.assertEqual(m.state()["trains"]["trunk"]["waits"], "")

    def test_the_others_see_that_it_waits(self):
        self.busy("long-files")
        self.ready()
        self.look(2)
        own = runners.project("name", m.FILE)
        self.assertEqual(runners.next_of(own, {}, set(), 16), [])
        with (self.top / "merge.lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            since = m.state()["trains"]["trunk"]["waits"]
            self.assertEqual(runners.next_of(own, {}, set(), 16), [("after ", since, 12)])
            self.assertEqual(runners.next_of(own, {}, {"one"}, 16), [])

    def test_a_project_that_cannot_be_asked_counts(self):
        self.lost = ("owner/other",)
        self.ready()
        self.look(2)
        for rounds in range(1, 13):
            told = self.told().count("NEEDS LEAD merge: 10 times in a row: other cannot be asked")
            self.assertEqual(told, int(rounds >= 10), rounds)
            self.look(1)
        self.assertEqual((self.started, list(m.load())), ([], ["1"]))
        self.assertIn("GitHub did not say", m.state()["trains"]["trunk"]["stage"])
        self.lost = ()
        self.look(1)
        self.assertEqual(len(self.started), 1)

    def test_the_project_has_only_so_many_runs(self):
        self.busy("build", place="owner/name")
        self.ready()
        self.look(3)
        self.assertEqual(self.started, [])
        self.assertIn("1 of 1 long checks of this project run", self.stage())
        m.FILE.write_text(m.FILE.read_text().replace("[hosted]", "[hosted]\nruns_at_once = 2"))
        self.look(1)
        self.assertEqual(len(self.started), 1)

    def stage(self):
        return m.state()["trains"]["trunk"]["stage"]

    def test_a_train_that_counted_starts_before_another_project_counts(self):
        """A train of 12 machines has counted and waits. The other project wants 12 as well."""
        counted, go, real = threading.Event(), threading.Event(), runners.hindrance

        def slow(*words):
            said = real(*words)
            if threading.current_thread() is train:
                counted.set()
                go.wait(PATIENCE)
            return said

        runners.hindrance, hosted = slow, self.hosted()
        self.ready()
        train = threading.Thread(target=self.look, args=(2,))
        other = threading.Thread(target=hosted.step)
        with contextlib.redirect_stdout(io.StringIO()) as said:
            hosted.ask(H, "long-files", "lead")
            train.start()
            self.assertTrue(counted.wait(PATIENCE))
            other.start()
            time.sleep(0.5)
            go.set()
            train.join(PATIENCE)
            other.join(PATIENCE)
        self.assertEqual((len(self.started), self.listed["owner/other"]), (1, []))
        self.assertIn("12 of 19 are in use", said.getvalue())

    def hosted(self):
        """Load hosted.py for the other project."""
        with unittest.mock.patch.dict(os.environ, FACTORY_SETTINGS=str(self.top / "other.toml")):
            found = importlib.util.spec_from_file_location("hosted_other", HERE / "hosted.py")
            module = importlib.util.module_from_spec(found)
            found.loader.exec_module(module)
        module.gh = self.answer
        return module

    def test_a_private_repository_is_told(self):
        self.private = "true"
        self.ready()
        self.look(3)
        self.assertEqual((self.started, self.merged), ([], []))
        self.assertIn("run was not started: the repository is private", self.told())

    def test_without_a_list_it_starts(self):
        os.unlink(runners.place())
        self.lost = ("owner/other",)
        self.ready()
        self.look(3)
        self.assertEqual(len(self.started), 1)

    def test_without_a_list_the_project_has_only_so_many_runs(self):
        os.unlink(runners.place())
        self.busy("build", place="owner/name")
        self.ready()
        self.look(3)
        self.assertEqual(self.started, [])
        self.assertIn("1 of 1 long checks of this project run", self.stage())
        self.listed["owner/name"] = []
        self.look(1)
        self.assertEqual(len(self.started), 1)

    def test_a_new_train_of_a_commit_with_a_request_starts_nothing_although_there_is_room(self):
        os.unlink(runners.place())
        m.FILE.write_text(m.FILE.read_text().replace("[hosted]", "[hosted]\nruns_at_once = 5"))
        commit = self.ready()
        self.look(2)
        self.lost = {str(self.ids[commit])}
        self.look(2)
        self.assertEqual(self.started, [commit])
        self.put("docs/x", "x")
        self.commit("the base moves")
        self.look(4)
        self.assertEqual((self.started, self.aboard()), ([commit], ["1"]))

    def test_failed_jobs_run_again_only_within_the_number_of_the_project(self):
        for listed in (True, False):
            with self.subTest(listed=listed):
                self.setUp()
                if not listed:
                    os.unlink(runners.place())
                commit = self.ready()
                self.look(2)
                limit = {"conclusion": "timed_out", "name": "long-files 6 of 12"}
                self.failed(self.ids[commit], **limit)
                self.runs = [self.run_of(commit, conclusion="failure")]
                self.busy("build", place="owner/name")
                self.look(3)
                self.assertEqual((self.again, list(m.load())), ([], ["1"]))
                self.assertEqual(self.stage(), "long-files waits for room to run again")
                self.listed["owner/name"] = []
                self.look(3)
                self.assertEqual(self.again, [(str(self.ids[commit]), "--failed")])
                self.assertEqual(self.stage(), "long-files runs again")


if __name__ == "__main__":
    unittest.main()
