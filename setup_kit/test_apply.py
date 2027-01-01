"""apply writes only its own part, a second run changes nothing, and undo takes back that part."""

import fcntl
import hashlib
import json
import plistlib
import shlex
import shutil
import subprocess
import sys
import tomllib
import unittest

from setup_kit import edits
from setup_kit.stand_in import (
    BOTH,
    CLAUDE,
    CODEX,
    CONFIG,
    GIGABYTE,
    JOB,
    ONE,
    ROOT,
    SERVERS,
    T3,
    WEEK_FILES,
    Mac,
)

DELEGATION, MACHINE = f"{CONFIG}/delegation.toml", f"{CONFIG}/machine.toml"
WORKER = f"{CONFIG}/claude-worker.json"
OWN_RULES = f"{CONFIG}/own-rules.md"
# Settings with the hand of a user in them: odd spaces, an own hook, a key that nobody may see.
OWN_CLAUDE = """{
    "env": {"KEY": "secret-1"},   "model":"x",
    "hooks": {
        "PreToolUse": [ {"matcher": "Read", "hooks": []} ],
        "Stop": []
    },
    "enabledPlugins": {"docs@shop": true}
}

"""
OWN_T3 = """{ "theme": "é",
  "providerInstances": {
    "claudeAgent": {"driver": "claudeAgent", "config": {"binaryPath": "claude2", "other": 1}},
    "extra": {"driver": "codex", "environment": [{"name": "KEY", "value": "secret-2"}]}
  }
}"""
OWN_CODEX = '{"hooks": {}}'


class OnAMac(unittest.TestCase):
    def setUp(self):
        self.mac = Mac()
        self.addCleanup(self.mac.gone)

    def own_files(self):
        for name, text in ((CLAUDE, OWN_CLAUDE), (T3, OWN_T3), (CODEX, OWN_CODEX)):
            self.mac.write(name, text)
        self.mac.tool("claude2", {})

    def apply(self, answers=BOTH):
        done = self.mac.apply(answers)
        self.assertEqual((done.returncode, done.stderr), (0, ""), done.stdout)
        return done.stdout

    def refused(self, text, answers=BOTH):
        """Say that apply refuses with this text and leaves every file as it was."""

        def both():
            clone = self.mac.root.rglob("*")
            return self.mac.picture(), {path: path.read_bytes() for path in clone if path.is_file()}

        before = both()
        done = self.mac.apply(answers)
        self.assertEqual(done.returncode, 1, done.stdout)
        self.assertRegex(done.stderr, text)
        self.assertNotIn("Traceback", done.stderr)
        self.assertEqual(both(), before)
        return done.stderr

    def undo(self, code=0):
        done = self.mac.run("undo")
        self.assertEqual((done.returncode, done.stderr), (code, ""), done.stdout)
        return done.stdout

    def table(self, name):
        text = self.mac.read(name)
        return tomllib.loads(text) if name.endswith(".toml") else json.loads(text)


class SignedOut(OnAMac):
    def test_codex_that_is_signed_out_is_refused_before_anything_is_written(self):
        servers = {SERVERS: ("[]", 0)}
        self.mac.tool("codex", {"login status": ("Not logged in", 1), **servers})
        self.refused("REFUSED: codex: nobody is signed in. Repair: codex login")
        self.apply(ONE)
        self.mac.tool("codex", {"login status": ("Logged in using ChatGPT", 0), **servers})
        self.apply()


