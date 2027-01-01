"""The job of launchd that keeps the week of Claude Code fresh while no terminal is open.

delegation/week.py is the program. This file runs with the old Python of Apple too, see mac.py.
"""

from __future__ import annotations

import getpass
import os
import plistlib
import shlex
import shutil
import sys
import time
from pathlib import Path

from setup_kit import mac

LABEL = "shoestring-factory.week-of-claude"
PROGRAM = mac.ROOT / "delegation/week.py"
# Where the gauge reads the week: WEEK_FILES of delegation/fuel.py. A test compares them.
FILES = (".claude/week-left.txt", ".claude/week-reset.txt")
EVERY_SECONDS = 600
OLD_SECONDS = 3600
# launchd gives a job only the first four. An installer can put claude, and the node it runs on,
# into the others.
PLACES = "/usr/bin:/bin:/usr/sbin:/sbin:/opt/homebrew/bin:/usr/local/bin"
# So long may launchd take to end a job.
SECONDS = 5


def path():
    return Path.home() / f"Library/LaunchAgents/{LABEL}.plist"


def domain():
    return f"gui/{os.getuid()}"


def target():
    return f"{domain()}/{LABEL}"


def python():
    """Return the Python that runs this, by the name that stays when it is updated."""
    found = shutil.which("python3")
    same = found and os.path.realpath(found) == os.path.realpath(sys.executable)
    return found if same else sys.executable


def text(claude, home):
    """Return the settings of the job.

    Args:
        claude: The program to ask.
        home: The home of Claude Code that T3 Code names, or nothing. Its sign-in belongs to it.
    """
    # Claude Code finds its sign-in in the keychain only with USER.
    variables = {
        "PATH": f"{Path(claude).parent}:{PLACES}",
        "USER": getpass.getuser(),
        **({mac.VENDORS["anthropic"].variable: home} if home else {}),
    }
    held = {
        "Label": LABEL,
        "ProgramArguments": [python(), "-B", str(PROGRAM), claude],
        "EnvironmentVariables": variables,
        "StartInterval": EVERY_SECONDS,
        "RunAtLoad": True,
    }
    return plistlib.dumps(held).decode("utf-8")


def read():
    """Return the settings of the job on this Mac, or an empty table. A broken one: ValueError."""
    try:
        held = plistlib.loads(path().read_bytes())
        if not all(isinstance(word, str) for word in held["ProgramArguments"][:3]):
            raise ValueError("its program is no text")
        held["ProgramArguments"][2]
    except FileNotFoundError:
        return {}
    except Exception as error:  # plistlib raises errors of many kinds, those of expat too
        raise ValueError(f"{path()}: {type(error).__name__}") from error
    return held


def status_line(settings, ours):
    """Say whether the status line in the settings of Claude Code writes the week.

    Its command, or a file in it, names both files. When neither does but the files are there and
    no job of ours could have written them, a program behind the status line may have.
    """
    command = mac.table(settings, "statusLine").get("command")
    if not isinstance(command, str):
        return False
    try:
        words = shlex.split(command)
    except ValueError:
        words = command.split()
    texts = [command]
    for word in words:
        file = Path(os.path.expandvars(os.path.expanduser(word)))
        if file.is_file():
            texts.append(file.read_text(encoding="utf-8", errors="replace"))
    if any(all(Path(name).name in one for name in FILES) for one in texts):
        return True
    return not ours and age() is not None


def age():
    """Return how many seconds ago the older of both files was read, or None without them."""
    try:
        return time.time() - min((Path.home() / name).stat().st_mtime for name in FILES)
    except OSError:
        return None


def loaded():
    """Return whether launchd has the job, or None when it does not answer."""
    code = mac.ask("launchctl", "print", target()).code
    return None if code is None else code == 0


def load():
    """Let launchd run the job as its file says now. Raises Refused when it does not."""
    from factory_settings import Refused

    unload()
    said = mac.ask("launchctl", "bootstrap", domain(), str(path()))
    if said.code != 0:
        raise Refused(
            f"REFUSED: every file is written, but launchd does not take {path()}: "
            f"{said.text or 'no answer'}. Run this again while you are signed in on the screen"
        )


def unload():
    """Take the job out of launchd, if it is there. Raises Refused when it stays."""
    from factory_settings import Refused

    if loaded() is False:
        return
    said = mac.ask("launchctl", "bootout", target())
    end = time.monotonic() + SECONDS
    while loaded() is not False:
        if time.monotonic() > end:
            why = said.text or "no answer"
            raise Refused(f"REFUSED: launchd keeps the job {LABEL}: {why}")
        time.sleep(0.1)
