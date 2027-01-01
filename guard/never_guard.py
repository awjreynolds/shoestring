"""The guard, a hook before each shell command, for every project of the list.

It refuses pkill and killall, a recursive rm that can hit what is not its own, a deletion in the
folders of another project, and the removal of a worktree where a thread still works. It counts a
bare lake or cargo, and refuses none. A refusal ends with code 2, everything else lets it pass.
"""

import hashlib
import itertools
import json
import os
import re
import shlex
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent), str(HERE), str(HERE.parent / "delegation")]
import projects
from shell_words import flat, steps

import safe_write

BUSY = HERE.parent / "loop/busy-folder.py"
SECONDS = 7
SCRATCH = ("/tmp", "/private/tmp", "/var/folders", "/private/var/folders")
BEFORE = {
    "if", "then", "elif", "else", "do", "while", "until", "!", "{", "time", "command", "exec",
    "nohup", "env", "sudo", "builtin", "noglob", "xargs", "export", "local", "readonly",
    "declare", "typeset",
}  # fmt: skip
ASSIGNED = re.compile(r"([A-Za-z_]\w*)=(.*)", re.DOTALL)
VARIABLE = re.compile(r"\$\{?([A-Za-z_]\w*)(?::\?[^}]*)?\}?")
RECURSIVE = re.compile(r"--recursive|-[A-Za-z]*[rR][A-Za-z]*")
KNOWN = {
    "build", "test", "check", "clippy", "run", "exe", "env", "fmt", "clean", "doc", "bench",
    "update", "lint",
}  # fmt: skip
GENERATED = re.compile(
    r"(?:build|runtime/target|\.lake)(?:/|$)|(?:.*/)?(?:__pycache__|node_modules|\.venv)(?:/|$)"
)
THREAD_FOLDER = re.compile(r".*-[0-9a-f]{16}")
WILD = re.compile(r"[*?\[]")
UNKNOWN = "\0"
BY_ID = "stop a program by the id you saved when you started it: kill ID"
EXACT = "write out the exact path of each thing to delete, one after the other, and no wildcard"
NAMED = "write out the exact path to delete, or set the variable to it in the same command"
ENDED = "wait until the thread has ended"
FOLDER = "write out the exact folder, so that this rail can ask whether its thread has ended"
INSIDE = "delete only inside your own folder or your own named folder below /tmp"
ANOTHER = ("other project", "this deletes in the folders of another project", INSIDE)


def git(folder, *args):
    return subprocess.run(
        ["git", *args], cwd=folder, check=True, capture_output=True, text=True, timeout=3
    ).stdout.strip()


def mark(folder, source, command):
    """One repository's successful check of this exact commit, tree and command."""
    common = Path(git(folder, "rev-parse", "--path-format=absolute", "--git-common-dir"))
    commit = git(folder, "rev-parse", "--verify", "--end-of-options", f"{source}^{{commit}}")
    tree = git(folder, "rev-parse", f"{commit}^{{tree}}")
    key = hashlib.sha256(json.dumps([commit, command]).encode()).hexdigest()
    return common / "before-push" / tree / key


def before_push():
    place = projects.read().holder(Path.cwd())
    if place and place.project and (why := place.project.own.push_error):
        sys.exit(f"{why}. Repair the settings and retry. No mark written.")
    if not place or not place.project or not (command := place.project.own.before_push):
        sys.exit("No before_push command in this project's settings. No mark written.")
    root = place.root
    try:
        checked = mark(root, "HEAD", command)
        checked.unlink(missing_ok=True)
        if git(root, "status", "--porcelain"):
            sys.exit(
                "Uncommitted files. Commit or set them aside before checking. No mark written."
            )
        if subprocess.run(command, cwd=root, check=False).returncode:
            sys.exit(f"Failed: {shlex.join(command)}. Repair and run again. No mark written.")
        if checked != mark(root, "HEAD", command) or git(root, "status", "--porcelain"):
            sys.exit(
                "The check changed the worktree or HEAD. Review and run again. No mark written."
            )
        checked.parent.mkdir(parents=True, exist_ok=True)
        safe_write.replace(checked, "")
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        sys.exit(f"Check failed: {error}. No mark written. Check the folder and retry.")
    print(f"Green: {shlex.join(command)}")


