"""Tests of the cost report, with small made session files in a private home and a stand-in gh."""

import contextlib
import datetime
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import tomllib
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import cost
import sessions
from stand_ins import INIT, git

ROOT = cost.ROOT
DAY, NEXT = "2026-03-09", "2026-03-10"
CLAUDE, CODEX, CHEAP = "claude-opus-5-6", "gpt-6.2-sol", "claude-sonnet-5-6"
PRICES = tomllib.loads((ROOT / "delegation/prices.toml").read_text())["models"]
MILLION = 1_000_000
NO_MERGE = "nothing merged"
# It answers for a repository with the file of its name, and fails without one.
GH = """#!/bin/sh
while [ "$1" != "-R" ]; do shift; done
cat "$HOME/gh/$(basename "$2")" 2>/dev/null || { echo "no such repository" >&2; exit 1; }
"""
# A stand-in, because not every machine that runs the tests has the real one.
ZSTD = """#!/bin/sh
for file; do :; done
grep -q broken "$file" && exit 1
cat "$file"
"""
# It gives the program the day in TODAY, at noon of UTC.
CLOCK = """
import datetime, os
real = datetime.datetime
class Pinned(real):
    @classmethod
    def now(cls, zone=None):
        noon = real.fromisoformat(os.environ["TODAY"] + "T12:00:00+00:00")
        return noon.astimezone(zone) if zone else noon.astimezone().replace(tzinfo=None)
datetime.datetime = Pinned
"""
LIST = """
[[projects]]
name = "{name}"
checkout = "{top}/checkout"
settings = "{top}/project.toml"
slots = 0
"""
SETTINGS = """
repository = "made-up/{name}"
checkout = "{top}/checkout"
[lead]
folder = "{top}/state"
[[lead.children]]
name = "stream"
command = ["python3", "-B", "/factory/loop/stream.py", "--settings", "{top}/project.toml"]
[paths]
folder = "{top}/work"
goal = "{top}/goal.md"
worktrees = "{top}/trees"
"""


def after(day, days=1):
    """Return the day that comes so many days later."""
    return str(datetime.date.fromisoformat(day) + datetime.timedelta(days=days))


def claude(number, folder, model=CLAUDE, day=DAY, command=None, **use):
    """Return a row of Claude Code with one answer."""
    content = [{"type": "tool_use", "name": "Bash", "input": {"command": command}}]
    message = {"id": number, "model": model, "usage": use, "content": content if command else []}
    row = {"type": "assistant", "cwd": str(folder), "timestamp": f"{day}T12:00:00.000Z"}
    return row | {"message": message}


def codex(number, folder, *uses, root=None, command=None, model=CODEX, day=DAY):
    """Return the rows of a session of Codex. Each use is (input with cached, cached, output)."""
    at = {"timestamp": f"{day}T12:00:00.000Z"}
    head = {"id": number, "session_id": root or number, "cwd": str(folder)}
    rows = [
        at | {"type": "session_meta", "payload": head},
        at | {"type": "turn_context", "payload": {"model": model}},
    ]
    if command:
        call = {"type": "custom_tool_call", "input": json.dumps({"cmd": command})}
        rows.append(at | {"type": "response_item", "payload": call})
    for total, (given, cached, output) in enumerate(uses):
        last = {"input_tokens": given, "cached_input_tokens": cached, "output_tokens": output}
        info = {"last_token_usage": last, "total_token_usage": {"total_tokens": total}}
        rows.append(at | {"type": "event_msg", "payload": {"type": "token_count", "info": info}})
    return rows


class World(unittest.TestCase):
    """A home folder with one project and its merges."""

    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.list, self.queue = self.home / "machine.toml", self.home / "queue"
        self.list.write_text(f'[queue]\nfolder = "{self.queue}"\nslots = 1\n')
        for name, text in (("gh", GH), ("zstd", ZSTD)):
            self.script(name, text)
        (self.home / "gh").mkdir()
        (self.home / "clock").mkdir()
        (self.home / "clock/sitecustomize.py").write_text(CLOCK)
        self.kept, self.today = self.queue / "cost-days.jsonl", NEXT
        self.shop = self.project("shop")
        self.merges("shop", DAY)

    def script(self, name, text):
        (self.home / "bin").mkdir(exist_ok=True)
        path = self.home / "bin" / name
        path.write_text(text)
        path.chmod(0o755)

    def project(self, name):
        top = self.home / name
        for part in ("checkout", "work", "state", "trees/job"):
            (top / part).mkdir(parents=True)
        git("-C", top / "checkout", *INIT, "-q")
        (top / "project.toml").write_text(SETTINGS.format(name=name, top=top))
        with self.list.open("a") as file:
            file.write(LIST.format(name=name, top=top))
        return top

    def merges(self, name, *days):
        rows = [{"mergedAt": f"{day}T10:00:00Z"} for day in days]
        (self.home / "gh" / name).write_text(json.dumps(rows))

    def write(self, place, rows):
        path = self.home / place
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("".join(json.dumps(row) + "\n" for row in rows))

    def claude(self, name, *rows):
        self.write(f".claude/projects/{name}.jsonl", rows)

    def codex(self, name, rows, folder="sessions/2026/03/09", end="jsonl"):
        self.write(f".codex/{folder}/rollout-{name}.{end}", rows)

    def start(self, top):
        """Return the command with which an orchestrator starts a program of its project."""
        return f"python3 -B /factory/loop/stream.py --settings {top}/project.toml"

    def begin(self, *words, program="machine/cost.py"):
        env = {key: value for key, value in os.environ.items() if not key.startswith("FACTORY_")}
        path = f"{self.home / 'bin'}{os.pathsep}{env['PATH']}"
        own = {"HOME": str(self.home), "PATH": path, "TZ": "Etc/GMT-2"}
        own |= {"PYTHONPATH": str(self.home / "clock"), "TODAY": self.today}
        return subprocess.Popen(
            [sys.executable, "-B", ROOT / program, *map(str, words)],
            env=env | own | {"FACTORY_MACHINE": str(self.list)},
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        )  # fmt: skip

    def call(self, *words):
        child = self.begin(*words)
        out, error = child.communicate(timeout=60)
        return child.returncode, out, error

    def report(self, last=DAY, days=1):
        """Keep nothing of before, then ask on the day after each of these days."""
        self.kept.unlink(missing_ok=True)
        for back in reversed(range(days)):
            self.today = after(last, 1 - back)
            out = self.again(days)
        return out

    def again(self, days=1):
        code, out, error = self.call(days)
        self.assertEqual((code, error), (0, ""))
        return out

    def line(self, text, day="all days", project="shop"):
        """Return the words of one line in the part of a project."""
        part = next(one for one in text.split("\n\n") if one.startswith(f"{project}:"))
        row = next(row for row in part.splitlines() if row.strip().startswith(day))
        return row.strip().removeprefix(day).split()

    def costs(self, dollars, place=0, **more):
        """Check one column: 0 Claude, 1 Codex, 2 both, 3 running the factory."""
        self.assertEqual(self.line(self.report(), **more)[place], f"{dollars:.2f}")


