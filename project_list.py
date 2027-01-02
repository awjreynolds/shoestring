"""The projects of the factory on this machine: the list, and what lives of each.

The list is `[[projects]]` in the settings file of the machine. It lies outside every checkout, so
no push carries it. A project stays in it after its end. Whether one works is read, never stored.
"""

import collections
import errno
import os
import re
import shlex
import stat
import subprocess
import sys
import tomllib
from pathlib import Path
from typing import NamedTuple

import checkout
import factory_settings

HERE = Path(__file__).resolve().parent
sys.path.append(str(HERE / "loop"))
import state_owner

VARIABLE = "FACTORY_MACHINE"
PLACE = "~/.config/shoestring/machine.toml"
OTHERS = factory_settings.OTHERS
ENTRY = {
    "name": str,
    "checkout": factory_settings.PLACE,
    "settings": factory_settings.PLACE,
    "slots": factory_settings.NUMBER,
    OTHERS: str,
}
OWN = factory_settings.ROUNDS | {
    "programs?": [{"name": str, "mark?": factory_settings.PLACE, OTHERS: str}],
    "checkout?": factory_settings.PLACE,
}
FORMS = {"lanes": factory_settings.PULSE, "door": factory_settings.DOOR}
SECONDS = 30
# No file that a session reads at its start is longer in bytes.
SIZE = 1_000_000
reason = checkout.reason


class Project(NamedTuple):
    """One entry of the list. `why` says what is wrong with it, and then the rest may be empty."""

    name: str
    checkout: str = ""
    settings: str = ""
    why: str = ""
    folder: Path = Path()
    commands: tuple[list[str], ...] = ()
    marks: tuple[Path, ...] = ()
    # The user said that this one goes before the others.
    first: bool = False


def place(named):
    """Return the settings file of the machine: the named one, the variable, or the fixed place.

    A file that somebody named must be there. Without one at the fixed place the list is empty.
    """
    if named := named or os.environ.get(VARIABLE):
        file = Path(os.path.abspath(named))
        if not file.is_file():
            raise factory_settings.Refused(f"REFUSED: there is no settings file {file}")
        return file
    return Path(PLACE).expanduser()


def beginning(file, size):
    """Return the first bytes of a regular file. Another kind, such as a pipe, is refused.

    Opening it waits for nobody.
    """
    with open(os.open(file, os.O_RDONLY | os.O_NONBLOCK), "rb") as source:
        if not stat.S_ISREG(os.fstat(source.fileno()).st_mode):
            raise OSError(errno.EINVAL, "it is not a regular file", str(file))
        return source.read(size)


def whole(file):
    """Return the text of a regular file. One that is too long is refused, never cut."""
    text = beginning(file, SIZE + 1)
    if len(text) > SIZE:
        raise OSError(errno.EFBIG, f"it is longer than {SIZE} bytes", str(file))
    return text.decode("utf-8")


def same(path):
    """Return what is equal for two names of one file or folder."""
    try:
        found = os.stat(path)
    except OSError:
        return os.path.realpath(path)
    return found.st_dev, found.st_ino


def short(text, width):
    """Return a text as one line that fits, without signs that a terminal obeys."""
    text = " ".join("".join(sign if sign.isprintable() else " " for sign in text).split())
    return text if len(text) <= width else text[: width - 1] + "…"


def table_faults(settings):
    """Judge optional tables without following any paths from the settings."""
    for key, form in FORMS.items():
        if key in settings:
            yield from factory_settings.faults(settings, form)


