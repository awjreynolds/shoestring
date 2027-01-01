"""Refuse a push that carries private words: each commit, each file in it, each tag, each name.

usage: python3 door/door.py [--push URL | REF] [--settings FILE]
Looks at REF (or HEAD) and all tags, or at what `git push` tells its hook, without the commits that
the repository at URL has already. FILE names the list.
A refusal names commit, file and line, never the word. The check finds words and forms. It does not
see a private fact in plain sentences, in a picture or in compressed data such as a PDF.
"""

import argparse
import os
import re
import subprocess
import sys
import unicodedata
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import factory_settings

SECRETS = (
    r"-----BEGIN [A-Z ]*PRIVATE KEY",
    r"(?<![\w-])(?:gh[a-z]_\w{36,}|github_pat_\w{22,}|glpat-[\w-]{20,}|npm_\w{36,}|hf_\w{30,})",
    r"(?<![\w-])(?:sk-[\w-]{20,}|[a-z]{2}_live_\w{16,}|xox[a-z]-[\w-]{10,}|GOCSPX-[\w-]{20,})",
    r"(?<!\w)(?:(?:AKIA|ASIA)[0-9A-Z]{16}|AIza[\w-]{35})",
    r"(?<![\w-])eyJ[\w-]{10,}\.eyJ[\w-]{10,}",
    r"://[^/\s:@]*:[^/\s@]+@",
    r"""(?i:password|secret|token|api[_-]?key)["']?\s*[:=]\s*["'][^"'\s]{12,}["']""",
)
SLASH = r"(?:/|\\{1,2}|%2F|(?<!\w)-)"
HOME = rf"{SLASH}Users(?:{SLASH}|-)[\w.-]+|(?<![\w.])/home/[\w.-]+"
ASK_SECONDS = 30
NO_REPLY = r"no-?reply@|[\w.%+-]+@users\.noreply\.github\.com(?![\w-]|\.\w)"
EMAIL = rf"(?i)(?<![\w.%+-])(?!{NO_REPLY})[\w.%+-]+(?:@|%40)[\w-]+(?:\.[\w-]+)*\.[^\W\d_]{{2,}}"
FORMS = {"home folder path": HOME, "e-mail address": EMAIL, "secret": "|".join(SECRETS)}
GENERAL = [(kind, re.compile(form)) for kind, form in FORMS.items()]


def git(*words, data=None):
    command = ["git", "--no-replace-objects", *words]
    done = subprocess.run(command, input=data, capture_output=True, check=False)
    if done.returncode:
        raise factory_settings.Refused(f"REFUSED: git {words[0]}: {done.stderr.decode().strip()}")
    return done.stdout


def there(url):
    """Return the commits that the destination of a push names now, or nothing when it is silent.

    The tracking names on this machine are no proof: a remote can move or lose a branch.
    """
    try:
        done = subprocess.run(
            ["git", "ls-remote", "--", url], stdin=subprocess.DEVNULL, capture_output=True,
            env=os.environ | {"GIT_TERMINAL_PROMPT": "0"}, timeout=ASK_SECONDS, check=False,
        )  # fmt: skip
    except subprocess.TimeoutExpired:
        return None
    if done.returncode:
        return None
    names = {line.split(b"\t")[0] for line in done.stdout.splitlines()}
    kinds = git("cat-file", "--batch-check", data=b"".join(name + b"\n" for name in names))
    rows = [line.split() for line in kinds.decode().splitlines()]
    return [row[0] for row in rows if row[1] == "commit"]


def commits(ends, without, *words):
    """Return the commits behind the ends, without some others and what came before those."""
    data = "\n".join([*ends, *(f"^{one}" for one in without), ""]).encode()
    return git("rev-list", *words, "--stdin", data=data).decode().split()


def plain(data):
    """Return bytes as text. Without the zero bytes a UTF-16 text can be read too."""
    return unicodedata.normalize("NFC", data.replace(b"\0", b"").decode(errors="replace"))


def objects(names):
    """Give the kind and the content of each named object."""
    data = git("cat-file", "--batch", data="".join(f"{name}\n" for name in names).encode())
    place = 0
    for _ in names:
        end = data.index(b"\n", place)
        _, kind, size = data[place:end].split()
        place = end + 1 + int(size)
        yield kind.decode(), data[end + 1 : place]
        place += 1


def private_words(settings, root):
    """Return a rule for each line of the private list. Each line is a regular expression."""
    named = factory_settings.read(settings, factory_settings.DOOR)["door"]["words"]
    path, rules = Path(named).resolve(), []
    if path.is_relative_to(root.resolve()):
        raise factory_settings.Refused(
            "REFUSED: the private list lies in the repository: move it out"
        )
    try:
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if (word := unicodedata.normalize("NFC", line.strip())) and not word.startswith("#"):
                rules.append((f"line {number} of the private list", re.compile(f"(?i){word}")))
    except (OSError, ValueError, re.error) as error:
        raise factory_settings.Refused(f"REFUSED: the private list {path}: {error}") from error
    if not rules:
        raise factory_settings.Refused(f"REFUSED: the private list {path} is empty")
    return rules


