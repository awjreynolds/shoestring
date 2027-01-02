"""The check says of each need whether it is there, and changes nothing."""

import ast
import fcntl
import json
import os
import re
import shlex
import subprocess
import sys
import time
import tomllib
import unittest
from unittest import mock

from loop.git_for_tests import INIT
from machine import shares
from setup_kit import checks, clone, job, mac
from setup_kit.stand_in import (
    BOTH,
    CLAUDE,
    CONFIG,
    GIGABYTE,
    JOB,
    ONE,
    READS,
    ROOT,
    SERVERS,
    T3,
    WEEK_FILES,
    Mac,
    usage,
)

WORKER = f"{CONFIG}/claude-worker.json"
# These need a new Python, so the check loads them late.
MODERN = {"tomllib", "apply", "edits", "checkout", "update", "project_list", "factory_settings"}
MODERN |= {"fuel", "policy", "week"}


class OnAMac(unittest.TestCase):
    def setUp(self):
        self.mac = Mac()
        self.addCleanup(self.mac.gone)

    def assert_need(self, name, state, text, repair="", **options):
        need = self.mac.needs(**options)[name]
        self.assertEqual(need["state"], state, need)
        self.assertRegex(need["text"], text)
        self.assertIn(repair, need["repair"])
        self.assertTrue(state == "ok" or need["repair"], need)


