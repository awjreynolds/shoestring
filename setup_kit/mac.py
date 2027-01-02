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
# It looks at each shell command of a worker before it runs.
GUARD = ROOT / "guard/worker_guard.py"
GUARD_SECONDS = 10
# A text in double quotes, and a table without another one in it, as the arguments of Codex hold
# them. The old Python cannot read TOML.
TEXT = r'"(?:[^"\\]|\\.)*"'
CALL = re.compile(rf'\{{(?:[^{{}}"]|{TEXT})*\}}')


class Vendor(NamedTuple):
    """What one vendor calls its things. `lead` is also the name of the driver in T3 Code."""

    title: str
    tool: str
    lead: str
    worker: str
    variable: str
    folder: str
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
    return Path.home() / ".config/shoestring"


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


def guard_command():
    """Return the command of the hook, which calls the guard of the workers.

    Python ends with 2 when it cannot open a file, and 2 refuses the command. So the shell looks
    first: without a guard that can be read the hook lets each command pass.
    """
    path = str(GUARD)
    file = f'"{path}"' if not re.search(r'[\\"$`]', path) else shlex.quote(path)
    return f"[ ! -f {file} ] || [ ! -r {file} ] || python3 -B {file}"


def claude_hooks():
    """Return the hooks for the settings file of a worker of Claude."""
    call = {"type": "command", "command": guard_command(), "timeout": GUARD_SECONDS}
    return {"PreToolUse": [{"matcher": "Bash", "hooks": [call]}]}


def codex_hook():
    """Return the same hook as words for the command line of Codex."""
    call = f'type="command",command={json.dumps(guard_command())},timeout={GUARD_SECONDS}'
    return "-c " + shlex.quote(f'hooks.PreToolUse=[{{matcher="Bash",hooks=[{{{call}}}]}}]')


def trust_command(instances, name):
    """Return the command that opens Codex with the hook, in the home of this instance."""
    home = table(instances.get(name), "config").get("homePath")
    own = os.path.abspath(os.path.expanduser(home)) if home else ""
    return seat("openai", instances, name)._replace(home=own).command(codex_hook())


def covers_bash(matcher):
    """Say whether a hook with this matcher looks at shell commands.

    Plain names with `|` between them are whole names. Everything else is a pattern.
    """
    if matcher in (None, "", "*"):
        return True
    if re.fullmatch(r"[\w|]+", str(matcher)):
        return "Bash" in matcher.split("|")
    try:
        return bool(re.search(str(matcher), "Bash"))
    except re.error:
        return False


def hook_commands(found):
    """Return each command that settings in JSON run before every shell command."""
    if isinstance(found, dict) and found.get("disableAllHooks"):
        return []
    groups = table(found, "hooks").get("PreToolUse")
    calls = [
        call
        for group in (groups if isinstance(groups, list) else [])
        if isinstance(group, dict) and isinstance(group.get("hooks"), list)
        if covers_bash(group.get("matcher"))
        for call in group["hooks"]
    ]
    # A call with `if` runs for some commands only. One with `async` cannot refuse a command.
    commands = [
        call.get("command")
        for call in calls
        if isinstance(call, dict) and "if" not in call and not call.get("async")
    ]
    return [text for text in commands if isinstance(text, str)]


def worker_hook(vendor, arguments):
    """Return the command that calls the guard in a worker with these launch arguments, or "".

    Raises:
        ValueError: The arguments or the settings file that they name are broken.
    """
    words = shlex.split(arguments)
    if vendor == "anthropic":
        files = words[words.index("--settings") + 1 :] if "--settings" in words else []
        commands = hook_commands(settings(Path(files[0]))) if files else []
    else:
        named = [word for word in words if word.startswith("hooks.PreToolUse=")]
        calls = CALL.findall(named[-1]) if named else []
        found = [
            re.search(f"command=({TEXT})", call)
            for call in calls
            if not re.search(r"\basync\s*=\s*true\b", re.sub(TEXT, "", call))
        ]
        commands = [json.loads(text[1]) for text in found if text]
    return next((text for text in commands if GUARD.name in text), "")


def guard_file(command):
    """Return the file of the guard in such a command."""
    return Path(shlex.split(command)[-1])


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
