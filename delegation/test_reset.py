"""An earlier reset changes the pace only until its announced time."""

import datetime
import os
import subprocess
import sys

import fuel
import policy
import priority
from fuel import Reading, Tank
from test_fuel_guard import check, codex

from stand_in import CLAUDE, CODEX, HOUR, OPUS, World

WHEN = "2027-01-02T00:00:00Z"
END = datetime.datetime.fromisoformat(WHEN).timestamp()


class Reset(World):
    def command(self, *args):
        return subprocess.run(
            [sys.executable, "-B", policy.HERE / "delegation.py", "reset", *args],
            env=os.environ | {"HOME": str(self.home)},
            text=True,
            capture_output=True,
            check=False,
        )

    def announced(self, value=WHEN):
        with self.local.open("a") as file:
            file.write(f'announced = "{value}"\n')
        return self.machine()

    def test_command(self):
        self.write(CLAUDE, CODEX, changes=[("coding", OPUS, "high")])
        before = self.machine()
        result = self.command("codex", WHEN)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.machine().subscriptions[1].announced, WHEN)
        self.assertEqual(self.local.read_text().count("announced"), 1)
        saved = self.local.read_bytes()
        for args, hint in [
            (("unknown", WHEN), "claudeAgent, codex"),
            (("codex", WHEN[:-1]), WHEN),
            (("codex", "tomorrow"), WHEN),
        ]:
            result = self.command(*args)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn(hint, result.stderr)
            self.assertEqual(self.local.read_bytes(), saved)
        self.assertEqual(self.command("codex", "--none").returncode, 0)
        self.assertNotIn("announced", self.local.read_text())
        self.assertEqual(self.machine().subscriptions, before.subscriptions)
        self.assertEqual(self.machine().changes, before.changes)

    def test_damaged_line(self):
        original = self.local.read_text()
        for value in ("", WHEN[:-1], "2027-02-30T00:00:00Z", "tomorrow"):
            with self.assertRaisesRegex(policy.Refused, WHEN):
                self.announced(value)
            self.local.write_text(original)

    def test_both_burn_then_no_refill(self):
        table = self.announced("2027-01-02T01:00:00+01:00")
        read = {
            "claudeAgent": Reading(Tank(60, END + HOUR)),
            "codex": Reading(Tank(8, END + 96 * HOUR)),
        }
        for offset in (-1, 0, 1):
            now = END + offset
            plan = fuel.plan(table, read, now)
            line = list(fuel.week_lines(table, read, now))[1]
            self.assertIn("8% left", line)
            if offset < 0:
                self.assertEqual(plan["build"], "codex")
                self.assertIn("announced by the user", line)
                self.assertIn("burns down", check(codex("Build"), plan, table)[0][0])
                self.assertFalse(check(codex("Build", "high"), plan, table)[0])
            else:
                self.assertEqual(plan["states"]["codex"], "reserve")
                self.assertIn("06 Jan 00:00 UTC", line)
                self.assertEqual(line.count("over"), 1)
                self.assertIn("remove", line)

    def test_one_percent_reserve_during_and_outside_burn(self):
        table = self.announced()
        for hours, mode, effort in [(1, "burn", "high"), (60, "save", "medium")]:
            now = END - hours * HOUR
            for left in (1.1, 1, 0.9):
                with self.subTest(hours=hours, left=left):
                    read = {
                        "claudeAgent": Reading(Tank(0, END + HOUR)),
                        "codex": Reading(Tank(left, END + 96 * HOUR)),
                    }
                    plan = fuel.plan(table, read, now)
                    expected = mode if left > 1 else "reserve"
                    self.assertEqual(plan["states"]["codex"], expected)
                    self.assertIn(expected, list(fuel.week_lines(table, read, now))[1])
                    refused = check(codex("Build", effort), plan, table)[0]
                    if left > 1:
                        self.assertFalse(refused)
                    else:
                        self.assertIn("reserve", refused[0])

    def test_later_than_vendor(self):
        table = self.announced()
        read = {"claudeAgent": Reading(Tank(60, END)), "codex": Reading(Tank(60, END - HOUR))}
        self.assertEqual(fuel.plan(table, read, END - 2 * HOUR)["build"], "codex")
        self.assertNotIn("announced", list(fuel.week_lines(table, read, END - 2 * HOUR))[1])

        read["codex"] = Reading(Tank(2, END - HOUR))
        plan = fuel.plan(table, read, END - 2 * HOUR)
        self.assertEqual(plan["states"]["codex"], "reserve")

    def test_first_project_and_guard(self):
        table = self.announced()
        read = {"claudeAgent": Reading(Tank(5, END)), "codex": Reading(Tank(15, END + 96 * HOUR))}
        now = END - 48 * HOUR
        first = fuel.plan(table, read, now)
        self.assertEqual(first["states"]["codex"], "normal")
        self.assertFalse(check(codex("Build"), first, table)[0])
        other = fuel.plan(table, read, now, priority.Turn("first"))
        refusal = check(codex("Build"), other, table)[0][0]
        for part in (
            "first goes first",
            "31 Dec 14:24 UTC",
            "02 Jan 00:00 UTC",
            "announced by the user",
        ):
            self.assertIn(part, refusal)
        later = fuel.plan(table, read, END - 33 * HOUR, priority.Turn("first"))
        self.assertFalse(later["waiting"])