class AllThere(OnAMac):
    def setUp(self):
        super().setUp()
        self.mac.clone("v0.1.0")
        self.assertEqual(self.mac.apply(BOTH).returncode, 0)
        self.mac.trusts("trusted")
        self.mark = self.mac.path(".local/state/shoestring/memory-round")
        self.mark.parent.mkdir(parents=True)
        self.mark.touch()
        self.lock = self.enterContext(self.mark.with_name("memory-alarm.lock").open("a"))
        fcntl.flock(self.lock, fcntl.LOCK_EX)
        self.mac.weeks()

    def test_every_line_begins_with_ok_and_the_last_names_the_next_step(self):
        done = self.mac.run("check")
        self.assertEqual((done.returncode, done.stderr), (0, ""), done.stdout)
        lines = done.stdout.splitlines()
        self.assertTrue(all(line.startswith("ok ") for line in lines), done.stdout)
        self.assertIn("new-project.py", lines[-1])
        self.assertTrue(json.loads(self.mac.run("check", "--json").stdout)["ready"])

    def test_the_mark_of_the_alarm_is_too_old(self):
        old = time.time() - 600
        os.utime(self.mark, (old, old))
        program = "machine/watch-memory.py"
        self.assertTrue((ROOT / program).exists())
        self.assert_need(
            "memory alarm", "missing", r"last mark 6\d\d seconds ago", f"{program} start"
        )

    def test_a_fresh_mark_after_the_alarm_ends(self):
        self.lock.close()
        repair = "machine/watch-memory.py start"
        with self.subTest("setup"):
            self.assert_need("memory alarm", "missing", "does not run", repair)
        with self.subTest("start"):
            start = self.mac.root / "start.py"
            start.write_bytes((ROOT / "start.py").read_bytes())
            done = subprocess.run(
                [sys.executable, "-B", start],
                env={"HOME": str(self.mac.home), "PATH": str(self.mac.bin)},
                capture_output=True,
                text=True,
                check=True,
                timeout=15,
            )
            self.assertIn(repair, done.stdout)

    def test_the_alarm_uses_the_configured_round_length(self):
        file = f"{CONFIG}/machine.toml"
        before = self.mac.read(file)
        for seconds, age, state in ((1, 20, "missing"), (30, 60, "ok"), (15, -60, "missing")):
            with self.subTest(seconds=seconds, age=age):
                self.mac.write(file, f"{before}\n[alarm]\nround_seconds = {seconds}\n")
                when = time.time() - age
                os.utime(self.mark, (when, when))
                self.assert_need("memory alarm", state, ".")

    def test_codex_skips_a_hook_that_nobody_trusts(self):
        worker = json.loads(self.mac.read(T3))["providerInstances"]["codexWorker"]
        hook = shlex.quote(shlex.split(worker["config"]["launchArgs"])[-1])
        repair = f"codex -c {hook}, then type /hooks"
        for said in ("untrusted", "modified"):
            self.mac.trusts(said)
            self.assert_need("worker guard of Codex", "missing", "skips it", repair)
        self.mac.trusts("something new")
        self.assert_need("worker guard of Codex", "cannot tell", "does not say")
        self.mac.tool("codex", READS["codex"])
        self.assert_need("worker guard of Codex", "cannot tell", "does not say")

    def test_a_trusted_hook_that_does_not_run_is_not_ok(self):
        name = "worker guard of Codex"
        self.mac.trusts("trusted", enabled=False)
        self.assert_need(name, "missing", "switched off", "switch it on")
        self.mac.trusts("trusted", matcher="Read")
        repair = 'Launch arguments of codexWorker, hooks.PreToolUse: matcher="Bash"'
        self.assert_need(name, "missing", "matcher of the hook leaves shell commands out", repair)

    def test_a_hook_that_codex_does_not_wait_for_is_no_guard(self):
        text = self.mac.read(T3)
        for more, state in (("async=true", "missing"), ("async = true", "missing"),
                            ("async=false", "ok")):  # fmt: skip
            self.mac.write(T3, text.replace(",timeout=10", f",{more},timeout=10"))
            self.mac.trusts("trusted")
            said = "calls it" if state == "ok" else "no hook of codexWorker"
            self.assert_need("worker guard of Codex", state, said)

    def claude_hook(self, change):
        """Change the group of the hook in the settings of the Claude worker."""
        name = f"{CONFIG}/claude-worker.json"
        found = json.loads(self.mac.read(name))
        change(found, found["hooks"]["PreToolUse"][0])
        self.mac.write(name, json.dumps(found))

    def test_a_hook_of_claude_must_look_at_every_shell_command(self):
        name = "worker guard of Claude Code"
        for good in ("Read|Bash", "*", "", "^Ba", None):
            self.claude_hook(lambda _, group, to=good: group.update(matcher=to))
            self.assert_need(name, "ok", "calls it")
        for bad in ("Read", "BashOutput", "Bas", "^Read$", "("):
            self.claude_hook(lambda _, group, to=bad: group.update(matcher=to))
            self.assert_need(name, "missing", "before each shell command", "apply")
        self.claude_hook(lambda _, group: group.update(matcher="Bash"))
        self.claude_hook(lambda found, _: found.update(disableAllHooks=True))
        self.assert_need(name, "missing", "before each shell command")
        self.claude_hook(lambda found, _: found.pop("disableAllHooks"))
        self.claude_hook(lambda _, group: group["hooks"][0].update({"async": True}))
        self.assert_need(name, "missing", "before each shell command")
        self.claude_hook(lambda _, group: group["hooks"][0].update({"async": False}))
        self.assert_need(name, "ok", "calls it")
        self.claude_hook(lambda _, group: group["hooks"][0].update({"if": "Bash(git *)"}))
        self.assert_need(name, "missing", "before each shell command")

    def test_a_broken_quote_in_the_hook_of_one_worker_stops_no_other_line(self):
        command = 'python3 "broken/worker_guard.py'
        self.claude_hook(lambda _, group: group["hooks"][0].update(command=command))
        self.assert_need("worker guard of Claude Code", "cannot tell", "claudeWorker are broken")
        self.assert_need("worker guard of Codex", "ok", "calls it")

    def test_a_hook_calls_a_guard_that_is_gone(self):
        guard = self.mac.root / "guard/worker_guard.py"
        guard.chmod(0)
        self.assert_need("worker guard of Claude Code", "missing", "cannot be read")
        guard.unlink()
        for name in ("Claude Code", "Codex"):
            self.assert_need(f"worker guard of {name}", "missing", "is gone", "apply")

    def test_codex_cannot_start_with_a_server_that_is_gone(self):
        self.mac.tool("codex", {SERVERS: ("[]", 0)})
        self.assert_need("T3 instances codex, codexWorker", "missing", "docs, which is not in")

    def test_a_worker_that_keeps_the_server_that_drives_the_apps(self):
        name = "T3 instances codex, codexWorker"
        rows = '[{"name": "docs", "enabled": true}, {"name": "cua_repl", "enabled": %s}]'
        self.mac.tool("codex", {SERVERS: (rows % "true", 0)})
        words = "add: -c mcp_servers.cua_repl.enabled=false"
        self.assert_need(name, "missing", "codexWorker does not switch off.*cua_repl", words)
        self.mac.tool("codex", {SERVERS: (rows % "false", 0)})
        self.assert_need(name, "ok", "both")
        self.mac.tool("codex", {SERVERS: (rows % "true", 0)})
        text = self.mac.read(T3)
        self.mac.write(T3, text.replace("-c mcp", "-c mcp_servers.cua_repl.enabled=false -c mcp"))
        self.assert_need(name, "ok", "both")
        # A server of a plugin: Codex lists it only while plugins are on, and cannot switch it off.
        self.mac.tool("codex", {SERVERS: (rows.replace("cua_repl", "x") % "true", 0)})
        self.assert_need(name, "missing", "cannot start.*cua_repl", "take it out")

    def test_a_worker_without_the_hook(self):
        found = json.loads(self.mac.read(T3))
        for name, title in (("claudeWorker", "Claude Code"), ("codexWorker", "Codex")):
            found["providerInstances"][name]["config"]["launchArgs"] = "-c features.apps=false"
            self.mac.write(T3, json.dumps(found))
            self.assert_need(f"worker guard of {title}", "missing", f"no hook of {name}", "apply")
        found["providerInstances"]["codexWorker"]["config"]["launchArgs"] = "-c 'open"
        self.mac.write(T3, json.dumps(found))
        self.assert_need("worker guard of Codex", "cannot tell", "are broken")

    def test_a_hook_in_the_global_settings_is_no_hook_of_the_worker(self):
        worker = json.loads(self.mac.read(WORKER))
        self.mac.write(CLAUDE, json.dumps({"hooks": worker.pop("hooks")}))
        self.mac.write(WORKER, json.dumps(worker))
        self.assert_need("worker guard of Claude Code", "missing", "no hook of claudeWorker")

    def test_the_gauge_of_the_check_is_the_one_of_the_factory(self):
        """T3 Code read 60% long ago, and the gauge reads the files."""
        name, old = "gauge of Claude Code", usage(at="2020-01-01T00:00:00+00:00")
        self.mac.tool("t3", {"--version": ("t3 v0.1.18", 0), "usage limits": (old, 0)})
        self.mac.weeks(left=41, age=7200)
        self.assert_need(name, "ok", "^41% of the week left, read 2 h ago")
        self.mac.write(WEEK_FILES[0], "much")
        self.assert_need(name, "cannot tell", "left no week: could not convert", "open a session")
        for file in WEEK_FILES:
            self.mac.path(file).unlink()
        self.assert_need(name, "cannot tell", "more than an hour ago", "Refresh limits")

    def test_the_job_for_the_week(self):
        name = "week of Claude Code"
        self.assert_need(name, "ok", "a job of launchd")
        self.mac.weeks(age=7200)
        self.assert_need(name, "missing", "2 h ago", "delegation/week.py")
        for file in WEEK_FILES:
            self.mac.path(file).unlink()
        self.assert_need(name, "missing", "nothing yet", "delegation/week.py")
        self.mac.loaded.unlink()
        self.assert_need(name, "missing", "does not run", "apply")
        self.mac.script("launchctl", "exec /bin/sleep 60")
        self.assert_need(name, "cannot tell", "does not answer", "launchctl print", seconds=2)
        (self.mac.root / "delegation/week.py").unlink()
        self.assert_need(name, "missing", "which is gone", "apply")
        self.mac.write(JOB, "oops")
        self.assert_need(name, "cannot tell", "is broken", "repair")
        self.mac.path(JOB).unlink()
        self.assert_need(name, "missing", "nothing writes it", "apply")

    def test_a_status_line_for_the_week(self):
        self.mac.path(JOB).unlink()
        found = {"statusLine": {"command": "write week-left.txt week-reset.txt"}}
        self.mac.write(CLAUDE, json.dumps(found))
        self.assert_need("week of Claude Code", "ok", "the status line writes it")

    def test_a_worker_that_is_switched_off_or_of_the_other_vendor(self):
        name, found = "T3 instances claudeAgent, claudeWorker", json.loads(self.mac.read(T3))
        found["providerInstances"]["claudeWorker"]["enabled"] = False
        self.mac.write(T3, json.dumps(found))
        self.assert_need(name, "missing", "switched off")
        found["providerInstances"]["claudeWorker"] = {"driver": "codex"}
        self.mac.write(T3, json.dumps(found))
        self.assert_need(name, "missing", "not for Claude Code")
        del found["providerInstances"]["claudeWorker"]
        self.mac.write(T3, json.dumps(found))
        self.assert_need(name, "missing", "no claudeWorker", "apply")

    def test_broken_files_of_the_setup(self):
        self.mac.write(f"{CONFIG}/delegation.toml", "[[subscriptions]\n")
        self.mac.write(f"{CONFIG}/machine.toml", "[queue]\n")
        needs = self.mac.needs()
        self.assertEqual(needs["subscriptions"]["state"], "cannot tell")
        self.assertEqual(needs["memory alarm"]["state"], "cannot tell")