class Tokens(World):
    def test_a_repeated_message_counts_once_over_rows_and_files(self):
        tree, price = self.shop / "trees/job", PRICES[CLAUDE]["output"]
        half, full = (claude("m1", tree, output_tokens=n * MILLION) for n in (1, 2))
        self.claude("a/one", half, full, full)
        self.claude("a/two", full, half, claude("m2", tree, output_tokens=MILLION))
        self.costs(3 * price)

    def test_each_kind_and_each_model_has_its_own_price(self):
        tree = self.shop / "trees/job"
        written = {"cache_creation_input_tokens": 3 * MILLION}
        hour = {"cache_creation": {"ephemeral_1h_input_tokens": MILLION}}
        self.claude(
            "a/one",
            claude("m1", tree, cache_read_input_tokens=10 * MILLION),
            claude("m2", tree, CHEAP, cache_read_input_tokens=10 * MILLION),
            claude("m3", tree, f"{CHEAP}-20260101", input_tokens=MILLION),
            claude("m4", tree, **written, **hour),
        )
        one, two = PRICES[CLAUDE], PRICES[CHEAP]
        read = 10 * one["cache_read"] + 10 * two["cache_read"]
        self.costs(read + two["input"] + 2 * one["cache_write"] + one["cache_write_long"])

    def test_codex_counts_cached_input_once_and_a_repeated_count_never(self):
        rows = codex("c1", self.shop / "trees/job", *[(200_000, 150_000, 100_000)] * 10)
        self.codex("one", [*rows, rows[-1]])
        price = PRICES[CODEX]
        self.costs(0.5 * price["input"] + 1.5 * price["cache_read"] + price["output"], 1)

    def test_archived_and_compressed_sessions_count_and_a_moved_one_once(self):
        tree, use = self.shop / "trees/job", (0, 0, MILLION)
        self.codex("one", codex("c1", tree, use))
        self.codex("one", codex("c1", tree, use), "archived_sessions")
        self.codex("two", codex("c2", tree, use), "archived_sessions")
        self.codex("three", codex("c3", tree, use), "archived_sessions", "jsonl.zst")
        self.costs(3 * PRICES[CODEX]["output"], 1)

    def test_a_compressed_session_that_cannot_be_read_is_named(self):
        self.codex("lost", [{"broken": 1}], "archived_sessions", "jsonl.zst")
        self.assertRegex(self.report(), r"compressed, and zstd cannot read it:\n  Codex .*lost")
        with (
            mock.patch.dict(os.environ, PATH=str(self.home / "none")),
            self.assertRaisesRegex(sessions.Unreadable, "no program zstd"),
            sessions.opened(str(self.home / "a.zst")),
        ):
            pass

    def test_a_fork_does_not_count_the_history_of_its_parent_again(self):
        tree, use = self.shop / "trees/job", (0, 0, MILLION)
        self.codex("parent", codex("c1", tree, use))
        rows = codex("c2", tree, use, use, root="c1")
        rows[0]["payload"] |= {"forked_from_id": "c1", "subagent_history_start_ordinal": 4}
        rows.insert(1, codex("c1", tree)[0])
        rows = [row | {"ordinal": place} for place, row in enumerate(rows)]
        self.codex("fork", rows)
        self.costs(2 * PRICES[CODEX]["output"], 1)
        del rows[0]["payload"]["subagent_history_start_ordinal"]
        self.codex("fork", rows)
        self.assertRegex(self.report(), r"may be wrong, a fork .*:\n  Codex c2")

    def test_a_broken_or_strange_row_is_named_and_the_others_count(self):
        tree, price = self.shop / "trees/job", PRICES[CODEX]["output"]
        odd = codex("c1", tree, *[(0, 0, MILLION)] * 3)
        del odd[3]["payload"]["info"]["last_token_usage"]
        self.codex("odd", odd)
        self.costs(2 * price, 1)
        self.assertRegex(self.report(), r"may be wrong, .*broken.*:\n  Codex c1\n")
        good = claude("m1", tree, output_tokens=MILLION)
        path = self.home / ".claude/projects/a/torn.jsonl"
        for torn in (json.dumps(good)[:-9], '{"type": "assist', "\0\0"):
            self.claude("a/torn", good)
            with path.open("a") as file:
                file.write(
                    f"{torn}\n{json.dumps(good | {'message': good['message'] | {'id': 'm2'}})}\n"
                )
            text = self.report()
            self.assertEqual(self.line(text)[0], f"{2 * PRICES[CLAUDE]['output']:.2f}")
            self.assertRegex(text, r"Claude torn")

    def test_only_an_unfinished_last_row_is_skipped_without_a_word(self):
        good = claude("m1", self.shop / "trees/job", output_tokens=MILLION)
        self.claude("a/torn", good)
        with (self.home / ".claude/projects/a/torn.jsonl").open("a") as file:
            file.write(json.dumps(good)[:-9])
            file.flush()
            self.assertNotIn("may be wrong", self.report())
            file.write("\n")
            file.flush()
            self.assertIn("may be wrong", self.report())

    def test_a_model_without_a_price_is_named_and_marks_the_average(self):
        tree = self.shop / "trees/job"
        known = claude("m1", tree, output_tokens=MILLION)
        self.claude("a/one", known, claude("m2", tree, "new-1", output_tokens=1234))
        text = self.report()
        self.assertEqual(self.line(text, DAY)[2], f">{PRICES[CLAUDE]['output']:.2f}")
        self.assertIn("> is too low. Without a price, not counted: new-1 (1,234 tokens)", text)
        self.claude("a/one", known, claude("m2", tree, "<synthetic>", output_tokens=0))
        self.assertNotIn("too low", self.report())


