"""Several projects compete for real slots. The test chooses when each command ends."""

import contextlib
import fcntl
import io
import json
import os
import signal
import socket
import subprocess
import sys
import time
import unittest
from collections import Counter
from pathlib import Path
from typing import NamedTuple
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
from shares import alive
from stand_ins import HERE, PATIENCE, Machine, hold, pids_with, wait_until

# The slot records when it was awarded, even if the system starts the child much later.
JOB = """import json, os, sys, time
from pathlib import Path
log, project, number, token = sys.argv[1:]
def note(what, when):
    with open(log, "a") as out:
        out.write(json.dumps([what, project, int(number), when]) + "\\n")
for path in Path("../slots").glob("slot-*"):
    try:
        row = json.loads(path.read_text())
    except ValueError:
        continue
    if row.get("group") == os.getpid():
        note("start", row["since"])
        break
else:
    sys.exit("no slot for this command")
sys.stdin.read()
note("end", time.time())
"""
# The queue program dies at the moment its ticket is gone: the job has started, and it knows it.
DIES = """import os, signal
from pathlib import Path
unlink = Path.unlink
def last(path):
    unlink(path)
    os.kill(os.getpid(), signal.SIGKILL)
Path.unlink = last
"""
SHARE = {"first": 4, "second": 1, "third": 1}


class Run(NamedTuple):
    """One job: when it was called, when it started and when it ended."""

    project: str
    number: int
    came: float
    start: float
    end: float


def held(runs, project, when):
    return sum(r.project == project and r.start < when < r.end for r in runs)


def broken_guarantees(runs, share, since=0):
    """Return each job that took a slot beyond its share while another project was owed one."""
    found = []
    for run in runs:
        if run.start <= since or held(runs, run.project, run.start) < share[run.project]:
            continue
        for other in share.keys() - {run.project}:
            waits = any(
                r.project == other and r.came < run.start and r.start > run.start for r in runs
            )
            if waits and held(runs, other, run.start) < share[other]:
                found.append((run, other))
    return found


def overtaken(runs, inside):
    """Return the most later jobs that one job let pass: of its own project, or of others."""
    return max(
        sum(
            (r.project == run.project) == inside and r.came > run.came and r.start < run.start
            for r in runs
        )
        for run in runs
    )


def most_at_once(runs, project=None):
    chosen = [r for r in runs if project in (None, r.project)]
    return max(sum(r.start <= run.start < r.end for r in chosen) for run in chosen)


class Projects(Machine):
    projects = tuple(SHARE.items())

    def setUp(self):
        super().setUp()
        self.level.write_text("80\n")
        self.log, self.script = self.folder / "log", self.folder / "job.py"
        self.script.write_text(JOB)
        self.log.touch()
        self.came, self.jobs = {}, {}

    def submit(self, keys):
        """Record actual ticket order before opening the gate. Already running jobs stay put."""
        self.work.touch()
        self.write_launcher(self.program, "load_line()")
        batch = {}
        for key in keys:
            project, number = key
            job = self.start(
                sys.executable,
                self.script,
                self.log,
                project,
                str(number),
                self.token,
                cwd=self.folder / project,
                stdin=subprocess.PIPE,
            )
            self.addCleanup(job.stdin.close)
            self.jobs[key] = job
            batch[job.pid] = key

        def tickets():
            # A previous batch may still be removing its last ticket.
            found = {}
            for path in (self.slots / "line").glob("*-*"):
                pid = int(path.name.split("-")[1])
                if pid in batch and path.stat().st_size:
                    found[pid] = path
            return found

        self.assertTrue(wait_until(lambda: batch.keys() <= tickets().keys(), PATIENCE))
        for pid, ticket in tickets().items():
            self.came[batch[pid]] = int(ticket.name.split("-")[0]) / 10**9
        self.work.unlink()

    def full(self):
        """Wait for the next command to start before ending another."""
        count = min(len(self.jobs), 6)

        def active():
            return sorted((r for r in self.runs() if r[:2] in self.jobs), key=lambda r: r.start)

        self.assertTrue(wait_until(lambda: len(active()) >= count, PATIENCE))
        running = active()
        self.assertEqual(len(running), count)
        return running

    def release(self, run):
        self.ends_well(self.jobs.pop(run[:2]))

    def finish_line(self):
        while self.jobs:
            self.release(self.full()[0])
        return self.runs()

    def runs(self):
        """Return the jobs that started. One that did not end holds its slot until now."""
        times = {}
        for line in self.log.read_text().splitlines():
            what, project, number, when = json.loads(line)
            times.setdefault((project, number), {})[what] = when
        now = time.time()
        return [
            Run(*key, self.came[key], found["start"], found.get("end", now))
            for key, found in times.items()
        ]