class SomethingMissing(OnAMac):
    def test_first_check_asks_before_probing_either_vendor(self):
        done = self.mac.run("check")
        self.assertIn("check --vendor", done.stdout)
        self.assertEqual(self.mac.calls("codex") + self.mac.calls("claude"), [])

    def test_first_check_only_probes_the_selected_vendor(self):
        for vendor, other, title in (
            ("openai", "claude", "Claude Code"),
            ("anthropic", "codex", "Codex"),
        ):
            with self.subTest(vendor=vendor):
                before = self.mac.calls(other)
                done = self.mac.run("check", "--vendor", vendor)
                self.assertEqual(done.returncode, 1, done.stderr)
                self.assertEqual(self.mac.calls(other), before)
                self.assertRegex(done.stdout, rf"subscriptions: {title} install, .* optional")
                self.assertEqual("week of Claude Code:" in done.stdout, vendor == "anthropic")
                self.assertFalse(self.mac.path(CONFIG).exists())

    def test_an_empty_mac_gets_one_line_for_each_need_and_nothing_changes(self):
        for tool in self.mac.bin.iterdir():
            tool.unlink()
        (self.mac.home / ".t3/userdata").rmdir()
        (self.mac.home / ".t3").rmdir()
        done = self.mac.run("check", "--vendor", "both")
        self.assertEqual((done.returncode, done.stderr), (1, ""))
        self.assertIn("subscriptions: both vendors selected", done.stdout)
        self.assertNotIn("optional", done.stdout)
        lines = done.stdout.splitlines()
        self.assertEqual(len(lines), 19)
        for line in lines:
            self.assertRegex(line, r"^(ok|missing|cannot tell) +[^:]+: ")
            self.assertLessEqual(len(line.replace(str(self.mac.top), "")), 200, line)
            self.assertTrue(line.startswith("ok ") or ". Repair: " in line, line)
        for name in ("git", "gh", "T3 Code", "Claude Code", "Codex", "subscriptions"):
            self.assertRegex(done.stdout, rf"missing +{name}: ")
        self.assertEqual(list(self.mac.home.iterdir()), [])

    def test_the_check_changes_nothing_and_asks_only_questions(self):
        self.mac.clone("v0.1.0")
        self.mac.write(CLAUDE, "{}")
        before = self.mac.picture()
        index = (self.mac.root / ".git/index").stat().st_mtime_ns
        self.mac.run("check", "--vendor", "both")
        self.assertEqual(self.mac.picture(), before)
        self.assertEqual((self.mac.root / ".git/index").stat().st_mtime_ns, index)
        asked = set((self.mac.top / "calls.txt").read_text().splitlines())
        self.assertEqual(
            asked,
            {
                "sw_vers -productVersion",
                "sysctl -n hw.memsize",
                "gh auth status --active --hostname github.com --json hosts",
                "t3 --version",
                "t3 usage limits",
                "claude auth status --json",
                "codex login status",
            },
        )

    def test_nobody_is_signed_in(self):
        self.mac.tool("gh", dict.fromkeys(READS["gh"], ('{"hosts": {}}', 0)))
        self.mac.tool("claude", {"auth status --json": ('{"loggedIn": false}', 1)})
        self.mac.tool("codex", {"login status": ("Not logged in", 1)})
        self.assert_need("gh", "missing", "nobody is signed in", "gh auth login")
        self.assert_need("Claude Code", "missing", "nobody is signed in", "claude auth login")
        self.assert_need("Codex", "missing", "nobody is signed in", "codex login")

    def test_a_key_is_no_subscription(self):
        self.mac.tool("claude", {"auth status --json": ('{"loggedIn": true}', 0)})
        self.mac.tool("codex", {"login status": ("Logged in using an API key", 0)})
        for name, program, plan, status in (
            ("Claude Code", "claude auth login", "Claude", "claude auth status"),
            ("Codex", "codex login", "ChatGPT", "codex login status"),
        ):
            repair = f"{program}, choose the sign-in with {plan}, then check: {status}"
            self.assert_need(name, "cannot tell", "names no subscription", repair)

    def test_a_tool_that_does_not_answer(self):
        self.mac.tool("t3", {"--version": ("t3 v0.1.18", 0), "usage limits": ("", None)})
        self.mac.tool("claude", {"auth status --json": ("", None)})
        # Check each tool's budget separately from the time to run the rest of setup.
        limits = self.mac.top / "limits"
        needs = self.mac.needs(
            seconds=2,
            plant=f"""
import subprocess
real_run = subprocess.run
def timed(command, **options):
    if command[1:] in (["usage", "limits"], ["auth", "status", "--json"]):
        with open({str(limits)!r}, "a") as record:
            print(command[1], options.get("timeout"), file=record)
    return real_run(command, **options)
subprocess.run = timed
""",
        )
        self.assertCountEqual(limits.read_text().splitlines(), ["auth 2", "usage 2"])
        for name in ("T3 Code", "gauge of Claude Code", "gauge of Codex", "Claude Code"):
            self.assertEqual(needs[name]["state"], "cannot tell", name)
        self.assertEqual(needs["macOS"]["state"], "ok")

    def test_a_tool_says_nonsense(self):
        for name in ("sw_vers", "sysctl", "gh", "claude", "codex", "t3"):
            self.mac.script(name, "echo '[1, 2'")
        done = self.mac.run("check", "--vendor", "both")
        self.assertEqual((done.returncode, done.stderr), (1, ""))

    def test_an_old_t3(self):
        self.mac.tool("t3", {"--version": ("t3 v0.1.9", 0), "usage limits": (usage(), 0)})
        self.assert_need("T3 Code", "cannot tell", "0.1.9", "t3 update")

    def test_a_gauge_without_a_week_or_after_its_end(self):
        self.mac.tool("t3", {"--version": ("0.1.18", 0), "usage limits": (usage(["codex"]), 0)})
        self.assert_need(
            "gauge of Claude Code", "cannot tell", "names 0 accounts", "Refresh limits"
        )
        self.assert_need("gauge of Codex", "ok", "60% of the week left")
        recent = usage(end=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - 300)))
        self.mac.tool("t3", {"--version": ("0.1.18", 0), "usage limits": (recent, 0)})
        self.assert_need("gauge of Codex", "ok", "100% of the week left")
        old = usage(end="2020-01-01T00:00:00.000Z")
        self.mac.tool("t3", {"--version": ("0.1.18", 0), "usage limits": (old, 0)})
        self.assert_need("gauge of Codex", "cannot tell", "T3 Code.*expired week", "Refresh limits")
        other = usage().replace('"seven_day"', '"seven_day_other"')
        self.mac.tool("t3", {"--version": ("0.1.18", 0), "usage limits": (other, 0)})
        self.assert_need("gauge of Claude Code", "cannot tell", "names no week")

    def test_an_expired_codex_log_needs_a_fresh_week_from_t3(self):
        week = {"window_minutes": 10080, "used_percent": 100, "resets_at": time.time() - 7200}
        event = {"timestamp": "2020-01-01T00:00:00Z", "payload": {"rate_limits": {"primary": week}}}
        self.mac.write(".codex/sessions/old.jsonl", json.dumps(event) + "\n")
        self.assert_need("gauge of Codex", "ok", "^60% of the week left")
        stale = usage(at="2020-01-01T00:00:00Z")
        self.mac.tool("t3", {"--version": ("0.1.18", 0), "usage limits": (stale, 0)})
        self.assert_need(
            "gauge of Codex",
            "cannot tell",
            "Codex week expired.*T3 Code read it more than an hour ago",
            "Refresh limits",
        )

    def test_each_of_two_subscriptions_of_a_vendor_has_its_own_gauge(self):
        second = {"driver": "claudeAgent", "config": {"homePath": str(self.mac.path("second"))}}
        self.mac.write(T3, json.dumps({"providerInstances": {"claudeTwo": second}}))
        row = '[[subscriptions]]\nvendor = "anthropic"\nlead = "claudeTwo"\nworker = "workerTwo"\n'
        self.mac.apply(ONE + row)
        self.assert_need("gauge of claudeAgent", "ok", "60%")
        self.assert_need(
            "gauge of claudeTwo", "cannot tell", "names 0 accounts", "use claudeTwo once"
        )

    def test_broken_settings_are_named_without_their_content(self):
        self.mac.apply(BOTH)
        broken = '{\n  "token": "secret" oops\n}'
        self.mac.write(WORKER, broken)
        self.assert_need("worker guard of Claude Code", "cannot tell", "line 2")
        self.mac.write(CLAUDE, broken)
        self.mac.write(T3, broken)
        done = self.mac.run("check", "--vendor", "both")
        self.assertNotIn("secret", done.stdout + done.stderr)
        needs = self.mac.needs()
        for name in ("week of Claude Code", "T3 instances codex, codexWorker"):
            self.assertEqual(needs[name]["state"], "cannot tell")
            self.assertIn("line 2", needs[name]["text"])

    def test_with_one_vendor_only_that_one_is_asked_and_the_loss_is_said(self):
        self.mac.apply(ONE)
        (self.mac.top / "calls.txt").unlink()
        needs = self.mac.needs()
        self.assertEqual(self.mac.calls("codex"), [])
        self.assertIn("no second company reviews", needs["subscriptions"]["text"])
        self.assertIn("no backup", needs["subscriptions"]["text"])
        self.assertEqual(needs["subscriptions"]["state"], "ok")
        self.assertFalse([name for name in needs if "odex" in name])


