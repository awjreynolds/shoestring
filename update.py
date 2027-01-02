"""Compare this factory with its newest release, and move to a release after a yes of the user.

usage: python3 -B update.py [--settings FILE] WHAT
  check            print the status: up-to-date, setup-required, blocked, update-available, dismissed or offline,
                   and what runs: commit_here, later, changed, on_release
  dismiss vB       ask no more about this version
  apply vB COMMIT  move this checkout to the release vB. Only after a yes to the commit that
                   check named. It refuses when the tag means another one now
  back             return to the version before the last update
  settings         judge the settings of every project in the list with this version
  release vB       for the workflow: refuse a tag that does not agree with VERSION and
                   CHANGELOG.md
FILE is the settings file of the machine, as for start.py. The programs of all projects run from
this checkout. So an update refuses while one of them lives, and it stops none. After a move that
broke off, each word says only what stands and the one command that ends the move.
"""

import argparse
import json
import re
import shlex
import subprocess
import sys
import tarfile
import tempfile
import time
import tomllib
from pathlib import Path

import checkout
import factory_settings
import project_list
import safe_write

ROOT = Path(__file__).resolve().parent
Refused, git = factory_settings.Refused, checkout.git
# All that a session asks the network at its start, together.
SESSION_SECONDS = 6
SECONDS = checkout.SECONDS
# All that git says about what runs here, together.
HERE_SECONDS = 3
MAIN = "refs/heads/main"
# So long is the text of a changelog that a session gets to read.
NEWS = 500
MARK = "update-dismissed"
POLICY = "delegation/policy.toml"
DELEGATES = "It changes the delegation policy: which model does the work."


def number(text):
    """Return a version `1.2.3` as numbers that can be compared, or nothing for another text."""
    digits = "(0|[1-9][0-9]{0,8})"
    found = re.fullmatch(rf"{digits}\.{digits}\.{digits}", text)
    return tuple(map(int, found.groups())) if found else None


def failure(command, folder=None):
    """Return why a program of a version ended badly, or nothing when it ended well.

    It works in `folder`, or in the same one as this program.
    """
    try:
        done = subprocess.run(
            list(map(str, command)), cwd=folder, capture_output=True, text=True, timeout=SECONDS,
            check=False,
        )  # fmt: skip
    except subprocess.TimeoutExpired:
        return f"it gave no answer in {SECONDS} seconds"
    if done.returncode:
        return done.stderr.strip() or f"it ended with code {done.returncode}"
    return ""


def own_version():
    """Return the version of this checkout."""
    try:
        text = project_list.whole(ROOT / "VERSION").strip()
    except (OSError, ValueError) as error:
        raise Refused(f"REFUSED: the version cannot be read: {error}") from error
    if not number(text):
        raise Refused(f"REFUSED: {ROOT / 'VERSION'} must hold one version such as 1.2.3")
    return text


def published(end):
    """Return the commit of main on `origin`, and the commit of each release tag by its version."""
    asked = ("ls-remote", "origin", MAIN, "refs/tags/v*")
    rows = [row.split("\t") for row in git(*asked, seconds=left(end)).splitlines()]
    known = {name: commit for commit, name in rows}
    tags = {name.removeprefix("refs/tags/v"): name for name in known if "refs/tags/v" in name}
    # A tag with a text of its own names its commit in a second row.
    commits = {
        version: known.get(f"{name}^{{}}", known[name])
        for version, name in tags.items()
        if number(version)
    }
    return known.get(MAIN, ""), commits


def left(end):
    """Return the seconds until a moment, for one call of git."""
    return max(end - time.monotonic(), 0.01)


def objection(version, commit, main):
    """Return why a commit cannot be the release of a version, or nothing."""
    try:
        says = git("show", f"{commit}:VERSION").strip()
    except Refused:
        return f"v{version} has no VERSION"
    if says != version:
        return f"the release v{version} calls itself {says!r}"
    try:
        git("merge-base", "--is-ancestor", commit, main)
    except Refused:
        return f"the commit of v{version} is not on main of origin"
    return ""


