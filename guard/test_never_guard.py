"""The rules of the guard, for made-up projects and with a stand-in for T3 Code."""

import json
import os
import subprocess
import sys
import time
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import never_guard
import projects
from projects import Own, Project, Projects

from loop.git_for_tests import INIT

TREES = "/trees"
LEAD, SECOND_LEAD, FACTORY = "/work/large", "/work/small", "/work/factory"
OURS = f"{TREES}/large/codex-job-7-work-0123456789abcdef"
OTHER = f"{TREES}/large/codex-job-8-more-fedcba9876543210"
SPARE = f"{TREES}/large/codex-job-7-second"
THEIRS = f"{TREES}/small/codex-job-7-theirs-0123456789abcdef"
BUILDER = f"{TREES}/factory/guard-0123456789abcdef"
STATE = f"{LEAD}/.lake/state"
AWAY = "/state/small"
PAD = "/private/tmp/tool/-trees-large-codex-job-7-work-0123456789abcdef/s/scratchpad"
OWN = {
    "large.toml": Own(LEAD, STATE, "", r"job-(\d+)"),
    "small.toml": Own(SECOND_LEAD, AWAY, "", r"job-(\d+)"),
}


class Sample(Project):
    """A project whose settings lie in OWN."""

    @property
    def own(self):
        return OWN.get(self.settings, Own())


def world(sound=True):
    found = [
        Sample(Path(LEAD), "large.toml"),
        Sample(Path(SECOND_LEAD), "small.toml"),
        Sample(Path("/work/plain")),
    ]
    return Projects(found, Path(FACTORY), Path(TREES), sound)


def judge(command, folder=OURS, ask=lambda asked: "", known=None):
    return never_guard.judge(command, folder, known or world(), ask)


def rules(command, folder=OURS, known=None):
    return [rule for rule, *_ in judge(command, folder, known=known)[0]]


