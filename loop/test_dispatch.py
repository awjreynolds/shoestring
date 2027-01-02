"""The dispatcher starts each ready job once, loses no start, and knows only its own project."""

import datetime
import fcntl
import json
import os
import subprocess
import sys
import tempfile
import unittest
import unittest.mock
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import job_rows
from project import PLAN, DispatchProject, Project, load
from world import PATIENCE, Session, is_free

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from setup_kit import apply

CLAUDE = {"vendor": "anthropic"}
CODEX = {"vendor": "openai"}
SECOND = CODEX | {"lead": "codex2", "worker": "codex2Worker"}
SIX = "mcp:01234567-89ab-4cde-8f01-23456789abcd"
QUIET = "", ""


class Case(unittest.TestCase):
    def setUp(self):
        self.top = Path(self.enterContext(tempfile.TemporaryDirectory(prefix="jobs-"))).resolve()
        self.enterContext(unittest.mock.patch.dict(os.environ, {"HOME": str(self.top)}))
        self.one = self.project("one")

    def project(self, name, subscriptions=(CLAUDE, CODEX), **more):
        project = DispatchProject(self.top / name, **more)
        self.addCleanup(project.end)
        wrong, setup = [], apply.Plan({})
        apply.plan_subscriptions(setup, apply.filled(subscriptions, wrong))
        self.assertEqual(wrong, [])
        (file,) = setup.files.values()
        apply.write(project.top / file.path.relative_to(self.top), file.after)
        return project


def plan(build, claude="normal", codex="normal"):
    return PLAN | {"build": build, "states": {"claudeAgent": claude, "codex": codex}}


