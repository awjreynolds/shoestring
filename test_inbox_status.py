"""Status shows only observed work, balances and complete counts."""

import subprocess
import tempfile
import time
import unittest
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import patch

import inbox_status as status
import overview
import project_list
from inbox_status import fuel

HOUR = 3600
NOW = 1800000000


class Weekly(unittest.TestCase):
    def setUp(self):
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(project_list, "place", return_value=folder / "machine.toml"))
        self.enterContext(patch.object(time, "time", return_value=NOW))
        self.history = folder / "status-fuel.json"

    def render(self, left, end, before, stamp=NOW, announced="", alerts=None):
        points = [[stamp - 10 * HOUR, before]] if before else []
        row = fuel.sample(left, end, stamp)
        return status.weekly(
            [("Week", row, announced, None, points)], [] if alerts is None else alerts
        )

    def test_both_sides_of_pace(self):
        end = NOW + 60 * HOUR
        self.assertIn("About 16% unused", self.render(40, end, 44))
        self.assertIn("On pace", self.render(40, end, 45))
        early = self.render(40, end, 46)
        self.assertIn(f"Reaches your {fuel.RESERVE}% reserve", early)
        self.assertIn("10.0 hours before", early)
        self.assertIn(fuel.clock(NOW + 50 * HOUR), early)
        self.assertIn("No forecast", self.render(40, end, 40))
        self.assertIn("No forecast", self.render(40, end, None))

    def test_last_hours_and_announced_reserve(self):
        alerts = []
        end = NOW + 10 * HOUR
        self.assertIn("On pace", self.render(8, end, 13, alerts=alerts))
        self.assertEqual(alerts, [])
        self.assertIn("At your reserve", self.render(3, end, 13, alerts=alerts))
        self.assertEqual(alerts, ["Week at reserve"])
        early = datetime.fromtimestamp(end, UTC).isoformat()
        self.assertIn("On pace", self.render(8, end + HOUR, 15, announced=early))
        self.assertIn("announced", self.render(8, end + HOUR, 15, announced=early))

    def test_old_future_or_after_reset_never_assumes_a_refill(self):
        alerts = []
        for stamp, end in [
            (NOW - fuel.OLD_SECONDS - 1, NOW + HOUR),
            (NOW + fuel.CLOCK_SKEW + 1, NOW + HOUR),
            (NOW - 1, NOW),
        ]:
            text = self.render(0, end, 25, stamp, alerts=alerts)
            self.assertIn("No forecast", text)
            self.assertNotIn("100% left", text)
            if end <= NOW:
                self.assertIn("waiting for a reading after the reset", text)
                self.assertNotIn("<progress", text)
        self.assertFalse(alerts)
        self.assertIn(
            "Not known · missing",
            status.weekly([("Week", fuel.Reading(None, why="missing"), "", None, [])], alerts),
        )

    def test_dated_points_never_cross_a_rise_a_day_or_a_reset(self):
        def record(left, at, reset=NOW + fuel.WEEK):
            return status.keep({"one": fuel.sample(left, reset, at)}, at)["one"]

        for n in range(30):
            points = record(80 - n, NOW + n * HOUR)
        self.assertEqual(len(points), 25)
        self.assertEqual(points[0], [NOW + 5 * HOUR, 75])
        later = NOW + 29 * HOUR + 1
        self.assertEqual(record(49, later), points[1:])
        self.assertEqual(record(50, later + 1), [[later + 1, 50]])
        self.assertEqual(record(40, later + HOUR, NOW + 2 * fuel.WEEK), [[later + HOUR, 40]])
        self.assertEqual(status.keep({"one": fuel.sample(0, NOW + 1, NOW - HOUR - 1)}, NOW), {})

    def test_history_does_not_follow_a_link(self):
        target = self.history.with_name("another")
        target.write_text("{}")
        self.history.symlink_to(target)
        with self.assertRaises(ValueError):
            status.keep({"one": fuel.sample(10, NOW + HOUR, NOW)}, NOW)
        self.assertEqual(target.read_text(), "{}")

    def test_bad_history_does_not_hide_good_balances(self):
        self.history.write_text("{")
        with (
            patch.object(status.policy, "machine") as machine,
            patch.object(fuel, "readings") as readings,
            patch.object(fuel, "plan") as plan,
        ):
            sub = machine.return_value
            sub.subscriptions = [status.policy.Subscription("anthropic", "plan", "one", "two", "")]
            sub.label.return_value = "Week"
            readings.return_value = {"one": fuel.sample(18, NOW + fuel.WEEK, NOW)}
            plan.return_value = {"states": {"one": "normal"}}
            text = status.weekly(status.balances(), [])
            self.assertIn("18% left", text)
            self.assertIn("History unavailable", text)
            self.assertEqual(self.history.read_text(), "{")