class SignIns(OnAMac):
    """Every instance has its own home and its own program, and so its own sign-in."""

    def instance(self, name, driver, **more):
        found = json.loads(self.mac.read(T3)) if self.mac.path(T3).exists() else {}
        held = found.setdefault("providerInstances", {})
        held[name] = {"driver": driver} | more
        self.mac.write(T3, json.dumps(found))

    def test_a_worker_of_claude_with_an_empty_home(self):
        home = self.mac.path("empty home")
        self.instance("claudeWorker", "claudeAgent", config={"homePath": str(home)})
        said = '{"loggedIn": false}'
        self.mac.homes("claude", "CLAUDE_CONFIG_DIR", home, "auth status --json", said)
        self.assert_need("Claude Code of claudeAgent", "ok", "signed in")
        command = f"CLAUDE_CONFIG_DIR='{home}' claude auth login"
        self.assert_need("Claude Code of claudeWorker", "missing", "nobody is signed in", command)
        self.assertEqual(self.mac.run("check").returncode, 1)

    def test_a_worker_of_codex_with_a_sign_in_of_its_own(self):
        home = self.mac.path("second")
        config = {"homePath": str(self.mac.path(".codex")), "shadowHomePath": "~/second"}
        self.instance("codexWorker", "codex", config=config)
        self.mac.homes("codex", "CODEX_HOME", home, "login status", "Not logged in")
        self.assert_need("Codex of codex", "ok", "signed in")
        command = f"CODEX_HOME={home} codex login"
        self.assert_need("Codex of codexWorker", "missing", "nobody is signed in", command)

    def test_a_worker_with_a_program_of_its_own(self):
        config = {"binaryPath": "~/tools/claude"}
        self.instance("claudeWorker", "claudeAgent", config=config)
        name = "Claude Code of claudeWorker"
        self.assert_need(name, "missing", "no program .*tools/claude", "Providers")
        self.instance("claudeWorker", "claudeAgent", config={"binaryPath": "claude-own"})
        self.mac.script("claude-own", "exit 3")
        self.assert_need(name, "cannot tell", "^unknown", "claude-own auth status")
        self.assertTrue(self.mac.calls("claude-own"))

    def test_a_variable_that_can_change_the_sign_in(self):
        rows = [{"name": "ANTHROPIC_API_KEY", "value": "secret"}, {"name": "LANG", "value": "C"}]
        self.instance("claudeWorker", "claudeAgent", environment=rows)
        name = "Claude Code of claudeWorker"
        self.assert_need(name, "cannot tell", "^unknown: ANTHROPIC_API_KEY in", "claude auth")
        self.assert_need(name, "cannot tell", "^unknown", "to try again alone does not help. Take")
        self.assertNotIn("secret", self.mac.run("check").stdout)
        self.instance("claudeWorker", "claudeAgent", environment=rows[1:])
        self.assert_need("Claude Code", "ok", "signed in")

    def test_the_servers_of_a_worker_come_from_its_own_home(self):
        self.assertEqual(self.mac.apply(BOTH).returncode, 0)
        name = "T3 instances codex, codexWorker"
        self.assert_need(name, "ok", "both")
        home, held = self.mac.path("second"), json.loads(self.mac.read(T3))["providerInstances"]
        config = held["codexWorker"]["config"] | {"homePath": str(home)}
        self.instance("codexWorker", "codex", config=config)
        self.mac.homes("codex", "CODEX_HOME", home, SERVERS, "[]")
        self.assert_need(name, "ok", "both")
        text = (self.mac.top / "answers/codex").read_text()
        (self.mac.top / "answers/codex").write_text(
            text.replace("echo '[]'; exit 1", "echo '[]'; exit 0")
        )
        self.assert_need(name, "missing", "docs, which is not in")

    def test_a_vendor_without_a_subscription_is_never_called(self):
        two = '[[subscriptions]]\nvendor = "openai"\n'
        for answers, used, other in ((ONE, "claude", "codex"), (two, "codex", "claude")):
            with self.subTest(other=other):
                self.assertEqual(self.mac.apply(answers).returncode, 0)
                (self.mac.top / "calls.txt").unlink()
                self.mac.run("check")
                self.mac.show(answers)
                self.assertTrue(self.mac.calls(used))
                self.assertEqual(self.mac.calls(other), [])
                self.assertEqual(self.mac.run("undo").returncode, 0)
                self.assertEqual(self.mac.calls(other), [])


