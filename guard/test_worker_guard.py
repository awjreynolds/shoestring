"""The two rules of the guard of a worker, and its hook with a made-up home."""

import json
import os
import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import worker_guard

# Linux and a Mac both have it, and it is no scratch folder of the guard. The usual temporary
# folder is one: a made-up worktree in it would count as the worker's own with all beside it.
BESIDE_SCRATCH = "/var/tmp"


class Worker(unittest.TestCase):
    def setUp(self):
        self.top = Path(self.enterContext(TemporaryDirectory(dir=BESIDE_SCRATCH))).resolve()
        self.home, self.tree = self.top / "home", self.top / "work/tree"
        (self.home / ".config/shoestring").mkdir(parents=True)
        (self.tree / "build").mkdir(parents=True)
        (self.tree / ".git").write_text("gitdir: elsewhere\n")


class Rules(Worker):
    def setUp(self):
        super().setUp()
        scratch = self.top / "scratch"
        scratch.mkdir()
        self.enterContext(mock.patch("tempfile.gettempdir", lambda: str(scratch)))
        more = {"TMPDIR": f"{scratch}/", "HOME": str(self.home), "SCRATCH": str(scratch)}
        self.enterContext(mock.patch.dict(os.environ, more))
        os.environ.pop("NOWHERE_SET", None)

    def all_give(self, rule, *commands, folder="."):
        for command in commands:
            with self.subTest(command):
                found = [one for one, *_ in worker_guard.judge(command, self.tree / folder)]
                self.assertEqual(found, [rule] if rule else [])

    def test_a_program_is_never_stopped_by_its_name(self):
        self.all_give(
            "pkill",
            "pkill -f 'unittest discover'",
            "cd x && pkill node",
            "sleep 1; sudo -n pkill x",
            'echo "a $(pkill x)"',
            "if true; then pkill x; fi",
            "/usr/bin/pkill x",
            "(pkill x)",
            "A=1 pkill x",
            "pgrep x | xargs -n1 pkill",
            "cat > a <<'E'\ntext\nE\npkill x",
            "echo 'a' # b\npkill x",
        )
        self.all_give("killall", "killall node", "true || killall node")

    def test_an_option_with_a_value_before_the_program(self):
        self.all_give(
            "pkill",
            "echo x | xargs -n 1 pkill",
            "echo x | xargs -0 -P 4 -I {} pkill {}",
            "echo x | xargs --max-args 1 pkill",
            "sudo -u root pkill x",
            "env -u A B=1 pkill x",
            "command -p pkill x",
        )
        self.all_give("killall", "echo x | xargs -n 1 killall")
        self.all_give("", "echo x | xargs -n 1 echo pkill", "sudo -u pkill ls")

    def test_a_look_at_where_a_program_is_passes(self):
        self.all_give(
            "", "command -v pkill", "command -V pkill", "command -v killall >/dev/null && ls"
        )

    def test_a_text_that_names_a_command_passes(self):
        self.all_give(
            "",
            "echo 'a; pkill x'",
            'grep -rn "pkill\\|killall" .',
            'git commit -m "Never pkill; killall is refused\nrm -rf /*"',
            "cat > a.md <<'E'\npkill x\nrm -rf /*\nE",
            "cat <<-E\n\tpkill x\n\tE\necho a",
            "rg pkill briefs",
            "# pkill x\nls",
            "man pkill",
            "python3 - <<'E' > out.txt\nrun('pkill')\nE",
            "case $a in pkill) ls;; esac",
            "git rm -r docs/*",
        )

    def test_a_target_that_can_be_empty(self):
        self.all_give(
            "rm variable",
            'rm -rf "$NOWHERE_SET"',
            "rm -rf ${NOWHERE_SET}",
            'rm -rf ""',
            "D=$(cat kept); rm -rf $D",
            'rm -rf "$1"',
            "D=; rm -rf $D",
            'while read -r d; do rm -rf "$d"; done < list',
        )
        self.all_give("rm outside", "rm -rf $NOWHERE_SET/sub", "N=$(cat kept); rm -rf /tmp/$N")
        self.all_give("rm wildcard", 'D=$(cat kept); rm -rf "$D"/*', "cd $(cat kept); rm -rf *")
        self.all_give(
            "",
            'D=$(mktemp -d); cd $D; rm -rf "$D"',
            'rm -rf "${D:?}"',
            'rm -rf "${1:?}"',
            "D=build/x; rm -rf $D",
            "for n in 1 2; do rm -rf build/w$n; done",
            'D=$(cat kept); [ -n "$D" ] && rm -rf "$D"',
            'rm -rf "$(git rev-parse --show-toplevel)/build"',
            'while read -r d; do rm -rf "$d/out"; done < list',
        )

    def test_only_a_test_that_proves_it_makes_a_variable_not_empty(self):
        for proof in (
            '[ -n "$D" ]', '[ "$D" ]', "[[ -n $D ]]", "[[ -n $D && -w $D ]]", '[ -d "$D" ]',
            '[ -e "$D" ]', '[ -f "${D}" ]', 'test -n "$D"', '[ -n "${D:-}" ]',
            '[ "$D" != "" ]', "[[ $D != '' ]]",
        ):  # fmt: skip
            self.all_give("", f'D=$(cat kept); {proof} && rm -rf "$D"')
        for none in (
            'test -z "$D"', '[ -z "$D" ]', '[ ! -n "$D" ]', '[ -n "$D/x" ]', "[ -n $D ]",
            "[ -d $D ]", '[ "$D" = "" ]', '[ -n "$E" ]', "[ ]", 'case "$D" in',
            '[ "$D" != "$(ls)" ]', '[ "$D" != x ]', '[ -n "${D:-build}" ]', "[ -z $D ]",
            "[[ -z $D || -w x ]]", '[ -z "$D" ] && ls || ls',
        ):  # fmt: skip
            self.all_give("rm variable", f'D=; {none} && rm -rf "$D"')
        self.all_give("rm outside", 'D=; test -z "$D" && rm -rf "$D/"')
        for proof in ('[ -z "$D" ]', "[ -z $D ]", "[[ -z $D ]]", 'test -z "$D"', '([ -z "$D" ])'):
            self.all_give("", f'D=$(cat kept); {proof} || rm -rf "$D"')
        self.all_give(
            "rm variable",
            'D=; [ -z "$E" ] || rm -rf "$D"',
            'D=; [ -z "${D:-build}" ] || rm -rf "$D"',
        )

    def test_a_test_of_a_default_proves_nothing_about_the_variable(self):
        self.all_give(
            "rm outside",
            'D=; [ -d "${D:-/tmp}" ] && rm -rf "$D/cache"',
            'D=; [ -n "${D:-build}" ] && rm -rf "$D/"',
        )

    def test_a_default_is_one_of_the_values(self):
        self.all_give(
            "",
            'rm -rf "${NOWHERE_SET:-build}"',
            "rm -rf ${NOWHERE_SET:-$PWD/build}/x",
            "rm -rf ${NOWHERE_SET:-${PWD}/build}",
            'rm -rf "${NOWHERE_SET:-/tmp/own}"',
        )
        self.all_give(
            "rm outside",
            'rm -rf "${NOWHERE_SET:-../peer}/dist"',
            'rm -rf "${NOWHERE_SET:-$HOME/cache}/dist"',
            "rm -rf ${NOWHERE_SET:-~/cache}",
            "rm -rf ${NOWHERE_SET:-${HOME}/cache}",
            "rm -rf ${NOWHERE_SET:=../peer}",
            "OUT=../peer; rm -rf ${OUT:-build}",
        )
        self.all_give("rm variable", 'rm -rf "${NOWHERE_SET:-}"')

    def test_a_default_counts_only_when_the_variable_can_be_empty(self):
        self.all_give(
            "",
            'D=build; rm -rf "${D:-}/cache"',
            'D=build; rm -rf "${D:-../peer}/cache"',
            'D=$(cat kept); [ -n "$D" ] && rm -rf "${D:-../peer}"',
        )
        self.all_give(
            "rm outside",
            'D=; rm -rf "${D:-../peer}/cache"',
            'D=$(cat kept); rm -rf "${D:-../peer}/cache"',
            'D=$(cat a)$(cat b); rm -rf "${D:-../peer}/cache"',
            'for D in build ""; do rm -rf "${D:-../peer}/cache"; done',
        )

    def test_a_default_of_several_words(self):
        self.all_give(
            "rm outside",
            'rm -rf "${NOWHERE_SET:-$HOME/Library/Application Support}/demo"',
            'rm -rf "${NOWHERE_SET:-../old build}/dist"',
            'rm -rf "${NOWHERE_SET:-../R&D}/dist"',
            'rm -rf "${NOWHERE_SET:-"$HOME/old build"}/dist"',
            'rm -rf "${NOWHERE_SET:-$(pwd)/../peer}/dist"',
            "rm -rf ${NOWHERE_SET:-build ../peer}",
        )
        self.all_give(
            "",
            'rm -rf "${NOWHERE_SET:-my build}/dist"',
            'rm -rf "${NOWHERE_SET:-$PWD/my build}/dist"',
            'rm -rf "${NOWHERE_SET:-$(pwd)/build}/dist"',
        )

    def test_each_word_of_a_brace_counts(self):
        self.all_give(
            "rm outside",
            "rm -rf {build,../peer}",
            "rm -rf {build,{docs,../peer}}",
            "rm -rf build/{a,../../x}",
            "rm -rf {build,~/x}",
        )
        self.all_give("rm wildcard", "rm -rf /tmp/{job43*,*}")
        self.all_give("", "rm -rf {build,docs}", "rm -rf /tmp/{job43*,own}", "rm -rf build/{a,b}/c")
        self.assertEqual(len(worker_guard.judge("rm -rf ../" + "{a,b}" * 60, self.tree)), 1)

    def test_a_wildcard_needs_a_name_outside_the_worktree(self):
        self.all_give(
            "rm wildcard",
            "rm -rf /tmp/*",
            "rm -rf /tmp/*393*",
            "rm -rf $SCRATCH/*",
            "rm -rf ${TMPDIR}*",
            "rm -rf /tmp/*/pad",
            "cd /tmp && rm -rf *",
            "rm -Rf ~/.cache/*",
            "rm -rf ../*/build",
            "rm -rf build/../../*",
            'for d in /tmp/*; do rm -rf "$d"; done',
            "D=/; rm -rf ${D}*",
        )
        self.all_give(
            "",
            "rm -rf /tmp/job43*",
            "rm -rf ${TMPDIR}rehearse-*",
            "rm -rf /tmp/job43/*",
            "cd /tmp && rm -rf job43*",
            'for d in /tmp/x-*; do rm -rf "$d"; done',
            "rm -fr docs/*",
            "rm --recursive *",
            "ls /tmp/* && rm -rf build/x",
            "rm -f ~/*.log",
        )

    def test_the_temporary_folder_of_a_mac(self):
        top = "/private/var/folders/ab/c1"
        self.all_give("", f"rm -rf {top}/T/job43*", f"rm -rf {top}/T/x")
        self.all_give("rm outside", f"rm -rf {top}/T", f"rm -rf {top}", f"rm -rf {top}/C/x")
        self.all_give("rm wildcard", f"rm -rf {top}/T/*", f"rm -rf {top}/*")

    def test_a_target_outside(self):
        self.all_give(
            "rm outside",
            "rm -rf ~/.cache/x",
            "rm -rf /",
            "rm -rf /tmp",
            "rm -rf /tmp/",
            "rm -rf .",
            "rm -rf ..",
            "rm -rf $PWD",
            "rm -rf ../tree-more/build",
            "cd .. && rm -rf build",
            "cd .. && rm -rf $PWD/build",
            "(cd build); rm -rf ../x",
            "rm -rf build ~/x",
            "rm -r -- ~/x",
        )
        self.all_give(
            "",
            "rm -rf build",
            "rm -rf $PWD/docs/old",
            "rm -rf /tmp/own",
            f"rm -rf {os.path.realpath('/tmp')}/own/deep",
            "cd build && rm -rf ../out",
            "(cd ~/x && ls); rm -rf out",
            "(cd build && rm -rf a) && rm -rf b",
            "x=$(cd /tmp && pwd); rm -rf out",
            "rm -f ~/.cache/a.txt",
        )
        self.all_give("", "rm -rf ../docs", folder="build")

    def test_a_link_leads_to_its_real_place(self):
        (self.tree / "away").symlink_to(self.home)
        self.all_give("rm outside", "rm -rf away/x")
        self.all_give("", "rm -rf away")

    def test_a_folder_above_a_link_is_the_one_of_its_real_place(self):
        (self.home / "outside").mkdir()
        (self.tree / "away").symlink_to(self.home / "outside")
        self.all_give(
            "rm outside", "rm -rf away/../data", "rm -rf away/", "cd away && rm -rf ../data"
        )
        self.all_give("", "cd away; cd ..; rm -rf build", "cd away/.. && rm -rf build")

    def test_the_folder_comes_back_at_the_end_of_a_subshell(self):
        self.all_give(
            "rm outside",
            'cd ..; (cd /tmp); rm -rf "$PWD/cache"',
            f'cd ..; (cd {self.tree}); rm -rf "$PWD/cache"',
        )
        self.all_give("", '(cd ..); rm -rf "$PWD/build"')

    def test_outside_a_worktree_only_scratch_is_own(self):
        self.all_give("rm outside", "rm -rf build", folder="..")
        self.all_give("", "rm -rf /tmp/own", folder="..")

    def test_strange_text_ends(self):
        for command in (
            "", "'", '"', "$(", "`", "<<E", "((", "rm -rf", "cd", "a\\", "${", '"$(`', "$((",
            ")" * 50, "case",
        ):  # fmt: skip
            self.assertEqual(worker_guard.judge(command, self.tree), [], command)


