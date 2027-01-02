"""Remove what a merged branch leaves: folder, branch on GitHub, place in the list of threads."""

import os
import sys
from pathlib import Path
from typing import NamedTuple

import job_rows
from job_rows import works
from own_repository import common, is_own

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import factory_settings
from factory_settings import OTHERS, PLACE

FORM = {
    "checkout": PLACE,
    "paths": {"folder": PLACE, "worktrees": PLACE, OTHERS: str},
    "train": {"work": str, "release?": str, OTHERS: str},
    "tidy?": {"disposable": [str]},
}
FILE = factory_settings.chosen()
SETTINGS = factory_settings.read(FILE, FORM)
FOLDER = Path(SETTINGS["paths"]["folder"])
PIN = FOLDER / job_rows.PROJECT_ID
KEPT = {SETTINGS["train"].get(name) for name in ("work", "release")}
CLEAN = "Folder, branch on GitHub and thread are cleaned up"


def disposable(settings):
    """Return the folders whose ignored files a project gives up, from the top of a worktree."""
    folders = []
    for place, name in enumerate(settings.get("tidy", {}).get("disposable", []), 1):
        folder = Path(name)
        if not folder.parts or folder.is_absolute() or ".." in folder.parts:
            raise factory_settings.Refused(
                f"REFUSED: the settings {FILE} are refused: tidy.disposable[{place}] must be a "
                f"folder below the top of the worktree, such as 'build', not {name!r}"
            )
        folders.append(folder)
    return folders


DISPOSABLE = disposable(SETTINGS)


def default_branch(git):
    """Return the default branch on GitHub. The settings need not name it."""
    found = git("ls-remote", "--symref", "origin", "HEAD").split()
    return found[1].removeprefix("refs/heads/") if found[:1] == ["ref:"] else ""


class Tree(NamedTuple):
    """A worktree as git lists it."""

    folder: Path
    head: str
    branch: str
    locked: str | None


def worktrees(git):
    """Return the worktrees of the checkout, never the main one."""
    found = []
    for block in git("worktree", "list", "--porcelain").split("\n\n")[1:]:
        said = {name: text for name, _, text in (one.partition(" ") for one in block.splitlines())}
        branch = said.get("branch", "").removeprefix("refs/heads/")
        found.append(Tree(Path(said["worktree"]), said["HEAD"], branch, said.get("locked")))
    return found


def twice(branch, git):
    """Return whether two folders have a branch checked out. The main checkout counts too."""
    rows = git("worktree", "list", "--porcelain").splitlines()
    return rows.count(f"branch refs/heads/{branch}") > 1


def folder_of(branch, git):
    """Return the worktree that has a branch checked out, never the main checkout, or None."""
    return next((tree.folder for tree in worktrees(git) if tree.branch == branch), None)


def threads_of(branch, folder, t3):
    """Return working or unsettled threads of a branch or its folder."""
    rows = job_rows.project_threads(SETTINGS, t3)
    if not rows:
        raise RuntimeError(
            f"{folder or branch} stays, T3 returned no threads. Check T3 before cleaning up"
        )
    found = []
    for row in rows:
        if not works(row) and row["settled"]:
            continue
        answer = t3("show", row["threadId"], "--messages", "1")
        place = answer.get("thread") if isinstance(answer, dict) else None
        if not isinstance(place, dict) or not {"worktreePath", "branch"} & place.keys():
            raise RuntimeError(
                f"{folder or branch} stays, T3 gave no location for thread {row['threadId']}. "
                "Check T3 before cleaning up"
            )
        path = place.get("worktreePath")
        here = Path(path).resolve() if folder and path else None
        busy_inside = here and works(row) and here.is_relative_to(folder.resolve())
        if place.get("branch") == branch or (here and here == folder.resolve()) or busy_inside:
            found.append(row)
    return found


def inner(folder):
    """Return the worktrees and repositories inside a folder at every depth, the deepest first.

    Git would delete those in an ignored folder without a question.
    """
    found = []
    for place, folders, files in os.walk(folder, onerror=unreadable):
        bare = "HEAD" in files and {"objects", "refs"} <= set(folders)
        if Path(place) != Path(folder) and (bare or ".git" in folders or ".git" in files):
            found.append(Path(place))
        folders[:] = [] if bare else [name for name in folders if name != ".git"]
    return sorted(found, reverse=True)


def unreadable(error):
    """Stop the search: what cannot be read could be a repository."""
    raise RuntimeError(f"cannot look for repositories in {error.filename}: {error.strerror}")


def is_helper(checkout, place):
    """Whether an inner worktree is of the checkout or of a repository in its build/."""
    own = common(place)
    return is_own(checkout, place) or bool(
        own and own.is_relative_to(Path(checkout).resolve() / "build")
    )


def kept(place, git):
    """Whether a branch or a tag still holds the commit of an inner worktree when it is gone."""
    commit = git("rev-parse", "HEAD", where=place)
    refs = ("refs/heads", "refs/remotes", "refs/tags")
    return bool(git("for-each-ref", "--count=1", f"--contains={commit}", *refs, where=place))


def output(path):
    """Recognise disposable output within one worktree, never across a nested worktree."""
    folders = path.parts[:-1]
    if {"node_modules", "target", ".venv", ".ruff_cache", ".pytest_cache"} & set(folders):
        return True
    if any(
        parent.name in {"build", "config"} and parent.parent.name == ".lake"
        for parent in path.parents
    ):
        return True
    if "build" in folders and path.suffix in {".o", ".a", ".so", ".dylib", ".class", ".pyc"}:
        return True
    if path.parent.name == "__pycache__":
        return path.suffix in {".pyc", ".pyo"}
    if path.parent.name == ".lake":
        return path.name in {"lakefile.olean", "lakefile.olean.trace", "lakefile.olean.lock"}
    return path.name == ".DS_Store"


