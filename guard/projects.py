"""The projects that the guard protects, and which of them holds a folder.

They stand in `[[projects]]` of the settings file of the machine. This repository always counts.
Without a sound list the project in `git config factory.settings` of this repository counts too.
"""

import functools
import os
import re
import stat
import sys
import tomllib
from pathlib import Path
from typing import NamedTuple

ROOT = Path(__file__).resolve().parent.parent
VARIABLE = "FACTORY_MACHINE"
PLACE = "~/.config/shoestring-factory/machine.toml"
TREES = "~/.t3/worktrees"
LINKED = re.compile(r"gitdir: (.+)/worktrees/[^/\n]+\n?")
# The line that `git config factory.settings FILE` writes.
NAMED = re.compile(r"^\[factory\]\n(?:\s+.*\n)*?\s+settings = (.+)$", re.MULTILINE)


class Own(NamedTuple):
    """What the guard needs from the settings of a project. Each may be missing."""

    checkout: str = ""
    # The folder of its state, where a worker has its reports.
    folder: str = ""
    refusals: str = ""
    # Finds the number of a job in the name of its branch.
    branch: str = ""
    before_push: tuple[str, ...] = ()
    push_error: str = ""


class Project(NamedTuple):
    checkout: Path
    settings: str = ""

    @property
    def own(self):
        return own(self.settings)


class Place(NamedTuple):
    """A worktree or checkout, and its project: None when no sound list names one."""

    root: Path
    project: Project | None


@functools.cache
def own(file):
    """Return what a settings file says. Nothing in it is known when it is missing or wrong."""
    if not file:
        return Own()
    sys.path.insert(0, str(ROOT))
    import factory_settings as form

    paths = {"folder?": form.PLACE, "refusals?": form.PLACE, form.OTHERS: str}
    merge = {"branch?": form.PATTERN, form.OTHERS: str}
    try:
        if not stat.S_ISREG(os.stat(file).st_mode):
            return Own(push_error=f"settings {file} is not a regular file")
        said = form.read(file, {"checkout?": form.PLACE, "paths?": paths, "merge?": merge})
    except FileNotFoundError:
        return Own()
    except form.Refused as error:
        return Own(push_error=str(error))
    except (OSError, ValueError, RecursionError) as error:
        return Own(push_error=f"cannot read settings {file}: {error}")
    paths, merge = said.get("paths", {}), said.get("merge", {})
    folder = os.path.normpath(paths["folder"]) if "folder" in paths else ""
    found = said.get("checkout", ""), folder, paths.get("refusals", ""), merge.get("branch", "")
    if why := form.push_fault(said):
        return Own(*found, push_error=f"{file}: {why}")
    return Own(*found, tuple(said.get("before_push", ())))


def linked(folder):
    """Return the repository of a linked worktree, or None for every other folder."""
    try:
        found = LINKED.fullmatch((folder / ".git").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return Path(os.path.realpath(os.path.join(folder, found[1]))) if found else None


def repository(folder):
    """Return the repository in which git works from a folder, or None when nothing shows it."""
    if not os.path.isdir(folder):
        return None
    real = Path(os.path.realpath(folder))
    root = next((one for one in (real, *real.parents) if (one / ".git").exists()), None)
    if root is None:
        return None
    return Path(os.path.realpath(root / ".git")) if (root / ".git").is_dir() else linked(root)


def worktrees(repository):
    """Return the path of each linked worktree that a repository names and that names it back."""
    found = []
    for file in repository.glob("worktrees/*/gitdir"):
        try:
            named = file.read_text(encoding="utf-8").strip()
        except (OSError, ValueError):
            continue
        tree = os.path.dirname(os.path.normpath(os.path.join(file.parent, named)))
        if linked(Path(tree)) in (None, repository):
            found.append(tree)
    return found


def main_checkout(folder):
    """Return the checkout to which a linked worktree belongs, or None."""
    repository = linked(folder)
    return repository.parent if repository and repository.name == ".git" else repository


def machine_file():
    named = os.environ.get(VARIABLE)
    return Path(os.path.abspath(named)) if named else Path(PLACE).expanduser()


def listed(file):
    """Return the projects of the list, and whether all of it could be read."""
    try:
        rows = tomllib.loads(file.read_text(encoding="utf-8"))["projects"] if file.is_file() else []
    except (OSError, ValueError, KeyError, RecursionError):
        rows = []
    found = []
    for row in rows if isinstance(rows, list) else []:
        checkout = row.get("checkout") if isinstance(row, dict) else None
        if isinstance(checkout, str) and os.path.isabs(checkout) and "\0" not in checkout:
            settings = row.get("settings")
            named = settings if isinstance(settings, str) and os.path.isabs(settings) else ""
            found.append(Project(Path(os.path.realpath(checkout)), named))
    return found, bool(found) and len(found) == len(rows)


def configured(factory):
    """Return the project whose settings file this repository names for its door, or nothing.

    It reads the file of git itself, because starting git would double the time of each command.
    """
    repository = linked(factory) or factory / ".git"
    try:
        found = NAMED.search((repository / "config").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    file = found[1].strip().strip('"') if found else ""
    checkout = own(file).checkout
    return [Project(Path(os.path.realpath(checkout)), file)] if checkout else []


class Projects:
    """All projects of this machine. `sound` says whether the whole list could be read."""

    def __init__(self, found, factory, top, sound=True):
        self.factory, self.top, self.sound = factory, top, sound
        self.all = list(found)
        if factory not in [project.checkout for project in self.all]:
            self.all.append(Project(factory))

    def trees(self, project):
        """Return the folder in which T3 Code makes the worktrees of a project."""
        return self.top / project.checkout.name

    def holder(self, folder):
        """Return the place that holds a folder, or None when it belongs to no known project."""
        folder = Path(folder)
        if self.top in folder.parents:
            return self.worktree(folder.relative_to(self.top).parts)
        holding = [
            project
            for project in self.all
            if project.checkout == folder or project.checkout in folder.parents
        ]
        nearest = max(holding, key=lambda project: len(project.checkout.parts), default=None)
        return Place(nearest.checkout, nearest) if nearest else None

    def worktree(self, parts):
        """Return the place of a worktree of T3 Code. Its own .git goes before the folder name."""
        if len(parts) < 2:
            return None
        root = self.top / parts[0] / parts[1]
        repository = linked(root)
        for project in self.all:
            its = project.checkout
            if its.name == parts[0] and repository in (None, linked(its) or its / ".git"):
                return Place(root, project)
        return None if self.sound else Place(root, None)

    def shared(self, project):
        """Return every project whose worktrees lie in the same folder."""
        return [one for one in self.all if one.checkout.name == project.checkout.name]


def read():
    """Return the projects of this machine. It reads the list once and never fails."""
    factory = main_checkout(ROOT) or ROOT
    found, sound = listed(machine_file())
    if not sound:
        known = [project.checkout for project in found]
        found += [one for one in configured(factory) if one.checkout not in known]
    return Projects(found, factory, Path(os.path.realpath(os.path.expanduser(TREES))), sound)