def sources(folder, args):
    """Yield the source of each branch update. A deletion has no source."""
    if {"--delete", "-d", "--dry-run", "-n"} & set(args):
        return
    remote = any(arg.startswith("--repo=") for arg in args)
    refs = []
    words = iter(args)
    for word in words:
        if word in ("--repo", "--receive-pack", "--exec", "--push-option", "-o"):
            next(words, None)
            remote |= word == "--repo"
        elif word in ("--all", "--branches", "--mirror"):
            yield "*"
        elif not word.startswith("-"):
            if remote:
                refs.append(word)
            remote = True
    if not refs and "--tags" in args:
        return
    for ref in refs or ["HEAD"]:
        source, colon, dest = ref.removeprefix("+").partition(":")
        if not colon:
            dest = git(folder, "symbolic-ref", "HEAD") if source == "HEAD" else source
        if (not source and dest) or dest.removeprefix("refs/heads/").startswith("backup/"):
            continue
        if not dest.startswith("refs/tags/"):
            yield source or "*"


class Shell:
    """Follows the folder and the variables through one command and collects what its rules find."""

    def __init__(self, folder, place, known):
        self.root, self.project, self.known = place.root, place.project, known
        # Each folder where the command can stand now: a cd into a variable can lead to several.
        self.folders, self.outer = [os.path.realpath(folder)], []
        self.values, self.refused = {"PWD": [self.folder]}, []
        self.counted, self.removed = [], []
        self.moves_head = False
        self.lead = self.project is not None and self.root == self.project.checkout
        self.reach = self.reached()
        self.does = {
            "for": self.loop,
            "cd": self.enter,
            "read": self.ask_for,
            **dict.fromkeys(("case", "[", "[[", "test"), self.looked_at),
            **dict.fromkeys(("pkill", "killall"), self.by_name),
        }
        if self.project:
            self.does |= dict.fromkeys(("lake", "cargo"), self.count)
            self.does |= dict.fromkeys(("rmdir", "unlink", "trash"), self.other)
            self.does |= {"rm": self.remove, "find": self.find, "git": self.git}

    @property
    def folder(self):
        return self.folders[0]

    def reached(self):
        """Return the projects in which this session may clean up.

        A worker has its own. A session in a checkout leads: it also has the factory, and one in
        the factory has them all, because the orchestrators work there.
        """
        if self.lead and self.root == self.known.factory:
            return self.known.all
        factory = [one for one in self.known.all if one.checkout == self.known.factory]
        return [self.project, *(factory if self.lead else [])]

    def value(self, kind, text):
        """Return the possible values of a piece of a word.

        A variable that nothing sets is empty, as in a new shell.
        """
        if kind == "sub":
            first = [flat(word) for word in text[0]] if text else []
            if first[:1] == ["mktemp"]:
                return ["/tmp/made-by-mktemp"]
            if first in (["pwd"], ["pwd", "-P"]):
                return [self.folder]
            top = first == ["git", "rev-parse", "--show-toplevel"]
            return [str(self.root)] if top else [UNKNOWN]
        if kind != "var":
            return [text]
        name = VARIABLE.fullmatch(text)
        if not name:
            return [UNKNOWN]
        known = self.values.get(name[1], [os.environ.get(name[1], "")])
        return filled(known) if ":?" in text else known

    def words(self, word):
        """Return each text that a word can stand for."""
        choices = itertools.product(*(self.value(*piece) for piece in word))
        found = ["".join(choice) for choice in itertools.islice(choices, 200)]
        home = word and word[0][0] == "plain" and word[0][1].startswith("~")
        return [os.path.expanduser(text) for text in found] if home else found

    def place(self, text, folder=None):
        """Return the full path of a text. One with an unknown start keeps that start."""
        whole = text if text.startswith(UNKNOWN) else os.path.join(folder or self.folder, text)
        return os.path.normpath(whole)

    def step(self, words):
        """Take one simple command: remember what it sets, and judge what it runs."""
        words = list(words)
        while words:
            first = flat(words[0])
            assigned = ASSIGNED.fullmatch(first) if words[0][0][0] == "plain" else None
            if assigned:
                kind, text = words[0][0]
                rest = [(kind, text.partition("=")[2]), *words[0][1:]]
                self.values.setdefault(assigned[1], []).extend(self.words(rest))
            elif first not in BEFORE:
                break
            words.pop(0)
        if words:
            judge_it = self.does.get(os.path.basename(flat(words[0])))
            if judge_it:
                judge_it(words)

    def loop(self, words):
        if len(words) > 3:
            texts = [text for word in words[3:] for text in self.words(word)]
            self.values.setdefault(flat(words[1]), []).extend(texts)

    def enter(self, words):
        texts = self.words(words[-1]) if len(words) > 1 else [str(Path.home())]
        self.folders = self.places(self.folders, texts)

    def places(self, folders, texts):
        """Return the full path of each text from each folder, at most 200."""
        found = (self.place(text, folder) for folder in folders for text in texts)
        return list(dict.fromkeys(itertools.islice(found, 200)))

    def ask_for(self, words):
        self.values.update({flat(word): [UNKNOWN] for word in words[1:]})

    def looked_at(self, words):
        """Take each variable that a test or a case names as one that is not empty."""
        for piece in itertools.chain(*words):
            name = VARIABLE.fullmatch(piece[1]) if piece[0] == "var" else None
            if name:
                self.values[name[1]] = filled(self.value(*piece))

    def by_name(self, words):
        name = os.path.basename(flat(words[0]))
        self.refused.append((name, f"{name} can hit the programs of others", BY_ID))

    def count(self, words):
        """Note a build beside the queue by its known subcommand only."""
        name, options = os.path.basename(flat(words[0])), [flat(word) for word in words[1:]]
        if not {"--version", "-V", "--help", "-h"} & set(options):
            known = [word for word in options if word in KNOWN][:1]
            self.counted.append(" ".join(["bare", name, *known]))

    def git(self, words):
        """Note each folder that git worktree remove names. Refuse one that cannot be read."""
        words, bases = words[1:], self.folders
        while words and flat(words[0]).startswith("-"):
            option = flat(words.pop(0))
            if option in ("-C", "-c") and words:
                texts = self.words(words.pop(0))
                bases = self.places(bases, texts) if option == "-C" else bases
            elif option.startswith("--git-dir="):
                bases = [UNKNOWN]
        if words and flat(words[0]) in {
            "commit",
            "checkout",
            "switch",
            "merge",
            "rebase",
            "cherry-pick",
            "reset",
            "pull",
            "revert",
            "am",
            "update-ref",
        }:
            # The hook runs before the whole shell command. A later push would see a new HEAD.
            self.moves_head = True
        if words and flat(words[0]) == "push":
            for base in bases:
                self.push(base, words[1:])
            return
        if [flat(word) for word in words[:2]] != ["worktree", "remove"]:
            return
        for word in words[2:]:
            for text in [] if flat(word).startswith("-") else self.words(word):
                for base in bases:
                    self.worktree(base, text)

    def push(self, folder, words):
        place = self.known.holder(folder) if UNKNOWN not in folder else None
        project = place.project if place else self.project
        if not project:
            return
        settings = project.own
        if settings.push_error:
            self.refused.append(
                ("push", f"nothing pushed, {settings.push_error}", "repair the settings and retry")
            )
            return
        if not (command := settings.before_push):
            return
        try:
            args = [self.words(word) for word in words]
            if all(len(arg) == 1 for arg in args) and all(
                not self.moves_head and mark(folder, source, command).is_file()
                for source in sources(folder, [arg[0] for arg in args])
            ):
                return
        except (OSError, ValueError, subprocess.SubprocessError):
            pass
        self.refused.append(
            (
                "push",
                f"nothing pushed, no green mark for {shlex.join(command)}",
                f"run python3 -B {shlex.quote(str(HERE / 'never_guard.py'))} --before-push on the commit to push",
            )
        )

    def worktree(self, base, text):
        """Note one folder of a worktree.

        Git takes the end of its path too, for a worktree of the repository of the base. When that
        repository or the path is unknown, each project in reach is searched for the last name.
        """
        path = os.path.normpath(os.path.join(base, text))
        name = os.path.basename(path)
        repository = projects.repository(base)
        named = [
            tree
            for tree in (projects.worktrees(repository) if repository and text else [])
            if tree.endswith(f"/{text}")
        ]
        if not text or UNKNOWN in name or WILD.search(name):
            reason = "this worktree remove does not say which folder"
            self.refused.append(("worktree unknown", reason, FOLDER))
        elif named:
            self.refused.extend([ANOTHER] if any(map(self.foreign, named)) else [])
            self.removed.extend(named)
        elif UNKNOWN in path or WILD.search(path) or "/" not in text and not repository:
            places = [self.known.trees(project) / name for project in self.reach]
            there = [str(place) for place in places if place.is_dir()]
            self.removed.extend(there or [str(places[0])])
        elif self.foreign(path):
            self.refused.append(ANOTHER)
        else:
            self.removed.append(path)

    def asked(self):
        """Return the noted worktrees, each below the checkout whose threads T3 Code must name."""
        found = {}
        for path in dict.fromkeys(self.removed):
            held = self.known.holder(path)
            project = held.project if held and held.project else self.project
            checkout = projects.main_checkout(Path(path)) or project.checkout
            found.setdefault(checkout, []).append(path)
        return found

    def find(self, words):
        """Judge where a find that deletes begins."""
        texts = [flat(word) for word in words]
        if "-delete" not in texts and not {"-exec", "-execdir", "-ok"} & set(texts):
            return
        if "-delete" not in texts and "rm" not in map(os.path.basename, texts):
            return
        starts = itertools.takewhile(lambda word: flat(word)[:1] not in "-(!", words[1:])
        found = [text for word in starts for text in self.words(word)] or ["."]
        if any(self.foreign(f"{text}/x") for text in found):
            self.refused.append(ANOTHER)

    def other(self, words):
        """Refuse a plain deletion in the folders of another project."""
        targets = [word for word in words[1:] if not flat(word).startswith("-")]
        if any(self.foreign(text) for word in targets for text in self.words(word)):
            self.refused.append(ANOTHER)

    def remove(self, words):
        """Judge each target of an rm that goes into folders. A plain rm keeps to its project."""
        flags = [flat(word) for word in words[1:] if flat(word).startswith("-")]
        if not any(RECURSIVE.fullmatch(flag) for flag in flags):
            self.other(words)
            return
        for word in words[1:]:
            if not flat(word).startswith("-"):
                self.target(word)

    def target(self, word):
        """Refuse a target that can be empty, is a wildcard outside the build output or is outside."""
        texts = self.words(word)
        if flat(word) != "/" and any(text.strip("/") in ("", UNKNOWN) for text in texts):
            reason = "the target of this recursive rm can be empty"
            self.refused.append(("rm variable", reason, NAMED))
        elif not all(self.exact(self.place(text)) for text in texts) and not self.quoted_name(word):
            reason = "a recursive rm with a wildcard can hit what is not yours"
            self.refused.append(("rm wildcard", reason, EXACT))
        elif not all(self.inside(text) for text in texts):
            reason = "this recursive rm has a target outside your folder"
            self.refused.append(("rm outside", reason, INSIDE))

    def quoted_name(self, word):
        """Only literal text in quotes names an existing path despite wildcard characters."""
        if any(kind != "text" or text.startswith("$((") for kind, text in word):
            return False
        name = flat(word)
        return bool(WILD.search(name)) and all(
            os.path.exists(os.path.join(folder, name)) for folder in self.folders
        )

    def foreign(self, text):
        """Say whether a path lies in the folders of a project that is not this one's to clean.

        A folder on the way may be a link. The last name counts as a link itself, unless a / ends
        it.
        """
        path = self.place(text)
        if UNKNOWN in path:
            return False
        head, name = os.path.split(path)
        real = os.path.realpath(path if text.endswith("/") else head)
        for one in (path, real if text.endswith("/") else os.path.join(real, name)):
            held = self.known.holder(one)
            if held and held.project not in self.reach:
                return True
            stray = held is None and self.known.top in Path(one).parents
            if stray and self.reach is not self.known.all:
                return True
        return False

    def tree(self, path):
        """Return the worktree or checkout that this command may clean, and the path below it."""
        held = self.known.holder(path)
        if held is None or held.project not in self.reach:
            return None, path
        return held.root, path[len(str(held.root)) + 1 :]

    def exact(self, path):
        """Say whether a path has no wildcard, or only below its build output or scratchpad."""
        wild = WILD.search(path)
        if not wild:
            return True
        fixed = path[: wild.start()].rpartition("/")[0]
        if fixed.startswith(UNKNOWN):
            return bool(GENERATED.search(fixed.partition("/")[2]))
        if re.sub(r"[^A-Za-z0-9]", "-", str(self.root)) in fixed.split("/"):
            return True
        root, rest = self.tree(f"{fixed}/x")
        if root and self.is_state(root, f"{fixed}/", rest) and "/__pycache__/" not in rest:
            return False
        if self.lead and fixed in self.all_trees():
            return bool(GENERATED.match("/".join(Path(path).parts[len(Path(fixed).parts) + 1 :])))
        return root is not None and self.owned(root) and bool(GENERATED.match(rest))

    def is_state(self, root, folder, rest):
        """Say whether a folder of a checkout can hold the state of its project."""
        project = next((one for one in self.reach if one.checkout == root), None)
        if project is None:
            return False
        state = project.own.folder and f"{project.own.folder}/"
        near = bool(state) and (folder.startswith(state) or state.startswith(folder))
        return near or rest.startswith(".lake/")

    def all_trees(self):
        """Return each folder that holds only worktrees of projects that this lead may clean."""
        return [
            str(self.known.trees(project))
            for project in self.reach
            if all(one in self.reach for one in self.known.shared(project))
        ]

    def owned(self, root):
        """Say whether a folder is the own one or a second worktree that no thread has."""
        second = self.known.top in root.parents and not THREAD_FOLDER.fullmatch(root.name)
        return root == self.root or second

    def inside(self, text):
        """Say whether an exact path lies in an own folder, a scratch folder or the own reports."""
        import tempfile

        path = self.place(text)
        if UNKNOWN in path:
            return True
        if self.foreign(text):
            return False
        root, rest = self.tree(path)
        scratch = [*SCRATCH, tempfile.gettempdir()]
        if root is None and any(path.startswith(f"{place}/") for place in scratch):
            return path not in scratch
        if root and rest:
            lead = self.lead and GENERATED.match(rest)
            if self.owned(root) or lead or path.endswith("/__pycache__"):
                return True
        return self.reports(path)

    def reports(self, path):
        """Say whether a path lies in the state of a project, for a worker only its own reports."""
        if self.lead:
            states = [project.own.folder for project in self.reach]
            return any(state and path.startswith(f"{state}/") for state in states)
        state, branch = self.project.own.folder, self.project.own.branch
        number = re.search(branch, self.root.name) if state and branch else None
        if not number or not number.re.groups or not number[1]:
            return False
        return bool(re.match(rf"{re.escape(f'{state}/{number[1]}')}\b", path))