def ignored(folder, git, given_up=()):
    """Return an ignored file that is neither build output nor below a folder in `given_up`.

    Git lists nested repositories as directories. Each gets its own preflight.
    """
    names = git("ls-files", "--others", "--ignored", "--exclude-standard", "-z", where=folder)
    for name in names.split("\0"):
        path = Path(name)
        if not name or name.endswith("/") or any(top in path.parents for top in given_up):
            continue
        if not output(path):
            return folder / name
    return None


def obstacle(folder, tip, git, holds, checkout):
    """Return why a folder must stay, or None."""
    if not is_own(checkout, folder):
        return f"it is no worktree of {checkout}"
    if git("status", "--porcelain", "--untracked-files=normal", where=folder):
        return f"uncommitted files in {folder}"
    if path := hidden(folder, git):
        return f"git does not show changes of {path} (assume-unchanged or skip-worktree)"
    for place in inner(folder):
        bare = not (place / ".git").exists()
        if not bare and git("status", "--porcelain", "--untracked-files=normal", where=place):
            return f"uncommitted files in {place}"
        if not (place / ".git").is_file():
            return f"{place} is a repository of its own"
        if not is_helper(checkout, place):
            return f"{place} belongs to a repository outside {checkout}"
        if not kept(place, git):
            return f"{place} has a commit that is nowhere else"
        if path := hidden(place, git):
            return f"git does not show changes of {path} (assume-unchanged or skip-worktree)"
        if path := ignored(place, git):
            return f"ignored file {path}. Save it before removing the folder"
    if path := ignored(folder, git, DISPOSABLE):
        return f"ignored file {path}. Save it before removing the folder"
    if not holds(tip, git("rev-parse", "HEAD", where=folder)):
        return "it has a commit that is not merged"
    return None


def hidden(folder, git):
    """Return a file whose changes git was told not to show, or None."""
    for line in git("ls-files", "-v", where=folder).splitlines():
        # A small letter is assume-unchanged, and S is skip-worktree.
        if line[0].islower() or line[0] == "S":
            return folder / line[2:]
    return None


def drop_remote(ref, commit, git):
    """Delete a branch on GitHub.

    GitHub refuses it when the branch is not at that commit any more.
    """
    git("push", "-q", f"--force-with-lease={ref}:{commit}", "origin", f":{ref}")


def drop_branch(branch, tip, git, holds, act):
    """Delete the merged branch on GitHub. Return why a branch needs a look, here or there.

    The one here is always kept. Another program may add a worktree on it at any moment, and Git
    has no lock that covers that and a deletion.
    """
    stays = []
    local = local_tip(branch, git)
    if local and not holds(tip, local):
        stays.append(f"the local branch {branch} has a commit that is not merged")
    remote = git("ls-remote", "origin", f"refs/heads/{branch}").split()
    if remote:
        git("fetch", "-q", "--no-write-fetch-head", "origin", f"refs/heads/{branch}")
        if holds(tip, remote[0]):
            act(
                f"delete the branch {branch} on GitHub",
                lambda: drop_remote(f"refs/heads/{branch}", remote[0], git),
            )
        else:
            stays.append(f"the branch {branch} on GitHub has a commit that is not merged")
    return stays


def local_tip(branch, git):
    return git("for-each-ref", "--format=%(objectname)", f"refs/heads/{branch}")


def clean(branch, tip, used, git, t3, holds, act, checkout):
    """Tidy up after a merge whose base is now at `tip`.

    Return one line that says what is gone or why it stays.

    `used` names the open pull requests that still need the branch. `checkout` is that of the
    caller: a folder of another repository stays.
    """
    if branch in KEPT or branch == default_branch(git):
        return f"The branch {branch} stays"
    if used:
        return f"NOT CLEANED UP: {branch} is used by {', '.join(used)}"
    if twice(branch, git):
        return f"NOT CLEANED UP: {branch} is checked out in two folders"
    folder = folder_of(branch, git)
    threads = threads_of(branch, folder, t3)
    if busy := [row["title"] for row in threads if works(row)]:
        return f"NOT CLEANED UP: {folder or branch} stays, the thread '{busy[0]}' still works"
    if folder:
        if reason := obstacle(folder, tip, git, holds, checkout):
            return f"NOT CLEANED UP: {folder} stays, {reason}"
        for place in inner(folder):
            act(
                f"remove the folder {place}",
                lambda place=place: git("worktree", "remove", str(place), where=place),
            )
        act(f"remove the folder {folder}", lambda: git("worktree", "remove", str(folder)))
    stays = drop_branch(branch, tip, git, holds, act)
    for row in threads:
        act(f"settle the thread '{row['title']}'", lambda row=row: t3("settle", row["threadId"]))
    if stays:
        return f"NOT CLEANED UP: {'; '.join(stays)}"
    return f"{CLEAN}. Kept here: the branch {branch}" if local_tip(branch, git) else CLEAN


if __name__ == "__main__":
    if not factory_settings.wants_paths():
        sys.exit("merge-when-green.py calls this. Alone it only knows --paths")
    factory_settings.show(
        [PIN, FOLDER / "dispatched.json"],
        writes=[PIN, SETTINGS["checkout"], SETTINGS["paths"]["worktrees"]],
    )