class Rehearsal(Projects):
    def test_forty_five_jobs_of_three_projects(self):
        self.submit(("first", n) for n in range(25))
        running = self.full()
        self.assertEqual(most_at_once(running, "first"), 6)
        self.submit((("second", "third")[n % 2], n) for n in range(20))

        # Kill the queue program. Its command keeps the slot until we kill that too.
        key = running[0][:2]
        job = self.jobs.pop(key)
        (slot,) = [
            p for p in self.slots.glob("slot-*") if json.loads(p.read_text())["pid"] == job.pid
        ]
        orphan = json.loads(slot.read_text())["group"]
        job.kill()
        job.wait()
        waiting = next(j for k, j in self.jobs.items() if k[0] == "second")
        self.still_waits(waiting)
        self.assertTrue(alive(slot))
        self.assertEqual(json.loads(slot.read_text())["pid"], job.pid)
        self.assertIn(orphan, pids_with(self.token))
        ended = time.time()
        os.kill(orphan, signal.SIGKILL)
        with self.log.open("a") as log:
            log.write(json.dumps(["end", *key, ended]) + "\n")
        job.communicate(timeout=PATIENCE)
        runs = self.finish_line()
        self.assertEqual(len(runs), 45)
        self.assertEqual(broken_guarantees(runs, SHARE), [])
        self.assertLessEqual(most_at_once(runs), 6)
        self.assertEqual(overtaken(runs, inside=True), 0)
        self.assertLessEqual(overtaken(runs, inside=False), 20)


def broken_priority(runs, first, since, until):
    """Return each job that started above one slot of its project while the first one waited."""

    def waits(when):
        return any(r.project == first and r.came < when and r.start > when for r in runs)

    return [
        run
        for run in runs
        if since < run.start < until
        and run.project != first
        and held(runs, run.project, run.start)
        and waits(run.start)
    ]


class Priority(Projects):
    def let_first(self, name):
        command = [sys.executable, "-B", str(HERE / "capacity.py"), "--settings", self.settings]
        subprocess.run([*command, "first", name], check=True, stdout=subprocess.DEVNULL)
        return time.time()

    def test_the_switch_and_the_way_back_while_jobs_run_and_wait(self):
        many = {"first": 16, "second": 15, "third": 8}
        self.submit((name, n) for name, count in many.items() for n in range(count))

        def distribution():
            return Counter(run.project for run in self.full())

        self.assertEqual(distribution(), SHARE)
        switch = self.let_first("second")
        for _ in range(3):
            self.release(next(r for r in self.full() if r.project == "first"))
        priority = {"first": 1, "second": 4, "third": 1}
        self.assertEqual(distribution(), priority)
        for _ in range(6):
            self.release(self.full()[0])
            self.assertEqual(distribution(), priority)
        back = self.let_first("--none")
        for _ in range(3):
            self.release(next(r for r in self.full() if r.project == "second"))
        self.assertEqual(distribution(), SHARE)
        runs = self.finish_line()
        self.assertEqual(len(runs), sum(many.values()))
        self.assertEqual(broken_priority(runs, "second", switch, back), [])
        self.assertEqual(broken_guarantees(runs, SHARE, back), [])
        self.assertEqual(most_at_once(runs), 6)

    def test_a_first_project_that_waits_for_nothing_slows_nobody(self):
        self.let_first("third")
        self.submit((("first", "second")[n % 2], n) for n in range(12))
        self.assertEqual(most_at_once(self.finish_line()), 6)