class Written(OnAMac):
    def test_without_a_yes_it_shows_the_change_and_writes_nothing(self):
        self.own_files()
        before = self.mac.picture()
        done = self.mac.show()
        self.assertEqual((done.returncode, done.stderr), (0, ""))
        self.assertEqual(self.mac.picture(), before)
        self.assertIn(f"{self.mac.path(T3)} (yours, a copy is kept)", done.stdout)
        self.assertIn('+   "driver": "claudeAgent"', done.stdout)
        self.assertIn("--yes", done.stdout)
        self.assertNotIn("secret", done.stdout)

    def test_the_files_on_a_new_mac(self):
        said = self.apply()
        self.assertIn("new-project.py", said.splitlines()[-1])
        self.assertIn("/hooks", said)
        rows = self.table(DELEGATION)["subscriptions"]
        self.assertEqual(
            rows,
            [
                {
                    "vendor": "anthropic",
                    "plan": "large",
                    "lead": "claudeAgent",
                    "worker": "claudeWorker",
                },
                {"vendor": "openai", "plan": "", "lead": "codex", "worker": "codexWorker"},
            ],
        )
        folder = str(self.mac.path(".local/state/shoestring/heavy-slots"))
        queue = {"folder": folder, "slots": 6, "job_gb": 14}
        self.assertEqual(self.table(MACHINE), {"queue": queue})
        workers = self.table(T3)["providerInstances"]
        self.assertEqual(set(workers), {"claudeWorker", "codexWorker"})
        arguments = workers["claudeWorker"]["config"]["launchArgs"]
        self.assertIn(f"--settings {self.mac.path(WORKER)}", arguments)
        arguments = workers["codexWorker"]["config"]["launchArgs"]
        self.assertIn("-c mcp_servers.docs.enabled=false ", arguments)
        self.assertNotIn("mcp_servers.old", arguments)

    def test_only_its_own_part_of_a_file_of_the_user_changes(self):
        self.own_files()
        self.apply()
        new = self.mac.read(T3)
        pairs = enumerate(zip(OWN_T3, new, strict=False))
        place = next(at for at, (a, b) in pairs if a != b)
        self.assertTrue(new.endswith(OWN_T3[place:]))
        worker = self.table(T3)["providerInstances"]["claudeWorker"]
        self.assertEqual(worker["config"]["binaryPath"], "claude2")
        self.assertNotIn("other", worker["config"])
        self.assertEqual(self.table(WORKER)["enabledPlugins"], {"docs@shop": False})
        copies = {path.read_text() for path in self.mac.path(f"{CONFIG}/copies").iterdir()}
        self.assertEqual(copies, {OWN_T3})

    def test_the_rights_of_files(self):
        self.own_files()
        self.mac.path(T3).chmod(0o640)
        self.apply()
        self.assertEqual(self.mac.path(T3).stat().st_mode & 0o777, 0o640)
        for path in self.mac.path(CONFIG).rglob("*"):
            self.assertEqual(path.stat().st_mode & 0o077, 0, path)

    def test_the_list_of_the_projects_changes_only_under_its_lock(self):
        """The kit adds a project under the same lock, so neither writes over the other."""
        lock = self.mac.write(f"{MACHINE}.new", "")
        with lock.open("a") as held:
            fcntl.flock(held, fcntl.LOCK_EX)
            done = self.mac.apply(plant="import safe_write; safe_write.SECONDS = 0.3")
            self.assertEqual(done.returncode, 1, done.stdout)
            self.assertIn("another program changes", done.stdout + done.stderr)
            self.assertFalse(self.mac.path(MACHINE).exists())
        self.apply()
        self.assertTrue(self.mac.path(MACHINE).exists())

    def test_a_settings_file_that_is_a_link_stays_a_link(self):
        real = self.mac.write("dotfiles/t3.json", OWN_T3)
        self.mac.tool("claude2", {})
        self.mac.path(T3).symlink_to(real)
        self.apply()
        self.assertTrue(self.mac.path(T3).is_symlink())
        self.assertIn("codexWorker", real.read_text())
        self.undo()
        self.assertEqual(real.read_text(), OWN_T3)
        self.assertTrue(self.mac.path(T3).is_symlink())

    def test_a_second_run_changes_nothing(self):
        self.own_files()
        self.apply()
        before = self.mac.picture()
        self.assertIn("Nothing to change", self.apply())
        self.assertEqual(self.mac.picture(), before)

    def test_new_answers_replace_the_old_ones(self):
        self.apply('slots = 2\nstate = "~/one"\n' + ONE)
        self.apply('slots = 3\nstate = "~/two"\n' + BOTH)
        queue = {"folder": str(self.mac.path("two/heavy-slots")), "slots": 3, "job_gb": 14}
        self.assertEqual(self.table(MACHINE), {"queue": queue})
        self.assertEqual(len(self.table(DELEGATION)["subscriptions"]), 2)
        self.undo()
        self.assertEqual(self.mac.picture(), {})

    def test_preview_refuses_fewer_slots_than_the_projects_hold(self):
        self.apply()
        with self.mac.path(MACHINE).open("a") as file:
            for name in ("a", "b", "c"):
                file.write(f'\n[[projects]]\nname = "{name}"\ncheckout = "/{name}"\nslots = 1\n')
        before = self.mac.read(MACHINE)
        shown = self.mac.show("slots = 2\n" + BOTH)
        self.assertEqual(shown.returncode, 1, shown.stdout)
        self.assertIn("the shares are 3 slots together, and there are 2", shown.stderr)
        self.assertNotIn("--yes", shown.stdout)
        self.assertEqual(self.mac.read(MACHINE), before)

    def test_the_hook_blocks_nothing_when_the_guard_cannot_run(self):
        self.apply()
        command = self.table(WORKER)["hooks"]["PreToolUse"][0]["hooks"][0]["command"]
        guard = self.mac.root / "guard/worker_guard.py"
        begin = f'[ ! -f "{guard}" ] || [ ! -r "{guard}" ] || python3 -B "{guard}"'
        self.assertEqual(command, begin)
        guard.write_text("raise SystemExit(2)\n")
        run = ["/bin/sh", "-c", command]
        self.assertEqual(subprocess.run(run, check=False).returncode, 2)
        guard.chmod(0)
        self.assertEqual(subprocess.run(run, check=False).returncode, 0)
        guard.unlink()
        self.assertEqual(subprocess.run(run, check=False).returncode, 0)

    def test_one_vendor_goes_on_and_says_what_is_lost(self):
        (self.mac.bin / "codex").unlink()
        said = self.apply(ONE)
        self.assertIn("no second company reviews", said)
        self.assertIn("nothing takes over when the week is used up", said)
        self.assertEqual(set(self.table(T3)["providerInstances"]), {"claudeWorker"})
        self.assertNotIn("no second company", self.mac.show(BOTH).stdout)

    def test_two_subscriptions_of_one_vendor_and_a_folder_of_its_own(self):
        second = {"driver": "claudeAgent", "config": {"homePath": str(self.mac.path("second"))}}
        self.mac.write(T3, json.dumps({"providerInstances": {"claudeTwo": second}}))
        row = (
            '\n[[subscriptions]]\nvendor = "anthropic"\nlead = "claudeTwo"\nworker = "workerTwo"\n'
        )
        self.assertIn("One vendor only", self.apply(ONE + row))
        self.assertFalse(self.mac.path("second").exists())
        worker = self.table(T3)["providerInstances"]["workerTwo"]
        self.assertEqual(worker["config"]["homePath"], str(self.mac.path("second")))

    def test_what_the_user_has_already_stays_and_is_named(self):
        self.mac.write(MACHINE, '[queue]\nfolder = "/x"\nslots = 2\n')
        found = {"providerInstances": {"claudeWorker": {"driver": "claudeAgent"}}}
        self.mac.write(T3, json.dumps(found))
        said = self.apply(ONE)
        for text in ("[queue] already", "claudeWorker already"):
            self.assertIn(text, said)
        self.assertEqual(self.table(MACHINE)["queue"]["slots"], 2)
        self.assertEqual(self.table(T3), found)

    def test_changes_of_the_user_in_the_delegation_stay(self):
        own = '[[changes]]\nwork = "coding"\nmodel = "m"\n'
        self.mac.write(DELEGATION, own)
        self.apply()
        self.assertTrue(self.mac.read(DELEGATION).startswith(own))
        self.undo()
        self.assertEqual(self.mac.read(DELEGATION), own)

    def test_the_variables_that_name_another_place(self):
        self.mac.path("other/userdata").mkdir(parents=True)
        self.mac.variables = {
            "FACTORY_MACHINE": str(self.mac.path("other/machine.toml")),
            "T3CODE_HOME": str(self.mac.path("other")),
            "CLAUDE_CONFIG_DIR": str(self.mac.path("other/claude")),
        }
        self.apply(ONE)
        self.assertEqual(self.table("other/machine.toml")["queue"]["slots"], 6)
        self.assertIn("claudeWorker", self.mac.read("other/userdata/settings.json"))
        self.assertFalse(self.mac.path(MACHINE).exists())


class RefusedBeforeAnyWrite(OnAMac):
    def test_without_t3_code_it_stops_and_says_how_to_get_it(self):
        (self.mac.bin / "t3").unlink()
        said = self.refused("Another thread runner is not supported today")
        self.assertIn("brew install --cask t3-code", said)

    def test_t3_code_never_ran(self):
        self.mac.path(".t3/userdata").rmdir()
        self.refused("Open it once")

    def test_a_vendor_without_its_program(self):
        (self.mac.bin / "codex").unlink()
        self.refused("Codex is missing. Install it: curl")

    def test_a_factory_folder_with_a_space(self):
        self.mac.root = self.mac.root.rename(self.mac.top / "my clone")
        self.refused("its path may hold no space")
        done = self.mac.run("check", "--json")
        said = json.loads(done.stdout)
        (need,) = said["needs"]
        self.assertEqual((done.returncode, done.stderr, said["ready"]), (1, "", False))
        self.assertIn("its path may hold no space", need["text"])
        self.assertEqual(self.mac.calls("gh"), [])

    def test_a_worktree(self):
        (self.mac.root / ".git").write_text("gitdir: elsewhere\n")
        self.refused("is a worktree")

    def test_a_broken_settings_file_stops_everything(self):
        for name in (CLAUDE, T3, MACHINE, DELEGATION):
            for text in ('{"key": "secret" // a remark\n}', "[1", ""):
                if name.endswith(".toml") and not text:
                    continue
                with self.subTest(name=name, text=text):
                    path = self.mac.write(name, text)
                    said = self.refused(f"{path.name} is broken")
                    self.assertIn("Nothing was changed", said)
                    self.assertNotIn("secret", said)
                    path.unlink()

    def test_settings_of_another_form(self):
        for name, text in (
            (CLAUDE, "[]"),
            (T3, '{"providerInstances": 1}'),
        ):
            with self.subTest(text=text):
                self.mac.write(name, text)
                self.refused("no table")
                self.mac.path(name).unlink()

    def test_other_subscriptions_are_not_replaced(self):
        self.mac.write(DELEGATION, BOTH)
        self.refused("names other subscriptions")

    def test_a_worker_name_of_the_other_vendor(self):
        found = {"providerInstances": {"claudeWorker": {"driver": "codex"}}}
        self.mac.write(T3, json.dumps(found))
        self.refused("is not for Claude Code")

    def test_codex_does_not_tell_its_servers(self):
        self.mac.tool("codex", {SERVERS: ("no", 1)})
        self.refused("does not tell its servers")

    def test_wrong_answers(self):
        second = ONE + '[[subscriptions]]\nvendor = "anthropic"\n'
        rows = {
            "missing": "slots = 1",
            "name at least one": "subscriptions = []",
            "must be one of": '[[subscriptions]]\nvendor = "other"',
            "second of its vendor": second,
            "no instance claudeTwo": second + 'lead = "claudeTwo"\nworker = "w"',
            "the same name": second + 'lead = "claudeAgent"\nworker = "w"',
            "no name for T3": ONE + 'worker = "a b"',
            "full path": 'state = "here"\n' + ONE,
            "outside of": f'state = "{self.mac.root}/state"\n' + ONE,
            "from 1 to 10": "slots = 11\n" + ONE,
            "whole number": "slots = 1.5\n" + ONE,
            "unknown key: slot": "slot = 1\n" + ONE,
        }
        for text, answers in rows.items():
            with self.subTest(text=text):
                self.refused(text, answers)

    def test_the_memory_is_not_known(self):
        self.mac.tool("sysctl", {})
        self.refused("slots must be")
        self.apply("slots = 1\n" + ONE)
        self.assertNotIn("job_gb", self.table(MACHINE)["queue"])

    def test_a_small_mac_gives_a_job_less_memory(self):
        self.mac.tool("sysctl", {"-n hw.memsize": (str(16 * GIGABYTE), 0)})
        self.apply()
        queue = self.table(MACHINE)["queue"]
        self.assertEqual((queue["slots"], queue["job_gb"]), (2, 4))