def offered(local, end):
    """Return the newest release after this version that agrees with itself, and its commit.

    The objects come into this clone. No name, branch or file changes.
    """
    main, commits = published(end)
    newer = sorted((one for one in commits if number(one) > number(local)), key=number)
    if not newer:
        return None
    try:
        git("rev-list", "--no-walk", main, *(commits[version] for version in newer))
    except Refused:
        quiet = ("--quiet", "--no-tags", "--no-write-fetch-head", "--refmap=")
        tags = (f"refs/tags/v{version}" for version in newer)
        git("fetch", *quiet, "origin", MAIN, *tags, seconds=left(end))
    for version in reversed(newer):
        if not objection(version, commits[version], main):
            return version, commits[version]
    return None


def parts(text):
    """Return the text of each version in a changelog, as one line, by its version."""
    pieces = re.split(r"^## +(\S+).*$", text, flags=re.MULTILINE)
    rows = zip(pieces[1::2], pieces[2::2], strict=True)
    return {version: " ".join(part.split()) for version, part in rows if number(version)}


def roles(text):
    """Return which model and effort does which work in a policy, without its dates and reasons."""
    found = []

    def look(value, path):
        if isinstance(value, list):
            for place, item in enumerate(value):
                look(item, (*path, place))
        elif isinstance(value, dict):
            if value.keys() >= {"model", "effort"}:
                found.append((*path, value.get("vendor"), value["model"], value["effort"]))
            for key, item in value.items():
                look(item, (*path, key))

    look(tomllib.loads(text), ())
    return found


def delegates_otherwise(name):
    """Return whether other models do the work in a release than in this version."""
    try:
        new = git("show", f"{name}:{POLICY}")
    except Refused:
        new = ""
    file = ROOT / POLICY
    old = file.read_text(encoding="utf-8") if file.is_file() else ""
    try:
        return roles(new) != roles(old)
    except ValueError:
        return new != old


def changes(commit, local, remote):
    """Return what a release changes, as one short line of plain signs."""
    try:
        rows = parts(git("show", f"{commit}:CHANGELOG.md")).items()
    except Refused:
        rows = ()
    wanted = (text for row, text in rows if number(local) < number(row) <= number(remote))
    first = [DELEGATES] if delegates_otherwise(commit) else []
    return project_list.short(" ".join([*first, *wanted]), NEWS)


def here(local):
    """Return what runs: the commit, the work beyond the release, and the local changes.

    `later` counts the commits that the tag of `local` does not hold, or is None without that tag.
    `on_release` says that HEAD is the commit of the tag. Untracked files are no change. When git
    fails or is slow, `commit_here` is None and nothing else is known.
    """
    end, tag = time.monotonic() + HERE_SECONDS, f"refs/tags/v{local}"

    def ask(*words):
        # No optional lock: to look must not write the index.
        return git(*words, seconds=left(end), GIT_OPTIONAL_LOCKS="0")

    try:
        commit = ask("rev-parse", "HEAD")
        changed = bool(ask("status", "--porcelain", "--untracked-files=no"))
        # A tag with a text of its own names its commit first, a plain one only its commit.
        released = ask("for-each-ref", "--format=%(*objectname) %(objectname)", tag).split()[:1]
        later = int(ask("rev-list", "--count", f"{tag}..HEAD")) if released else None
    except Refused:
        return {"commit_here": None, "later": None, "changed": False, "on_release": False}
    known = {"commit_here": commit, "later": later, "changed": changed}
    return known | {"on_release": released == [commit]}


def check(file):
    """Return the status of this version, and what runs here."""
    local = own_version()
    return newer(file, local) | here(local)