class Hook(Worker):
    def ask(self, asked):
        done = subprocess.run(
            [sys.executable, "-B", worker_guard.__file__],
            input=asked if isinstance(asked, str) else json.dumps(asked),
            env=os.environ | {"HOME": str(self.home)},
            capture_output=True, text=True, check=False,
        )  # fmt: skip
        self.assertEqual(done.stdout, "")
        return done.returncode, done.stderr

    def call(self, command):
        return {"cwd": str(self.tree), "tool_input": {"command": command}}

    @property
    def log(self):
        return self.home / ".config/shoestring/refusals.log"

    def test_a_refusal_is_one_line_with_the_right_way_and_is_logged(self):
        self.assertEqual(self.ask(self.call("ls")), (0, ""))
        self.assertFalse(self.log.exists())
        code, said = self.ask(self.call("pkill secret"))
        self.assertEqual(code, 2)
        self.assertRegex(said, r"^Refused by worker_guard\.py: pkill .*; .*kill ID\.\n$")
        row = self.log.read_text()
        self.assertRegex(row, r"^\S+ \S+ UTC\trefused\tworker_guard\tpkill\t/.*/tree\n$")
        self.assertNotIn("secret", row)

    def test_a_log_that_fails_changes_no_decision(self):
        self.log.mkdir()
        self.assertEqual(self.ask(self.call("killall x"))[0], 2)

    def test_what_it_cannot_read_passes(self):
        nowhere = {"cwd": None, "tool_input": {"command": "pkill x"}}
        for asked in ("", "[]", "{}", nowhere, self.call(None), self.call("for")):
            self.assertEqual(self.ask(asked)[0], 0, asked)


if __name__ == "__main__":
    unittest.main()
