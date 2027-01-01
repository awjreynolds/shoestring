"""What the setup knows about this Mac: where the settings lie, and what a program answers.

This file and checks.py also run with the old Python that Apple ships, to say that it is too old.
"""

from __future__ import annotations

import importlib
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
from pathlib import Path
from typing import NamedTuple

ROOT = Path(__file__).resolve().parent.parent
NEXT = "python3 -B orchestrator/new-project.py CHECKOUT --check 'COMMAND'"
SECONDS = 10
# What a slim worker of Codex gets first. With it Codex lists no server of a plugin.
NO_PLUGINS = "features.plugins=false"
GIGABYTE = 2**30
# The most that the queue takes, as in machine/shares.py.
MOST_SLOTS = 10


class Guard(NamedTuple):
    """A program that looks at each shell command before it runs, and its hook."""

    title: str
    file: Path
    timeout: int
    status: str


GUARDS = (
    Guard("guard", ROOT / "delegation/fuel_guard.py", 20, "Checking the fuel gauge"),
    Guard("never guard", ROOT / "guard/never_guard.py", 10, "Checking the never rules"),
)


class Vendor(NamedTuple):
    """What one vendor calls its things. `lead` is also the name of the driver in T3 Code."""

    title: str
    tool: str
    lead: str
    worker: str
    variable: str
    folder: str
    hooks: str
    install: str
    sign_in: str
    # So begin the names of the variables that can change who is signed in.
    own: tuple[str, ...]


VENDORS = {
    "anthropic": Vendor(
        "Claude Code",
        "claude",
        "claudeAgent",
        "claudeWorker",
        "CLAUDE_CONFIG_DIR",
        ".claude",
        "settings.json",
        "curl -fsSL https://claude.ai/install.sh | bash",
        "auth login",
        ("ANTHROPIC_", "CLAUDE_", "HOME"),
    ),
    "openai": Vendor(
        "Codex",
        "codex",
        "codex",
        "codexWorker",
        "CODEX_HOME",
        ".codex",
        "hooks.json",
        "curl -fsSL https://chatgpt.com/codex/install.sh | sh",
        "login",
        ("OPENAI_", "CODEX_", "HOME"),
    ),
}


class Answer(NamedTuple):
    """What a program said. `code` is None when it is absent or gave no answer in time."""

    code: int | None
    text: str
    absent: bool = False


def delegation(name):
    """Return a module of the delegation. It needs a new Python."""
    place = str(ROOT / "delegation")
    if place not in sys.path:
        sys.path.append(place)
    return importlib.import_module(name)


def config():
    return Path.home() / ".config/shoestring-factory"


def machine_file():
    named = os.environ.get("FACTORY_MACHINE")
    return Path(os.path.abspath(named)) if named else config() / "machine.toml"


def t3_settings():
    top = os.environ.get("T3CODE_HOME") or "~/.t3"
    return Path(top).expanduser() / "userdata/settings.json"


def tool(name):
    """Return the path of a program. The installers use ~/.local/bin, often not in PATH yet."""
    places = [os.environ.get("PATH", ""), str(Path.home() / ".local/bin")]
    return shutil.which(name, path=os.pathsep.join(places))


