"""A made-up Mac for the tests: a home folder, a clone, and a stand-in for every program."""

import atexit
import contextlib
import datetime
import functools
import io
import json
import os
import shlex
import shutil
import subprocess
import sys
import tempfile
import time
import tomllib
from pathlib import Path
from unittest import mock

from loop.git_for_tests import INIT, git_exec_path, git_path

ROOT = Path(__file__).resolve().parent.parent
CONFIG = ".config/shoestring"
T3 = ".t3/userdata/settings.json"
CLAUDE, CODEX = ".claude/settings.json", ".codex/hooks.json"
GIGABYTE = 2**30
ONE = '[[subscriptions]]\nvendor = "anthropic"\n'
BOTH = '[[subscriptions]]\nvendor = "anthropic"\nplan = "large"\n'
BOTH += '\n[[subscriptions]]\nvendor = "openai"\n'
PROGRAMS = (
    *("setup.py", "factory_settings.py", "safe_write.py", "checkout.py", "update.py", "disk.py"),
    *("project_list.py", "loop/rounds.py", "loop/state_owner.py"),
    "loop/own_code.py",
    *("delegation/fuel.py", "delegation/policy.py", "delegation/policy.toml"),
    *("delegation/priority.py", "delegation/offers.py", "delegation/week.py", "machine/shares.py"),
)
DRIVER = (
    "import sys; sys.path.insert(0, {root!r}); from setup_kit import checks, mac; "
    "mac.SECONDS, checks.DISK = {seconds}, 0; import setup\n{plant}\nsys.exit(setup.main())"
)
SERVERS = "-c features.plugins=false mcp list --json"
WEEK_FILES = (".claude/week-left.txt", ".claude/week-reset.txt")
JOB = "Library/LaunchAgents/shoestring.week-of-claude.plist"
# A launchd that knows one job: the file `loaded` holds the plist as it was when it took it. As the
# real one it takes no job twice, and says 113 for one that it does not have.
LAUNCHD = """
case "$1" in
print) [ -f "{file}" ] || exit 113 ;;
bootstrap) [ ! -f "{file}" ] || exit 5; /bin/cat "$3" > "{file}" ;;
bootout) [ -f "{file}" ] || exit 3; /bin/rm "{file}" ;;
*) exit 64 ;;
esac
"""
# One answer of a program: its text and its code. The code None means that it never ends.
READS = {
    "sw_vers": {"-productVersion": ("15.2", 0)},
    "sysctl": {"-n hw.memsize": (str(48 * GIGABYTE), 0)},
    "gh": {
        "auth status --active --hostname github.com --json hosts": (
            '{"hosts": {"github.com": [{"state": "success"}]}}',
            0,
        )
    },
    "claude": {"auth status --json": ('{"loggedIn": true, "subscriptionType": "x"}', 0)},
    "codex": {
        "login status": ("Logged in using ChatGPT", 0),
        SERVERS: (
            '[{"name": "docs", "enabled": true}, {"name": "old", "enabled": false}]',
            0,
        ),
    },
}


@functools.cache
def script():
    """Return the one program behind every stand-in. macOS looks at each new program for long."""
    folder = tempfile.TemporaryDirectory(prefix="factory-tool-")
    atexit.register(folder.cleanup)
    path = Path(folder.name) / "tool"
    path.write_text('#!/bin/sh\n. "$HOME/../answers/${0##*/}"\n')
    path.chmod(0o755)
    return path


def usage(drivers=("claudeAgent", "codex"), end="2999-01-01T00:00:00.000Z", at=None):
    """Return what T3 Code says of each week."""
    now = datetime.datetime.now(datetime.UTC).isoformat()
    week = {"kind": "weekly", "remainingPercent": 60, "usedPercent": 40, "resetsAt": end}
    names = {"claudeAgent": "seven_day", "codex": "primary"}
    rows = [
        {
            "id": f"x:{one}",
            "driver": one,
            "limits": {"checkedAt": at or now, "windows": [week | {"id": names[one]}]},
        }
        for one in drivers
    ]
    return json.dumps({"accounts": rows})


