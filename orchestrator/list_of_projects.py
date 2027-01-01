"""The list of the projects of this Mac: `[[projects]]` in the settings file of the machine."""

import itertools
import json
import os
import re
import tomllib
from pathlib import Path

from kit import Refused, state_owner

PLACE, VARIABLE = ".config/shoestring-factory/machine.toml", "FACTORY_MACHINE"
NAMING = (
    "A project is named after the folder of its checkout. When another project has that name, the "
    "folder above goes in front of it, and when that is taken too, a number goes behind"
)
# The build queue takes no longer name, and it calls all folders of no project so.
LONGEST, NOBODY = 20, "others"


def place():
    """Return the settings file of the machine, with its full path."""
    named = os.environ.get(VARIABLE)
    return Path(os.path.abspath(named)) if named else Path.home() / PLACE


def row(name, checkout, settings):
    """Return the entry of one project."""
    return {"name": name, "checkout": str(checkout), "slots": 0, "settings": str(settings)}


def same(one, other):
    return os.path.realpath(one) == os.path.realpath(other)


def names(checkout):
    """Yield the names that a project may get, in the order of NAMING."""
    folder, above = Path(checkout).name, Path(checkout).parent.name
    found = []
    for text in (folder, f"{above} {folder}"):
        plain = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
        found.append(plain[:LONGEST].rstrip("-") or "project")
    yield from found
    for number in itertools.count(2):
        tail = f"-{number}"
        yield found[1][: LONGEST - len(tail)].rstrip("-") + tail


def marks(states):
    """Return the owner of each state folder by its name. One without a whole mark has none.

    A name that begins with a dot is no project: new-project.py makes a new folder under one.
    """
    found = {}
    for folder in states.glob("[!.]*"):
        try:
            found[folder.name] = state_owner.owner(folder)
        except (OSError, ValueError, KeyError, TypeError):
            found[folder.name] = None
    return found


def name(path, states, own):
    """Return the name of a project: that of its state or its entry, else the first free one.

    Args:
        path: the list.
        states: the folder in which each project has its state folder.
        own: the repository and the checkout of this project.
    """
    owners = marks(states)
    for folder, told in owners.items():
        if told and same(told["checkout"], own["checkout"]):
            return folder
        if told and told["repository"].lower() == own["repository"].lower():
            raise Refused(
                f"REFUSED: {own['repository']} has a project already, {folder}, for "
                f"{told['checkout']}. Two projects cannot lead one repository"
            )
    taken = {NOBODY}
    for known in entries(path):
        file = Path(str(known.get("settings", "")))
        there = file.parent.name if same(file.parent.parent, states) else ""
        if not same(known["checkout"], own["checkout"]):
            taken |= {known["name"], there}
        elif there:
            return there
    taken |= {folder for folder, told in owners.items() if told}
    return next(name for name in names(own["checkout"]) if name not in taken)


def called(path, own, folder):
    """Return in words what the list calls a project, or will call it, and why."""
    for known in entries(path):
        if same(known["checkout"], own["checkout"]):
            return f"{known['name']}, as the list says"
    return f"{folder}. {NAMING}"


def listed(known, new, path):
    """Return whether an entry is the one of this project. One that stands in its way is refused."""
    own = same(known["checkout"], new["checkout"])
    settings = known.get("settings", "")
    if own and settings != new["settings"]:
        raise Refused(
            f"REFUSED: {path} has {new['checkout']} with the settings {settings or '(none)'}. "
            f"Restore the original state folder and its list entry together. "
            "Changing the settings path alone leaves the old paths in the project"
        )
    if not own and known["name"] == new["name"]:
        raise Refused(
            f"REFUSED: {path} has the name {new['name']} for {known['checkout']}. Two projects of "
            "one name cannot stand there"
        )
    if not own and settings and same(settings, new["settings"]):
        raise Refused(
            f"REFUSED: {path} has the settings {settings} for {known['checkout']}. One settings "
            "file belongs to one project"
        )
    return own


def joined(path, new):
    """Return the whole text of the list with a new entry, or nothing when the entry is there."""
    text = path.read_text(encoding="utf-8")
    fields = "\n".join(f"{key} = {json.dumps(new[key], ensure_ascii=False)}" for key in new)
    gap = "\n" * (2 - text.endswith("\n"))
    more = f"{text}{gap}[[projects]]\n{fields}\n"
    try:
        # Each entry is judged, also after the own one.
        found = [listed(known, new, path) for known in tomllib.loads(text).get("projects", [])]
        if any(found):
            return ""
        tomllib.loads(more)
    except (ValueError, KeyError, TypeError, AttributeError) as error:
        raise Refused(f"REFUSED: cannot add to the list {path}: {error}. Repair it") from error
    return more


def entries(path):
    """Return every project in the list, each with a name and a checkout."""
    try:
        rows = tomllib.loads(path.read_text(encoding="utf-8")).get("projects", [])
        for known in rows:
            os.path.realpath(known["checkout"]), known["name"].lower()
    except (ValueError, KeyError, TypeError, AttributeError) as error:
        raise Refused(f"REFUSED: cannot add to the list {path}: {error}. Repair it") from error
    return rows
