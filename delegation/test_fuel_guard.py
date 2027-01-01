"""The guard: the same decisions as the guard for two fixed subscriptions, and all other cases."""

import datetime
import json
import os
import stat
import subprocess
import sys
import time
import unittest
from pathlib import Path

import fuel_guard
import policy
from fuel_guard import cold

from stand_in import ASTRA, CLAUDE, CLAUDE_2, CODEX, OPUS, SONNET, World, machine

BOTH = machine()
ORDER = "the user: use another"


def check(command, now, table):
    """Judge a command when every folder has the same plan."""
    return fuel_guard.check(command, lambda place: now, table)


def plan(build, claude="normal", codex="normal", **more):
    return {"build": build, "states": {"claudeAgent": claude, "codex": codex} | more}


def claude(effort, title="Build: x"):
    return (
        f't3 thread start . - --title "{title}" --provider claudeWorker --model {OPUS} '
        f"--option effort={effort} --json < a.md"
    )


def codex(title, effort="medium", model=ASTRA):
    return (
        f't3 thread start . - --title "{title}" --provider codexWorker --model {model} '
        f"--option reasoningEffort={effort} < a.md"
    )


BALANCED = plan("claudeAgent")
CODEX_BURNS = plan("codex", codex="burn")
CLAUDE_BURNS = plan("claudeAgent", claude="burn")
CLAUDE_LOW = plan("codex", claude="save")


class Judge(unittest.TestCase):
    table = BOTH

    def passes(self, command, now):
        self.assertEqual(check(command, now, self.table)[0], [])

    def refuses(self, command, now, words):
        found = check(command, now, self.table)[0]
        self.assertTrue(found and words in found[0], found)


class Guard(Judge):
    """The tests of the former guard about starts, with the same states and answers."""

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
        self.refuses("t3 thread start . - < a.md", BALANCED, "provider")

    def test_second_start_in_one_command(self):
        self.refuses(claude("low") + " && " + claude("medium"), BALANCED, "effort=low")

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
                for order in ("", f"FUEL_REASON='{ORDER}' "):
                    wrong = order + command.replace(named, bad)
                    self.refuses(wrong, BALANCED, f"name the effort: --option {option}=LEVEL")
            self.passes(command.replace(named, f"{named} --option speed=fast"), BALANCED)
        self.passes(f"FUEL_REASON='{ORDER}' {claude('xhigh')}", BALANCED)

    def test_help_among_the_flags(self):
        for flag in ("--help", "-h"):
            self.passes(claude("medium").replace("--json", flag), BALANCED)
        self.refuses(claude("medium", "--help"), BALANCED, "effort=low")

    def test_order_of_the_user(self):
        command = f"cat a | FUEL_REASON='{ORDER}' {claude('medium')}"
        self.assertEqual(check(command, BALANCED, BOTH), ([], [ORDER]))

    def test_other_commands(self):
        self.passes("t3 thread send x - < a; echo t3 thread start", BALANCED)

    def test_help(self):
        self.passes("t3 thread start --help", BALANCED)

    def test_each_start_has_its_own_options(self):
        self.refuses("t3 thread start . - < a.md; echo " + claude("low"), BALANCED, "provider")
        self.passes(claude("low").replace(" --", " \\\n  --"), BALANCED)
        self.passes(codex("Review: x").replace("--title ", "--title="), BALANCED)
        self.passes(claude("low", "Say 'x' && t3 thread start y"), BALANCED)


def wake(command, status="completed", idle=51, known=True):
    thread = {"title": "Part 1: x", "status": status, "updatedAt": "1970-01-01T00:00:00Z"}
    return cold(command, idle * 60, lambda name: thread if known and name == "mcp:1" else None)