class Rules(unittest.TestCase):
    def all_give(self, rule, commands, folder=OURS):
        for command in commands:
            with self.subTest(command, folder=folder):
                self.assertEqual(rules(command, folder), [rule] if rule else [])

    def test_pkill(self):
        self.all_give(
            "pkill",
            (
                "pkill -f lake",
                "cd x && pkill node",
                "sleep 1; sudo pkill x",
                "echo $(pkill x)",
                'echo "a $(pkill x)"',
                "if true; then pkill x; fi",
                "/usr/bin/pkill x",
                "(pkill x)",
                "A=1 pkill x",
                "ls | xargs pkill",
                "cat > a <<'E'\ntext\nE\npkill x",
                "cat <<A <<B\na\nA\nb\nB\npkill x",
                "echo 'a' # b\npkill x",
            ),
        )
        self.all_give("killall", ("killall node", "true || killall node"))

    def test_text_is_no_command(self):
        self.all_give(
            "",
            (
                "echo 'pkill x'",
                "echo 'a; pkill x'",
                'grep -rn "pkill\\|killall" .',
                'git commit -m "Never pkill; killall is refused\nrm -rf /*"',
                "cat > a.md <<'E'\npkill x\nrm -rf /*\nE",
                "cat <<-E\n\tpkill x\n\tE\necho a",
                "rg pkill briefs",
                "# pkill x\nls",
                "echo a#b",
                "man pkill",
                "pgrep -f x",
                "ps | grep '[p]kill'",
                "python3 - <<'E' > out.txt\nrun('pkill')\nE",
                "case $a in pkill) ls;; esac",
                r"echo \"; ls",
                "git rm -r docs/*",
            ),
        )

    def test_wildcard(self):
        self.all_give(
            "rm wildcard",
            (
                "rm -rf /tmp/*393*",
                "rm -r /tmp/7*",
                "rm -Rf ~/.cache/*",
                "rm -fr docs/*",
                "rm --recursive *",
                f"rm -rf {OTHER}/build/*",
                "cd /tmp && rm -rf x*",
                'for d in /tmp/x-*; do rm -rf "$d"; done',
                "rm -rf ../*/build",
                "S=$(ls -d /tmp/*/pad); rm -rf $S/*",
                "find . | xargs rm -rf /tmp/a?",
                "D=/tmp/x; rm -rf ${D}*",
            ),
        )
        self.all_give(
            "rm wildcard", ("rm -rf .lake/*", "rm -rf .lake/state/*", "rm -rf .lake/queue/*"), LEAD
        )
        self.all_give(
            "",
            (
                "rm -rf build/experiments/7/logs*",
                "rm -rf .lake/build/*",
                "X=$PWD/build/experiments/7; rm -rf $X/*.json",
                f"rm -rf {PAD}/*",
                f"rm -rf {SPARE}/build/tmp*",
                "rm -f *.log",
                'rm -rf "/tmp/a b"',
                "ls /tmp/* && rm -rf build/x",
                "rm -rf runtime/target/debug/a*",
            ),
        )
        self.all_give(
            "",
            (f"rm -rf {OTHER[:-16]}*/runtime/target", "rm -rf __pycache__/heavy.*"),
            LEAD,
        )
        self.all_give("rm wildcard", (f"rm -rf {OTHER[:-16]}*/docs",), LEAD)

    def test_a_wildcard_never_reaches_the_state_of_a_project(self):
        OWN["plain.toml"] = Own("/work/plain", "/work/plain/build/state", "", "")
        self.addCleanup(OWN.pop, "plain.toml")
        found = [Sample(Path("/work/plain"), "plain.toml")]
        known = Projects(found, Path(FACTORY), Path(TREES))
        for command, wanted in (
            ("rm -rf build/state/*", ["rm wildcard"]),
            ("rm -rf build/state/logs/*", ["rm wildcard"]),
            ("rm -rf build/*", ["rm wildcard"]),
            ("rm -rf build/other/*", []),
        ):
            with self.subTest(command):
                self.assertEqual(rules(command, "/work/plain", known), wanted)

    def test_empty_variable(self):
        self.all_give(
            "rm variable",
            (
                'rm -rf "$NOWHERE_SET"',
                "rm -rf $NOWHERE_SET/",
                "rm -rf ${NOWHERE_SET}",
                'rm -rf ""',
                "D=$(cat kept); rm -rf $D",
                'rm -rf "$1"',
                "D=; rm -rf $D",
                'while read -r d; do rm -rf "$d"; done < list',
            ),
        )
        self.all_give("rm outside", ("rm -rf $NOWHERE_SET/sub",))
        self.all_give(
            "",
            (
                'D=$(mktemp -d); cd $D; rm -rf "$D"',
                'rm -rf "${D:?}"',
                "D=build/x; rm -rf $D",
                "for n in 1 2; do rm -rf build/w$n; done",
                'S=$(cat kept); case $S in $PWD/*) rm -rf "$S";; esac',
                'D=$(cat kept); [ -n "$D" ] && rm -rf "$D"',
                "S=$(ls -d pad); rm -rf $S/r1",
                'rm -rf "$(git rev-parse --show-toplevel)/build"',
                'while read -r d; do rm -rf "$d/out"; done < list',
            ),
        )

    def test_outside(self):
        self.all_give(
            "rm outside",
            (
                "rm -rf ~/.cache/x",
                "rm -rf /",
                "rm -rf /tmp",
                "rm -rf .",
                "rm -rf ..",
                f"rm -rf {OTHER}",
                f"rm -rf {OTHER}/build",
                f"cd {OTHER} && rm -rf build/x",
                f"rm -rf {LEAD}/.lake/build",
                f"rm -rf {STATE}/8",
                f"rm -rf {STATE}/77",
                "(cd build); rm -rf ../x",
                f"rm -rf {OURS}-more-0123456789abcdef/build",
            ),
        )
        self.all_give(
            "rm outside", (f"rm -rf {OTHER}", f"rm -rf {OTHER}/docs", "rm -rf /tools/skills"), LEAD
        )
        self.all_give(
            "",
            (
                "rm -rf .lake",
                "rm -r build/experiments/x 2>/dev/null",
                "rm -rf docs/old",
                "rm -rf /tmp/own-7",
                f"rm -rf {STATE}/7",
                f"rm -rf {STATE}/7-run/logs",
                f"rm -rf {LEAD}/tools/__pycache__",
                f"cd {SPARE}; rm -rf .scratch",
                "cd build && rm -rf ../out",
                "(cd ~/x && ls); rm -rf out",
                "rm -f ~/.cache/a.txt",
                "(cd build && rm -rf a) && rm -rf b",
                "x=$(cd /tmp && pwd); rm -rf out",
                "cd $(cat where)/em; rm -rf out",
            ),
        )
        self.all_give("", (f"rm -rf {OTHER}/.lake/build", "rm -rf .lake/state/old"), LEAD)

    def test_a_build_beside_the_queue_is_only_counted(self):
        command = "lake build A && (cd runtime && cargo test); cargo secretname; lake --version"
        self.assertEqual(judge(command), ([], ["bare lake build", "bare cargo test", "bare cargo"]))
        for command in (
            "python3 heavy.py lake build",
            "python3 heavy.py bash -c 'cargo test'",
            "echo cargo test",
        ):
            self.assertEqual(judge(command), ([], []), command)

    def test_strange_text_ends(self):
        for command in (
            "", "'", '"', "$(", "`", "<<E", "((", "rm -rf", "cd", "for", "a\\", "${", '"$(`', "$((",
            ")" * 50, "case", "find", "rmdir",
        ):  # fmt: skip
            judge(command)


