"""show, check, change and release, with made-up homes and stand-ins for all programs."""

import argparse
import datetime
import json
import os
import shutil
import subprocess
import sys
import unittest
from unittest import mock

import fuel
import fuel_guard
import policy
import shares
from fuel import Reading, Tank
from offers import Offer, Silent

import delegation
from delegation import START
from stand_in import ASTRA, CLAUDE, CLAUDE_2, CODEX, NEXT, OPUS, SONNET, World

FABLE, NEW = "claude-fable-5-2", "gpt-7-astra"
EFFORTS = ("low", "medium", "high")
DAY = datetime.date(2026, 12, 31)
NOW = datetime.datetime(2026, 12, 31, tzinfo=datetime.UTC).timestamp()


def later(days):
    return DAY + datetime.timedelta(days=days)


class Checked(World):
    """A machine whose programs offer exactly the models of the policy, until a test says else."""

    def setUp(self):
        super().setUp()
        self.offers = {
            "anthropic": dict.fromkeys((OPUS, SONNET, FABLE, NEXT), Offer(EFFORTS)),
            "openai": {ASTRA: Offer(EFFORTS), "gpt-6.2-sol": Offer(EFFORTS)},
        }
        home = mock.patch.dict(os.environ, {"HOME": str(self.home)})
        home.start()
        self.addCleanup(home.stop)

    def ask(self, vendor):
        found = self.offers[vendor]
        if isinstance(found, str):
            raise Silent(found)
        return found

    def check(self, now=DAY):
        table = policy.shipped(self.shipped)
        return list(delegation.check(table, self.machine, self.local.parent, now, self.ask))

    def change(self, *words, **more):
        """Decide as `delegation.py change` does."""
        given = dict(zip(("work", "model", "effort"), words, strict=False))
        nothing = {"model": None, "effort": None, "reason": "why", "first": False, "policy": False}
        asked = argparse.Namespace(**(nothing | given | more))
        with mock.patch.object(delegation, "today", return_value=DAY):
            return delegation.decide(asked, self.shipped, self.ask)

    def pairs(self, work):
        return [one.pair for one in self.machine().candidates(work)]

    def plan(self):
        """Return the plan of the gauge with enough left of each week."""
        machine = self.machine()
        read = {one.lead: Reading(Tank(90, NOW + 4e5)) for one in machine.subscriptions}
        return fuel.plan(machine, read, NOW)

    def starts(self, model, effort):
        """Return whether the guard lets a worker of Claude start with this model now."""
        command = (
            f"t3 thread start . - --title 'Build: x' --provider claudeWorker --model {model} "
            f"--option effort={effort} < a.md"
        )
        return fuel_guard.check(command, lambda _: self.plan(), self.machine()) == ([], [])

    def state(self):
        """Return who builds with what, and which of two models may start for coding."""
        plan = self.plan()
        may = [self.starts(model, "low") for model in (NEXT, OPUS)]
        return plan["build"], plan["model"], *may

    def program(self, text, *words):
        """Run a copy of the program with this policy."""
        copy = self.home / "d"
        ignored = shutil.ignore_patterns("test_*", "__pycache__")
        shutil.copytree(policy.HERE, copy, ignore=ignored, dirs_exist_ok=True)
        for name in ("factory_settings.py", "safe_write.py"):
            shutil.copy(policy.HERE.parent / name, self.home)
        (self.home / "machine").mkdir(exist_ok=True)
        shutil.copy(shares.__file__, self.home / "machine")
        (copy / "policy.toml").write_text(text)
        return subprocess.run(
            [sys.executable, "-B", copy / "delegation.py", *words],
            capture_output=True, text=True, check=False,
        )  # fmt: skip

    def show(self):
        read = {one.lead: Reading(Tank(90, NOW + 4e5)) for one in self.machine().subscriptions}
        return delegation.show(self.machine(), read, NOW)