def newer(file, local):
    """Return whether a newer release is out. No network is a status, not an error."""
    end = time.monotonic() + SESSION_SECONDS
    try:
        branch = git("branch", "--show-current", seconds=left(end))
        found = offered("0.0.0" if branch == "main" else local, end)
    except Refused:
        return {"status": "offline", "local": local}
    if not found:
        return {"status": "up-to-date", "local": local}
    remote, commit = found
    if branch == "main":
        return {"status": "setup-required", "local": local, "remote": remote}
    mark = file.with_name(MARK)
    if mark.is_file() and mark.read_text(errors="replace").strip() == f"v{remote}":
        return {"status": "dismissed", "local": local, "remote": remote}
    known = {
        "local": local,
        "remote": remote,
        "commit": commit,
        "changes": changes(commit, local, remote),
    }
    try:
        follows_releases()
        working = [one.name for one, _ in live_projects(project_list.read(file))]
    except Refused as error:
        return known | {"status": "blocked", "why": checkout.reason(error)}
    if working:
        why = "It waits until these programs end: " + ", ".join(working)
        return known | {"status": "blocked", "why": why}
    return known | {"status": "update-available"}


def dismiss(file, version):
    """Remember one version that the user does not want. A newer one is told again."""
    file.parent.mkdir(parents=True, exist_ok=True)
    safe_write.replace(file.with_name(MARK), f"v{version}\n")
    print(f"v{version} is not offered again. A newer version is")


def misfits(project):
    """Say why the programs of this version cannot work with the settings of a project."""
    if project.why:
        yield project.why
        return
    settings = tomllib.loads(Path(project.settings).read_text(encoding="utf-8"))
    yield from project_list.table_faults(settings)
    for command in project.commands:
        script = next((Path(word) for word in command if word.endswith(".py")), None)
        if not script:
            continue
        program = ROOT / "loop" / script.name
        if program.is_file():
            call = [sys.executable, "-B", program, "--settings", project.settings, "--paths"]
            if why := failure(call):
                yield f"{script.name}: {project_list.reason(why.splitlines()[-1])}"
        elif (script.parent.parent / "factory_settings.py").is_file():
            yield f"this version has no loop/{script.name}, and the project starts it"


def judge(file):
    """Refuse when the settings of a project do not fit this version."""
    rows = [f"{one.name}: {why}" for one in project_list.read(file) for why in misfits(one)]
    if rows:
        raise Refused("\n".join(rows))
    print("The settings of every project fit this version")


def follows_releases():
    """Return the present commit. Refuse a checkout that holds work of its own."""
    if branch := git("branch", "--show-current"):
        raise Refused(
            f"REFUSED: {ROOT} is on the branch {branch}, so it is a development checkout. "
            f"One that follows the releases is on no branch: git -C {shlex.quote(str(ROOT))} "
            "switch --detach"
        )
    if changed := git("status", "--porcelain", "--untracked-files=normal"):
        raise Refused(f"REFUSED: {ROOT} has local changes:\n{changed}")
    if own := git("rev-list", "HEAD", "--not", "--remotes", "--tags").split():
        raise Refused(f"REFUSED: {ROOT} has {len(own)} commits that no remote branch or tag has")
    return git("rev-parse", "HEAD")


def ask_that_version(target, version, file):
    """Lay a version in a temporary folder and let it judge the settings of every project there."""
    with tempfile.TemporaryDirectory(prefix="factory-") as place:
        packed, laid, empty = (Path(place) / name for name in ("version.tar", "factory", "work"))
        empty.mkdir()
        git("archive", "--format=tar", "--output", packed, target)
        with tarfile.open(packed) as archive:
            archive.extractall(laid, filter="data")
        named = ["--settings", file] if file.exists() else []
        why = failure([sys.executable, "-B", laid / "update.py", *named, "settings"], empty)
    if why:
        raise Refused(f"REFUSED: v{version} does not take the settings as they are:\n{why}")


def live_projects(projects):
    """Give each working project and its programs. Refuse if its state is unknown."""
    for one in projects:
        if one.why:
            raise Refused(f"REFUSED: whether {one.name} works cannot be seen: {one.why}")
        if found := project_list.live(one):
            yield one, found


def nothing_lives(projects):
    """Refuse while a loop program of any project lives, and say how to ask it to end."""
    rows = []
    for one, found in live_projects(projects):
        names = ", ".join(f"{name}, process {pid}" for pid, name in found.items())
        stop = ["python3", "-B", ROOT / "loop/rounds.py", "--settings", one.settings, "stop"]
        rows.append(f"{one.name}: {names}\n  {shlex.join(map(str, stop))}")
    if rows:
        raise Refused(
            "REFUSED: programs of the loop live. Each orchestrator asks its own to end with the "
            "command below it. Then try again:\n" + "\n".join(rows)
        )