class ManyProjects(unittest.TestCase):
    """Each project has the same guard, and none reaches into another one."""

    def test_each_project_is_protected(self):
        for folder in (OURS, LEAD, f"{LEAD}/.lake", THEIRS, SECOND_LEAD, BUILDER, FACTORY):
            for command, rule in (
                ("pkill x", "pkill"),
                ("rm -rf /tmp/a*", "rm wildcard"),
                ("rm -rf ~/x", "rm outside"),
            ):
                with self.subTest(command, folder=folder):
                    self.assertEqual(rules(command, folder), [rule])

    def test_what_belongs_to_no_project_is_free(self):
        command = "pkill x; rm -rf /*; cargo build; git worktree remove ../a"
        for folder in (
            "/work/other",
            "/work",
            "/work/large-site",
            f"{TREES}/other/a",
            f"{TREES}/large",
            TREES,
            "/tmp",
        ):
            self.assertEqual(judge(command, folder), ([], []), folder)

    def test_a_worker_deletes_nothing_of_another_project(self):
        for place in (THEIRS, SECOND_LEAD, FACTORY, BUILDER, f"{TREES}/other/a"):
            for command in (
                f"rm {place}/a.txt",
                f"rm -f {place}/*.log",
                f"cd {place} && rm a.txt",
                f"D={place}; rm -f $D/a",
                f"rmdir {place}/a",
                f"unlink {place}/a",
                f"trash {place}/a",
                f"find {place} -name x -delete",
                f"cd {place} && find -delete",
                f"find {place}/a -exec rm {{}} +",
                f"git worktree remove {place}/a",
                f"git -C {place} worktree remove ./a",
            ):
                with self.subTest(command):
                    self.assertEqual(rules(command), ["other project"])
            for command in (f"rm -rf {place}/build", f"rm -rf {place}/x/__pycache__"):
                with self.subTest(command):
                    self.assertEqual(rules(command), ["rm outside"])
        for command in (
            f"rm {LEAD}/a.txt",
            f"rm {OTHER}/a.txt",
            "rm a.txt",
            f"cat {THEIRS}/a.txt",
            f"find {THEIRS} -name x",
            f"find {THEIRS} -name rm",
            f"find {THEIRS} -exec grep x {{}} +",
            f"cp {THEIRS}/a .; rm a",
            "rm -f $(cat kept)",
        ):
            with self.subTest(command):
                self.assertEqual(rules(command), [])

    def test_the_reports_of_another_project_are_not_its_own(self):
        self.assertEqual(rules(f"rm -rf {AWAY}/7", THEIRS), [])
        self.assertEqual(rules(f"rm -rf {AWAY}/8", THEIRS), ["rm outside"])
        self.assertEqual(rules(f"rm -rf {AWAY}/7", OURS), ["rm outside"])
        self.assertEqual(rules(f"rm -rf {STATE}/7", THEIRS), ["rm outside"])
        self.assertEqual(rules(f"rm -rf {AWAY}/old", SECOND_LEAD), [])
        self.assertEqual(rules(f"rm -rf {AWAY}", SECOND_LEAD), ["rm outside"])
        self.assertEqual(rules(f"rm -rf {AWAY}/old", LEAD), ["rm outside"])

    def test_who_leads_cleans_its_project_and_the_factory(self):
        both, theirs = f"rm -rf {FACTORY}/x/__pycache__", f"rm -rf {THEIRS}/build"
        self.assertEqual((rules(both, LEAD), rules(theirs, LEAD)), ([], ["rm outside"]))
        self.assertEqual((rules(both, FACTORY), rules(theirs, FACTORY)), ([], []))
        self.assertEqual(rules(f"rm {THEIRS}/a", FACTORY), [])
        self.assertEqual(rules(theirs, BUILDER), ["rm outside"])
        self.assertEqual(rules(f"rm -rf {THEIRS[:-16]}*/build", FACTORY), [])
        self.assertEqual(rules(f"rm -rf {THEIRS[:-16]}*/build", LEAD), ["rm wildcard"])

    def test_a_project_inside_another_is_its_own(self):
        found = [Sample(Path(LEAD), "large.toml"), Sample(Path(f"{LEAD}/part"))]
        known = Projects(found, Path(FACTORY), Path(TREES))
        self.assertEqual(rules(f"rm -rf {LEAD}/part/build", LEAD, known), ["rm outside"])
        self.assertEqual(rules("rm -rf build", f"{LEAD}/part", known), [])
        self.assertEqual(rules("rm -rf ../build", f"{LEAD}/part", known), ["rm outside"])

    def test_without_a_sound_list(self):
        """Programs of others are safe in each worktree. A known project keeps every rule."""
        known = world(sound=False)
        stray = f"{TREES}/other/a"
        self.assertEqual(rules("pkill x", f"{stray}/deep", known), ["pkill"])
        self.assertEqual(rules("killall x", stray, known), ["killall"])
        free = "rm -rf ~/x /tmp/a*; rmdir a; find . -delete; git worktree remove ../b; cargo test"
        self.assertEqual(judge(free, stray, known=known), ([], []))
        self.assertEqual(rules("rm -rf ~/x", OURS, known), ["rm outside"])
        self.assertEqual(rules(f"rm {stray}/x", OURS, known), ["other project"])
        for folder in ("/work/other", f"{TREES}/other", "/tmp"):
            self.assertEqual(rules("pkill x", folder, known), [], folder)


class Worktrees(unittest.TestCase):
    def asked(self, command, folder=LEAD, answer="the thread 'A' still works in this folder"):
        seen = {}
        refused, _ = judge(command, folder, lambda asked: seen.update(asked) or answer)
        return {str(checkout): folders for checkout, folders in seen.items()}, refused

    def test_a_busy_thread_keeps_its_worktree(self):
        name = os.path.basename(OTHER)
        reason = "the thread 'A' still works in this folder"
        for command, folder in (
            (f"git worktree remove {OTHER}", LEAD),
            (f"git worktree remove --force {OTHER}/", LEAD),
            (f"cd {TREES}/large && git -C x worktree remove -f ../{name}", LEAD),
            (f"D={OTHER}; git branch; git worktree remove $D && git branch -D x", LEAD),
            (f"git -c a.b=c -C {LEAD} worktree remove '{OTHER}'", OURS),
            (f"git worktree remove {name}", LEAD),
            (f"(cd x; sudo git worktree remove {OTHER})", LEAD),
            (f"S=$(ls -d pad); git worktree remove $S/{name}", LEAD),
            (f"git worktree remove /trees/*/{name}", LEAD),
            (f"git worktree remove {OTHER}", FACTORY),
        ):
            with self.subTest(command):
                seen, refused = self.asked(command, folder)
                self.assertEqual(seen, {LEAD: [OTHER]})
                self.assertEqual(refused, [("worktree busy", reason, never_guard.ENDED)])
                self.assertEqual(self.asked(command, folder, "")[1], [])

    def test_each_project_is_asked_about_its_own(self):
        command = f"for d in {OTHER} {THEIRS} {SPARE}; do git worktree remove $d; done"
        wanted = {LEAD: [OTHER, SPARE], SECOND_LEAD: [THEIRS]}
        self.assertEqual(self.asked(command, FACTORY)[0], wanted)

    def test_what_removes_no_worktree(self):
        for command in (
            "git worktree list",
            "git worktree prune",
            f"git worktree add {OTHER}",
            f"echo 'git worktree remove {OTHER}'",
            f"git commit -m 'worktree remove {OTHER}'",
            f"git log worktree remove {OTHER}",
        ):
            self.assertEqual(self.asked(command), ({}, []), command)

    def test_a_worktree_without_a_name(self):
        for command in (
            'git worktree remove "$1"',
            "git worktree remove $NOWHERE_SET",
            "git worktree remove ../codex-*",
            "cat a | while read -r d; do git worktree remove $d; done",
        ):
            seen, refused = self.asked(command)
            self.assertEqual((seen, [row[0] for row in refused]), ({}, ["worktree unknown"]))


