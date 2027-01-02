"""The check for a newer release, the update after a yes, and the way back."""

import json
import re
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

import update
from stand_in import World

HERE = Path(__file__).resolve().parent
# These stand for what can go wrong at the switch. $GIT is the real git, $PPID is the update.
MOVE = 'case "$*" in *no-overwrite-ignore*) %s;; esac'
HALF = 'for last; do :; done; "$GIT" checkout -q "$last" -- loop VERSION; "$GIT" reset -q'
FULL = MOVE % (HALF + "; echo disk full >&2; exit 1")
CUT_IN_THE_MIDDLE = MOVE % (HALF + "; kill -9 $PPID; exit 1")
CUT_AFTER_THE_SWITCH = MOVE % '"$GIT" "$@"; kill -9 $PPID; exit 1'
CUT_AT_THE_RECORD = 'case "$*" in *" update-ref "*) kill -9 $PPID; exit 1;; esac'
FINISH = "python3 -B checkout.py finish"


class Update(World):
    def status(self, **more):
        code, out, error = self.call("update.py", "check", **more)
        self.assertEqual((code, error), (0, ""))
        found = json.loads(out)
        # Every status tells what runs. The tests of that are apart.
        for key in ("commit_here", "later", "changed", "on_release"):
            del found[key]
        return found

    def refused(self, *words, **more):
        """Call the update, which must refuse and leave everything as it was. Return why."""
        before = self.everything()
        code, out, error = self.call("update.py", *words, **more)
        self.assertEqual((code, out), (1, ""), error)
        self.assertEqual(self.everything(), before)
        return error

    def everything(self):
        """Return each file outside Git with its content, and where the checkout stands."""
        files = {
            path: path.read_bytes()
            for path in self.top.rglob("*")
            if path.is_file() and ".git" not in path.parts
        }
        return files, self.git("rev-parse", "HEAD"), self.git("status", "--porcelain")

    def commit_of(self, version):
        return self.git("rev-parse", f"v{version}^{{commit}}", where=self.source)

    def update(self, version):
        """Update as after a yes. It must work."""
        call = self.call("update.py", "apply", f"v{version}", self.commit_of(version))
        self.assertEqual((call[0], call[2]), (0, ""))
        return call[1]

    def refused_update(self, version, **more):
        return self.refused("apply", version, self.commit_of(version), **more)

    def version(self):
        return (self.factory / "VERSION").read_text().strip()

    def runs(self, **more):
        """Return what the check says about this checkout, and the first line of the start."""
        found = json.loads(self.call("update.py", "check", **more)[1])
        facts = found["commit_here"], found["later"], found["changed"]
        code, out, error = self.call("start.py", **more)
        self.assertEqual((code, error), (0, ""))
        return facts, out.splitlines()[0]

    def head(self):
        return self.git("rev-parse", "HEAD")

    def test_what_runs_on_the_release_and_with_changes(self):
        on_tag = (self.head(), 0, False), "Shoestring 0.1.0"
        self.assertEqual(self.runs(), on_tag)
        (self.factory / "note.txt").write_text("mine\n")
        self.assertEqual(self.runs(), on_tag)
        (self.factory / "CHANGELOG.md").write_text("mine\n")
        line = f"Shoestring 0.1.0, {self.head()[:7]}, with local changes"
        self.assertEqual(self.runs(), ((self.head(), 0, True), line))

    def test_what_runs_after_the_release(self):
        for number, words in ((1, "1 later commit"), (2, "2 later commits")):
            self.commit("Work", {f"new{number}_py": ""})
            self.git("pull", "-q", "origin", "main")
            line = f"Shoestring 0.1.0 and {words}, {self.head()[:7]}"
            self.assertEqual(self.runs(), ((self.head(), number, False), line))
        (self.factory / "CHANGELOG.md").write_text("mine\n")
        self.assertEqual(self.runs()[1], f"{line}, with local changes")

    def test_what_runs_before_the_tag_of_its_version(self):
        (self.factory / "VERSION").write_text("0.2.0\n")
        line = f"Shoestring 0.2.0, no release, {self.head()[:7]}, with local changes"
        self.assertEqual(self.runs(), ((self.head(), None, True), line))
        self.git("commit", "-q", "-a", "-m", "Version 0.2.0")
        line = f"Shoestring 0.2.0, no release, {self.head()[:7]}"
        self.assertEqual(self.runs(), ((self.head(), None, False), line))
        # The tag lies on a later commit: this one is not the release, though it holds no more.
        self.commit("Version 0.2.0", {"VERSION": "0.2.0\n"})
        self.git("tag", "v0.2.0", where=self.source)
        self.git("fetch", "-q", "--tags", "origin")
        self.git("switch", "-q", "--detach", "v0.2.0~0")
        self.assertEqual(self.runs()[1], "Shoestring 0.2.0")
        self.git("commit", "-q", "--allow-empty", "-m", "Later")
        self.git("tag", "-f", "v0.2.0")
        self.git("switch", "-q", "--detach", "HEAD~1")
        line = f"Shoestring 0.2.0, not the release, {self.head()[:7]}"
        self.assertEqual(self.runs(), ((self.head(), 0, False), line))

    def test_git_that_fails_or_is_slow_says_that_the_commit_is_unknown(self):
        unknown = (None, None, False), "Shoestring 0.1.0, commit unknown"
        self.assertEqual(self.runs(**self.fake_git("exit 1")), unknown)
        slow = self.fake_git('case "$*" in *" status "*) exec sleep 30;; esac')
        self.assertEqual(self.runs(**slow), unknown)

    def test_the_states_of_a_version(self):
        self.assertEqual(self.status(), {"status": "up-to-date", "local": "0.1.0"})
        self.commit("Work between two releases", {"new_py": ""})
        self.assertEqual(self.status()["status"], "up-to-date")
        for tag in (
            "v0.9.0-rc1",
            "v9",
            "9.9.9",
            "vx.y.z",
            "v01.2.3",
            "v1\uff12.0.0",
            "v1.2.\u0663",
        ):
            self.git("tag", tag, where=self.source)
        self.assertEqual(self.status()["status"], "up-to-date")
        self.publish("0.9.0", "One.")
        self.publish("0.10.0", "Two\nlines.")
        known = self.git("for-each-ref")
        found = {"status": "update-available", "local": "0.1.0", "remote": "0.10.0"}
        found["commit"] = self.commit_of("0.10.0")
        self.assertEqual(self.status(), found | {"changes": "Two lines. One."})
        self.assertEqual(self.git("for-each-ref"), known)
        self.assertEqual(self.git("status", "--porcelain"), "")

    def test_a_version_before_its_release_never_prompts(self):
        self.publish("0.2.0", "News.")
        (self.factory / "VERSION").write_text("0.3.0\n")
        self.assertEqual(self.status()["status"], "up-to-date")

    def test_a_dismissed_version_is_quiet_and_a_newer_one_is_not(self):
        self.publish("0.2.0", "News.")
        self.list.unlink(missing_ok=True)
        self.list.parent.rmdir()
        self.assertEqual(self.call("update.py", "dismiss", "v0.2.0")[0], 0)
        self.assertEqual([path.name for path in self.list.parent.iterdir()], ["update-dismissed"])
        self.assertEqual(self.status()["status"], "dismissed")
        self.assertNotIn("Update", self.call("start.py")[1])
        self.publish("0.3.0", "More.")
        self.assertEqual(self.status()["status"], "update-available")

    def test_no_network_is_a_status(self):
        self.publish("0.2.0", "News.")
        offline = {"status": "offline", "local": "0.1.0"}
        self.git("remote", "set-url", "origin", "https://127.0.0.1:1/none.git")
        self.assertEqual(self.status(), offline)
        self.assertEqual(self.status(PATH="/nowhere"), offline)
        self.git("remote", "remove", "origin")
        self.assertEqual(self.status(), offline)

    def slow_network(self, limits):
        """A listing takes four seconds. The last network call runs out of time."""
        clock = mock.Mock()
        clock.monotonic.return_value = 100
        seen = []
        real = subprocess.run

        def slow(command, **options):
            if "ls-remote" in command or "fetch" in command:
                seen.append(options["timeout"])
                if len(seen) == len(limits):
                    raise subprocess.TimeoutExpired(command, options["timeout"])
                clock.monotonic.return_value += 4
            return real(command, **options)

        with (
            mock.patch.object(update, "ROOT", self.factory),
            mock.patch.object(update.checkout, "ROOT", self.factory),
            mock.patch.object(update, "time", clock),
            mock.patch.object(subprocess, "run", slow),
        ):
            self.assertEqual(update.check(self.list)["status"], "offline")
        self.assertEqual(seen, limits)

    def test_a_silent_network_costs_seconds(self):
        self.slow_network([6])

    def test_two_slow_answers_share_one_limit(self):
        self.publish("0.2.0", "News.")
        self.slow_network([6, 2])

    def test_a_release_that_cannot_be_judged_is_not_offered(self):
        self.publish("0.2.0", "News.")
        broken = self.fake_git('case "$*" in *" fetch "*) exit 1;; esac')
        self.assertEqual(self.status(**broken)["status"], "offline")

    def test_only_a_release_that_agrees_and_lies_on_main_is_offered(self):
        self.git("tag", "v0.9.0", where=self.source)
        self.assertEqual(self.status()["status"], "up-to-date")
        self.publish("0.2.0", "News.")
        self.git("switch", "-q", "-c", "side", where=self.source)
        self.publish("0.8.0", "Not on main.")
        self.git("switch", "-q", "main", where=self.source)
        (self.source / "note").write_text("no commit")
        blob = self.git("hash-object", "-w", "note", where=self.source)
        self.git("tag", "v0.7.0", blob, where=self.source)
        found = self.status()
        self.assertEqual((found["remote"], found["commit"]), ("0.2.0", self.commit_of("0.2.0")))
        self.assertIn("calls itself '0.1.0'", self.refused_update("0.9.0"))
        self.assertIn("not on main of origin", self.refused_update("0.8.0"))

    def test_the_yes_is_for_one_commit(self):
        self.publish("0.2.0", "News.")
        yes = self.status()["commit"]
        self.commit("After the yes", {"start_py": "2\n"})
        self.git("tag", "-f", "v0.2.0", where=self.source)
        error = self.refused("apply", "v0.2.0", yes)
        self.assertIn(f"means the commit {self.commit_of('0.2.0')} now", error)
        self.assertIn(yes, error)
        for words in (("v0.2.0",), ("v0.2.0", yes[:12]), ("v0.2.0", "main")):
            self.assertEqual(self.call("update.py", "apply", *words)[0], 2, words)
        self.update("0.2.0")

    def test_the_text_of_a_release_is_short_and_plain(self):
        self.publish("0.2.0", "A\x1b[2Jb\x07 \u202ec " + "word " * 300)
        text = self.status()["changes"]
        self.assertEqual((text[:9], len(text), text[-1]), ("A [2Jb c ", 500, "…"))
        self.assertTrue(text.isprintable())
        out = self.call("start.py")[1]
        self.assertIn(text, out)
        self.assertTrue(out.replace("\n", "").isprintable())

    def test_a_release_says_when_other_models_do_the_work(self):
        def policy(model, read="2026-12-30", effort="low"):
            return (
                f'read = "{read}"\n[[work]]\nkind = "coding"\n[[work.candidates]]\n'
                f'vendor = "x"\nmodel = "{model}"\neffort = "{effort}"\nwhy = "read {read}"\n'
            )

        says = "It changes the delegation policy: which model does the work. "
        (self.source / "delegation").mkdir()
        for number, text, expected in (
            ("0.2.0", policy("one"), says),
            ("0.3.0", policy("one", read="2027-01-20"), ""),
            ("0.4.0", policy("two"), says),
            ("0.5.0", policy("two", effort="high"), says),
            ("0.6.0", "[broken", says),
        ):
            with self.subTest(number):
                self.publish(number, "News.", delegation__policy_toml=text)
                self.assertEqual(self.status()["changes"], f"{expected}News.")
                self.update(number)

    def test_a_folder_without_git_does_not_ask_the_repository_above(self):
        self.publish("0.2.0", "News.")
        (self.factory / ".git").rename(self.top / ".git")
        self.assertEqual(self.status()["status"], "offline")

    def test_an_update_and_the_way_back(self):
        top = self.project("large")
        self.publish("0.2.0", "News.", new_py="1\n", start_py="2\n")
        self.publish("0.3.0", "More.")
        old = self.git("rev-parse", "HEAD")
        outside = {p: b for p, b in self.everything()[0].items() if self.factory not in p.parents}
        out = self.update("0.2.0")
        self.assertEqual((self.version(), self.git("status", "--porcelain")), ("0.2.0", ""))
        self.assertEqual(self.git("rev-parse", "HEAD"), self.commit_of("0.2.0"))
        self.assertTrue((self.factory / "new.py").exists())
        self.assertIn("The factory is v0.2.0 now. It was v0.1.0\n", out)
        self.assertNotIn(f"  large: python3 -B {top}/programs/dispatch.py\n", out)
        after = {p: b for p, b in self.everything()[0].items() if self.factory not in p.parents}
        self.assertEqual(after, outside)
        code, out, error = self.call("update.py", "back")
        self.assertEqual((code, error), (0, ""))
        self.assertEqual((self.git("rev-parse", "HEAD"), self.version()), (old, "0.1.0"))
        self.assertNotIn("Start again", out)
        self.assertFalse((self.factory / "new.py").exists())
        self.assertIn("nothing to go back", self.refused("back"))

    def test_the_own_rules_of_the_person_survive_an_update_and_the_way_back(self):
        rules = self.list.with_name("own-rules.md")
        rules.write_text("1 Jan 2027: Write dates with the month as a word. Reason: no mix-up.\n")
        before = rules.read_bytes(), rules.stat().st_mtime_ns
        self.publish("0.2.0", "News.")
        self.update("0.2.0")
        self.assertEqual((rules.read_bytes(), rules.stat().st_mtime_ns), before)
        self.assertEqual(self.call("update.py", "back")[0], 0)
        self.assertEqual((rules.read_bytes(), rules.stat().st_mtime_ns), before)

    def test_two_updates_in_a_row(self):
        self.publish("0.2.0", "News.")
        self.update("0.2.0")
        self.publish("0.3.0", "More.")
        self.update("0.3.0")
        self.assertEqual(self.call("update.py", "back")[0], 0)
        self.assertEqual(self.version(), "0.2.0")

    def test_a_checkout_with_work_of_its_own_is_refused(self):
        self.publish("0.2.0", "News.")
        self.git("switch", "-q", "main")
        self.assertIn("on the branch main", self.refused_update("0.2.0"))
        self.git("switch", "-q", "--detach")
        note = self.factory / "note.txt"
        note.write_text("mine\n")
        self.assertIn("local changes:\n?? note.txt", self.refused_update("0.2.0"))
        self.git("add", "note.txt")
        self.git("commit", "-q", "-m", "mine")
        self.assertIn("1 commits that no remote", self.refused_update("0.2.0"))
        self.git("switch", "-q", "--detach", "v0.1.0")
        (self.factory / "VERSION").write_text("0.0.1\n")
        self.assertIn("local changes", self.refused("back"))

    def test_check_blocks_a_branch_or_an_edit_before_offering_an_update(self):
        self.publish("0.2.0", "News.")
        self.git("switch", "-c", "own")
        found = self.status()
        self.assertEqual(found["status"], "blocked")
        self.assertIn("on the branch own", found["why"])
        self.git("switch", "--detach")
        (self.factory / "note.txt").write_text("mine\n")
        found = self.status()
        self.assertEqual(found["status"], "blocked")
        self.assertIn("local changes", found["why"])

    def test_only_a_newer_release_that_exists_and_agrees_is_taken(self):
        self.assertIn("not newer", self.refused_update("0.1.0"))
        self.assertIn("no release v0.2.0", self.refused("apply", "v0.2.0", "a" * 40))
        for words in (("apply",), ("apply", "main"), ("check", "v0.2.0"), ("dismiss", "v1")):
            self.assertEqual(self.call("update.py", *words)[0], 2, words)

    def test_the_new_version_judges_the_settings_of_every_project(self):
        self.project("large")
        small = self.project("small")
        text = (HERE / "factory_settings.py").read_text()
        old = 'WATCH_DOT = {\n    "dot": {'
        self.assertIn(old, text)
        files = {"factory_settings_py": text.replace(old, old + '"asks": str, ')}
        self.publish("0.2.0", "News.", **files)
        with (self.top / "large/project.toml").open("a") as out:
            out.write('asks = "now"\n')
        why = self.refused_update("0.2.0")
        self.assertIn("v0.2.0 does not take the settings", why)
        self.assertRegex(why, r"small: watch-dot\.py: .*missing key: dot\.asks")
        self.assertNotIn("large", why)
        with (small / "project.toml").open("a") as out:
            out.write('asks = "now"\n')
        self.update("0.2.0")

    def test_tables_of_the_pulse_and_the_door_are_judged_too(self):
        top = self.project("large")
        text = (top / "project.toml").read_text()
        self.assertEqual(self.call("update.py", "settings")[0], 0)
        for more, why in (("lanes = []\n", "missing key: threads"), ("[door]\n", "door.words")):
            (top / "project.toml").write_text(more + text)
            self.assertIn(why, self.refused("settings"))

    def test_a_program_that_the_new_version_does_not_have(self):
        self.project("large")
        self.publish("0.2.0", "News.", **{"loop__watch-dot_py": None})
        self.assertIn("large: this version has no loop/watch-dot.py", self.refused_update("0.2.0"))

    def test_a_broken_project_stops_the_update(self):
        self.project("large")
        (self.project("small") / "project.toml").unlink()
        self.publish("0.2.0", "News.")
        self.assertIn("small: cannot read the settings", self.refused_update("0.2.0"))

    def test_check_waits_for_a_live_program(self):
        self.begin(self.project("shop"))
        self.publish("0.2.0", "News.")
        found = self.status()
        self.assertEqual(found["status"], "blocked")
        self.assertEqual(found["remote"], "0.2.0")
        self.assertEqual(found["commit"], self.commit_of("0.2.0"))
        self.assertEqual(found["changes"], "News.")
        self.assertIn("shop", found["why"])

    def test_a_dismissed_release_stays_quiet_while_a_program_lives(self):
        self.publish("0.2.0", "News.")
        self.assertEqual(self.call("update.py", "dismiss", "v0.2.0")[0], 0)
        self.begin(self.project("shop"))
        self.assertEqual(self.status()["status"], "dismissed")
        self.assertNotIn("v0.2.0", self.call("start.py")[1])

    def test_a_live_program_of_any_project_refuses_the_update_and_lives_on(self):
        self.project("large")
        small = self.project("small")
        child = self.begin(small)
        self.publish("0.2.0", "News.")
        why = self.refused_update("0.2.0")
        self.assertIn(f"small: dispatch.py, process {child.pid}\n", why)
        stop = f"python3 -B {self.factory}/loop/rounds.py --settings {small}/project.toml stop"
        self.assertIn(stop, why)
        self.assertNotIn("large", why)
        self.assertIsNone(child.poll())
        child.kill()
        child.wait()
        self.update("0.2.0")
        self.begin(small)
        self.assertIn("small: dispatch.py", self.refused("back"))

    def test_only_the_first_project_does_not_fit(self):
        self.project("large")
        self.project("small")
        with (self.top / "large/project.toml").open("a") as out:
            out.write("[door]\n")
        self.publish("0.2.0", "News.")
        self.assertIn("large: missing key: door.words", self.refused_update("0.2.0"))

    def test_the_new_version_judges_in_a_folder_of_its_own(self):
        self.project("large")
        text = (HERE / "loop/watch-dot.py").read_text()
        mark = "from pathlib import Path\n"
        self.assertIn(mark, text)
        writes = text.replace(mark, f'{mark}Path("left-behind").touch()\n', 1)
        self.publish("0.2.0", "News.", **{"loop__watch-dot_py": writes})
        self.update("0.2.0")
        self.assertEqual(list(self.top.rglob("left-behind")), [])

    def both_ways(self):
        """Give the call of an update and of the way back, with the old and the new version."""
        yield ("apply", "v0.2.0", self.commit_of("0.2.0")), "0.1.0", "0.2.0"
        yield ("back",), "0.2.0", "0.1.0"

    def cut_off(self, words, text):
        """Kill the update at a place, and return what the next session is told."""
        code = self.call("update.py", *words, **self.fake_git(text))[0]
        self.assertEqual(code, -9)
        said = {self.refused("check"), self.refused("back")}
        for program in (("start.py",), ("start.py", "large"), ("start.py", "--json")):
            code, out, error = self.call(*program)
            self.assertEqual((code, out), (1, ""))
            said.add(error)
        self.assertEqual(len(said), 1, said)
        return said.pop()

    def finish(self):
        code, out, error = self.call("checkout.py", "finish")
        self.assertEqual((code, error), (0, ""))
        self.assertEqual(self.git("status", "--porcelain"), "")
        return out

    def test_an_end_in_the_middle_of_the_switch_is_told_and_finished(self):
        self.publish("0.2.0", "News.", loop__new_py="1\n")
        for words, old, new in self.both_ways():
            with self.subTest(words[0]):
                said = self.cut_off(words, CUT_IN_THE_MIDDLE)
                self.assertIn(f"the move from v{old} to v{new} broke off. 3 files differ. ", said)
                ready = "2, at v0.1.0: 1" if new == "0.2.0" else "1, at v0.2.0: 2"
                self.assertIn(f"At v{new}: {ready}, at neither: 0, missing: 0. ", said)
                self.assertTrue(said.endswith(f"Finish the move: {FINISH}\n"), said)
                self.assertEqual(self.finish(), f"The factory is v{new} now\n")
                self.assertEqual(self.version(), new)
                self.assertEqual((self.factory / "loop/new.py").exists(), new == "0.2.0")
                self.assertEqual(self.status()["local"], new)
        self.assertIn("nothing to go back", self.refused("back"))

    def test_a_file_that_the_new_version_does_not_have_counts_as_moved(self):
        self.publish("0.2.0", "News.", loop__new_py="1\n")
        self.update("0.2.0")
        said = self.cut_off(("back",), MOVE % "rm loop/new.py; kill -9 $PPID; exit 1")
        self.assertIn("At v0.1.0: 1, at v0.2.0: 2, at neither: 0, missing: 0. ", said)
        self.finish()
        self.assertFalse((self.factory / "loop/new.py").exists())

    def test_an_end_before_the_record_is_told_and_finished(self):
        self.publish("0.2.0", "News.", loop__new_py="1\n")
        for text in (CUT_AFTER_THE_SWITCH, CUT_AT_THE_RECORD):
            for words, _, new in self.both_ways():
                with self.subTest(text, way=words[0]):
                    said = self.cut_off(words, text)
                    self.assertIn(f"Every file is at v{new}, only the record is open", said)
                    self.assertEqual(self.finish(), f"The factory is v{new} now\n")
        self.assertIn("nothing to go back", self.refused("back"))

    def test_git_that_was_killed_leaves_half_a_file_and_its_lock(self):
        self.publish("0.2.0", "News.", loop__new_py="1\n")
        half = MOVE % (
            'for last; do :; done; "$GIT" checkout -q "$last" -- VERSION; "$GIT" reset -q; '
            "printf hal > CHANGELOG.md; mkdir -p loop; : > .git/index.lock; kill -9 $PPID; exit 1"
        )
        said = self.cut_off(("apply", "v0.2.0", self.commit_of("0.2.0")), half)
        self.assertIn("at neither: 1, missing: 0", said)
        self.assertIn("half a file: CHANGELOG.md. Look at each", said)
        self.assertIn(f"rm {self.factory}/.git/index.lock && {FINISH}", said)
        self.assertEqual(self.call("checkout.py", "finish")[::2], (1, said))
        (self.factory / ".git/index.lock").unlink()
        self.assertEqual(self.call("checkout.py", "finish")[0], 1)
        (self.factory / "CHANGELOG.md").rename(self.top / "looked-at")
        self.assertIn("at neither: 0, missing: 1", self.refused("check"))
        self.finish()
        self.assertEqual(self.version(), "0.2.0")

    def test_an_edit_after_a_move_that_broke_off_is_kept(self):
        self.publish("0.2.0", "News.", loop__new_py="1\n")
        self.cut_off(("apply", "v0.2.0", self.commit_of("0.2.0")), CUT_IN_THE_MIDDLE)
        for name in ("CHANGELOG.md", "loop/new.py"):
            with self.subTest(name):
                file = self.factory / name
                text = file.read_text()
                file.write_text("mine\n")
                code, _, error = self.call("checkout.py", "finish")
                self.assertEqual((code, file.read_text()), (1, "mine\n"))
                self.assertIn(f"half a file: {name}.", error)
                file.write_text(text)
        self.finish()

    def test_a_checkout_that_somebody_moved_since_stays(self):
        self.publish("0.2.0", "News.")
        self.publish("0.3.0", "More.")
        self.cut_off(("apply", "v0.2.0", self.commit_of("0.2.0")), CUT_AFTER_THE_SWITCH)
        self.git("switch", "-q", "--detach", "origin/main")
        self.assertIn("Somebody moved the checkout", self.refused("check"))
        self.assertIn("The checkout stays", self.finish())
        self.assertEqual(self.status()["local"], "0.3.0")
        self.assertEqual(self.call("checkout.py", "finish")[0], 1)

    def test_a_failure_of_git_in_the_middle_tells_the_same(self):
        self.publish("0.2.0", "News.", loop__new_py="1\n")
        code, _, error = self.call(
            "update.py", "apply", "v0.2.0", self.commit_of("0.2.0"), **self.fake_git(FULL)
        )
        self.assertEqual(code, 1)
        self.assertIn("REFUSED: git switch: disk full. So the move from v0.1.0 to v0.2.0", error)
        self.assertIn(FINISH, error)
        self.finish()

    def test_an_edit_just_before_the_switch_is_kept_and_nothing_moves(self):
        self.publish("0.2.0", "News.", loop__new_py="1\n")
        edit = self.fake_git(MOVE % "echo mine > CHANGELOG.md")
        log = self.factory / "CHANGELOG.md"
        for words, old, _ in self.both_ways():
            with self.subTest(words[0]):
                head, text = self.git("rev-parse", "HEAD"), log.read_text()
                code, out, error = self.call("update.py", *words, **edit)
                self.assertEqual((code, out), (1, ""))
                self.assertIn("git refused, and nothing moved: git switch: ", error)
                self.assertEqual((log.read_text(), self.version()), ("mine\n", old))
                self.assertEqual(self.git("rev-parse", "HEAD"), head)
                self.assertEqual(self.git("status", "--porcelain"), "M CHANGELOG.md")
                self.assertEqual(self.status()["local"], old, "no move is open")
                log.write_text(text)
                self.assertEqual(self.call("update.py", *words)[0], 0)

    def test_a_program_that_starts_during_the_update_is_refused(self):
        top = self.project("large")
        self.publish("0.2.0", "News.", loop__new_py="1\n")
        script, said = self.holder(top), self.top / "said"
        during = self.fake_git(MOVE % f"{sys.executable} -B {script} 2> {said}; echo $? >> {said}")
        for words, _, new in self.both_ways():
            with self.subTest(words[0]):
                self.assertEqual(self.call("update.py", *words, **during)[0], 0)
                self.assertEqual(self.version(), new)
                self.assertRegex(said.read_text(), r"\AThe factory is being updated now\..*\n1\n\Z")
                self.assertFalse((top / "state/began").exists())
        self.begin_holder(top)

    def test_a_program_does_not_start_in_half_a_move(self):
        top = self.project("large")
        self.publish("0.2.0", "News.")
        self.cut_off(("apply", "v0.2.0", self.commit_of("0.2.0")), CUT_IN_THE_MIDDLE)
        command = [sys.executable, "-B", self.holder(top)]
        done = subprocess.run(command, capture_output=True, text=True, check=False)
        self.assertEqual(done.returncode, 1)
        self.assertIn("An update of the factory broke off", done.stderr)
        self.finish()
        self.begin_holder(top)

    def test_a_program_that_holds_the_checkout_refuses_the_update(self):
        top = self.project("large")
        self.publish("0.2.0", "News.")
        child = self.begin_holder(top)
        self.assertIn(f"large: dispatch.py, process {child.pid}\n", self.refused_update("0.2.0"))
        child.kill()
        child.wait()
        self.update("0.2.0")
        (top / "state/began").unlink()
        self.begin_holder(top, "unknown.py")
        code, out, error = self.call("update.py", "back")
        self.assertEqual((code, out, self.version()), (1, "", "0.2.0"))
        self.assertIn("in no project of the list", error)

    def test_two_programs_share_the_checkout(self):
        self.begin_holder(self.project("large"))
        self.begin_holder(self.project("small"))

    def test_the_lock_of_a_linked_worktree(self):
        clone, self.factory = self.factory, self.top / "linked"
        self.git("worktree", "add", "-q", "--detach", self.factory, where=clone)
        top = self.project("large")
        self.publish("0.2.0", "News.")
        self.begin_holder(top, "unknown.py")
        words = ("apply", "v0.2.0", self.commit_of("0.2.0"))
        code, out, error = self.call("update.py", *words)
        self.assertEqual((code, out, self.version()), (1, "", "0.1.0"))
        self.assertIn("in no project of the list", error)

    def test_a_way_back_to_where_the_checkout_stands_says_so(self):
        self.git("update-ref", "refs/factory/before", "HEAD")
        self.assertIn("is back at v0.1.0 already", self.refused("back"))

    def test_an_ignored_file_of_the_user_is_never_overwritten(self):
        (self.source / ".gitignore").write_text("__pycache__/\n")
        self.publish("0.2.0", "News.")
        (self.source / "mine.txt").write_text("of the factory\n")
        self.publish("0.3.0", "News.")
        mine = self.factory / "mine.txt"
        mine.write_text("of the user\n")
        self.assertIn("mine.txt", self.refused_update("0.3.0"))
        self.assertEqual(mine.read_text(), "of the user\n")

    def test_the_workflow_refuses_a_tag_that_does_not_agree(self):
        self.assertEqual(self.call("update.py", "release", "v0.1.0")[0], 0)
        self.assertIn("VERSION says 0.1.0", self.refused("release", "v0.2.0"))
        self.assertEqual(self.call("update.py", "release", "v0.1")[0], 2)
        (self.factory / "VERSION").write_text("0.1.1\n")
        self.assertIn("no part for 0.1.1", self.refused("release", "v0.1.1"))
        self.git("commit", "-q", "-a", "-m", "beside main")
        (self.factory / "CHANGELOG.md").write_text("## 0.1.1\n\nNews.\n")
        self.assertIn("not on main", self.refused("release", "v0.1.1"))


class Repository(unittest.TestCase):
    def test_the_version_has_its_part_in_the_changelog(self):
        version = (HERE / "VERSION").read_text()
        self.assertRegex(version, r"\A\d+\.\d+\.\d+\n\Z")
        text = (HERE / "CHANGELOG.md").read_text()
        self.assertEqual(re.findall(r"(?m)^## (\S+)", text)[0], version.strip())


if __name__ == "__main__":
    unittest.main()