class Undo(OnAMac):
    def test_it_gives_back_every_byte(self):
        self.own_files()
        before = self.mac.picture()
        self.apply()
        self.undo()
        self.assertEqual(self.mac.picture(), before)
        self.assertFalse(self.mac.path(CONFIG).exists())
        self.assertIn("nothing to take back", self.undo())

    def test_a_table_goes_that_the_first_of_two_parts_made(self):
        own = '{"theme": "x"}'
        self.mac.write(T3, own)
        answers = '[[subscriptions]]\nvendor = "openai"\n' + ONE
        self.apply(answers)
        self.mac.tool("codex", {SERVERS: ("[]", 0)})
        self.assertIn("mcp_servers.docs", self.apply(answers))
        self.undo()
        self.assertEqual(self.mac.read(T3), own)

    def test_what_the_user_added_later_stays(self):
        self.own_files()
        self.apply()
        text = self.mac.read(T3).replace('"theme": "é"', '"theme": "y"')
        self.mac.write(T3, text)
        self.mac.write(MACHINE, self.mac.read(MACHINE) + '\n[[projects]]\nname = "a"\n')
        self.undo()
        self.assertEqual(self.mac.read(T3), OWN_T3.replace('"theme": "é"', '"theme": "y"'))
        self.assertEqual(self.table(MACHINE), {"projects": [{"name": "a"}]})
        self.assertFalse(self.mac.path(f"{CONFIG}/copies").exists())

    def test_the_own_rules_of_the_person_stay_through_setup_and_undo(self):
        self.mac.write(OWN_RULES, "1 Jan 2027: Short reports. Reason: read on a phone.\n")
        before = self.mac.picture()
        self.apply()
        self.assertEqual(self.mac.picture()[OWN_RULES], before[OWN_RULES])
        self.undo()
        self.assertEqual(self.mac.picture(), before)

    def test_a_part_that_the_user_changed_stays_and_is_named(self):
        self.apply()
        found = self.table(T3)
        found["providerInstances"]["claudeWorker"]["displayName"] = "mine"
        self.mac.write(T3, json.dumps(found))
        self.mac.write(WORKER, "{}")
        said = self.undo()
        self.assertIn("so it stays: providerInstances.claudeWorker", said)
        self.assertIn("so it stays: the whole file", said)
        self.assertEqual(list(self.table(T3)["providerInstances"]), ["claudeWorker"])
        self.assertEqual(self.mac.read(WORKER), "{}")

    def test_t3_code_wrote_its_settings_again_in_another_form(self):
        self.own_files()
        self.apply()
        self.mac.write(T3, json.dumps(self.table(T3), indent="\t", sort_keys=True))
        self.undo()
        self.assertEqual(self.table(T3), json.loads(OWN_T3))

    def test_a_file_that_is_broken_now_waits_and_the_others_go(self):
        self.own_files()
        self.apply()
        good = self.mac.read(T3)
        self.mac.write(T3, good + "oops")
        self.assertIn("settings.json is broken", self.undo(code=1))
        self.assertEqual(self.mac.read(T3), good + "oops")
        self.assertFalse(self.mac.path(DELEGATION).exists())
        self.mac.write(T3, good)
        self.undo()
        self.assertEqual(self.mac.read(T3), OWN_T3)
        self.assertFalse(self.mac.path(CONFIG).exists())

    def test_a_file_that_is_gone(self):
        self.apply()
        self.mac.path(WORKER).unlink()
        self.assertIn("claude-worker.json is gone already", self.undo())
        self.assertEqual(self.mac.picture(), {})


SLOTS = "slots = 2\n"
# A writer that changes the settings of T3 Code as soon as this step for them is done.
LATE = """
from pathlib import Path
from setup_kit import apply as work
real, file = work.{step}, Path({file!r})
def late(*words):
    real(*words)
    if str(file) in str(getattr(words[0], "path", words[0])) and "late" not in file.read_text():
        file.write_text(file.read_text().replace('"theme": "é"', '"theme": "late"'))
work.{step} = late
"""
# The program ends at once, as after kill -9, when so many files are in their place.
STOP = """
import os
from pathlib import Path
from setup_kit import apply as work
left = [{number}]
def counted(real):
    def one(*words, **more):
        done = real(*words, **more)
        left[0] -= 1
        if not left[0]:
            os._exit(9)
        return done
    return one
os.replace, Path.unlink = counted(os.replace), counted(Path.unlink)
work.prepare = counted(work.prepare)
"""
# Somebody moves the settings and leaves a link, after the copy of them is written.
LINKED = """
import os
from setup_kit import apply as work
real = work.write_copy
def late(file, name):
    real(file, name)
    if str(file.path) == {path!r}:
        os.rename(file.path, {real!r})
        os.symlink({real!r}, file.path)
work.write_copy = late
"""
# The program ends when the clone has moved and the receipt is not closed yet.
AFTER = """
import checkout, os
real = checkout.go
def moved(*words):
    real(*words)
    os._exit(9)
checkout.go = moved
"""
# Somebody edits the clone when the receipt tells of its move already.
EDITED = """
from setup_kit import apply as work
real = work.write_receipt
def late(receipt):
    real(receipt)
    if "clone" in receipt:
        with open({file!r}, "a") as file:
            file.write("# mine")
work.write_receipt = late
"""