class Belongs(World):
    """Each session costs the output price of Claude: one million tokens."""

    def session(self, name, folder, command=None):
        number = name.replace("/", "-")
        self.claude(name, claude(number, folder, command=command, output_tokens=MILLION))

    def runs(self, count, running, project="shop"):
        """Check how many sessions the project has, and how many of them run the factory."""
        words, price = self.line(self.report(), project=project), PRICES[CLAUDE]["output"]
        self.assertEqual((words[2], words[3]), (f"{count * price:.2f}", f"{running * price:.2f}"))
        return words[4]

    def test_outside_a_worktree_it_runs_the_factory(self):
        self.session("a/work", self.shop / "trees/job")
        self.session("b/lead", self.shop / "checkout")
        self.assertEqual(self.runs(2, 1), "(50%)")

    def test_a_worktree_that_only_git_knows_is_work(self):
        tree = self.home / "elsewhere"
        git("-C", self.shop / "checkout", "commit", "-q", "--allow-empty", "-m", "x")
        git("-C", self.shop / "checkout", "worktree", "add", "-q", str(tree))
        self.session("a/work", tree)
        self.runs(1, 0)

    def test_the_lead_in_the_factory_is_who_started_the_programs_with_its_helpers(self):
        other = self.project("other")
        self.merges("other", DAY)
        self.session("f/lead", ROOT, self.start(self.shop))
        self.session("f/lead/subagents/helper", ROOT)
        self.session("f/second", ROOT, self.start(other))
        self.session("f/reader", ROOT)
        self.runs(2, 2)
        self.runs(1, 1, project="other")
        self.assertRegex(self.report(), r"folder of the factory, .*:\n  Claude reader \(\$")

    def test_who_starts_the_programs_leads_and_a_question_to_another_project_changes_nothing(self):
        other = self.project("other")
        self.merges("other", DAY)
        asks = f"python3 /factory/loop/merge.py --settings {other}/project.toml dry"
        self.session("f/lead", ROOT, f"{self.start(self.shop)}\n{asks}")
        self.runs(1, 1)
        self.runs(0, 0, project="other")

    def test_a_start_with_exec_leads_and_a_look_at_another_project_changes_nothing(self):
        other = self.project("other")
        self.merges("other", DAY)
        look = f"python3 -B /factory/loop/rounds.py --settings {other}/project.toml"
        self.session("f/lead", ROOT, f"{look}\nexec {self.start(self.shop)} --once")
        self.session("f/lead/subagents/helper", ROOT)
        self.session("t/trial", self.home / "tmp/lead/scratchpad")
        self.runs(3, 3)
        self.runs(0, 0, project="other")

    def test_another_lead_on_another_day_counts_too(self):
        for name, day in (("f/old", DAY), ("f/new", NEXT)):
            row = claude(name, ROOT, day=day, command=self.start(self.shop), output_tokens=MILLION)
            self.claude(name, row)
        text, price = self.report(NEXT, 2), PRICES[CLAUDE]["output"]
        self.assertEqual(self.line(text, DAY)[3], f"{price:.2f}")
        self.assertEqual(self.line(text)[3], f"{2 * price:.2f}")

    def test_a_codex_lead_and_its_helper_run_the_factory(self):
        use = (0, 0, MILLION)
        self.codex("one", codex("c1", ROOT, use, command=self.start(self.shop)))
        self.codex("two", codex("c2", ROOT, use, root="c1"))
        words = self.line(self.report())
        self.assertEqual(words[1], f"{2 * PRICES[CODEX]['output']:.2f}")
        self.assertEqual(words[3:5], [words[1], "(100%)"])

    def test_a_start_on_a_later_line_of_a_codex_command_is_seen(self):
        lines = f"cd /tmp\n{self.start(self.shop)}"
        shell = ["bash", "-lc", lines]
        script = f"await tools.exec_command({{cmd: {json.dumps(lines)}}})"
        for kind in (
            {"type": "function_call", "arguments": json.dumps({"cmd": lines})},
            {"type": "function_call", "arguments": json.dumps({"command": shell})},
            {"type": "custom_tool_call", "input": script},
        ):
            with self.subTest(kind):
                rows = codex("c1", ROOT, (0, 0, MILLION))
                rows.insert(2, rows[1] | {"type": "response_item", "payload": kind})
                self.codex("one", rows)
                self.assertEqual(self.line(self.report())[4], "(100%)")

    def test_a_session_of_two_projects_or_of_none_is_never_guessed(self):
        other = self.project("other")
        self.merges("other", DAY)
        both = f"{self.start(self.shop)}\n{self.start(other)}"
        self.session("f/both", ROOT, both)
        self.session("x/away", self.home / "shop-of-others")
        self.session("x/words", self.home, f"cat > notes <<'E'\n{self.start(self.shop)}\nE")
        text = self.report()
        for project in ("shop", "other"):
            self.assertEqual(self.line(text, project=project)[2], "0.00")
        self.assertRegex(text, r"two projects or more fit:\n  Claude both")
        self.assertRegex(text, r"in no folder of a project:\n  Claude (away|words).* (away|words)")

    def test_the_folder_of_a_session_goes_with_it(self):
        self.session("a/number-of-the-lead", self.shop / "checkout")
        self.session("b/scratch", self.home / "tmp/number-of-the-lead/scratchpad")
        self.runs(2, 2)