def ask(*words, **variables):
    """Run a program that only reads, and return its answer. It never waits for a key."""
    path = tool(words[0])
    if not path:
        return Answer(None, "", absent=True)
    try:
        done = subprocess.run(
            [path, *words[1:]],
            env={**os.environ, **variables},
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            errors="replace",
            timeout=SECONDS,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return Answer(None, "")
    return Answer(done.returncode, done.stdout.strip() or done.stderr.strip())


def facts(answer):
    """Return the JSON in an answer, or None."""
    try:
        return json.loads(answer.text)
    except ValueError:
        return None


def settings(path):
    """Return the table in a settings file, empty without a file, or raise ValueError."""
    try:
        found = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except json.JSONDecodeError as error:
        raise ValueError(f"line {error.lineno} is no JSON: {error.msg}") from None
    except UnicodeDecodeError:
        raise ValueError("it is no UTF-8 text") from None
    except OSError as error:
        raise ValueError(error.strerror) from None
    if not isinstance(found, dict):
        raise ValueError("it holds no table")  # noqa: TRY004, one kind of error for a broken file
    return found


def table(value, key):
    """Return a table inside of a table, or an empty one."""
    found = value.get(key) if isinstance(value, dict) else None
    return found if isinstance(found, dict) else {}


class Seat(NamedTuple):
    """How T3 Code starts the program of an instance: which one, and with which home.

    `home` is empty when T3 Code names none. A sign-in of Claude Code belongs to the exact path
    that is named, so naming the usual one is not the same as naming none.
    """

    vendor: str
    program: str
    home: str
    # The variables of the instance that can change its sign-in. Their values stay unread.
    variables: tuple[str, ...]

    def ask(self, *words):
        """Ask the program of this instance as T3 Code starts it."""
        named = {VENDORS[self.vendor].variable: self.home} if self.home else {}
        return ask(self.program, *words, **named)

    def command(self, words):
        """Return a command of the vendor as the user types it for this instance."""
        named = f"{VENDORS[self.vendor].variable}={shlex.quote(self.home)} " if self.home else ""
        return f"{named}{shlex.quote(self.program)} {words}"


def seat(vendor, instances, name):
    """Return how T3 Code starts an instance."""
    known, one = VENDORS[vendor], instances.get(name)
    config = table(one, "config")
    # The second home of Codex holds the sign-in only. All else lies in the first one.
    named = config.get("shadowHomePath") or config.get("homePath") or ""
    rows = one.get("environment") if isinstance(one, dict) else None
    names = [row.get("name", "") for row in rows or [] if isinstance(row, dict)]
    return Seat(
        vendor,
        os.path.expanduser(config.get("binaryPath") or known.tool),
        os.path.abspath(os.path.expanduser(named)) if named else "",
        tuple(sorted(name for name in names if name.startswith(known.own))),
    )


def folder(vendor, instances, lead):
    """Return the folder with the settings of the vendor that the lead instance uses."""
    known = VENDORS[vendor]
    own = table(instances.get(lead), "config").get("homePath")
    named = own or os.environ.get(known.variable)
    return Path(named).expanduser() if named else Path.home() / known.folder


def hook(guard):
    """Return the group of hooks that calls a guard, and nothing else.

    Python ends with 2 when it cannot open a file, and 2 refuses the command. So the shell looks
    first: without a guard that can be read the hook lets each command pass.
    """
    path = str(guard.file)
    file = f'"{path}"' if not re.search(r'[\\"$`]', path) else shlex.quote(path)
    call = {
        "type": "command",
        "command": f"[ ! -f {file} ] || [ ! -r {file} ] || python3 -B {file}",
        "timeout": guard.timeout,
        "statusMessage": guard.status,
    }
    return {"matcher": "Bash", "hooks": [call]}


def guards(found, guard):
    """Return each command before a shell command that calls this guard, from any clone."""
    groups = table(found, "hooks").get("PreToolUse")
    calls = [
        call
        for group in (groups if isinstance(groups, list) else [])
        if isinstance(group, dict) and isinstance(group.get("hooks"), list)
        for call in group["hooks"]
    ]
    commands = [call.get("command") for call in calls if isinstance(call, dict)]
    return [text for text in commands if isinstance(text, str) and guard.file.name in text]


def guard_file(command, guard):
    """Return the file of the guard in such a command."""
    try:
        words = shlex.split(command)
    except ValueError:
        words = command.split()
    named = [word for word in words if word.endswith(guard.file.name)]
    return Path(named[-1]).expanduser() if named else guard.file


def codex_servers(instances, name):
    """Return the servers that an instance of Codex can switch off and whether each is on, or None.

    That are those of its settings. A server that a plugin brings is not among them: it goes with
    the plugins, and Codex does not start when an argument names it.
    """
    home = str(folder("openai", instances, name))
    program = seat("openai", instances, name).program
    answer = ask(program, "-c", NO_PLUGINS, "mcp", "list", "--json", CODEX_HOME=home)
    rows = facts(answer) if answer.code == 0 else None
    if not isinstance(rows, list):
        return None
    return {row["name"]: row.get("enabled") is not False for row in rows if "name" in row}


def switched_off(arguments):
    """Return the names of the servers that launch arguments of Codex switch off."""
    return re.findall(r"mcp_servers\.([\w-]+)\.enabled=false", str(arguments))


def proposal(memory):
    """Return the build slots and the gigabytes for a job, from the memory in bytes.

    A Mac with 48 GB runs six slots with 14 GB for a job. The rule keeps both shares of the
    memory, up to the most slots that the queue takes.
    """
    size = memory // GIGABYTE
    return max(1, min(MOST_SLOTS, size // 8)), max(1, size * 14 // 48)
