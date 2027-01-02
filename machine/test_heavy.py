"""Tests of the queue: the tests that it had before the shares, on a private machine."""

import fcntl
import json
import os
import shlex
import signal
import subprocess
import sys
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import keeper
from shares import alive
from stand_ins import HERE, INIT, PATIENCE, Machine, git, hold, pids_with, wait_until


class HeavyTest(Machine):
    def test_returns_the_exit_code_and_records_the_peak(self):
        code, _, _ = self.finish("bash", "-c", "exit 7")
        self.assertEqual(code, 7)
        self.assertRegex((self.slots / "finished.log").read_text(), r"exit 7 peak \d+\.\dGB ")

    def test_finish_includes_the_start_commit_and_both_durations(self):
        git("-C", str(self.first), "commit", "-q", "--allow-empty", "-m", "Start")
        head = subprocess.check_output(
            ["git", "-C", self.first, "rev-parse", "HEAD"], text=True
        ).strip()
        log = self.slots / "finished.log"
        old = "01:00 exit 0 peak 1.0GB old job\n"
        log.write_text(old)
        self.assertEqual(self.finish("sh", "-c", "sleep 0.2")[0], 0)
        self.assertTrue(log.read_text().startswith(old))
        self.assertRegex(
            log.read_text(),
            rf"\d{{4}}-\d\d-\d\d \d\d:\d\d exit 0 peak .* ran [0-9.]+s waited [0-9.]+s commit {head} ",
        )

    def test_full_finish_log_preserves_the_command_result(self):
        self.program.write_text(
            self.program.read_text().replace(
                "    main()",
                """    import errno
    from unittest.mock import patch
    heavy = stand_ins.load()
    append = heavy.safe_write.append
    def full(name, *args, **kwargs):
        if name == heavy.DIRECTORY / "finished.log":
            raise OSError(errno.ENOSPC, "no space")
        return append(name, *args, **kwargs)
    with patch.object(heavy.safe_write, "append", full):
        heavy.main()""",
            )
        )
        for expected in (0, 7, 75):
            with self.subTest(expected):
                job = self.start("sh", "-c", f"echo done; exit {expected}")
                out, errors = job.communicate(timeout=PATIENCE)
                self.assertEqual(job.returncode, expected, errors)
                self.assertEqual(out, "done\n")
                self.assertIn("finished.log", errors)
                self.assertIn("no space", errors)

    def test_lets_a_job_below_the_limit_finish(self):
        code, errors, _ = self.finish(*hold(self.token, 100, seconds=3))
        self.assertEqual(code, 0)
        self.assertNotIn("stopped", errors)

    def test_stops_one_process_above_the_limit(self):
        code, errors, _ = self.finish(*hold(self.token, 700))
        self.assertEqual(code, 75)
        self.assertIn("the limit is", errors)
        self.assertEqual(pids_with(self.token), [])

    def test_adds_up_the_children_of_one_command(self):
        each = shlex.join(hold(self.token, 200))
        code, errors, _ = self.finish("bash", "-c", f"{each} & {each} & wait")
        self.assertEqual(code, 75)
        self.assertIn("the limit is", errors)
        self.assertEqual(pids_with(self.token), [])

    def test_the_keeper_limits_a_child_after_its_parent_exits(self):
        self.program.write_text(
            self.program.read_text().replace(
                "main = stand_ins.load().main",
                "heavy = stand_ins.load()\nheavy.JOB_LIMIT = 12 * 2**20\nmain = heavy.main",
            )
        )
        child = """import os, time
if os.fork():
    os._exit(0)
with open("ready", "w") as ready:
    ready.write(str(os.getpid()))
time.sleep(0.2)
block = os.urandom(2**20) * 40
time.sleep(2.2)
open("done", "w").close()
"""
        job = self.start(sys.executable, "-c", child)
        slot = self.slots / "slot-0"
        self.assertTrue(wait_until((self.first / "ready").exists, PATIENCE))
        self.assertTrue(alive(slot))
        self.ends_well(job)
        self.assertTrue(wait_until(lambda: not alive(slot), PATIENCE))
        with self.assertRaises(ProcessLookupError):
            os.kill(int((self.first / "ready").read_text()), 0)
        self.assertFalse((self.first / "done").exists())

    def test_failed_memory_samples_stop_the_group(self):
        started = self.first / "started"
        for failure in ("exit 1", "echo bad", "echo 101", "exec sleep 10"):
            with self.subTest(failure):
                self.fake("sysctl", f"if test -e '{started}'; then {failure}; fi; echo 80")
                (self.first / "done").unlink(missing_ok=True)
                delay = 6 if "sleep" in failure else 2
                code, errors, _ = self.finish(
                    "sh", "-c", f"touch started; sleep {delay}; touch done"
                )
                started.unlink()
                self.assertEqual(code, 75, errors)
                self.assertIn("memory reading", errors)
                self.assertFalse((self.first / "done").exists())
                self.assertIn("exit 75", (self.slots / "finished.log").read_text())

    def test_one_bad_sample_does_not_end_the_job(self):
        started = self.first / "started"
        self.fake("sysctl", f"if test -e '{started}'; then rm '{started}'; exit 1; fi; echo 80")
        code, errors, _ = self.finish("sh", "-c", "touch started; sleep 2")
        self.assertEqual(code, 0, errors)
        self.assertFalse(started.exists())

    def test_a_command_that_ends_during_a_bad_reading_keeps_its_exit_code(self):
        runs, asked = self.folder / "runs", self.folder / "asked"
        self.fake("sysctl", f"if test -e '{runs}'; then touch '{asked}'; exit 1; fi; echo 80")
        script = f"touch '{runs}'; until test -e '{asked}'; do sleep 0.01; done; exit 7"
        code, errors, _ = self.finish("sh", "-c", script)
        self.assertEqual(code, 7, errors)
        self.assertNotIn("stopped", errors)

    def test_a_fast_fall_of_the_level_ends_every_build(self):
        looks = self.folder / "looks"
        self.fake("sysctl", f"echo >> '{looks}'; exec cat '{self.level}'")
        self.level.write_text("31\n")
        builds = [self.start(*hold(self.token, 1)) for _ in range(3)]
        self.assertTrue(wait_until(lambda: self.running(3), PATIENCE))
        for level in (20, 15):
            self.level.write_text(f"{level}\n")
            looks.write_text("")
            self.assertTrue(wait_until(lambda: len(looks.read_text()) >= 6, PATIENCE))
            self.assertEqual([build.poll() for build in builds], [None] * 3)
        self.level.write_text("12\n")
        fell = time.monotonic()
        for build in builds:
            _, errors = build.communicate(timeout=PATIENCE)
            self.assertEqual(build.returncode, 75, errors)
            self.assertIn("Only 12% of the machine's memory is left", errors)
        self.assertLess(time.monotonic() - fell, 7)
        self.assertEqual(pids_with(self.token), [])

    def test_a_group_that_ignores_the_request_is_forced(self):
        ready = self.folder / "ready"
        script = f"trap '' TERM; touch '{ready}'; while :; do sleep 0.1; done"
        child = subprocess.Popen(["sh", "-c", script], process_group=0)
        self.addCleanup(child.wait)
        self.addCleanup(child.kill)
        self.assertTrue(wait_until(ready.exists, PATIENCE))
        # The parent takes the exit code, as the system does for a command without its keeper.
        reaper = threading.Thread(target=child.wait)
        reaper.start()
        keeper.end(child.pid, grace=0.2)
        reaper.join(PATIENCE)
        self.assertEqual(child.returncode, -signal.SIGKILL)

    def test_passes_a_stop_request_on_to_the_command(self):
        job = self.start(*hold(self.token, 10))
        self.assertTrue(wait_until(lambda: set(pids_with(self.token)) - {job.pid}, PATIENCE))
        self.assertTrue(wait_until(lambda: self.running(1), PATIENCE))
        job.terminate()
        job.communicate(timeout=PATIENCE)
        self.assertTrue(wait_until(lambda: not pids_with(self.token), PATIENCE))

    def test_serves_the_oldest_first_from_any_folder(self):
        self.projects = (("first", 3),)
        self.write_settings(slots=3)
        gate = self.slots / "CLOSED"
        gate.write_text("Test.")
        order = self.folder / "order"
        line = self.slots / "line"
        jobs = []
        for number, folder in enumerate(("codex-other", "codex-part-226", "a", "b", "c", "d")):
            place = self.first / folder
            place.mkdir()
            job = self.blocked(cwd=place, before=f"echo {number} >> '{order}'; ")
            jobs.append(job)
            self.assertTrue(
                wait_until(
                    lambda pid=job.pid: any(alive(p) for p in line.glob(f"*-{pid}")), PATIENCE
                ),
                f"job {number} never held a queue ticket",
            )
        gate.unlink()
        self.assertTrue(
            wait_until(lambda: order.exists() and len(order.read_text().split()) == 3, PATIENCE)
        )
        self.assertCountEqual(order.read_text().split(), ["0", "1", "2"])
        for job in jobs:
            self.ends_well(job)

    def test_measures_the_memory_a_process_holds(self):
        child = subprocess.Popen(hold(self.token, 400))
        self.addCleanup(child.wait)
        self.addCleanup(child.kill)
        self.assertTrue(wait_until(lambda: keeper.footprint(child.pid) > 380 * 2**20, PATIENCE))
        self.assertLess(keeper.footprint(child.pid), 520 * 2**20)