class Lines(World):
    def test_a_day_without_a_merge_counts_in_all_days(self):
        tree = self.shop / "trees/job"
        rows = [claude(day, tree, day=day, output_tokens=MILLION) for day in (DAY, NEXT)]
        late = claude("late", tree, "new-1", day="2026-03-11", output_tokens=MILLION)
        self.claude("a/one", *rows, late)
        self.merges("shop", DAY, DAY)
        text, price = self.report(NEXT, 2), PRICES[CLAUDE]["output"]
        self.assertEqual(self.line(text, DAY)[0], f"{price / 2:.2f}")
        self.assertIn(NO_MERGE, " ".join(self.line(text, NEXT)))
        self.assertEqual(self.line(text)[0], f"{price:.2f}")
        self.assertNotIn("new-1", text)

    def test_it_shows_seven_days_up_to_yesterday_in_few_lines(self):
        days = [after(DAY, n) for n in range(8)]
        for self.today in days[1:3]:
            self.assertEqual(self.call()[0], 0)
        self.today = after(days[-1])
        code, text, _ = self.call()
        self.assertEqual(code, 0)
        self.assertEqual(re.findall(r"^\d{4}-\d\d-\d\d", text, re.MULTILINE), days[1:])
        part = text.split("\n\n")[0].splitlines()
        self.assertLessEqual(len(part), 12)
        self.assertLessEqual(max(map(len, part)), 100)
        self.assertIn("running", part[1])
        self.assertEqual(text.count("List price is what the tokens would cost through the API"), 1)
        self.assertNotIn("Kept days:", text)

    def test_more_than_a_tenth_in_no_project_is_told_above_the_tables(self):
        tree, away = self.shop / "trees/job", self.home / "old-name/job"
        price = PRICES[CLAUDE]["output"]
        self.claude("a/work", claude("m1", tree, output_tokens=9 * MILLION))
        self.claude("b/away", claude("m2", away, output_tokens=MILLION))
        self.assertTrue(self.report().startswith("shop:"))
        self.claude("b/away", claude("m2", away, output_tokens=3 * MILLION))
        first, second = self.report().split("\n\n")[:2]
        self.assertEqual(
            first,
            "The numbers per project may be too low. In no project: "
            f"{DAY} ${3 * price:.2f} of ${12 * price:.2f} (25%)",
        )
        self.assertTrue(second.startswith("shop:"))
        # A bad day is told, also when all days together have less than a tenth in no project.
        good = claude("m3", tree, day=NEXT, output_tokens=99 * MILLION)
        self.claude("a/more", good)
        bad = f"In no project: {DAY} ${3 * price:.2f} of ${12 * price:.2f} (25%)\n\nshop:"
        self.assertIn(bad, self.report(NEXT, 2))
        # Without the dollars of each project the share is not known.
        self.project("other")
        self.assertNotIn("In no project:", self.report())

    def test_a_wrong_number_of_days_is_refused(self):
        for words, said in (((0,), "1 or more"), ((DAY,), DAY), ((1, 2), "2")):
            code, out, error = self.call(*words)
            self.assertEqual((code, out), (2, ""))
            self.assertIn(said, error)

    def log(self, *lines, last="2026-03-11"):
        """Write the log of the project, with the day of its last line as its time."""
        path = self.shop / "goal.md"
        path.write_text("\n".join(lines) + "\n")
        stamp = datetime.datetime.fromisoformat(f"{last}T12:00:00+00:00").timestamp()
        os.utime(path, (stamp, stamp))
        return path

    def test_the_year_of_a_line_comes_from_the_log_and_not_from_today(self):
        red = "NEEDS LEAD merge: PR 7 at 0a1b: red: unit"
        days = ["2026-03-10", "2026-12-31", "2027-01-01", "2027-03-10", "2028-02-29"]
        stamps = ("10 Mar", "31 Dec", "01 Jan", "10 Mar", "29 Feb")
        path = self.log(*(f"- {stamp} 12:00: {red}" for stamp in stamps), last="2028-02-29")
        self.assertEqual(cost.ended_red(path, days), dict.fromkeys(days, 1))
        path = self.log(f"- 31 Dec 12:00: {red}", last="2027-01-01")
        self.assertEqual(cost.ended_red(path, days[1:3]), {days[1]: 1, days[2]: 0})

    def test_quality_is_counted_or_has_no_data(self):
        row = self.line(self.report())
        self.assertEqual(row[-4:], ["no", "data", "no", "data"])
        self.assertEqual(self.report().count('"no data" means'), 1)
        self.review("1", "VERDICT: 2 faults")
        self.review("2", "VERDICT: no faults")
        self.review("3", "VERDICT: 3 faults")
        merge = "NEEDS LEAD merge: PR 7 at 0a1b"
        # The log has local time, here two hours before UTC: 01:30 is still the day before.
        log = [f"- 10 Mar 01:30: {merge}: red: unit", f"- 10 Mar 09:00: {merge}: red: unit"]
        log += [f"- 10 Mar 09:01: {merge}, not approved: red", f"- 10 Mar 09:02: {merge}: merged"]
        self.log(*log)
        text = self.report(NEXT, 3)
        self.assertEqual(self.line(text, "2026-03-08")[-4:], ["no", "data"] * 2)
        self.assertEqual(self.line(text, DAY)[-3:], ["no", "data", "1"])
        self.assertEqual(self.line(text, NEXT)[-4:], ["2", "of", "3", "1"])
        self.assertEqual(self.line(text)[-6:], ["2", "of", "3", "(1d)", "2", "(2d)"])

    def review(self, name, first, day=NEXT, repeat=""):
        """Write the report of a review on a day."""
        path = self.shop / "work" / f"{name}-review{repeat}.md"
        path.write_text(f"{first}\n")
        stamp = datetime.datetime.fromisoformat(f"{day}T12:00:00+00:00").timestamp()
        os.utime(path, (stamp, stamp))

    def test_a_review_in_another_form_is_named_and_a_zero_is_no_missing_data(self):
        self.log("- 09 Mar 09:00: NEEDS LEAD merge: PR 7 at 0a1b: late")
        self.review("1", "VERDICT: no faults", DAY)
        text = self.report()
        self.assertEqual(self.line(text)[-4:], ["0", "of", "1", "0"])
        self.assertNotIn("no data", text)
        self.assertNotIn("not counted", text)
        self.review("2", "VERDICT: 2 faults", DAY)
        self.review("3", "SOUND", DAY)
        text = self.report()
        self.assertEqual(self.line(text)[-4:], ["1", "of", "2", "0"])
        self.assertRegex(text, r"(?m)^  1 review not counted, .*: 3-review.md$")
        for name, first in (("4", "FAULTS: 9"), ("5", "VERDICT: FAULTS 10"), ("6", "")):
            self.review(name, first, DAY)
        text = self.report()
        self.assertEqual(self.line(text)[-4:], ["1", "of", "2", "0"])
        names = "3-review.md, 4-review.md, 5-review.md and 1 more"
        self.assertRegex(text, rf"(?m)^  4 reviews not counted, .*: {names}$")
        self.assertNotIn("may be wrong", text)
        # The day is kept: a later repair of the file changes nothing.
        self.review("3", "VERDICT: no faults", DAY)
        self.assertEqual(self.again(), text)

    def test_only_the_whole_first_line_in_the_agreed_form_is_a_verdict(self):
        good = ("no faults", "1 fault", "1 faults", "3 faults", "10 faults")
        for number, words in enumerate(good, 1):
            self.review(number, f"VERDICT: {words}", DAY)
        text = self.report()
        self.assertIn(" 4 of 5 ", text)
        self.assertNotIn("not counted", text)
        bad = ("no faults, correction: 3 faults", "00 faults", "0 faults", "2 fault", "3 faults ")
        for number, words in enumerate(bad, 11):
            self.review(number, f"VERDICT: {words}", DAY)
        text = self.report()
        self.assertIn(" 4 of 5 ", text)
        self.assertIn("  5 reviews not counted", text)

    def test_a_repeated_review_counts_by_the_same_rule(self):
        self.review("1", "VERDICT: 3 faults", DAY)
        self.review("1", "VERDICT: no faults", DAY, "-2")
        self.review("1", "FAULTS: 8", DAY, "-10")
        self.review("1", "An order for a second look", DAY, "-2.order")
        text = self.report()
        self.assertIn(" 1 of 2 ", text)
        self.assertRegex(text, r"(?m)^  1 review not counted, .*: 1-review-10.md$")

    def test_no_red_end_after_the_first_line_is_zero(self):
        self.log("- 09 Mar 09:00: NEEDS LEAD merge: PR 7 at 0a1b: late")
        self.assertEqual(self.line(self.report())[-3:], ["no", "data", "0"])

    def test_a_broken_project_or_a_silent_github_stops_no_other(self):
        for name in ("torn", "silent", "cut", "moved"):
            self.project(name)
        (self.home / "torn/project.toml").write_text("repository = [")
        self.merges("cut", *[DAY] * cost.MOST)
        self.merges("moved", DAY)
        settings = self.home / "moved/project.toml"
        settings.write_text(settings.read_text().replace("moved/checkout", "shop/checkout", 1))
        text = self.report()
        self.assertEqual(self.line(text)[2], "0.00")
        self.assertRegex(text, r"(?m)^torn: NOT REPORTED: .*project.toml")
        self.assertRegex(text, r"(?m)^moved: NOT REPORTED: .*belong to the checkout")
        self.assertRegex(text, r"(?m)^silent: NOT REPORTED: .*GitHub did not answer")
        self.assertRegex(text, r"(?m)^cut: NOT REPORTED: .*at most 1000")

    def test_sessions_of_a_project_without_an_answer_are_not_called_strange(self):
        (self.home / "gh/shop").unlink()
        self.project("other")
        self.merges("other", DAY)
        self.claude("a/one", claude("m", self.shop / "trees/job", output_tokens=MILLION))
        self.assertNotIn("Counted for no project", self.report())


