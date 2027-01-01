"""The command of the lead: what may start, and which thread may still get a message."""

import datetime
import json
import os
import shlex
import subprocess
import sys
import time
import unittest

import thread

from stand_in import ASTRA, CLAUDE, CLAUDE_2, CODEX, OPUS, SONNET, World, machine

BOTH = machine()
ORDER = "the user: use another"


def check(command, now, table):
    """Judge the words of a start with one plan."""
    return thread.refusal(shlex.split(command)[1:], now, table)


def plan(build, claude="normal", codex="normal", **more):
    return {"build": build, "states": {"claudeAgent": claude, "codex": codex} | more}


def claude(effort, title="Build: x"):
    return (
        f'start . - --title "{title}" --provider claudeWorker --model {OPUS} '
        f"--option effort={effort} --json"
    )


def codex(title, effort="medium", model=ASTRA):
    return (
        f'start . - --title "{title}" --provider codexWorker --model {model} '
        f"--option reasoningEffort={effort}"
    )


BALANCED = plan("claudeAgent")
CODEX_BURNS = plan("codex", codex="burn")
CLAUDE_BURNS = plan("claudeAgent", claude="burn")
CLAUDE_LOW = plan("codex", claude="save")


class Judge(unittest.TestCase):
    table = BOTH

    def passes(self, command, now):
        self.assertEqual(check(command, now, self.table), "")

    def refuses(self, command, now, words):
        self.assertIn(words, check(command, now, self.table))


class Starts(Judge):
    """Starts with two fixed subscriptions."""

    def test_balanced(self):
        for command in (claude("low"), claude("high"), codex("Part 9: Review - x")):
            self.passes(command, BALANCED)

    def test_medium_opus(self):
        self.refuses(claude("medium"), BALANCED, "effort=low")

    def test_codex_building_when_balanced(self):
        self.refuses(codex("Build: x"), BALANCED, "only reviews")

    def test_codex_burn(self):
        self.passes(codex("Build: x", "high"), CODEX_BURNS)
        self.refuses(codex("Build: x"), CODEX_BURNS, "burns down")
        self.refuses(claude("low"), CODEX_BURNS, "Codex builds now")
        self.passes(claude("high", "Review: x"), CODEX_BURNS)

    def test_codex_builds_while_claude_is_low(self):
        for effort in ("medium", "high"):
            self.passes(codex("Build: x", effort), CLAUDE_LOW)
        for effort in ("low", "xhigh"):
            self.refuses(codex("Build: x", effort), CLAUDE_LOW, "Codex builds at")

    def test_sol_and_luna(self):
        for model in ("gpt-6.2-sol", "gpt-6-luna"):
            self.refuses(codex("Build: x", "medium", model), CLAUDE_LOW, "model")

    def test_sonnet_takes_only_small_work(self):
        def sonnet(effort, title):
            return claude(effort, title).replace(OPUS, SONNET)

        self.passes(sonnet("medium", "Small: x"), BALANCED)
        for command in (
            sonnet("high", "Small: x"),
            sonnet("medium", "Build: x"),
            sonnet("medium", "Small review: x"),
            sonnet("medium", "Small security: x"),
        ):
            self.refuses(command, BALANCED, "Sonnet takes only")
        self.refuses(sonnet("medium", "Small: x"), CODEX_BURNS, "Codex builds now")

    def test_risky_review(self):
        self.passes(codex("Part 9: Risky review - x", "high"), BALANCED)
        self.refuses(codex("Risky review: x"), BALANCED, "Effort=high")

    def test_proof_fallback_and_whole_work_labels(self):
        now = plan("claudeAgent", codex="reserve")
        self.refuses(claude("low", "Hard proof: theorem"), now, "effort=high")
        self.passes(claude("high", "Hard proof: theorem"), now)

    def test_preview_is_not_a_review(self):
        self.passes(claude("low", "Preview installer"), plan("claudeAgent", codex="reserve"))

    def test_hard_proof_goes_to_codex(self):
        self.passes(codex("Hard proof: x", "high"), BALANCED)
        self.passes(claude("high", "Hard proof: x"), BALANCED)
        self.refuses(codex("Hard proof: x"), BALANCED, "Effort=high")
        saving = plan("claudeAgent", codex="save")
        self.refuses(codex("Hard proof: x", "high"), saving, "only reviews")

    def test_security_stays_on_claude(self):
        self.refuses(codex("Security: x"), CODEX_BURNS, "stay on Claude")

    def test_claude_burn(self):
        self.refuses(claude("low"), CLAUDE_BURNS, "burns down")

    def test_low_review(self):
        self.refuses(claude("low", "Review: x"), BALANCED, "effort=high")

    def test_high_astra(self):
        self.refuses(codex("Review: x", "high"), BALANCED, "medium")

    def test_reserve(self):
        self.refuses(codex("Review: x"), plan("claudeAgent", codex="reserve"), "reserve")
        self.refuses(claude("high"), plan("codex", claude="reserve"), "reserve")

    def test_other_model(self):
        self.refuses(claude("low").replace(OPUS, "claude-opus-4-8"), BALANCED, "model")

    def test_a_worker_starts_slim(self):
        command = claude("low").replace("claudeWorker", "claudeAgent")
        self.refuses(command, BALANCED, "claudeWorker")

    def test_a_reviewer_starts_slim(self):
        command = codex("Review: x").replace("codexWorker", "codex")
        self.refuses(command, BALANCED, "codexWorker")

    def test_no_provider(self):
        self.refuses("start . -", BALANCED, "provider")

    def test_a_start_names_its_effort(self):
        for command, option, other in (
            (claude("low"), "effort", "reasoningEffort"),
            (codex("Review: x"), "reasoningEffort", "effort"),
        ):
            named = next(word for word in command.split() if word.startswith(f"{option}="))
            for bad in (
                "speed=fast",
                f"{option}=",
                f'"{option}=   "',
                named.replace(option, other),
            ):
                wrong = command.replace(named, bad)
                self.refuses(wrong, BALANCED, f"name the effort: --option {option}=LEVEL")
            self.passes(command.replace(named, f"{named} --option speed=fast"), BALANCED)

    def test_an_option_may_join_its_value(self):
        self.passes(codex("Review: x").replace("--title ", "--title="), BALANCED)