class QueueTest(Machine):
    """What the queue does without a fresh mark and with a gate file."""

    def refused(self, words):
        ran = self.folder / "ran"
        code, errors, _ = self.finish("touch", str(ran))
        self.assertEqual(code, 69, errors)
        self.assertIn(words, errors)
        self.assertIn(f"python3 -B {HERE / 'watch-memory.py'} start", errors)
        self.assertEqual(len(errors.strip().splitlines()), 1, errors)
        self.assertFalse(ran.exists())

    def test_no_mark(self):
        self.keeper.stick()
        self.mark.unlink()
        self.write_launcher(self.program, "load_stuck()")
        self.refused("has left no mark")

    def test_a_dead_alarm_with_a_fresh_mark(self):
        self.keeper.die()
        self.mark.touch()
        self.refused("does not run")

    def test_a_free_lock_refuses_at_once(self):
        heavy = self.module()
        self.keeper.die()
        heavy.time.sleep = lambda _: self.fail("waited for a dead alarm")
        with self.assertRaises(SystemExit) as end:
            heavy.refuse_unwatched()
        self.assertEqual(end.exception.code, 69)

    def test_a_stuck_alarm_with_a_fresh_mark(self):
        self.write_launcher(self.program, "load_stuck()")
        self.write_settings("[alarm]\nround_seconds = 3\n")
        self.keeper.stick()
        self.mark.touch()
        code, errors, _ = self.finish("true")
        self.assertEqual(code, 69, errors)
        self.assertIn("left its last mark", errors)

    def test_a_mark_that_was_there_does_not_answer(self):
        heavy = self.module()
        self.keeper.stick()
        self.mark.touch()
        job = self.start("true")
        self.still_waits(job, 0.2)
        self.assertIsNone(heavy.alarm_fault())
        self.keeper.go.set()
        self.ends_well(job)

    def test_a_clock_rollback_does_not_block_the_next_waiter(self):
        self.write_settings("[alarm]\nround_seconds = 1\n")
        self.program.write_text(
            self.program.read_text().replace(
                "    main()",
                """    time = main.__globals__["time"]
    now = time.time_ns
    def rollback():
        if sys._getframe(1).f_code.co_name == "wait_for_look":
            time.time_ns = now
            return now() + 86400 * 10**9
        return now()
    time.time_ns = rollback
    main()""",
            )
        )
        jobs = [self.start("true") for _ in range(2)]
        for job in jobs:
            self.addCleanup(job.communicate)
            self.addCleanup(job.kill)
        for job in jobs:
            self.ends_well(job, seconds=9)

    def test_the_age_of_a_mark(self):
        heavy = self.module()
        self.keeper.stick()
        now = time.time_ns()
        heavy.time.time_ns = lambda: now
        for age, fault in ((1, None), (40, None), (50, "left its last mark"), (-4, "future")):
            with self.subTest(age):
                when = now / 10**9 - age
                os.utime(self.mark, (when, when))
                self.assertEqual(heavy.alarm_fault() is None, fault is None)
                self.assertIn(fault or "", heavy.alarm_fault() or "")

    def test_an_alarm_that_comes_within_seconds(self):
        self.keeper.stick()
        self.mark.unlink()
        job = self.start("true")
        self.still_waits(job, 0.5)
        self.keeper.go.set()
        self.ends_well(job)

    def test_settings_that_cannot_be_used(self):
        cases = {
            "no file": None,
            "no toml": "[alarm\n",
            "no table": "alarm = 1\n",
            "unknown key": '[alarm]\nround_seconds = 15\nlocks = "/other"\n',
        }
        cases |= {
            f"moved {key}": f'[alarm]\nround_seconds = 15\n{key} = "/other"\n'
            for key in ("mark", "lock", "log")
        }
        cases |= {
            value: f"[alarm]\nround_seconds = {value}\n"
            for value in ("0", "31", "true", "inf", '"15"')
        }
        for name, text in cases.items():
            with self.subTest(name):
                self.write_settings(text or "")
                if text is None:
                    self.settings.unlink()
                code, errors, _ = self.finish("true")
                self.assertNotEqual(code, 0)
                unread = "^REFUSED: cannot read the settings"
                table = r"nothing starts, the table \[alarm\]"
                self.assertRegex(errors, unread if name in ("no file", "no toml") else table)

    def test_the_command_does_not_choose_the_settings(self):
        other = self.folder / "other.toml"
        other.write_text("[alarm]\nround_seconds = 99\n")
        self.environment |= {"FACTORY_SETTINGS": str(other), "FACTORY_MACHINE": str(other)}
        out = self.folder / "out"
        code, errors, _ = self.finish(
            "sh", "-c", f'echo "$FACTORY_SETTINGS $*" > {out}', "sh", "--settings", str(other)
        )
        self.assertEqual(code, 0, errors)
        self.assertEqual(out.read_text(), f"{other} --settings {other}\n")

    def test_the_machines_of_github_stop_no_build(self):
        for number in (20, 0):
            with self.subTest(number):
                self.write_settings(f"[github]\nmachines = {number}\n")
                code, errors, _ = self.finish("true")
                self.assertEqual(code, 0, errors)

    def test_a_command_waits_for_free_disk_and_what_runs_goes_on(self):
        runs = self.blocked()
        self.assertTrue(wait_until(lambda: self.running(1), PATIENCE))
        planted = self.folder / "free-gib"
        planted.write_text("49.9")
        waits = self.start("true")
        self.still_waits(waits)
        self.assertIsNone(runs.poll())
        planted.write_text("50")
        self.assertIn("Less than 50 GiB of disk is free", self.ends_well(waits))
        runs.stdin.close()
        self.ends_well(runs)

    def test_the_settings_give_the_memory_of_one_job(self):
        words = [sys.executable, "-B", "-c", "import heavy; print(heavy.JOB_LIMIT)"]
        named = os.environ | {"FACTORY_MACHINE": str(self.settings)}
        old = self.settings.read_text()
        for line, limit in (("", 14), ("job_gb = 2\n", 2)):
            self.settings.write_text(old.replace("[queue]\n", "[queue]\n" + line))
            with self.subTest(limit):
                said = subprocess.check_output(words, cwd=HERE, env=named, text=True)
                self.assertEqual(int(said), limit * 2**30)

    def test_the_table_may_name_the_files_of_the_alarm(self):
        rows = [
            f'{key} = "{path}"\n'
            for key, path in (
                ("mark", self.mark),
                ("lock", self.lock),
                ("log", self.folder / "memory-alarm.log"),
            )
        ]
        self.write_settings("[alarm]\n" + "".join(rows))
        self.assertEqual(self.finish("true")[0], 0)

    def test_without_a_table_the_same_rules_hold(self):
        self.write_settings()
        self.assertEqual(self.module().round_seconds(), 15)
        self.assertEqual(self.finish("true")[0], 0)

    def test_each_gate_file_alone(self):
        for gate, words in (
            (self.danger, "because of danger"),
            (self.work, "for work"),
            (self.memory, "Nothing to do: the memory alarm opens it by itself"),
        ):
            with self.subTest(gate.name):
                gate.write_text("Test reason.\n")
                job = self.start("true")
                self.still_waits(job)
                gate.unlink()
                errors = self.ends_well(job)
                self.assertIn(words, errors)
                self.assertIn("Test reason.", errors)

    def test_both_files(self):
        for first, last in ((self.work, self.danger), (self.danger, self.work)):
            with self.subTest(f"{first.name} goes first"):
                self.danger.write_text("Danger.\n")
                self.work.write_text("Work.\n")
                job = self.start("true")
                self.still_waits(job)
                first.unlink()
                self.still_waits(job)
                last.unlink()
                self.ends_well(job)

    def test_a_gate_file_that_cannot_be_read(self):
        self.danger.symlink_to(self.folder / "nowhere")
        job = self.start("true")
        self.still_waits(job)
        self.danger.unlink()
        self.assertIn("because of danger", self.ends_well(job))

    def test_danger_while_waiting(self):
        self.level.write_text("29\n")
        job = self.start("true")
        self.still_waits(job)
        self.danger.write_text("Memory.\n")
        self.level.write_text("70\n")
        self.still_waits(job)
        self.danger.unlink()
        self.assertIn("Memory.", self.ends_well(job))

    def test_danger_just_before_the_start(self):
        self.fake_second_look(f"echo Late. > '{self.danger}'")
        job = self.start("true")
        self.still_waits(job)
        self.fake("sysctl", f"exec cat '{self.level}'")
        self.danger.unlink()
        self.assertIn("Late.", self.ends_well(job))

    def test_a_start_needs_thirty_percent_and_nothing_else_counts(self):
        self.write_settings(slots=10)
        heavy = self.module()
        heavy.JOB_LIMIT = 14 * 2**30
        for held in range(10):
            if held:
                self.old_slot(held - 1)
            with self.subTest(held=held):
                with mock.patch.object(heavy, "memory_left", return_value=29):
                    self.assertIsNone(heavy.free_slot(None, 10))
                with (
                    mock.patch.object(heavy, "memory_left", side_effect=[30, 29, 30]),
                    heavy.free_slot(None, 10) as slot,
                ):
                    self.assertEqual(Path(slot.name).name, f"slot-{held}")
                    self.assertFalse(heavy.still_ready(None, heavy.SETTINGS))
                    self.assertTrue(heavy.still_ready(None, heavy.SETTINGS))

    def test_the_tenth_command_waits_below_thirty_percent(self):
        self.write_settings(slots=10)
        for index in range(9):
            self.old_slot(index)
        self.level.write_text("29")
        job = self.start("true")
        self.still_waits(job)
        self.assertFalse(alive(self.slots / "slot-9"))
        self.level.write_text("30")
        self.assertIn("slot 9 after", self.ends_well(job))

    def test_ten_commands_run_and_the_eleventh_waits(self):
        self.write_settings(slots=10)
        self.level.write_text("30")
        jobs = [self.blocked() for _ in range(10)]
        self.assertTrue(wait_until(lambda: self.running(10), PATIENCE))
        eleventh = self.start("true")
        self.still_waits(eleventh)
        self.assertEqual(self.taken(), 10)
        said = [self.ends_well(job) for job in jobs]
        self.ends_well(eleventh)
        for index in range(10):
            self.assertEqual(sum(f"slot {index} after" in text for text in said), 1, index)

    def old_slot(self, index):
        """A running job of the previous queue still holds this lock and record."""
        slot = self.enterContext(open(self.slots / f"slot-{index}", "w"))
        fcntl.flock(slot, fcntl.LOCK_EX)
        words = {
            "project": "first",
            "folder": str(self.first),
            "pid": os.getpid(),
            "group": os.getpgrp(),
            "since": time.time(),
        }
        json.dump(words, slot)
        slot.flush()
        return slot

    def at_the_slot_message(self, index=0):
        """A command that has its slot and waits for the next look of the alarm."""
        self.keeper.stick()
        self.mark.touch()
        job = self.start("true")
        assert job.stderr is not None
        self.addCleanup(job.communicate)
        self.addCleanup(job.kill)
        self.assertIn(f": slot {index} after", job.stderr.readline())
        return job

    def waits_after_mark(self, job, index=0):
        self.keeper.go.set()
        self.assertTrue(wait_until(lambda: not alive(self.slots / f"slot-{index}"), PATIENCE))
        self.still_waits(job)

    def test_damaged_slots_stay_busy_and_allow_other_projects_to_run(self):
        self.projects = (("first", 1), ("second", 2))
        second = self.folder / "second"
        git(*INIT, "-q", str(second))
        self.write_settings(slots=3)
        slot = self.old_slot(0)
        good = json.loads(Path(slot.name).read_text())
        status = [
            sys.executable,
            "-B",
            str(HERE / "capacity.py"),
            "--settings",
            self.settings,
            "status",
            "--json",
        ]
        for record in (
            {"pid": os.getpid()},
            good | {"pid": 2**70},
            good | {"project": []},
            good | {"folder": False},
            good | {"group": -1},
            good | {"since": "bad"},
        ):
            with self.subTest(record):
                slot.seek(0)
                slot.truncate()
                json.dump(record, slot)
                slot.flush()
                result = subprocess.run(status, capture_output=True, text=True, check=False)
                code, errors, _ = self.finish("true", cwd=second)
                self.assertEqual(code, 0, errors)
                self.assertIn("slot 1 after", errors)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(json.loads(result.stdout)["running"], [{"slot": 0}])

    def test_an_incomplete_first_list_leaves_both_projects_in_the_normal_queue(self):
        self.projects = (("first", 1), ("second", 1))
        git(*INIT, "-q", str(self.folder / "second"))
        self.write_settings(slots=2)
        (self.slots / "FIRST").write_bytes(b"/path/caf\xc3")
        self.work.touch()
        jobs = [self.start("true", cwd=self.folder / name) for name, _ in self.projects]
        for job in jobs:
            self.addCleanup(job.communicate)
            self.addCleanup(job.kill)
        line = self.slots / "line"
        self.assertTrue(
            wait_until(
                lambda: len(self.tickets()) == 2 or any(job.poll() is not None for job in jobs),
                PATIENCE,
            )
        )
        for job in jobs:
            if job.poll() is not None:
                self.fail(job.communicate()[1])
        self.assertEqual(
            {json.loads(path.read_text())["project"] for path in line.glob("*")},
            {"first", "second"},
        )
        self.assertFalse(list(line.glob("0*")))
        self.work.unlink()
        for job in jobs:
            self.assertEqual(self.ends_well(job).count("FIRST"), 1)

    def test_fewer_slots_while_an_old_build_holds_a_higher_slot(self):
        self.projects = (("first", 3),)
        self.write_settings(slots=3)
        old = self.old_slot(2)
        job = self.at_the_slot_message()
        self.projects = (("first", 1),)
        self.write_settings(slots=1)
        self.waits_after_mark(job)
        self.assertTrue(alive(self.slots / "slot-2"))
        old.close()
        self.ends_well(job)

    def test_partial_settings_after_the_slot_message(self):
        job = self.at_the_slot_message()
        self.settings.write_text("[queue")
        self.waits_after_mark(job)
        self.write_settings()
        self.ends_well(job)

    def test_quiet_after_the_slot_message(self):
        job = self.at_the_slot_message()
        quiet = self.slots / "QUIET"
        quiet.write_text(str(self.folder))
        self.waits_after_mark(job)
        quiet.unlink()
        self.ends_well(job)

    def test_lower_memory_after_the_slot_message(self):
        self.write_settings(slots=10)
        for index in (0, 9):
            with self.subTest(index):
                self.level.write_text("30")
                for number in range(index):
                    self.old_slot(number)
                job = self.at_the_slot_message(index)
                self.level.write_text("29")
                self.waits_after_mark(job, index)
                self.level.write_text("30")
                self.ends_well(job)

    def test_danger_after_the_slot_message(self):
        job = self.at_the_slot_message()
        self.danger.write_text("Late.\n")
        self.keeper.go.set()
        self.still_waits(job)
        self.danger.unlink()
        self.assertIn("Late.", self.ends_well(job))

    def test_the_alarm_dies_after_the_slot_message(self):
        job = self.at_the_slot_message()
        self.keeper.die()
        _, errors = job.communicate(timeout=PATIENCE)
        self.assertEqual(job.returncode, 69, errors)

    def test_the_alarm_dies_during_the_final_memory_reading(self):
        self.lose_alarm_during("sysctl")

    def test_the_alarm_dies_while_reading_the_launch_commit(self):
        self.lose_alarm_during("git")

    def lose_alarm_during(self, program):
        ran, reading = self.folder / "ran", self.folder / "reading"
        self.keeper.stick()
        job = self.start("touch", ran)
        self.addCleanup(job.communicate)
        self.addCleanup(job.kill)
        self.assertIn(": slot 0 after", job.stderr.readline())
        script = (
            "import fcntl, sys\n"
            "open(sys.argv[1], 'w').close()\n"
            "fcntl.flock(open(sys.argv[2]), fcntl.LOCK_SH)\n"
            "print(80)"
        )
        self.fake(program, shlex.join([sys.executable, "-c", script, str(reading), str(self.lock)]))
        self.keeper.go.set()
        self.assertTrue(wait_until(reading.exists, PATIENCE))
        self.keeper.die()
        _, errors = job.communicate(timeout=PATIENCE)
        self.assertEqual((job.returncode, ran.exists()), (69, False), errors)

    def test_a_closed_gate_without_a_mark_refuses_at_once(self):
        self.keeper.die()
        self.work.write_text("Work.\n")
        self.refused("does not run")

    def test_a_waiting_job_looks_at_the_mark_again(self):
        self.keeper.go.set()
        self.work.write_text("Work.\n")
        job = self.start("true")
        self.still_waits(job)
        self.keeper.stick()
        self.mark.unlink()
        self.still_waits(job)
        self.work.unlink()
        _, errors = job.communicate(timeout=PATIENCE)
        self.assertEqual(job.returncode, 69, errors)

    def test_a_running_command_goes_on(self):
        self.keeper.go.set()
        runs = self.folder / "runs"
        job = self.blocked(before=f"touch '{runs}'; ")
        self.assertTrue(wait_until(runs.exists, PATIENCE))
        self.keeper.stick()
        self.mark.unlink()
        self.danger.write_text("Danger.\n")
        self.ends_well(job)
        self.danger.unlink()


if __name__ == "__main__":
    unittest.main()