class Kept(World):
    """Each day is counted once. The shop used one million tokens on each of four days."""

    def setUp(self):
        super().setUp()
        self.days = [after(DAY, n) for n in range(-1, 3)]
        tree = self.shop / "trees/job"
        rows = [claude(day, tree, day=day, output_tokens=MILLION) for day in self.days]
        self.claude("a/one", *rows)
        self.merges("shop", *self.days)
        self.price = f"{PRICES[CLAUDE]['output']:.2f}"

    def rows(self):
        return [json.loads(row) for row in self.kept.read_text().splitlines()]

    def shares(self):
        """Return the day and project of each kept row with dollars of a project."""
        return [(row["day"], row["project"]) for row in self.rows() if "project" in row]

    def inside(self, home=None):
        """Ask for the report in this process, for its own stand-ins."""
        own = {"HOME": str(home or self.home), "FACTORY_MACHINE": str(self.list)}
        path = f"{self.home / 'bin'}{os.pathsep}{os.environ['PATH']}"
        yesterday = datetime.date.fromisoformat(self.today) - datetime.timedelta(days=1)
        here = own | {"PATH": path}
        # bounded.py copied the environment when it was loaded, and gives that copy to gh.
        with mock.patch.dict(os.environ, here), mock.patch.dict(cost.bounded.ENV, here):
            listed = cost.project_list.read(self.list)
            return cost.report(self.kept, 1, listed, yesterday)

    def test_a_second_run_opens_no_session_and_asks_nobody(self):
        first, text = self.again(), self.kept.read_text()
        never = AssertionError("it must not look again")
        with (
            mock.patch.object(cost.sessions, "files", side_effect=never),
            mock.patch.object(cost, "look", side_effect=never),
        ):
            self.assertEqual(self.inside() + "\n", first)
        self.assertEqual(self.kept.read_text(), text)

    def test_what_changes_later_does_not_change_a_kept_day(self):
        first = self.again()
        self.claude("a/one")
        self.merges("shop")
        (self.shop / "checkout").rename(self.shop / "moved")
        (self.home / "moved").mkdir()
        self.assertEqual(self.again(), first)
        (self.shop / "moved").rename(self.shop / "checkout")
        self.today = after(NEXT)
        self.assertEqual(self.line(self.again(2), DAY), self.line(first, DAY))

    def test_the_first_run_counts_yesterday_and_nothing_before_it_ever(self):
        self.codex("old", [{"broken": 1}], "archived_sessions", "jsonl.zst")
        old = self.home / ".codex/archived_sessions/rollout-old.jsonl.zst"
        review = self.shop / "work/1-review.md"
        review.write_text("VERDICT: no faults\n")
        review.chmod(0)
        stamp = datetime.datetime.fromisoformat(f"{self.days[0]}T12:00:00+00:00").timestamp()
        for path in (old, review):
            os.utime(path, (stamp, stamp))
        text = self.again(3)
        self.assertNotIn("may be wrong", text)
        self.assertEqual(self.line(text)[2], self.price)
        self.assertEqual(self.shares(), [(DAY, "shop")])
        self.assertIn(f"Kept days: 1 of the 3 asked for. The first is {DAY}.", text)
        self.today = after(NEXT)
        self.assertIn("Kept days: 2 of the 3", self.again(3))
        self.assertNotIn(self.days[0], self.kept.read_text())

    def test_a_gap_of_two_days_is_filled_and_no_day_is_kept_twice(self):
        self.again()
        self.today = after(DAY, 3)
        text = self.again(3)
        for day in self.days[1:]:
            self.assertEqual(self.line(text, day)[2], self.price)
        self.again(3)
        self.assertEqual(self.shares(), [(day, "shop") for day in self.days[1:]])

    def test_two_runs_at_the_same_moment_keep_a_day_once(self):
        children = [self.begin(1) for _ in range(3)]
        said = {child.communicate(timeout=60)[0] for child in children}
        self.assertEqual(len(said), 1)
        self.assertEqual(self.shares(), [(DAY, "shop")])

    def test_a_project_without_an_answer_is_tried_again_alone_for_that_day(self):
        self.project("other")
        text = self.again()
        self.assertRegex(text, r"(?m)^other: NOT REPORTED: .*GitHub did not answer")
        self.assertEqual(self.shares(), [(DAY, "shop")])
        self.today = after(NEXT)
        self.assertRegex(self.again(2), r"(?m)^other: NOT REPORTED: .*GitHub did not answer")
        self.claude("b/other", claude("o", self.home / "other/trees/job", output_tokens=MILLION))
        self.merges("other", DAY)
        self.merges("shop")
        text = self.again(2)
        self.assertEqual(self.line(text, DAY, "other")[2], self.price)
        self.assertEqual(self.line(text, NEXT)[2], self.price)
        pairs = [(day, name) for name in ("shop", "other") for day in (DAY, NEXT)]
        self.assertEqual(sorted(self.shares()), sorted(pairs))

    def test_a_day_that_waits_says_why_and_is_in_no_sum(self):
        self.again()
        (self.home / "gh/shop").unlink()
        self.project("other")
        self.merges("other", NEXT)
        self.today = after(NEXT)
        text = self.again(2)
        self.assertRegex(text, rf"(?m)^{NEXT}  not counted, the next run tries again: GitHub did")
        self.assertEqual(self.line(text)[2], self.price)

    def test_sessions_of_a_broken_project_are_never_those_of_no_project(self):
        top = self.project("other")
        self.merges("other", DAY)
        self.claude("b/other", claude("o", top / "trees/job", output_tokens=MILLION))
        settings = (top / "project.toml").read_text()
        (top / "project.toml").write_text("repository = [")
        text = self.again()
        self.assertNotIn("Counted for no project", text)
        self.assertRegex(text, rf"until each project can be read:\n  {DAY}")
        (top / "project.toml").write_text(settings)
        text = self.again()
        self.assertEqual(self.line(text, project="other")[2], self.price)
        self.assertNotIn("no project", text)

    def test_a_project_that_comes_later_has_no_earlier_day(self):
        self.again()
        self.project("other")
        self.merges("other", *self.days)
        text = self.again()
        self.assertIn("other: new in the list.", text)
        self.assertEqual(self.shares(), [(DAY, "shop")])
        self.today = after(NEXT)
        part = self.again(2).split("\n\n")[1]
        self.assertIn(NEXT, part)
        self.assertNotIn(DAY, part)

    def test_what_no_project_used_is_kept_with_its_reason(self):
        self.claude("x/away", claude("m", self.home, output_tokens=MILLION))
        self.claude("x/new", claude("n", self.home, "new-1", output_tokens=1234))
        self.codex("lost", [{"broken": 1}], "archived_sessions", "jsonl.zst")
        first = self.again()
        shutil.rmtree(self.home / ".claude")
        shutil.rmtree(self.home / ".codex")
        self.assertEqual(self.again(), first)
        self.assertIn(f"Counted for no project, ${self.price}, in no folder of a project", first)
        self.assertIn("not in the dollars: new-1 (1,234 tokens)", first)
        self.assertRegex(first, r"may be wrong, .*:\n  Codex .*lost")

    def test_a_run_that_breaks_off_keeps_nothing_of_the_day(self):
        self.again()
        before, self.today = self.kept.read_text(), after(NEXT)
        for name in ("fsync", "replace"):
            with (
                self.subTest(name),
                mock.patch.object(cost.safe_write.os, name, side_effect=KeyboardInterrupt),
                self.assertRaises(KeyboardInterrupt),
            ):
                self.inside()
            self.assertEqual(self.kept.read_text(), before)
        self.assertEqual(self.line(self.again(2), NEXT)[2], self.price)

    def test_a_file_that_cannot_be_read_is_refused_by_name_and_stays(self):
        self.again()
        good = self.kept.read_text()
        opened, share, nobody = good.splitlines(keepends=True)
        wrong = {
            "": "last line",
            good[:-1]: "last line",
            good + "{\n": "line 4",
            good + "7\n": "line 4: it is no table",
            opened + share.replace('"merged"', '"merge"'): "line 2: missing key: merged",
            opened + share.replace('"running": ', '"running": -1'): "line 2: dollars.running",
            opened.replace(DAY, "someday"): "line 1: .*someday",
            share + opened: "line 1: no line before it opens",
            good + opened: "line 4: the same day",
            good + share: "line 4: the same day",
            good + nobody: "line 4: the same day",
        }
        self.today = after(NEXT)
        for text, said in wrong.items():
            with self.subTest(said):
                self.kept.write_text(text)
                code, out, error = self.call()
                self.assertEqual((code, out), (1, ""))
                self.assertRegex(error, rf"REFUSED: .*{re.escape(str(self.kept))}.*{said}")
                self.assertEqual(self.kept.read_text(), text)