def facts(name, running):
    item = project_list.Project(name, commands=(["python", "a.py"], ["python", "b.py"]))
    state = {
        "state": "working" if running else "stopped",
        "programs": {"1": "a.py", "2": "b.py"} if running else {},
    }
    return item, {
        "name": name,
        "state": state,
        "standing": {"1": "current", "2": "old"},
        "repository": "shop/shop",
        "word": "Job",
        "unknown": set(),
        "missing": [],
        "workstreams": ["Kettle"],
        "started": {},
        "threads": [],
        "queue": {},
        "requests": [],
    }


def snapshot(**more):
    return {
        key: (time.time(), value)
        for key, value in ({"cards": [], "list": [], "fuel": []} | more).items()
    }


class Sessions(unittest.TestCase):
    def setUp(self):
        self.item, self.one = facts("Shop", True)
        self.other, self.stopped = facts("Tea", False)
        self.data = snapshot(list=[self.item, self.other])
        for item, one in [(self.item, self.one), (self.other, self.stopped)]:
            self.data[item.name, item.settings] = time.time(), (item, one)

    def test_every_level_and_two_threads_of_one_job(self):
        self.one["queue"] = {
            str(n): {
                "title": f"<img>{n}",
                "branch": f"head{n}",
                "workstream": "Kettle",
                "base": base,
            }
            for n, base in enumerate(["", "", "HOLD"])
        }
        self.one["threads"] = [
            {"threadId": t, "title": "Job 0: Shop", "status": "running"} for t in ("a", "b")
        ]
        self.one["requests"] = [
            {
                "number": 5,
                "title": "<script>",
                "headRefName": "head0",
                "isDraft": False,
                "isCrossRepository": False,
            }
        ]
        html = status.show(self.data)
        for text in [
            "All goes on",
            "Working",
            "Stopped",
            "a.py · current",
            "b.py · old",
            "<b>1</b>" * 4,
            "<b>0</b>" * 4,
        ]:
            self.assertIn(text, html)
        self.assertRegex(
            html, r"Kettle.*&lt;img&gt;0.*https://github.com/shop/shop/pull/5.*&lt;script&gt;"
        )
        self.assertNotIn("<img>", html)
        self.assertNotIn("<script>", html)

    def test_no_false_alert_for_a_stopped_project_or_broken_settings(self):
        self.stopped["state"] = {"state": "broken", "why": "<bad>"}
        self.assertIn("All goes on", status.show(self.data))
        self.one["state"]["programs"].pop("2")
        html = status.show(self.data)
        self.assertIn("Shop · b.py stopped", html)
        self.assertIn("&lt;bad&gt;", html)

    def test_each_partial_read_distinguishes_zero_from_unknown(self):
        for key in overview.READERS:
            with self.subTest(key):
                self.one.update(unknown={key}, missing=[f"Missing {key}"])
                html = status.show(self.data)
                self.assertIn(f"Missing {key}", html)
                if key != "workstreams":
                    self.assertIn("Not known", html)
                self.assertIn("<b>0</b>" * 4, html)
        self.one.update(
            unknown=set(), threads=[{"threadId": "a", "title": "unplaced", "status": "running"}]
        )
        self.assertIn("No matching job", status.show(self.data))
        self.assertIn("Not known", status.show(self.data))

    def test_unmatched_request_has_no_invented_job(self):
        self.one["repository"] = "a/../../bad"
        self.one["requests"] = [
            {
                "number": 5,
                "title": "Stove",
                "headRefName": "branch",
                "isDraft": True,
                "isCrossRepository": True,
            }
        ]
        html = status.show(self.data)
        self.assertRegex(html, r"No workstream.*No matching job.*Draft PR #5 · Stove")
        self.assertNotIn("https://", html)

    def test_damage_question_and_escaped_link(self):
        card = {
            "project": "Shop",
            "id": "q&1",
            "action": "damage",
            "revisions": [{"terms": {"title": "<title>"}}],
        }
        self.data["cards"] = time.time(), [card, card | {"action": "look"}]
        html = status.show(self.data)
        self.assertIn("1 damage notice", html)
        self.assertIn("1 question for you", html)
        self.assertIn("project=Shop&amp;focus=q%261&amp;all=1", html)
        self.assertIn("&lt;title&gt;", html)


