"""Tell a folder of the project from a folder of another repository, and where its `origin` leads.

Every program that joins, checks or pushes in a folder that it was given asks this first.
"""

import re
import subprocess
from pathlib import Path


def common(folder):
    """Return the folder that all worktrees of a repository share, or nothing outside of one."""
    asked = ["git", "rev-parse", "--path-format=absolute", "--git-common-dir"]
    if not Path(folder).is_dir():
        return None
    done = subprocess.run(asked, cwd=folder, capture_output=True, text=True, check=False)
    return None if done.returncode else Path(done.stdout.removesuffix("\n")).resolve()


def is_own(checkout, folder):
    """Return whether a folder belongs to the repository of the checkout. It fetches nothing."""
    own = common(checkout)
    return own is not None and own == common(folder)


# The forms of an address on GitHub: with `https`, with `ssh`, and the short one of ssh.
ADDRESS = re.compile(
    r"(?:https://(?:[^/@]*@)?github\.com/|ssh://(?:[^/@]*@)?github\.com/|(?:[^/@:]*@)?github\.com:)"
    r"([\w.-]+/[\w.-]+?)(?:\.git)?/?",
    re.IGNORECASE | re.ASCII,
)


def leads_to(address):
    """Return OWNER/NAME in small letters for an address on GitHub, or nothing for another one."""
    found = ADDRESS.fullmatch(address)
    return found[1].lower() if found else None


def strangers(folder, repository):
    """Return the addresses of `origin` that are not the repository, for a fetch and for a push.

    Git is asked in the folder that will act, because a worktree can have addresses of its own.
    A folder without an `origin` gives what Git says about it.
    """
    found = []
    for words in ((), ("--push",)):
        asked = ["git", "remote", "get-url", "--all", *words, "origin"]
        done = subprocess.run(asked, cwd=folder, capture_output=True, text=True, check=False)
        if done.returncode:
            return [f"unknown ({done.stderr.strip()[:200]})"]
        found += done.stdout.splitlines()
    # The part before @ can hold a password.
    return sorted(
        {re.sub(r"//[^/@]*@", "//", url) for url in found if leads_to(url) != repository.lower()}
    )
