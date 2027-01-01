"""The overview names what waits for the user and what each project works on, also when a part fails."""

import datetime
import json
import os
import unittest

import overview
from loop.git_for_tests import INIT
from stand_in import FILES, World

MORE = """
[threads]
word = "Job"
[train]
work = "next"
release = "main"
"""
ROADMAP = """[roadmap]
file = "PLAN.md"
heading = "What comes next"
"""
PLAN = """# Plan
1. **Not this one.**
## What comes next
Some words.
1. **A faster kettle** until it sings. More.
   1. a detail
2. Tea for two. With milk.
3. **Cups:** nine of them
## Later
4. **Not this one either.**
"""
# Each tool writes down its call and prints the file of the project in whose checkout it runs.
TOOL = """#!/bin/sh
echo "${0##*/} $*" >> ../calls
[ -e "../${0##*/}.json" ] || { echo "no network" >&2; exit 1; }
cat "../${0##*/}.json"
"""


class Overview(World):
    files = (*FILES, "overview.py", "loop/job_rows.py", "orchestrator/kit.py")

    def setUp(self):
        super().setUp()
        (self.top / "tools").mkdir()
        for name in ("t3", "gh"):
            (self.top / "tools" / name).write_text(TOOL)
            (self.top / "tools" / name).chmod(0o755)

    def shop(self, name, roadmap=ROADMAP):
        """Make a project with an empty queue, no thread, no request and no question."""
        top = self.project(name)
        file, where = top / "project.toml", top / "checkout"
        text = f'repository = "own/{name}"\n{file.read_text()}{MORE.format(top=top)}{roadmap}'
        file.write_text(text)
        self.git(*INIT, "-q", "-b", "main", where=where)
        (where / "PLAN.md").write_text(PLAN)
        self.git("add", "-A", where=where)
        self.git("commit", "-q", "-m", "plan", where=where)
        self.git("update-ref", "refs/remotes/origin/main", "HEAD", where=where)
        (top / "state/decisions.md").write_text("# Open questions\n")
        self.fill(top)
        return top

    def fill(self, top, rows=(), threads=(), requests=()):
        """Write the jobs as (number, workstream, more) and what T3 and GitHub answer."""
        queue = [
            {"num": number, "title": f"Job {number}: work {number}", "branch": f"b{number}"}
            | {"base": "a" * 40, "workstream": workstream}
            | more
            for number, workstream, more in rows
        ]
        started = {
            row["num"]: json.dumps({"threadId": f"t{row['num']}"})
            for row in queue
            if row.pop("started", False)
        }
        listed = [
            {"threadId": name, "title": f"Thread {name}", "status": status, "projectId": "p"}
            | dict(zip(("title",), title, strict=False))
            for name, status, *title in threads
        ]
        pulls = [
            {"number": number, "title": f"Request {number}", "headRefName": branch}
            | {"isDraft": draft, "isCrossRepository": fork}
            for number, branch, draft, fork in requests
        ]
        for name, value in (
            *(("state/queue.json", queue), ("state/dispatched.json", started)),
            *(("t3.json", listed), ("gh.json", pulls)),
        ):
            (top / name).write_text(json.dumps(value))

    def text(self):
        path = f"{self.top}/tools{os.pathsep}{self.environment()['PATH']}"
        code, out, error = self.call("overview.py", PATH=path)
        self.assertEqual((code, error), (0, ""))
        self.assertLessEqual(max(map(len, out.splitlines())), 60)
        return out

    def block(self, name):
        """Return all lines of one project below its first one."""
        parts = self.text().rstrip().split("\n\n")
        (own,) = (part for part in parts if part.startswith(f"{name.upper()} "))
        return own.splitlines()[1:]

    def test_jobs_stand_under_their_workstreams(self):
        go = {"started": True}
        top = self.shop("alpha")
        rows = [(str(n), "a faster kettle.", go) for n in (1, 2, 3)]
        rows += [("4", "Cups", {"base": "HOLD: x. NEXT: y"}), ("5", "Cups", {}), ("6", "Cups", {})]
        rows += [("7", "Cups", go), ("8", "no such item", go), ("9", "Cups", go), ("10", 7, {})]
        rows += [("11", "", go | {"base": None})]
        live = [(f"t{n}", "running") for n in (1, 2, 3, 8)]
        ended = [("t7", "completed"), ("t9", "completed"), ("x", "running"), ("y", "idle")]
        requests = [(70, "b7", False, False), (71, "b1", False, False), (72, "b9", True, True)]
        self.fill(top, rows, live + ended, [*requests, (73, "b7", True, False)])
        wanted = """\
 alpha : A faster kettle
   now 1 (#71) work 1
   now 2 work 2
   and 1 more
 alpha : Tea for two
 alpha : Cups
   handed over, not merged:
     7 (#70, #73 draft) work 7
   next 5 work 5
   and 2 more
 NOT PLACED: 4
   now 8 work 8
   next 10 work 10
   no job found: thread Thread x
   no job found: draft request #72 Request 72"""
        self.assertEqual(self.block("alpha"), wanted.splitlines())
        calls = (top / "calls").read_text().splitlines()
        self.assertEqual(sorted(call.split()[0] for call in calls), ["gh", "t3"])
        self.assertFalse((top / "state/t3-project-id").exists(), "it only reads")
        (top / "state/t3-project-id").write_text("other\n")
        self.assertIn(" what runs is not known, T3 gives no answer: T3 projectId", self.text())

    def test_a_thread_finds_its_job_without_an_entry_or_a_row(self):
        top = self.shop("alpha")
        rows = [(n, "Cups", {}) for n in ("5", "6", "50")]
        rows += [("4", "Cups", {"base": "HOLD: x. NEXT: y"})]
        titled = [("a", "running", "Job 5: work 5"), ("b", "completed", "Job 6: work 6")]
        self.fill(top, rows[:2] + rows[3:], [*titled, ("t8", "running", "Renamed")])
        (top / "state/dispatched.json").write_text('{"8": "{\\"threadId\\": \\"t8\\"}"}')
        wanted = [" alpha : A faster kettle", " alpha : Tea for two", " alpha : Cups"]
        wanted += ["   now 5 work 5", "   next, held: 4 work 4"]
        self.assertEqual(self.block("alpha"), [*wanted, " NOT PLACED: 1", "   now 8 Renamed"])
        self.fill(top, rows[2:3], titled[:1])
        wanted[3:] = ["   next 50 work 50", " NOT PLACED: 1", "   now 5 work 5"]
        self.assertEqual(self.block("alpha"), wanted)

    def test_a_long_workstream_is_cut_at_a_word_and_its_project_never(self):
        name = "a-project-with-a-name-of-many-signs"
        self.assertEqual(
            overview.placed(name, "Kettles and cups for everybody"), f" {name} : Kettles and cups …"
        )
        self.assertEqual(overview.placed("x" * 58, "Cups and tea"), f" {'x' * 58} : …")

    def test_five_questions_oldest_first(self):
        one, two = self.shop("alpha"), self.shop("beta")
        today = datetime.datetime.now()
        days = [today - datetime.timedelta(days=n) for n in (1, 2, 3, 40)]
        new, old, older, oldest = (f"{day.day} {day:%b}" for day in days)
        long = f"- {older}: {'word ' * 60}end"
        (one / "state/decisions.md").write_text(f"# Q\n\n{long}\n- {new} 10:30: F\n- {new}: G\n")
        (two / "state/decisions.md").write_text(
            f"  # A remark\nNo day\n- {oldest}: B\n- {old}: D\n- as D\n"
        )
        part = self.text().split("\n\n")[1].splitlines()
        self.assertEqual(part[:3], ["WAITS FOR YOU: 7", " beta: No day", f" beta: {oldest}: B"])
        self.assertTrue(part[3].startswith(f" alpha: {older}: word"))
        self.assertTrue(part[5].endswith("word …"), part[5])
        self.assertEqual(part[6:], [f" beta: {old}: D", " beta: as D", " and 2 more"])

    def test_a_day_of_last_year(self):
        now = datetime.datetime(2031, 1, 2, 9)
        for text, day in (
            ("2 Jan 18:00: x", (2031, 1, 2, 18)),
            ("31 Dec: x", (2030, 12, 31)),
            ("31 Feb: x", None),
            ("When?", None),
        ):
            with self.subTest(text):
                self.assertEqual(overview.written(text, now), day and datetime.datetime(*day))

    def test_what_fails_is_named_and_the_rest_prints(self):
        quiet, bad, old = self.shop("quiet"), self.shop("bad"), self.shop("old", roadmap="")
        for name in ("t3.json", "gh.json", "state/queue.json", "state/decisions.md"):
            (quiet / name).unlink()
        (bad / "project.toml").write_text("[lead\n")
        (old / "state/queue.json").write_text('[{"num": "x"}]')
        wanted = """\
 next: no list on file
 what runs is not known, T3 gives no answer: t3 ended with
   code 1: no network
 what waits for a merge is not known, GitHub gives no
   answer: gh ended with code 1: no network
 quiet : A faster kettle
 quiet : Tea for two
 quiet : Cups"""
        self.assertEqual(self.block("quiet"), wanted.splitlines())
        wanted = """\
 workstreams: no roadmap named in the settings
 next: job 1 of the queue has the number 'x': write 7
 now: nothing"""
        self.assertEqual(self.block("old"), wanted.splitlines())
        out = self.text()
        self.assertIn("\nBAD broken\n cannot read the settings", out)
        self.assertEqual(
            out.split("\n\n")[1].splitlines(),
            ["WAITS FOR YOU: 0, and 2 of 3 lists not read", " quiet: no list on file"]
            + [" bad: its list is not read, the settings are broken"],
        )

    def test_a_strange_answer_hides_neither_good_rows_nor_other_projects(self):
        top, _ = self.shop("alpha", roadmap=""), self.shop("beta")
        good = [("5", "", {"started": True}), ("6", "", {})], [("t5", "running")]
        now, next_ = "   now 5 work 5", "   next 6 work 6"
        queue = " job 7 of the queue has missing or invalid fields: branch"
        github = " what waits for a merge is not known, GitHub gives no"
        for name, change, named, rows in (
            ("gh.json", lambda _: None, github, [now, next_]),
            ("gh.json", lambda _: {}, github, [now, next_]),
            ("gh.json", lambda _: [{}], " a request on GitHub has missing", [now, next_]),
            ("t3.json", lambda _: {}, " what runs is not known, T3 gives", [next_]),
            ("t3.json", lambda old: [*old, {"projectId": "p"}], " a thread of T3", [now, next_]),
            ("state/queue.json", lambda _: {}, " next: ", ["   now 5 Thread t5"]),
            ("state/queue.json", lambda old: [*old, {"num": 7, "title": "x", "base": ""}],
             queue, [now, next_]),
            ("state/dispatched.json", lambda _: [], " next is not known:",
             ["   no job found: thread Thread t5"]),
        ):  # fmt: skip
            with self.subTest(name=name, named=named):
                self.fill(top, *good)
                (top / name).write_text(json.dumps(change(json.loads((top / name).read_text()))))
                lines = self.block("alpha")
                self.assertTrue(any(line.startswith(named) for line in lines), lines)
                jobs = ("   now ", "   next ", "   no job ")
                self.assertEqual([line for line in lines if line.startswith(jobs)], rows)
                self.assertFalse([line for line in lines if "nothing" in line], lines)
                self.assertIn(" beta : Cups", self.block("beta"))

    def test_a_roadmap_that_is_not_there_or_unclear(self):
        top = self.shop("alpha")
        where, settings = top / "checkout", (top / "project.toml").read_text()
        for file, text, words in (
            ("PLAN.md", PLAN.replace("Later", "What comes next"), "has 2 headings 'What comes"),
            ("PLAN.md", PLAN.replace("What comes", "Maybe"), "has no headings 'What comes next'"),
            ("PLAN.md", PLAN.replace("Tea for two", "cups"), "workstreams: unclear, PLAN.md"),
            ("PLAN.md", PLAN.replace("Tea for two. With milk.", " "), "workstreams: unclear"),
            ("PLAN.md", PLAN.replace("1. ", "- ").replace("2. ", "").replace("3. ", ""), "unclear"),
            ("GONE.md", PLAN, "fatal: path 'GONE.md'"),
        ):
            with self.subTest(words):
                (where / "PLAN.md").write_text(text)
                self.git("commit", "-q", "--allow-empty", "-am", "other", where=where)
                self.git("update-ref", "refs/remotes/origin/main", "HEAD", where=where)
                (top / "project.toml").write_text(settings.replace("PLAN.md", file))
                lines = self.block("alpha")
                self.assertIn(words, " ".join(" ".join(lines).split()))
                self.assertFalse([line for line in lines if " : " in line])
        (top / "project.toml").write_text(settings.replace('heading = "What comes next"', ""))
        self.assertIn("missing key: roadmap.heading", self.text())

    def test_each_call_is_one_line_in_the_private_state(self):
        self.shop("alpha")
        before = {path for path in self.top.rglob("*") if path.is_file()}
        self.assertIn("WAITS FOR YOU: nothing\n", self.text())
        out = self.text()
        self.assertIn("next: nothing in the queue", out)
        calls = self.list.parent / "overview-calls"
        self.assertRegex(calls.read_text(), r"\A(\d{4}-\d\d-\d\d \d\d:\d\d\n){2}\Z")
        new = {path for path in self.top.rglob("*") if path.is_file()} - before
        self.assertEqual(new, {calls, self.top / "alpha/calls"})
        calls.unlink()
        calls.mkdir()
        self.assertIn("this call is not counted", self.text())

    def test_the_start_names_the_command(self):
        self.shop("alpha")
        self.assertIn(
            "\nWhat every project works on: python3 -B overview.py\n", self.call("start.py")[1]
        )


if __name__ == "__main__":
    unittest.main()
