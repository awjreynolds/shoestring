"""Tests of the traffic, the notice and the growth. The test moves the clock, `top` is a text."""

import collections
import concurrent.futures
import contextlib
import fcntl
import io
import json
import os
import sys
import time
import types
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import capacity
import notice
import stand_ins
from stand_ins import Machine

VM_STAT = """Mach Virtual Memory Statistics: (page size of 16384 bytes)
"Translation faults":                   105673824876.
Decompressions:                         {2}.
Compressions:                           {0}.
Swapins:                                {3}.
Swapouts:                               {1}.
"""


class AtOnce:
    """Run what goes beside the looks at once, or keep it open while `slow`."""

    slow = False

    def submit(self, call, *words):
        future = concurrent.futures.Future()
        if not self.slow:
            try:
                future.set_result(call(*words))
            except OSError as error:
                future.set_exception(error)
        return future


class TrafficTest(unittest.TestCase):
    def setUp(self):
        self.traffic, self.now, self.counts = notice.Traffic(), 0, [1000, 1000, 1000, 1000]

    def run_for(self, seconds, *rates):
        for _ in range(0, seconds, 2):
            self.now += 2
            self.counts = [
                old + 2 * rate for old, rate in zip(self.counts, rates or [0] * 4, strict=True)
            ]
            text = VM_STAT.format(*self.counts)
            with mock.patch.object(notice.subprocess, "check_output", return_value=text):
                self.traffic.look(self.now)

    def test_the_highest_thirty_seconds(self):
        self.run_for(30)
        self.assertEqual(self.traffic.words(), "traffic unknown")
        self.run_for(60)
        self.run_for(30, 80, 20, 0, 0)
        self.run_for(30, 0, 0, 30, 10)
        self.run_for(60)
        self.assertEqual(self.traffic.words(), "traffic out 100, back 40, both 27 pages/s")
        self.run_for(60)
        self.assertEqual(self.traffic.words(), "traffic out 0, back 0, both 0 pages/s")

    def test_counters_that_begin_anew(self):
        self.run_for(60, 10, 0, 0, 0)
        self.traffic.words()
        self.counts = [0, 0, 0, 0]
        self.run_for(30, 50, 0, 50, 0)
        self.assertEqual(self.traffic.words(), "traffic unknown")
        self.run_for(2, 50, 0, 50, 0)
        self.assertEqual(self.traffic.words(), "traffic out 50, back 50, both 50 pages/s")

    def test_a_gap_is_no_thirty_seconds(self):
        self.run_for(60)
        self.traffic.words()
        self.now += 100
        self.run_for(2, 9000, 0, 0, 0)
        self.assertEqual(self.traffic.words(), "traffic unknown")