class Check(Checked):
    def test_silent_when_all_is_well(self):
        for subscriptions in ((CLAUDE, CODEX), (CLAUDE,), (CODEX,), (CLAUDE, CLAUDE_2, CODEX)):
            self.write(*subscriptions)
            self.assertEqual(self.check(), [])

    def test_evidence_of_eight_days_starts_one_research_a_week(self):
        self.assertEqual(self.check(later(6)), [])
        (line,) = self.check(later(7))
        self.assertEqual(line, f"evidence: read on 2026-12-30, 8 days ago. {START}")
        for days in (7, 8, 13):
            (line,) = self.check(later(days))
            self.assertIn("A research was asked for on 2027-01-07", line)
        self.assertIn(START, self.check(later(14))[0])

    def test_a_new_model_starts_one_research_and_is_not_used(self):
        before = self.machine().policy.work
        self.offers["openai"][NEW] = Offer(EFFORTS)
        (line,) = self.check()
        self.assertTrue(line.startswith(f"new: Codex offers {NEW}"))
        self.assertTrue(line.endswith(START))
        (again,) = self.check(later(1))
        self.assertIn("A research was asked for on 2026-12-31", again)
        self.assertEqual(self.machine().policy.work, before)

    def test_the_program_prints_one_research_for_a_new_offer(self):
        model = {"resolvedModel": NEXT + "1", "supportedEffortLevels": ["low"]}
        models = [model, *({"resolvedModel": one} for one in (OPUS, SONNET, FABLE))]
        answer = {"type": "control_response", "response": {"response": {"models": models}}}
        claude = self.home / "bin/claude"
        claude.parent.mkdir()
        claude.write_text(f"#!/bin/sh\ncat > /dev/null\necho '{json.dumps(answer)}'\n")
        claude.chmod(0o755)
        self.write(CLAUDE)
        text = self.shipped.read_text().replace("2026-12-30", delegation.today().isoformat())
        with mock.patch.dict(os.environ, {"PATH": f"{claude.parent}:{os.environ['PATH']}"}):
            first, second = (self.program(text, "check") for _ in range(2))
        self.assertIn(f"new: Claude offers {NEXT}1.", first.stdout)
        self.assertEqual(first.stdout.count(START), 1, first.stderr)
        self.assertIn(f"new: Claude offers {NEXT}1.", second.stdout)
        self.assertNotIn(START, second.stdout)

    def test_a_second_new_model_starts_its_own_research(self):
        self.offers["openai"][NEW] = Offer(EFFORTS)
        self.check()
        self.offers["anthropic"]["claude-opus-6"] = Offer(EFFORTS)
        found = [line for line in self.check() if START in line]
        self.assertEqual(len(found), 1)
        self.assertIn("claude-opus-6", found[0])

    def test_a_known_model_against_which_the_policy_decided_is_no_news(self):
        del self.offers["openai"]["gpt-6.2-sol"]
        self.assertEqual(self.check(), [])

    def test_lost_pair_holds_job_without_a_start_or_substitution(self):
        with mock.patch.object(sys, "path", [str(policy.HERE.parent / "loop"), *sys.path]):
            from project import Project, load

            self.write(CODEX)
            original = self.local.read_bytes()
            for name, available in (("gone", {}), ("low", {ASTRA: Offer(("low",))})):
                with self.subTest(name):
                    self.offers["openai"] = {"gpt-6.2-sol": Offer(EFFORTS)} | available
                    lines = self.check()
                    project = Project(self.home / name)
                    project.queue({"num": "8"})
                    dispatch = load("dispatch.py", project.settings)
                    read = {"codex": Reading(Tank(90, NOW + 4e5))}
                    plan = fuel.report(self.machine(), read, NOW)
                    project.gauge(plan)
                    project.says("removed", 1)
                    with mock.patch.dict(os.environ, project.environment({})):
                        dispatch.one_round()
                        dispatch.one_round()
                    self.assertEqual(project.starts(), [])
                    self.assertEqual(project.started(), {})
                    self.assertIn("ask the user", project.goal.read_text())
                    self.assertTrue(any(ASTRA in line and "medium" in line for line in lines))
                    self.assertNotIn("coding", plan["models"]["codex"])
                    self.assertEqual(self.local.read_bytes(), original)
                    self.assertEqual(self.pairs("coding"), [(ASTRA, "medium")])
                    self.offers["openai"] = "offline"
                    self.check()
                    self.assertEqual(self.plan()["build"], "none")
                    self.offers["openai"] = {ASTRA: Offer(EFFORTS)}
                    self.check()
                    self.assertEqual(self.plan()["build"], "codex")

    def test_lost_review_pair_does_not_give_the_review_to_the_builder(self):
        self.offers["openai"][ASTRA] = Offer(("high",))
        self.check()
        plan = self.plan()
        self.assertEqual((plan["build"], plan["review"]), ("claudeAgent", "none"))
        self.assertFalse(plan["same_vendor"])
        self.assertIn("ask the user", plan["why"])

    def test_loss_of_one_effort_leaves_other_pairs_alone(self):
        self.offers["anthropic"][OPUS] = Offer(("high",))
        self.check()
        self.assertFalse(self.starts(OPUS, "low"))
        self.assertTrue(self.starts(OPUS, "high"))
        self.assertEqual(self.plan()["build"], "none")

    def test_a_gone_model_names_its_work(self):
        del self.offers["anthropic"][SONNET]
        (line,) = self.check()
        self.assertIn(f"gone: Claude does not list Sonnet 5.6 ({SONNET}) any more", line)
        self.assertIn("which has: small", line)
        self.assertIn(START, line)
        self.assertNotIn(START, self.check()[0])

    def test_a_replaced_model_names_the_other(self):
        self.offers["openai"][ASTRA] = Offer(EFFORTS, NEW)
        (line,) = self.check()
        self.assertIn(f"replaced: Codex puts {NEW} in place of Astra 6.3", line)

    def test_a_program_that_says_nothing_is_said_each_time(self):
        self.offers["openai"] = "codex ended with code 1"
        for _ in range(2):
            wanted = "unknown: nobody knows which models Codex offers: codex ended with code 1"
            self.assertEqual(self.check(), [wanted])

    def test_a_vendor_without_subscription_is_not_asked(self):
        self.write(CLAUDE)
        self.offers["openai"] = "not installed"
        self.assertEqual(self.check(), [])

    def test_no_local_file_is_said_and_the_evidence_is_still_judged(self):
        self.local.unlink()
        lines = self.check(later(30))
        self.assertEqual([line.split(":")[0] for line in lines], ["evidence", "setup"])

    def test_a_new_release_against_a_local_change_is_asked_once(self):
        self.change("coding", OPUS, "high")
        self.assertEqual(self.check(), [])
        self.release(coding=[(OPUS, "xhigh"), (ASTRA, "medium")])
        (line,) = self.check()
        self.assertIn(f"for coding this release has {OPUS} xhigh, then {ASTRA} medium", line)
        self.assertIn(f"You decided {OPUS} high, then {ASTRA} medium. Which holds?", line)
        self.assertEqual(self.check(), [])
        self.assertEqual(self.pairs("coding")[0], (OPUS, "high"))
        self.release(coding=[(SONNET, "high"), (ASTRA, "medium")])
        self.assertEqual(len(self.check()), 1)

    def test_a_release_that_agrees_with_the_change_asks_nothing(self):
        self.change("coding", OPUS, "high")
        self.release(coding=[(OPUS, "high"), (ASTRA, "medium")])
        self.assertEqual(self.check(), [])

    def test_a_release_that_uses_a_model_turned_down_is_asked_once(self):
        with self.assertRaisesRegex(policy.Refused, f"{SONNET} has small: change that first"):
            self.change("none", SONNET)
        self.release(small=[(OPUS, "low"), (ASTRA, "medium")])
        self.change("none", SONNET)
        self.assertEqual(self.check(), [])
        self.release()
        (line,) = self.check()
        self.assertIn(f"this release gives small to {SONNET} medium, which you turned", line)
        self.assertEqual(self.check(), [])

    def test_a_damaged_memory_is_said(self):
        self.local.parent.joinpath(delegation.ASKED).write_text("{")
        with self.assertRaisesRegex(policy.Refused, "is damaged, delete it"):
            self.check()

    def test_death_before_output_retries_the_research_once(self):
        self.write(CODEX)
        program = """
import datetime, os, signal, sys
from pathlib import Path
import delegation, offers, policy
shipped = Path(sys.argv[1])
read = policy.machine
policy.machine = lambda: read(shipped)
delegation.today = lambda: datetime.date(2026, 12, 31)
check = delegation.check
def ask(vendor):
    return dict.fromkeys(("gpt-6.3-astra", "gpt-7-astra"), offers.Offer(("medium", "high")))
delegation.check = lambda *args, **kw: check(*args, ask=ask, **kw)
if sys.argv[2] == "kill":
    delegation.print = lambda *a, **kw: os.kill(os.getpid(), signal.SIGKILL)
sys.argv[1:] = ["check"]
delegation.main()
"""

        def run(mode):
            return subprocess.run(
                [sys.executable, "-B", "-c", program, self.shipped, mode],
                cwd=policy.HERE,
                capture_output=True,
                text=True,
                check=False,
            )

        dead = run("kill")
        self.assertEqual((dead.returncode, dead.stdout), (-9, ""), dead.stderr)
        retry = run("retry")
        self.assertEqual(retry.returncode, 0, retry.stderr)
        self.assertIn(NEW, retry.stdout)
        self.assertEqual(retry.stdout.count(START), 1, retry.stdout)
        self.assertNotIn(START, run("again").stdout)

    def test_two_orchestrators_start_one_research(self):
        program = """
import datetime, pathlib, sys
import delegation, offers, policy
shipped, local = map(pathlib.Path, sys.argv[1:])
def ask(vendor):
    raise offers.Silent("no answer")
def read():
    return policy.machine(shipped, local)
day = datetime.date(2027, 2, 1)
print(*delegation.check(policy.shipped(shipped), read, local.parent, day, ask), sep="\\n")
"""
        words = [sys.executable, "-B", "-c", program, self.shipped, self.local]
        with delegation.asked(self.local.parent) as known:
            other = subprocess.Popen(words, cwd=policy.HERE, stdout=subprocess.PIPE, text=True)
            with self.assertRaises(subprocess.TimeoutExpired, msg="it did not wait for its turn"):
                other.communicate(timeout=1)
            known["evidence"] = "2027-02-01"
        said = other.communicate(timeout=20)[0]
        self.assertIn("evidence: read on", said)
        self.assertNotIn(START, said)