class Sessions(World):
    """What is kept of each session, beside the days."""

    def setUp(self):
        super().setUp()
        self.beside = self.queue / "session-days.jsonl"
        with (self.shop / "project.toml").open("a") as file:
            file.write("[merge]\nbranch = 'job-(\\d+)'\n")

    def lines(self):
        return [json.loads(row) for row in self.beside.read_text().splitlines()]

    def test_a_session_keeps_its_job_model_effort_tokens_and_times_and_no_text(self):
        tree = self.shop / "trees/job"
        one = claude("m1", tree, output_tokens=5, input_tokens=2, command="echo secret")
        one |= {"gitBranch": "job-7-clean", "effort": "high"}
        two = claude("m2", tree, output_tokens=7) | {"timestamp": f"{DAY}T13:00:00.000Z"}
        self.claude("a/one", one, two, claude("m3", tree, day=NEXT, output_tokens=9))
        rows = codex("c2", tree, (10, 4, 1), root="c1")
        rows[0]["payload"]["git"] = {"branch": "other"}
        rows[1]["payload"]["effort"] = "low"
        self.codex("helper", rows)
        self.claude("b/lead", claude("m4", self.shop / "checkout", output_tokens=1))
        self.report()
        (line,) = self.lines()
        self.assertEqual((line["day"], line["project"]), (DAY, "shop"))
        found = {row["session"]: row for row in line["sessions"]}
        none = dict.fromkeys(sessions.Tokens._fields, 0)
        first, last = (f"{DAY}T{hour}:00:00.000Z" for hour in (12, 13))
        wanted = {"session": "one", "root": "one", "vendor": "Claude", "part": "work", "job": "7"}
        used = [
            {"model": CLAUDE, "tokens": none | {"output": 7}},
            {"model": CLAUDE, "effort": "high", "tokens": none | {"input": 2, "output": 5}},
        ]
        self.assertEqual(found["one"], wanted | {"first": first, "last": last, "used": used})
        helper = {"session": "c2", "root": "c1", "vendor": "Codex", "part": "work"}
        tokens = none | {"input": 6, "cache_read": 4, "output": 1}
        used = [{"model": CODEX, "effort": "low", "tokens": tokens}]
        self.assertEqual(found["c2"], helper | {"first": first, "last": first, "used": used})
        self.assertEqual(found["lead"]["part"], "running the factory")
        for text in ("secret", str(self.home), "clean"):
            self.assertNotIn(text, self.beside.read_text())

    def test_a_day_that_was_kept_before_gets_its_line_later_and_keeps_its_numbers(self):
        self.claude("a/one", claude("m", self.shop / "trees/job", output_tokens=5))
        self.report()
        days, line = self.kept.read_text(), self.beside.read_text()
        self.beside.unlink()
        self.again()
        self.assertEqual((self.kept.read_text(), self.beside.read_text()), (days, line))
        self.again()
        self.assertEqual(self.beside.read_text(), line)

    def test_a_line_that_is_wrong_stops_no_later_report_and_is_counted_again(self):
        self.claude("a/one", claude("m", self.shop / "trees/job", output_tokens=5))
        self.report()
        good = self.beside.read_text()
        for name, text in (
            ("not JSON", "{\n"),
            ("half a line without an end", good[:40]),
            ("no object", "7\n"),
            ("below zero", good.replace('"output": 5', '"output": -5')),
            ("no number", good.replace('"output": 5', '"output": true')),
            ("another kind", good.replace('"output": 5', '"out": 5')),
            ("no number of a job", good.replace('"first"', '"job": null, "first"')),
        ):
            with self.subTest(name):
                self.assertNotEqual(text, good)
                self.beside.write_text(text)
                self.again()
                self.assertEqual(self.beside.read_text(), text.removesuffix("\n") + "\n" + good)

    def test_a_pattern_that_finds_no_number_leaves_the_job_out(self):
        settings = self.shop / "project.toml"
        settings.write_text(settings.read_text().replace("job-(\\d+)", "job(-\\d+)?"))
        one = claude("m1", self.shop / "trees/job", output_tokens=5) | {"gitBranch": "job-x"}
        self.claude("a/one", one)
        self.report()
        (line,) = self.lines()
        self.assertEqual(line["sessions"][0]["session"], "one")
        self.assertNotIn("job", line["sessions"][0])

    def test_a_wrong_count_of_tokens_reaches_neither_file(self):
        tree = self.shop / "trees/job"
        self.claude("a/good", claude("m", tree, output_tokens=5))
        self.report()
        good = self.kept.read_text(), self.beside.read_text()
        for wrong in (-2, "7", True, 1.5, 10**400):
            for name in ("output_tokens", "input_tokens", "cache_read_input_tokens"):
                with self.subTest(wrong=str(wrong)[:9], name=name):
                    self.claude("a/wrong", claude("w", tree, **{name: wrong}))
                    rows = codex("c", tree, (1, 0, 1))
                    use = rows[-1]["payload"]["info"]["last_token_usage"]
                    use[name.replace("cache_read", "cached")] = wrong
                    self.codex("wrong", rows)
                    self.beside.unlink()
                    self.report()
                    self.again()
                    (row,), names = self.shares()
                    self.assertEqual(row, json.loads(good[0].splitlines()[1]) | {"unread": names})
                    self.assertEqual(self.beside.read_text(), good[1])

    def shares(self):
        rows = [json.loads(line) for line in self.kept.read_text().splitlines()]
        rows = [row for row in rows if row.get("project") == "shop"]
        self.assertIn("Claude wrong", rows[0]["unread"][sessions.TORN])
        return rows, rows[0]["unread"]

    def test_a_branch_or_an_effort_that_is_no_text_counts_as_absent(self):
        tree = self.shop / "trees/job"
        self.claude("a/one", claude("m", tree, output_tokens=5) | {"gitBranch": 42, "effort": 3})
        for number, tail in (("c1", "trunk"), ("c2", {"branch": 7})):
            rows = codex(number, tree, (1, 0, 1))
            rows[0]["payload"]["git"] = tail
            rows[1]["payload"]["effort"] = ["high"]
            self.codex(number, rows)
        self.report()
        (line,) = self.lines()
        self.assertEqual({row["session"] for row in line["sessions"]}, {"one", "c1", "c2"})
        for row in line["sessions"]:
            self.assertNotIn("job", row)
            self.assertNotIn("effort", row["used"][0])

    def test_less_input_of_codex_than_was_cached_is_a_wrong_count(self):
        self.codex("one", codex("c1", self.shop / "trees/job", (2, 3, 1), (10, 4, 1)))
        self.report()
        (line,) = self.lines()
        tokens = {"input": 6, "output": 1, "cache_read": 4, "cache_write": 0, "cache_write_long": 0}
        self.assertEqual(line["sessions"][0]["used"][0]["tokens"], tokens)
        self.assertIn(sessions.TORN, self.kept.read_text())

    def test_a_wrong_row_of_codex_does_not_hide_the_whole_one_with_its_total(self):
        rows = codex("c1", self.shop / "trees/job", (100, 30, 10))
        torn = json.loads(json.dumps(rows[-1]))
        del torn["payload"]["info"]["last_token_usage"]["output_tokens"]
        self.codex("one", [*rows[:-1], torn, rows[-1]])
        self.report()
        (line,) = self.lines()
        self.assertEqual(line["sessions"][0]["used"][0]["tokens"]["output"], 10)


