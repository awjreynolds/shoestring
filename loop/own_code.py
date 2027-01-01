"""Which code a program of the loop runs: its script and each file of the checkout that it can load.

A module counts from the start when an `import` anywhere in the code names it, also one inside a
function that did not run yet. So a module that is loaded late cannot bring new code unseen. A name
stands for each file of that name in the checkout, so nobody has to follow the search path.
Only the content counts. rounds.py compares two signatures and starts a program anew.
"""

import ast
import functools
import hashlib
import os
import subprocess
import sys
import time
import warnings
from pathlib import Path

# In seconds. A lock of Git that is older belongs to no action that still runs.
STALE, TRIAL_SECONDS = 600, 60
# It loads a program as a module: what stands below `__main__` does not run. Then it asks what each
# start asks: whether the state is still that of the project, and `may_start` of the program. That
# function changes nothing, and the program calls it too before it begins.
TRIAL = """import os, runpy, sys
sys.argv = sys.argv[1:]
sys.path[0] = os.path.dirname(os.path.realpath(sys.argv[0]))
program = runpy.run_path(sys.argv[0], run_name="trial")
sys.modules["rounds"].own_state()
program.get("may_start", lambda: None)()
"""


@functools.lru_cache(maxsize=256)
def imported(code):
    """Return each name that an import in this code can load, or the error that stops Python."""
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        try:
            tree = ast.parse(code)
            compile(tree, "code", "exec", dont_inherit=True)
        except (SyntaxError, ValueError) as error:
            return str(error)
    found = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            found.update((node.module or "").split("."))
        if isinstance(node, ast.Import | ast.ImportFrom):
            found.update(part for one in node.names for part in one.name.split("."))
    return frozenset(found)


def content(path):
    """Return what lies there. A missing file has a content too: it must not end who asks."""
    try:
        return path.read_bytes()
    except OSError:
        return None


def files(script, root):
    """Return the content of the script and of each file that it can load, by path."""
    script, root = Path(script), Path(root)
    named = {}
    for folder in {script.parent, root}:
        for path in folder.glob("*.py"):
            named.setdefault(path.stem, set()).add(path)
    for path in root.glob("*/*.py"):
        named.setdefault(path.stem, set()).add(path)
    found, left = {}, [script]
    while left:
        if (path := left.pop()) not in found:
            found[path] = content(path)
            names = imported(found[path] or b"")
            if isinstance(names, frozenset):
                left += [other for name in names for other in named.get(name, ())]
    return found


def signature(script, root):
    """Return one word for the code that a start of this script would load now."""
    total = hashlib.sha256()
    for path, text in sorted(files(script, root).items()):
        total.update(f"{path}\0{text and hashlib.sha256(text).hexdigest()}\n".encode())
    return total.hexdigest()


def changed_since(moment, script, root):
    """Return whether a file of the program changed after a moment, by the clock of the disk."""
    for path in files(script, root):
        try:
            if path.stat().st_ctime >= moment:
                return True
        except OSError:
            return True
    return False


def git_folder(root):
    """Return the Git folder of a checkout, also of a worktree. It may not be there."""
    git = Path(root) / ".git"
    if git.is_file():
        git = Path(root) / git.read_text().removeprefix("gitdir:").strip()
    return git


def moving(root):
    """Return the file that says that Git or an update works on the checkout, and whether for long.

    Git keeps index.lock while it moves files. checkout.py writes the move into factory-lock.
    """
    git = git_folder(root)
    try:
        lock = git / "index.lock"
        return lock, time.time() - lock.stat().st_mtime > STALE
    except OSError:
        move = git / "factory-lock"
        return (move, False) if content(move) else (None, False)


def trial(script, root, words):
    """Load the program in a fresh process, as the same command would. Return why it cannot start.

    The settings come with the environment, where factory_settings.chosen put them.
    """
    for path, text in files(script, root).items():
        if text is None:
            return f"{path} cannot be read"
        if isinstance(why := imported(text), str):
            return f"{path.name}: {why}"
    command = [sys.executable, "-B", "-c", TRIAL, script, *words]
    try:
        done = subprocess.run(
            command, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
            timeout=TRIAL_SECONDS, text=True, errors="replace", env=os.environ, check=False,
        )  # fmt: skip
    except (OSError, subprocess.TimeoutExpired) as error:
        return f"the trial did not end well: {type(error).__name__}"
    if not done.returncode:
        return ""
    return " ".join([f"exit {done.returncode}", *done.stderr.split("\n")[-2:]]).strip()[:400]
