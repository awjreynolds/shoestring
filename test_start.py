"""The screen of a new session: every project of the list, with what is true of it now."""

import contextlib
import datetime
import io
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

import safe_write
import start
from machine import shares
from stand_in import World

HERE = Path(__file__).resolve().parent


class Start(World):
    def test_product_name(self):
        self.assertEqual((HERE / "README.md").read_text().splitlines()[0], "# Shoestring")
        self.assertTrue(self.call("start.py")[1].startswith("Shoestring 0."))

    def test_no_old_paths(self):
        old = b"shoestring" + b"-factory"
        files = subprocess.check_output(["git", "ls-files", "-z"], cwd=HERE).split(b"\0")
        found = [
            os.fsdecode(name)
            for name in files
            if name and (old in name or old in (HERE / os.fsdecode(name)).read_bytes())
        ]
        self.assertEqual(found, [])

    def facts(self, **more):
        code, out, error = self.call("start.py", "--json", **more)
        self.assertEqual((code, error), (0, ""))
        return json.loads(out)

    def test_an_empty_list_says_how_to_add_a_project(self):
        for text in (None, "", "[queue]\nslots = 6\n"):
            with self.subTest(text=text):
                if text is not None:
                    self.list.write_text(text)
                code, out, error = self.call("start.py")
                self.assertEqual((code, error), (0, ""))
                self.assertIn("Shoestring 0.1.0\n", out)
                self.assertIn(f"No project yet in {self.list}. Add one: python3 -B ", out)
                self.assertIn("orchestrator/new-project.py CHECKOUT", out)
                self.assertEqual(self.facts()["projects"], [])

    def test_a_working_and_a_stopped_project(self):
        large, small = self.project("large"), self.project("small")
        child = self.begin(large)
        # Compare against the process list, which reports whole seconds in its own clock.
        began = subprocess.check_output(
            ["ps", "-p", str(child.pid), "-o", "lstart="],
            env=os.environ | {"LC_ALL": "C"},
            text=True,
        )
        (large / "dispatch-round").touch()
        os.utime(large / "dispatch-round", (0, 0))
        for name, day in (("dispatch-round", 5), ("alarm-round", 9), ("state/continue.md", 7)):
            (small / name).touch()
            moment = datetime.datetime(2020, 1, day, 10, 30).timestamp()
            os.utime(small / name, (moment, moment))
        code, out, error = self.call("start.py")
        self.assertEqual((code, error), (0, ""))
        lines = out.split("\n\n")[1].splitlines()
        self.assertRegex(lines[0], rf"^large  working since \d{{4}}-.*  {large}/checkout$")
        self.assertEqual(lines[1], "       The work of large.")
        self.assertEqual(
            lines[2], f"small  stopped since 2020-01-05 10:30  {small}/checkout", "not the alarm"
        )
        self.assertEqual(lines[3], "       The work of small.")
        one, two = self.facts()["projects"]
        self.assertEqual(
            (one["state"], one["programs"]), ("working", {str(child.pid): "dispatch.py"})
        )
        since = datetime.datetime.fromisoformat(one["since"])
        expected = datetime.datetime.strptime(began.strip(), "%a %b %d %H:%M:%S %Y")
        self.assertEqual(since, expected.astimezone())
        # The process list gives whole seconds. Start the next one in a different second.
        time.sleep(max(0, since.timestamp() + 1 - time.time()))
        self.begin(large)
        again = self.facts()["projects"][0]
        self.assertEqual((len(again["programs"]), again["since"]), (2, one["since"]))
        self.assertEqual((two["state"], two["programs"]), ("stopped", {}))
        self.assertEqual(two["settings"], f"{small}/project.toml")

    def test_a_stopped_project_without_a_round_counts_from_its_prompt(self):
        top = self.project("fresh")
        moment = datetime.datetime(2021, 2, 3, 4, 5).timestamp()
        os.utime(top / "state/continue.md", (moment, moment))
        self.assertIn("fresh  stopped since 2021-02-03 04:05  ", self.call("start.py")[1])
        (top / "state/continue.md").unlink()
        self.assertIn("fresh  stopped  ", self.call("start.py")[1])

    def test_a_broken_entry_is_one_line_and_the_others_still_show(self):
        good = self.project("good")
        text = self.list.read_text()
        gone, bad = self.project("gone"), self.project("bad")
        (bad / "project.toml").write_text("[lead\n")
        no_lead = self.project("no-lead")
        (no_lead / "project.toml").write_text("[paths]\n")
        no_folder = self.project("no-folder")
        (no_folder / "checkout").rmdir()
        (gone / "project.toml").unlink()
        with self.list.open("a") as out:
            out.write('[[projects]]\nname = "half"\ncheckout = "/"\nslots = 1\n')
            out.write('[[projects]]\nname = "near"\ncheckout = "."\nsettings = "x"\nslots = 1\n')
            out.write("[[projects]]\nname = 7\n")
        rows = {row["name"]: row for row in self.facts()["projects"]}
        self.assertEqual(rows["good"]["state"], "stopped")
        for name, why in (
            ("gone", "cannot read the settings"),
            ("bad", "cannot read the settings"),
            ("no-lead", "missing key: lead"),
            ("no-folder", f"there is no folder {no_folder}/checkout"),
            ("half", "missing key: projects[6].settings"),
            ("near", "projects[7].checkout must be a full path"),
            ("project 8", "projects[8].name must be a text"),
        ):
            with self.subTest(name):
                self.assertEqual(rows[name]["state"], "broken")
                self.assertIn(why, rows[name]["why"])
        code, out, _ = self.call("start.py")
        self.assertEqual(code, 0)
        self.assertEqual(len([line for line in out.splitlines() if "BROKEN: " in line]), 7)
        self.assertRegex(out, r"(?m)^half {7}BROKEN: missing key: projects\[6\]\.settings$")
        self.assertIn(f"{good}/checkout", out)
        self.list.write_text(text + text)
        self.assertIn("more than once", self.facts()["projects"][0]["why"])

    def test_swapped_settings_break_both_entries(self):
        a, b = self.project("a"), self.project("b")
        first, second = (str(top / "project.toml") for top in (a, b))
        text = self.list.read_text().replace(first, "TEMP").replace(second, first)
        self.list.write_text(text.replace("TEMP", second))
        for row in self.facts()["projects"]:
            self.assertEqual(row["state"], "broken")
            self.assertIn("belong to the checkout", row["why"])

    def test_a_project_that_names_the_state_of_another_one_is_broken(self):
        mine, its = self.project("mine"), self.project("its")
        mark = {"repository": "made-up/its", "checkout": f"{its}/checkout"}
        (its / "owner.json").write_text(json.dumps(mark))
        file = its / "project.toml"
        file.write_text(f'repository = "made-up/its"\n{file.read_text()}')
        self.assertEqual({row["state"] for row in self.facts()["projects"]}, {"stopped"})
        file = mine / "project.toml"
        file.write_text(file.read_text().replace(f"{mine}/state", f"{its}/state/deeper"))
        rows = {row["name"]: row for row in self.facts()["projects"]}
        self.assertEqual((rows["mine"]["state"], rows["its"]["state"]), ("broken", "stopped"))
        self.assertIn("holds the state of made-up/its", rows["mine"]["why"])
        (its / "state/deeper").mkdir()
        (its / "state/deeper/continue.md").write_text("You are the orchestrator of its.")
        code, out, _ = self.call("start.py", "mine")
        self.assertEqual((code, out), (1, ""))

    def test_a_name_prints_its_prompt_and_nothing_else(self):
        top = self.project("large")
        self.project("small")
        self.publish("0.2.0", "News.")
        text = "You are the orchestrator.\n\n- read this: ä\n"
        (top / "state/continue.md").write_text(text, encoding="utf-8")
        self.assertEqual(self.call("start.py", "large"), (0, text, ""))
        code, out, error = self.call("start.py", "larg")
        self.assertEqual((code, out), (1, ""))
        self.assertIn("no project larg in the list. Known: large, small", error)
        (top / "state/continue.md").unlink()
        code, out, error = self.call("start.py", "large")
        self.assertEqual((code, out), (1, ""))
        self.assertIn("large has no prompt", error)

    def test_a_long_or_wild_page_stays_one_line(self):
        top = self.project("large")
        page = top / "state/place.md"
        page.write_text("# Title\n" + "\x1b[2Jword\t" * 60 + "\n")
        lines = self.call("start.py")[1].split("\n\n")[1].splitlines()
        self.assertEqual((len(lines[1]), lines[1][-1]), (100, "…"))
        self.assertNotIn("\x1b", lines[1])
        page.write_text("")
        self.assertIn("Empty state page", self.call("start.py")[1])
        page.unlink()
        self.assertIn("No state page yet", self.call("start.py")[1])

    def test_the_place_of_the_list(self):
        self.project("fixed")
        other = self.top / "other.toml"
        other.write_text(self.list.read_text().replace('"fixed"', '"other"'))
        third = self.top / "third.toml"
        third.write_text(self.list.read_text().replace('"fixed"', '"third"'))
        self.assertEqual(self.facts()["projects"][0]["name"], "fixed")
        named = self.facts(FACTORY_MACHINE=str(other))
        self.assertEqual((named["projects"][0]["name"], named["list"]), ("other", str(other)))
        out = self.call("start.py", "--settings", third, FACTORY_MACHINE=str(other))[1]
        self.assertIn("third  stopped", out)
        code, _, error = self.call("start.py", "--settings", self.top / "none.toml")
        self.assertEqual((code, "there is no settings file" in error), (1, True))

    def test_a_list_that_cannot_be_read_is_refused(self):
        for text in ("[[projects]\n", '[projects]\nname = "x"\n'):
            with self.subTest(text):
                self.list.write_text(text)
                code, _, error = self.call("start.py")
                self.assertEqual((code, error[:8]), (1, "REFUSED:"))

    def test_main_needs_setup_before_an_update(self):
        self.git("switch", "main")
        self.assertEqual(self.facts()["version"]["status"], "setup-required")
        self.publish("0.2.0", "News.")
        out = self.call("start.py")[1]
        self.assertIn("v0.2.0 is out", out)
        self.assertIn("setup.py apply --answers", out)
        self.assertNotIn("update.py apply", out)
        self.assertEqual(self.facts()["version"]["status"], "setup-required")

    def test_the_screen_tells_a_newer_release(self):
        self.assertNotIn("Update", self.call("start.py")[1])
        self.publish("0.2.0", "A page to\nread.")
        second = self.call("start.py")[1].splitlines()[1]
        self.assertEqual(second, "Update available (v0.1.0 → v0.2.0): A page to read.")
        commit = self.git("rev-parse", "v0.2.0^{commit}", where=self.source)
        self.assertIn(f"python3 -B update.py apply v0.2.0 {commit}\n", self.call("start.py")[1])
        self.assertEqual(self.facts()["version"]["commit"], commit)

    def test_a_release_waits_for_the_projects_with_live_programs(self):
        self.begin(self.project("shop"))
        self.project("idle")
        self.begin(self.project("store"))
        self.publish("0.2.0", "News.")
        out = self.call("start.py")[1]
        self.assertIn("v0.2.0 is out: News.", out)
        self.assertIn("Update blocked: It waits until these programs end: shop, store\n", out)
        self.assertNotIn("rounds.py", out)
        self.assertNotIn("update.py apply", out)

    def test_no_network_changes_nothing_on_the_screen(self):
        self.project("large")
        with_network = self.call("start.py")
        self.source.rename(self.top / "away")
        self.assertEqual(self.call("start.py"), with_network)

    def test_without_the_folder_it_only_asks_for_the_setup(self):
        self.publish("0.2.0", "News.")
        self.list.parent.rmdir()
        said = self.call("start.py")
        self.assertEqual(said, (0, "not set up yet: python3 -B setup.py check\n", ""))
        self.assertEqual(self.facts(), {"set_up": False})
        self.assertFalse(self.list.parent.exists())

    def checks(self, setup, delegation):
        """Lay two checks into the factory and return the lines between version and projects."""
        for name, text in (("setup.py", setup), ("delegation/delegation.py", delegation)):
            (self.factory / name).parent.mkdir(exist_ok=True)
            (self.factory / name).write_text(f"import sys, time\n{text}\n")
        code, out, error = self.call("start.py")
        self.assertEqual((code, error), (0, ""))
        self.assertIn("large  stopped", out)
        lines = out.split("\n\n")[0].splitlines()[1:]
        self.assertEqual(self.facts()["checks"], lines)
        return lines

    def test_the_checks_show_only_what_they_find(self):
        self.project("large")
        found = "print('ok: git'); print('missing: gh: brew install gh\\n'); sys.exit(1)"
        only_check = "assert sys.argv[1:] == ['check']"
        self.assertEqual(self.checks(found, only_check), ["missing: gh: brew install gh"])
        self.assertEqual(self.checks("print('OK  git')", "print('okapi is new')"), ["okapi is new"])
        repair = "missing: " + "x" * 220 + ". Repair: run setup.py check"
        self.assertEqual(self.checks(f"print({repair!r})", only_check), [repair])

    def test_claude_code_without_remote_control_gets_one_hint(self):
        self.project("large")
        code, plain, error = self.call("start.py")
        self.assertEqual((code, error), (0, ""))
        self.assertNotIn("/remote-control", plain)
        claude, bridge = {"CLAUDECODE": "1"}, "CLAUDE_CODE_BRIDGE_SESSION_ID"
        for name, env in (("missing", claude), ("empty", claude | {bridge: ""})):
            with self.subTest(name):
                code, out, error = self.call("start.py", **env)
                self.assertEqual((code, error), (0, ""))
                hints = [row for row in out.splitlines() if "/remote-control" in row]
                self.assertEqual(len(hints), 1)
                self.assertIn("may not", hints[0])
                look, repair = hints[0].split("? Then ")
                self.assertIn("Not listed in the Claude app", look)
                self.assertIn("type /remote-control", repair)
                self.assertLessEqual(len(hints[0]), start.WIDTH)
                self.assertEqual(out.replace(f"{hints[0]}\n", ""), plain)
        for name, env in (
            ("connected", claude | {bridge: "session_1"}),
            ("not in Claude Code", {bridge: ""}),
        ):
            with self.subTest(name):
                self.assertEqual(self.call("start.py", **env), (0, plain, ""))

    def test_a_check_that_fails_or_is_missing_is_one_line(self):
        self.project("large")
        out = self.call("start.py")[1].splitlines()
        self.assertEqual(out[1], "setup.py check: this version does not have it")
        self.assertEqual(out[2], "delegation/delegation.py check: this version does not have it")
        lines = self.checks("print('ok: git'); sys.exit(3)", "print('a'); raise KeyError('b')")
        self.assertEqual(lines[0], "setup.py check: failed: code 3")
        self.assertEqual(lines[1:], ["a", "delegation/delegation.py check: failed: KeyError: 'b'"])

    def test_a_slow_start_has_one_limit_for_everything(self):
        self.project("large")
        self.publish("0.2.0", "News.")
        for name in ("setup.py", "delegation/delegation.py"):
            (self.factory / name).parent.mkdir(exist_ok=True)
            (self.factory / name).touch()

        # All three questions must be outstanding together. A serial call breaks the barrier.
        together = threading.Barrier(3, timeout=30)
        real = subprocess.run
        limits = []

        def stalled(seconds):
            limits.append(seconds)
            together.wait()

        def slow(command, **options):
            if "ls-remote" in command or command[-1] == "check":
                stalled(options["timeout"])
                raise subprocess.TimeoutExpired(command, options["timeout"])
            return real(command, **options)

        def slow_display(channel, *args, **kwargs):
            stalled(channel.gettimeout())
            raise TimeoutError

        with (
            mock.patch.object(start.update, "ROOT", self.factory),
            mock.patch.object(start.checkout, "ROOT", self.factory),
            mock.patch.object(sys, "argv", ["start.py", "--settings", str(self.list)]),
            mock.patch.object(subprocess, "run", slow),
            mock.patch.object(start.socket.socket, "makefile", slow_display),
            contextlib.redirect_stdout(io.StringIO()) as screen,
            contextlib.redirect_stderr(io.StringIO()) as errors,
        ):
            start.main()
        self.assertEqual(len(limits), 3)
        for seconds in limits:
            self.assertGreater(seconds, 0)
            self.assertLessEqual(seconds, 6)
        self.assertEqual(errors.getvalue(), "")
        out = screen.getvalue()
        self.assertEqual(
            out.splitlines()[1:3],
            [
                "setup.py check: no answer in 6 seconds",
                "delegation/delegation.py check: no answer in 6 seconds",
            ],
        )
        self.assertIn("large  stopped", out)

    def test_two_projects_with_one_file_or_one_state_are_both_broken(self):
        alpha, beta, good = (self.project(name) for name in ("alpha", "beta", "good"))
        text = (alpha / "project.toml").read_text()
        (self.top / "link").symlink_to(beta / "state")
        shared = text.replace(f'"{alpha}/state"\nhome', f'"{self.top}/link"\nhome')
        (alpha / "project.toml").write_text(shared)
        self.assertNotEqual(shared, text)
        self.both_broken("state folder")
        (alpha / "project.toml").unlink()
        (alpha / "project.toml").symlink_to(beta / "project.toml")
        self.both_broken("settings file")
        self.assertEqual(self.call("start.py", "good")[0], 0, good)

    def both_broken(self, what):
        alpha, beta, good = self.facts()["projects"]
        self.assertEqual((alpha["state"], beta["state"]), ("broken", "broken"))
        if what == "settings file":
            self.assertIn("belong to the checkout", alpha["why"])
        else:
            self.assertEqual(alpha["why"], f"it has the same {what} as beta")
        self.assertEqual(beta["why"], f"it has the same {what} as alpha")
        self.assertEqual(good["state"], "stopped")
        for row in (alpha, beta):
            code, out, error = self.call("start.py", row["name"])
            self.assertEqual((code, out), (1, ""))
            self.assertIn(row["why"], error)

    def test_clear_priority_before_removing_a_project(self):
        self.list.write_text(f'[queue]\nfolder = "{self.top}"\nslots = 6\n')
        self.project("blue")
        self.project("red")
        capacity = HERE / "machine/capacity.py"
        self.assertEqual(self.call(capacity, "first", "red")[0], 0)
        clear = "machine/capacity.py first --none"
        with self.subTest("before removal"):
            self.assertIn(clear, self.call("start.py")[1])
        candidate = self.top / "candidate.toml"
        with safe_write.change(self.list) as draft:
            candidate.write_text(draft.text.rsplit("[[projects]]", 1)[0])
            with self.assertRaisesRegex(shares.Refused, "first names 'red'"):
                shares.read(candidate)
        with self.subTest("priority left behind"):
            self.assertIn(
                f"--settings {candidate} first --none",
                self.call("start.py", "--settings", candidate)[1],
            )
        self.assertEqual(self.call(capacity, "first", "--none")[0], 0)
        with safe_write.change(self.list) as draft:
            candidate.write_text(draft.text.rsplit("[[projects]]", 1)[0])
            self.assertEqual([row["name"] for row in shares.read(candidate)["projects"]], ["blue"])
            draft.text = candidate.read_text()
        self.assertEqual(self.call(capacity, "status")[0], 0)
        self.assertEqual(self.call("start.py", "blue")[0], 0)

    def test_the_project_that_goes_first_is_marked(self):
        for name in ("large", "small", "bad"):
            self.project(name)
        (self.top / "bad/project.toml").unlink()
        text = self.list.read_text()
        for first, line in (
            ("small", r"small  goes first, stopped since .*"),
            ("bad", r"bad    goes first, BROKEN: cannot .*"),
            (None, None),
        ):
            with self.subTest(first):
                self.list.write_text(f'first = "{first}"\n{text}' if first else text)
                marked = re.findall(r"(?m)^.*goes first.*$", self.call("start.py")[1])
                self.assertEqual(len(marked), 1 if first else 0)
                if first:
                    self.assertRegex(marked[0], rf"\A{line}\Z")
                rows = self.facts()["projects"]
                self.assertEqual(
                    [row["name"] for row in rows if row["first"]], [first] * len(marked)
                )

    def test_a_prompt_needs_the_same_checkout_in_the_settings_and_in_the_list(self):
        top = self.project("alpha")
        settings = top / "project.toml"
        text = settings.read_text()
        line = f'checkout = "{top}/checkout"\n'
        self.assertEqual(self.call("start.py", "alpha")[0], 0)
        listed = self.list.read_text()
        for other in (f'checkout = "{top}/state"\n', ""):
            with self.subTest(other):
                # A program works in self.top here. Settings without a checkout do not mean that.
                self.list.write_text(listed.replace(f'"{top}/checkout"', f'"{self.top}"'))
                settings.write_text(text.replace(line, other, 1))
                code, out, error = self.call("start.py", "alpha")
                self.assertEqual((code, out), (1, ""))
                self.assertIn("belong to the checkout", error)
        self.list.write_text(listed)
        (self.top / "way").symlink_to(top)
        settings.write_text(text.replace(line, f'checkout = "{self.top}/way/checkout"\n', 1))
        self.assertEqual(self.call("start.py", "alpha")[0], 0)

    def test_a_missing_version_is_one_line_and_hides_nothing(self):
        self.project("large")
        file = self.factory / "VERSION"
        for change in (file.unlink, lambda: os.mkfifo(file)):
            change()
            code, out, error = self.call("start.py")
            self.assertEqual((code, error), (0, ""))
            self.assertRegex(out, r"\AShoestring BROKEN: the version cannot be read: .*\n")
            self.assertIn("large  stopped", out)
            self.assertEqual(self.facts()["version"]["status"], "broken")

    def test_a_pipe_in_the_place_of_a_file_blocks_nothing(self):
        for name in ("page", "prompt", "settings"):
            self.project(name)
        for place in ("page/state/place.md", "prompt/state/continue.md", "settings/project.toml"):
            (self.top / place).unlink()
            os.mkfifo(self.top / place)
        out = self.call("start.py")[1]
        self.assertIn("The state page cannot be read: it is not a regular file", out)
        self.assertRegex(out, r"(?m)^settings  BROKEN: .*it is not a regular file")
        self.assertIn("it is not a regular file", self.call("start.py", "prompt")[2])
        self.list.unlink()
        os.mkfifo(self.list)
        self.assertIn("it is not a regular file", self.call("start.py")[2])

    def test_only_the_beginning_of_a_page_is_read_and_no_prompt_is_cut(self):
        top = self.project("large")
        (top / "state/place.md").write_text("# Title\n" * 2000 + "Too far down.\n")
        self.assertIn("Empty state page", self.call("start.py")[1])
        (top / "state/continue.md").write_text("x" * 1_000_001)
        code, out, error = self.call("start.py", "large")
        self.assertEqual((code, out), (1, ""))
        self.assertIn("longer than 1000000 bytes", error)