class Mac:
    """A made-up Mac on which every program is there and everybody is signed in."""

    def __init__(self):
        self.top = Path(tempfile.mkdtemp(prefix="factory-setup-")).resolve()
        self.home, self.bin, self.root = (self.top / name for name in ("home", "bin", "clone"))
        for name in ("bin", "answers", "home/.t3/userdata", "clone/delegation", "clone/guard"):
            (self.top / name).mkdir(parents=True)
        shutil.copytree(
            ROOT / "setup_kit", self.root / "setup_kit", ignore=shutil.ignore_patterns("__py*")
        )
        for name in ("loop", "machine"):
            (self.root / name).mkdir()
        for name in PROGRAMS:
            shutil.copy(ROOT / name, self.root / name)
        # Not the version of this checkout: the tests name releases around this one.
        (self.root / "VERSION").write_text("0.1.0\n")
        (self.root / "guard/worker_guard.py").write_text("print('guard')\n")
        self.variables = {}
        for name, answers in READS.items():
            self.tool(name, answers)
        self.tool("t3", {"--version": ("t3 v0.1.18", 0), "usage limits": (usage(), 0)})
        self.loaded = self.top / "loaded"
        self.script("launchctl", LAUNCHD.format(file=self.loaded))
        (self.bin / "git").symlink_to(shutil.which("git", path=git_path()))

    def tool(self, name, answers):
        """Put a stand-in into PATH. It writes down each call and knows only these answers."""
        cases = []
        for words, (text, code) in answers.items():
            act = (
                "exec /bin/sleep 60"
                if code is None
                else f"printf '%s\\n' {shlex.quote(text)}; exit {code}"
            )
            cases.append(f"{shlex.quote(words)}) {act} ;;")
        self.script(name, f'case "$*" in\n{"\n".join(cases)}\nesac\nexit 64')

    def homes(self, name, variable, signed_out, words, said):
        """Let a program say `said` with code 1 to these words when its home is this folder."""
        file = self.top / "answers" / name
        first, *rest = file.read_text().splitlines()
        look = f'[ "${variable}" = {shlex.quote(str(signed_out))} ] && [ "$*" = "{words}" ]'
        file.write_text("\n".join([first, f"if {look}; then echo '{said}'; exit 1; fi", *rest]))

    def calls(self, name):
        """Return each call of a program so far."""
        file = self.top / "calls.txt"
        rows = file.read_text().splitlines() if file.exists() else []
        return [row for row in rows if row.split()[0] == name]

    def script(self, name, body):
        """Put a stand-in into PATH that runs these lines of the shell."""
        path = self.bin / name
        path.unlink(missing_ok=True)
        path.symlink_to(script())
        answers = self.top / "answers" / name
        answers.write_text(f'echo "{name} $*" >> {self.top}/calls.txt\n{body}\n')

    def trusts(self, status, enabled=True, matcher="Bash", **more):
        """Let Codex say this about the hook in its launch options, and nothing without one."""
        workers = json.loads(self.read(T3))["providerInstances"]
        words = shlex.split(workers["codexWorker"]["config"]["launchArgs"])
        value = next(word for word in words if word.startswith("hooks."))
        hook = tomllib.loads(value)["hooks"]["PreToolUse"][0]["hooks"][0]
        row = {"command": hook["command"], "trustStatus": status, "enabled": enabled}
        rows = [row | {"eventName": "preToolUse", "matcher": matcher} | more]
        said = self.top / "hooks.txt"
        said.write_text(json.dumps({"id": 2, "result": {"data": [{"hooks": rows}]}}) + "\n")
        rest = "\n".join((self.top / "answers/codex").read_text().splitlines()[1:])
        loop = f"while read line; do case $line in *hooks/list*) /bin/cat {said} ;; esac; done"
        asked = f'case "$*" in "app-server "*{shlex.quote(value)}*) {loop}; exit 0 ;; esac'
        self.script("codex", f"{asked}\n{rest}")

    def weeks(self, left=41, age=0):
        """Write the week files as they are after a reading so many seconds ago."""
        for name, value in zip(WEEK_FILES, (left, int(time.time() + 3e5)), strict=True):
            at = time.time() - age
            os.utime(self.write(name, f"{value}\n"), (at, at))

    def path(self, name):
        return self.home / name

    def read(self, name):
        return self.path(name).read_text(encoding="utf-8")

    def write(self, name, text):
        path = self.path(name)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path

    def run(self, *words, seconds=20, plant=""):
        """Run setup.py in this Mac and return how it ended. `plant` are lines that run first."""
        env = {
            "HOME": str(self.home),
            "PATH": str(self.bin),
            "GIT_EXEC_PATH": git_exec_path(),
            **self.variables,
        }
        if not plant and words[0] in ("apply", "undo") and not (self.root / ".git").exists():
            return self.local(words, env, seconds)
        code = DRIVER.format(root=str(self.root), seconds=seconds, plant=plant)
        return subprocess.run(
            [sys.executable, "-B", "-c", code, *map(str, words)],
            cwd=self.top,
            env=env,
            capture_output=True,
            text=True,
            timeout=100,
            check=False,
        )

    def local(self, words, env, seconds):
        """Call the private copy directly. Crashes and moves between versions run as processes."""
        out, error = io.StringIO(), io.StringIO()
        with (
            contextlib.chdir(self.top),
            contextlib.redirect_stdout(out),
            contextlib.redirect_stderr(error),
            mock.patch.dict(os.environ, env, clear=True),
            mock.patch.object(sys, "argv", ["setup.py", *map(str, words)]),
            mock.patch.object(sys, "path", [str(self.root), *sys.path]),
            mock.patch.object(sys, "dont_write_bytecode", True),
            mock.patch.dict(sys.modules),
        ):
            # Each call starts with the files on this Mac, including edits since the last call.
            for name in list(sys.modules):
                if name.partition(".")[0] in (
                    "setup_kit",
                    "setup",
                    "checkout",
                    "safe_write",
                    "factory_settings",
                ):
                    del sys.modules[name]
            import setup

            setup.mac.SECONDS, setup.checks.DISK = seconds, 0
            try:
                code = setup.main()
            except SystemExit as stop:
                if isinstance(stop.code, int):
                    code = stop.code
                else:
                    print(stop.code, file=error)
                    code = 1
        return subprocess.CompletedProcess(words, code, out.getvalue(), error.getvalue())

    def show(self, answers=BOTH):
        """Let apply show its changes."""
        file = self.top / "answers.toml"
        file.write_text(answers, encoding="utf-8")
        return self.run("apply", "--answers", file)

    def apply(self, answers=BOTH, plant=""):
        """Let apply show its changes and write them, as after a yes. Returns how it ended."""
        shown = self.show(answers)
        if "--yes " not in shown.stdout:
            return shown
        code = shown.stdout.rpartition("--yes ")[2].strip()
        words = ("apply", "--answers", self.top / "answers.toml", "--yes", code)
        return self.run(*words, plant=plant)

    def needs(self, **options):
        """Return each need of the check by its name."""
        said = self.run("check", "--json", "--vendor", "both", **options)
        return {need["name"]: need for need in json.loads(said.stdout)["needs"]}

    def picture(self):
        """Return every file below the home folder with its bytes and its rights."""
        return {
            str(path.relative_to(self.home)): (path.read_bytes(), path.stat().st_mode)
            for path in sorted(self.home.rglob("*"))
            if path.is_file()
        }

    def git(self, *words, where=None):
        who = ("-c", "user.name=x", "-c", "user.email=x", "-c", "commit.gpgsign=0")
        clean = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
        done = subprocess.run(
            ["git", *who, *words],
            cwd=where or self.root,
            env=clean | {"HOME": str(self.home), "GIT_CONFIG_NOSYSTEM": "1", "PATH": git_path()},
            capture_output=True,
            text=True,
            check=True,
        )
        return done.stdout.strip()

    def clone(self, *tags):
        """Make the clone one of git, with an origin that has these releases and one commit more."""
        origin = self.top / "origin.git"
        self.git(*INIT, "--quiet", "--bare", "--initial-branch=main", str(origin), where=self.top)
        self.git(*INIT, "--quiet", "--initial-branch=main")
        self.git("remote", "add", "origin", str(origin))
        for tag in tags:
            (self.root / "VERSION").write_text(tag[1:] + "\n")
            self.commit(tag)
            self.git("tag", tag)
        (self.root / "later.txt").write_text("later\n")
        self.commit("later")
        self.git("push", "--quiet", "--tags", "origin", "main")

    def commit(self, text):
        self.git("add", "--all")
        self.git("commit", "--quiet", "--message", text)

    def gone(self):
        shutil.rmtree(self.top)
