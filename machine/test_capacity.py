"""Tests of the status."""

import fcntl
import json
import os
import signal
import subprocess
import sys
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import capacity
from stand_ins import HERE, PATIENCE, Machine, hold, pids_with, wait_until


class Status(Machine):
    projects = (("first", 4), ("second", 2), ("third", 0))

    def call(self, *words):
        command = [sys.executable, "-B", str(HERE / "capacity.py"), "--settings", self.settings]
        return subprocess.run([*command, *words], capture_output=True, text=True, check=False)

    def status(self):
        done, told = self.call("status"), self.call("status", "--json")
        self.assertEqual((done.returncode, told.returncode), (0, 0), done.stderr + told.stderr)
        return done.stdout, json.loads(told.stdout)

    def test_a_quiet_machine(self):
        text, told = self.status()
        self.assertIn("0 of 6 slots held, 0 jobs waiting", text)
        self.assertEqual((told["running"], told["waiting"], told["closed"]), ([], [], []))

    def test_a_free_slot_waits_for_memory(self):
        self.write_settings(slots=10)
        (self.slots / "line").mkdir()
        for name in ["line/1-2", *(f"slot-{n}" for n in range(9))]:
            handle = self.enterContext(open(self.slots / name, "w"))
            fcntl.flock(handle, fcntl.LOCK_EX)
        settings = capacity.shares.read(self.settings)
        with mock.patch.object(capacity, "memory_left", side_effect=[29, 30, ValueError]):
            told = capacity.facts(settings, time.time())
            self.assertEqual(capacity.facts(settings, time.time())["blocked"], "")
            self.assertIn("valid memory reading", capacity.facts(settings, time.time())["blocked"])
        reason = "Free slot waiting for memory: 29% free, need 30%"
        self.assertIn(reason, capacity.table(told))
        self.assertEqual(told["blocked"], reason)

    def test_a_free_slot_waits_for_disk_and_says_so(self):
        waiting = [{"project": "first", "folder": str(self.first)}]
        full = mock.Mock(return_value=mock.Mock(free=50 * 2**30 - 1))
        with mock.patch.object(capacity.disk, "shutil", mock.Mock(disk_usage=full)):
            reason = capacity.blocked(self.slots, {"slots": 6}, [], waiting, [])
        self.assertEqual(reason, "Free slot waiting for disk: less than 50 GiB is free")

    def test_unlisted_jobs_wait_for_their_one_slot(self):
        running = [{"project": "others"}]
        reason = capacity.blocked(self.slots, {"slots": 6}, running, running, [])
        self.assertIn("one slot", reason)

    def test_who_holds_waits_and_borrows(self):
        self.level.write_text("80\n")
        jobs = [self.blocked(cwd=self.folder / "second") for _ in range(3)]
        self.assertTrue(wait_until(lambda: self.running(3), PATIENCE))
        self.work.write_text("Work.\n")
        jobs.append(self.start("true", cwd=self.folder / "third"))
        self.still_waits(jobs[-1])
        text, told = self.status()
        self.work.unlink()
        self.assertIn("CLOSED-FOR-WORK: nothing new starts", text)
        self.assertIn("first: holds 0, share 4\n", text)
        self.assertIn(
            "second: holds 3, share 2, borrows 1 (slots 0 second, 1 second, 2 second)", text
        )
        self.assertIn("third: holds 0, share 0; 1 waiting, the oldest for 0 min", text)
        self.assertEqual(
            told["projects"][1],
            {"name": "second", "share": 2, "held": 3, "borrowed": 1, "waiting": 0},
        )
        self.assertEqual([row["slot"] for row in told["running"]], [0, 1, 2])
        self.assertEqual(told["waiting"][0]["folder"], str(self.folder / "third"))
        for job in jobs:
            self.ends_well(job)

    def test_a_gate_file_that_is_a_broken_link_is_a_closed_gate(self):
        self.work.symlink_to(self.folder / "nowhere")
        text, told = self.status()
        self.assertIn("CLOSED-FOR-WORK: nothing new starts", text)
        self.assertEqual(told["closed"], ["CLOSED-FOR-WORK"])

    def test_a_job_that_its_queue_program_left_behind(self):
        job = self.start(*hold(self.token, 1), cwd=self.folder / "third")
        self.assertTrue(wait_until(lambda: self.running(1), PATIENCE))
        self.assertTrue(wait_until(lambda: len(pids_with(self.token)) == 2, PATIENCE))
        self.assertNotIn("left behind", self.status()[0])
        job.kill()
        job.wait()
        text, told = self.status()
        [row], [orphan] = told["running"], pids_with(self.token)
        self.assertTrue(row["left"])
        self.assertEqual(len(row["processes"]), 1)
        self.assertTrue(row["processes"][0].endswith(f" {orphan}"), row)
        self.assertIn(
            "left behind by a job whose queue program has ended: "
            f"slot 0 by {row['processes'][0]}\n",
            text,
        )
        self.assertIn("third: holds 1, share 0, borrows 1 (slots 0 third)", text)
        os.kill(orphan, signal.SIGKILL)
        job.communicate()
        self.assertTrue(wait_until(lambda: not self.status()[1]["running"], PATIENCE))

    def test_a_wrong_entry_is_a_warning(self):
        """Its share is not promised to anybody, and it cannot be the first."""
        text = self.settings.read_text()
        self.settings.write_text(text.replace('name = "second"', 'name = "se cond"'))
        text, told = self.status()
        self.assertEqual(text.count("warning: se cond: the name 'se cond' must be"), 1)
        self.assertEqual([row["name"] for row in told["projects"]], ["first", "third", "others"])
        old = self.settings.read_text()
        done = self.call("first", "se cond")
        self.assertEqual(done.returncode, 1)
        self.assertIn(f"the entry of se cond in {self.settings} is wrong", done.stderr)
        self.assertEqual(self.settings.read_text(), old)

    def test_one_project_goes_first_and_only_its_line_changes(self):
        old = "# mine\n\n" + self.settings.read_text() + "# the end"
        self.settings.write_text(old)
        self.settings.chmod(0o600)
        for name, text in (
            ("second", 'first = "second"\n' + old),
            ("third", 'first = "third"\n' + old),
            ("--none", old),
            ("--none", old),
        ):
            with self.subTest(name):
                done = self.call("first", name)
                self.assertEqual((done.returncode, done.stderr), (0, ""))
                self.assertIn("goes first", done.stdout)
                self.assertEqual(self.settings.read_text(), text)
                self.assertEqual(self.settings.stat().st_mode & 0o777, 0o600)
        moved = "# mine\nfirst = 'third' # until friday\n" + old
        self.settings.write_text(moved)
        self.call("first", "second")
        self.assertEqual(self.settings.read_text(), '# mine\nfirst = "second"\n' + old)
        text, told = self.status()
        self.assertIn("\nsecond: goes first, holds 0, share 2\n", text)
        self.assertEqual(told["first"], "second")
        self.assertEqual(sorted(self.folder.glob(".first-*")), [])

    def test_a_project_that_comes_at_the_same_time_is_not_lost(self):
        """Who adds a project holds the lock of the list from the reading to the writing."""
        old, first = self.settings.read_text(), 'first = "second"\n'
        more = f'\n[[projects]]\nname = "new"\ncheckout = "{self.folder}/new"\nslots = 0\n'
        with capacity.safe_write.beside(self.settings).open("a") as held:
            fcntl.flock(held, fcntl.LOCK_EX)

            def finish_addition(_):
                self.settings.write_text(old + more)
                fcntl.flock(held, fcntl.LOCK_UN)

            # Let the other writer finish the moment this one has had to wait for the lock.
            with mock.patch.object(capacity.safe_write.time, "sleep", finish_addition):
                capacity.let_first(self.settings, "second")
        self.assertEqual(self.settings.read_text(), first + old + more)

    def test_a_mac_that_is_not_set_up_stays_so(self):
        self.settings = self.folder / "none/machine.toml"
        self.assertIn("cannot read the settings", self.call("first", "second").stderr)
        self.assertFalse(self.settings.parent.exists())

    def test_a_wrong_first_project_changes_nothing(self):
        old = self.settings.read_text()
        for name in ("gone", "others", 'second"', ""):
            with self.subTest(name):
                done = self.call("first", name)
                self.assertEqual(done.returncode, 1)
                self.assertEqual(self.settings.read_text(), old)
        self.assertIn(
            f"the settings {self.settings} are refused", self.call("first", "gone").stderr
        )
        self.assertIn("usage:", self.call("first").stderr)

    def test_a_name_that_is_gone_from_the_list_can_be_taken_out(self):
        old = self.settings.read_text()
        self.settings.write_text('first = "gone"\n' + old)
        self.assertIn("first names 'gone', which is no project", self.call("status").stderr)
        self.assertEqual(self.call("first", "--none").returncode, 0)
        self.assertEqual(self.settings.read_text(), old)

    def test_many_projects_fit_in_twelve_lines(self):
        """The projects that hold or wait keep their line."""
        names = [f"p{number}" for number in range(20)]
        settings = {
            "first": "p12",
            "queue": {"folder": str(self.slots), "slots": 6},
            "projects": [{"name": name, "checkout": "/x", "slots": 0} for name in names],
        }
        self.danger.touch()
        self.work.touch()
        told = capacity.facts(settings, time.time())
        for number in (3, 17, 18, 19):
            told["projects"][number]["held"] = 1
        for number in (15, 16):
            told["projects"][number]["waiting"] = 2
        rows = [{"slot": n, "project": f"p{n + 15}", "folder": "/a/b"} for n in (2, 3, 4)]
        told["running"] = [{"slot": 0}, {"slot": 1, "project": "p3", "folder": "/a/b"}, *rows]
        lines = capacity.table(told).splitlines()
        self.assertEqual(len(lines), 12)
        self.assertIn("held slots with no project recorded: 0", lines)
        for number in (3, 12, 15, 16, 17, 18, 19):
            self.assertTrue(any(line.startswith(f"p{number}:") for line in lines), number)
        self.assertEqual(lines[-1], "14 more projects hold nothing, 0 of their jobs waiting")
        for project in told["projects"][:10]:
            project["held"] = 1
        last = capacity.table(told).splitlines()[-1]
        self.assertEqual(last, "14 more projects hold 7, 4 of their jobs waiting")

    def test_a_wrong_number_of_machines_of_github_is_a_warning(self):
        for number, lines in ((20, 0), (1, 1)):
            with self.subTest(number):
                self.write_settings(f"[github]\nmachines = {number}\n")
                self.assertEqual(
                    self.call("status").stdout.count("warning: github.machines"), lines
                )
                told = json.loads(self.call("status", "--json").stdout)
                self.assertEqual(len(told["warnings"]), lines)

    def test_the_fixed_place_is_read_when_nothing_names_a_file(self):
        place = self.folder / ".config/shoestring/machine.toml"
        place.parent.mkdir(parents=True)
        command = [sys.executable, "-B", str(HERE / "capacity.py"), "status"]
        named = {"HOME": str(self.folder), "FACTORY_MACHINE": ""}
        for ready in (False, True):
            if ready:
                self.settings.rename(place)
            done = subprocess.run(
                command, env=os.environ | named, capture_output=True, text=True, check=False
            )
            with self.subTest(ready):
                self.assertEqual(done.returncode, 0 if ready else 1)
                self.assertIn("first: holds 0" if ready else str(place), done.stdout + done.stderr)

    def test_other_words_and_wrong_settings_are_refused(self):
        self.assertIn("usage:", self.call("place").stderr)
        self.settings.write_text("x = 1\n")
        self.assertIn("REFUSED", self.call("status").stderr)


if __name__ == "__main__":
    unittest.main()