class Releases(OnAMac):
    NAME = "the factory follows releases"

    def test_no_clone(self):
        self.assert_need(self.NAME, "missing", "no clone of git", "git clone")

    def test_a_folder_inside_of_another_clone_is_no_clone(self):
        self.mac.git(*INIT, "--quiet", where=self.mac.top)
        self.assert_need(self.NAME, "missing", "no clone of git")

    def test_main_and_the_newest_release(self):
        self.mac.clone("v0.9.0", "v0.10.0")
        self.assert_need(self.NAME, "missing", "branch main. The newest is v0.10.0", "apply")
        self.mac.git("switch", "--quiet", "--detach", "v0.9.0")
        self.assert_need(self.NAME, "ok", "v0.9.0")

    def test_a_branch_at_a_release_does_not_follow(self):
        self.mac.clone("v0.1.0")
        self.mac.git("switch", "--quiet", "--create", "own", "v0.1.0")
        self.assert_need(self.NAME, "missing", "on the branch own", "git switch main")

    def test_what_the_setup_leaves_alone(self):
        self.mac.clone()
        self.assert_need(self.NAME, "missing", "no release yet")
        (self.mac.root / "own.txt").write_text("own")
        self.assert_need(self.NAME, "missing", "local changes")
        self.mac.commit("own")
        self.assert_need(self.NAME, "missing", "commits of its own")

    def test_without_the_network_the_known_releases_count(self):
        self.mac.clone("v0.1.0")
        self.mac.git("remote", "set-url", "origin", str(self.mac.top / "gone.git"))
        self.assert_need(self.NAME, "missing", "newest is v0.1.0")

    def test_the_highest_release(self):
        text = "1\trefs/tags/v0.9.0\n2\trefs/tags/v0.10.0\n5\trefs/tags/v0.10.0^{}\n"
        found = clone.releases(text + "3\trefs/tags/v9\n4\trefs/tags/v1.0.0-rc")
        self.assertEqual(found, {"v0.9.0": "1", "v0.10.0": "5"})
        self.assertEqual((clone.newest(found), clone.newest({})), ("v0.10.0", ""))

    def test_a_release_with_local_changes_or_without_an_answer_of_origin(self):
        self.mac.clone("v0.1.0")
        self.mac.git("switch", "--quiet", "--detach", "v0.1.0")
        (self.mac.root / "own.txt").write_text("own")
        self.assert_need(self.NAME, "missing", "local changes")
        (self.mac.root / "own.txt").unlink()
        self.mac.git("fetch", "--quiet", "origin")
        self.mac.git("tag", "--delete", "v0.1.0")
        self.assert_need(self.NAME, "ok", "v0.1.0")
        self.mac.git("remote", "set-url", "origin", str(self.mac.top / "gone.git"))
        self.assert_need(self.NAME, "cannot tell", "does not name its releases", "network")

    def test_a_move_that_broke_off(self):
        self.mac.clone("v0.1.0", "v0.2.0")
        move = [self.mac.git("rev-parse", tag) for tag in ("v0.1.0", "v0.2.0")]
        (self.mac.root / ".git/factory-lock").write_text(json.dumps([*move, ""]))
        self.assert_need(self.NAME, "missing", "broke off|Close the record", "checkout.py finish")