class NoticeTest(Machine):
    projects = (("first", 2), ("second", 1))

    def setUp(self):
        super().setUp()
        self.module()
        self.addCleanup(sys.modules.pop, "heavy", None)
        self.program = stand_ins.load_alarm(self.folder / "watch-memory.py")
        self.now, self.percent, self.size = 1000, 27, 0
        self.sizes, self.sent = {"fseventsd": 13.0, "Flat": 9.0, "Small": 1.0, "Tiny": 0.5}, []
        clock = types.SimpleNamespace(
            monotonic=lambda: self.now,
            clock_gettime=lambda _: self.now,
            CLOCK_MONOTONIC=None,
            strftime=time.strftime,
        )
        for place, name, answer in (
            (self.program, "builds", lambda: [(self.size, 12, "lean")]),
            (self.program, "battery", lambda: None),
            (self.program, "time", clock),
            (self.program.heavy, "memory_left", lambda: self.percent),
            (notice, "ThreadPoolExecutor", lambda _: self.beside),
            (notice, "outside", self.top),
            (notice, "send", self.sent.append),
            (notice.Traffic, "look", lambda *_: None),
        ):
            self.enterContext(mock.patch.object(place, name, answer))
        self.said = self.enterContext(contextlib.redirect_stdout(io.StringIO()))
        self.beside, self.alarm = AtOnce(), None
        self.held, self.growth = self.slots / "MEMORY-NOTICE", self.slots / "MEMORY-GROWTH"
        (self.slots / "line").mkdir()

    def top(self, _):
        if self.sizes is None:
            raise OSError("no top")
        return "09:00", collections.Counter(self.sizes)

    def occupy(self, name, project="first"):
        """Be a command that waits or runs."""
        file = self.enterContext(open(self.slots / name, "w"))
        words = {"project": project, "folder": "/", "pid": os.getpid(), "since": 1}
        file.write(json.dumps(words))
        file.flush()
        fcntl.flock(file, fcntl.LOCK_EX)
        return file

    def look_for(self, seconds):
        self.alarm = self.alarm or self.program.Alarm()
        for _ in range(0, seconds, 2):
            self.alarm.look()
            self.now += 2

    def test_once_after_ten_minutes_and_one_line_at_the_end(self):
        self.occupy("line/1-2")
        self.look_for(600)
        self.assertEqual((self.sent, self.held.exists()), ([], False))
        self.sizes["fseventsd"] = 19.0
        self.look_for(2)
        text = self.sent[0]
        self.assertRegex(text, r"^Build queue waits for memory since \d\d:\d\d: 27% free, 30% nee")
        end = "fseventsd 19.0 GB (+6.0 GB since 09:00), Flat 9.0 GB, Small 1.0 GB."
        self.assertTrue(text.endswith(f"Outside the factory: {end}"), text)
        self.assertEqual(self.held.read_text(), text + "\n")
        told = capacity.facts(capacity.shares.read(self.settings), time.time())
        self.assertIn(text, capacity.table(told))
        self.look_for(1200)
        self.percent = 30
        self.look_for(20)
        self.percent = 27
        self.look_for(1200)
        self.alarm = None
        self.look_for(1200)
        self.assertEqual(len(self.sent), 1)
        self.percent = 30
        self.look_for(40)
        self.assertFalse(self.held.exists())
        self.assertEqual(self.said.getvalue().count("no longer"), 1)
        self.percent = 27
        self.look_for(602)
        self.assertEqual(len(self.sent), 2)

    def test_what_is_no_wait_for_memory(self):
        def full():
            for number in range(6):
                self.occupy(f"slot-{number}")

        ticket = self.occupy("line/1-2")
        for name, change in (
            ("memory is there", lambda: setattr(self, "percent", 30)),
            ("closed for work", lambda: self.work.touch()),
            ("closed by a person", lambda: (self.work.unlink(), self.danger.write_text("Stop\n"))),
            ("also closed for memory", lambda: (self.memory.touch(), setattr(self, "percent", 24))),
            (
                "quiet",
                lambda: (
                    self.danger.unlink(),
                    self.memory.unlink(),
                    (self.slots / "QUIET").touch(),
                ),
            ),
            ("all slots taken", lambda: ((self.slots / "QUIET").unlink(), full())),
            ("nobody waits", lambda: (ticket.close(), setattr(self, "percent", 27))),
        ):
            with self.subTest(name):
                change()
                self.look_for(1200)
                self.assertEqual(self.sent, [])
                self.percent, self.alarm = 27, None

    def test_a_folder_of_no_project_waits_for_the_one_slot_of_all(self):
        self.occupy("slot-0", "others")
        self.occupy("line/1-2", "others")
        self.look_for(1200)
        self.assertEqual(self.sent, [])

    def test_each_command_has_its_own_ten_minutes(self):
        for number in range(1, 4):
            ticket = self.occupy(f"line/{number}-2")
            self.look_for(400)
            ticket.close()
        self.assertEqual(self.sent, [])

    def test_behind_the_gate_of_the_alarm(self):
        for number in range(6):
            self.occupy(f"slot-{number}")
        self.occupy("line/1-2")
        for reason, values in (
            ("24% free, 30% needed", {"percent": 24}),
            ("the builds hold 25 GB, 24 GB allowed", {"size": 25}),
        ):
            with self.subTest(reason):
                self.percent = 24
                self.look_for(2)
                vars(self).update({"percent": 40} | values)
                self.look_for(604)
                self.assertIn(reason, self.sent.pop())
                vars(self).update(percent=40, size=0)
                self.look_for(200)
                self.assertFalse(self.held.exists() or self.memory.exists())

    def test_top_without_an_answer(self):
        self.occupy("line/1-2")
        self.beside.slow = True
        self.look_for(1200)
        self.assertEqual(self.sent, [])
        self.beside.slow, self.sizes, self.alarm = False, None, None
        self.look_for(604)
        self.assertTrue(self.sent[0].endswith("30% needed."), self.sent)
        self.assertIn("no top", self.said.getvalue())

    def grow(self, *steps):
        for step in steps:
            self.sizes["fseventsd"] += step
            self.look_for(3600)

    def test_six_looks_that_grow(self):
        self.grow(0, 1, 1, 1, 1)
        self.assertFalse(self.growth.exists())
        self.grow(1)
        line = self.growth.read_text()
        self.assertIn("6 hourly looks: fseventsd 18.0 GB (+5.0 GB since 09:00)\n", line)
        self.grow(1)
        self.assertEqual(self.growth.read_text(), line)
        self.assertEqual(self.said.getvalue().count("hourly looks"), 1)
        self.assertNotIn("Flat", self.said.getvalue())
        self.assertEqual(self.sent, [])
        self.grow(0.05)
        self.assertFalse(self.growth.exists())
        self.grow(1, 1, 1, 1)
        self.assertFalse(self.growth.exists())
        self.grow(1)
        self.assertEqual(self.said.getvalue().count("hourly looks"), 2)

    def test_a_program_that_was_not_there_at_each_look(self):
        del self.sizes["fseventsd"]
        self.look_for(3600)
        self.sizes["fseventsd"] = 1
        self.grow(1, 1, 1, 1, 1)
        self.assertFalse(self.growth.exists())