class Consent(OnAMac):
    """The yes is for the changes that the user saw, and for no others."""

    def with_code(self, code, answers=BOTH):
        self.mac.show(answers)
        return self.mac.run("apply", "--answers", self.mac.top / "answers.toml", "--yes", code)

    def code(self, answers=BOTH):
        return self.mac.show(answers).stdout.rpartition("--yes ")[2].strip()

    def refuses(self, code, answers=BOTH):
        before = self.mac.picture()
        done = self.with_code(code, answers)
        self.assertEqual(done.returncode, 1)
        self.assertIn("Nothing was changed", done.stderr)
        self.assertEqual(self.mac.picture(), before)

    def test_another_plan_or_another_input_needs_another_yes(self):
        self.own_files()
        found = json.loads(OWN_T3)
        found["providerInstances"]["claudeWorker"] = {"driver": "claudeAgent"}
        self.mac.write(T3, json.dumps(found))
        code = self.code()
        self.assertRegex(code, "^[0-9a-f]{10}$")
        self.assertEqual(self.code(), code)
        self.mac.write(T3, OWN_T3)
        self.refuses(code)
        code = self.code()
        self.mac.write(CLAUDE, OWN_CLAUDE + " ")
        self.refuses(code)
        self.refuses(self.code(), SLOTS + BOTH)
        self.mac.write(CLAUDE, OWN_CLAUDE)
        self.apply()
        self.mac.write(CLAUDE, self.mac.read(CLAUDE).replace("docs@shop", "more@shop"))
        code = self.code()
        self.mac.path(WORKER).unlink()
        self.refuses(code)
        self.refuses("yes")

    def test_the_clone_belongs_to_the_yes(self):
        self.mac.clone("v0.1.0")
        code = self.code()
        (self.mac.root / "VERSION").write_text("0.2.0\n")
        self.mac.commit("v0.2.0")
        self.mac.git("tag", "v0.2.0")
        self.mac.git("push", "--quiet", "--tags", "origin", "main")
        self.refuses(code)

    def test_the_right_code_writes_and_nothing_to_do_needs_none(self):
        self.own_files()
        self.assertEqual(self.with_code(self.code()).returncode, 0)
        self.assertIn("Nothing to change", self.with_code("0123456789").stdout)

    def test_a_writer_at_the_last_moment_loses_nothing(self):
        for step in ("write_receipt", "prepare", "write_copy"):
            with self.subTest(step=step):
                self.own_files()
                before = self.mac.picture()
                plant = LATE.format(step=step, file=str(self.mac.path(T3)))
                done = self.mac.apply(BOTH, plant=plant)
                self.assertEqual(done.returncode, 1, done.stdout)
                self.assertIn(f"{self.mac.path(T3)} was changed just now", done.stderr)
                self.assertNotIn("Traceback", done.stderr)
                late = self.mac.read(T3)
                self.assertIn('"theme": "late"', late)
                self.assertNotIn("claudeWorker", late)
                self.assertFalse(list(self.mac.home.rglob(".setup-*")))
                files = self.table(f"{CONFIG}/setup-receipt.json")["files"]
                self.assertNotIn(str(self.mac.path(T3)), files)
                self.undo()
                self.assertEqual(self.mac.read(T3), late)
                self.mac.write(T3, OWN_T3)
                self.assertEqual(self.mac.picture(), before)


class Stopped(OnAMac):
    """After a stop at any point undo gives back what was there before the first apply."""

    def keep(self):
        shutil.copytree(self.mac.home, self.mac.top / "kept", symlinks=True)
        self.job = self.mac.loaded.read_text() if self.mac.loaded.exists() else None

    def again(self):
        shutil.rmtree(self.mac.home)
        shutil.copytree(self.mac.top / "kept", self.mac.home, symlinks=True)
        self.mac.loaded.unlink(missing_ok=True)
        if self.job is not None:
            self.mac.loaded.write_text(self.job)

    def stops(self, words, then):
        """Run a command with a stop at each place, and `then` after each. Returns how many."""
        self.keep()
        for number in range(1, 200):
            done = self.mac.run(*words, plant=STOP.format(number=number))
            if done.returncode == 0:
                return number - 1
            self.assertEqual(done.returncode, 9, done.stderr)
            with self.subTest(stop=number):
                then()
            self.again()
        raise AssertionError("it never ends")

    def words(self, answers):
        code = self.mac.show(answers).stdout.rpartition("--yes ")[2].strip()
        return "apply", "--answers", self.mac.top / "answers.toml", "--yes", code

    def back(self):
        self.assertNotIn("You changed", self.undo())
        self.assertEqual(self.mac.picture(), self.before)
        self.assertFalse(self.mac.loaded.exists())

    def test_the_first_apply(self):
        self.own_files()
        self.before = self.mac.picture()
        self.assertGreater(self.stops(self.words(BOTH), self.back), 25)

    def test_a_later_apply_with_other_answers(self):
        self.own_files()
        self.before = self.mac.picture()
        self.apply(ONE)
        self.assertGreater(self.stops(self.words(SLOTS + BOTH), self.back), 15)

    def test_a_later_apply_goes_on_where_it_stopped(self):
        self.own_files()
        self.before = self.mac.picture()
        self.apply(ONE)

        def then():
            self.apply(SLOTS + BOTH)
            self.assertEqual(self.table(MACHINE)["queue"]["slots"], 2)
            self.assertEqual(self.mac.loaded.read_text(), self.mac.read(JOB))
            self.back()

        self.stops(self.words(SLOTS + BOTH), then)

    def test_undo_itself(self):
        self.own_files()
        self.before = self.mac.picture()
        self.apply()
        self.assertGreater(self.stops(["undo"], self.back), 25)

    def test_a_change_of_the_user_after_the_stop(self):
        self.own_files()
        self.apply(ONE)

        def then():
            self.mac.write(T3, self.mac.read(T3).replace("é", "è"))
            self.mac.write(MACHINE, self.mac.read(MACHINE) + '\n[[projects]]\nname = "a"\n')
            self.assertNotIn("You changed", self.undo())
            self.assertEqual(self.mac.read(T3), OWN_T3.replace("é", "è"))
            self.assertEqual(self.table(MACHINE), {"projects": [{"name": "a"}]})

        self.assertGreater(self.stops(self.words(SLOTS + BOTH), then), 15)


class MovedFiles(OnAMac):
    """A path that leads elsewhere now is left alone and named."""

    def test_a_file_that_became_a_link(self):
        self.own_files()
        self.apply()
        path, real = self.mac.path(T3), self.mac.path("dotfiles.json")
        path.rename(real)
        path.symlink_to(real)
        text = real.read_text()
        said = self.undo(code=1)
        self.assertIn(f"{path} led to {path} when the setup wrote it, and leads to {real}", said)
        self.assertIn("providerInstances.claudeWorker", said)
        self.assertTrue(path.is_symlink())
        self.assertEqual(real.read_text(), text)
        self.assertFalse(self.mac.path(DELEGATION).exists())
        done = self.mac.show()
        self.assertEqual(done.returncode, 1)
        self.assertIn("leads to", done.stderr)
        path.unlink()
        real.rename(path)
        self.undo()
        self.assertEqual(self.mac.read(T3), OWN_T3)
        self.assertFalse(self.mac.path(CONFIG).exists())

    def test_a_link_that_became_a_file(self):
        real, path = self.mac.write("dotfiles.json", OWN_T3), self.mac.path(T3)
        self.mac.tool("claude2", {})
        path.symlink_to(real)
        self.apply()
        text = real.read_text()
        path.unlink()
        path.write_text("{}")
        self.assertIn("leads to", self.undo(code=1))
        self.assertEqual((path.read_text(), real.read_text()), ("{}", text))
        real.write_text(OWN_T3)
        self.assertIn("nothing of the setup is left", self.undo())
        self.assertEqual((path.read_text(), real.read_text()), ("{}", OWN_T3))
        self.assertFalse(self.mac.path(CONFIG).exists())

    def test_a_link_at_the_last_moment(self):
        self.own_files()
        path, real = self.mac.path(T3), self.mac.path("dotfiles.json")
        plant = LINKED.format(path=str(path), real=str(real))
        self.assertEqual(self.mac.apply(BOTH, plant=plant).returncode, 1)
        self.assertTrue(path.is_symlink())
        self.assertEqual(real.read_text(), OWN_T3)


