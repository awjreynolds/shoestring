"""The guard of a worker: a hook before each shell command of a worker, and of nobody else.

It refuses pkill and killall, and a recursive rm that can hit what is not the worker's own. A
refusal ends with code 2, everything else lets the command pass, an error in this program too. It
is a rail against mistakes and no lock: it reads the command and does not run it.
"""

import itertools
import json
import os
import re
import sys
import tempfile
import time
from pathlib import Path

from shell_words import Reader, flat, steps

LOG = ".config/shoestring/refusals.log"
# The temporary folder of each user of a Mac. Programs keep theirs there under a name.
TEMPORARY = re.compile(r"/private/var/folders/[^/]+/[^/]+/T")
# Words that stand before the program that runs.
BEFORE = {
    "if", "then", "elif", "else", "do", "while", "until", "!", "{", "time", "command", "exec",
    "nohup", "env", "sudo", "builtin", "noglob", "xargs", "export", "local", "readonly",
    "declare", "typeset",
}  # fmt: skip
ASSIGNED = re.compile(r"([A-Za-z_]\w*)=(.*)", re.DOTALL)
# Options of these words whose value is the next word.
VALUED = {
    "xargs": re.compile(r"-[a-zA-Z0-9]*[EIJLPRSadns]|--max-(args|procs|lines|chars)|--delimiter"),
    "env": re.compile(r"-[a-zA-Z0-9]*[uCPS]|--unset|--chdir"),
    "sudo": re.compile(r"-[a-zA-Z]*[CDRTUghpu]|--user|--group"),
    "exec": re.compile(r"-[cl]*a"),
}
LOOKED_UP = re.compile(r"-[pvV]*[vV][pvV]*")
VARIABLE = re.compile(r"\$\{?(\w+)(?::\?[^}]*|(:?[-=])(.*?))?\}?", re.DOTALL)
BRACES = re.compile(r"\{([^{},]*(?:,[^{},]*)+)\}")
RECURSIVE = re.compile(r"--recursive|-[A-Za-z]*[rR][A-Za-z]*")
WILD = re.compile(r"[*?\[]")
# Stands for a text that only the shell knows. It can be empty, unless a word follows it.
UNKNOWN = "\0"
MOST = 200
BY_ID = "stop a program by the id you saved when you started it: kill ID"
NAMED = "write out the exact path to delete, or set the variable to it in the same command"
INSIDE = "delete only inside your own folder, or below your own name in /tmp"
EXACT = f"{INSIDE}, with the name before the wildcard: /tmp/NAME*"