def project(row, number, names):
    """Return one entry with what its own settings say, or with the reason why that fails."""
    name = row.get("name") if isinstance(row, dict) else None
    if not isinstance(name, str) or not name:
        name = f"project {number}"
    if wrong := sorted(factory_settings.faults(row, ENTRY, f"projects[{number}]")):
        return Project(name, why="; ".join(wrong))
    known = Project(name, row["checkout"], row["settings"])
    if names[name] > 1:
        return known._replace(why="the list holds this name more than once")
    if not Path(row["checkout"]).is_dir():
        return known._replace(why=f"there is no folder {row['checkout']}")
    try:
        whole(row["settings"])
        own = factory_settings.read(row["settings"], OWN)
    except factory_settings.Refused as error:
        return known._replace(why=reason(error))
    except (OSError, ValueError) as error:
        return known._replace(why=f"cannot read the settings {row['settings']}: {error}")
    if not own.get("checkout") or same(own["checkout"]) != same(known.checkout):
        why = (
            f"its settings {known.settings} belong to the checkout "
            f"{own.get('checkout') or '(none named)'}, and the list says {known.checkout}"
        )
        # A misplaced table header can take the checkout key out of the top level.
        return known._replace(why="; ".join([*table_faults(own), why]))
    if why := state_owner.stranger(own):
        return known._replace(why=why)
    children = own["lead"].get("children", [])
    started = {child["name"] for child in children}
    marks = [
        one["mark"] for one in own.get("programs", []) if one["name"] in started and "mark" in one
    ]
    return known._replace(
        folder=Path(own["lead"]["folder"]),
        commands=tuple(child["command"] for child in children),
        marks=tuple(map(Path, marks)),
    )


def apart(projects):
    """Return the projects. Those that share their settings or their state are broken, each one."""
    for key, what in (("settings", "settings file"), ("folder", "state folder")):
        groups = collections.defaultdict(list)
        for place, one in enumerate(projects):
            if os.path.isabs(named := getattr(one, key)):
                groups[same(named)].append(place)
        for group in groups.values():
            for place in group if len(group) > 1 else ():
                others = ", ".join(projects[other].name for other in group if other != place)
                why = projects[place].why or f"it has the same {what} as {others}"
                projects[place] = projects[place]._replace(why=why)
    return projects


def read(file, checks=None):
    """Return every project of the list. A broken entry is told by `why` and stops no other."""
    if not file.exists():
        return []
    try:
        machine = tomllib.loads(whole(file))
    except (OSError, ValueError) as error:
        raise factory_settings.Refused(f"REFUSED: cannot read the list {file}: {error}") from error
    rows = machine.get("projects", [])
    if not isinstance(rows, list):
        raise factory_settings.Refused(f"REFUSED: {file}: write each project under [[projects]]")
    names = collections.Counter(str(row.get("name")) for row in rows if isinstance(row, dict))
    if checks is not None and "first" in machine:
        first = short(str(machine["first"]), 40)
        command = "python3 -B machine/capacity.py"
        if file != Path(PLACE).expanduser():
            command += f" --settings {shlex.quote(str(file))}"
        action = f"Before removing {first}, clear priority"
        if not names[first]:
            action = f"Build queue blocked. Priority names missing project {first}. Clear priority"
        checks.append(f"{action} with {command} first --none")
    projects = apart([project(row, number, names) for number, row in enumerate(rows, 1)])
    return [one._replace(first=one.name == machine.get("first")) for one in projects]


def live(one, standing=None):
    """Return the number and name of each live loop program of a project, as rounds.py sees them."""
    command = [sys.executable, "-B", HERE / "loop/rounds.py", "--settings", one.settings]
    try:
        done = subprocess.run(command, capture_output=True, text=True, timeout=SECONDS, check=False)
    except subprocess.TimeoutExpired as error:
        raise factory_settings.Refused("REFUSED: rounds.py gave no answer") from error
    if done.returncode:
        last = (done.stderr.strip() or "it said nothing").splitlines()[-1]
        raise factory_settings.Refused(f"REFUSED: rounds.py: {reason(last)}")
    if standing is None:
        return {pid: name for name, pid in re.findall(r"([\w.-]+), process (\d+)", done.stdout)}
    line = done.stdout.partition("\n")[0]
    rows = re.findall(r"([\w.-]+), process (\d+): (current|old|unknown)\b", line)
    if not rows and line != "No program of the loop lives":
        raise factory_settings.Refused("REFUSED: rounds.py gave no program list")
    standing.update({pid: status for _, pid, status in rows})
    return {pid: name for name, pid, _ in rows}