class Research(World):
    def offer(self, *models):
        folder = self.factory / "delegation"
        shutil.copytree(HERE / "delegation", folder, ignore=shutil.ignore_patterns("__pycache__"))
        (self.factory / "machine").mkdir()
        shutil.copy(HERE / "machine/shares.py", self.factory / "machine")
        # Keep the models and their work fixed across releases.
        program = """
import datetime, policy, stand_in
today = datetime.datetime.now(datetime.UTC).date().isoformat()
policy.local_file().write_text(stand_in.local_text([stand_in.CODEX]))
(policy.HERE / "policy.toml").write_text(stand_in.policy_text().replace("2026-12-30", today))
"""
        subprocess.run(
            [sys.executable, "-B", "-c", program], cwd=folder, env=self.environment(), check=True
        )
        levels = [{"effort": level} for level in ("medium", "high")]
        row = {"visibility": "list", "supported_reasoning_levels": levels}
        answer = json.dumps({"models": [row | {"slug": name} for name in models]})
        tool = self.top / "codex"
        tool.write_text(f"#!/bin/sh\necho '{answer}'\n")
        tool.chmod(0o755)
        return {"PATH": f"{self.top}:{os.environ['PATH']}"}

    def retry(self, env):
        for expected in (1, 0):
            code, out, error = self.call("start.py", **env)
            self.assertEqual((code, error), (0, ""))
            line = next(row for row in out.splitlines() if "gpt-after" in row)
            self.assertEqual(line.count("START ONE RESEARCH"), expected, line)

    def test_death_before_the_screen_flushes(self):
        env = self.offer("gpt-6.3-astra", "gpt-after")
        program = """
import os, signal, sys, start
sys.stdout.flush = lambda: os.kill(os.getpid(), signal.SIGKILL)
start.main()
"""
        dead = subprocess.run(
            [sys.executable, "-B", "-c", program],
            cwd=self.factory,
            env=self.environment(**env, PYTHONUNBUFFERED=""),
            check=False,
            capture_output=True,
            timeout=15,
        )
        self.assertEqual((dead.returncode, dead.stdout), (-9, b""), dead.stderr)
        self.retry(env)

    def test_a_broken_list_leaves_the_question_pending(self):
        env = self.offer("gpt-6.3-astra", "gpt-after")
        self.list.write_text("[")
        code, out, error = self.call("start.py", **env)
        self.assertEqual((code, out), (1, ""), error)
        self.list.write_text("")
        self.retry(env)

    def test_the_whole_instruction_survives_a_long_list_of_work(self):
        env = self.offer("gpt-6.2-sol")
        for words, expected in ((("--json",), 1), ((), 0)):
            code, out, error = self.call("start.py", *words, **env)
            self.assertEqual((code, error), (0, ""))
            rows = json.loads(out)["checks"] if words else out.splitlines()
            gone = next(row for row in rows if row.startswith("gone:"))
            self.assertIn("ask the user before changing policy", gone)
            self.assertEqual(gone.count("START ONE RESEARCH"), expected, gone)


class Texts(unittest.TestCase):
    def test_both_agents_read_one_text(self):
        self.assertEqual((HERE / "CLAUDE.md").read_text(), "@AGENTS.md\n")
        text = (HERE / "AGENTS.md").read_text()
        for command in (
            "start.py",
            "start.py NAME",
            "update.py check",
            "update.py dismiss vB",
            "update.py apply vB COMMIT",
            "update.py back",
            "machine/capacity.py first NAME",
            "machine/capacity.py first --none",
        ):
            self.assertIn(f"`python3 -B {command}`", text)

    def test_every_link_leads_to_a_file(self):
        # This one comes with the pull request of 491. Take it out when it is merged.
        awaited = {"delegation/research.md"}
        links = set(re.findall(r"\]\(([^)#:]+)\)", (HERE / "AGENTS.md").read_text()))
        self.assertLessEqual(awaited, links)
        self.assertEqual([link for link in links - awaited if not (HERE / link).is_file()], [])


if __name__ == "__main__":
    unittest.main()