class OutsideTest(unittest.TestCase):
    def test_helpers_count_for_their_app_and_slots_do_not_count(self):
        app = "/Applications/Google Chrome.app/Contents"
        rows = {
            "0 0 0 9G": "",
            "1 0 1 16M": "/sbin/launchd",
            "50 1 50 2048M": f"{app}/MacOS/Google Chrome",
            "51 50 50 1G+": f"{app}/Frameworks/Helper (Renderer).app/Contents/MacOS/Helper",
            "52 1 52 512M": "/opt/tool/versions/2.1.3",
            "60 1 60 4G": "/bin/keeper",
            "61 60 61 8G": "/bin/lean",
            "62 61 62 8G": "/bin/own-group",
            "63 1 63 3G": "/bin/lean",
        }
        paths = {int(row.split()[0]): path for row, path in rows.items()}
        text = "PhysMem: 28G used.\n\nPID PPID PGRP MEM\n" + "\n".join(rows)
        with (
            mock.patch.object(notice.subprocess, "check_output", return_value=text),
            mock.patch.object(notice.shares, "holders", side_effect=[{}, {0: {"group": 61}}]),
            mock.patch.object(notice, "path_of", paths.get),
        ):
            _, sizes = notice.outside(Path("/"))
        wanted = {"launchd": 1 / 64, "Google Chrome": 3, "tool": 0.5, "keeper": 4, "lean": 3}
        self.assertEqual(sizes, wanted)

    @unittest.skipUnless(sys.platform == "darwin", "only macOS tells the file of a process")
    def test_the_file_of_a_process(self):
        self.assertEqual(notice.path_of(1), "/sbin/launchd")
        self.assertEqual(notice.path_of(99999999), "")


if __name__ == "__main__":
    unittest.main()
