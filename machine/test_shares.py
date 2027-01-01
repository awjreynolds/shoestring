"""Tests of the settings of the machine, the project of a folder and the order of the line."""

import os
import random
import subprocess
import sys
import tempfile
import unittest
from collections import Counter
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import shares
from shares import OTHERS, Ticket
from stand_ins import INIT, git

SHARE = {"big": 4, "small": 2}
SHARES = {"big": 4, "small": 1, "tiny": 1} | {f"none{n}": 0 for n in range(6)}
GOOD = """
[queue]
folder = "/state/slots"
slots = 6
[[projects]]
name = "big"
checkout = "/work/big"
slots = 4
[[projects]]
name = "small"
checkout = "/work/small"
slots = 2
"""


def line(*jobs):
    """Return tickets from (minute, project); a minute below zero is a job that FIRST names."""
    return [
        Ticket(f"{'0' if minute < 0 else ''}{10**18 + abs(minute)}-7", project)
        for minute, project in jobs
    ]


def turn(jobs, share=None, first="", **held):
    """Return the place in `jobs` of the one that goes next, or None."""
    tickets = line(*jobs)
    found = shares.next_ticket(tickets, held, share or SHARE, first)
    return None if found is None else tickets.index(found)


class Order(unittest.TestCase):
    def test_one_project_goes_by_age_and_first(self):
        self.assertEqual(turn([(2, "big"), (1, "big")], {"big": 6}, big=5), 1)
        self.assertEqual(turn([(2, "big"), (1, "big"), (-3, "big")], {"big": 6}, big=5), 2)

    def test_an_idle_share_is_lent(self):
        self.assertEqual(turn([(1, "big")], big=5), 0)
        self.assertEqual(turn([(1, "small")], small=5), 0)

    def test_below_its_share_goes_before_an_older_job(self):
        self.assertEqual(turn([(1, "big"), (2, "small")], big=5, small=0), 1)
        self.assertEqual(turn([(1, "small"), (2, "big")], big=3, small=2), 1)

    def test_first_counts_only_inside_its_project(self):
        self.assertEqual(turn([(-1, "big"), (2, "small")], big=5, small=0), 1)
        self.assertEqual(turn([(1, "small"), (-2, "big")], big=0, small=0), 0)

    def test_the_older_job_goes_first_when_both_are_below_or_both_have_their_share(self):
        for held in ({"big": 0, "small": 0}, {"big": 4, "small": 2}):
            with self.subTest(held):
                self.assertEqual(turn([(2, "big"), (1, "small")], **held), 1)
                self.assertEqual(turn([(1, "big"), (2, "small")], **held), 0)

    def test_other_folders_get_one_slot_after_the_projects(self):
        self.assertEqual(turn([(1, OTHERS)], big=5), 0)
        self.assertEqual(turn([(1, OTHERS), (2, "big")], big=5), 1)
        self.assertIsNone(turn([(1, OTHERS)], others=1))

    def test_a_job_of_the_old_queue_goes_only_when_it_is_the_first(self):
        self.assertEqual(turn([(1, None), (2, "small")], big=5), 0)
        self.assertEqual(turn([(1, "big"), (2, None)], big=5), 0)

    def test_a_job_that_is_held_back_never_stops_the_line(self):
        """Any line with a job of a project gives a turn, and never to a second other folder."""
        rng = random.Random(7)
        for _ in range(3000):
            jobs = [
                (rng.choice((1, -1)) * minute, rng.choice(("big", "small", OTHERS, None)))
                for minute in range(1, rng.randint(2, 7))
            ]
            held = {name: rng.randint(0, 5) for name in ("big", "small", OTHERS)}
            found, tickets = turn(jobs, **held), line(*jobs)
            projects = {project for _, project in jobs}
            if found is None:
                self.assertFalse(projects & SHARE.keys(), (jobs, held))
            elif jobs[found][1] is None:
                self.assertEqual(tickets[found], min(tickets))
            elif jobs[found][1] == OTHERS:
                self.assertFalse(held[OTHERS] or projects & SHARE.keys(), (jobs, held))

    def test_a_first_job_does_not_use_the_age_of_an_older_one(self):
        self.assertEqual(turn([(1, "big"), (-3, "big"), (2, "small")], big=0, small=0), 2)

    def test_projects_without_a_share_have_one_slot_together(self):
        share = {"big": 6, "none": 0, "nil": 0}
        jobs = [(3, "big"), (2, "none"), (1, "nil")]
        self.assertEqual(turn(jobs, share, big=4), 2)
        self.assertEqual(turn(jobs, share, big=4, nil=1), 0)
        self.assertEqual(turn(jobs, share, big=4, none=1), 0)
        self.assertEqual(turn([(1, "big"), (2, "none")], share, big=4), 0)
        self.assertEqual(turn([(2, "big"), (1, "none")], share, big=6, nil=1), 1)

    def test_the_first_project_goes_before_all_once_the_others_have_one(self):
        jobs = [(1, "big"), (2, "small")]
        self.assertEqual(turn(jobs, first="small", big=1, small=4), 1)
        self.assertEqual(turn(jobs, first="small", big=0, small=5), 0)
        self.assertEqual(turn(jobs, first="big", big=4, small=1), 0)
        self.assertEqual(turn([(2, "big"), (1, "small")], first="big", big=5, small=1), 0)

    def test_a_first_project_that_waits_for_nothing_changes_nothing(self):
        for jobs in ([(1, "big")], [(1, "big"), (2, "tiny")], [(1, OTHERS)]):
            for held in ({}, {"big": 4, "tiny": 1}, {"big": 5}):
                share = {"big": 4, "small": 1, "tiny": 1}
                with self.subTest(jobs=jobs, held=held):
                    self.assertEqual(turn(jobs, share, "small", **held), turn(jobs, share, **held))

    def test_an_idle_first_project_without_a_share_counts_with_the_others(self):
        """Its running job fills the one slot that the projects with share 0 have together."""
        share = {"big": 2, "none": 0, "nil": 0}
        jobs = [(1, "nil"), (2, "big")]
        for first in ("", "none"):
            with self.subTest(first):
                self.assertEqual(turn(jobs, share, first, none=1), 1)

    def test_a_first_project_without_a_share(self):
        """The others with share 0 still have one slot together, so they cannot take them all."""
        share = {"big": 6, "none": 0, "nil": 0, "nought": 0}
        jobs = [(1, "nil"), (2, "nought"), (3, "none"), (4, "big")]
        self.assertEqual(turn(jobs, share, "none", big=1, none=3), 0)
        self.assertEqual(turn(jobs, share, "none", big=1, none=3, nil=1), 2)
        self.assertEqual(turn(jobs, share, "none", none=3, nil=1), 3)

    def test_no_job_waits_forever(self):
        for first in ("", "big", "tiny", "none0"):
            waits, served = self.busy_line(first)
            for name in SHARES:
                with self.subTest(first=first, project=name):
                    self.assertLess(waits[name], 800)
                    self.assertGreater(served[name], 5)

    def busy_line(self, goes_first):
        """Nine projects always have three waiting jobs. One of them names new jobs in FIRST.

        Return the longest wait and the number of the jobs that started, for each project. FIRST
        may hold the other jobs of its own project back, so of that one only FIRST jobs count.
        """
        rng, tickets, running, waited = random.Random(3), [], [], []
        for minute in range(5000):
            running = [(name, end) for name, end in running if end > minute]
            held = Counter(name for name, _ in running)
            for name in SHARES:
                first = "0" if name == "big" and minute % 2 else ""
                for n in range(3 - sum(ticket.project == name for ticket in tickets)):
                    tickets.append(Ticket(f"{first}{10**18 + minute}-{n}", name))
            for _ in range(6 - len(running)):
                found = shares.next_ticket(tickets, held, SHARES, goes_first)
                tickets.remove(found)
                held[found.project] += 1
                running.append((found.project, minute + rng.randint(1, 20)))
                waited.append((found, minute))
        served = Counter(ticket.project for ticket, _ in waited)
        waited += [(ticket, 5000) for ticket in tickets]
        longest = Counter()
        for ticket, minute in waited:
            if ticket.project != "big" or ticket.name.startswith("0"):
                wait = minute + 10**18 - ticket.since
                longest[ticket.project] = max(longest[ticket.project], wait)
        return longest, served

    def test_no_line(self):
        self.assertIsNone(turn([], big=1))