def filled(values):
    """Return the values of a variable that is known not to be empty."""
    return [f"{UNKNOWN}set" if value in ("", UNKNOWN) else value for value in values]


def t3(checkout, end, *words):
    """Return the answer of T3 Code for the project of a checkout, before a moment."""
    import subprocess
    import tempfile

    # A file and no pipe: a child of a killed t3 could hold a pipe open.
    with tempfile.TemporaryFile("w+") as said:
        subprocess.run(
            ["t3", "thread", *words, "--json"], cwd=checkout, stdout=said,
            stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL,
            timeout=max(0.01, end - time.monotonic()), check=True,
        )  # fmt: skip
        said.seek(0)
        return json.load(said)


def worker_of(checkout, folders, end):
    """Return the title of an open thread that works in one of the folders, or an empty text."""
    import functools
    import importlib.util

    spec = importlib.util.spec_from_file_location("busy_folder", BUSY)
    program = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(program)
    rows = t3(checkout, end, "list")
    show = functools.cache(lambda thread: t3(checkout, end, "show", thread))
    return next(filter(None, (program.busy(folder, rows, show) for folder in folders)), "")


def busy(asked, seconds=SECONDS):
    """Return why a worktree must stay: a thread works there, or T3 Code does not say in time.

    Args:
        asked: The folders below the checkout of their project.
        seconds: How long all answers together may take.
    """
    import subprocess

    end = time.monotonic() + seconds
    for checkout, folders in asked.items():
        try:
            title = worker_of(checkout, folders, end)
        except (OSError, ValueError, LookupError, TypeError, AttributeError,
                subprocess.SubprocessError):  # fmt: skip
            return f"nobody can say whether a thread still works in {folders[0]}"
        if title:
            return f"the thread '{title}' still works in this folder"
    return ""