class Change(Checked):
    def test_a_change_is_written_with_its_reason_and_date(self):
        with self.local.open("a") as file:
            file.write('announced = "2027-01-02T00:00:00Z"\n')
        before = self.machine().subscriptions
        table = self.change("coding", OPUS, "high", reason='say "yes" \\ ü')
        self.assertRegex(table, r"coding +Opus 5\.6 high +Astra 6\.3 medium +you")
        (one,) = self.machine().changes
        self.assertEqual(one["reason"], 'say "yes" \\ ü')
        self.assertEqual((one["date"], one["vendor"]), ("2026-12-31", "anthropic"))
        self.assertEqual(self.machine().subscriptions, before)

    def test_a_new_model_is_used_after_the_change(self):
        self.offers["openai"][NEW] = Offer(EFFORTS)
        self.assertEqual(len(self.check()), 1)
        self.change("review", NEW, "medium")
        self.assertEqual(self.pairs("review"), [(NEW, "medium"), (OPUS, "high")])
        self.assertEqual(self.check(), [])

    def test_a_new_model_that_is_turned_down_is_not_asked_about_again(self):
        self.offers["openai"][NEW] = Offer(EFFORTS)
        self.change("none", NEW)
        self.assertEqual(self.check(), [])
        self.assertNotIn(NEW, [model for work in policy.WORKS for model, _ in self.pairs(work)])

    def test_first_moves_the_work_to_the_other_vendor(self):
        self.change("coding", ASTRA, "high", first=True)
        self.assertEqual(self.pairs("coding"), [(ASTRA, "high"), (OPUS, "low")])
        self.change("coding", OPUS, "high")
        self.assertEqual(self.pairs("coding"), [(ASTRA, "high"), (OPUS, "high")])

    def test_a_second_change_replaces_the_first(self):
        self.change("coding", OPUS, "medium")
        self.change("coding", OPUS, "high")
        self.assertEqual(len(self.machine().changes), 1)
        self.change("none", NEW, reason="a")
        self.change("none", NEW, reason="b")
        self.assertEqual([one["reason"] for one in self.machine().changes], ["why", "b"])

    def test_policy_drops_only_this_work(self):
        self.change("coding", OPUS, "high")
        self.change("small", SONNET, "high")
        self.change("coding", policy=True)
        self.assertEqual([one["work"] for one in self.machine().changes], ["small"])
        self.assertEqual(self.pairs("coding")[0], (OPUS, "low"))

    def test_what_is_not_offered_is_refused_and_nothing_is_written(self):
        before = self.local.read_text()
        self.offers["anthropic"] = "claude gives no answer"
        for words, said in (
            (("coding", "gpt-9", "high"), "no program here offers gpt-9; Claude cannot be asked"),
            (("coding", ASTRA, "ultra"), "has no effort 'ultra', but: low, medium, high"),
            (("coding", ASTRA), "needs an effort"),
            (("coding",), "needs a model and --reason"),
        ):
            with self.assertRaises(policy.Refused) as caught:
                self.change(*words)
            self.assertIn(said, str(caught.exception))
        with self.assertRaisesRegex(policy.Refused, "--reason"):
            self.change("coding", ASTRA, "high", reason="")
        self.assertEqual(self.local.read_text(), before)

    def test_the_question_that_the_change_answers_is_not_put_again(self):
        self.change("coding", ASTRA, "high", first=True)
        self.assertEqual(self.check(), [])


