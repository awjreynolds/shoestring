"""Put a delivery of Dot on its own branch, only when it is exactly what Dot tested.

usage: receive-dot.py --settings FILE DELIVERY.json [--worktrees DIR]
       receive-dot.py --settings FILE --paths
             prints each path that it would read or write, and does nothing
The same patch for the same issue is received once. The delivery is kept in `paths.dot_inbox`.
Runs no code of the delivery. Reading it and running its tests comes after this.
"""

import argparse
import hashlib
import json
import pathlib
import re
import shlex
import subprocess
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
import factory_settings
import safe_write
from factory_settings import OTHERS, PLACE

FORM = {
    "checkout": PLACE,
    "paths": {**dict.fromkeys(("folder", "dot_inbox", "worktrees"), PLACE), OTHERS: str},
    "train": {"work": str, OTHERS: str},
}
SETTINGS = factory_settings.read(factory_settings.chosen(), FORM)
PATHS, REPO = SETTINGS["paths"], pathlib.Path(SETTINGS["checkout"])
INBOX, WORKTREES = pathlib.Path(PATHS["dot_inbox"]), pathlib.Path(PATHS["worktrees"])
SCOPES = pathlib.Path(PATHS["folder"]) / "dot-scopes.json"
BASE = f"refs/remotes/origin/{SETTINGS['train']['work']}"
FULL = re.compile(r"[0-9a-f]{40}")


class Refused(Exception):
    pass


def git(*args, cwd=REPO, stdin=None):
    run = subprocess.run(["git", *args], cwd=cwd, input=stdin, capture_output=True, check=False)
    if run.returncode:
        raise Refused(f"git {args[0]}: {run.stderr.decode(errors='replace').strip()[:400]}")
    return run.stdout.decode().strip()


def digest(data):
    return hashlib.sha256(data).hexdigest()


def read(text, scopes):
    """The delivery, after every check that needs no checkout."""
    data = json.loads(text)
    wanted = {"issue", "base", "tree", "patch", "patchSha256", "files", "evidence"}
    if set(data) != wanted:
        raise Refused(f"fields differ: {sorted(set(data) ^ wanted)}")
    issue = str(data["issue"])
    if issue not in scopes:
        raise Refused(f"issue {issue} is not reserved for Dot")
    if not FULL.fullmatch(data["base"]) or not FULL.fullmatch(data["tree"]):
        raise Refused("base and tree must be full 40-digit ids")
    if digest(data["patch"].encode()) != data["patchSha256"]:
        raise Refused("the patch is not the one that was hashed")
    if not data["evidence"].strip():
        raise Refused("no evidence")
    outside = sorted(set(data["files"]) - set(scopes[issue]))
    if outside or not data["files"]:
        raise Refused(f"files outside the issue: {outside}")
    return data


def received(kept):
    """Return whether a receipt is whole. Half of one is what a crash or a full disk left."""
    try:
        return "patchSha256" in json.loads(kept.read_text())
    except (FileNotFoundError, ValueError):
        return False


def nothing_left(branch, folder, repo):
    """Refuse when a run without a receipt left its branch or folder, with the commands to remove it.

    It removes nothing itself: somebody may have worked there since.
    """
    rows = git("worktree", "list", "--porcelain", "-z", cwd=repo).split("\0")
    left = []
    if f"worktree {folder.resolve()}" in rows:
        left.append(("worktree", "remove", "--force", "--force", str(folder.resolve())))
    if git("branch", "--list", branch, cwd=repo):
        left.append(("branch", "-D", branch))
    if left:
        commands = [f"\n  {shlex.join(['git', '-C', str(repo), *words])}" for words in left]
        raise Refused(
            f"an earlier run ended before its receipt. Look what lies in {folder}, then remove it "
            f"and run this command again:{''.join(commands)}"
        )


def receive(path, scopes, worktrees, repo=REPO, inbox=INBOX):
    text = path.read_text()
    data = read(text, scopes)
    name = f"{data['issue']}-{data['patchSha256'][:12]}"
    kept = inbox / f"{name}.json"
    if received(kept):
        raise Refused(f"already received as dot/{name}")
    git("merge-base", "--is-ancestor", data["base"], BASE, cwd=repo)
    branch, folder = f"dot/{name}", worktrees / f"dot-{name}"
    nothing_left(branch, folder, repo)
    git("worktree", "add", "--quiet", "-b", branch, str(folder), data["base"], cwd=repo)
    try:
        git("apply", "--index", "--binary", "-", cwd=folder, stdin=data["patch"].encode())
        rows = git("diff", "--cached", "--raw", "--no-renames", "HEAD", cwd=folder).splitlines()
        changed = {row.split("\t")[1]: row.split() for row in rows}
        if set(changed) != set(data["files"]):
            raise Refused(f"patch and list differ: {sorted(set(changed) ^ set(data['files']))}")
        for file, row in changed.items():
            if row[1] not in {"100644", "100755"}:
                raise Refused(f"{file} is not an ordinary file: mode {row[1]}")
            if digest((folder / file).read_bytes()) != data["files"][file]:
                raise Refused(f"{file} has another digest")
        tree = git("write-tree", cwd=folder)
        if tree != data["tree"]:
            raise Refused(f"the result is tree {tree}, Dot tested {data['tree']}")
        kept.parent.mkdir(parents=True, exist_ok=True)
        safe_write.replace(kept, text)
    except (Refused, OSError):
        git("worktree", "remove", "--force", str(folder), cwd=repo)
        git("branch", "-D", branch, cwd=repo)
        raise
    return branch, folder, tree


def main():
    if factory_settings.wants_paths():
        return factory_settings.show(reads=[SCOPES, INBOX], writes=[INBOX, REPO, WORKTREES])
    parser = argparse.ArgumentParser()
    parser.add_argument("delivery", type=pathlib.Path)
    parser.add_argument("--worktrees", type=pathlib.Path, default=WORKTREES)
    args = parser.parse_args()
    try:
        branch, folder, tree = receive(
            args.delivery, json.loads(SCOPES.read_text()), args.worktrees
        )
    except (Refused, ValueError, AttributeError, TypeError) as error:
        sys.exit(f"REFUSED {args.delivery.name}: {error}")
    print(f"RECEIVED {branch} in {folder}, tree {tree}. Not committed, nothing was run.")


if __name__ == "__main__":
    main()