T3 = """#!/bin/sh
echo "$PWD $*" >> "{top}/calls"
[ ! -e "{top}/slow" ] || sleep 4
[ ! -e "{top}/broken" ] || exit 1
[ "$2" = list ] && exec cat "$PWD/threads.json"
exec cat "$PWD/$3.json"
"""


class Machine(unittest.TestCase):
    """Real folders, a list, and a stand-in for T3 Code. The guard runs as the hook does."""

    def setUp(self):
        held = TemporaryDirectory()
        self.addCleanup(held.cleanup)
        self.top = Path(held.name).resolve()
        self.home, self.trees = self.top / "home", self.top / "home/.t3/worktrees"
        # A surrounding build queue points at its own machine. Every hook here uses this home.
        self.environment = os.environ | {"HOME": str(self.home)}
        self.environment.pop(projects.VARIABLE, None)
        self.list = self.home / ".config/shoestring-factory/machine.toml"
        self.default_log = self.list.parent / "refusals.log"
        self.list.parent.mkdir(parents=True)
        self.code = self.top / "factory"
        for file in ("guard/never_guard.py", "guard/projects.py"):
            self.copy(file)
        self.copy("delegation/shell_words.py")
        self.copy("factory_settings.py")
        self.copy("safe_write.py")
        self.copy("loop/busy-folder.py")
        (self.code / ".git").mkdir()
        (self.top / "bin").mkdir()
        (self.top / "bin/t3").write_text(T3.format(top=self.top))
        (self.top / "bin/t3").chmod(0o755)
        self.a, self.b = self.project("a/app"), self.project("b/tool")
        self.write_list("a/app", "b/tool")

    def copy(self, file):
        there = self.code / file
        there.parent.mkdir(parents=True, exist_ok=True)
        there.write_bytes((projects.ROOT / file).read_bytes())

    def project(self, name):
        """Make a checkout with settings and one worktree of a thread. Return that worktree."""
        checkout = self.top / name
        tree = self.trees / checkout.name / f"job-7-{'0' * 15}{len(name)}"
        (checkout / ".git").mkdir(parents=True)
        self.link(checkout, tree)
        (checkout / "threads.json").write_text("[]")
        (checkout / "own.toml").write_text(
            f'checkout = "{checkout}"\n[paths]\nfolder = "{checkout}/state"\n'
            f"refusals = \"{checkout}/refusals.log\"\n[merge]\nbranch = 'job-(\\d+)'\n"
        )
        return tree

    def link(self, checkout, tree, relative=False):
        """Make a worktree of a checkout with the two files by which git knows it."""
        entry = checkout / ".git/worktrees" / tree.name
        entry.mkdir(parents=True)
        tree.mkdir(parents=True)
        there, back = entry, tree / ".git"
        if relative:
            there, back = os.path.relpath(entry, tree), os.path.relpath(back, entry)
        (tree / ".git").write_text(f"gitdir: {there}\n")
        (entry / "gitdir").write_text(f"{back}\n")
        return tree

    def write_list(self, *names):
        rows = [
            f'[[projects]]\nname = "{name}"\ncheckout = "{self.top / name}"\nslots = 1\n'
            f'settings = "{self.top / name}/own.toml"\n'
            for name in names
        ]
        self.list.write_text("\n".join(rows))

    def threads(self, name, *rows):
        """Let T3 Code tell threads: id, status, whether it waits for a task, and its folder."""
        checkout, listed = self.top / name, []
        for thread, status, tasks, folder in rows:
            row = {"threadId": thread, "title": f"T {thread}", "status": status}
            listed.append(row | {"pendingBackgroundTasks": tasks})
            said = {"thread": {"worktreePath": folder and str(folder)}}
            (checkout / f"{thread}.json").write_text(json.dumps(said))
        (checkout / "threads.json").write_text(json.dumps(listed))

    def ask(self, command, folder, **more):
        path = f"{self.top}/bin{os.pathsep}{os.environ['PATH']}"
        done = subprocess.run(
            [sys.executable, "-B", self.code / "guard/never_guard.py"],
            input=json.dumps({"cwd": str(folder), "tool_input": {"command": command}}),
            env=self.environment | {"PATH": path} | more,
            capture_output=True, text=True, timeout=30, check=False,
        )  # fmt: skip
        self.assertNotIn("Traceback", done.stderr)
        self.assertEqual(done.stdout, "")
        return done.returncode, done.stderr

    def push_project(self, command="true"):
        root = self.top / "a/app"

        def git(*args):
            return subprocess.check_output(
                [
                    "git",
                    "-C",
                    root,
                    "-c",
                    "user.email=t@users.noreply.github.com",
                    "-c",
                    "user.name=T",
                    *args,
                ],
                text=True,
            ).strip()

        if not (root / ".git/HEAD").exists():
            git(*INIT, "-q", "-b", "work")
            (root / ".git/info").mkdir(exist_ok=True)
            (root / ".git/info/exclude").write_text("refusals.log\n")
        self.set_check(root, command)
        git("add", "own.toml", "threads.json")
        git("commit", "-qm", "start")
        return root, git

    def set_check(self, root, command):
        path = root / "own.toml"
        path.write_text(
            f"before_push = {json.dumps(['sh', '-c', command])}\n"
            + "checkout ="
            + path.read_text().split("checkout =")[1]
        )

    def mark(self, root):
        return subprocess.run(
            [sys.executable, "-B", self.code / "guard/never_guard.py", "--before-push"],
            cwd=root,
            check=False,
            env=self.environment,
            capture_output=True,
            text=True,
        )

    def test_wrong_before_push(self):
        file = self.top / "a/app/own.toml"
        original = file.read_text()
        for value in ('"check"', '["check", 1]', "[]", '[""]', r'["check", "\u0000"]'):
            with self.subTest(value=value):
                file.write_text(f"before_push = {value}\n" + original)
                self.push_refused(file)
        file.write_text(original + 'before_push = ["check"]\n')
        self.push_refused(file)

    def push_refused(self, file):
        code, why = self.ask("git push", self.a)
        self.assertEqual(code, 2, why)
        for part in (str(file), "before_push", "nonempty list of strings", "first table"):
            self.assertIn(part, why)
        self.assertIn(str(file), self.mark(self.a).stderr)

    def test_broken_push_settings(self):
        file = self.top / "a/app/own.toml"
        for text in ("[broken", 'checkout = "relative"'):
            with self.subTest(text=text):
                file.write_text(text)
                self.assertEqual(self.ask("git status", self.a), (0, ""))
                code, why = self.ask("git push", self.a)
                self.assertEqual(code, 2, why)
                self.assertIn(str(file), why)
                self.assertIn("settings", why)

        file.unlink()
        file.mkdir()
        code, why = self.ask("git push", self.a)
        self.assertEqual(code, 2, why)
        self.assertIn(str(file), why)

    def test_two_projects_push_separately(self):
        (self.top / "a/app/own.toml").write_text("[broken")
        self.assertEqual(self.ask("git push", self.b), (0, ""))
        self.assertEqual(self.ask(f"git -C {self.a} push", self.b)[0], 2)

    def test_a_failed_mark_write_leaves_the_push_blocked(self):
        root, _ = self.push_project()
        program = self.code / "guard/never_guard.py"
        program.write_text(
            program.read_text().replace(
                "    sys.exit(main())",
                "    from unittest.mock import patch\n"
                '    with patch("os.fsync", side_effect=OSError("disk error")):\n'
                "        sys.exit(main())",
            )
        )
        result = self.mark(root)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("disk error", result.stderr)
        self.assertEqual(self.ask("git push origin HEAD", root)[0], 2)

    def test_push_needs_the_checked_source_even_on_the_same_tree(self):
        root, git = self.push_project()
        self.assertEqual(self.ask("git push", self.b), (0, ""))
        for command in (
            "git push",
            "git push -u origin HEAD",
            "git push origin work:next",
            "git push origin :old HEAD:next",
            "git push origin HEAD:backup/out work",
            f"git -C {root} push origin work",
        ):
            code, why = self.ask(command, root)
            self.assertEqual(code, 2, command)
            self.assertIn("sh -c true", why)
            self.assertIn("--before-push", why)
        for command in (
            "git push origin --delete old",
            "git push origin :old :other",
            "git push origin HEAD:refs/heads/backup/one",
            "git push origin HEAD:backup/two",
        ):
            self.assertEqual(self.ask(command, root), (0, ""), command)
        result = self.mark(root)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.ask("git push origin work", root), (0, ""))
        git("branch", "checked")
        git("commit", "-q", "--allow-empty", "-m", "same tree")
        self.assertEqual(self.ask("git push origin HEAD", root)[0], 2)
        self.assertEqual(self.ask("git push origin checked:other", root), (0, ""))
        self.assertEqual(self.ask("git push origin checked:other work", root)[0], 2)
        git("checkout", "-q", "checked")
        self.set_check(root, "false")
        self.assertEqual(self.ask("git push", root)[0], 2)

    def test_push_after_a_commit_in_the_same_command_needs_a_separate_check(self):
        root, git = self.push_project()
        self.assertEqual(self.mark(root).returncode, 0)
        self.assertEqual(
            self.ask("git commit --allow-empty -m next && git push origin HEAD", root)[0], 2
        )
        git("checkout", "-qb", "backup/save")
        git("commit", "--allow-empty", "-qm", "backup")
        self.assertEqual(self.ask("git push origin HEAD", root), (0, ""))
        self.assertEqual(self.ask("git push origin HEAD:work", root)[0], 2)
        self.assertEqual(self.ask(f"git -C {root} push origin HEAD:work", self.code)[0], 2)

    def test_failed_dirty_or_moving_checks_leave_no_mark(self):
        for command in ("false", "touch extra", "git checkout -q HEAD^"):
            with self.subTest(command=command):
                root, git = self.push_project(command)
                git("commit", "--allow-empty", "-qm", "next")
                result = self.mark(root)
                self.assertNotEqual(result.returncode, 0, result.stdout)
                self.assertEqual(self.ask("git push origin HEAD", root)[0], 2)
                if (root / "extra").exists():
                    (root / "extra").unlink()
                git("checkout", "-q", "work")

    def test_only_an_existing_quoted_literal_loses_the_wildcard_refusal(self):
        (self.a / "docs/[draft]").mkdir(parents=True)
        (self.b / "docs/[draft]").mkdir(parents=True)
        for command in ('rm -rf "docs/[draft]"', "rm -rf 'docs/[draft]'"):
            self.assertEqual(self.ask(command, self.a), (0, ""))
        for command in (
            "rm -rf docs/[draft]",
            'rm -rf "docs/[gone]"',
            'rm -rf "docs/"[draft]',
            'D=docs; rm -rf "$D/[draft]"',
            f'rm -rf "{self.b}/docs/[draft]"',
        ):
            with self.subTest(command):
                self.assertEqual(self.ask(command, self.a)[0], 2)

    def test_each_project_has_its_guard_its_state_and_its_log(self):
        for name, tree in (("a/app", self.a), ("b/tool", self.b)):
            with self.subTest(name):
                code, said = self.ask("pkill -f secret-name", tree)
                self.assertEqual((code, said.count("\n")), (2, 1))
                self.assertTrue(said.startswith("Refused by never_guard.py: pkill can hit"), said)
                self.assertEqual(self.ask("cargo test secret", tree), (0, ""))
                state = self.top / name / "state"
                self.assertEqual(self.ask(f"rm -rf {state}/7-run", tree), (0, ""))
                self.assertEqual(self.ask(f"rm -rf {state}/8-run", tree)[0], 2)
                log = (self.top / name / "refusals.log").read_text()
                for row in log.splitlines():
                    time.strptime(row.split("\t")[0], "%Y-%m-%d %H:%M:%S UTC")
                self.assertNotIn("secret", log)
                self.assertEqual(
                    [row.split("\t")[1:] for row in log.splitlines()],
                    [
                        ["refused", "never_guard", "pkill", str(tree)],
                        ["would refuse", "never_guard", "bare cargo test", str(tree)],
                        ["refused", "never_guard", "rm outside", str(tree)],
                    ],
                )
        self.assertFalse(self.default_log.exists())

    def test_the_line_of_the_hook_blocks_nothing_when_the_guard_cannot_be_opened(self):
        page = (projects.ROOT / "guard/README.md").read_text()
        line = next(row for row in page.splitlines() if row.startswith("[ ! -f"))
        line = line.replace("CHECKOUT", str(self.code))
        guard = self.code / "guard/never_guard.py"
        asked = json.dumps({"cwd": str(self.a), "tool_input": {"command": "pkill x"}})

        def ends():
            done = subprocess.run(
                ["sh", "-c", line], input=asked, env=self.environment,
                capture_output=True, text=True, timeout=30, check=False,
            )  # fmt: skip
            return done.returncode, bool(done.stderr)

        self.assertEqual(ends(), (2, True))
        guard.chmod(0)
        self.assertEqual(ends(), (0, False))
        guard.unlink()
        self.assertEqual(ends(), (0, False))

    def test_input_that_is_no_call_of_a_hook_passes_quietly(self):
        deep = b"[" * 200_000
        for text in (
            b"", b"no JSON", b"\xff", deep, b"[]", b"3", b"null", b'"cwd"', b"{}",
            b'{"cwd": null}', b'{"cwd": 3}', b'{"cwd": ["/"]}', b'{"cwd": "\\u0000"}',
        ):  # fmt: skip
            with self.subTest(text[:20]):
                done = subprocess.run(
                    [sys.executable, "-B", self.code / "guard/never_guard.py"],
                    input=text, env=self.environment,
                    capture_output=True, timeout=30, check=False,
                )  # fmt: skip
                self.assertEqual((done.returncode, done.stdout, done.stderr), (0, b"", b""))

    def test_what_passes_is_quiet(self):
        for command, folder in (("ls", self.a), ("pkill x", self.top), ("pkill x", "")):
            self.assertEqual(self.ask(command, folder), (0, ""))
        self.assertFalse(self.default_log.exists())

    def test_the_factory_counts_without_a_line_in_the_list(self):
        tree = self.trees / "factory/work-0123456789abcdef"
        tree.mkdir(parents=True)
        for folder in (self.code, tree):
            self.assertEqual(self.ask("pkill x", folder)[0], 2)
        self.assertEqual(len(self.default_log.read_text().splitlines()), 2)
        self.assertEqual(self.ask(f"rm {self.a}/x", tree)[0], 2)

    def test_the_code_in_a_worktree_knows_the_checkout_of_the_factory(self):
        main = self.top / "main/shoestring"
        (main / ".git").mkdir(parents=True)
        (self.code / ".git").rmdir()
        (self.code / ".git").write_text(f"gitdir: {main}/.git/worktrees/factory\n")
        self.assertEqual(self.ask("pkill x", main)[0], 2)

    def test_a_log_that_cannot_be_written_changes_no_decision(self):
        (self.top / "a/app/refusals.log").mkdir()
        self.assertEqual(self.ask("pkill x", self.a)[0], 2)
        self.assertEqual(self.ask("cargo test", self.a), (0, ""))

    def test_two_projects_with_the_same_folder_name(self):
        """T3 Code puts their worktrees in one folder. The .git of a worktree tells them apart."""
        twin = self.project("c/other/app")
        self.write_list("a/app", "b/tool", "c/other/app")
        self.assertEqual(twin.parent, self.a.parent)
        self.assertEqual(self.ask(f"rm {twin}/x", self.a)[0], 2)
        self.assertEqual(self.ask(f"rm {self.a}/x", twin)[0], 2)
        self.assertEqual(self.ask(f"rm -rf {twin}/build", self.top / "c/other/app"), (0, ""))
        wild = f"rm -rf {twin.parent}/job-*/build"
        for name in ("a/app", "c/other/app"):
            self.assertEqual(self.ask(wild, self.top / name)[0], 2)
        self.write_list("a/app")
        self.assertEqual(self.ask("pkill x", twin), (0, ""))

    def test_a_link_into_another_project_is_no_way_in(self):
        (self.b / "keep").mkdir()
        (self.a / "link").symlink_to(self.b)
        for command in (
            "rm -rf link/keep",
            "rm link/keep/x",
            "rm -rf link/",
            "rm -rf link/build/*",
        ):
            with self.subTest(command):
                self.assertEqual(self.ask(command, self.a)[0], 2)
        self.assertEqual(self.ask("rm -rf link", self.a), (0, ""))

    def test_no_list_or_a_broken_one(self):
        """Every worktree keeps the rule about programs, and other commands go on."""
        (self.code / ".git/config").write_text(
            "[core]\n\tbare = false\n[factory]\n\tother = 1\n"
            f"\tsettings = {self.top}/a/app/own.toml\n[user]\n\tname = x\n"
        )
        rows = self.list.read_text()
        first = rows.partition("\n\n")[0]

        def pipe():
            self.list.unlink()
            os.mkfifo(self.list)

        breaks = {
            "a line without a sense": lambda: self.list.write_text("= broken"),
            "no projects": lambda: self.list.write_text("[queue]\nslots = 6\n"),
            "projects as a text": lambda: self.list.write_text('projects = "a"\n'),
            "projects as a number": lambda: self.list.write_text("projects = 3\n"),
            "projects as numbers": lambda: self.list.write_text("projects = [1]\n"),
            "no text": lambda: self.list.write_bytes(b"\xff\xfe\0"),
            "half": lambda: self.list.write_text(f'{first}\n[[projects]]\nname = "b"\n'),
            "a short path": lambda: self.list.write_text('[[projects]]\ncheckout = "b"\n'),
            "a pipe": pipe,
            "missing": self.list.unlink,
        }
        for name, break_it in breaks.items():
            break_it()
            with self.subTest(name):
                self.assertEqual(self.ask("pkill x", self.b)[0], 2)
                self.assertEqual(self.ask("rm -rf /nowhere/x; ls", self.b), (0, ""))
                self.assertEqual(self.ask("ls", self.a), (0, ""))
                for folder in (self.a, self.top / "a/app"):
                    self.assertEqual(self.ask("rm -rf /nowhere/x", folder)[0], 2)
                self.assertEqual(self.ask("pkill x", self.code)[0], 2)
                self.assertEqual(self.ask("pkill x", self.top), (0, ""))

    def test_a_broken_entry_takes_no_rule_from_the_others(self):
        self.list.write_text(self.list.read_text() + '\n[[projects]]\nname = "c"\n')
        self.assertEqual(self.ask("rm -rf /nowhere/x", self.b)[0], 2)

    def test_another_list(self):
        named = self.top / "named.toml"
        self.list.rename(named)
        more = {projects.VARIABLE: str(named)}
        self.assertEqual(self.ask("rm -rf /nowhere/x", self.b, **more)[0], 2)
        self.assertEqual(self.ask("rm -rf /nowhere/x", self.b), (0, ""))

    def test_broken_settings_of_a_project_change_no_rule(self):
        settings = self.top / "a/app/own.toml"
        for text in ("= broken", "[paths]\nfolder = 3\n", '[merge]\nbranch = "("\n', None):
            settings.unlink() if text is None else settings.write_text(text)
            with self.subTest(text):
                self.assertEqual(self.ask("pkill x", self.a)[0], 2)
                self.assertEqual(self.ask("rm -rf build", self.a), (0, ""))
                self.assertEqual(self.ask(f"rm -rf {self.top}/a/app/state/7", self.a)[0], 2)
        self.assertEqual(len(self.default_log.read_text().splitlines()), 8)

    def test_a_worktree_stays_while_its_thread_is_open(self):
        remove = f"git worktree remove {self.b}"
        for status, tasks, stays in (
            ("running", [], True),
            ("waiting", [], True),
            ("completed", ["a build"], True),
            ("completed", [], False),
        ):
            with self.subTest(status, tasks=tasks):
                self.threads("b/tool", ("t1", "running", [], None), ("t2", status, tasks, self.b))
                code, said = self.ask(remove, self.top / "b/tool")
                self.assertEqual(code, 2 if stays else 0)
                self.assertEqual("the thread 'T t2' still works in this folder" in said, stays)
        self.assertEqual(self.ask(remove, self.code), (0, ""))
        calls = (self.top / "calls").read_text().splitlines()
        self.assertEqual({row.split()[0] for row in calls}, {str(self.top / "b/tool")})

    def same_name(self):
        """Give both projects a worktree with one name. Return them and their checkouts."""
        checkouts = self.top / "a/app", self.top / "b/tool"
        return checkouts, [self.link(one, self.trees / one.name / "review") for one in checkouts]

    def test_a_bare_name_is_a_worktree_of_the_repository_of_the_command(self):
        (a, b), (in_a, in_b) = self.same_name()
        (in_a / "deep").mkdir()
        for busy_one in ("a/app", "b/tool"):
            self.threads("a/app", ("t1", "completed", [], in_a))
            self.threads("b/tool", ("t1", "completed", [], in_b))
            tree = in_a if busy_one == "a/app" else in_b
            self.threads(busy_one, ("t1", "running", [], tree))
            for command, folder in (
                (f"git -C {a} worktree remove review", self.code),
                (f"git -C {b} -C {a} worktree remove review", self.code),
                (f"git -C {b.parent} -C ../a/app worktree remove review", self.code),
                (f"cd {a}; (cd {b}); git worktree remove review", self.code),
                (f"cd {in_a}/deep && git worktree remove review", self.code),
                (f"git -C {a} worktree remove app/review", self.code),
                ("git worktree remove review", a),
            ):
                with self.subTest(command, busy=busy_one):
                    (self.top / "calls").unlink(missing_ok=True)
                    self.assertEqual(self.ask(command, folder)[0], 2 if tree == in_a else 0)
                    calls = (self.top / "calls").read_text().splitlines()
                    self.assertEqual({row.split()[0] for row in calls}, {str(a)})

    def test_a_bare_name_in_an_unknown_folder_is_judged_for_each_project(self):
        (a, b), (_, in_b) = self.same_name()
        self.threads("b/tool", ("t1", "running", [], in_b))
        (self.top / "plain").mkdir()
        for command in (
            "git -C $1 worktree remove review",
            f"cd {self.top}/plain; git worktree remove review",
            f"cd {a}; cd -; git worktree remove review",
            f"cd {a}/missing; git worktree remove review",
            f"git -C {a} --git-dir={b}/.git worktree remove review",
            f"for d in {a} {b}; do git -C $d worktree remove review; done",
            f"for d in {a} {b}; do cd $d; git worktree remove review; done",
        ):
            with self.subTest(command):
                self.assertIn("'T t1' still works", self.ask(command, self.code)[1])

    def test_a_bare_name_gives_no_way_into_another_project(self):
        (a, b), _ = self.same_name()
        for command in (f"git -C {b} worktree remove review", f"cd {b}; git worktree remove none"):
            self.assertIn("another project", self.ask(command, a)[1], command)

    def test_a_bare_name_finds_a_worktree_in_any_place(self):
        a = self.top / "a/app"
        away = self.link(a, self.top / "away/review", relative=True)
        (a / "review").mkdir()
        moved = self.link(a, self.top / "moved/gone")
        (moved / ".git").write_text(f"gitdir: {self.top}/b/tool/.git/worktrees/gone\n")
        self.threads("a/app", ("t1", "running", [], away))
        self.threads("b/tool", ("t2", "running", [], moved))
        self.assertIn("'T t1' still", self.ask("git worktree remove review", a)[1])
        self.assertEqual(self.ask("git worktree remove gone", a), (0, ""))

    def test_a_worktree_elsewhere_is_asked_of_its_own_project(self):
        away = self.top / "away"
        away.mkdir()
        (away / ".git").write_text(f"gitdir: {self.top}/b/tool/.git/worktrees/away\n")
        self.threads("b/tool", ("t1", "running", [], away))
        self.assertIn("'T t1' still works", self.ask(f"git worktree remove {away}", self.code)[1])

    def test_without_an_answer_of_t3_the_worktree_stays(self):
        remove = f"git worktree remove {self.b}"
        unknown = f"nobody can say whether a thread still works in {self.b}"
        (self.top / "broken").touch()
        self.assertIn(unknown, self.ask(remove, self.top / "b/tool")[1])
        (self.top / "broken").unlink()
        for text in ("no JSON", "[{}]", "3", '[{"status": "running"}]'):
            (self.top / "b/tool/threads.json").write_text(text)
            with self.subTest(text):
                self.assertIn(unknown, self.ask(remove, self.top / "b/tool")[1])
        (self.top / "b/tool/threads.json").write_text("[]")
        self.assertEqual(self.ask(remove, self.top / "b/tool"), (0, ""))
        rule = self.code / "loop/busy-folder.py"
        rule.rename(self.top / "kept.py")
        self.assertIn(unknown, self.ask(remove, self.top / "b/tool")[1])
        (self.top / "kept.py").rename(rule)
        (self.top / "bin/t3").unlink()
        self.assertIn(unknown, self.ask(remove, self.top / "b/tool", PATH="/usr/bin:/bin")[1])

    def test_a_slow_answer_of_t3_is_cut_off(self):
        (self.top / "slow").touch()
        before = os.environ["PATH"]
        self.addCleanup(os.environ.__setitem__, "PATH", before)
        os.environ["PATH"] = f"{self.top}/bin{os.pathsep}{before}"
        asked = {self.top / "b/tool": [str(self.b)]}
        with mock.patch.object(subprocess, "run", wraps=subprocess.run) as run:
            self.assertIn("nobody can say", never_guard.busy(asked, 0.3))
        self.assertEqual(run.call_count, 1)
        self.assertLessEqual(run.call_args.kwargs["timeout"], 0.3)


if __name__ == "__main__":
    unittest.main()