class Sharing(Projects):
    def test_a_project_without_a_share_gets_its_turn(self):
        """The other two always have a waiting job and are often below their shares."""
        self.projects = (("first", 4), ("second", 2), ("third", 0))
        self.write_settings()
        self.submit((("first", "second")[n % 2], n) for n in range(16))
        self.full()
        self.submit([("third", 0)])
        self.submit((("first", "second")[n % 2], n) for n in range(16, 32))
        runs = self.finish_line()
        third = next(run for run in runs if run.project == "third")
        self.assertEqual([r for r in runs if r.came > third.came and r.start < third.start], [])

    def test_other_folders_run_one_at_a_time_and_say_so(self):
        plain = self.folder / "plain"
        plain.mkdir()
        jobs = [self.blocked(cwd=plain)]
        self.assertTrue(wait_until(lambda: self.running(1), PATIENCE))
        jobs.append(self.start("true", cwd=plain))
        self.assertTrue(wait_until(lambda: list((self.slots / "line").glob("*")), PATIENCE))
        self.still_waits(jobs[1])
        self.assertIsNone(jobs[0].poll())
        said = [self.ends_well(job) for job in jobs]
        for text in said:
            self.assertEqual(text.count("belongs to no project"), 1, text)
            self.assertIn(str(plain), text)
        self.assertNotIn("belongs to no project", self.ends_well(self.start("true")))

    def test_settings_that_turn_wrong_hold_the_line_and_not_the_job_that_runs(self):
        runs = self.blocked()
        self.assertTrue(wait_until(lambda: self.running(1), PATIENCE))
        self.work.write_text("Work.\n")
        waits = self.start("true")
        self.still_waits(waits)
        good = self.settings.read_text()
        self.settings.write_text(good.replace("slots = 4", "slots = 5"))
        self.work.unlink()
        self.still_waits(waits)
        self.ends_well(runs)
        self.settings.write_text(good)
        said = self.ends_well(waits)
        self.assertEqual(said.count("the shares are 7 slots together"), 1, said)

    def test_new_shares_count_for_jobs_that_wait(self):
        """The old shares would give the free slot to the older of the two waiting jobs."""
        self.projects = (("first", 2), ("second", 0))
        self.write_settings(slots=2)
        jobs, order = [self.blocked()], self.folder / "order"
        self.assertTrue(wait_until(lambda: self.running(1), PATIENCE))
        self.work.write_text("Work.\n")
        for count, name in enumerate(("first", "second"), 1):
            jobs.append(self.blocked(cwd=self.folder / name, before=f"echo {name} >> '{order}'; "))
            self.waiting(count)
        self.projects = (("first", 1), ("second", 1))
        self.write_settings(slots=2)
        self.work.unlink()
        self.assertTrue(wait_until(lambda: order.exists() and order.read_text(), PATIENCE))
        self.assertEqual(order.read_text().split(), ["second"])
        self.ends_well(jobs[2])
        self.ends_well(jobs[1])
        self.ends_well(jobs[0])
        self.assertEqual(order.read_text().split(), ["second", "first"])

    def test_fewer_slots_count_the_jobs_in_the_higher_ones(self):
        """The job in slot 1 ends last. Slot 0 is free before, and it is one slot too many."""
        self.projects = (("first", 2),)
        self.write_settings(slots=2)
        jobs = [self.blocked()]
        self.assertTrue(wait_until(lambda: self.running(1), PATIENCE))
        jobs.append(self.blocked())
        self.assertTrue(wait_until(lambda: self.running(2), PATIENCE))
        self.projects = (("first", 1),)
        self.write_settings(slots=1)
        waits = self.start("true")
        self.ends_well(jobs[0])
        self.still_waits(waits)
        self.assertIsNone(jobs[1].poll())
        self.ends_well(jobs[1])
        self.ends_well(waits)

    def test_a_folder_that_git_is_too_slow_about_counts_as_of_no_project(self):
        heavy, said = self.module(), io.StringIO()
        slow = heavy.shares.Slow("git gave no answer about /x")
        with (
            mock.patch.object(heavy.shares, "project_of", side_effect=slow),
            contextlib.redirect_stderr(said),
        ):
            self.assertEqual(heavy.own_words()["project"], "others")
        self.assertIn("git gave no answer about /x, 3 times", said.getvalue())

    def test_a_wrong_entry_is_told_and_holds_no_job(self):
        text = self.settings.read_text()
        self.settings.write_text(text.replace("slots = 1\n", "slots = 1\nsettings = false\n", 1))
        said = self.ends_well(self.start("true", cwd=self.folder / "second"))
        self.assertIn(f"the entry of second in {self.settings} is wrong", said)
        self.assertNotIn("is wrong", self.ends_well(self.start("true")))

    def old_lock(self, name):
        """Hold a file as the queue before the shares does: without a word in it."""
        (self.slots / "line").mkdir(exist_ok=True)
        held = open(self.slots / name, "w")  # noqa: SIM115 - held by the test
        self.addCleanup(held.close)
        fcntl.flock(held, fcntl.LOCK_EX)
        return held

    def test_a_slot_of_the_old_queue_is_never_handed_out(self):
        for index in (0, 2):
            self.old_lock(f"slot-{index}")
        jobs = [self.blocked() for _ in range(2)]
        self.assertTrue(wait_until(lambda: self.running(2), PATIENCE))
        said = " ".join(self.ends_well(job) for job in jobs)
        self.assertIn("slot 1 after", said)
        self.assertIn("slot 3 after", said)

    def words_in(self, name, project):
        """Hold a file as a live job of PROJECT does."""
        held = self.old_lock(name)
        words = {"project": project, "folder": str(self.folder), "pid": os.getpid()}
        held.write(json.dumps(words | {"since": time.time()}))
        held.flush()
        return Path(held.name), held

    def test_a_slot_freed_between_two_looks_goes_to_the_project_that_is_owed_it(self):
        """While both hold their share the older job is next. The freed slot changes that."""
        self.projects = (("first", 1), ("second", 1))
        self.write_settings(slots=2)
        heavy = self.module()
        self.enterContext(mock.patch.object(heavy, "memory_left", return_value=80))
        settings, look = heavy.settings_now(), heavy.shares.holders
        older, _ = self.words_in(f"line/{time.time_ns()}-1", "first")
        owed, _ = self.words_in(f"line/{time.time_ns()}-2", "second")
        self.words_in("slot-0", "first")
        for before in range(4):
            slot, leaves = self.words_in("slot-1", "second")
            looks = iter(range(before))

            def then_free(*words, looks=looks, leaves=leaves):
                """Free the slot after so many looks at the slots."""
                if next(looks, None) is None:
                    leaves.close()
                return look(*words)

            with self.subTest(looks=before):
                with mock.patch.object(heavy.shares, "holders", then_free):
                    self.assertIsNone(heavy.choose_slot(None, older, settings))
                leaves.close()
                self.assertFalse(alive(slot), "the slot stays locked")
                with heavy.choose_slot(None, owed, settings) as handle:
                    self.assertEqual(Path(handle.name), slot)

    def test_the_first_job_of_the_old_line_goes_before_the_new_ones(self):
        ticket = self.old_lock(f"line/{time.time_ns()}-1")
        job = self.start("true")
        self.assertTrue(
            wait_until(lambda: len(list((self.slots / "line").glob("*"))) == 2, PATIENCE)
        )
        self.still_waits(job)
        ticket.close()
        self.ends_well(job)

    def test_an_old_job_behind_a_new_one_does_not_hold_it(self):
        self.old_lock(f"line/{time.time_ns() + 60 * 10**9}-1")
        self.ends_well(self.start("true"))

    def test_a_killed_job_leaves_the_line(self):
        self.work.write_text("Work.\n")
        first = self.start("true")
        self.waiting(1)
        first.kill()
        first.communicate()
        self.work.unlink()
        self.ends_well(self.start("true"))

    def test_a_job_that_ends_takes_its_words_out_of_the_slot(self):
        job = self.blocked()
        slot = self.slots / "slot-0"
        self.assertTrue(wait_until(lambda: self.running(1), PATIENCE))
        said = json.loads(slot.read_text())
        self.assertEqual((said["project"], said["folder"]), ("first", str(self.first)))
        self.assertEqual(said["pid"], job.pid)
        self.ends_well(job)
        self.assertEqual(slot.read_text(), "")

    def test_one_start_at_a_time(self):
        """The slot of the first job fills its share: the second is next before the first runs."""
        self.projects = (("first", 1), ("second", 5))
        self.write_settings()
        self.keeper.stick()
        self.mark.touch()
        jobs = [self.start("true")]
        self.assertTrue(wait_until(lambda: self.taken() == 1, PATIENCE))
        jobs.append(self.start("true", cwd=self.folder / "second"))
        self.still_waits(jobs[-1])
        self.assertEqual(self.taken(), 1)
        self.keeper.go.set()
        for job in jobs:
            self.ends_well(job)


