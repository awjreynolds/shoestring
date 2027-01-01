"""Whether the user allowed merges in this project, by the line `merge = ...` in the note of grants.

A new project begins with `merge = false`. In a project of the kit, whose state has an owner.json,
only the line `merge = true` allows merges. In an older one a note without the line sets no limit.
"""

import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import state_owner


def merges(lead):
    """Return whether pull requests may be merged. Any other word than `true` means no.

    Args:
        lead: the folder with the notes, `folder` under `[lead]` in the settings.
    """
    text = (Path(lead) / "grants.md").read_text(encoding="utf-8")
    said = re.findall(r"^[ \t]*merge[ \t]*=[ \t]*(.*?)[ \t]*$", text, re.MULTILINE | re.IGNORECASE)
    if not said:
        return state_owner.owner(lead) is None
    return all(word.lower() == "true" for word in said)


def advises(lead):
    """Return whether a program may name an approval as the next step.

    It is as `merges`, and a project from before the kit may lack the note.
    """
    try:
        return merges(lead)
    except FileNotFoundError:
        return state_owner.owner(lead) is None
