"""Whether this clone follows the releases, and its move to the newest one.

update.py updates only a clone that stands on a release and on no branch. The move itself is the
one of checkout.py, with its lock and its record.
"""

from __future__ import annotations

import re
import time
from typing import NamedTuple

from setup_kit import mac

MAIN = "main"
# So long may the network take to name and load the newest release.
SECONDS = 30


class Clone(NamedTuple):
    """Where the clone stands. `why` says why the setup leaves it alone, `do` what to do then.

    `release` is the release that it stands on. `newest` is the one that it can move to, and
    `target` the commit of that one. `silent` says that origin gave no answer about it.
    """

    release: str = ""
    newest: str = ""
    branch: str = ""
    commit: str = ""
    why: str = ""
    do: str = ""
    target: str = ""
    silent: bool = False


class Known(NamedTuple):
    """The commit of each release by its tag. `asked` says whether origin itself gave them."""

    commits: dict[str, str]
    asked: bool


def git(*words):
    """Ask git about this clone. It asks nobody for a password, and writes no index."""
    return mac.ask(
        *("git", "-C", str(mac.ROOT), "-c", "core.fsmonitor=false", *words),
        GIT_TERMINAL_PROMPT="0",
        GIT_OPTIONAL_LOCKS="0",
    )


def releases(text):
    """Return the commit of each release tag in the rows of git. A row with ^{} names the commit."""
    form = r"^(\w+)\s+refs/tags/(v[0-9]+\.[0-9]+\.[0-9]+)(?:\^\{\})?$"
    return {tag: commit for commit, tag in re.findall(form, text, re.MULTILINE)}


def newest(tags):
    return max(tags, key=lambda tag: tuple(map(int, tag[1:].split("."))), default="")


def known():
    """Return the releases of origin, or those of this clone when origin does not answer."""
    there = git("ls-remote", "origin", "refs/tags/v*")
    if there.code == 0:
        return Known(releases(there.text), True)
    return Known(releases(git("show-ref", "--tags", "--dereference").text), False)


def look():
    """Return where the clone stands. Nothing is fetched."""
    top, head = git("rev-parse", "--show-toplevel"), git("rev-parse", "HEAD")
    if top.code != 0 or head.code != 0 or top.text != str(mac.ROOT):
        return Clone(why="it is no clone of git", do="git clone the factory into a new folder")
    found = known()
    here = Clone(
        newest=newest(found.commits),
        branch=git("branch", "--show-current").text,
        commit=head.text,
    )
    why, do = reason(here)
    if why:
        return here._replace(why=why, do=do)
    on = newest([tag for tag, commit in found.commits.items() if commit == here.commit])
    if here.newest and (on or here.branch):
        return here._replace(release="" if here.branch else on)
    if not found.asked:
        text = "origin does not name its releases now"
        return here._replace(why=text, do="check again with a network", silent=True)
    if not here.newest:
        text = "nothing to do now. Apply again after the first release"
        return here._replace(why="there is no release yet", do=text)
    return here


def reason(here):
    """Say why the setup leaves the clone alone and what helps, or give two empty texts."""
    if here.branch not in ("", MAIN):
        return f"it is on the branch {here.branch}", f"git switch {MAIN}, then apply"
    if not clean():
        return "it has local changes", "commit them on a branch of their own, then apply"
    own = git("rev-list", "--max-count=1", "HEAD", "--not", "--remotes", "--tags")
    if own.code != 0 or own.text:
        return "it has commits of its own", "put them on a branch of their own, then apply"
    return "", ""


def clean():
    changed = git("status", "--porcelain")
    return changed.code == 0 and not changed.text


def chosen(here):
    """Name the newest release that agrees with itself and has a setup, and its commit.

    Its objects come into this clone. No name, branch or file changes.

    Raises:
        Refused: There is none, or origin does not answer.
    """
    import update

    found = update.offered("0.0.0", time.monotonic() + SECONDS)
    if not found:
        raise update.Refused("REFUSED: no release agrees with its own version")
    version, commit = found
    if git("cat-file", "-e", f"{commit}:setup.py").code != 0:
        raise update.Refused(f"REFUSED: v{version} has no setup yet")
    try:
        update.ask_that_version(commit, version, mac.machine_file())
    except update.Refused as error:
        raise update.Refused(
            f"{error}. Check the project settings, then preview setup again"
        ) from error
    return here._replace(newest=f"v{version}", target=commit)


def standing():
    """Return the branch of the clone and its commit."""
    return git("branch", "--show-current").text, git("rev-parse", "HEAD").text


def check_projects():
    """Refuse if a registered project is running or its state is unknown."""
    import project_list
    import update

    update.nothing_lives(project_list.read(mac.machine_file()))


def move(here):
    """Move the clone to its target. Raises Refused when it is not as it was looked at."""
    import checkout

    follow = f"+refs/heads/{MAIN}:refs/remotes/origin/{MAIN}"
    with checkout.alone(check_projects) as lock:
        # An update later takes a commit that no remote branch has for one of the user.
        checkout.git("fetch", "--quiet", "--no-tags", "--no-write-fetch-head", "origin", follow)
        if standing() != (here.branch, here.commit) or not clean():
            raise checkout.Refused("REFUSED: the clone changed just now")
        check_projects()
        checkout.go(lock, checkout.Move(here.commit, here.target, before=""))


def move_back(moved):
    """Return the clone to where the setup found it, and say so, or say why it stays.

    Raises:
        Refused: A program runs from the clone, or git refuses.
    """
    import checkout
    import project_list
    import update

    file, branch, was = mac.machine_file(), moved["branch"], moved["was"]
    with checkout.alone(lambda: update.nothing_lives(project_list.read(file))) as lock:
        now = standing()
        if now == (branch, was):
            return f"{mac.ROOT} is where it was."
        there = git("rev-parse", "--verify", f"refs/heads/{branch}")
        target = there.text if there.code == 0 else was
        # An undo that broke off can have left it at the target already.
        if now not in (("", moved["commit"]), ("", target)) or not clean():
            return f"{mac.ROOT} moved on or has changes, so it stays where it is."
        update.nothing_lives(project_list.read(file))
        if now[1] != target:
            checkout.go(lock, checkout.Move(now[1], target, before=""))
        if there.code == 0:
            checkout.git("switch", "--quiet", branch, held=lock)
    return f"{mac.ROOT} is on {branch if there.code == 0 else target} again."