class Messages(unittest.TestCase):
    def wake(self, name="mcp:1", status="completed", idle=51):
        known = {"title": "Part 1: x", "status": status, "updatedAt": "1970-01-01T00:00:00Z"}
        return thread.cold(name, idle * 60, {"mcp:1": known}.get)

    def test_cold_thread(self):
        for status in ("completed", "failed", "interrupted"):
            self.assertIn("fresh thread", self.wake(status=status))
        for status, idle in (("completed", 50), ("running", 500), ("waiting", 500)):
            self.assertEqual(self.wake(status=status, idle=idle), "")

    def test_an_unknown_thread(self):
        for name in ("", "mcp:2"):
            self.assertIn("thread id itself", self.wake(name))


class OtherTables(Judge):
    def test_one_vendor_reviews_with_a_fresh_thread(self):
        self.table = machine(CLAUDE)
        now = {"build": "claudeAgent", "states": {"claudeAgent": "normal"}}
        self.passes(claude("high", "Review: x"), now)
        self.passes(claude("low"), now)
        self.refuses(codex("Review: x"), now, "name a provider")

    def test_openai_alone_has_no_model_for_security(self):
        self.table = machine(CODEX)
        now = {"build": "codex", "states": {"codex": "normal"}}
        self.passes(codex("Build: x"), now)
        self.refuses(codex("Security: x"), now, "have no model here")

    def test_each_of_three_is_judged_by_its_own_state(self):
        self.table = machine(CLAUDE, CLAUDE_2, CODEX)
        now = plan("claude2", claude="save", claude2="normal")
        second = claude("low").replace("claudeWorker", "claude2Worker")
        self.passes(second, now)
        self.refuses(claude("low"), now, "Claude (claude2) builds now; Claude (claudeAgent) takes")

    def test_a_subscription_that_cannot_be_read_takes_no_start(self):
        self.table = machine(CLAUDE, CLAUDE_2)
        now = {"build": "claude2", "states": {"claudeAgent": "unknown", "claude2": "normal"}}
        for command in (claude("low"), claude("high", "Review: x")):
            self.refuses(command, now, "cannot be read, so it takes no new thread")

    def test_a_new_model_is_refused_until_the_user_decides(self):
        new = "gpt-7-astra"
        self.refuses(codex("Review: x", "medium", new), BALANCED, "name a provider with its model")
        self.table = machine(CLAUDE, CODEX, changes=[("review", new, "medium", "openai")])
        self.passes(codex("Review: x", "medium", new), BALANCED)
        self.refuses(codex("Review: x"), BALANCED, new)

    def test_a_changed_table_changes_the_judgement(self):
        self.table = machine(coding=[(OPUS, "xhigh"), (ASTRA, "medium")])
        self.passes(claude("xhigh"), BALANCED)
        self.refuses(claude("low"), BALANCED, "effort=xhigh")

    def test_a_small_model_that_also_codes_is_free(self):
        self.table = machine(coding=[(SONNET, "medium"), (ASTRA, "medium")])
        self.passes(claude("medium").replace(OPUS, SONNET), BALANCED)

    def test_a_small_model_that_the_table_lets_review(self):
        self.table = machine(review=[(ASTRA, "medium"), (SONNET, "medium")])
        self.passes(claude("medium", "Review: x").replace(OPUS, SONNET), BALANCED)

    def test_hard_work_led_by_the_other_vendor(self):
        self.table = machine(hard=[(ASTRA, "high"), (OPUS, "high")])
        self.passes(codex("Build: x", "high"), BALANCED)
        self.refuses(codex("Build: x"), BALANCED, "reasoningEffort=high")