class No(Checked):
    """A no of the user stands before every release, until they say yes to the same model."""

    CODING = ((NEXT, "low"), (ASTRA, "medium"))

    def test_nothing_changes_before_check_after_check_and_until_a_yes(self):
        self.change("none", NEXT)
        former = self.pairs("coding")
        self.release(coding=self.CODING)
        self.assertEqual(self.state(), ("claudeAgent", OPUS, False, True))
        (line,) = self.check()
        for words in (
            f"this release gives coding to {NEXT} low, which you turned down on 2026-12-31",
            f"Your no does, until you say: change coding {NEXT} low",
            f"Until then coding stays as before the update: {OPUS} low, then {ASTRA} medium",
        ):
            self.assertIn(words, line)
        for days in (1, 2, 3):
            self.assertEqual(self.check(later(days)), [])
            self.assertEqual(self.state(), ("claudeAgent", OPUS, False, True))
            self.assertEqual(self.pairs("coding"), former)
        said = self.show()
        self.assertIn(line, said)
        self.assertRegex(said, r"coding +Opus 5\.6 low +Astra 6\.3 medium +before the update")
        self.change("coding", NEXT, "low")
        self.assertEqual(self.state(), ("claudeAgent", NEXT, True, False))
        self.assertEqual(self.check(), [])

    def test_the_former_order_stays_and_the_other_vendor_gets_its_new_effort(self):
        self.change("none", NEXT)
        self.release(coding=[(ASTRA, "high"), (NEXT, "low")], review=[(NEXT, "high")])
        self.assertEqual(self.pairs("coding"), [(OPUS, "low"), (ASTRA, "high")])
        self.assertEqual(self.pairs("review"), [(OPUS, "high")])

    def test_a_former_model_with_a_no_does_not_come_back(self):
        self.change("none", NEXT)
        self.write(CLAUDE, CODEX, changes=[("none", NEXT, ""), ("none", SONNET, "")])
        self.release(small=[(NEXT, "low"), (ASTRA, "medium")])
        self.assertEqual(self.pairs("small"), [(ASTRA, "medium")])

    def test_a_vendor_that_had_no_part_in_the_work_gets_none(self):
        self.change("none", NEXT)
        self.release(small=[(ASTRA, "medium")])
        self.check()
        self.release(small=[(NEXT, "low"), (ASTRA, "medium")])
        (line,) = self.check()
        self.assertEqual(self.pairs("small"), [(ASTRA, "medium")])
        self.assertIn(f"Until then small goes to {ASTRA} medium", line)

    def test_without_a_memory_the_other_vendor_works_and_the_gap_is_said_each_time(self):
        self.write(CLAUDE, CODEX, changes=[("none", NEXT, "")])
        self.release(coding=self.CODING)
        for _ in range(2):
            self.assertEqual(self.pairs("coding"), [(ASTRA, "medium")])
            self.assertIn(
                "nobody knows which model of this vendor had coding before the update. "
                f"Until then coding goes to {ASTRA} medium",
                self.show(),
            )
            self.check()

    def test_another_model_can_be_the_answer(self):
        self.change("none", NEXT)
        self.release(coding=self.CODING)
        self.change("coding", OPUS, "low")
        self.assertEqual(self.state(), ("claudeAgent", OPUS, False, True))
        self.assertEqual(self.check(), [])
        self.assertIn(f"not {NEXT}", self.show())

    def test_a_release_that_agrees_but_for_the_no_puts_one_question(self):
        self.change("none", NEXT)
        self.change("coding", ASTRA, "high")
        self.release(coding=[(NEXT, "low"), (ASTRA, "high")])
        (line,) = self.check()
        self.assertIn(f"gives coding to {NEXT} low, which you turned down", line)

    def test_a_yes_takes_away_exactly_this_no(self):
        self.change("none", NEXT)
        self.change("none", NEW)
        self.change("hard", NEXT, "high")
        said = self.show()
        self.assertIn(f"hard: {NEXT} high", said)
        self.assertNotIn(f"not {NEXT}", said)
        self.assertIn(f"not {NEW}", said)
        with self.assertRaisesRegex(policy.Refused, f"{NEXT} has hard: change that first"):
            self.change("none", NEXT)

    def test_a_no_is_taken_back_alone_and_by_its_name(self):
        self.change("none", NEXT)
        self.change("none", NEW)
        self.change("none", NEXT, policy=True)
        self.assertEqual([one["model"] for one in self.machine().changes], [NEW])
        with self.assertRaisesRegex(policy.Refused, "needs a model"):
            self.change("none", policy=True)

    def test_a_file_with_a_yes_and_a_no_is_refused(self):
        self.write(CLAUDE, changes=[("coding", NEXT, "low"), ("none", NEXT, "")])
        self.refused(f"{NEXT} has a yes and a no")

    def test_a_no_after_a_yes_asks_again(self):
        self.change("none", NEXT)
        self.release(coding=self.CODING)
        self.assertEqual(len(self.check()), 1)
        self.change("coding", NEXT, "low")
        self.release()
        self.change("coding", policy=True)
        with mock.patch.dict(globals(), {"DAY": later(5)}):
            self.change("none", NEXT)
        self.release(coding=self.CODING)
        self.assertEqual(len(self.check()), 1)

    def test_when_nobody_is_left_the_work_stays_as_before_the_update(self):
        self.write(CLAUDE)
        self.release(coding=[(OPUS, "low")], security=[(OPUS, "high")])
        self.change("none", NEXT)
        for _ in range(2):
            self.release(coding=self.CODING, security=[(NEXT, "high")])
            self.assertEqual(self.state(), ("claudeAgent", OPUS, False, True))
            self.assertEqual(self.pairs("security"), [(OPUS, "high")])
            self.check()
        said = self.show()
        self.assertIn(f"Until then coding stays as before the update: {OPUS} low", said)
        self.assertRegex(said, r"coding +Opus 5\.6 low +- +before the update")

    def test_what_worked_is_what_check_saw_last(self):
        self.write(CLAUDE)
        self.change("none", NEXT)
        self.release(coding=[(OPUS, "high"), (ASTRA, "medium")])
        self.check()
        self.release(coding=self.CODING)
        self.assertEqual(self.pairs("coding"), [(OPUS, "high")])

    def test_when_nobody_knows_what_worked_nobody_has_the_work(self):
        self.write(CLAUDE, changes=[("none", NEXT, "")])
        self.release(coding=self.CODING)
        plan = self.plan()
        self.assertEqual((plan["build"], plan["why"]), ("none", "nobody has coding: ask the user"))
        self.assertFalse(self.starts(NEXT, "low"))
        (line,) = self.check()
        self.assertIn("nobody knows which model of this vendor had coding before", line)
        self.assertIn("Until then coding goes to nobody", line)
        self.assertEqual(self.pairs("coding"), [])

    def test_a_damaged_memory_of_what_worked_is_said(self):
        self.write(CLAUDE, changes=[("none", NEXT, "")])
        self.release(coding=self.CODING)
        for text in ("{", "[]", '{"coding": [["x"]]}', '{"coding": 1}'):
            self.local.with_name(policy.WORKED).write_text(text)
            self.refused(policy.WORKED, "is damaged, delete it")


