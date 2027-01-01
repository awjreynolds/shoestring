"""Tests of the memory alarm. ps, sysctl and pmset are stand-ins, and each round signals its end."""

import contextlib
import fcntl
import io
import os
import subprocess
import sys
import time
import types
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import notice
import stand_ins
from stand_ins import PATIENCE, Alarm, Machine, wait_until

PS = """case "$*" in *stat=*) exec /bin/ps "$@";; esac
echo "$PPID /python"
exec cat '{}'"""
ON_MAINS = "Now drawing from 'AC Power'\n -InternalBattery-0 99%; charged\n"
ON_BATTERY = "Now drawing from 'Battery Power'\n -InternalBattery-0 {}%; discharging\n"


class AlarmTest(Machine):
    def setUp(self):
        super().setUp()
        self.keeper.die()
        self.power, self.processes = self.folder / "power", self.folder / "processes"
        self.power.write_text(ON_MAINS)
        self.processes.write_text("1 /sbin/launchd\n")
        self.fake("pmset", f"exec cat '{self.power}'")
        self.fake("ps", PS.format(self.processes))
        for name in ("vm_stat", "top", "osascript"):
            self.fake(name, "exit 1")
        self.enterContext(mock.patch.dict(os.environ, PATH=self.environment["PATH"]))
        self.enterContext(mock.patch.object(notice, "Thread"))
        self.watcher = self.folder / "watch-memory.py"
        self.write_launcher(self.watcher, "load_alarm(__file__)")

    def alarm(self):
        self.mark.unlink(missing_ok=True)
        job = self.start(program=self.watcher)
        self.addCleanup(job.communicate)
        self.addCleanup(job.kill)
        return job

    def marks_again(self, seconds=PATIENCE):
        self.mark.unlink(missing_ok=True)
        return wait_until(self.mark.exists, seconds)

    def text_of(self, gate):
        """Wait for a gate file and its text: the alarm creates the file before it writes."""
        self.assertTrue(wait_until(gate.exists, PATIENCE))
        wait_until(gate.read_text, PATIENCE)
        return gate.read_text()

    def no_mark(self):
        """Finish any round already underway, then observe two complete failed rounds."""
        ended = self.folder / "round-ended"
        for number in range(3):
            ended.unlink(missing_ok=True)
            self.assertTrue(wait_until(ended.exists, PATIENCE))
            if number == 0:
                self.mark.unlink(missing_ok=True)
            else:
                self.assertFalse(self.mark.exists())

    def test_marks_each_good_round(self):
        self.alarm()
        self.assertTrue(self.marks_again())
        self.assertTrue(self.marks_again())
        self.assertFalse(self.memory.exists())

    def test_goes_on_after_a_danger(self):
        job = self.alarm()
        self.assertTrue(self.marks_again())
        self.level.write_text("24\n")
        self.assertIn("24% free", self.text_of(self.memory))
        self.assertTrue(self.marks_again())
        self.level.write_text("70\n")
        self.assertTrue(self.marks_again())
        self.assertTrue(self.memory.exists())
        self.memory.unlink()
        self.assertTrue(self.marks_again())
        self.assertFalse(self.memory.exists())
        self.level.write_text("10\n")
        self.assertTrue(wait_until(self.memory.exists, PATIENCE))
        self.assertIsNone(job.poll())

    def test_a_waiting_command_starts_after_the_gate_opened_by_itself(self):
        self.write_launcher(self.watcher, "load_alarm(__file__, OPEN_SECONDS=0.5)")
        self.level.write_text("24\n")
        self.alarm()
        self.text_of(self.memory)
        job = self.start("true")
        self.still_waits(job)
        self.level.write_text("29\n")
        self.still_waits(job)
        self.assertTrue(self.memory.exists())
        self.level.write_text("30\n")
        self.assertIn("Closed by the memory alarm", self.ends_well(job))
        self.assertFalse(self.memory.exists())

    def test_leaves_the_work_file_alone(self):
        self.work.write_text("Work.\n")
        self.level.write_text("10\n")
        self.alarm()
        self.assertTrue(wait_until(self.memory.exists, PATIENCE))
        self.assertEqual(self.work.read_text(), "Work.\n")

    def test_adds_up_the_build_processes(self):
        self.write_launcher(self.watcher, "load_alarm(__file__, TOTAL_LIMIT=0)")
        self.processes.write_text(f"{os.getpid()} /usr/bin/python\n")
        self.alarm()
        self.assertTrue(self.marks_again())
        self.assertFalse(self.memory.exists())
        self.processes.write_text(f"{os.getpid()} /usr/bin/lean\n")
        self.assertIn("% free, 1 build processes", self.text_of(self.memory))

    def test_two_builds_together_above_the_limit(self):
        """Each of the two is below the limit of 24 GB. The sum counts, not the largest."""
        self.module()
        self.addCleanup(sys.modules.pop, "heavy", None)
        alarm = stand_ins.load_alarm(self.watcher)
        for sizes, closed in (((11.9, 12), False), ((12.1, 12), True)):
            found = [(size, number, "lean") for number, size in enumerate(sizes)]
            with (
                self.subTest(sizes),
                mock.patch.object(alarm, "builds", return_value=found),
                mock.patch.object(alarm.heavy, "memory_left", return_value=70),
                mock.patch.object(alarm, "battery", return_value=None),
                contextlib.redirect_stdout(io.StringIO()),
            ):
                alarm.Alarm().look()
                self.assertEqual(self.memory.exists(), closed)

    def test_the_alarm_counts_compiler_pairs_from_ps(self):
        self.module()
        self.addCleanup(sys.modules.pop, "heavy", None)
        alarm = stand_ins.load_alarm(self.watcher)
        self.level.write_text("85")
        for first, second in (
            ("swift-frontend", "swift-frontend"),
            ("clang++", "rustc"),
            ("rustc", "lean"),
        ):
            self.processes.write_text(f"12 /bin/{first}\n13 /bin/{second}\n")
            with (
                self.subTest(pair=(first, second)),
                mock.patch.dict(os.environ, self.environment),
                mock.patch.object(alarm, "footprint", return_value=13),
                contextlib.redirect_stdout(io.StringIO()),
            ):
                alarm.Alarm().look()
                self.assertTrue(self.memory.exists())
                self.assertIn("2 build processes, 26.0GB", self.memory.read_text())
                self.memory.unlink()

    def test_the_limit_of_all_builds_leaves_room_for_one_large_job(self):
        self.module()
        self.addCleanup(sys.modules.pop, "heavy", None)
        text = self.settings.read_text()
        for size, limit in ((2, 24), (14, 24), (15, 25), (60, 70)):
            self.settings.write_text(text.replace("[queue]\n", f"[queue]\njob_gb = {size}\n"))
            sys.modules["heavy"] = stand_ins.load_file("heavy.py")
            with self.subTest(size):
                alarm = stand_ins.load_file("watch-memory.py")
                self.assertEqual(alarm.TOTAL_LIMIT, limit)

    def test_battery(self):
        self.power.write_text(ON_BATTERY.format(40))
        first = self.alarm()
        self.assertTrue(self.marks_again())
        self.assertFalse(self.danger.exists())
        first.kill()
        first.wait()
        self.power.write_text(ON_BATTERY.format(39))
        self.mark.unlink()
        self.alarm()
        self.assertIn("39%", self.text_of(self.danger))
        self.assertTrue(self.marks_again())
        self.danger.unlink()
        self.assertTrue(self.marks_again())
        self.assertTrue(self.marks_again())
        self.assertTrue(self.danger.exists())
        self.power.write_text(ON_MAINS)
        self.assertTrue(self.marks_again())
        self.assertTrue(self.marks_again())
        self.danger.unlink()
        self.assertTrue(self.marks_again())
        self.assertTrue(self.marks_again())
        self.assertFalse(self.danger.exists())

    def test_a_failed_measurement_leaves_no_mark(self):
        job = self.alarm()
        self.assertTrue(self.marks_again())
        ps = PS.format(self.processes)
        for name, good, bad in (
            ("ps", ps, "exit 1"),
            ("ps", ps, "exit 0"),
            ("ps", ps, f"exec cat '{self.processes}'"),
            ("sysctl", f"exec cat '{self.level}'", "exit 1"),
            ("sysctl", f"exec cat '{self.level}'", "exit 0"),
            ("sysctl", f"exec cat '{self.level}'", "echo 101"),
        ):
            with self.subTest(f"{name}: {bad}"):
                self.fake(name, bad)
                self.no_mark()
                self.assertIsNone(job.poll())
                self.fake(name, good)
                self.assertTrue(self.marks_again())

    def test_no_answer_about_memory_leaves_the_mark_on_time(self):
        for answer in ("exit 1", "exec sleep 60 2>/dev/null"):
            with self.subTest(answer):
                for name in ("vm_stat", "top"):
                    self.fake(name, answer)
                job = self.alarm()
                self.assertTrue(self.marks_again())
                started = time.monotonic()
                for _ in range(5):
                    self.assertTrue(self.marks_again())
                self.assertLess(time.monotonic() - started, 15)
                job.kill()
                self.assertIn("; traffic unknown", job.communicate()[0])

    def test_a_build_process_that_the_system_does_not_measure(self):
        self.processes.write_text("1 /usr/bin/lean\n")
        self.alarm()
        self.no_mark()
        self.processes.write_text("99999999 /usr/bin/lean\n")
        self.assertTrue(self.marks_again())
        child = subprocess.Popen(["true"])
        self.addCleanup(child.wait)
        os.waitid(os.P_PID, child.pid, os.WEXITED | os.WNOWAIT)
        self.processes.write_text(f"{child.pid} /usr/bin/lean\n")
        self.assertTrue(self.marks_again())
        self.assertTrue(self.marks_again())

    def test_a_battery_without_an_answer_leaves_no_mark(self):
        self.power.write_text("Now drawing from 'Battery Power'\n")
        self.alarm()
        for text in ("Now drawing from 'Battery Power'\n", ""):
            with self.subTest(text):
                self.power.write_text(text)
                self.no_mark()
        self.power.write_text(ON_MAINS)
        self.assertTrue(self.marks_again())

    def test_builds_that_ask_do_not_stop_a_start(self):
        with open(self.lock, "a") as asked:
            fcntl.flock(asked, fcntl.LOCK_SH)
            self.alarm()
            self.assertTrue(wait_until((self.folder / "asked-for-lock").exists, PATIENCE))
        self.assertTrue(self.marks_again())

    def test_a_danger_file_that_cannot_be_written_leaves_no_mark(self):
        self.level.write_text("10\n")
        self.slots.chmod(0o500)
        self.addCleanup(self.slots.chmod, 0o700)
        self.alarm()
        self.no_mark()

    def test_a_second_alarm_refuses(self):
        first = self.alarm()
        self.assertTrue(self.marks_again())
        for words in ((), ("start",)):
            with self.subTest(words):
                code, errors, _ = self.finish(*words, program=self.watcher)
                self.assertEqual(code, 1)
                self.assertIn(f"runs already, process {first.pid}", errors)
        self.assertIsNone(first.poll())
        self.assertEqual(self.lock.read_text(), f"{first.pid}\n")

    def test_a_killed_alarm_stops_new_builds_and_can_start_again(self):
        first = self.alarm()
        self.assertTrue(self.marks_again())
        code, errors, _ = self.finish("true")
        self.assertEqual(code, 0, errors)
        first.kill()
        first.wait()
        code, errors, _ = self.finish("true")
        self.assertEqual(code, 69, errors)
        self.alarm()
        self.assertTrue(self.marks_again())
        code, errors, _ = self.finish("true")
        self.assertEqual(code, 0, errors)

    def test_start_leaves_an_alarm_in_its_own_session(self):
        job = self.start("start", program=self.watcher)
        out, errors = job.communicate(timeout=PATIENCE)
        self.assertEqual(job.returncode, 0, errors)
        pid = int(self.lock.read_text())
        self.assertIn(f"process {pid}", out)
        self.assertEqual(os.getsid(pid), pid)
        self.assertTrue(self.marks_again())

    def test_start_says_when_no_round_is_good(self):
        self.write_launcher(self.watcher, "load_alarm(__file__, bad_start=True)")
        self.level.write_text("no number\n")
        code, errors, _ = self.finish("start", program=self.watcher)
        self.assertEqual(code, 1)
        self.assertIn("had no good round", errors)

    def test_a_future_mark_does_not_acknowledge_a_failed_start(self):
        tomorrow = time.time() + 86400
        os.utime(self.mark, (tomorrow, tomorrow))
        self.fake("sysctl", "exit 1")
        self.write_launcher(self.watcher, "load_alarm(__file__, bad_start=True)")
        code, errors, _ = self.finish("start", program=self.watcher)
        log = self.folder / "memory-alarm.log"
        self.assertTrue(wait_until(lambda: "BAD ROUND" in log.read_text(), PATIENCE))
        self.assertEqual(code, 1, errors)
        self.assertIn("had no good round", errors)

    def test_a_late_mark_of_the_alarm_before_is_no_success(self):
        """The old alarm ends after the new one was started, and its last mark is new."""
        self.write_launcher(self.watcher, "load_alarm(__file__, bad_start=True)")
        self.power.write_text("no answer\n")
        self.keeper = Alarm(self.lock, self.mark)
        job = self.start("start", program=self.watcher)
        self.addCleanup(job.kill)
        self.assertTrue(wait_until((self.folder / "asked-for-lock").exists, PATIENCE))
        self.mark.touch()
        self.keeper.die()
        _, errors = job.communicate(timeout=PATIENCE)
        self.assertEqual(job.returncode, 1, errors)
        self.assertIn("had no good round", errors)

    def test_the_numbers(self):
        self.module()
        self.addCleanup(sys.modules.pop, "heavy", None)
        alarm = stand_ins.load_alarm(self.watcher)
        self.assertEqual((alarm.TOTAL_LIMIT, alarm.LEVEL_LIMIT, alarm.BATTERY_LIMIT), (24, 25, 40))
        self.assertEqual((alarm.START_LEVEL, alarm.OPEN_SECONDS), (30, 120))
        self.assertIs(alarm.START_LEVEL, alarm.heavy.START_LEVEL)

    def test_a_new_machine_without_a_project_and_a_folder(self):
        """The alarm comes before the first job. The queue then takes a job of any folder."""
        slots = self.folder / "new/slots"
        self.settings.write_text(f'[queue]\nfolder = "{slots}"\nslots = 6\n')
        job = self.start("start", program=self.watcher)
        _, errors = job.communicate(timeout=PATIENCE)
        self.assertEqual(job.returncode, 0, errors)
        code, errors, _ = self.finish("true")
        self.assertEqual(code, 0, errors)
        self.assertIn("belongs to no project", errors)

    def test_other_words_are_refused(self):
        code, errors, _ = self.finish("stop", program=self.watcher)
        self.assertEqual(code, 1)
        self.assertIn("usage:", errors)