class Rules(unittest.TestCase):
    def test_the_job_looks_at_the_files_of_the_gauge(self):
        fuel = mac.delegation("fuel")
        self.assertEqual((job.FILES, job.OLD_SECONDS), (fuel.WEEK_FILES, fuel.OLD_SECONDS))

    def test_an_old_python_gets_no_reading(self):
        with mock.patch.object(checks.sys, "version_info", (3, 9, 6)):
            self.assertIsNone(checks.readings([], None))

    def test_the_proposal_for_each_memory(self):
        wanted = {8: (1, 2), 16: (2, 4), 24: (3, 7), 36: (4, 10), 48: (6, 14), 128: (10, 37)}
        for size, proposal in wanted.items():
            self.assertEqual(mac.proposal(size * GIGABYTE), proposal, size)

    def test_the_setup_and_the_queue_know_the_same_most_slots(self):
        self.assertEqual(mac.MOST_SLOTS, shares.MOST_SLOTS)

    def test_the_hook_names_its_file_also_with_odd_signs_in_the_path(self):
        for name in ("a b", "it's", "$HOME", '"x"', "back\\slash"):
            guard = mac.Path("/top") / name / "worker_guard.py"
            with self.subTest(name=name):
                with mock.patch.object(mac, "GUARD", guard):
                    command, words = mac.guard_command(), mac.codex_hook()
                self.assertEqual(mac.worker_hook("openai", words), command)
                value = tomllib.loads(shlex.split(words)[1])["hooks"]["PreToolUse"][0]
                self.assertEqual(value["hooks"][0]["command"], command)
                self.assertEqual(mac.guard_file(command), guard)
                echo = command.replace("[ ! -f", "[").replace("[ ! -r", "[")
                echo = echo.replace(" ]", " = x ]").replace("python3 -B", "printf %s")
                said = subprocess.run(
                    ["/bin/sh", "-c", echo], capture_output=True, text=True, check=False
                )
                self.assertEqual(said.stdout, str(guard))

    def test_an_old_python_and_a_full_disk(self):
        self.assertEqual(checks.python((3, 9, 6)).state, "missing")
        self.assertEqual(checks.python((3, 13, 0)).state, "ok")
        self.assertEqual(checks.disk(checks.DISK * GIGABYTE - 1).state, "missing")
        self.assertEqual(checks.disk(checks.DISK * GIGABYTE).state, "ok")

    def test_the_check_can_run_with_the_python_of_apple(self):
        for name in (
            "setup.py",
            "setup_kit/mac.py",
            "setup_kit/clone.py",
            "setup_kit/checks.py",
            "setup_kit/job.py",
        ):
            text = (ROOT / name).read_text(encoding="utf-8")
            tree = ast.parse(text, feature_version=(3, 9))
            top = [one for one in tree.body if isinstance(one, (ast.Import, ast.ImportFrom))]
            names = {alias.name for one in top for alias in one.names}
            self.assertFalse(names & MODERN, name)

    def test_the_text_for_the_agent_names_only_commands_that_exist(self):
        text = (ROOT / "setup.md").read_text(encoding="utf-8")
        for words in re.findall(r"setup\.py (\w+)", text):
            self.assertIn(words, ("check", "apply", "undo"))


if __name__ == "__main__":
    unittest.main()