class Sources(unittest.TestCase):
    def test_zero_and_a_missing_project_in_one_day(self):
        today = datetime.now(UTC).date()
        days = [str(today - timedelta(days=i)) for i in range(1, 15)]
        kept = status.cost_days.Kept(
            {day: ["Shop"] for day in days},
            {(day, "Shop"): {"merged": int(i < 7)} for i, day in enumerate(days)},
        )
        text = status.merges(kept)
        self.assertIn("<strong>0</strong>", text)
        self.assertIn("<strong>7</strong>", text)
        kept.opened[days[1]].append("Second")
        del kept.opened[days[0]]
        text = status.merges(kept)
        self.assertIn("Not known · missing " + (today - timedelta(days=1)).strftime("%d %b"), text)
        self.assertNotIn("<strong>7</strong>", text)
        self.assertIn("<strong>0</strong>", text)

    def test_missing_slow_and_damaged_sources_are_independent(self):
        for error in (
            OSError("missing"),
            subprocess.TimeoutExpired("source", 1),
            ValueError("<bad>"),
        ):
            with (
                self.subTest(error),
                patch.object(status, "machine", side_effect=error),
                patch.object(status, "cards", side_effect=error),
                patch.object(status.keeper, "memory_left", side_effect=error),
                patch.object(status, "balances", side_effect=error),
                patch.object(status.project_list, "place", side_effect=error),
                patch.object(status, "version", side_effect=error),
            ):
                reader = status.Reader()
                reader.refresh()
                self.assertEqual(
                    set(reader.data),
                    {"cards", "slots", "memory", "disk", "version", "merges", "fuel", "list"},
                )
                for _, value in reader.data.values():
                    self.assertIn("Not known", value)
                self.assertNotIn("<bad>", status.show(reader.snapshot()))
        old = {key: (time.time() - 121, "outdated") for key in reader.data}
        self.assertNotIn("outdated", status.show(old))
        self.assertIn("over two minutes", status.show(old))

    def test_partial_failure_keeps_healthy_sections(self):
        with (
            patch.object(status, "cards", return_value=[]),
            patch.object(status, "machine", return_value=(Path("unused"), {})),
            patch.object(status.capacity, "facts", side_effect=ValueError("no slots")),
            patch.object(status.keeper, "memory_left", return_value=0),
            patch.object(status.shutil, "disk_usage", side_effect=OSError("no disk")),
            patch.object(status.cost_days, "read", side_effect=status.inbox.Refused("bad days")),
            patch.object(status, "version", return_value="Sample"),
            patch.object(status, "balances", return_value=[]),
            patch.object(status.project_list, "place", return_value=Path(__file__)),
            patch.object(status.project_list, "read", return_value=[]),
        ):
            reader = status.Reader()
            reader.refresh()
            html = status.show(reader.snapshot())
            self.assertIn("Not known · no slots", html)
            self.assertIn("<b>0%</b>", html)
            self.assertIn("Not known · no disk", html)
            self.assertIn("Not known · bad days", html)
            self.assertIn("Sample", html)
            self.assertIn("No projects listed", html)

    def test_a_minute_after_completion_and_only_on_a_visit(self):
        reader = status.Reader()
        with (
            patch.object(status, "collect") as read,
            patch.object(time, "monotonic", return_value=10) as clock,
            patch.object(status.threading, "Thread") as thread,
        ):
            reader.refresh()
            clock.return_value = 69
            reader.snapshot()
            thread.assert_not_called()
            clock.return_value = 70
            read.assert_called_once()
            reader.snapshot()
            reader.snapshot()
            thread.return_value.start.assert_called_once()

    def test_read_only_rounds_and_missing_program_list(self):
        item = project_list.Project("Test")
        with patch.object(project_list.subprocess, "run") as run:
            run.return_value.returncode = 0
            run.return_value.stdout = (
                "LIVE: a.py, process 1: current; b.py, process 2: old, restarts by itself"
            )
            standing = {}
            self.assertEqual(project_list.live(item, standing), {"1": "a.py", "2": "b.py"})
            self.assertEqual(standing, {"1": "current", "2": "old"})
            self.assertEqual(run.call_args.args[0][-2:], ["--settings", item.settings])
            run.return_value.stdout = "missing"
            self.assertEqual(status.start.facts(item, {})["state"], "broken")

    def test_a_live_slot_opens_into_the_project(self):
        data = {"running": [{"slot": 2, "project": "<Shop>"}], "slots": 3}
        self.assertIn("1 of 3 in use", status.slots(data))
        self.assertIn("Slot 2 · &lt;Shop&gt;", status.slots(data))
        self.assertIn("0 of 3", status.slots(data | {"running": []}))

    def test_a_late_first_read_has_a_reason(self):
        self.assertIn(
            "still waiting", status.show({None: (time.time() - project_list.SECONDS - 1, None)})
        )

    def test_damaged_counts_do_not_make_a_total(self):
        day = str(datetime.now(UTC).date() - timedelta(days=1))
        with self.assertRaises(ValueError):
            status.merges(status.cost_days.Kept({day: ["A", "A"]}, {}))
        with self.assertRaises(ValueError):
            status.merges(status.cost_days.Kept({day: ["A"]}, {(day, "A"): {"merged": 0.5}}))

    def test_version_never_fetches_release_objects(self):
        with (
            patch.object(status.update, "newer") as newer,
            patch.object(
                status.update,
                "here",
                return_value={
                    "commit_here": "f" * 40,
                    "changed": True,
                    "later": 2,
                    "on_release": False,
                },
            ),
        ):
            self.assertIn("2 later commits, fffffff, with local changes", status.version())
            newer.assert_not_called()