TEXTS = (
    "echo '- 20:40: said. && {order}' >> goal.md",
    'echo "said; {bare}" >> goal.md',
    "cat > a.md <<'E'\n{order}\nE",
    "cat > a.md <<E\nx && {order}\nE\nls",
    "python3 - <<'E'\ntext = (\n{order}\n)\nE",
    "ls # && {order}",
    "git commit -m 'Say\n{order}'",
    "rg '({bare}' briefs",
)
ORDERS = (
    *("%s", "cat a | %s", "cat a |\\\n  %s", "(cd x && %s)", "{ ls; %s; }", "ls; %s"),
    *("ls &&\n%s", "true || %s", "X=$(%s)", 'echo "$(%s)"', "echo `%s`"),
    *("cat > a <<'E'\nthread\nE\n%s", "echo 'a # b'; %s", "for a in b; do\n%s\ndone"),
    *("%s | head -c 200", "FUEL_REASON='' %s"),
    *("T3CODE_HOME=/tmp/x %s", "A=1 B+='2 3' %s"),
)
ALLOWED = (
    "cat a | FUEL_REASON='the user: x' %s",
    '(FUEL_REASON="the user: x" %s)',
    "ls\nFUEL_REASON='the user: x'  %s",
    "A=1 FUEL_REASON='the user: x' B=2 %s",
)


class Messages(unittest.TestCase):
    """The tests of the former guard about messages, and about text that is no order."""

    def test_cold_thread(self):
        for status in ("completed", "failed", "interrupted"):
            found = wake("cat a | t3 thread send mcp:1 - --json", status)
            self.assertIn("fresh thread", found[0][0])
        for case in (
            {"idle": 50},
            {"status": "running", "idle": 500},
            {"status": "waiting", "idle": 500},
        ):
            self.assertEqual(wake("t3 thread send mcp:1 - < a", **case), ([], []))

    def test_second_message_in_one_command(self):
        found = wake("t3 thread send 'mcp:1' - < a; t3 thread send mcp:1 - < b")
        self.assertEqual(len(found[0]), 2)

    def test_thread_in_a_variable(self):
        self.assertIn("thread id itself", wake('t3 thread send "$ID" - < a')[0][0])

    def test_order_to_wake(self):
        found = wake("FUEL_REASON='the user: wake it' t3 thread send mcp:1 - < a")
        self.assertEqual(found, ([], ["the user: wake it"]))

    def test_text_is_no_order(self):
        for order in (claude("medium"), "t3 thread send mcp:1 - < a"):
            for form in TEXTS:
                command = form.format(order=order, bare=order.replace('"', ""))
                found = check(command, BALANCED, BOTH), wake(command)
                self.assertEqual(found, (([], []), ([], [])), command)

    def test_an_order_stays_an_order(self):
        start, send = claude("medium"), "t3 thread send mcp:1 - < a"
        for form in ORDERS:
            self.assertEqual(len(check(form % start, BALANCED, BOTH)[0]), 1, form)
            self.assertEqual(len(wake(form % send)[0]), 1, form)
        for form in ALLOWED:
            self.assertEqual(check(form % start, BALANCED, BOTH), ([], ["the user: x"]), form)
            self.assertEqual(wake(form % send), ([], ["the user: x"]), form)

    def test_no_message(self):
        self.assertEqual(wake("t3 thread send --help; echo t3 thread send mcp:1"), ([], []))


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