class Program(World):
    """The program itself, with a made-up home and a stand-in for t3 that tells its words."""

    def setUp(self):
        super().setUp()
        self.logs, self.ran = self.local.parent, self.home / "ran"
        self.t3()

    def t3(self, answer=""):
        """Let t3 answer a question, and note the words and the input of a start and a message."""
        self.stand_in(
            "t3",
            f"""case "$2" in
start|send) printf '%s|' "$@" > '{self.ran}'; cat >> '{self.ran}'; exit 7 ;;
*) {answer or "exit 1"} ;;
esac""",
        )

    def weeks(self, left):
        now = time.time()
        (self.home / ".claude").mkdir()
        (self.home / ".claude/week-left.txt").write_text(str(left))
        (self.home / ".claude/week-reset.txt").write_text(str(now + 3e5))
        limits = {"primary": {"used_percent": 100 - left, "resets_at": now + 3e5}}
        event = {"timestamp": "2026-12-30T06:00:00Z", "payload": {"rate_limits": limits}}
        (self.home / ".codex/sessions").mkdir(parents=True)
        (self.home / ".codex/sessions/a.jsonl").write_text(json.dumps(event) + "\n")

    def ask(self, command, *order):
        self.ran.unlink(missing_ok=True)
        verb, *words = shlex.split(command)
        return subprocess.run(
            [sys.executable, "-B", thread.__file__, verb, *order, *words],
            input="the text", cwd=self.home,
            env=os.environ | {"HOME": str(self.home), "PATH": f"{self.bin}:/usr/bin:/bin"},
            capture_output=True, text=True, check=False,
        )  # fmt: skip

    def passes(self, command, *order):
        """The command runs t3 with the same words, without the order, and hands its end on."""
        done = self.ask(command, *order)
        self.assertEqual((done.returncode, done.stderr), (7, ""))
        told = "".join(f"{word}|" for word in ("thread", *shlex.split(command)))
        self.assertEqual(self.ran.read_text(), f"{told}the text")

    def refuses(self, command, *order):
        """The command does not run t3. Return what it says."""
        done = self.ask(command, *order)
        self.assertEqual(done.returncode, 2, done.stderr)
        self.assertFalse(self.ran.exists())
        return done.stderr

    def said(self, name):
        file = self.logs / name
        return file.read_text() if file.exists() else ""

    def test_invalid_usage_blocks_even_a_start_on_the_other_vendor(self):
        self.weeks(70)
        log = self.home / ".codex/sessions/a.jsonl"
        original = log.read_text()
        for key, bad in (
            ("resets_at", None),
            ("resets_at", "2027-01-01T00:00:00Z"),
            ("resets_at", 1e20),
            ("used_percent", float("inf")),
            ("used_percent", -1),
            ("used_percent", True),
        ):
            with self.subTest(key=key, bad=bad):
                event = json.loads(original)
                event["payload"]["rate_limits"]["primary"][key] = bad
                log.write_text(json.dumps(event))
                self.assertIn("codex cannot be read", self.refuses(claude("low")))
        log.write_text(original)
        for name in ("week-left.txt", "week-reset.txt"):
            file = self.home / ".claude" / name
            old = file.read_text()
            file.write_text("nan")
            self.assertIn("claudeAgent cannot be read", self.refuses(claude("low")))
            file.write_text(old)

    def test_a_start_with_and_against_the_plan(self):
        self.weeks(70)
        self.passes(claude("low"))
        self.assertEqual(self.said("refusals.log"), "")
        said = self.refuses(claude("medium"))
        for text in ("effort=low", "delegation/README.md", "--order"):
            self.assertIn(text, said)
        row = r"^\S+ \S+ UTC\trefused\tthread\.py\tthread start\t/.+\n$"
        self.assertRegex(self.said("refusals.log"), row)

    def test_an_order_passes_a_wrong_model_and_effort(self):
        self.weeks(70)
        for wrong in (claude("xhigh"), claude("low").replace(OPUS, "claude-opus-4-8")):
            self.refuses(wrong)
            self.passes(wrong, "--order", ORDER)
            self.passes(wrong, f"--order={ORDER}")
        self.assertRegex(self.said("fuel-overrides.log"), rf"^(\S+ \S+ UTC {ORDER}\n){{4}}$")

    def test_an_order_never_passes_a_missing_effort(self):
        self.weeks(70)
        unnamed = claude("low").replace("--option effort=low", "")
        for local in (True, False):
            if not local:
                self.local.unlink()
            said = self.refuses(unnamed, "--order", ORDER)
            self.assertIn("name the effort", said)
            self.assertNotIn("--order", said)
        self.assertIn("name the effort", self.refuses("start", "--order", ORDER))

    def test_an_order_needs_words(self):
        for command, *order in (
            (claude("low"), "--order", ""),
            (claude("low"), "--order="),
            ("start --title x", "--order"),
            ("send a - --order",),
        ):
            done = self.ask(command, *order)
            self.assertIn("needs the words of the user", done.stderr)
            self.assertEqual(done.returncode, 1)
            self.assertFalse(self.ran.exists())

    def test_no_plan_refuses_and_an_order_passes(self):
        said = self.refuses(claude("low"))
        self.assertIn("gives no plan", said)
        self.assertIn("claudeAgent cannot be read", said)
        self.passes(claude("low"), "--order", ORDER)

    def test_no_local_file_refuses_and_says_which(self):
        self.weeks(70)
        self.local.unlink()
        self.assertIn("delegation.toml does not exist", self.refuses(claude("low")))

    def test_a_cold_thread_is_refused_and_an_order_wakes_it(self):
        known = {"title": "x", "status": "completed", "updatedAt": "2026-01-01T00:00:00Z"}
        self.t3(f"echo '{json.dumps({'thread': known})}'")
        for command in ("send a -", "send --fresh --json a -"):
            self.assertIn("its cache is gone", self.refuses(command))
        self.assertIn("cold thread", self.said("refusals.log"))
        self.passes("send a -", "--order", ORDER)
        self.t3(f"echo '{json.dumps({'thread': known | {'status': 'running'}})}'")
        self.passes("send a - --json")

    def test_a_t3_with_another_answer_refuses_a_message(self):
        self.t3("echo no json")
        self.assertIn("T3 gives no answer", self.refuses("send a -"))

    def test_help_asks_nothing(self):
        self.local.unlink()
        for command in ("start --help", "send -h", claude("medium").replace("--json", "--help")):
            self.passes(command)
        self.weeks(70)
        self.refuses(claude("medium", "--help"))

    def test_another_word_shows_the_usage(self):
        for command in ("show a", "--order"):
            done = self.ask(command)
            self.assertEqual(done.returncode, 1)
            self.assertIn("usage: thread.py start", done.stderr)

    def test_without_t3_it_says_so(self):
        self.weeks(70)
        (self.bin / "t3").unlink()
        self.assertIn("t3 cannot run", self.ask(claude("low")).stderr)

    def test_a_damaged_reading_is_never_replaced_by_that_of_t3(self):
        self.weeks(70)
        self.t3(f"echo asked >> '{self.home}/asked'")
        with (self.home / ".codex/sessions/a.jsonl").open("a") as log:
            log.write('{"used_percent"\n')
        said = self.refuses(codex("Review: x"))
        self.assertIn("codex cannot be read: a session log of Codex cannot be read", said)
        self.assertFalse((self.home / "asked").exists())

    def test_expired_codex_week_needs_fresh_t3_usage_to_start(self):
        self.write(CODEX)
        self.weeks(0)
        log = self.home / ".codex/sessions/a.jsonl"
        event = json.loads(log.read_text())
        event["payload"]["rate_limits"]["primary"]["resets_at"] = time.time() - 7200
        log.write_text(json.dumps(event))
        now = datetime.datetime.now(datetime.UTC)
        week = {
            "kind": "weekly",
            "id": "primary",
            "usedPercent": 20,
            "resetsAt": (now + datetime.timedelta(hours=100)).isoformat(),
        }
        for minutes, code in ((5, 7), (65, 2), (None, 2)):
            with self.subTest(minutes=minutes):
                if minutes is None:
                    self.t3()
                else:
                    checked = (now - datetime.timedelta(minutes=minutes)).isoformat()
                    limits = {"windows": [week], "checkedAt": checked}
                    text = json.dumps({"accounts": [{"id": "x:codex", "limits": limits}]})
                    self.t3(f"echo '{text}'")
                done = self.ask(codex("Build"))
                self.assertEqual(done.returncode, code, done.stderr)
                if code == 2:
                    self.assertIn("Codex week expired", done.stderr)
                    self.assertIn("T3 Code", done.stderr)
                    self.assertIn("Refresh limits", done.stderr)

    def test_a_new_machine_starts_with_the_answer_of_t3(self):
        def answer(minutes):
            now = datetime.datetime.now(datetime.UTC)
            week = {"kind": "weekly", "usedPercent": 40}
            week["resetsAt"] = (now + datetime.timedelta(hours=100)).isoformat()
            read = (now - datetime.timedelta(minutes=minutes)).isoformat()
            return [
                {"id": f"x:{lead}", "limits": {"checkedAt": read, "windows": [week | {"id": name}]}}
                for lead, name in (("claudeAgent", "seven_day"), ("codex", "primary"))
            ]

        asked = self.home / "asked"
        for minutes, code in ((5, 7), (65, 2)):
            text = json.dumps({"accounts": answer(minutes)})
            self.t3(f"echo asked >> '{asked}'; echo '{text}'")
            done = self.ask(claude("low"))
            self.assertEqual(done.returncode, code, done.stderr)
        self.assertIn("press Refresh limits", done.stderr)
        self.assertEqual(asked.read_text(), "asked\n" * 2)

    def test_a_log_that_cannot_be_written_changes_no_decision(self):
        for name in ("refusals.log", "fuel-overrides.log"):
            (self.logs / name).mkdir()
        self.refuses(claude("low"))
        done = self.ask(claude("low"), "--order", ORDER)
        self.assertEqual(done.returncode, 7)
        self.assertIn("cannot be written", done.stderr)


if __name__ == "__main__":
    unittest.main()