class Copies(OnAMac):
    """A copy can hold a key. Only the user reads it, and undo deletes it."""

    def test_the_rights_also_in_folders_that_are_open_to_others(self):
        self.own_files()
        folder = self.mac.path(f"{CONFIG}/copies")
        folder.mkdir(parents=True)
        folder.parent.chmod(0o755)
        folder.chmod(0o755)
        self.mac.path(T3).chmod(0o644)
        self.apply()
        self.assertEqual(folder.stat().st_mode & 0o777, 0o700)
        self.assertEqual(len(list(folder.iterdir())), 1)
        self.assertEqual({one.stat().st_mode & 0o777 for one in folder.iterdir()}, {0o600})

    def test_undo_deletes_them_also_when_a_part_stays(self):
        self.own_files()
        self.apply()
        self.mac.write(T3, self.mac.read(T3).replace("Codex worker (slim)", "mine"))
        self.assertIn("so it stays: providerInstances.codexWorker", self.undo())
        left = self.table(T3)["providerInstances"]
        self.assertEqual(list(left), ["claudeAgent", "extra", "codexWorker"])
        self.assertEqual(left["codexWorker"]["displayName"], "mine")
        self.assertFalse(self.mac.path(CONFIG).exists())


class WorkerHook(OnAMac):
    """Each worker gets the hook in what only the worker reads. Nothing global gets one."""

    def line(self):
        guard = self.mac.root / "guard/worker_guard.py"
        return f'[ ! -f "{guard}" ] || [ ! -r "{guard}" ] || python3 -B "{guard}"'

    def arguments(self, name="codexWorker"):
        return shlex.split(self.table(T3)["providerInstances"][name]["config"]["launchArgs"])

    def test_both_workers_get_it_and_no_global_file_does(self):
        self.own_files()
        said = self.apply()
        call = {"type": "command", "command": self.line(), "timeout": 10}
        wanted = {"PreToolUse": [{"matcher": "Bash", "hooks": [call]}]}
        self.assertEqual(self.table(WORKER)["hooks"], wanted)
        *_, option, value = self.arguments()
        self.assertEqual((option, tomllib.loads(value)), ("-c", {"hooks": wanted}))
        self.assertEqual(self.mac.read(CLAUDE), OWN_CLAUDE)
        self.assertEqual(self.mac.read(CODEX), OWN_CODEX)
        self.assertNotIn("bypass", said)

    def test_on_a_new_mac_no_global_file_comes(self):
        self.apply()
        for name in (CLAUDE, CODEX):
            self.assertFalse(self.mac.path(name).exists(), name)

    def test_it_names_the_command_that_opens_codex_with_the_hook(self):
        home = str(self.mac.path("own codex"))
        lead = {"driver": "codex", "config": {"homePath": home, "shadowHomePath": "/other"}}
        self.mac.write(T3, json.dumps({"providerInstances": {"codex": lead}}))
        said = self.apply()
        row = next(line for line in said.splitlines() if line.startswith("Codex runs the hook"))
        words = shlex.split(row.partition("trust it: ")[2])
        self.assertEqual(words, [f"CODEX_HOME={home}", "codex", *self.arguments()[-2:]])
        self.mac.tool("codex", {SERVERS: ("[]", 0)})
        again = self.apply()
        self.assertIn("mcp_servers.docs", again)
        self.assertNotIn("Codex runs the hook", again)

    def test_the_line_is_the_one_in_the_text_about_the_guard(self):
        text = (ROOT / "guard/README.md").read_text(encoding="utf-8")
        self.assertIn(self.line().replace(str(self.mac.root), "CHECKOUT"), text)


class OldGlobalHooks(OnAMac):
    """An earlier version wrote two hooks into the settings that every session reads."""

    PATH = ("hooks", "PreToolUse", edits.ITEM)

    def group(self, file):
        path = self.mac.root / file
        command = f'[ ! -f "{path}" ] || [ ! -r "{path}" ] || python3 -B "{path}"'
        call = {"type": "command", "command": command, "timeout": 10, "statusMessage": "Checking"}
        return {"matcher": "Bash", "hooks": [call]}

    def old(self, name, own):
        """Write the two hooks and the receipt of them as the earlier version did."""
        text, parts = own or "{}\n", []
        for file in ("delegation/fuel_guard.py", "guard/never_guard.py"):
            text, before = edits.put(text, self.PATH, self.group(file))
            part = {"kind": "json", "path": self.PATH, "value": self.group(file)}
            parts.append(part | {"before": min(before, *(one["before"] for one in parts), 9)})
        path = self.mac.write(name, text)
        file = f"{CONFIG}/setup-receipt.json"
        receipt = self.table(file) if self.mac.path(file).exists() else {"files": {}}
        total = hashlib.sha256(text.encode()).hexdigest()
        done = {"made": own is None, "parts": parts, "sum": total}
        entry = {"real": str(path), "done": done, "open": None, "copies": []}
        receipt["files"][str(path)] = entry
        self.mac.write(file, json.dumps(receipt))

    def test_they_go_byte_for_byte_after_a_yes_and_undo_does_not_bring_them_back(self):
        self.own_files()
        before = self.mac.picture()
        self.old(CLAUDE, OWN_CLAUDE)
        self.old(CODEX, OWN_CODEX)
        shown = self.mac.show().stdout
        for name in (CLAUDE, CODEX):
            self.assertIn(f"{self.mac.path(name)} (yours, a copy is kept)", shown)
            self.assertIn("never_guard", self.mac.read(name))
        self.assertRegex(shown, r'  -  .*"command": .*fuel_guard.py')
        self.assertNotIn("secret", shown)
        self.apply()
        self.assertEqual(self.mac.read(CLAUDE), OWN_CLAUDE)
        self.assertEqual(self.mac.read(CODEX), OWN_CODEX)
        self.assertIn("Nothing to change", self.apply())
        self.undo()
        self.assertEqual(self.mac.picture(), before)

    def test_a_hook_that_the_user_added_around_them_stays(self):
        self.old(CLAUDE, OWN_CLAUDE)
        found = self.table(CLAUDE)
        own = {"matcher": "Bash", "hooks": [{"type": "command", "command": "mine"}]}
        found["hooks"]["PreToolUse"].insert(2, own)
        self.mac.write(CLAUDE, json.dumps(found))
        self.apply()
        left = self.table(CLAUDE)["hooks"]
        self.assertEqual(left, {"PreToolUse": [{"matcher": "Read", "hooks": []}, own], "Stop": []})

    def test_a_file_that_only_the_setup_made_goes(self):
        self.old(CODEX, None)
        self.assertIn("(made by the setup)", self.mac.show().stdout)
        self.apply()
        self.assertFalse(self.mac.path(CODEX).exists())
        self.assertIn("Nothing to change", self.apply())
        self.undo()
        self.assertEqual(self.mac.picture(), {})

    def test_one_that_the_user_changed_stays_and_is_named(self):
        self.old(CLAUDE, OWN_CLAUDE)
        self.mac.write(CLAUDE, self.mac.read(CLAUDE).replace("Checking", "mine", 1))
        self.assertIn(f"You changed a hook of the setup in {self.mac.path(CLAUDE)}", self.apply())
        groups = self.table(CLAUDE)["hooks"]["PreToolUse"]
        self.assertEqual([one["matcher"] for one in groups], ["Read", "Bash"])
        self.assertIn("fuel_guard.py", groups[1]["hooks"][0]["command"])

    def test_one_of_another_hand_stays(self):
        own = {"hooks": {"PreToolUse": [self.group("guard/never_guard.py")]}}
        self.mac.write(CLAUDE, json.dumps(own))
        self.apply()
        self.assertEqual(self.mac.read(CLAUDE), json.dumps(own))

    def test_a_folder_that_no_subscription_uses_now_is_cleaned_too(self):
        self.old("second/settings.json", "{}")
        self.apply(ONE)
        self.assertEqual(self.mac.read("second/settings.json"), "{}")