class Answers(Checked):
    """An answer closes only the question that it answers."""

    def test_a_change_of_other_work_leaves_the_question_about_a_no(self):
        self.change("none", NEXT)
        self.release(coding=[(NEXT, "low"), (ASTRA, "medium")], hard=[(NEXT, "high")])
        self.change("review", ASTRA, "high")
        coding, hard = self.check()
        self.assertIn(f"gives coding to {NEXT}", coding)
        self.assertIn(f"gives hard to {NEXT}", hard)

    def test_a_change_of_one_work_leaves_the_question_about_the_next(self):
        self.change("coding", OPUS, "high")
        self.change("small", SONNET, "high")
        self.release(coding=[(NEXT, "low"), (ASTRA, "medium")], small=[(NEXT, "low")])
        self.change("coding", OPUS, "medium")
        (line,) = self.check()
        self.assertIn("differs: for small this release has", line)
        self.assertEqual(self.check(), [])

    def test_a_repeated_no_answers_for_this_model_only(self):
        self.change("none", NEXT)
        self.release(small=[(OPUS, "low"), (ASTRA, "medium")])
        self.change("none", SONNET)
        self.release(coding=[(NEXT, "low"), (ASTRA, "medium")])
        self.change("none", NEXT)
        (line,) = self.check()
        self.assertIn(f"gives small to {SONNET}", line)