def tree(commit):
    """Give the kind, the object and the path of each file of a commit."""
    for row in git("ls-tree", "-r", "-z", "--full-tree", commit).split(b"\0")[:-1]:
        facts, path = row.split(b"\t", 1)
        _, kind, name = facts.split()
        yield kind, name, plain(path)


class Door:
    def __init__(self, rules):
        self.rules, self.found, self.seen, self.commits = rules, [], set(), []

    def look(self, text, where):
        for kind, rule in self.rules:
            if rule.search(text):
                self.found.append(f"{self.mask(where)}: {kind}")

    def mask(self, text):
        for _, rule in self.rules:
            text = rule.sub("***", text)
        return text

    def written(self, data, where):
        """Look at a commit or a tag as Git stores it: the fields, an empty line, the message."""
        head, _, message = plain(data).partition("\n\n")
        for line in head.split("\n"):
            self.look(line, f"{where}, field {line.split(' ')[0] or 'continued'}")
        for number, line in enumerate(message.split("\n"), 1):
            self.look(line, f"{where}, message line {number}")

    def known(self, ends, out):
        """Take the files as seen that the new commits got from commits that are out."""
        for line in commits(ends, out, "--boundary"):
            if line.startswith("-"):
                for _, name, path in tree(line[1:]):
                    self.seen |= {path, name}

    def files(self, commit):
        """Look at each file and name that no earlier commit had. A later removal hides nothing."""
        new = {}
        for kind, name, path in tree(commit):
            if path not in self.seen:
                self.look(path, f"commit {commit[:9]}, file name {path}")
            if kind == b"blob" and name not in self.seen:
                new[name.decode()] = path
            self.seen |= {path, name}
        for path, (_, data) in zip(new.values(), objects(new), strict=True):
            for number, line in enumerate(plain(data).split("\n"), 1):
                self.look(line, f"commit {commit[:9]}, file {path}, line {number}")

    def check(self, refs, old, out):
        """Look at every tag and commit behind the refs.

        Leave out `old`, the commits in `out` that the destination has, and what came before them.
        """
        for name, target in refs:
            self.look(name, f"name {name}")
            kind, data = next(objects([target]))
            while kind == "tag":
                self.written(data, f"tag {name}")
                kind, data = next(objects([data.split(b"\n", 1)[0].split()[1].decode()]))
            if kind != "commit":
                raise factory_settings.Refused(
                    f"REFUSED: {self.mask(name)} is a {kind}, not a commit"
                )
        if refs:
            ends = [target for _, target in refs]
            self.commits = commits(ends, [*out, old] if old else out, "--reverse")
            self.known(ends, out)
        for commit, (_, data) in zip(self.commits, objects(self.commits), strict=True):
            self.written(data, f"commit {commit[:9]}")
            self.files(commit)


def pushed():
    """Return each ref that `git push` sends: its name there and its object. Zeros: a deletion."""
    return [(row[2], row[1]) for row in map(str.split, sys.stdin) if row[1].strip("0")]


def stored(ref):
    """Return the ref and all tags, each with its object."""
    tags = git("for-each-ref", "--format=%(refname) %(objectname)", "refs/tags").decode()
    target = git("rev-parse", "--verify", "--end-of-options", ref).decode().strip()
    return list({ref: target, **dict(map(str.split, tags.splitlines()))}.items())


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("ref", nargs="?", default="HEAD")
    parser.add_argument("--push", metavar="URL", help="read the refs from the pre-push hook")
    parser.add_argument("--settings", help="the settings file that names the private list")
    words = parser.parse_args()
    if words.push and not words.settings:
        parser.error("no settings file: git config factory.settings FILE")
    root = Path(git("rev-parse", "--show-toplevel").decode().strip())
    old = factory_settings.read(root / "door/door.toml", {"old_commits": str})["old_commits"]
    private = private_words(words.settings, root) if words.settings else []
    door = Door(GENERAL + private)
    refs = pushed() if words.push else stored(words.ref)
    out = there(words.push) if words.push else []
    door.check(refs, old, out or [])
    print(f"Checked: {len(door.commits)} commits. Private list: {len(private) or 'not used'}.")
    if old:
        print(f"Not checked: commit {old[:9]} and all before it. door/door.toml says why.")
    if out is not None and words.push:
        print("Not checked: commits that the destination has and this clone knows (git fetch).")
    if out is None:
        print("The destination did not say what it has, so no commit was left out for it.")
    print("The check " + " ".join(__doc__.split("The check ")[1].split()), flush=True)
    if door.found:
        sys.exit("REFUSED\n" + "\n".join(door.found))


if __name__ == "__main__":
    main()
