"""The gauge: the same decisions as the gauge for two fixed subscriptions, and all other cases."""

import datetime
import json
import os
import subprocess
import sys
import time
import unittest
from unittest import mock

import fuel
import policy
import priority
from fuel import Reading, Tank, Unreadable, plan, state

from stand_in import ASTRA, CLAUDE, CLAUDE_2, CODEX, CODEX_2, HOUR, OPUS, SONNET, World, machine

NOW = 1_000_000.0
BOTH = machine()


def tank(left, hours):
    return Tank(left, NOW + hours * HOUR)


def planned(table, *tanks):
    """Plan with one tank for each subscription in its order. None stands for one unread."""
    leads = [one.lead for one in table.subscriptions]
    read = {
        lead: Reading(one, why="" if one else "no file")
        for lead, one in zip(leads, tanks, strict=True)
    }
    return plan(table, read, NOW)


def who(*tanks, table=BOTH):
    found = planned(table, *tanks)
    return found["build"], found["effort"], found["review"]


class Fuel(unittest.TestCase):
    """The tests of the former gauge, with the same numbers and the same answers."""

    def test_balanced(self):
        self.assertEqual(who(tank(59, 120), tank(87, 160)), ("claudeAgent", "low", "codex"))

    def test_codex_burns(self):
        self.assertEqual(who(tank(90, 150), tank(40, 40)), ("codex", "high", "claudeAgent"))

    def test_claude_burns(self):
        self.assertEqual(who(tank(40, 40), tank(60, 90)), ("claudeAgent", "high", "codex"))

    def test_first_reset_burns_first(self):
        self.assertEqual(who(tank(40, 30), tank(40, 20))[0], "codex")
        self.assertEqual(who(tank(40, 20), tank(40, 30))[0], "claudeAgent")

    def test_no_burn_without_spare(self):
        self.assertEqual(state(tank(20, 40), NOW), "normal")

    def test_no_burn_too_early(self):
        self.assertEqual(state(tank(100, 49), NOW), "normal")

    def test_reserve(self):
        self.assertEqual([state(tank(n, 100), NOW) for n in (11, 10)], ["save", "reserve"])

    def test_a_week_that_ran_out_unread_is_named(self):
        self.assertEqual(planned(BOTH, tank(50, -2), tank(80, 100))["expired"], ["claudeAgent"])
        self.assertEqual(planned(BOTH, tank(9, 100), tank(80, 100))["expired"], [])

    def test_burn_uses_the_reserve_down_to_three(self):
        found = [state(tank(n, 1), NOW) for n in (8, 4, 3)]
        self.assertEqual(found, ["burn", "burn", "reserve"])

    def test_the_last_hours_burn_below_the_even_pace(self):
        found = [state(tank(*one), NOW) for one in ((5, 12), (5, 13), (4, 12), (3, 12), (3, 2))]
        self.assertEqual(found, ["burn", "reserve", "burn", "reserve", "reserve"])

    def test_the_last_hours_before_an_announced_reset_burn_to_one(self):
        found = [
            state(tank(left, hours)._replace(announced=True), NOW)
            for left, hours in ((2, 2), (2, 12), (2, 13), (1, 2))
        ]
        self.assertEqual(found, ["burn", "burn", "save", "reserve"])

    def test_the_last_hours_hold_no_other_project(self):
        read = {"claudeAgent": Reading(tank(5, 12)), "codex": Reading(tank(80, 100))}
        found = plan(BOTH, read, NOW, priority.Turn("first"))
        self.assertEqual((found["build"], found["waiting"]), ("claudeAgent", {}))

    def test_dial_down_below_half_the_pace(self):
        self.assertEqual([state(tank(n, 84), NOW) for n in (24, 26)], ["save", "normal"])

    def test_claude_dialled_down(self):
        self.assertEqual(who(tank(20, 100), tank(80, 100)), ("codex", "medium", "claudeAgent"))

    def test_claude_at_reserve(self):
        self.assertEqual(who(tank(9, 100), tank(80, 100)), ("codex", "medium", "codex"))

    def test_a_fallback_without_a_model_for_reviews_reviews_nothing(self):
        table = machine(review=[(ASTRA, "medium")])
        self.assertEqual(who(tank(80, 100), tank(9, 100), table=table)[2], "none")

    def test_codex_at_reserve(self):
        self.assertEqual(who(tank(80, 100), tank(9, 100)), ("claudeAgent", "low", "claudeAgent"))

    def test_both_short(self):
        self.assertEqual(who(tank(20, 100), tank(20, 100)), ("claudeAgent", "low", "codex"))

    def test_only_codex_above_reserve(self):
        self.assertEqual(who(tank(9, 100), tank(20, 100)), ("codex", "medium", "codex"))

    def test_both_at_reserve(self):
        self.assertEqual(who(tank(9, 100), tank(9, 100))[0], "none")

    def test_passed_reset_is_a_full_tank(self):
        found = planned(BOTH, tank(0, -1), tank(50, 100))
        self.assertEqual(
            (found["build"], found["states"]["claudeAgent"]), ("claudeAgent", "normal")
        )

    def test_benchmarks_are_read_every_week(self):
        read = datetime.date(2026, 12, 30)
        found = [fuel.benchmarks(read, datetime.date(2027, 1, day)) for day in (6, 7)]
        self.assertEqual(found, ["current", "read again"])

    def test_the_rules_page_has_the_same_numbers(self):
        page = (policy.HERE / "README.md").read_text()
        for words in (
            f"At most {fuel.BURN_HOURS} hours to the reset",
            f"In the last {fuel.LAST_HOURS} hours the even pace does not count",
            f"| {fuel.RESERVE} percent or less left. In a burn down {fuel.BURN_RESERVE} percent |",
        ):
            self.assertIn(words, page)