class Shell:
    """Follows the folder and the variables through one command and collects the refusals."""

    def __init__(self, folder):
        folder = Path(folder).resolve()
        above = (one for one in (folder, *folder.parents) if (one / ".git").exists())
        self.root = next(above, None)
        self.scratch = {os.path.realpath(one) for one in ("/tmp", tempfile.gettempdir())}
        # A cd into a variable can lead to several folders.
        self.folders, self.outer = [str(folder)], []
        self.values, self.refused = {"PWD": self.folders}, []
        # The variable of a `[ -z "$D" ]` that just ran.
        self.empty = None
        self.does = {
            "for": self.loop,
            "cd": self.enter,
            "read": self.ask_for,
            "rm": self.remove,
            **dict.fromkeys(("[", "[[", "test"), self.proved),
            **dict.fromkeys(("pkill", "killall"), self.by_name),
        }

    def value(self, kind, text):
        """Return the possible values of a piece of a word. A variable that nothing sets is empty."""
        if kind == "sub":
            return self.printed([flat(word) for word in text[0]] if text else [])
        if kind != "var":
            return [text]
        name = VARIABLE.fullmatch(text)
        if not name:
            return [UNKNOWN]
        unset = UNKNOWN if name[1].isdigit() else os.environ.get(name[1], "")
        known = self.values.get(name[1], [unset])
        if name[2] and not (known and all(one.strip(UNKNOWN) for one in known)):
            known = known if name[2] in "-=" else [one for one in known if one]
            return [*(filled(known) if ":" in name[2] else known), *self.default(name[3])]
        return filled(known) if ":?" in text else known

    def default(self, text):
        """Return the values of the default in `${NAME:-default}`.

        With quotes around it, a default of several words is one text. Without them each word is
        a target. Nothing here tells which, so both count.
        """
        found = [word for words in Reader(text).group() for word in words]
        if len(found) != 1:
            found.append(Reader(text.replace('"', "")).double())
        return [value for word in found for value in self.texts(word)]

    def printed(self, words):
        """Return what a command in `$(…)` prints, as far as its words say it."""
        if words[:1] == ["mktemp"]:
            return ["/tmp/made-by-mktemp"]
        if words[:1] == ["pwd"]:
            return self.folders
        top = words == ["git", "rev-parse", "--show-toplevel"] and self.root
        return [str(self.root) if top else UNKNOWN]

    def texts(self, word):
        """Return each text that a word can stand for."""
        choices = itertools.product(*(self.value(*piece) for piece in word))
        found = ["".join(choice) for choice in itertools.islice(choices, MOST)]
        home = word[0][0] == "plain" and word[0][1].startswith("~")
        return [os.path.expanduser(text) for text in found] if home else found

    def step(self, words):
        """Take one simple command: remember what it sets, and judge what it runs."""
        words, wrapped, before, self.empty = list(words), False, "", None
        while words:
            first = flat(words[0])
            assigned = ASSIGNED.fullmatch(first) if words[0][0][0] == "plain" else None
            if assigned:
                value = [("plain", words[0][0][1].partition("=")[2]), *words[0][1:]]
                self.values.setdefault(assigned[1], []).extend(self.texts(value))
            elif first in BEFORE:
                before = first
            elif not (wrapped and first.startswith("-")):
                break
            elif before == "command" and LOOKED_UP.fullmatch(first):
                return
            elif before in VALUED and VALUED[before].fullmatch(first):
                words.pop(0)
            wrapped = True
            words = words[1:]
        if words and (judge_it := self.does.get(os.path.basename(flat(words[0])))):
            judge_it(words)

    def loop(self, words):
        texts = [text for word in words[3:] for text in self.texts(word)]
        self.values.setdefault(flat(words[1]), []).extend(texts)

    def enter(self, words):
        texts = self.texts(words[-1]) if len(words) > 1 else [str(Path.home())]
        # As the shell does, a cd takes `..` away by the name. An rm follows the links first.
        paths = self.paths(texts)
        self.go([one if UNKNOWN in one else os.path.normpath(one) for one in paths])

    def go(self, folders):
        self.folders = self.values["PWD"] = folders

    def paths(self, texts):
        """Return the full path of each text from each folder. An unknown start stays unknown."""
        found = (
            text if text.startswith(UNKNOWN) else os.path.join(folder, text)
            for folder in self.folders
            for text in texts
        )
        return list(dict.fromkeys(itertools.islice(found, MOST)))

    def ask_for(self, words):
        self.values.update({flat(word): [UNKNOWN] for word in words[1:]})

    def proved(self, words):
        """Take a variable as not empty after a test that fails when it is empty.

        Without quotes `[ -n $D ]` and `[ -d $D ]` are true for an empty one. A `-z` proves it for
        what follows an `||`, but not inside of `[[ -z $D || … ]]`.
        """
        program, *rest = words
        flag = flat(rest[0]) if rest else ""
        rest = [word for word in rest if flat(word) not in ("]", "]]")]
        if len(rest) == 3 and flat(rest[1]) == "!=" and rest[2] == [("text", "")]:
            rest = rest[:1]
        alone = len(rest) == 1
        if not alone and not (len(rest) == 2 and flag in ("-z", "-n", "-d", "-e", "-f")):
            return
        pieces = [piece for piece in rest[-1] if piece != ("text", "")]
        name = VARIABLE.fullmatch(str(pieces[0][1])) if len(pieces) == 1 else None
        quoted = len(rest[-1]) > 1 or alone or flat(program) == "[["
        # With a default the test may be about the default.
        if not name or name[3] or pieces[0][0] != "var":
            return
        if flag == "-z":
            whole = flat(program) == "test" or flat(words[-1]) in ("]", "]]")
            self.empty = name[1] if whole else None
        elif quoted:
            self.fill(name[1])

    def fill(self, name):
        self.values[name] = filled(self.value("var", f"${name}"))

    def by_name(self, words):
        name = os.path.basename(flat(words[0]))
        self.refused.append((name, f"{name} can hit the programs of others", BY_ID))

    def remove(self, words):
        flags = [flat(word) for word in words[1:] if flat(word).startswith("-")]
        if any(RECURSIVE.fullmatch(flag) for flag in flags):
            for word in words[1:]:
                if not flat(word).startswith("-"):
                    self.target(self.texts(word))

    def target(self, texts):
        """Refuse a target that can be empty, or that is not surely the worker's own."""
        texts = list(itertools.islice((one for text in texts for one in spread(text)), MOST))
        paths = self.paths(texts)
        if any(text in ("", UNKNOWN) for text in texts):
            reason = "the target of this recursive rm can be empty"
            self.refused.append(("rm variable", reason, NAMED))
        elif any(WILD.search(path) and not self.own(path) for path in paths):
            reason = "a recursive rm with a wildcard can hit what is not yours"
            self.refused.append(("rm wildcard", reason, EXACT))
        elif not all(path.startswith(UNKNOWN) or self.own(path) for path in paths):
            reason = "this recursive rm has a target outside your folder"
            self.refused.append(("rm outside", reason, INSIDE))

    def own(self, path):
        """Say whether a path lies in the own worktree or below a name in a scratch folder.

        A folder on the way may be a link, so its real place counts.
        """
        if path.startswith(UNKNOWN):
            return False
        head, name = os.path.split(path.replace(UNKNOWN, ""))
        real = Path(os.path.realpath(head), name)
        if name in ("", ".", ".."):
            real = Path(os.path.realpath(real))
        if self.root in real.parents:
            return True
        above = [str(one) for one in real.parents]
        places = [one for one in above if one in self.scratch or TEMPORARY.fullmatch(one)]
        return bool(places) and not WILD.match(real.relative_to(places[0]).parts[0])