class LeftBehind(Machine):
    """A slot belongs to the work: it stays taken until the last process of the job has ended."""

    projects = (("first", 1),)

    def setUp(self):
        super().setUp()
        self.write_settings(slots=1)

    def test_a_killed_queue_program_keeps_the_slot_for_its_job(self):
        job = self.start(*hold(self.token, 1))
        self.assertTrue(wait_until(lambda: self.running(1), PATIENCE))
        self.assertTrue(wait_until(lambda: len(pids_with(self.token)) == 2, PATIENCE))
        job.kill()
        job.wait()
        waits = self.start("true")
        self.still_waits(waits)
        [orphan] = pids_with(self.token)
        os.kill(orphan, signal.SIGKILL)
        self.ends_well(waits)
        job.communicate()

    def test_a_killed_queue_program_leaves_both_limits_in_force(self):
        planted, ready = self.folder / "planted", self.folder / "ready"
        line = f"globals()['group_memory'] = lambda _: [(int(open({str(planted)!r}).read()), 'x')]"
        for name, size, level in (("the job grows", 2**30, 70), ("the level falls", 1, 14)):
            with self.subTest(name):
                self.level.write_text("70\n")
                planted.write_text("1")
                ready.unlink(missing_ok=True)
                script = f"touch '{ready}'; exec \"$@\""
                program = self.changed_keeper("let_go()", line)
                job = self.start("sh", "-c", script, "sh", *hold(self.token, 1), program=program)
                self.assertTrue(wait_until(ready.exists, PATIENCE))
                job.kill()
                job.wait()
                self.swap(planted, str(size))
                self.swap(self.level, f"{level}\n")
                self.assertTrue(self.slot_is_free(), "the build goes on without a limit")
                self.assertEqual(pids_with(self.token), [])
                job.communicate()

    def swap(self, path, text):
        """Change a planted reading in one step: a reader never finds it empty."""
        new = path.with_suffix(".new")
        new.write_text(text)
        new.replace(path)

    def slot_is_free(self):
        return wait_until(lambda: not alive(self.slots / "slot-0"), PATIENCE)

    def words_of_the_job(self):
        """Wait for the command and return what its slot says about it."""
        self.assertTrue(wait_until(lambda: self.running(1), PATIENCE))
        slot = self.slots / "slot-0"
        self.assertTrue(wait_until(lambda: '"group"' in slot.read_text(), PATIENCE))
        return json.loads(slot.read_text())

    def test_an_ended_leader_that_still_counts_as_alive(self):
        """Linux counts it until it is reaped. On macOS the keeper of this test does so too."""
        program = self.program
        if sys.platform == "darwin":
            line = "globals()['lives'] = lambda group: bool(group_members(group))"
            program = self.changed_keeper("let_go()", f"sys.platform = 'linux'; {line}")
        job = self.start(*hold(self.token, 1), program=program)
        self.addCleanup(job.kill)
        self.words_of_the_job()
        self.swap(self.level, "12\n")
        _, errors = job.communicate(timeout=PATIENCE)
        self.assertEqual(job.returncode, 75, errors)
        self.assertRegex((self.slots / "finished.log").read_text(), r"exit 75 peak \d")

    def test_a_stopped_command_has_not_ended(self):
        job = self.start("sh", "-c", "kill -STOP $$; exit 7")
        self.addCleanup(job.kill)
        group = self.words_of_the_job()["group"]
        state = ["ps", "-o", "stat=", "-p", str(group)]
        self.assertTrue(wait_until(lambda: b"T" in subprocess.check_output(state), PATIENCE))
        with self.assertRaises(subprocess.TimeoutExpired):
            job.wait(0.5)
        os.kill(group, signal.SIGCONT)
        _, errors = job.communicate(timeout=PATIENCE)
        self.assertEqual(job.returncode, 7, errors)

    def test_a_command_that_ends_during_a_low_reading_keeps_its_code_and_not_its_children(self):
        runs, asked = self.folder / "runs", self.folder / "asked"
        low = f"touch '{asked}'; sleep 0.3; echo 12"
        self.fake("sysctl", f"if test -e '{runs}' -a ! -e '{asked}'; then {low}; else echo 70; fi")
        script = (
            f"\"$@\" </dev/null >/dev/null 2>&1 & touch '{runs}'; "
            f"until test -e '{asked}'; do sleep 0.01; done; exit 7"
        )
        code, errors, _ = self.finish("sh", "-c", script, "sh", *hold(self.token, 1))
        self.assertEqual(code, 7, errors)
        self.assertTrue(self.slot_is_free(), "the child goes on below the floor")
        self.assertEqual(pids_with(self.token), [])

    def test_a_keeper_with_an_unexpected_error_ends_the_group_first(self):
        broken = self.folder / "broken"
        line = f"lambda _: [] if not os.path.exists({str(broken)!r}) else 1 / 0"
        program = self.changed_keeper("let_go()", f"globals()['group_memory'] = {line}")
        job = self.start(*hold(self.token, 1), program=program)
        self.words_of_the_job()
        job.kill()
        job.wait()
        broken.touch()
        self.assertTrue(self.slot_is_free())
        self.assertEqual(pids_with(self.token), [])
        job.communicate()

    def test_a_group_ends_also_when_nobody_can_ask_for_its_leader(self):
        broken = self.folder / "broken"
        fails = (
            "end.__defaults__ = (0.2, None); "
            f"fails = lambda *_: 1 / 0 if os.path.exists({str(broken)!r}) else None; "
            "globals()['exit_code'] = fails"
        )
        cases = [fails]
        if sys.platform == "darwin":
            cases.append(f"{fails}; job.poll = fails; sys.platform = 'linux'")
        for line in cases:
            with self.subTest(line):
                broken.unlink(missing_ok=True)
                program = self.changed_keeper("let_go()", line)
                script = "trap '' TERM; while :; do sleep 0.1; done"
                job = self.start("sh", "-c", script, self.token, program=program)
                self.words_of_the_job()
                job.kill()
                job.wait()
                broken.touch()
                self.assertTrue(self.slot_is_free())
                self.assertEqual(pids_with(self.token), [])
                job.communicate()

    def test_processes_left_behind_without_a_reader_keep_the_record(self):
        go = self.folder / "go"
        script = (
            f"\"$@\" </dev/null >/dev/null 2>&1 & until test -e '{go}'; do sleep 0.01; done; exit 7"
        )
        job = self.start("sh", "-c", script, "sh", *hold(self.token, 1))
        self.addCleanup(job.stdout.close)
        self.words_of_the_job()
        job.stderr.close()
        go.touch()
        self.assertEqual(job.wait(PATIENCE), 7)
        self.assertIn("exit 7 ", (self.slots / "finished.log").read_text())
        self.assertTrue(alive(self.slots / "slot-0"))

    def test_a_message_without_a_reader_does_not_stop_the_clean_up(self):
        job = self.start(*hold(self.token, 1))
        self.addCleanup(job.stdout.close)
        group = self.words_of_the_job()["group"]
        job.stderr.close()
        holder = subprocess.check_output(["ps", "-o", "ppid=", "-p", str(group)])
        os.kill(int(holder), signal.SIGKILL)
        self.assertEqual(job.wait(PATIENCE), 1)
        self.assertEqual(pids_with(self.token), [])
        self.assertIn("exit 1 ", (self.slots / "finished.log").read_text())

    def test_a_queue_program_that_dies_right_after_the_start(self):
        program = self.folder / "dies.py"
        self.write_launcher(program, "load()")
        program.write_text(DIES + program.read_text())
        job = self.start(*hold(self.token, 1), program=program)
        job.wait(timeout=PATIENCE)
        self.assertEqual(job.returncode, -signal.SIGKILL)
        self.assertTrue(wait_until(lambda: pids_with(self.token), PATIENCE))
        self.assertTrue(alive(self.slots / "slot-0"), "the job runs, and nobody holds its slot")
        waits = self.start("true")
        self.still_waits(waits)
        for pid in pids_with(self.token):
            os.kill(pid, signal.SIGKILL)
        self.ends_well(waits)
        job.communicate()

    def changed_keeper(self, place, line):
        """Return a queue program whose keeper does LINE before PLACE."""
        program = self.folder / "other.py"
        self.write_launcher(program, f"load_with_keeper({place!r}, {line!r})")
        return program

    def with_keeper(self, place, line, *command):
        """Run a command, or else a long one, whose keeper does LINE before PLACE."""
        program = self.changed_keeper(place, line)
        return self.finish(*command or hold(self.token, 1), program=program)[:2]

    def test_a_stop_request_before_the_command_has_started(self):
        code, errors = self.with_keeper("job = subprocess", "os.kill(os.getppid(), 15)")
        self.assertEqual(code, 128 + signal.SIGTERM, errors)
        self.assertFalse(pids_with(self.token))
        self.ends_well(self.start("true"))

    def test_a_keeper_that_dies_right_after_the_start(self):
        code, errors = self.with_keeper("let_go()", "os.kill(os.getpid(), 9)")
        self.assertEqual(code, 1)
        self.assertIn("Somebody ended the program that holds the slot of this command.", errors)
        self.assertFalse(pids_with(self.token))
        self.ends_well(self.start("true"))

    def test_a_keeper_that_dies_after_the_command_and_before_its_group(self):
        script = '"$@" </dev/null >/dev/null 2>&1 & exit 0'
        command = ["sh", "-c", script, "sh", *hold(self.token, 1)]
        code, errors = self.with_keeper(
            "cause = self.sample()", "if code is not None: os.kill(os.getpid(), 9)", *command
        )
        self.assertFalse(pids_with(self.token), "the slot is free, and a process of the job lives")
        self.assertEqual(code, 1)
        self.assertIn("Somebody ended the program that holds the slot of this command.", errors)
        self.ends_well(self.start("true"))

    def test_a_keeper_without_a_whole_order_starts_nothing(self):
        limits = {"words": {}, "limit": 2**30, "floor": 0}
        order = json.dumps({"command": ["touch", str(self.folder / "ran")]} | limits)
        for said, starts in ((order[:-1], False), (order, False), (order + "\n", True)):
            ours, theirs = socket.socketpair()
            with ours, theirs, open(self.slots / "slot-0", "a") as slot:
                numbers = (slot.fileno(), theirs.fileno())
                keeper = subprocess.Popen(
                    [sys.executable, str(HERE / "keeper.py"), *map(str, numbers)], pass_fds=numbers
                )
                ours.sendall(said.encode())
                ours.shutdown(socket.SHUT_WR)
                self.assertEqual(keeper.wait(PATIENCE), 0)
            self.assertEqual((self.folder / "ran").exists(), starts, said)

    def test_a_process_that_the_command_leaves_behind_keeps_the_slot(self):
        script = '"$@" </dev/null >/dev/null 2>&1 & exit 7'
        code, errors, _ = self.finish("sh", "-c", script, "sh", *hold(self.token, 1))
        self.assertEqual(code, 7)
        self.assertRegex(errors, r"left processes behind in the group \d+\. Slot 0 stays taken")
        waits = self.start("true")
        self.still_waits(waits)
        self.assertTrue(alive(self.slots / "slot-0"))
        if sys.platform == "darwin":
            group = errors.partition("in the group ")[2].partition(".")[0]
            state = subprocess.check_output(["ps", "-o", "stat=", "-p", group], text=True)
            self.assertIn("Z", state, "another process can get the id of this group")
        (orphan,) = pids_with(self.token)
        os.kill(orphan, signal.SIGKILL)
        self.assertNotIn("left processes behind", self.ends_well(waits))

    def test_a_daemon_with_a_group_of_its_own_keeps_no_slot(self):
        script = "import subprocess, sys; subprocess.Popen(sys.argv[1:], start_new_session=True)"
        code, errors, _ = self.finish(
            "sh", "-c", 'exec "$@" >/dev/null 2>&1 </dev/null', "sh",
            sys.executable, "-c", script, *hold(self.token, 1),
        )  # fmt: skip
        self.assertEqual(code, 0, errors)
        self.assertNotIn("left processes behind", errors)
        self.ends_well(self.start("true"))
        self.assertTrue(pids_with(self.token))


if __name__ == "__main__":
    unittest.main()