def change(lock, file, move):
    """Do the steps that an update and the way back share, in their order."""
    before, version = own_version(), git("show", f"{move.new}:VERSION").strip()
    ask_that_version(move.new, version, file)
    projects = project_list.read(file)
    nothing_lives(projects)
    checkout.go(lock, move)
    print(f"The factory is v{version} now. It was v{before}")


def apply(lock, file, version, commit):
    """Move to a release that the user said yes to. The yes was for one commit."""
    old, local = follows_releases(), own_version()
    if number(version) <= number(local):
        raise Refused(f"REFUSED: v{version} is not newer than v{local}")
    main, commits = published(time.monotonic() + SECONDS)
    if version not in commits:
        raise Refused(f"REFUSED: origin has no release v{version}")
    if commits[version] != commit:
        raise Refused(
            f"REFUSED: v{version} means the commit {commits[version]} now. The yes of the user was "
            f"for {commit}. Run check and ask again"
        )
    follow = f"+{MAIN}:refs/remotes/origin/main"
    git("fetch", "--quiet", "--no-tags", "--no-write-fetch-head", "origin", follow)
    if why := objection(version, commit, main):
        raise Refused(f"REFUSED: {why}")
    change(lock, file, checkout.Move(old, commit, before=old))
    print("The way back: python3 -B update.py back")


def back(lock, file):
    """Return to the version from before the last update."""
    old, target = follows_releases(), checkout.way_back()
    if not target:
        raise Refused("REFUSED: no update of this checkout is known, so nothing to go back")
    if target == old:
        raise Refused(
            f"REFUSED: the checkout is back at v{own_version()} already, as before the last update"
        )
    change(lock, file, checkout.Move(old, target, before=""))


def release(version):
    """Refuse a release tag that does not agree with the files or does not lie on main."""
    if (local := own_version()) != version:
        raise Refused(f"REFUSED: the tag says v{version} and VERSION says {local}")
    if not parts((ROOT / "CHANGELOG.md").read_text(encoding="utf-8")).get(version):
        raise Refused(f"REFUSED: CHANGELOG.md has no part for {version}")
    if git("rev-list", "HEAD", "--not", "origin/main"):
        raise Refused(f"REFUSED: the commit of v{version} is not on main")
    print(f"v{version} agrees with VERSION and CHANGELOG.md and lies on main")


def words_of_call():
    """Return the words of this call, with the version as plain numbers."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--settings", metavar="FILE", help="the settings file of the machine")
    with_version = ("apply", "dismiss", "release")
    parser.add_argument("what", choices=["check", "back", "settings", *with_version])
    parser.add_argument("version", nargs="?", metavar="vB", default="")
    parser.add_argument("commit", nargs="?", metavar="COMMIT", default="")
    words = parser.parse_args()
    words.version = words.version.removeprefix("v")
    if (words.what in with_version) != bool(number(words.version)):
        parser.error(f"write {', '.join(with_version)} with a version such as v1.2.3")
    if (words.what == "apply") != bool(re.fullmatch(r"[0-9a-f]{40,64}", words.commit)):
        parser.error("write apply, and only apply, with the full commit that check names")
    return words


def main():
    words = words_of_call()
    if words.what == "release":
        release(words.version)
        return
    file = project_list.place(words.settings)
    if words.what in ("apply", "back"):
        with checkout.alone(lambda: nothing_lives(project_list.read(file))) as lock:
            if words.what == "apply":
                apply(lock, file, words.version, words.commit)
            else:
                back(lock, file)
        return
    checkout.no_open_move()
    if words.what == "check":
        print(json.dumps(check(file), ensure_ascii=False))
    elif words.what == "dismiss":
        dismiss(file, words.version)
    else:
        judge(file)


if __name__ == "__main__":
    main()