class Morning(World):
    def setUp(self):
        super().setUp()
        self.other = self.project("other")
        self.merges("other", DAY)
        self.mark = self.queue / "cost-shown.json"

    def morning(self, top):
        return 1, "--morning", top / "project.toml"

    def test_the_first_call_shows_it_and_a_later_one_says_who_did(self):
        code, out, _ = self.call(*self.morning(self.shop))
        self.assertEqual(code, 0)
        self.assertIn("other: average", out)
        code, out, _ = self.call(*self.morning(self.other))
        self.assertRegex(out, r"\AThe cost report of today was shown at \d\d:\d\d by shop\.\n\Z")
        self.assertEqual(code, 0)
        self.assertIn("shop: average", self.again())
        self.mark.write_text(json.dumps(json.loads(self.mark.read_text()) | {"day": DAY}))
        self.assertIn("shop: average", self.call(*self.morning(self.other))[1])

    def test_two_calls_at_the_same_moment_give_one_report(self):
        children = [self.begin(*self.morning(top)) for top in (self.shop, self.other)]
        said = sorted(child.communicate(timeout=60)[0].count("\n") for child in children)
        self.assertEqual(said[0], 1)
        self.assertGreater(said[1], 5)

    def test_a_call_that_failed_or_did_not_ask_leaves_no_mark(self):
        self.report()
        self.assertFalse(self.mark.exists())
        self.kept.unlink()
        answers = {name: self.home / "gh" / name for name in ("shop", "other")}
        kept = {path: path.read_text() for path in answers.values()}
        for path in kept:
            path.unlink()
        code, out, error = self.call(*self.morning(self.shop))
        self.assertEqual((code, out), (1, ""))
        self.assertIn("no project could be reported", error)
        self.assertFalse(self.mark.exists())
        for path, text in kept.items():
            path.write_text(text)
        self.assertIn("shop: average", self.call(*self.morning(self.other))[1])
        self.assertTrue(self.mark.exists())

    def remover(self):
        """Put a stand-in in the place of the collector. Return the file that it writes."""
        said = self.home / "collected"
        path = self.home / "garbage.py"
        path.write_text(
            f"import sys\nopen({str(said)!r}, 'a').write(' '.join(sys.argv[1:]) + '\\n')"
        )
        self.enterContext(mock.patch.object(cost, "GARBAGE", path))
        return said

    def inside(self, *words):
        """Run the program in this process. Return what it printed, and its refusal."""
        own = {"HOME": str(self.home), "FACTORY_MACHINE": str(self.list)}
        here = own | {"PATH": f"{self.home / 'bin'}{os.pathsep}{os.environ['PATH']}"}
        out, error = io.StringIO(), ""
        with (
            mock.patch.dict(os.environ, here),
            mock.patch.dict(cost.bounded.ENV, here),
            mock.patch.object(sys, "argv", ["cost.py", *map(str, words)]),
            contextlib.redirect_stdout(out),
        ):
            try:
                cost.main()
            except (SystemExit, cost.factory_settings.Refused) as refused:
                error = str(refused)
        return out.getvalue(), error

    def asked(self, said):
        return said.read_text().splitlines() if said.exists() else []

    def test_after_the_report_the_collector_runs_once_for_each_project(self):
        said = self.remover()
        self.inside(1)
        self.assertEqual(self.asked(said), [])
        self.inside(*self.morning(self.shop))
        tops = (self.shop, self.other)
        self.assertEqual(
            self.asked(said), [f"--settings {top}/project.toml remove" for top in tops]
        )
        self.inside(*self.morning(self.other))
        self.assertEqual(len(self.asked(said)), 2)

    def test_a_report_that_failed_removes_nothing(self):
        said = self.remover()
        self.report()
        self.kept.write_text("torn")
        _, error = self.inside(*self.morning(self.shop))
        self.assertIn("REFUSED", error)
        self.assertEqual(self.asked(said), [])

    def test_a_collector_that_fails_is_told_and_the_report_stands(self):
        self.remover()
        cost.GARBAGE.write_text("import sys\nsys.exit('no such thing')")
        out, error = self.inside(*self.morning(self.shop))
        self.assertIn("shop: average", out)
        self.assertRegex(out, r"(?m)^ *shop: .*no such thing")
        self.assertEqual(error, "")

    def test_a_stranger_gets_no_report_and_leaves_no_mark(self):
        code, _, error = self.call(1, "--morning", self.home / "machine.toml")
        self.assertEqual(code, 1)
        self.assertIn("no project of the list has the settings", error)
        self.assertFalse(self.mark.exists())

    def asks(self, *words, code=0):
        child = self.begin(*words, program="inbox.py")
        out, error = child.communicate(timeout=60)
        self.assertEqual(child.returncode, code, out + error)

    def question(self, number):
        texts = ("--about", "A shelf.", "--title", "Which?", "--advice", "Red", "--waiting", "it")
        both = ("--choice", "Red", "--choice", "Blue")
        self.asks("ask", "shop", "job", "choose", str(number), *texts, *both)

    def digest(self):
        """Return the two lines that stand before the numbers."""
        self.mark.unlink(missing_ok=True)
        code, out, error = self.call(*self.morning(self.shop))
        self.assertEqual((code, error), (0, ""))
        head, _, rest = out.partition("\n\n")
        self.assertIn("shop: average", rest)
        return head.splitlines()

    def test_the_questions_of_the_mac_stand_before_the_numbers(self):
        none = "Questions that wait for you: 0. In discussion: 0. Held back: 0."
        quiet = "Your answers yesterday: 0. Answers that no session has read: 0."
        self.assertEqual(self.digest(), [none, quiet])
        self.today = after(NEXT, -2)
        for number in range(1, 12):
            self.question(number)
        self.asks("answer", "shop-1", "1", "Red", "--via", "page")
        self.today = after(NEXT, -1)
        for number in (2, 3):
            self.asks("answer", f"shop-{number}", "1", "Blue", "--via", "page")
        self.asks("read", "shop-2", "1")
        self.asks("done", "shop-2", "1", "--outcome", "made")
        self.asks("talk", "shop-4", "1", "--via", "page")
        self.today = NEXT
        open_now = "Questions that wait for you: 8, the oldest for 2 d 0 h. "
        self.assertEqual(
            self.digest(),
            [
                open_now + "In discussion: 1. Held back: 1.",
                "Your answers yesterday: 2. Answers that no session has read: 2.",
            ],
        )
        self.assertNotIn("Questions", self.again())
        self.asks("answer", "shop-5", "1", "no", "--via", "page")
        self.asks("read", "shop-5", "1")
        self.asks("talk", "shop-5", "1", "--words", "Drop all of it", "--via", "page")
        said = " ".join(self.digest())
        self.assertIn("In discussion: 2.", said)
        self.assertIn("no session has read: 2.", said)

    def test_an_inbox_that_cannot_be_read_is_unknown_and_the_numbers_stand(self):
        record = self.list.with_name("inbox.json")
        for text in ("torn", "", '{"asks": [{}]}'):
            with self.subTest(text=text):
                record.write_text(text)
                (line,) = self.digest()
                self.assertIn("Questions for you, and your answers: unknown. ", line)
                self.assertIn(str(record), line)

    def test_a_time_that_cannot_be_converted_is_unknown_and_the_numbers_stand(self):
        self.question(1)
        self.asks("answer", "shop-1", "1", "Red", "--via", "page")
        record = self.list.with_name("inbox.json")
        kept = json.loads(record.read_text())
        kept["asks"][0]["revisions"][0]["reply"]["at"] = "0001-01-01T00:00:00+12:00"
        record.write_text(json.dumps(kept))
        (line,) = self.digest()
        self.assertIn(f"unknown. {record} is damaged", line)


if __name__ == "__main__":
    unittest.main()
