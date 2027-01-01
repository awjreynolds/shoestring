"""Whose state a folder holds. A project of the kit marks its state folder with `owner.json`.

The mark names the repository and the checkout. It counts for everything below its folder. A program
asks this before it reads a state as its own, writes there or stops a program that it names. A page
or a note there that is a link out of the folder is refused too: it would mix two projects. A folder
without a mark belongs to a project from before the kit.
"""

import json
from pathlib import Path

MARK = "owner.json"
KEYS = ("repository", "checkout")
# What the settings call their own state, by table and key.
PLACES = (
    ("lead", "folder"),
    ("lead", "prompts"),
    ("paths", "folder"),
    ("paths", "goal"),
    ("threads", "queue"),
    ("threads", "started"),
    ("state",),
)


def mark(place):
    """Return the text of the mark for the state of one project."""
    return json.dumps({key: str(place[key]) for key in KEYS}, indent=1) + "\n"


def top(path):
    """Return the folder of the nearest mark above a path, or nothing."""
    path = Path(path).resolve()
    return next((one for one in (path, *path.parents) if (one / MARK).is_file()), None)


def owner(path):
    """Return what the nearest mark above a path says, or nothing. A broken mark is an error."""
    folder = top(path)
    if folder is None:
        return None
    told = json.loads((folder / MARK).read_text(encoding="utf-8"))
    return {key: str(told[key]) for key in KEYS}


def named(settings):
    """Return each folder and file that the settings call the state of their project."""
    found = []
    for words in PLACES:
        value = settings
        for word in words:
            value = value.get(word, {}) if isinstance(value, dict) else {}
        found += value if isinstance(value, list) else [value] if isinstance(value, str) else []
    return found


def link_out(settings):
    """Return a page or note that is a link out of the marked folder of its state, or nothing.

    It looks into each folder in which a page, a note or a file of the programs lies.
    """
    folders = set()
    for place in map(Path, named(settings)):
        folders |= {place if place.is_dir() else place.parent, place / "briefs"}
    for folder in folders:
        state = top(folder)
        for path in folder.iterdir() if state and folder.is_dir() else ():
            if path.is_symlink() and not path.resolve().is_relative_to(state):
                return path
    return None


def stranger(settings, marked=False):
    """Say why the state in the settings is not that of their project. An empty text: it is.

    Args:
        settings: the settings of one project.
        marked: refuse a state without a mark too, as the programs of the kit do.
    """
    checkout = Path(str(settings.get("checkout", ""))).resolve()
    for place in named(settings):
        try:
            told = owner(place)
        except (OSError, ValueError, KeyError, TypeError) as error:
            return f"the mark {MARK} above {str(place)!r} cannot be read: {error!r}"
        if told is None and marked:
            return f"{place} has no mark {MARK} above it, so nobody knows whose it is"
        if told is None:
            continue
        if (told["repository"], Path(told["checkout"]).resolve()) != (
            settings.get("repository"),
            checkout,
        ):
            return (
                f"{place} holds the state of {told['repository']} in {told['checkout']}, not of "
                f"{settings.get('repository')} in {settings.get('checkout')}"
            )
    try:
        link = link_out(settings)
    except OSError as error:
        return f"the state folder cannot be read: {error}"
    return f"{link} is a link out of the state folder, to {link.resolve()}" if link else ""