class OtherSubscriptions(unittest.TestCase):
    def test_one_subscription_reviews_itself_and_says_so(self):
        for one, effort in ((CLAUDE, "low"), (CODEX, "medium")):
            found = planned(machine(one), tank(60, 100))
            self.assertEqual((found["build"], found["review"]), (one[2], one[2]))
            self.assertEqual((found["effort"], found["same_vendor"]), (effort, True))
            line = fuel.plan_line(found | {"benchmarks": "current"})
            self.assertIn("a fresh thread of the SAME VENDOR", line)

    def test_two_vendors_do_not_say_same_vendor(self):
        found = planned(BOTH, tank(60, 100), tank(60, 100))
        self.assertFalse(found["same_vendor"])
        self.assertNotIn("SAME", fuel.plan_line(found | {"benchmarks": "current"}))

    def test_one_subscription_that_is_short_or_empty(self):
        alone = machine(CLAUDE)
        short, empty = planned(alone, tank(20, 100)), planned(alone, tank(9, 100))
        self.assertEqual(short["why"], "the only one is short: critical path only")
        self.assertEqual((empty["build"], empty["model"], empty["review"]), ("none",) * 3)
        self.assertEqual(empty["why"], "the only one is at the reserve: ask the user")

    def test_the_second_of_a_vendor_goes_before_the_other_vendor(self):
        three = machine(CLAUDE, CLAUDE_2, CODEX)
        found = planned(three, tank(20, 100), tank(80, 100), tank(80, 100))
        self.assertEqual((found["build"], found["review"]), ("claude2", "codex"))
        self.assertEqual(found["why"], "Claude (claudeAgent) is dialled down")

    def test_three_that_are_short(self):
        three = machine(CLAUDE, CLAUDE_2, CODEX)
        found = planned(three, tank(20, 100), tank(20, 100), tank(80, 100))
        self.assertEqual(found["build"], "codex")
        self.assertEqual(found["why"], "Claude (claudeAgent) and Claude (claude2) are dialled down")

    def test_a_vendor_without_work_for_coding_builds_nothing(self):
        found = planned(machine(coding=[(OPUS, "low")]), tank(20, 100), tank(90, 100))
        self.assertEqual(found["build"], "claudeAgent")

    def test_the_table_decides_who_goes_first(self):
        other = machine(coding=[(ASTRA, "medium"), (OPUS, "low")])
        self.assertEqual(who(tank(60, 100), tank(60, 100), table=other)[0], "codex")

    def test_a_local_change_reaches_the_plan(self):
        for changes, wanted in (
            ([("coding", OPUS, "high")], ("claudeAgent", "high")),
            ([("coding", ASTRA, "high"), ("coding", OPUS, "low")], ("codex", "high")),
        ):
            table = machine(CLAUDE, CODEX, changes=changes)
            self.assertEqual(who(tank(60, 100), tank(60, 100), table=table)[:2], wanted)