class Settings(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.top = Path(folder.name).resolve()
        self.file = self.top / "machine.toml"

    def refused(self, old, new):
        self.assertIn(old, GOOD)
        self.file.write_text(GOOD.replace(old, new, 1))
        with self.assertRaises(shares.factory_settings.Refused) as refused:
            shares.read(self.file)
        return str(refused.exception)

    def test_good_settings(self):
        self.file.write_text(GOOD)
        settings = shares.read(self.file)
        self.assertEqual(shares.shares(settings), SHARE)

    def test_a_machine_without_a_project(self):
        for text in (GOOD[: GOOD.index("[[projects]]")], '[queue]\nfolder = "/s"\nslots = 2\n'):
            self.file.write_text(text)
            settings = shares.read(self.file)
            self.assertEqual((shares.shares(settings), shares.projects(self.file)), ({}, []))
            self.assertEqual(shares.project_of("/", settings), OTHERS)

    def test_more_projects_than_slots(self):
        rows = [f'[[projects]]\nname = "p{n}"\ncheckout = "/p{n}"\nslots = 0\n' for n in range(9)]
        self.file.write_text(GOOD + "".join(rows))
        self.assertEqual(len(shares.shares(shares.read(self.file))), 11)

    def test_the_project_that_goes_first(self):
        self.file.write_text(GOOD)
        self.assertIsNone(shares.first(self.file))
        self.file.write_text('first = "small"\n' + GOOD)
        self.assertEqual(
            shares.first(self.file),
            {"name": "small", "checkout": "/work/small", "slots": 2, "settings": "", "fault": ""},
        )
        self.file.write_text('first = "a"\n[[projects]]\nname = "a"\ncheckout = "/a"\n')
        self.assertEqual(shares.first(self.file)["checkout"], "/a")

    def test_an_unclear_first_project_is_refused(self):
        text = 'first = "small"\n' + GOOD
        for old, new, why in (
            ('"big"', '"small"', "'small' stands there 2 times"),
            ('name = "small"', 'name = "tiny"', "'small', which is no project of its list"),
            ('"/work/small"', '"small"', "small has no checkout as a full path"),
            ('"/work/small"', "3", "small has no checkout as a full path"),
        ):
            with self.subTest(new):
                self.assertIn(old, text)
                self.file.write_text(text.replace(old, new))
                with self.assertRaisesRegex(shares.Refused, why):
                    shares.first(self.file)

    def test_a_wrong_entry_harms_only_its_project(self):
        """The first number is the share that the project keeps, or None when it has none."""
        for old, new, share, why in (
            ("slots = 2", "slots = 2\nsettings = false", 2, "projects[2].settings must be"),
            ("slots = 2", "slots = 2\nplaces = 3", 2, "projects[2].places"),
            ("slots = 2", "slots = -1", 0, "slots must be a number from 0"),
            ("slots = 2", "slots = 1.5", 0, "a whole number from 0"),
            ("slots = 2", "slots = true", 0, "slots must be a number"),
            ("slots = 2", 'slots = "2"', 0, "slots must be a number"),
            ("slots = 2", "", 0, "projects[2].slots"),
            ('"small"', '"others"', None, "the name 'others'"),
            ('"small"', '"../x"', None, "the name '../x'"),
            ('"small"', "7", None, "projects[2].name"),
            ('"/work/small"', '"~/small"', None, "'~/small' must be a full path"),
            ('"/work/small"', "[]", None, "projects[2].checkout"),
        ):
            with self.subTest(new):
                self.assertIn(old, GOOD)
                self.file.write_text(GOOD.replace(old, new, 1))
                settings = shares.read(self.file)
                left = shares.shares(settings)
                self.assertEqual(left.pop("big"), 4)
                self.assertEqual(left, {} if share is None else {"small": share})
                self.assertEqual(len(settings["warnings"]), 1)
                self.assertIn(why, settings["warnings"][0])
                big, small = shares.projects(self.file)
                self.assertEqual(big["fault"], "the list names no settings file for it")
                self.assertIn(why, small["fault"])

    def test_an_entry_that_is_no_table(self):
        self.file.write_text(f"projects = [3]\n{GOOD[: GOOD.index('[[projects]]')]}")
        settings = shares.read(self.file)
        self.assertEqual(shares.shares(settings), {})
        self.assertEqual(len(settings["warnings"]), 1)

    def test_a_list_that_is_no_list_is_refused(self):
        self.file.write_text(f"projects = 3\n{GOOD[: GOOD.index('[[projects]]')]}")
        with self.assertRaisesRegex(shares.Refused, "projects must be a list"):
            shares.read(self.file)

    def test_a_first_project_with_a_wrong_entry_does_not_go_first(self):
        self.file.write_text('first = "small"\n' + GOOD.replace("/work/small", "small"))
        settings = shares.read(self.file)
        self.assertEqual(shares.shares(settings), {"big": 4})
        self.assertNotIn("first", settings)
        self.assertIn("small does not go first", settings["warnings"][-1])

    def test_the_list_of_projects(self):
        """A missing or wrong path is a fault of its project. The queue still reads the file."""
        own = self.top / "project.toml"
        own.touch()
        paths = [own, "", "project.toml", self.top / "gone.toml", self.top]
        rows = [
            f'[[projects]]\nname = "p{n}"\ncheckout = "/p{n}"\nslots = 0\nsettings = "{path}"\n'
            for n, path in enumerate(paths)
        ]
        self.file.write_text(GOOD + "".join(rows))
        self.assertEqual(shares.shares(shares.read(self.file))["big"], 4)
        found = {row.pop("name"): row for row in shares.projects(self.file)}
        self.assertEqual(list(found), ["big", "small", "p0", "p1", "p2", "p3", "p4"])
        good = {"checkout": "/p0", "slots": 0, "settings": str(own), "fault": ""}
        self.assertEqual(found["p0"], good)
        self.assertEqual(found["big"]["settings"], "")
        for name, fault in (
            ("big", "names no settings file"),
            ("p1", "names no settings file"),
            ("p2", "project.toml must be a full path"),
            ("p3", "there is no settings file"),
            ("p4", "there is no settings file"),
        ):
            with self.subTest(name):
                self.assertIn(fault, found[name]["fault"])

    def test_the_machines_of_github_are_a_warning_and_no_reason_to_refuse(self):
        rows = [f"[github]\nmachines = {number}\n" for number in ("1", "2.5", "true", '"20"')]
        for text, good in (
            ("", True),
            ("[github]\nmachines = 2\n", True),
            ("[github]\nmachines = 20\n", True),
            ("[github]\n", False),
            ("github = 20\n", False),
            *((row, False) for row in rows),
        ):
            with self.subTest(text):
                self.file.write_text(text + GOOD)
                settings = shares.read(self.file)
                self.assertEqual(shares.shares(settings), SHARE)
                self.assertEqual(shares.github_fault(settings) == "", good)

    def test_the_example_is_good(self):
        shares.read(Path(shares.__file__).with_name("machine.toml"))

    def test_ten_slots_are_taken(self):
        self.file.write_text(GOOD.replace("slots = 6", "slots = 10"))
        self.assertEqual(shares.read(self.file)["queue"]["slots"], 10)

    def test_what_is_refused(self):
        for old, new, why in (
            ("slots = 4", "slots = 5", "the shares are 7 slots together, and there are 6"),
            ("slots = 6", "slots = 11", "a whole number from 1 to 10"),
            ("slots = 6", "slots = 0", "a whole number from 1 to 10"),
            ('"small"', '"big"', "the same name or checkout"),
            ("/work/small", "/work/big/", "the same name or checkout"),
            ("/state/slots", "slots", "slots must be a full path"),
            ("slots = 6", "slot = 6", "unknown key: queue.slot"),
            ("[queue]", "[workers]\nplaces = 3\n[queue]", "unknown table: workers"),
            ("[[projects]]", "[[project]]", "unknown table: project"),
            ("[queue]", 'first = "gone"\n[queue]', "first names 'gone', which is no project"),
            ("slots = 6", "slots = 6\njob_gb = 0", "job_gb must be a whole number from 1"),
            ("slots = 6", "slots = 6\njob_gb = 1.5", "job_gb must be a whole number from 1"),
            ("slots = 6", 'slots = 6\njob_gb = "14"', "queue.job_gb must be a number"),
        ):
            with self.subTest(new):
                said = self.refused(old, new)
                self.assertIn(why, said)
                self.assertIn(str(self.file), said)

    def test_only_the_first_word_or_the_variable_names_the_file(self):
        for words, variable, file, left in (
            (["p", "--settings", "/a", "run"], "/b", "/a", ["p", "run"]),
            (["p", "run", "--settings", "/a"], "/b", "/b", ["p", "run", "--settings", "/a"]),
            (["p", "--settings"], "/b", None, None),
            (["p", "run"], "", "/own/.config/shoestring-factory/machine.toml", ["p", "run"]),
        ):
            named = {shares.VARIABLE: variable, "HOME": "/own"}
            with self.subTest(words), mock.patch.dict(os.environ, named):
                if file is None:
                    with self.assertRaisesRegex(SystemExit, "--settings names no file"):
                        shares.named(words)
                else:
                    self.assertEqual((str(shares.named(words)), words), (file, left))


class ProjectOfAFolder(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.top = Path(folder.name).resolve()
        for name in ("big", "small", "else"):
            git(*INIT, "-q", str(self.top / name))
        git("-C", str(self.top / "small"), "commit", "-q", "--allow-empty", "-m", "x")
        git("-C", str(self.top / "small"), "worktree", "add", "-q", str(self.top / "far/tree"))
        self.settings = {
            "projects": [
                {"name": name, "checkout": str(self.top / name)} for name in ("big", "small")
            ]
        }

    def project(self, *path):
        folder = self.top.joinpath(*path)
        folder.mkdir(parents=True, exist_ok=True)
        return shares.project_of(folder, self.settings)

    def test_checkout_worktree_and_folders_inside(self):
        self.assertEqual(self.project("big"), "big")
        self.assertEqual(self.project("big", "a", "b"), "big")
        self.assertEqual(self.project("far", "tree"), "small")
        self.assertEqual(self.project("far", "tree", "a"), "small")

    def slow_git(self, folder, times):
        """Let git be too slow about one folder, so many times. Return its calls there."""
        real, calls = subprocess.run, []

        def run(command, **words):
            if str(words["cwd"]) == str(folder):
                calls.append(command)
                if len(calls) <= times:
                    raise subprocess.TimeoutExpired(command, words["timeout"])
            return real(command, **words)

        patch = mock.patch.object(subprocess, "run", side_effect=run)
        patch.start()
        self.addCleanup(patch.stop)
        return calls

    def test_git_that_is_too_slow_is_asked_again(self):
        calls = self.slow_git(self.top / "big", 2)
        self.assertEqual(self.project("big"), "big")
        self.assertGreaterEqual(len(calls), 3)

    def test_git_that_stays_too_slow_is_no_answer(self):
        calls = self.slow_git(self.top / "big", 99)
        with self.assertRaisesRegex(shares.Slow, "git gave no answer about .*big"):
            self.project("big")
        self.assertEqual(len(calls), shares.TRIES)

    def test_a_slow_checkout_of_another_project_does_not_matter(self):
        self.slow_git(self.top / "big", 99)
        self.assertEqual(self.project("far", "tree"), "small")
        with self.assertRaises(shares.Slow):
            self.project("else")

    def test_other_folders(self):
        self.assertEqual(self.project("else"), OTHERS)
        self.assertEqual(self.project("plain"), OTHERS)
        self.assertEqual(self.project("big-2"), OTHERS)
        self.settings["projects"][0]["checkout"] = str(self.top / "gone")
        self.assertEqual(self.project("plain"), OTHERS)

    def test_a_variable_of_git_does_not_choose_the_project(self):
        other = {"GIT_DIR": str(self.top / "small" / ".git")}
        with mock.patch.dict(os.environ, other):
            self.assertEqual(self.project("big"), "big")
            self.assertEqual(self.project("small"), "small")
            self.assertEqual(self.project("plain"), OTHERS)


if __name__ == "__main__":
    unittest.main()