class Show(Checked):
    def show(self, *tanks):
        table = self.machine()
        leads = [one.lead for one in table.subscriptions]
        read = {
            lead: Reading(Tank(one, NOW + 4e5) if one else None, why="" if one else "no file")
            for lead, one in zip(leads, tanks, strict=True)
        }
        return delegation.show(table, read, NOW)

    def test_two_subscriptions(self):
        said = self.show(70, 60)
        for words in (
            "Evidence read on 2026-12-30, yesterday\n",
            "claudeAgent: Claude, plan: not named",
            "claudeAgent: 70% left, 111 h to the reset",
            "build: claudeAgent at low, review: codex (balanced), benchmarks: current",
        ):
            self.assertIn(words, said)
        self.assertRegex(said, r"security +Opus 5\.6 high +- +the policy")

    def test_one_vendor_is_said(self):
        self.write(CLAUDE, CLAUDE_2)
        said = self.show(70, 60)
        self.assertIn("One vendor only: a fresh thread of the SAME VENDOR reviews", said)
        self.assertIn("claude2: Claude, plan: a second plan", said)
        self.assertNotIn("SAME VENDOR", self.two_vendors())

    def two_vendors(self):
        self.write(CLAUDE, CODEX)
        return self.show(70, 60)

    def test_none_that_can_be_read_is_said(self):
        said = self.show(None, None)
        self.assertIn("claudeAgent: cannot be read: no file", said)
        self.assertIn("no plan without the use of each vendor", said)
        self.assertNotIn("build:", said)

    def test_a_kind_of_work_that_nobody_can_do(self):
        self.write(CODEX)
        self.assertRegex(self.show(70), r"security +nobody +- +the policy")

    def test_local_changes_and_old_evidence(self):
        self.change("coding", OPUS, "high", reason="fewer repairs")
        self.change("none", NEW)
        self.shipped.write_text(self.shipped.read_text().replace("2026-12-30", "2026-12-01"))
        said = self.show(70, 60)
        self.assertIn("30 days ago, OLD", said)
        self.assertIn(f"You decided on 2026-12-31: coding: {OPUS} high. fewer repairs", said)
        self.assertIn(f"You decided on 2026-12-31: not {NEW}. why", said)
        self.assertIn("differs: for coding this release has", said)

    def test_each_kind_of_work_with_its_title_and_mark(self):
        said = self.show(70, 60)
        for words in (
            'risky review: The risky review. Queue: "risky": true',
            'hard: The hard. Queue: "hard": true',
            'hard proof: The hard proof. Queue: "proof": true',
            'small: The small. Queue: "small": true',
            "research: The research\n",
            "only on an order of the user",
            "run only after a yes of the user",
        ):
            self.assertIn(words, said)
        self.assertNotIn(delegation.NO_PLAN, said)
        self.assertNotIn("A mode changes", said)

    def test_what_happens_without_the_model_of_a_kind_of_work(self):
        nobody = 'name = "security"\nnobody = "Wait and ask"'
        self.shipped.write_text(self.shipped.read_text().replace('name = "security"', nobody))
        self.assertIn("security: The security. Without its model: Wait and ask", self.show(70, 60))

    def test_what_a_dialled_down_subscription_may_take(self):
        said = self.show(70, 10.5)
        self.assertIn("codex is dialled down: it takes only reviews\n", said)
        self.assertIn("and it invents no work.", said)
        said = self.show(10.5, 70)
        self.assertIn("claudeAgent is dialled down: it takes only hard, security and review", said)

    def test_a_reserve_keeps_the_review_at_the_same_vendor(self):
        said = self.show(70, 5)
        self.assertIn("review: claudeAgent, a fresh thread of the SAME VENDOR", said)
        self.assertIn("codex is at its reserve: no new thread on it", said)
        self.assertNotIn(delegation.NO_PLAN, said)

    def test_one_unreadable_of_two_of_a_vendor_is_skipped(self):
        self.write(CLAUDE, CLAUDE_2, CODEX)
        said = self.show(None, 70, 60)
        self.assertIn("claudeAgent cannot be read: no new thread on it", said)
        self.assertNotIn(delegation.NO_PLAN, said)

    def test_without_a_plan_it_says_that_nothing_starts(self):
        self.write(CLAUDE, CLAUDE_2, CODEX)
        for tanks in ((None, None, 60), (5, 5, 5)):
            self.assertIn(delegation.NO_PLAN, self.show(*tanks).splitlines())

    def test_the_program_ends_with_code_1_without_a_plan(self):
        done = self.program(self.shipped.read_text(), "show")
        self.assertEqual(done.returncode, 1, done.stderr)
        self.assertIn(delegation.NO_PLAN, done.stdout)


