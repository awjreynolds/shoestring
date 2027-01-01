"""The one reader for the settings file of the factory. It refuses a missing or unknown key by name.

Each program names the tables that it reads and is strict inside them. A name outside all tables
that it does not know belongs to another program. It is no fault.

A program that calls `chosen` knows two words: `--settings FILE` names the file, else the variable
FACTORY_SETTINGS does. `--paths` prints what the program would read and write, and does nothing.
"""

import os
import re
import sys
import tomllib
from pathlib import Path

NUMBER = (int, float)
# LIMIT: a number of minutes that lets something happen within a year.
# PATTERN: a regular expression.
# PLACE: a folder or file. Without its full path it would depend on the folder of each call.
LIMIT, PATTERN, PLACE, YEAR = "limit", "pattern", "place", 366 * 24 * 60
PLAIN = {LIMIT: NUMBER, PATTERN: str, PLACE: str}
NAMES = {dict: "table", list: "list", str: "text", NUMBER: "number"}


class Refused(SystemExit):
    """A reason to stop. A program that does not catch it ends with this text and code 1."""


# In a form: the table also holds keys of other programs. Only the named ones are judged.
OTHERS = "*?"
LANE = {"name": str, "kind": str, "quiet_minutes": LIMIT}
LANES = dict.fromkeys(("dot", "machines", "merge", "programs"), LANE)
LANES["workers"] = LANE | {"fuel": str, "instances": [str]}
# A key with ? at its end may be absent. The key `str` stands for any name.
PULSE = {
    "state": PLACE,
    "repository": str,
    "checkout": PLACE,
    **dict.fromkeys(("every_minutes", "repeat_minutes"), LIMIT),
    "lanes": [{"by kind": LANES}],
    "programs": [{"name": str, "minutes": LIMIT, "mark?": PLACE}],
    "threads": {
        "title": PATTERN,
        "word?": str,
        "queue": PLACE,
        "started": PLACE,
        "gauge": [str],
    },
    "dot?": {
        "labels": [str],
        "order": PLACE,
        "named": PATTERN,
        "folders": [PLACE],
        "files": PATTERN,
    },
    "machines?": {
        "workflow": str,
        "approved": PLACE,
        "title": PATTERN,
        "run_minutes": LIMIT,
        "main_workflows": {str: NUMBER},
        "needs": [{"base": str, "suites": [str], "changed": PATTERN}],
    },
    "merge": {"base": str, "branch": PATTERN},
}
DOOR = {"door": {"words": PLACE, "author_email?": str}}
COMMAND = {"name": str, "command": [str]}
ROUNDS = {"lead": {"folder": PLACE, "children?": [COMMAND], OTHERS: str}}
WATCH_DOT = {
    "dot": {"order": PLACE, "folders": [PLACE], OTHERS: str},
    "paths": {"folder": PLACE, OTHERS: str},
}


def faults(value, form, name=""):
    """Say what in a value differs from its form, each with the full name of the key."""
    want = next((kind for kind in (dict, list) if isinstance(form, kind)), None)
    want = want or PLAIN.get(form, form)
    if not isinstance(value, want) or isinstance(value, bool):
        yield f"{name} must be a {NAMES[want]}"
    elif want is list:
        for place, item in enumerate(value, 1):
            yield from faults(item, form[0], f"{name}[{place}]")
    elif want is dict:
        yield from table_faults(value, form, f"{name}." if name else "")
    elif want is NUMBER and not (form == LIMIT and value == 0) and 0 <= value <= YEAR:
        return
    elif want is NUMBER:
        yield f"{name} must be a number {'above' if form == LIMIT else 'from'} 0 up to {YEAR}"
    elif form == PLACE and not value.startswith("/"):
        yield f"{name} must be a full path that begins with /"
    elif form == PATTERN:
        yield from pattern_faults(value, name)


def pattern_faults(value, name):
    try:
        re.compile(value)
    except re.error as error:
        yield f"{name} is no regular expression: {error}"


def table_faults(value, form, prefix):
    if "by kind" in form:
        form = form["by kind"].get(str(value.get("kind")))
        if not form:
            yield f"{prefix}kind must be one of: {', '.join(LANES)}"
            return
    if str in form:
        form = dict.fromkeys(value, form[str])
    known = {key.removesuffix("?"): key for key in form}
    for key, written in known.items():
        if key in value:
            yield from faults(value[key], form[written], prefix + key)
        elif not written.endswith("?"):
            yield f"missing key: {prefix}{key}"
    if prefix and OTHERS not in form:
        yield from (f"unknown key: {prefix}{key}" for key in value.keys() - known.keys())


def read(path, form):
    """Return the settings in a file, or raise Refused with every wrong key."""
    try:
        settings = tomllib.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise Refused(f"REFUSED: cannot read the settings {path}: {error}") from error
    if wrong := sorted(faults(settings, form)):
        raise Refused(f"REFUSED: the settings {path} are refused: {'; '.join(wrong)}")
    return settings


def push_fault(settings):
    """A command belongs above all tables, including arrays of tables."""
    pending = list(settings.values())
    while pending:
        item = pending.pop()
        if isinstance(item, dict):
            if "before_push" in item:
                break
            pending.extend(item.values())
        elif isinstance(item, list):
            pending.extend(item)
    else:
        if "before_push" not in settings:
            return ""
        command = settings["before_push"]
        if (
            isinstance(command, list)
            and command
            and all(isinstance(arg, str) and "\0" not in arg for arg in command)
            and command[0]
        ):
            return ""
    return "put before_push before the first table as a nonempty list of strings starting with a program"


def chosen():
    """Return the settings file of this call and take its two words out of sys.argv.

    A second call returns the same file, and so does a call in a child, in any folder. A call that
    names two files is refused before anything changes.
    """
    words = sys.argv[1:]
    if sum(word.partition("=")[0] == "--settings" for word in words) > 1:
        raise Refused("REFUSED: --settings may stand in a call only once")
    name = os.environ.get("FACTORY_SETTINGS")
    for place, word in enumerate(words):
        if word == "--settings" and place + 1 == len(words):
            raise Refused("REFUSED: --settings names no file")
        if word == "--settings" or word.startswith("--settings="):
            name = words[place + 1] if word == "--settings" else word.partition("=")[2]
            del sys.argv[place + 1 : place + 2 + (word == "--settings")]
            break
    if not name:
        raise Refused("REFUSED: no settings file. Name it with --settings or FACTORY_SETTINGS")
    os.environ["FACTORY_SETTINGS"] = os.path.abspath(name)
    return Path(os.environ["FACTORY_SETTINGS"])


def runs_long_checks(command):
    """Whether a command starts hosted.py as the program, not to ask or show something."""
    return command[-1:] == ["run"] and "hosted.py" in [Path(word).name for word in command]


def wants_paths():
    """Return whether this call only asks for the paths."""
    return "--paths" in sys.argv[1:]


def show(reads, writes):
    """Print each path that a program would read or write, with the settings themselves."""
    rows = {f"read {path}" for path in [chosen(), *reads]} | {f"write {path}" for path in writes}
    print("\n".join(sorted(rows)))