class Unread(World):
    """A subscription whose use cannot be read is said, never guessed."""

    def test_a_vendor_that_nobody_can_read_gives_no_plan(self):
        for tanks, lead in (
            ((None, tank(90, 100)), "claudeAgent"),
            ((tank(90, 100), None), "codex"),
        ):
            with self.assertRaises(policy.Refused) as caught:
                planned(BOTH, *tanks)
            self.assertIn(f"{lead} cannot be read: no file", str(caught.exception))

    def test_none_that_can_be_read_names_each(self):
        with self.assertRaises(policy.Refused) as caught:
            planned(BOTH, None, None)
        for lead in ("claudeAgent", "codex"):
            self.assertIn(f"{lead} cannot be read", str(caught.exception))

    def test_the_second_of_a_vendor_works_on_without_the_first(self):
        found = planned(machine(CLAUDE, CLAUDE_2), None, tank(60, 100))
        self.assertEqual((found["build"], found["review"]), ("claude2", "claude2"))
        self.assertEqual(found["states"]["claudeAgent"], "unknown")
        self.assertEqual(found["why"], "balanced")
        self.assertEqual(found["unread"], {"claudeAgent": "no file"})

    def test_an_unread_one_does_not_review(self):
        three = machine(CLAUDE, CODEX, CODEX_2)
        found = planned(three, tank(60, 100), None, tank(60, 100))
        self.assertEqual(found["review"], "codex2")

    def test_the_report_names_the_model_of_each_work_as_t3_wants_it(self):
        self.write(CLAUDE, CODEX, changes=[("none", ASTRA, ""), ("review", "x", "high", "openai")])
        read = {lead: Reading(tank(60, 100)) for lead in ("claudeAgent", "codex")}
        models = fuel.report(self.machine(), read, NOW)["models"]
        self.assertEqual(models["codex"], {"review": ["x", "reasoningEffort=high"]})
        self.assertEqual(models["claudeAgent"]["coding"], [OPUS, "effort=low"])
        self.assertEqual(models["claudeAgent"]["small"], [SONNET, "effort=medium"])

    def test_the_text_says_why(self):
        table = machine(CLAUDE)
        lines = list(fuel.week_lines(table, {"claudeAgent": Reading(None, why="no file")}, NOW))
        self.assertEqual(lines, ["claudeAgent: cannot be read: no file"])


def codex_log(used, resets_at, stamp="2026-12-30T06:00:00Z"):
    limits = {"primary": {"used_percent": used, "resets_at": resets_at}}
    return json.dumps({"timestamp": stamp, "payload": {"rate_limits": limits}}) + "\n"


def account(lead, left, kind="seven_day", at=None):
    """Return one account in the form of `t3 usage limits`."""
    week = {"id": kind, "kind": "weekly", "usedPercent": 100 - left}
    week["resetsAt"] = ago(-100 * HOUR)
    model = week | {"id": "seven_day_other", "usedPercent": 99}
    return {
        "id": f"someone:{lead}",
        "limits": {"checkedAt": at or ago(0), "windows": [week | {"kind": "session"}, model, week]},
    }


def ago(seconds):
    """Return a time in the form of `t3 usage limits`."""
    then = datetime.datetime.fromtimestamp(time.time() - seconds, datetime.UTC)
    return then.isoformat()