class Hook(World):
    """The program itself, with a made-up home and stand-ins for t3."""

    def setUp(self):
        super().setUp()
        self.logs = self.home / "logs"
        self.bin = self.home / "bin"
        self.bin.mkdir()
        self.t3("exit 1")

    def t3(self, body):
        program = self.bin / "t3"
        program.write_text(f"#!/bin/sh\n{body}\n")
        program.chmod(program.stat().st_mode | stat.S_IXUSR)

    def weeks(self, left):
        now = time.time()
        (self.home / ".claude").mkdir()
        (self.home / ".claude/week-left.txt").write_text(str(left))
        (self.home / ".claude/week-reset.txt").write_text(str(now + 3e5))
        limits = {"primary": {"used_percent": 100 - left, "resets_at": now + 3e5}}
        event = {"timestamp": "2026-12-30T06:00:00Z", "payload": {"rate_limits": limits}}
        (self.home / ".codex/sessions").mkdir(parents=True)
        (self.home / ".codex/sessions/a.jsonl").write_text(json.dumps(event) + "\n")

    def ask(self, command, logs=None):
        words = ("--logs", self.logs) if logs is None else logs
        return subprocess.run(
            [sys.executable, "-B", fuel_guard.__file__, *words],
            input=json.dumps({"tool_input": {"command": command}, "cwd": "/a/b"}),
            env=os.environ | {"HOME": str(self.home), "PATH": f"{self.bin}:/usr/bin:/bin"},
            capture_output=True, text=True, check=False,
        )  # fmt: skip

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
                done = self.ask(claude("low"))
                self.assertEqual(done.returncode, 2, done.stderr)
                self.assertIn("codex cannot be read", done.stderr)
        log.write_text(original)
        for name in ("week-left.txt", "week-reset.txt"):
            file = self.home / ".claude" / name
            old = file.read_text()
            file.write_text("nan")
            done = self.ask(claude("low"))
            self.assertEqual(done.returncode, 2, done.stderr)
            self.assertIn("claudeAgent cannot be read", done.stderr)
            file.write_text(old)

    def test_a_start_with_and_against_the_plan(self):
        self.weeks(70)
        self.assertEqual(self.ask(claude("low")).returncode, 0)
        self.assertEqual(self.said("refusals.log"), "")
        done = self.ask(claude("medium"))
        self.assertEqual(done.returncode, 2)
        self.assertIn("effort=low", done.stderr)
        self.assertIn("delegation/README.md", done.stderr)
        self.assertIn("FUEL_REASON=", done.stderr)
        self.assertRegex(
            self.said("refusals.log"), r"^\S+ \S+ UTC\trefused\tfuel_guard\tthread start\t/a/b\n$"
        )

    def test_no_plan_refuses_and_an_order_passes(self):
        done = self.ask(claude("low"))
        self.assertEqual(done.returncode, 2)
        self.assertIn("gives no plan", done.stderr)
        self.assertIn("claudeAgent cannot be read", done.stderr)
        self.assertEqual(self.ask(f"FUEL_REASON='{ORDER}' {claude('low')}").returncode, 0)
        self.assertRegex(self.said("fuel-overrides.log"), rf"^\S+ \S+ UTC {ORDER}\n$")

    def test_no_local_file_refuses_and_says_which(self):
        self.weeks(70)
        self.local.unlink()
        done = self.ask(claude("low"))
        self.assertEqual(done.returncode, 2)
        self.assertIn("delegation.toml does not exist", done.stderr)

    def test_a_cold_thread_is_refused(self):
        thread = {"title": "x", "status": "completed", "updatedAt": "2026-01-01T00:00:00Z"}
        self.t3(f"echo '{json.dumps({'thread': thread})}'")
        done = self.ask("t3 thread send a - < b")
        self.assertEqual(done.returncode, 2)
        self.assertIn("its cache is gone", done.stderr)
        self.assertIn("cold thread", self.said("refusals.log"))

    def test_a_configure_with_a_model_names_its_effort(self):
        for worker, model, option, other in (
            ("claudeWorker", OPUS, "effort", "reasoningEffort"),
            ("codexWorker", ASTRA, "reasoningEffort", "effort"),
        ):
            change = f"t3 thread configure x --provider {worker} --model {model}"
            wrong = f"{change} --option {other}=high"
            for command in (change, wrong, f"FUEL_REASON='{ORDER}' {wrong}"):
                done = self.ask(command)
                self.assertEqual(done.returncode, 2, done.stderr)
                self.assertIn(f"name the effort: --option {option}=LEVEL.", done.stderr)
                self.assertNotIn("FUEL_REASON", done.stderr)
            for command in (f"{change} --option {option}=high", f"{change} --help"):
                self.assertEqual(self.ask(command).returncode, 0, command)
        self.assertIn("thread configure", self.said("refusals.log"))
        self.assertEqual(self.ask("t3 thread configure x").returncode, 0)

    def test_an_order_without_any_word_is_refused(self):
        self.local.unlink()
        done = self.ask("FUEL_REASON=test t3 thread start")
        self.assertEqual(done.returncode, 2, done.stderr)
        self.assertIn("name the effort", done.stderr)

    def test_a_t3_with_another_answer_refuses_a_message(self):
        self.t3("echo no json")
        done = self.ask("t3 thread send a - < b")
        self.assertEqual(done.returncode, 2)
        self.assertIn("T3 gives no answer", done.stderr)

    def test_a_damaged_reading_is_never_replaced_by_that_of_t3(self):
        self.weeks(70)
        self.t3("echo asked >> " + str(self.home / "asked"))
        with (self.home / ".codex/sessions/a.jsonl").open("a") as log:
            log.write('{"used_percent"\n')
        done = self.ask(codex("Review: x"))
        self.assertEqual(done.returncode, 2)
        self.assertIn("codex cannot be read: a session log of Codex cannot be read", done.stderr)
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
        for minutes, code in ((5, 0), (65, 2), (None, 2)):
            with self.subTest(minutes=minutes):
                if minutes is None:
                    self.t3("exit 1")
                else:
                    checked = (now - datetime.timedelta(minutes=minutes)).isoformat()
                    limits = {"windows": [week], "checkedAt": checked}
                    text = json.dumps({"accounts": [{"id": "x:codex", "limits": limits}]})
                    self.t3(f"echo '{text}'")
                done = self.ask(codex("Build"))
                self.assertEqual(done.returncode, code, done.stderr)
                if code:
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
        for minutes, code in ((5, 0), (65, 2)):
            text = json.dumps({"accounts": answer(minutes)})
            self.t3(f"echo asked >> '{asked}'\necho '{text}'")
            done = self.ask(claude("low"))
            self.assertEqual(done.returncode, code, done.stderr)
        self.assertIn("press Refresh limits", done.stderr)
        self.assertEqual(asked.read_text(), "asked\n" * 2)

    def hook(self, guard, command):
        """Run the line of the README as Claude Code does, with a copy of the guard."""
        page = (policy.HERE / "README.md").read_text()
        (line,) = [one for one in page.splitlines() if one.startswith("[ ! -f ")]
        self.assertEqual(line.count('"F/delegation/fuel_guard.py"'), line.count("fuel_guard.py"))
        return subprocess.run(
            ["/bin/sh", "-c", line.replace("F/delegation", str(guard.parent))],
            input=json.dumps({"tool_input": {"command": command}, "cwd": "/a/b"}),
            env=os.environ
            | {"HOME": str(self.home), "PYTHONPATH": str(policy.HERE)}
            | {"PATH": f"{self.bin}:{os.environ['PATH']}"},
            capture_output=True, text=True, check=False,
        )  # fmt: skip

    @unittest.skipIf(os.geteuid() == 0, "root reads every file")
    def test_the_line_of_the_page_never_blocks_a_shell_without_a_guard_to_read(self):
        guard = self.home / "a b/fuel_guard.py"
        guard.parent.mkdir()
        self.assertEqual(self.hook(guard, "pwd").returncode, 0)
        guard.write_text(Path(fuel_guard.__file__).read_text())
        self.assertEqual(self.hook(guard, "pwd").returncode, 0)
        self.assertEqual(self.hook(guard, claude("low")).returncode, 2)
        guard.chmod(0)
        for command in ("pwd", claude("low")):
            done = self.hook(guard, command)
            self.assertEqual((done.returncode, done.stderr), (0, ""))

    def test_another_command_is_free_without_any_file(self):
        self.local.unlink()
        done = self.ask("ls")
        self.assertEqual((done.returncode, done.stderr), (0, ""))

    def test_the_logs_lie_beside_the_local_file(self):
        self.ask(claude("low"), logs=())
        self.assertTrue((self.local.parent / "refusals.log").exists())

    def test_a_log_that_cannot_be_written_changes_no_decision(self):
        self.logs.write_text("a file, no folder")
        self.assertEqual(self.ask(claude("low")).returncode, 2)
        self.assertEqual(self.ask(f"FUEL_REASON='{ORDER}' {claude('low')}").returncode, 0)


if __name__ == "__main__":
    unittest.main()