class Coder(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        held = tempfile.TemporaryDirectory()
        cls.addClassCleanup(held.cleanup)
        cls.d = load("dispatch.py", Project(held.name).settings)

    def test_builder_of_the_plan(self):
        for build in ("claudeAgent", "codex", "none"):
            self.assertEqual(self.d.coder({}, plan(build)), build)

    def test_own_provider_stays(self):
        self.assertEqual(self.d.coder({"provider": "codex"}, plan("claudeAgent")), "codex")

    def test_a_proof_at_reserve_goes_to_the_builder(self):
        low = plan("claudeAgent", codex="reserve")
        self.assertEqual(self.d.coder({"provider": "codex", "proof": True}, low), "claudeAgent")

    def test_only(self):
        low = plan("claudeAgent", codex="reserve")
        item = {"provider": "codex", "proof": True, "only": True}
        self.assertEqual(self.d.coder(item, low), "codex")

    def test_both_empty(self):
        empty = plan("none", "reserve", "reserve")
        self.assertEqual(self.d.coder({"provider": "codex"}, empty), "codex")

    def test_effort(self):
        hard, claude, codex = {"hard": True}, "claudeAgent", "codex"
        for item, provider, state, effort in (
            ({}, claude, plan(claude), "effort=low"),
            (hard, claude, plan(claude), "effort=high"),
            ({}, claude, plan(claude, claude="burn"), "effort=high"),
            (hard, codex, plan(codex, codex="burn"), "reasoningEffort=high"),
            ({}, claude, plan(codex, codex="burn"), "effort=high"),
        ):
            self.assertEqual(self.d.choice(item, provider, state)[1], effort)

    def test_small_work(self):
        small, claude, codex = {"small": True}, "claudeAgent", "codex"
        for provider, state, wanted in (
            (claude, plan(claude), ["claude-sonnet-5-6", "effort=medium"]),
            (claude, plan(claude, claude="burn"), ["claude-opus-5-6", "effort=high"]),
            (codex, plan(codex, claude="save"), ["gpt-6.3-astra", "reasoningEffort=medium"]),
        ):
            self.assertEqual(self.d.choice(small, provider, state), wanted)

    def test_the_gauge_names_the_model(self):
        now = plan("claudeAgent") | {"models": {"claudeAgent": {"coding": ["next", "effort=max"]}}}
        self.assertEqual(self.d.choice({}, "claudeAgent", now), ["next", "effort=max"])
        self.assertIsNone(self.d.choice({"hard": True}, "claudeAgent", now))

    def test_risky_reviews_and_hard_proofs(self):
        for mark in ("risky", "proof"):
            found = self.d.choice({mark: True}, "codex", plan("claudeAgent"))
            self.assertEqual(found[1], "reasoningEffort=high")

    def test_a_codex_review_stays_at_medium(self):
        found = self.d.choice({"hard": True}, "codex", plan("claudeAgent"))
        self.assertEqual(found[1], "reasoningEffort=medium")


class Gauge(Case):
    """Use setup's subscription file, the real gauge and a private T3."""

    def ready(self, subscriptions, balances, **row):
        job = self.project("ready", subscriptions)
        self.enterContext(unittest.mock.patch.dict(os.environ, job.environment({})))
        os.environ.pop("FACTORY_MACHINE", None)
        gauge = ROOT / "delegation/fuel.py"
        job.settings.write_text(
            job.settings.read_text().replace(str(job.top / "gauge.py"), str(gauge))
        )
        job.commit("next")
        job.queue({"base": None} | row)
        t3 = job.top / "bin/t3"
        usage = 'if [ "$1 $2" = "usage limits" ]; then cat "$HOME/usage"; exit; fi'
        t3.write_text(t3.read_text().replace("pwd >>", f"{usage}\npwd >>"))
        self.usage(job, balances)
        with unittest.mock.patch.dict(sys.modules, {"brief": load("brief.py", job.settings)}):
            return job, load("dispatch.py", job.settings)

    def usage(self, job, balances, hours=100):
        now = datetime.datetime.now(datetime.UTC)
        reset = (now + datetime.timedelta(hours=hours)).isoformat()
        accounts = []
        for lead, left in balances.items():
            name = "seven_day" if lead == "claudeAgent" else "primary"
            week = {"id": name, "kind": "weekly", "usedPercent": 100 - left, "resetsAt": reset}
            limits = {"checkedAt": now.isoformat(), "windows": [week]}
            accounts.append({"id": f"x:{lead}", "limits": limits})
        (job.top / "usage").write_text(json.dumps({"accounts": accounts}))

    def held(self, job, dispatcher, reason):
        dispatcher.one_round()
        dispatcher.one_round()
        self.assertEqual((job.starts(), job.started()), ([], {}))
        self.assertEqual(job.told(), 1, job.goal.read_text())
        self.assertEqual(job.told(f"Job 7 did not start and will retry: {reason}"), 1)

    def goes_first(self, project):
        """Put this project first on the machine, and start its dispatcher, so that it works."""
        file = self.top / "machine.toml"
        row = f'name = "one"\ncheckout = "{project.top}/checkout"\nsettings = "{project.settings}"'
        file.write_text(f'first = "one"\n[queue]\nslots = 6\n[[projects]]\n{row}\nslots = 1\n')
        os.environ["FACTORY_MACHINE"] = str(file)
        project.real()

    def test_the_lead_hears_of_a_real_reserve_and_an_expired_week_but_of_no_hold(self):
        job, dispatcher = self.ready([CODEX, SECOND], {"codex": 40, "codex2": 90})
        self.goes_first(self.one)
        dispatcher.announce(dispatcher.fuel())
        saved = json.loads((job.state / "fuel.json").read_text())
        saved.pop("waiting", None)  # as the version before saved it
        (job.state / "fuel.json").write_text(json.dumps(saved))
        told = job.told("NEEDS LEAD fuel: ")
        # Percent left, hours to the reset, and what the lead has heard since the first plan.
        weeks = (40, 100, 0), (90, 100, 0), (40, 100, 0), (5, 100, 1), (90, 100, 1), (0, -2, 2)
        for left, hours, heard in weeks:
            self.usage(job, {"codex": left, "codex2": 90}, hours)
            for _ in range(2):
                dispatcher.announce(dispatcher.fuel())
            self.assertEqual(job.told("NEEDS LEAD fuel: ") - told, heard, (left, hours))

    def test_a_held_start_says_that_it_is_on_hold(self):
        job, dispatcher = self.ready([CODEX, SECOND], {"codex": 40, "codex2": 90}, provider="codex")
        self.goes_first(self.one)
        self.held(job, dispatcher, "codex is on hold for this project")
        self.assertIn("fuel.py --folder", job.goal.read_text())

    def test_only_waits_at_reserve_then_retries(self):
        job, dispatcher = self.ready([CODEX], {"codex": 0}, provider="codex", only=True)
        self.held(job, dispatcher, "codexWorker is at its reserve")
        self.usage(job, {"codex": 80})
        dispatcher.one_round()
        self.assertEqual(len(job.starts()), 1)

    def test_pinned_unknown_waits_even_with_another_builder(self):
        job, dispatcher = self.ready([CODEX, SECOND], {"codex2": 80}, provider="codex")
        self.held(job, dispatcher, "the week of codexWorker cannot be read")

    def test_no_readable_account_explains_the_hold_once(self):
        job, dispatcher = self.ready([CODEX], {}, provider="codex", only=True)
        self.held(job, dispatcher, "no plan without the use of each vendor: codex cannot be read")

    def test_pinned_reserve_waits_even_with_another_builder(self):
        job, dispatcher = self.ready([CODEX, SECOND], {"codex": 0, "codex2": 80}, provider="codex")
        self.held(job, dispatcher, "codexWorker is at its reserve")

    def test_the_hook_also_holds_ordinary_work_on_a_reviewer(self):
        job, dispatcher = self.ready(
            [CLAUDE, CODEX], {"claudeAgent": 75, "codex": 80}, provider="codex"
        )
        self.held(job, dispatcher, "Codex only reviews now")

    def test_second_account_uses_its_own_worker(self):
        job, dispatcher = self.ready([CODEX, SECOND], {"codex": 0, "codex2": 80})
        dispatcher.one_round()
        dispatcher.one_round()
        self.assertEqual(len(job.starts()), 1, job.goal.read_text())
        self.assertIn("--provider codex2Worker ", job.starts()[0])

    def test_custom_worker_from_setup(self):
        job, dispatcher = self.ready([CODEX | {"worker": "myCodex"}], {"codex": 80})
        dispatcher.one_round()
        self.assertEqual(len(job.starts()), 1, job.goal.read_text())
        self.assertIn("--provider myCodex ", job.starts()[0])

    def test_hard_proof_fallback_passes_the_command_of_the_lead(self):
        job, dispatcher = self.ready(
            [CLAUDE, CODEX],
            {"claudeAgent": 75, "codex": 0},
            title="Job 7: Hard proof",
            proof=True,
            provider="codex",
        )
        with unittest.mock.patch.object(dispatcher, "launch", wraps=dispatcher.launch) as launch:
            dispatcher.one_round()
        self.assertEqual(len(job.starts()), 1, job.goal.read_text())
        command = job.starts()[0]
        self.assertIn("--provider claudeWorker ", command)
        words = launch.call_args.args[1]
        result = subprocess.run(
            [sys.executable, "-B", ROOT / "delegation/thread.py", *words[2:]],
            input="the brief",
            cwd=job.top / "checkout",
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("--model claude-opus-5-6 --option effort=high ", command)


class ProjectID(unittest.TestCase):
    def setUp(self):
        folder = self.enterContext(tempfile.TemporaryDirectory())
        self.pin = Path(folder) / job_rows.PROJECT_ID
        self.settings = {"checkout": folder, "paths": {"folder": folder}}

    def listed(self, *names):
        rows = [{"projectId": name, "threadId": "t"} for name in names]
        return job_rows.project_threads(self.settings, lambda *_: rows)

    def test_an_empty_note_recovers_only_from_one_agreed_id(self):
        self.pin.touch()
        with self.assertRaises(job_rows.WrongProject):
            self.listed("own", "other")
        self.assertEqual(self.pin.read_text(), "")
        self.listed("own", "own")
        self.assertEqual(self.pin.read_text(), "own\n")
        with self.assertRaisesRegex(job_rows.WrongProject, "differs from own"):
            self.listed("other")

    def test_a_late_reader_of_an_empty_note_preserves_the_replacement(self):
        self.pin.touch()
        lock = fcntl.flock

        def race(file, mode):
            with unittest.mock.patch.object(fcntl, "flock", lock):
                self.listed("winner")
            lock(file, mode)

        with (
            unittest.mock.patch.object(fcntl, "flock", race),
            self.assertRaisesRegex(job_rows.WrongProject, "differs from winner"),
        ):
            self.listed("late")
        self.assertEqual(self.pin.read_text(), "winner\n")

    def test_a_reader_sees_a_whole_id_as_soon_as_the_note_appears(self):
        opened, link = Path.open, os.link
        seen = []

        def observe(path, mode="r", *args, **kwargs):
            file = opened(path, mode, *args, **kwargs)
            if path == self.pin and "x" in mode:
                seen.append(self.pin.read_text())
            return file

        def publish(source, target, *args, **kwargs):
            link(source, target, *args, **kwargs)
            seen.append(self.pin.read_text())
            self.assertEqual(seen[-1], "own\n")
            self.listed("own")

        with (
            unittest.mock.patch.object(Path, "open", observe),
            unittest.mock.patch.object(os, "link", publish),
        ):
            self.listed("own")
        self.assertEqual(seen, ["own\n"])

    def test_the_first_link_wins_even_if_another_writer_started_first(self):
        link = os.link

        def race(source, target, *args, **kwargs):
            with unittest.mock.patch.object(os, "link", link):
                self.listed("winner")
            link(source, target, *args, **kwargs)

        with (
            unittest.mock.patch.object(os, "link", race),
            self.assertRaisesRegex(job_rows.WrongProject, "differs from winner"),
        ):
            self.listed("late")
        self.assertEqual(self.pin.read_text(), "winner\n")
        self.assertEqual(list(self.pin.parent.iterdir()), [self.pin])


class Starts(Case):
    def test_mixed_projects_never_supply_a_start(self):
        job = self.one
        job.queue({})
        row = {"threadId": "other", "title": f"{job.word} 7: x", "status": "completed"}
        foreign = row | {"projectId": "foreign"}
        job.threads([foreign, row | {"threadId": "here", "title": "Reader"}])
        with unittest.mock.patch.dict(os.environ, job.environment({})):
            dispatcher = load("dispatch.py", job.settings)
            with self.assertRaisesRegex(ValueError, "projectId"):
                dispatcher.one_round()
            self.assertEqual((job.started(), job.starts()), ({}, []))
            job.lists("here")
            dispatcher.listed()
            job.enters({"7": json.dumps({"threadId": "other"})})
            job.threads([foreign])
            with self.assertRaisesRegex(ValueError, "dispatched.json.*other"):
                load("dispatch.py", job.settings).one_round()
            self.assertIn("7", job.started())
            self.assertIn("--project " + str(job.top / "checkout"), (job.top / "calls").read_text())

    def test_a_start_without_a_thread_that_t3_lists_stays_uncertain_and_is_told_once(self):
        def one(place, text, end):
            job = self.project(f"start-{place}")
            job.queue({})
            job.says(text, end)
            self.assertEqual((job.round(), job.round()), (QUIET, QUIET))
            said = " ".join(text.split()) or "it said nothing"
            entry = job.started()["7"]
            self.assertTrue(entry.startswith(f"uncertain: exit {end}: {said}"), entry)
            self.assertEqual((len(job.starts()), job.told()), (1, 1), text)

        answers = [("no such\nprovider", 1), ("[]", 0), ("", 0), ('{"threadId": null}', 0)]
        answers += [('{"threadId": " "}', 0), ('{"threadId": "t9"}', 0), ('{"threadId": "t7"}', 1)]
        with ThreadPoolExecutor(4) as pool:
            list(pool.map(lambda row: one(row[0], *row[1]), enumerate(answers)))

    def test_an_old_entry_with_an_error_is_told_once_and_a_thread_is_not(self):
        named = json.dumps({"threadId": SIX})
        old = {"5": "error", "6": '{"threadId": null}', "7": named, "8": SIX}
        self.one.enters(old)
        self.one.round()
        self.one.round()
        new = {"5": "uncertain: error", "6": 'uncertain: {"threadId": null}'}
        self.assertEqual(self.one.started(), old | new)
        self.assertEqual(self.one.told(), 2)
        self.assertEqual(self.one.told("start of Job 5 is uncertain: error."), 1)
        self.assertEqual(self.one.told("T3 lists no thread of Job 5\n"), 1)

    def test_a_dispatcher_killed_while_t3_starts_leaves_the_job_uncertain(self):
        self.one.queue({})
        (self.one.top / "long").touch()
        child = self.one.begin(ONLY_START="1")
        self.one.until((self.one.top / "busy").exists)
        child.kill()
        child.communicate()
        (self.one.top / "long").unlink()
        self.one.round()
        self.one.round()
        asked = "^uncertain: T3 was asked at .* and confirmed no thread$"
        self.assertRegex(self.one.started()["7"], asked)
        self.assertEqual((len(self.one.starts()), self.one.told()), (1, 1))

    def test_an_entry_lost_by_an_edit_by_hand_does_not_start_its_job_twice(self):
        self.one.queue({})
        self.one.enters({"6": "uncertain: exit 1"})
        self.one.round()
        for status in ("running", "completed", "failed", "idle"):
            with self.subTest(status):
                self.one.enters({"6": SIX})
                rows = (("t70", "Job 70: y"), ("t8", "Job 7b: y"), ("t7", "Job 7: x"))
                self.one.threads(
                    [{"threadId": n, "title": title, "status": status} for n, title in rows]
                )
                self.one.round()
                self.assertEqual(self.one.started(), {"6": SIX, "7": '{"threadId": "t7"}'})
                self.assertEqual(len(self.one.starts()), 1)
        self.assertEqual(self.one.told(), 0)

    def test_a_job_number_that_is_no_text_starts_one_job(self):
        self.one.queue({"num": 7})
        self.one.says('{"threadId": "t9"}', 0)
        self.assertEqual(self.one.round(), QUIET)
        self.one.queue({"num": "7"})
        self.assertEqual(self.one.round(), QUIET)
        self.assertEqual(list(self.one.started()), ["7"])
        self.assertEqual((len(self.one.starts()), self.one.told()), (1, 1))

    def test_mixed_duplicate_numbers_refuse_the_round_before_any_start(self):
        job = self.one
        job.queue({"num": 7}, {"num": "7"})
        child = job.begin()
        log = job.state / "dispatch.log"
        mark = job.state / "dispatch-round"
        job.until(lambda: mark.exists() or (log.exists() and " error " in log.read_text()))
        job.ask(child)
        self.assertEqual(child.communicate(timeout=PATIENCE), QUIET)
        self.assertIn("duplicate job number 7", log.read_text())
        self.assertFalse(mark.exists())
        self.assertEqual((job.starts(), job.started()), ([], {}))

    def test_a_job_number_that_is_no_number_is_refused_before_any_start(self):
        log = self.one.state / "dispatch.log"
        for number in (True, None, 7.0, -7, "07", "7a", " 7", "", ["7"]):
            self.one.queue({"num": "1"}, {"num": number, "file": "briefs/1.md"})
            log.write_text("")
            child = self.one.begin()
            self.one.until(lambda: " error " in log.read_text())
            self.one.ask(child)
            child.communicate(timeout=PATIENCE)
            self.assertIn(f"job 2 of the queue has the number {number!r}", log.read_text())
        self.assertEqual((self.one.starts(), self.one.started()), ([], {}))

    def test_an_edit_by_hand_during_a_start_stays(self):
        self.one.queue({})
        self.one.enters({"6": "uncertain: exit 1"})
        (self.one.top / "long").touch()
        child = self.one.begin(ONLY_START="1")
        self.one.until((self.one.top / "busy").exists)
        with (
            (self.one.state / "launch.lock").open("a") as lock,
            self.assertRaises(BlockingIOError),
        ):
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        self.one.enters({"6": SIX})
        self.one.ask(child)
        (self.one.top / "long").unlink()
        self.assertEqual(child.communicate(timeout=PATIENCE), QUIET)
        self.assertEqual(self.one.started(), {"6": SIX, "7": '{"threadId": "t7"}'})
        self.assertEqual(len(self.one.starts()), 1)

    def test_without_its_file_nothing_starts(self):
        self.one.queue({})
        path, log = self.one.state / "dispatched.json", self.one.state / "dispatch.log"
        for text in (None, "", '{"6": '):
            with self.subTest(text):
                path.unlink(missing_ok=True)
                log.write_text("")
                if text is not None:
                    path.write_text(text)
                child = self.one.begin()
                self.one.until(lambda: " error " in log.read_text())
                self.one.ask(child)
                child.communicate(timeout=PATIENCE)
                self.assertEqual(child.returncode, 0)
                self.assertEqual(path.read_text() if path.exists() else None, text)
                self.assertFalse((self.one.state / "dispatch-round").exists())
        self.assertEqual(self.one.starts(), [])

    def test_a_confirmed_start_is_kept_as_t3_said_it(self):
        self.one.queue({})
        self.one.round()
        self.assertEqual(self.one.started(), {"7": '{"threadId": "t7"}'})
        self.assertEqual(self.one.told(), 0)
        words = "--provider claudeWorker --model claude-opus-5-6 --option effort=low"
        wanted = (
            f"t3 thread start . - --title Job 7: x {words} --worktree {self.one.base} --branch b7"
        )
        self.assertEqual(self.one.starts(), [f"{wanted} --json"])
        places = set((self.one.top / "places").read_text().split())
        self.assertEqual(places, {f"{self.one.top}/checkout"})

    def test_a_request_waits_for_the_end_of_a_round(self):
        (self.one.top / "long").touch()
        child = self.one.begin()
        self.one.until((self.one.top / "busy").exists)
        self.one.ask(child)
        with self.assertRaises(subprocess.TimeoutExpired):
            child.wait(timeout=0.5)
        self.assertFalse((self.one.state / "dispatch-round").exists())
        (self.one.top / "long").unlink()
        self.assertEqual((child.communicate(timeout=PATIENCE), child.returncode), (QUIET, 0))
        self.assertTrue((self.one.state / "dispatch-round").exists())
        self.assertEqual(self.one.journal(child), ["listens", "stop", "ended"])

    def test_it_ends_with_the_session_that_started_it(self):
        self.one.queue()
        words = [self.one.programs / "dispatch.py", "--settings", self.one.settings]
        environ = self.one.environment({})
        session = Session(self, sys.executable, "-B", *words, env=environ, cwd=self.one.top)
        self.one.until((self.one.state / "dispatch-round").exists)
        self.assertFalse(is_free(self.one.state / "dispatch.lock"))
        session.kill()
        self.one.until(lambda: not session.lives())
        self.assertTrue(is_free(self.one.state / "dispatch.lock"))
        log = (self.one.state / "dispatch.log").read_text()
        self.assertEqual(log.count("the session that started it is gone"), 1)


class Choices(Case):
    """Which jobs of a queue start in one round."""

    def numbers(self, **more):
        self.one.round(**more)
        return list(self.one.started())

    def test_only_the_finished_worker_releases_its_branch_and_heavy_slot(self):
        self.one.commit("next")
        subprocess.run(["git", "-C", self.one.top / "checkout", "branch", "b7"], check=True)
        self.one.queue({"cargo": True}, {"num": "8", "base": "b7"}, {"num": "9", "cargo": True})
        worker = {"title": "Job 7: x", "threadId": "worker", "status": "completed"}
        reader = worker | {"title": "Job 7 reader: x", "threadId": "reader"}
        running = worker | {"status": "running"}
        for rows in (
            [worker | {"pendingBackgroundTasks": ["pending"]}],
            [running, reader],
            [reader, running],
            [running | {"title": "Renamed"}, reader],
            [reader],
        ):
            with self.subTest(rows=rows):
                self.one.enters({"7": json.dumps({"threadId": "worker"})})
                self.one.threads(rows)
                self.assertEqual(self.numbers(), ["7"] if rows != [reader] else ["7", "9"])

    def test_a_base_must_be_a_commit_or_the_branch_of_a_completed_job(self):
        self.one.queue(
            {"num": "1", "base": "HOLD for the lead"},
            {"num": "2", "base": "b4"},
            {"num": "3", "base": "b5"},
            {"num": "4"},
            {"num": "5"},
            {"num": "6", "base": "unknown"},
        )
        self.one.commit("next")
        subprocess.run(["git", "-C", self.one.top / "checkout", "branch", "b4"], check=True)
        rows = [("t4", "Job 4: x", "completed"), ("t5", "Job 5: x", "running")]
        rows = [{"threadId": n, "title": title, "status": state} for n, title, state in rows]
        self.one.threads([*rows, {"threadId": "t7", "title": "Other", "status": "idle"}])
        self.one.enters({n: json.dumps({"threadId": f"t{n}"}) for n in ("4", "5")})
        self.assertEqual(self.numbers(), ["4", "5", "2"])

    def test_a_row_may_name_its_workstream(self):
        for workstream in ("One page to read", "in no roadmap", 7):
            with self.subTest(workstream=workstream):
                (self.one.top / "calls").unlink(missing_ok=True)
                self.one.enters({})
                self.one.queue({"workstream": workstream})
                self.assertEqual(self.numbers(), ["7"])
                self.assertEqual(len(self.one.starts()), 1)
                self.assertNotIn("workstream", self.one.goal.read_text())

    def test_missing_inputs_hold_only_their_own_jobs_until_repaired(self):
        commit = self.one.commit("next")
        self.one.queue(
            {},
            {"num": "8", "base": "b7", "cargo": True},
            {"num": "10", "file": "briefs/later.md", "cargo": True},
            {"num": "11", "base": "b" * 40, "cargo": True},
            {"num": "9", "base": commit, "cargo": True},
        )
        self.one.enters({"7": json.dumps({"threadId": "worker"})})
        self.one.threads(
            [
                {"threadId": "worker", "title": "Job 7: x", "status": "completed"},
                {"threadId": "t7", "title": "Other", "status": "idle"},
            ]
        )
        for _ in range(3):
            self.assertEqual(self.numbers(), ["7", "9"])
        self.assertEqual(len(self.one.starts()), 1)
        self.assertEqual(self.one.told(), 3)
        subprocess.run(["git", "-C", self.one.top / "checkout", "branch", "b7"], check=True)
        (self.one.state / "briefs/later.md").write_text("Ready")
        self.assertEqual(self.numbers(), ["7", "9", "8"])
        self.assertEqual(self.numbers(), ["7", "9", "8", "10"])

    def test_a_job_without_a_base_starts_from_the_work_branch_of_the_settings(self):
        self.one.queue({"base": None})
        self.one.commit("main")
        work = self.one.commit("next")
        self.assertEqual(self.numbers(), ["7"])
        self.assertIn(f"--worktree {work} ", self.one.starts()[0])

    def test_one_heavy_job_at_a_time_and_a_pause_stops_all(self):
        self.one.queue({"num": "1", "cargo": True}, {"num": "2", "cargo": True}, {"num": "3"})
        (self.one.state / "PAUSE").touch()
        self.assertEqual(self.numbers(), [])
        (self.one.state / "PAUSE").unlink()
        self.assertEqual(self.numbers(), ["1", "3"])

    def test_a_finish_pause_during_the_last_lookup_prevents_a_start(self):
        self.one.queue({})
        pause = self.one.state / "PAUSE"
        t3 = self.one.top / "bin/t3"
        before = t3.read_text()
        calls = self.one.top / "calls"
        finish = (
            f'if [ "$(grep -c "thread list" "{calls}")" = 2 ]; then echo finish > "{pause}"; fi'
        )
        t3.write_text(before.replace("pwd >>", f"{finish}\npwd >>"))
        self.assertEqual(self.numbers(), [])
        self.assertEqual(self.one.starts(), [])
        self.assertEqual(pause.read_text(), "finish\n")
        pause.unlink()
        self.assertEqual(self.numbers(), ["7"])

    def test_a_heavy_job_waits_for_free_disk_and_no_other_job_does(self):
        self.one.queue({"num": "1", "cargo": True}, {"num": "2"})
        self.assertEqual(self.numbers(FREE_GIB="49.9"), ["2"])
        self.assertEqual(self.numbers(FREE_GIB="50"), ["2", "1"])

    def test_any_number_of_running_workers_leaves_the_decision_to_the_fuel(self):
        self.one.queue({})
        rows = [{"threadId": "t7", "title": "Other", "status": "idle"}]
        for number in range(100, 130):
            title = f"Job {number}: x"
            rows.append({"threadId": f"t{number}", "title": title, "status": "running"})
        self.one.threads(rows)
        self.assertEqual(self.numbers(), ["7"])

    def test_no_job_starts_when_both_subscriptions_are_at_their_reserve(self):
        self.one.queue({}, {"num": "8", "provider": "codex"})
        self.one.gauge(PLAN | {"states": dict.fromkeys(PLAN["states"], "reserve")})
        self.assertEqual(self.numbers(), [])

    def test_a_job_for_which_the_gauge_names_no_model_is_told_once_and_holds_no_other(self):
        self.one.queue({"small": True}, {"num": "8"})
        models = PLAN["models"]["claudeAgent"]
        left = {work: row for work, row in models.items() if work != "small"}
        self.one.gauge(PLAN | {"models": PLAN["models"] | {"claudeAgent": left}})
        self.numbers()
        self.one.round()
        calls = (self.one.top / "calls").read_text()
        self.assertEqual([calls.count(f"--title Job {number}: x") for number in (7, 8)], [0, 1])
        self.assertNotIn("7", self.one.started())
        wanted = "Job 7 did not start and will retry: the gauge names no model of claudeAgent"
        self.assertEqual(self.one.told(wanted), 1)

    def test_the_lead_hears_once_of_a_new_plan_and_of_a_late_pulse(self):
        pulse = self.one.top / "pulse/pulse.json"
        pulse.write_text("{}")
        os.utime(pulse, (1, 1))
        for more in ({}, {"week_files": "older than an hour"}):
            self.one.gauge(PLAN | more)
            self.one.round()
        self.assertEqual(
            self.one.told("NEEDS LEAD fuel: build claudeAgent at low, review codex"), 1
        )
        self.assertEqual(self.one.told("NEEDS LEAD pulse: "), 2)

    def test_the_brief_that_a_worker_gets_names_these_settings(self):
        self.one.queue({})
        self.one.round()
        sent = (self.one.top / "sent").read_text()
        for part in ("Do it.", f"--settings {self.one.settings} 7 --report", "RULES. Be kind."):
            self.assertIn(part, sent)


def reserve(**more):
    states = {"claudeAgent": "reserve", "codex": "normal"}
    return {"build": "codex", "states": states} | more


FIRST = reserve(waiting={"claudeAgent": "another project goes first"}, expired=[])
EXPIRED = FIRST | {"expired": ["claudeAgent"]}
NOBODY = {"build": "none", "review": "none"}


class Fuel(Case):
    """Which changes of the plan reach the lead. Every change reaches the log."""

    def announced(self, *changes):
        """Return the numbers of the told changes after the first plan, and how many are logged."""
        dispatcher = load("dispatch.py", self.one.settings)
        dispatcher.announce(PLAN)
        told = []
        for number, change in enumerate(changes, 1):
            before = self.one.told("NEEDS LEAD fuel: ")
            dispatcher.announce(PLAN | change)
            told += [number] * (self.one.told("NEEDS LEAD fuel: ") - before)
        logged = (self.one.state / "dispatch.log").read_text().count(" fuel: ")
        return told, logged - 1

    def test_the_hold_of_the_first_project_wakes_nobody(self):
        self.assertEqual(self.announced(FIRST, {}, FIRST), ([], 3))

    def test_nobody_can_build_and_somebody_can_again(self):
        self.assertEqual(self.announced(NOBODY, NOBODY | {"why": "still"}, {}), ([1, 3], 3))

    def test_the_review_has_no_model(self):
        self.assertEqual(self.announced({"review": "none"}, {}), ([1], 2))

    def test_the_benchmarks_change(self):
        self.assertEqual(self.announced({"benchmarks": "read again"}, {}), ([1, 2], 2))

    def test_a_new_real_reserve_is_told_once(self):
        changes = reserve(), reserve(why="still"), {}, FIRST, reserve()
        self.assertEqual(self.announced(*changes), ([1, 5], 5))

    def test_a_week_that_ran_out_unread_is_told_once(self):
        self.assertEqual(self.announced(FIRST, EXPIRED, EXPIRED | {"why": "x2"}), ([2], 3))

    def test_a_saved_file_that_is_no_whole_plan_counts_as_absent(self):
        dispatcher = load("dispatch.py", self.one.settings)
        for number, text in enumerate(("", '{"build', "[]", '{"build": "none"}', "\udcff"), 1):
            (self.one.state / "fuel.json").write_text(text, errors="surrogateescape")
            dispatcher.announce(PLAN)
            dispatcher.announce(PLAN)
            self.assertEqual(self.one.told("NEEDS LEAD fuel: "), number, text)
            self.assertEqual(json.loads((self.one.state / "fuel.json").read_text()), PLAN)


class TwoProjects(Case):
    def setUp(self):
        super().setUp()
        self.two = self.project("two", word="Task", work="trunk")

    def test_each_starts_its_own_jobs_with_its_own_word(self):
        self.one.queue({}, {"num": "9"})
        self.two.queue({}, {"num": "9"})
        for project in (self.one, self.two):
            project.threads(
                [
                    {"threadId": "t7", "title": "Other", "status": "idle"},
                    {"threadId": "t9", "title": f"{project.word} 9: x", "status": "running"},
                ]
            )
        children = [project.begin() for project in (self.one, self.two)]
        for project, child in zip((self.one, self.two), children, strict=True):
            project.until((project.state / "dispatch-round").exists)
            self.assertIsNone(child.poll())
            found = {"7": '{"threadId": "t7"}', "9": '{"threadId": "t9"}'}
            self.assertEqual(project.started(), found)
            self.assertEqual(len(project.starts()), 1)
            self.assertIn(f"--title {project.word} 7: x ", project.starts()[0])
        self.assertIn("--base next`", (self.one.top / "sent").read_text())
        self.assertIn("--base trunk`", (self.two.top / "sent").read_text())

    def test_neither_sees_stops_or_blocks_the_other(self):
        first, second = self.one.real(), self.two.real()
        for project, child in ((self.one, first), (self.two, second)):
            said = f"LIVE: dispatch.py, process {child.pid}: current\n"
            self.assertEqual(project.call("rounds.py"), (0, said, ""))
            code, _, error = project.call("dispatch.py")
            self.assertEqual(code, 1)
            self.assertIn(f"dispatch.py runs already as process {child.pid}.", error)
        code, out, error = self.one.call("rounds.py", "stop")
        ended = f"ended: dispatch.py, process {first.pid}\nNo program of the loop lives\n"
        self.assertEqual((code, out, error), (0, ended, ""))
        self.assertIsNone(second.poll())
        self.assertEqual(self.two.journal(second), ["listens"])

    def test_a_busy_or_paused_project_does_not_hold_the_other(self):
        (self.one.top / "long").touch()
        self.one.queue({})
        child = self.one.begin()
        self.one.until((self.one.top / "busy").exists)
        (self.one.state / "PAUSE").touch()
        self.two.queue({})
        self.two.round()
        self.assertEqual(list(self.two.started()), ["7"])
        self.assertIsNone(child.poll())


class Settings(Case):
    def test_every_call_names_the_same_paths_and_does_nothing(self):
        one, before = self.one, self.one.files()
        state = [f"state/{n}" for n in ("queue.json", "dispatched.json", "PAUSE", "fuel.json")]
        state += ["state/t3-project-id", "state/briefs/NUMBER.md", "state/briefs/rules.md"]
        reads = ["factory.toml", "checkout", "goal.md", "pulse/pulse.json", "gauge.py", *state]
        kept = "goal.md", "state/dispatched.json", "state/dispatch.log", "state/fuel.json"
        writes = ["lead/rounds", *kept, *(f"{name}.new" for name in kept)]
        writes += [
            "state/t3-project-id",
            "state/dispatch.lock",
            "state/launch.lock",
            "state/dispatch-round",
        ]
        lines = [f"read {one.top}/{n}" for n in reads] + [f"write {one.top}/{n}" for n in writes]
        wanted = 0, "\n".join(sorted(lines)) + "\n", ""
        call = "dispatch.py", "--paths"
        self.assertEqual(one.call(*call), wanted)
        self.assertEqual(
            one.call(*call, settings=False, FACTORY_SETTINGS=str(one.settings)), wanted
        )
        away = "dispatch.py", "--settings=../factory.toml", "--paths"
        self.assertEqual(one.call(*away, settings=False, folder=one.state), wanted)
        self.assertEqual(one.files(), before)

    def test_only_the_tables_that_every_project_has_are_needed(self):
        text = self.one.settings.read_text()
        self.one.settings.write_text(text.replace('release = "main"\n', "").split("[handover]")[0])
        self.one.queue({})
        self.assertEqual(self.one.round(), QUIET)
        self.assertEqual(list(self.one.started()), ["7"])

    def test_every_program_refuses_a_path_that_is_not_full(self):
        text = "\n" + self.one.settings.read_text()
        both = "paths.folder", "paths.goal"
        for program, *names in (
            ("dispatch.py", "state", "checkout", *both),
            ("brief.py", *both),
            ("handover.py", "checkout", *both, "paths.checks_lock", "paths.refusals"),
            ("busy-folder.py", "checkout"),
            ("receive-dot.py", "checkout", "paths.folder", "paths.dot_inbox", "paths.worktrees"),
            ("done.sh", "paths.folder"),
        ):
            for name in names:
                key = name.rpartition(".")[2]
                wrong = text.replace(f'\n{key} = "/', f'\n{key} = "', 1)
                self.one.settings.write_text(wrong)
                code, _, error = self.one.call(program, "--paths")
                self.assertEqual(code, 1, (program, name))
                self.assertRegex(error, rf": {name} must be a full path that begins with /\n$")

    def test_a_missing_key_is_refused_by_its_name(self):
        text = self.one.settings.read_text()
        self.one.settings.write_text(text.replace('word = "Job"\n', ""))
        code, out, error = self.one.call("dispatch.py")
        self.assertEqual((code, out), (1, ""))
        self.assertRegex(error, "^REFUSED: .* missing key: threads.word\n$")


if __name__ == "__main__":
    unittest.main()