class Files(World):
    """Where the use is read."""

    def weeks(self, left="50", reset="5"):
        (self.home / ".claude").mkdir(exist_ok=True)
        (self.home / ".claude/week-left.txt").write_text(left)
        (self.home / ".claude/week-reset.txt").write_text(reset)

    def log(self, text, place="sessions", name="a.jsonl"):
        folder = self.home / ".codex" / place
        folder.mkdir(parents=True, exist_ok=True)
        (folder / name).write_text(text)

    def read(self, *accounts):
        return fuel.readings(self.machine().subscriptions, self.home, lambda: accounts)

    @mock.patch("time.time", return_value=NOW)
    def test_only_the_week_counts_in_either_slot(self, _clock):
        short = {"window_minutes": 300, "used_percent": 5, "resets_at": NOW + 3 * HOUR}
        week = {"window_minutes": 10080, "used_percent": 99, "resets_at": NOW + 100 * HOUR}
        for primary, secondary in (
            (short, week),
            (week, short),
            (None, week),
            (week, week),
            (short, None),
        ):
            with self.subTest(primary=primary, secondary=secondary):
                event = json.loads(codex_log(0, 0))
                limits = {"secondary": secondary}
                if primary:
                    limits["primary"] = primary
                event["payload"]["rate_limits"] = limits
                self.log(json.dumps(event))
                found = self.read()["codex"]
                if (primary, secondary).count(week) == 1:
                    self.assertEqual(found.tank, tank(1, 100))
                    self.assertEqual(who(tank(80, 100), found.tank)[0], "claudeAgent")
                else:
                    self.assertIsNone(found.tank)
                    self.assertIn("week", found.why)

    def test_frozen_log_never_burns_after_the_reset_grace_period(self):
        self.write(CODEX)
        reset = NOW + HOUR
        self.log(
            codex_log(100, reset, datetime.datetime.fromtimestamp(NOW, datetime.UTC).isoformat())
        )
        with mock.patch("time.time", return_value=NOW):
            found = self.read()
        for days in (6, 8, 40):
            with self.subTest(days=days):
                now = reset + days * 86400
                report = fuel.report(self.machine(), found, now)
                self.assertEqual(report["states"]["codex"], "reserve")
                self.assertIn("older than an hour", report["week_files"])
                self.assertIn("refresh", report["why"])
        self.assertEqual(found["codex"].read_at, NOW)

    def test_workers_cannot_lower_usage_in_the_same_week(self):
        end = fuel.moment("2027-01-05T00:00:00Z")
        self.log(codex_log(39, end, "2026-12-31T14:03:12Z"))
        self.log(codex_log(36, end, "2026-12-31T14:03:14Z"), name="b.jsonl")
        self.assertEqual(fuel.codex_tank(self.home).tank, Tank(61, end))
        self.log(codex_log(39, end, "2026-12-31T14:03:16Z"), name="c.jsonl")
        found = fuel.codex_tank(self.home)
        self.assertEqual(found.tank, Tank(61, end))
        self.assertEqual(found.read_at, fuel.moment("2026-12-31T14:03:16Z"))

    def test_reset_jitter_keeps_peak_usage_until_a_new_week(self):
        reset = 1799200217
        usual = codex_log(27, reset) * 2883 + codex_log(45, reset, "2026-12-31T14:17:08Z")
        later = codex_log(43, 1799200219, "2026-12-31T14:17:09Z")
        new = codex_log(2, reset + fuel.WEEK, "2027-01-06T14:17:09Z")
        for first, second in ((usual, later), (later, usual)):
            with self.subTest(later_first=first == later):
                self.log(first)
                self.log(second, name="b.jsonl")
                self.assertEqual(fuel.codex_tank(self.home).tank, Tank(55, reset + 2))
                self.log(first + new)
                self.assertEqual(fuel.codex_tank(self.home).tank, Tank(98, reset + fuel.WEEK))

    def test_reset_jitter_is_measured_from_the_latest_reset_without_chaining(self):
        reset = 1799200217
        for minutes in ((0, 40, 50, 100), (100, 50, 40, 0)):
            with self.subTest(minutes=minutes):
                self.log(
                    "".join(codex_log(90 - offset / 2, reset + offset * 60) for offset in minutes)
                )
                self.assertEqual(fuel.codex_tank(self.home).tank, Tank(35, reset + 100 * 60))

    @mock.patch("time.time", return_value=NOW)
    def test_peak_usage_holds_until_the_last_reset_in_either_order(self, _clock):
        self.write(CODEX)
        peak = codex_log(100, NOW - 120, ago(600))
        later = codex_log(99, NOW + 120, ago(5))
        for first, second in ((peak, later), (later, peak)):
            for split in (False, True):
                with self.subTest(peak_first=first == peak, split=split):
                    self.log(first if split else first + second)
                    self.log(second if split else "", name="b.jsonl")
                    read = self.read()
                    for now in (NOW, NOW + 119):
                        self.assertEqual(
                            plan(self.machine(), read, now)["states"]["codex"], "reserve"
                        )
                    self.assertEqual(read["codex"], Reading(Tank(0, NOW + 120), NOW - 600))
                    self.assertEqual(plan(self.machine(), read, NOW + 120)["build"], "codex")

    def test_late_record_from_previous_week_cannot_replace_the_new_week(self):
        end = fuel.moment("2026-12-31T14:03:13Z")
        old = codex_log(98, end, "2026-12-31T14:03:12Z")
        new = codex_log(2, end + fuel.WEEK, "2026-12-31T14:03:14Z")
        late = codex_log(99, end, "2026-12-31T14:03:16Z")
        for first, second in ((old + late, new), (new, old + late)):
            with self.subTest(first=first):
                self.log(first)
                self.log(second, "archived_sessions")
                found = fuel.codex_tank(self.home)
                self.assertEqual(found.tank, Tank(98, end + fuel.WEEK))
                self.assertEqual(found.read_at, end + 1)

    def test_fresh_week_recovers_after_an_unreadable_sample(self):
        invalid = codex_log(39, None, "2026-12-31T14:03:12Z")
        valid = codex_log(40, NOW + fuel.WEEK, "2026-12-31T14:03:14Z")
        for text in (invalid + valid, valid + invalid):
            self.log(text)
            self.assertEqual(fuel.codex_tank(self.home).tank.left, 60)
        self.log(valid + codex_log(39, None, "2026-12-31T14:03:16Z"))
        self.assertIsNone(self.read()["codex"].tank)

    def test_mixed_precision_and_offsets_use_the_newest_instant(self):
        older = codex_log(2, NOW + 4e5, "2026-12-31T12:00:00Z")
        newer = codex_log(99, NOW + 4e5, "2026-12-31T12:00:00.100Z")
        earlier = codex_log(99, NOW + 4e5, "2026-12-31T14:00:00+03:00")
        for first, second in ((older, newer), (newer, older), (newer, earlier)):
            with self.subTest(first=first):
                self.log(first)
                self.log(second, name="b.jsonl")
                found = fuel.codex_tank(self.home)
                self.assertEqual(found.tank.left, 1)
                self.assertEqual(found.read_at, fuel.moment("2026-12-31T12:00:00.100Z"))

    def test_an_archived_log_counts(self):
        self.log(codex_log(8, 5))
        self.log(codex_log(13, 5, "2026-12-30T09:00:00Z"), "archived_sessions")
        self.assertEqual(fuel.codex_tank(self.home).tank, Tank(87, 5))

    def test_old_week_files_are_named_in_the_answer(self):
        now = time.time()
        self.weeks("50", str(now + 3e5))
        self.log(codex_log(8, now + 9e5, ago(0)))
        left, reset = (self.home / name for name in fuel.WEEK_FILES)

        def ask(*words):
            return subprocess.run(
                [sys.executable, "-B", fuel.__file__, *words],
                env=os.environ | {"HOME": str(self.home)},
                capture_output=True, text=True, check=True,
            ).stdout  # fmt: skip

        for ages, old in (
            ((0, 0), False),
            ((3500, 3500), False),
            ((3700, 0), True),
            ((0, 3700), True),
        ):
            for file, age in zip((left, reset), ages, strict=True):
                os.utime(file, (now - age, now - age))
            said = json.loads(ask("--json")).get("week_files")
            self.assertEqual(said, "older than an hour" if old else None, ages)
            self.assertEqual("more than an hour ago" in ask(), old, ages)

    def test_one_of_a_vendor_is_read_from_its_own_files_only(self):
        ask = mock.Mock(return_value=[account("claudeAgent", 71), account("codex", 75, "primary")])
        subscriptions = self.machine().subscriptions
        end = time.time() + HOUR
        self.weeks(reset=str(end))
        self.log(codex_log(8, end))
        found = fuel.readings(subscriptions, self.home, ask)
        self.assertEqual([one.tank.left for one in found.values()], [50, 92])
        self.weeks("much")
        self.log(codex_log(99, 5) + '{"used_percent"\n')
        found = fuel.readings(subscriptions, self.home, ask)
        self.assertEqual([one.tank for one in found.values()], [None, None])
        self.assertIn("the status line of Claude Code left no week", found["claudeAgent"].why)
        self.assertIn("a session log of Codex cannot be read", found["codex"].why)
        ask.assert_not_called()

    def test_t3_is_asked_once_for_all_that_share_the_files(self):
        self.write(CLAUDE, CLAUDE_2, CODEX, CODEX_2)
        accounts = [
            *(account("claudeAgent", 71), account("claude2", 40)),
            *(account("codex", 32, "secondary"), account("codex2", 20, "primary")),
        ]
        ask = mock.Mock(return_value=accounts)
        found = fuel.readings(self.machine().subscriptions, self.home, ask)
        self.assertEqual([one.tank.left for one in found.values()], [71, 40, 32, 20])
        wanted = fuel.moment(accounts[2]["limits"]["checkedAt"])
        self.assertEqual(found["codex"].read_at, wanted)
        ask.assert_called_once()
        silent = mock.Mock(side_effect=Unreadable("T3 Code gives no use: slow"))
        found = fuel.readings(self.machine().subscriptions, self.home, silent)
        for one in found.values():
            self.assertIsNone(one.tank)
            self.assertIn("share the files of its program; T3 Code gives no use: slow", one.why)
        silent.assert_called_once()

    def test_t3_is_asked_once_when_the_programs_never_wrote_their_use(self):
        accounts = [
            account("claudeAgent", 71, at=ago(3500)),
            account("codex", 32, "primary", ago(1)),
        ]
        ask = mock.Mock(return_value=accounts)
        found = fuel.readings(self.machine().subscriptions, self.home, ask)
        self.assertEqual([one.tank.left for one in found.values()], [71, 32])
        ask.assert_called_once()
        self.log(codex_log(8, time.time() + HOUR))
        found = fuel.readings(self.machine().subscriptions, self.home, ask)
        self.assertEqual([one.tank.left for one in found.values()], [71, 92])

    def test_expired_weeks_use_one_fresh_t3_plan_for_both_vendors(self):
        now = time.time()
        end = now - HOUR - 60
        self.weeks("0", str(end))
        self.log(codex_log(100, end))
        accounts = [
            account("claudeAgent", 2, at=ago(300)),
            account("codex", 80, "primary", ago(300)),
        ]
        ask = mock.Mock(return_value=accounts)
        table = self.machine()
        found = fuel.readings(table.subscriptions, self.home, ask)
        result = plan(table, found, now)
        self.assertEqual(result["states"], {"claudeAgent": "reserve", "codex": "normal"})
        self.assertEqual((result["build"], result["effort"]), ("codex", "medium"))
        self.assertEqual([one.tank.left for one in found.values()], [2, 80])
        ask.assert_called_once()

    def test_reset_grace_and_t3_freshness_include_exactly_one_hour(self):
        self.write(CODEX)
        now = int(time.time())
        self.log(codex_log(100, now - HOUR))
        with mock.patch("time.time", return_value=now):
            ask = mock.Mock(return_value=[account("codex", 73, "primary", ago(HOUR))])
            table = self.machine()
            found = fuel.readings(table.subscriptions, self.home, ask)
            ask.assert_not_called()
            self.assertEqual(plan(table, found, now)["build"], "codex")
            self.log(codex_log(100, now - HOUR - 1))
            found = fuel.readings(table.subscriptions, self.home, ask)
            self.assertEqual(found["codex"].tank.left, 73)
            ask.assert_called_once()

    def test_t3_freshness_has_two_ends_even_after_a_clock_rollback(self):
        self.write(CODEX)
        table = self.machine()
        with mock.patch("time.time", return_value=NOW):
            data = account("codex", 60, "primary", ago(0))
            data["limits"]["windows"][-1]["resetsAt"] = ago(-60 * HOUR)
        for age in (-60, 0, HOUR):
            with mock.patch("time.time", return_value=NOW + age):
                self.assertEqual(plan(table, self.read(data), NOW + age)["build"], "codex")
        for age in (-48 * HOUR, -61, HOUR + 1, 2 * HOUR):
            with self.subTest(age=age), mock.patch("time.time", return_value=NOW + age):
                why = "future" if age < 0 else "more than an hour ago"
                with self.assertRaisesRegex(policy.Refused, why):
                    plan(table, self.read(data), NOW + age)
        self.write(CODEX, CODEX_2)
        with mock.patch("time.time", return_value=NOW - 48 * HOUR):
            self.assertIn("future", self.read(data)["codex"].why)

    def test_expired_week_and_failed_refresh_give_both_reasons(self):
        now = time.time()
        self.write(CODEX)
        self.log(codex_log(100, now - 2 * HOUR))
        table = self.machine()
        old = account("codex", 80, "primary", ago(3700))
        expired = account("codex", 80, "primary", ago(300))
        expired["limits"]["windows"][-1]["resetsAt"] = ago(2 * HOUR)
        for ask, reason in (
            (mock.Mock(return_value=[expired]), "T3 Code also reports an expired week"),
            (mock.Mock(return_value=[old]), "more than an hour ago"),
            (mock.Mock(side_effect=Unreadable("T3 Code gives no use")), "T3 Code gives no use"),
        ):
            with self.subTest(reason=reason):
                found = fuel.readings(table.subscriptions, self.home, ask)
                with self.assertRaises(policy.Refused) as caught:
                    plan(table, found, now)
                self.assertIn("Codex week expired", str(caught.exception))
                self.assertIn(reason, str(caught.exception))
                self.assertIn(fuel.REFRESH, str(caught.exception))

    def test_an_old_or_missing_answer_of_t3_says_what_to_do(self):
        old = [account("claudeAgent", 71, at=ago(3700)), account("codex", 32, "primary", ago(3700))]
        silent = Unreadable("T3 Code gives no use")
        for answer, words in (
            ({"return_value": old}, "T3 Code read it more than an hour ago"),
            ({"return_value": []}, "T3 Code names 0 accounts"),
            ({"side_effect": silent}, "T3 Code gives no use"),
        ):
            ask = mock.Mock(**answer)
            for one in fuel.readings(self.machine().subscriptions, self.home, ask).values():
                self.assertIsNone(one.tank)
                self.assertIn("on this machine; " + words, one.why)
                self.assertTrue(one.why.endswith(f". To do: {fuel.REFRESH}"), one.why)
            ask.assert_called_once()

    def test_two_that_share_the_files_may_have_an_older_answer(self):
        self.write(CLAUDE, CLAUDE_2)
        old = [account("claudeAgent", 71, at=ago(9e4)), account("claude2", 40, at=ago(9e4))]
        self.assertEqual([one.tank.left for one in self.read(*old).values()], [71, 40])

    @unittest.skipIf(os.geteuid() == 0, "root reads every file")
    def test_a_file_that_exists_is_never_replaced_by_t3(self):
        ask = mock.Mock(return_value=[account("claudeAgent", 71, at=ago(1))])
        self.write(CLAUDE)
        left, reset = (self.home / name for name in fuel.WEEK_FILES)

        def dangling():
            left.unlink()
            reset.unlink()
            left.symlink_to("gone")

        for spoil in (
            lambda: left.write_text(""),
            left.unlink,
            reset.unlink,
            dangling,
            lambda: left.parent.chmod(0),
        ):
            left.unlink(missing_ok=True)
            self.weeks()
            self.addCleanup(left.parent.chmod, 0o755)
            spoil()
            found = fuel.readings(self.machine().subscriptions, self.home, ask)["claudeAgent"]
            self.assertIsNone(found.tank)
            self.assertNotIn("To do", found.why)
        ask.assert_not_called()

    @unittest.skipIf(os.geteuid() == 0, "root reads every file")
    def test_logs_of_codex_that_exist_are_never_replaced_by_t3(self):
        ask = mock.Mock(return_value=[account("codex", 71, "primary", ago(1))])
        self.write(CODEX)
        self.log("{}\n", "sessions/2026")
        folder = self.home / ".codex/sessions/2026"
        self.addCleanup(folder.chmod, 0o755)
        for mode in (0o755, 0):
            folder.chmod(mode)
            found = fuel.readings(self.machine().subscriptions, self.home, ask)["codex"]
            self.assertIsNone(found.tank)
            self.assertIn("session log", found.why)
        ask.assert_not_called()
        folder.chmod(0o755)
        (folder / "a.jsonl").unlink()
        found = fuel.readings(self.machine().subscriptions, self.home, ask)["codex"]
        self.assertEqual(found.tank.left, 71)

    def test_two_of_one_vendor_never_share_its_files(self):
        self.weeks()
        self.write(CLAUDE, CLAUDE_2)
        found = self.read(account("claudeAgent", 71), account("claude2", 32))
        self.assertEqual([one.tank.left for one in found.values()], [71, 32])
        self.assertIsNone(self.read(account("claudeAgent", 71))["claude2"].tank)

    def test_a_missing_or_damaged_file_is_said(self):
        self.write(CLAUDE)
        for left in (None, "", "much"):
            if left is not None:
                self.weeks(left)
            why = self.read()["claudeAgent"].why
            self.assertIn("the status line of Claude Code left no week", why)

    def test_a_damaged_log_is_said(self):
        self.write(CODEX)
        for text in ('{"used_percent"', '["used_percent"]\n', "", codex_log(None, 5)):
            self.log(text)
            found = self.read()["codex"]
            self.assertIsNone(found.tank, text)
            self.assertIn("Codex", found.why)

    def test_invalid_t3_week_is_unreadable(self):
        self.write(CODEX)
        for key, bad in (
            ("usedPercent", float("nan")),
            ("usedPercent", 101),
            ("resetsAt", "2027-01-01"),
            ("resetsAt", None),
        ):
            with self.subTest(key=key, bad=bad):
                data = account("codex", 50, "primary", ago(1))
                data["limits"]["windows"][-1][key] = bad
                found = self.read(data)["codex"]
                self.assertIsNone(found.tank)
                self.assertIn("T3 Code", found.why)

    def test_another_form_of_t3_is_said(self):
        self.write(CLAUDE, CLAUDE_2)
        broken = account("claudeAgent", 50)
        broken["limits"]["windows"] = [{"kind": "weekly"}]
        no_week = account("claudeAgent", 50, "seven_day_other")
        two = (account("claudeAgent", 50), account("claudeWorker", 50))
        for accounts, words in (
            ([broken], "another form"),
            ([no_week], "no week"),
            (two, "2 accounts"),
            ([{}], "another form"),
        ):
            found = self.read(*accounts)["claudeAgent"]
            self.assertIsNone(found.tank)
            self.assertIn(words, found.why)

    def test_t3_that_is_missing_or_fails(self):
        done = subprocess.CompletedProcess
        for answer in (
            FileNotFoundError("t3"),
            subprocess.TimeoutExpired("t3", 10),
            [done([], 1, "", "")],
            [done([], 0, "no json", "")],
            [done([], 0, "{}", "")],
        ):
            with (
                mock.patch.object(subprocess, "run", side_effect=answer),
                self.assertRaisesRegex(Unreadable, "T3 Code gives no use"),
            ):
                fuel.t3_accounts()

    def test_no_reason_holds_the_account(self):
        self.write(CLAUDE, CLAUDE_2)
        broken = account("claudeAgent", 50)
        broken["limits"] = {}
        for accounts in ([broken], [account("other", 5)], [account("claudeAgent", 5)] * 2):
            self.assertNotIn("someone", self.read(*accounts)["claudeAgent"].why)


if __name__ == "__main__":
    unittest.main()