def filled(values):
    """Return the values of a variable that is known not to be empty."""
    return [f"{UNKNOWN}set" if value in ("", UNKNOWN) else value for value in values]


def spread(text):
    """Yield each text that plain braces such as `{a,b}` stand for."""
    found = BRACES.search(text)
    if not found:
        yield text
        return
    for part in found[1].split(","):
        one = text[: found.start()] + part + text[found.end() :]
        yield from spread(os.path.expanduser(one))


def judge(command, folder):
    """Return the refusals of a command in a folder as rule, reason and right way."""
    shell = Shell(folder)
    for step in steps(command):
        if step == "open":
            shell.outer.append(shell.folders)
        elif step == "close":
            shell.go(shell.outer.pop() if shell.outer else shell.folders)
        elif step == "or":
            if shell.empty:
                shell.fill(shell.empty)
        else:
            shell.step(step)
    return shell.refused


def record(rule, folder):
    """Add one line to the log, never the command. A log that fails changes no decision."""
    stamp = time.strftime("%Y-%m-%d %H:%M:%S UTC", time.gmtime())
    line = "\t".join((stamp, "refused", "worker_guard", rule, " ".join(folder.split()))) + "\n"
    how = os.O_WRONLY | os.O_APPEND | os.O_CREAT | os.O_NONBLOCK
    try:
        number = os.open(Path.home() / LOG, how, 0o600)  # direct write: one line, waits for nobody
        try:
            os.write(number, line.encode("utf-8", "replace"))
        finally:
            os.close(number)
    except OSError:
        return


def main():
    try:
        asked = json.load(sys.stdin)
        folder = asked["cwd"]
        refused = judge(asked["tool_input"]["command"], folder)
    except Exception as error:  # noqa: BLE001 - whatever breaks here must not stop the worker
        print(f"worker_guard.py could not read this command: {error!r}", file=sys.stderr)
        return 0
    if not refused:
        return 0
    rule, reason, way = refused[0]
    print(f"Refused by worker_guard.py: {reason}; {way}.", file=sys.stderr)
    record(rule, folder)
    return 2


if __name__ == "__main__":
    sys.exit(main())