class ServersOfCodex(OnAMac):
    """An argument for a server that is not in the settings of Codex keeps it from starting."""

    def arguments(self, listed):
        rows = [{"name": name, "enabled": True} for name in listed]
        # Without the first argument Codex names the server of a plugin too.
        more = [*rows, {"name": "cua_repl", "enabled": True}]
        answers = {SERVERS: (json.dumps(rows), 0), "mcp list --json": (json.dumps(more), 0)}
        self.mac.tool("codex", answers)
        self.apply()
        return self.table(T3)["providerInstances"]["codexWorker"]["config"]["launchArgs"]

    def test_a_server_of_a_plugin_goes_with_the_plugins_and_gets_no_argument(self):
        said = self.arguments(["docs"])
        self.assertNotIn("cua_repl", said)
        self.assertIn("-c mcp_servers.docs.enabled=false -c features.plugins=false", said)

    def test_one_in_the_settings_is_switched_off(self):
        self.assertIn("-c mcp_servers.cua_repl.enabled=false ", self.arguments(["cua_repl"]))


# A status line that the settings of Claude name. The files that it writes are in its script.
LINE = '{"statusLine": {"type": "command", "command": %s}}'


class TheWeek(OnAMac):
    """launchd asks Claude Code for its week, when no status line writes it already."""

    def none(self, reason, answers=ONE):
        said = self.apply(answers)
        self.assertIn(reason, said)
        self.assertFalse(self.mac.path(JOB).exists())
        self.assertFalse(self.mac.loaded.exists())

    def job(self):
        return plistlib.loads(self.mac.path(JOB).read_bytes())

    def test_the_preview_shows_it_and_only_a_yes_loads_it(self):
        said = self.mac.show(ONE).stdout
        self.assertIn(f"{self.mac.path(JOB)} (new)", said)
        self.assertIn("starts it now and every 10 minutes", said)
        self.assertFalse(self.mac.path(JOB).exists() or self.mac.loaded.exists())
        self.assertEqual({row.split()[1] for row in self.mac.calls("launchctl")}, set())
        self.apply(ONE)
        self.assertEqual(self.mac.loaded.read_text(), self.mac.read(JOB))
        self.assertIn("Nothing to change", self.apply(ONE))
        self.undo()
        self.assertFalse(self.mac.loaded.exists())
        self.assertEqual(self.mac.picture(), {})

    def test_the_job_writes_what_the_gauge_reads(self):
        self.apply(ONE)
        held = self.job()
        self.assertEqual((held["StartInterval"], held["RunAtLoad"]), (600, True))
        self.assertTrue(held["EnvironmentVariables"]["USER"])
        limits = {"seven_day": {"utilization": 59, "resets_at": "2999-01-01T00:00:00+00:00"}}
        row = {"type": "control_response", "response": {"response": {"rate_limits": limits}}}
        self.mac.script("claude", f"echo {shlex.quote(json.dumps(row))}")
        variables = {"HOME": str(self.mac.home)} | held["EnvironmentVariables"]
        done = subprocess.run(
            held["ProgramArguments"],
            env=variables,
            cwd="/",
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual((done.returncode, done.stderr), (0, ""))
        self.assertEqual(self.mac.read(WEEK_FILES[0]), "41\n")
        self.assertTrue(self.mac.path(WEEK_FILES[1]).exists())

    def test_a_status_line_that_names_the_files_keeps_it_away(self):
        script = 'echo 1 > "$HOME/.claude/week-left.txt"; echo 2 > "$HOME/.claude/week-reset.txt"\n'
        self.mac.write(".claude/line.sh", script)
        for command in (
            "~/.claude/line.sh",
            'bash "$HOME/.claude/line.sh"',
            script,
            "it's " + script,
        ):
            with self.subTest(command=command):
                self.mac.write(CLAUDE, LINE % json.dumps(command))
                self.none("The status line of Claude Code writes its week")
                self.undo()

    def test_a_status_line_that_hides_what_it_does(self):
        self.mac.write(CLAUDE, LINE % '"/opt/line"')
        self.mac.weeks(age=90000)
        self.none("The status line of Claude Code writes its week")
        self.undo()
        for name in WEEK_FILES:
            self.mac.path(name).unlink()
        self.apply(ONE)
        self.mac.weeks()
        self.assertIn("Nothing to change", self.apply(ONE))
        self.assertTrue(self.mac.loaded.exists())
        self.mac.path(JOB).unlink()
        self.apply(ONE)
        self.assertEqual(self.mac.loaded.read_text(), self.mac.read(JOB))

    def test_old_files_without_a_status_line_do_not_keep_it_away(self):
        self.mac.weeks(age=90000)
        self.apply(ONE)
        self.assertTrue(self.mac.loaded.exists())

    def test_nobody_needs_it_without_claude_or_with_two_of_it(self):
        self.apply('[[subscriptions]]\nvendor = "openai"\n')
        self.assertFalse(self.mac.path(JOB).exists())
        self.undo()
        held = {"claudeTwo": {"driver": "claudeAgent"}}
        self.mac.write(T3, json.dumps({"providerInstances": held}))
        row = '[[subscriptions]]\nvendor = "anthropic"\nlead = "claudeTwo"\nworker = "two"\n'
        self.none("T3 Code is asked for each", ONE + row)

    def test_the_program_and_the_home_of_the_lead(self):
        home = str(self.mac.path("second"))
        lead = {"driver": "claudeAgent", "config": {"binaryPath": "claude2", "homePath": home}}
        self.mac.write(T3, json.dumps({"providerInstances": {"claudeAgent": lead}}))
        self.mac.tool("claude2", {})
        self.apply(ONE)
        self.assertEqual(self.job()["ProgramArguments"][-1], str(self.mac.bin / "claude2"))
        self.assertEqual(self.job()["EnvironmentVariables"]["CLAUDE_CONFIG_DIR"], home)
        self.undo()
        lead["environment"] = [{"name": "ANTHROPIC_API_KEY", "value": "secret"}]
        self.mac.write(T3, json.dumps({"providerInstances": {"claudeAgent": lead}}))
        self.none("ANTHROPIC_API_KEY in T3 Code can change it")

    def test_a_file_of_the_user_stays(self):
        self.mac.write(JOB, "mine")
        self.assertIn("is not as the setup writes it", self.apply(ONE))
        self.assertEqual(self.mac.read(JOB), "mine")
        self.assertFalse(self.mac.loaded.exists())

    def test_a_job_that_the_user_changed_stays_with_undo(self):
        self.apply(ONE)
        self.mac.write(JOB, self.mac.read(JOB).replace("600", "900"))
        self.assertIn("so it stays: the whole file", self.undo())
        self.assertIn("900", self.mac.read(JOB))
        self.assertTrue(self.mac.loaded.exists())

    def test_undo_ends_the_job_also_when_its_file_is_gone(self):
        self.apply(ONE)
        self.mac.path(JOB).unlink()
        self.undo()
        self.assertFalse(self.mac.loaded.exists())

    def test_a_job_that_launchd_lost_is_loaded_again(self):
        self.apply(ONE)
        self.mac.loaded.unlink()
        self.assertIn("starts it now and every 10 minutes", self.mac.show(ONE).stdout)
        self.apply(ONE)
        self.assertTrue(self.mac.loaded.exists())

    def test_a_new_text_of_the_job_replaces_the_one_that_runs(self):
        self.apply(ONE)
        job = self.mac.root / "setup_kit/job.py"
        job.write_text(job.read_text().replace("EVERY_SECONDS = 600", "EVERY_SECONDS = 300"))
        self.apply(ONE)
        self.assertIn("300", self.mac.loaded.read_text())
        self.assertEqual(self.mac.loaded.read_text(), self.mac.read(JOB))

    def test_launchd_refuses(self):
        self.mac.script("launchctl", 'case "$1" in print) exit 113 ;; esac; echo no >&2; exit 5')
        done = self.mac.apply(ONE)
        self.assertEqual(done.returncode, 1)
        self.assertIn("every file is written, but launchd does not take", done.stderr)
        self.assertIn(": no.", done.stderr)
        self.assertNotIn("Traceback", done.stderr)
        self.undo()
        self.assertEqual(self.mac.picture(), {})

    def test_undo_waits_for_launchd_and_keeps_the_file_when_the_job_stays(self):
        self.apply(ONE)
        self.mac.script("launchctl", '[ "$1" = print ]')
        plant = "from setup_kit import job\njob.SECONDS = 0.3"
        done = self.mac.run("undo", plant=plant)
        self.assertEqual(done.returncode, 1)
        self.assertIn("launchd keeps the job", done.stdout)
        self.assertTrue(self.mac.path(JOB).exists())


class TheClone(OnAMac):
    def test_a_plain_clone_moves_to_the_newest_release_and_back(self):
        self.mac.clone("v0.9.0", "v0.10.0")
        head = self.mac.git("rev-parse", "HEAD")
        self.assertIn("to the release v0.10.0", self.mac.show().stdout)
        self.assertEqual(self.mac.git("rev-parse", "HEAD"), head)
        self.assertIn("The clone is on v0.10.0", self.apply())
        self.assertEqual(self.mac.git("describe", "--tags"), "v0.10.0")
        self.assertEqual(self.mac.git("branch", "--show-current"), "")
        self.assertIn("Nothing to change", self.apply())
        self.assertIn("is on main again", self.undo())
        self.assertEqual(self.mac.git("rev-parse", "HEAD"), head)
        self.assertEqual(self.mac.git("branch", "--show-current"), "main")

    def stays(self, text):
        branch = self.mac.git("branch", "--show-current")
        head, state = self.mac.git("rev-parse", "HEAD"), self.mac.git("status", "--porcelain")
        self.assertRegex(self.apply(), f"The clone stays as it is: .*{text}")
        self.assertEqual(self.mac.git("rev-parse", "HEAD"), head)
        self.assertEqual(self.mac.git("branch", "--show-current"), branch)
        self.assertEqual(self.mac.git("status", "--porcelain"), state)

    def test_a_clone_with_work_in_it_stays(self):
        self.mac.clone("v0.1.0")
        (self.mac.root / "own.txt").write_text("own")
        self.stays("local changes")
        self.mac.commit("own")
        self.stays("commits of its own")
        self.mac.git("switch", "--quiet", "--create", "own")
        self.stays("on the branch own")

    def test_without_a_release_it_stays(self):
        self.mac.clone()
        self.stays("no release yet")

    def shop(self, children=""):
        home = self.mac.home
        file = self.mac.write(
            "shop.toml", f'checkout = "{home}"\n[lead]\nfolder = "{home}/lead"\n' + children
        )
        before = self.mac.read(MACHINE) if self.mac.path(MACHINE).exists() else ""
        self.mac.write(
            MACHINE,
            before + f'\n[[projects]]\nname = "shop"\ncheckout = "{home}"\n'
            f'settings = "{file}"\nslots = 1\n',
        )
        return file

    def test_a_registered_project_at_rest_allows_the_first_release(self):
        self.mac.clone()
        self.stays("no release yet")
        file = self.shop()
        self.mac.git("tag", "v0.1.0")
        self.mac.git("push", "--tags", "origin")
        self.mac.script(
            "ps", f"echo '12 Thu Jan 1 10:00:00 2026 python3 dispatch.py --settings {file}'"
        )
        self.stays("programs of the loop live")
        self.mac.script("ps", "exit 0")
        self.assertIn("to the release v0.1.0", self.mac.show().stdout)
        self.assertIn("The clone is on v0.1.0", self.apply())
        self.assertEqual(self.mac.git("branch", "--show-current"), "")

    def test_an_announced_reset_survives_the_first_release(self):
        answers = '[[subscriptions]]\nvendor = "openai"\n'
        self.mac.clone()
        self.apply(answers)
        self.shop()
        self.mac.script("ps", "exit 0")
        self.mac.git("tag", "v0.1.0")
        self.mac.git("push", "--tags", "origin")
        reset = "2027-01-02T00:00:00Z"
        subprocess.run(
            [sys.executable, "-B", ROOT / "delegation/delegation.py", "reset", "codex", reset],
            env={"HOME": str(self.mac.home), "PATH": str(self.mac.bin)},
            check=True,
            capture_output=True,
        )
        before = self.mac.read(DELEGATION)
        shown = self.mac.show(answers)
        self.assertIn("to the release v0.1.0", shown.stdout, shown.stderr)
        self.assertIn("The clone is on v0.1.0", self.apply(answers))
        self.assertEqual(self.mac.read(DELEGATION), before)
        self.assertEqual(self.table(DELEGATION)["subscriptions"][0]["announced"], reset)

    def test_the_release_must_take_the_settings_before_setup_moves(self):
        shutil.copy(ROOT / "loop/brief.py", self.mac.root / "loop")
        self.mac.clone("v0.1.0")
        self.shop('[[lead.children]]\nname = "brief"\ncommand = ["python3", "brief.py"]\n')
        self.mac.script("ps", "exit 0")
        self.stays(
            r"v0.1.0 does not take the settings.*shop: brief.py: .*missing key: paths.*train"
        )
        self.assertNotIn("clone", self.table(f"{CONFIG}/setup-receipt.json"))

    def program_at_move(self):
        self.mac.clone("v0.1.0")
        file = self.shop()
        self.mac.script(
            "ps",
            f'test -f "$HOME/{CONFIG}/setup-receipt.json" || exit 0\n'
            f"echo '12 Thu Jan 1 10:00:00 2026 python3 dispatch.py --settings {file}'",
        )

    def test_a_program_seen_only_at_the_move_stops_setup(self):
        self.program_at_move()
        done = self.mac.apply(BOTH)
        self.assertEqual(done.returncode, 1, done.stdout)
        self.assertIn("programs of the loop live", done.stderr)
        self.assertEqual(self.mac.git("branch", "--show-current"), "main")

    def test_a_held_lock_names_the_project_running_at_the_move(self):
        self.program_at_move()
        with (self.mac.root / ".git/factory-lock").open("a+") as lock:
            fcntl.flock(lock, fcntl.LOCK_SH)
            done = self.mac.apply(BOTH)
        self.assertEqual(done.returncode, 1, done.stdout)
        self.assertIn("shop: dispatch.py, process 12", done.stderr)
        self.assertEqual(self.mac.git("branch", "--show-current"), "main")
        self.assertNotIn("clone", self.table(f"{CONFIG}/setup-receipt.json"))

    def test_a_project_with_unknown_state_stops_the_move(self):
        self.mac.clone("v0.1.0")
        self.mac.write(MACHINE, '[[projects]]\nname = "a"\n')
        self.stays("whether a works cannot be seen")

    def test_a_release_that_is_not_right_is_not_taken(self):
        self.mac.clone("v0.1.0")
        self.mac.git("tag", "v0.2.0")
        self.mac.git("push", "--quiet", "--tags", "origin")
        self.assertIn("The clone is on v0.1.0.", self.apply())
        self.undo()
        self.mac.git("switch", "--quiet", "--detach", "v0.1.0")
        (self.mac.root / "VERSION").write_text("0.3.0\n")
        self.mac.commit("aside")
        self.mac.git("tag", "v0.3.0")
        self.mac.git("push", "--quiet", "--tags", "origin")
        self.mac.git("switch", "--quiet", "main")
        self.assertIn("The clone is on v0.1.0.", self.apply())

    def test_when_no_release_is_right_it_stays(self):
        self.mac.clone()
        self.mac.git("tag", "v0.2.0")
        self.mac.git("push", "--quiet", "--tags", "origin")
        self.stays("no release agrees with its own version")

    def test_a_release_from_before_the_setup_is_not_taken(self):
        text = (self.mac.root / "setup.py").read_text()
        (self.mac.root / "setup.py").unlink()
        self.mac.clone("v0.1.0")
        (self.mac.root / "setup.py").write_text(text)
        self.mac.commit("setup")
        self.mac.git("push", "--quiet", "origin", "main")
        self.stays("v0.1.0 has no setup yet")

    def test_an_edit_at_the_last_moment_stops_the_move(self):
        self.mac.clone("v0.1.0")
        head, file = self.mac.git("rev-parse", "HEAD"), self.mac.root / "setup.py"
        plant = EDITED.format(file=str(file))
        done = self.mac.apply(BOTH, plant=plant)
        self.assertEqual(done.returncode, 1, done.stdout)
        self.assertIn("the clone is not moved: the clone changed just now", done.stderr)
        self.assertEqual(self.mac.git("rev-parse", "HEAD"), head)
        self.assertEqual(self.mac.git("branch", "--show-current"), "main")
        self.assertTrue(file.read_text().endswith("# mine"))
        self.assertNotIn("clone", self.table(f"{CONFIG}/setup-receipt.json"))

    def test_a_program_that_runs_from_the_clone_stops_the_move(self):
        self.mac.clone("v0.1.0")
        head = self.mac.git("rev-parse", "HEAD")
        with (self.mac.root / ".git/factory-lock").open("a+") as lock:
            fcntl.flock(lock, fcntl.LOCK_SH)
            done = self.mac.apply(BOTH)
            self.assertEqual(done.returncode, 1, done.stdout)
            self.assertIn("runs from this checkout", done.stderr)
            self.assertEqual(self.mac.git("rev-parse", "HEAD"), head)
        self.assertIn("The clone is on v0.1.0.", self.apply())
        with (self.mac.root / ".git/factory-lock").open("a+") as lock:
            fcntl.flock(lock, fcntl.LOCK_SH)
            self.assertIn("runs from this checkout", self.undo(code=1))
            self.assertFalse(self.mac.path(CLAUDE).exists())
        self.assertIn("is on main again", self.undo())
        self.assertFalse(self.mac.path(CONFIG).exists())

    def test_a_move_that_broke_off_comes_first(self):
        self.mac.clone("v0.1.0")
        plant = "import os, checkout\ncheckout.settle = lambda *words: os._exit(9)"
        self.assertEqual(self.mac.apply(BOTH, plant=plant).returncode, 9)
        for words in (["undo"], ["apply", "--answers", self.mac.top / "answers.toml"]):
            done = self.mac.run(*words)
            self.assertEqual(done.returncode, 1)
            self.assertIn("python3 -B checkout.py finish", done.stderr)
        finish = [sys.executable, "-B", self.mac.root / "checkout.py", "finish"]
        subprocess.run(finish, check=True, capture_output=True)
        self.assertIn("is on main again", self.undo())
        self.assertEqual(self.mac.picture(), {})

    def test_a_stop_before_or_after_the_move(self):
        self.mac.clone("v0.1.0")
        head = self.mac.git("rev-parse", "HEAD")
        for plant in (
            "import os\nfrom setup_kit import clone\nclone.move = lambda here: os._exit(9)",
            AFTER,
        ):
            self.assertEqual(self.mac.apply(BOTH, plant=plant).returncode, 9)
            self.assertRegex(self.undo(), "is where it was|is on main again")
            self.assertEqual(self.mac.git("rev-parse", "HEAD"), head)
            self.assertEqual(self.mac.git("branch", "--show-current"), "main")

    def test_an_update_reaches_the_clone_after_the_move(self):
        self.mac.clone("v0.1.0")
        old = self.mac.git("rev-parse", "v0.1.0~0")
        (self.mac.root / "VERSION").write_text("0.2.0\n")
        self.mac.commit("v0.2.0")
        self.mac.git("tag", "v0.2.0")
        self.mac.git("push", "--quiet", "--tags", "origin", "main")
        self.mac.git("reset", "--quiet", "--hard", old)
        self.mac.git("tag", "--delete", "v0.2.0")
        self.mac.git("update-ref", "refs/remotes/origin/main", old)
        self.assertIn("The clone is on v0.2.0.", self.apply())
        code = "import update; print(update.follows_releases())"
        done = subprocess.run(
            [sys.executable, "-B", "-c", code],
            cwd=self.mac.root,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual((done.returncode, done.stderr), (0, ""))

    def test_undo_leaves_a_clone_that_moved_on(self):
        self.mac.clone("v0.1.0", "v0.2.0")
        self.apply()
        self.mac.git("switch", "--quiet", "--detach", "v0.1.0")
        self.assertIn("so it stays where it is", self.undo())
        self.assertEqual(self.mac.git("describe", "--tags"), "v0.1.0")


if __name__ == "__main__":
    unittest.main()