def judge(command, folder, known, ask=busy):
    """Return the refusals as rule, reason and right way, and the names of what is only counted."""
    place = known.holder(os.path.realpath(folder))
    if place is None:
        return [], []
    shell = Shell(folder, place, known)
    for step in steps(command):
        if step == "open":
            shell.outer.append(shell.folders)
        elif step == "close":
            shell.folders = shell.outer.pop() if shell.outer else shell.folders
        else:
            shell.step(step)
    if shell.removed and not shell.refused and (reason := ask(shell.asked())):
        shell.refused.append(("worktree busy", reason, ENDED))
    return shell.refused, shell.counted


def record(place, rule, folder, verdict="refused"):
    """Add one line to the log of the project, never the command.

    Without a log in the settings of the project it lies beside the list. A log that cannot be
    written changes no decision.
    """
    named = place.project.own.refusals if place.project else ""
    log = Path(named or projects.machine_file().parent / "refusals.log")
    stamp = time.strftime("%Y-%m-%d %H:%M:%S UTC", time.gmtime())
    words = (stamp, verdict, "never_guard", rule, folder)
    line = "\t".join(" ".join(word.split()) for word in words) + "\n"
    try:
        log.parent.mkdir(parents=True, exist_ok=True)
        how = os.O_WRONLY | os.O_APPEND | os.O_CREAT | os.O_NONBLOCK
        number = os.open(log, how, 0o600)  # direct write: one line in one step, waits for nobody
        with open(number, "wb", buffering=0) as out:  # direct write: the same
            out.write(line.encode("utf-8", "replace"))
    except OSError:
        return


def called():
    """Return the call of the hook and the real path of its folder, or None for other input."""
    try:
        asked = json.load(sys.stdin)
        return (asked, os.path.realpath(asked["cwd"])) if asked["cwd"] else None
    except (ValueError, TypeError, LookupError, RecursionError):
        return None


def main():
    if sys.argv[1:] == ["--before-push"]:
        return before_push()
    call = called()
    if call is None:
        return 0
    asked, real = call
    known, folder = projects.read(), asked["cwd"]
    place = known.holder(real)
    if place is None:
        return 0
    try:
        refused, counted = judge(asked.get("tool_input", {}).get("command", ""), folder, known)
    except (ValueError, IndexError, TypeError, AttributeError, RecursionError):
        record(place, "command", folder, "could not read")
        return 0
    for name in counted:
        record(place, name, folder, "would refuse")
    if not refused:
        return 0
    rule, reason, way = refused[0]
    print(f"Refused by never_guard.py: {reason}; {way}.", file=sys.stderr)
    record(place, rule, folder)
    return 2


if __name__ == "__main__":
    sys.exit(main())