class GateTest(Machine):
    """The gate for memory. The test moves the clock and the levels."""

    def setUp(self):
        super().setUp()
        self.module()
        self.addCleanup(sys.modules.pop, "heavy", None)
        self.program = stand_ins.load_alarm(self.folder / "watch-memory.py")
        self.now, self.percent, self.size, self.slow = 1000, 70, 0, 0
        self.said = self.enterContext(contextlib.redirect_stdout(io.StringIO()))
        clock = types.SimpleNamespace(
            monotonic=lambda: self.now,
            clock_gettime=lambda _: self.now,
            CLOCK_MONOTONIC=None,
            strftime=time.strftime,
        )
        for where, name, answer in (
            (self.program, "builds", self.tell_builds),
            (self.program, "battery", lambda: None),
            (self.program, "time", clock),
            (self.program.heavy, "memory_left", self.tell_level),
        ):
            self.enterContext(mock.patch.object(where, name, answer))
        self.enterContext(mock.patch.object(notice.subprocess, "check_output", side_effect=OSError))
        self.enterContext(mock.patch.object(notice, "Thread"))
        self.alarm = self.program.Alarm()

    def tell_builds(self):
        self.now += self.slow
        return [(self.size, 12, "lean")]

    def tell_level(self):
        if self.percent is None:
            raise ValueError("no answer")
        return self.percent

    def close(self):
        """Let the alarm close the gate at 24%. The level is back at 30% for the next look."""
        self.percent = 24
        self.alarm.look()
        self.assertIn("Closed by the memory alarm", self.memory.read_text())
        self.percent = 30

    def look_for(self, seconds, step=2):
        """Look at the start and at the end of this time, and after each step."""
        self.alarm.look()
        for _ in range(0, seconds, step):
            self.now += step
            self.alarm.look()

    def opens_after_two_minutes(self, step=2):
        """Begin with the first good look."""
        self.look_for(120 - step, step)
        self.assertTrue(self.memory.exists())
        self.now += step
        self.alarm.look()
        self.assertFalse(self.memory.exists())

    def test_it_opens_after_two_minutes_and_closes_again(self):
        for _ in range(2):
            self.close()
            self.opens_after_two_minutes()
        self.assertEqual(self.said.getvalue().count("30% free. The gate for memory is open"), 2)

    def test_one_look_against_it_begins_the_time_anew(self):
        for name, value in (("percent", 29), ("percent", None), ("size", 25)):
            with self.subTest(name, value=value):
                self.close()
                self.look_for(100)
                good = getattr(self, name)
                setattr(self, name, value)
                self.now += 2
                with contextlib.suppress(ValueError):
                    self.alarm.look()
                setattr(self, name, good)
                self.now += 2
                self.opens_after_two_minutes()

    def test_a_look_that_fails_after_the_level_begins_the_time_anew(self):
        fails = mock.Mock(side_effect=OSError)
        for where, name, value in (
            (self.program, "battery", fails),
            (self.program.heavy, "MARK", mock.Mock(touch=fails)),
        ):
            with self.subTest(name):
                self.close()
                self.look_for(100)
                self.alarm.checked = float("-inf")
                self.now += 2
                with mock.patch.object(where, name, value), self.assertRaises(OSError):
                    self.alarm.look()
                self.now += 2
                self.opens_after_two_minutes()

    def test_a_pause_between_two_looks_begins_the_time_anew(self):
        self.close()
        self.opens_after_two_minutes(step=30)
        self.close()
        self.look_for(100)
        self.now += 31
        self.opens_after_two_minutes()

    def test_an_alarm_that_starts_again_begins_the_time_anew(self):
        self.close()
        self.look_for(118)
        self.alarm = self.program.Alarm()
        self.opens_after_two_minutes()

    def test_the_time_before_the_first_reading_does_not_count(self):
        self.close()
        self.slow = 18
        self.alarm.look()
        self.slow = 0
        self.now += 2
        self.look_for(116)
        self.assertTrue(self.memory.exists())
        self.now += 2
        self.alarm.look()
        self.assertFalse(self.memory.exists())

    def test_it_opens_before_the_slow_question_for_the_battery(self):
        self.close()
        self.look_for(118)
        self.alarm.checked = float("-inf")
        self.now += 2
        there = []
        with mock.patch.object(
            self.program, "battery", lambda: there.append(self.memory.exists()) or None
        ):
            self.alarm.look()
        self.assertEqual(there, [False])

    def test_a_line_of_the_log_is_one_write(self):
        log = mock.Mock()
        with contextlib.redirect_stdout(log):
            self.program.say("a line")
        written = [call.args[0] for call in log.write.call_args_list if call.args[0]]
        self.assertEqual(written, ["a line\n"])

    def test_the_other_gates_stay_and_do_not_hold_this_one(self):
        self.close()
        words = self.memory.read_text()
        self.work.write_text(words)
        with mock.patch.object(self.program, "battery", lambda: 39):
            self.now += 31
            self.opens_after_two_minutes()
        self.assertEqual(self.work.read_text(), words)
        self.assertIn("On battery with 39% left", self.danger.read_text())


if __name__ == "__main__":
    unittest.main()