class Release(Checked):
    def release_on(self, tag, days, priced=0):
        table = policy.shipped(self.shipped)
        now = table.read + datetime.timedelta(days=days)
        return delegation.release(tag, table, now, now - datetime.timedelta(days=priced))

    def test_seven_days_pass_and_eight_fail(self):
        for days in (0, 7):
            self.assertIn("v1.2.3: the evidence", self.release_on("v1.2.3", days))
        with self.assertRaisesRegex(policy.Refused, "v1.2.3 would carry .* 8 days ago"):
            self.release_on("v1.2.3", 8)

    def test_prices_of_seven_days_pass_and_of_eight_fail(self):
        self.assertIn("v1.2.3: the evidence", self.release_on("v1.2.3", 0, priced=7))
        with self.assertRaisesRegex(policy.Refused, "v1.2.3 would carry prices .* 8 days ago"):
            self.release_on("v1.2.3", 0, priced=8)

    def test_another_tag_is_no_release(self):
        for tag in ("v1.2", "v1.2.3-rc1", "1.2.3", "v01.2.3", "main", "v1.2.3\n"):
            self.assertIn("is no release", self.release_on(tag, 90))

    def test_the_program_ends_red_and_names_the_tag(self):
        for days, code in ((8, 1), (0, 0)):
            read = delegation.today() - datetime.timedelta(days=days)
            text = self.shipped.read_text().replace("2026-12-30", read.isoformat())
            done = self.program(text, "release", "v3.4.5")
            self.assertEqual(done.returncode, code, done.stderr)
            self.assertIn("v3.4.5", done.stderr if code else done.stdout)


if __name__ == "__main__":
    unittest.main()
