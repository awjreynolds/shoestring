"""Say in plain lines whether an orchestrator can start on a project. It starts no program of it.

usage: python3 -B check-project.py --settings FILE
Each line begins with `ok` or `NO`. When all are ok, it verifies the project check against a planted
fault when needed, checks the unbroken project, runs its pre-push hook without a push, and prints
one START line for each program.
Code 0: an orchestrator can start. Code 1: not yet.
"""

import hashlib
import importlib
import json
import os
import re
import shlex
import subprocess
import sys
import tempfile
import time
from collections import deque
from contextlib import contextmanager
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "loop"))
import grants
import kit
from kit import FACTORY, NOTES, Silent, factory_settings, said

from machine.shares import alive

# heavy.py starts nothing without a mark from the last three rounds of the alarm.
ROUNDS = 3
QUIET = "No program of the loop lives"
CHECK_SECONDS = 3300
SHELL_SETUP = {"set -e", "set -eu", "set -euo pipefail"}
FAILURE = re.compile(r"\b(?:FAIL(?:ED|URES?)?|ERRORS?|FATAL|PANIC|AssertionError)\b", re.IGNORECASE)
# How unittest and pytest name a failed test. Programs under test print the words of FAILURE too.
# A test that cannot be imported has dots in its name. Only the fixtures of a module may lack one in
# the brackets.
FAILED_TEST = re.compile(
    r"(?:FAIL|ERROR): (?:[^\W\d][\w.]* \([^\W\d]\w*(?:\.[\w<>]+)+\)"
    r"|(?:setUp|tearDown)Module \([\w.]+\))"
    r"|(?:FAILED|ERROR) \S+::\S"
)
SHOWN = 3


def places(settings):
    """Look whether each folder and file of the project exists."""
    lead, work = Path(settings["lead"]["folder"]), Path(settings["paths"]["folder"])
    needed = [
        settings["checkout"], settings["paths"]["goal"], kit.QUEUE,
        *settings["lead"]["prompts"], *(lead / name for name in NOTES), work / "briefs/rules.md",
        settings["threads"]["queue"], settings["threads"]["started"], work / "approved.json",
        work / "watch-place.json",
    ]  # fmt: skip
    missing = [str(path) for path in needed if not Path(path).exists()]
    if missing:
        yield False, f"missing: {', '.join(missing)}"
    else:
        kit.jobs(settings)
        kit.load(settings["threads"]["started"])
        kit.watcher(settings)
        kit.schedules(settings)
        yield True, "all folders, notes and prompts are there"


def repository(settings):
    """Look whether the checkout is the repository that the settings name."""
    why = kit.foreign(settings, settings["checkout"])
    yield not why, why or f"{settings['checkout']} is {settings['repository']}"


def programs(settings, file):
    """Ask each program for its paths. It must name the settings file of this project."""
    for child in settings["lead"]["children"]:
        try:
            told = said(*child["command"], "--paths", where="/").splitlines()
        except Silent as error:
            yield False, f"the program {child['name']} does not answer: {error}"
            continue
        good = f"read {file}" in told
        yield (
            good,
            f"the program {child['name']} "
            + ("answers" if good else f"reads another settings file: correct {file}"),
        )


def long_checks(settings, file):
    """A project with [hosted] needs the program that runs its long checks."""
    if "hosted" not in settings:
        return
    children = settings["lead"].get("children", [])
    if any(factory_settings.runs_long_checks(c["command"]) for c in children):
        return
    words = ["python3", "-B", str(FACTORY / "loop/hosted.py"), "--settings", str(file), "run"]
    # TOML refuses the two escapes that JSON writes for one character, and a bare DEL.
    command = json.dumps(words, ensure_ascii=False).replace("\x7f", "\\u007f")
    first = "" if children else "First take out a line `children = []`, if there is one. "
    yield (
        False,
        (
            f"[hosted] is there, but no program runs the long checks. {first}"
            "Where `lead` or `children` stands in braces or brackets, add the program inside. "
            f"Add these lines to {file}:\n"
            f'    [[lead.children]]\n    name = "long checks"\n    command = {command}'
        ),
    )


def alone(file):
    """Look whether a program of this project runs already."""
    told = said(sys.executable, "-B", str(FACTORY / "loop/rounds.py"), "--settings", str(file))
    yield (
        QUIET in told,
        "no program of this project runs yet"
        if QUIET in told
        else f"an orchestrator leads already, or its programs still run. {told.strip()}",
    )


def threads(settings):
    """Look whether T3 knows the project."""
    checkout = settings["checkout"]
    try:
        kit.job_rows.project_threads(
            settings, lambda *args: kit.rows({"threadId": str}, "t3", "thread", *args, "--json")
        )
    except Silent as error:
        yield (
            False,
            f"T3 does not know the project ({error}): t3 project add {shlex.quote(checkout)}",
        )
    else:
        yield True, "T3 knows the project"


def gauge(settings):
    """Look whether the gauge of both subscriptions answers."""
    try:
        plan = json.loads(said(*settings["threads"]["gauge"]))
        yield True, f"the gauge answers: {plan['build']} builds, {plan['review']} reviews"
    except Silent as error:
        yield False, f"the gauge does not answer: {error}"
    except (ValueError, KeyError, TypeError) as error:
        yield False, f"the answer of the gauge names nobody for the work: {error!r}"


def alarm(settings):
    """Look whether the memory alarm made a round just now, and whether it closed the builds."""
    mark, limit = Path(settings["alarm"]["mark"]), settings["alarm"]["round_seconds"] * ROUNDS
    age = time.time() - mark.stat().st_mtime if mark.exists() else None
    stale = age is None or not -5 <= age <= limit
    if stale or not alive(mark.with_name("memory-alarm.lock")):
        old = "left no mark" if age is None else f"left its last mark {age:.0f} seconds ago"
        if not stale:
            old = "has no lock holder"
        start = f"python3 -B {FACTORY}/machine/watch-memory.py start"
        yield False, f"the memory alarm {old}. Once for this Mac: {start}"
    else:
        yield True, "the memory alarm answers"
    danger = Path(settings["lead"]["closed"])
    try:
        why = danger.read_text(errors="replace").strip()
    except FileNotFoundError:
        pass
    else:
        yield False, f"builds are closed because of danger, only the user opens them: {why}"
    if danger.with_name("CLOSED-FOR-MEMORY").exists():
        yield True, "builds wait for memory: CLOSED-FOR-MEMORY opens by itself"


def limit(settings):
    """Look what the note of grants says about merges. Without the grant nothing is approved."""
    work = Path(settings["paths"]["folder"])
    approved = kit.load(work / "approved.json")
    if approved or (work / "train.json").exists():
        merger = importlib.import_module("merge-when-green")
        for path, read in ((merger.APPROVED, merger.granted), (merger.STATE, merger.state)):
            try:
                read()
            except (ValueError, RuntimeError, TypeError, AttributeError) as error:
                raise Silent(f"Repair {path}: {error}") from error
    if grants.merges(settings["lead"]["folder"]):
        yield True, "grants.md allows merges"
        return
    names = ", ".join(f"#{number}" for number in approved)
    yield (
        not approved,
        f"grants.md allows no merge, but approved.json holds {names}: take it out"
        if approved
        else "grants.md allows no merge: pull requests are only prepared",
    )


def paused(settings):
    """Look whether a finish goes on, or somebody else holds the dispatcher."""
    file = Path(settings["paths"]["folder"]) / kit.PAUSE
    if file.exists():
        why = " ".join(file.read_text(errors="replace").split()) or "it is empty"
        yield False, f"no job can start: {file} ({why}). Delete it when nobody needs it any more"
    else:
        yield True, "nothing holds the dispatcher"


def logged(settings, command, where, text=""):
    """Run a long command of the project. Return its code and the file with all that it said."""
    env = {key: value for key, value in os.environ.items() if key not in kit.ELSEWHERE}
    with tempfile.NamedTemporaryFile(
        dir=settings["paths"]["folder"], prefix="check-project-", suffix=".log", delete=False
    ) as log:
        try:
            run = subprocess.run(
                command, cwd=where, env=env, input=text.encode(), stdout=log,
                stderr=subprocess.STDOUT, timeout=CHECK_SECONDS, check=False,
            )  # fmt: skip
        except (OSError, subprocess.TimeoutExpired) as error:
            raise Silent(f"{error}. Full output: {log.name}") from error
    return run.returncode, log.name


def last_lines(log):
    """Return the last lines of a log that say something, as one line."""
    with open(log, errors="replace") as output:
        return " | ".join(deque((row.strip()[:180] for row in output if row.strip()), maxlen=5))


def failures(log):
    """Return up to three different lines that tell a failure, and the last line of the log.

    Lines that name a failed test are the answer. Without one, each line with a word of FAILURE is.
    """
    last, tests, others = "nothing", [], []
    with open(log, errors="replace") as output:
        for line in output:
            last = line.rstrip()
            found = tests if FAILED_TEST.match(last) else others
            if len(found) < SHOWN and last[:180] not in found and FAILURE.search(last):
                found.append(last[:180])
    return tests or others, last


def check(settings, checkout, base, broken=False):
    """Run the same command under the same lock for the planted fault and the clean check."""
    lock = ["lockf", "-k", settings["paths"]["checks_lock"]]
    words = settings["handover"]["check"]
    command = [*lock, *words, base]
    print(f"    the check of the project runs: {shlex.join(command)}", flush=True)
    code, log = logged(settings, command, checkout)
    found, last = failures(log)
    if broken:
        text = words[-1].replace("\n", " ")
        if not code:
            return False, (
                f"the check does not notice a broken behaviour: `{text}`. "
                f"The checkout is untouched. Fix the command or check.patch and retry. "
                f"Last lines: {last_lines(log)}. "
                f"Full output: {log}"
            )
        # A failed lock, missing wrapper or changed commit is no failure of the command.
        prefix = f"REQUIRED CHECKS RED: `{words[-1]}` ended with code "
        if code == 1 and last.startswith(prefix.splitlines()[-1]):
            return True, f"the check failed with the planted fault. Full output: {log}"
    elif not code:
        head = said("git", "-C", checkout, "rev-parse", "HEAD").strip()
        if last.startswith(f"REQUIRED CHECKS GREEN {head}"):
            return True, f"the check of the project ends with: {last}"
    reason = f"exit {code}" if code else "the check of the project ends with"
    detail = " | ".join(dict.fromkeys([*found, last[:180]]))
    return False, f"{reason}: {detail}. Full output: {log}"


@contextmanager
def on_branch(tree, commit):
    """Put a detached worktree on a new branch for a while. A branch that exists stays as it is."""
    name = first = "job-0-start-check"
    number = 1
    # This also finds the branches below the name, which would keep Git from making it.
    while said("git", "for-each-ref", f"refs/heads/{name}", where=tree):
        number += 1
        name = f"{first}-{number}"
    ref = f"refs/heads/{name}"
    # The zeros let Git refuse when somebody made the branch just now.
    said("git", "update-ref", ref, commit, "0" * len(commit), where=tree)
    try:
        said("git", "symbolic-ref", "HEAD", ref, where=tree)
        yield ref
    finally:
        said("git", "update-ref", "-d", ref, where=tree)


def push_hook(settings, tree, commit):
    """Run the pre-push hook as Git does when a hand-over pushes a new branch. Nothing is pushed.

    The tree is the temporary one of the green check, so the hook finds what that check prepared, as
    in a hand-over. It is at the commit of the work branch, which origin has already.
    Limits: hooks in the Git config are not looked at, and of several push addresses only the first.
    """
    path = ("rev-parse", "--path-format=absolute", "--git-path", "hooks/pre-push")
    hook = Path(said("git", *path, where=tree).strip())
    if not (hook.is_file() and os.access(hook, os.X_OK)):
        return
    rows = map(str.strip, hook.read_text(errors="replace").splitlines())
    steps = [row for row in rows if row and not row.startswith("#") and row not in SHELL_SETUP]
    words = settings["handover"]["check"][-1].strip()
    # Only the check gets the variable BASE. A push does not.
    same = [row.removeprefix("exec ") for row in steps] == [words]
    if same and not re.search(r"\bBASE\b", words):
        yield True, f"the push hook {hook} only repeats the check that is green, so it did not run"
        return
    url = said("git", "remote", "get-url", "--push", "origin", where=tree).splitlines()[0]
    print(f"    the push hook runs, nothing is pushed: {hook}", flush=True)
    command = ["git", "hook", "run", "--to-stdin=/dev/stdin", "pre-push", "--", "origin", url]
    with on_branch(tree, commit) as ref:
        pushed = f"{commit} {commit} {ref} {'0' * len(commit)}\n"
        code, log = logged(settings, command, tree, pushed)
    if code:
        yield (
            False,
            (
                f"the push hook {hook} refuses each push, exit {code}: "
                f"{last_lines(log) or 'it said nothing'}. Repair the hook or the settings "
                f"{factory_settings.chosen()}. Full output: {log}"
            ),
        )
    else:
        yield True, "the push hook lets a branch pass"


@contextmanager
def worktree(checkout, commit):
    """Give each run a fresh copy, including when a failed test left build products behind."""
    with tempfile.TemporaryDirectory(prefix="project-check-") as folder:
        tree = Path(folder) / "tree"
        said("git", "-C", checkout, "worktree", "add", "-q", "--detach", tree, commit)
        try:
            yield tree
        finally:
            said("git", "-C", checkout, "worktree", "remove", "--force", tree)


def plant(patch, base, tree, *, check_only=False):
    """Even a previously proven patch must still fit the work branch."""
    options = ["--check"] if check_only else []
    try:
        said("git", "apply", *options, patch, where=tree)
    except Silent as error:
        raise Silent(
            f"{patch} does not apply to {base}: {error}. "
            "The checkout is untouched. Rewrite the patch against this branch and retry"
        ) from error


def proof(settings):
    """Remember a failed check only after the same command passed on the unbroken commit."""
    checkout, base = settings["checkout"], f"origin/{settings['train']['work']}"
    work = Path(settings["paths"]["folder"])
    patch, record = work / "check.patch", work / kit.PROOF
    if not patch.is_file():
        missing = f"write {patch} to break one tested behaviour on {base}, then repeat the check"
        if record.exists():
            yield False, f"missing fault patch. The checkout is untouched. Please {missing}"
        else:
            yield (
                True,
                (
                    f"open point: no proof the check catches a fault. {missing}. "
                    "Until then a pre-push hook is not tried either"
                ),
            )
            yield check(settings, checkout, base)
        return

    command = settings["handover"]["check"]
    if (
        len(command) < 2
        or Path(command[-2]).resolve() != FACTORY / "loop/project-check.py"
        or not command[-1].strip()
    ):
        yield False, "set handover.check to run loop/project-check.py with the project command"
        return
    digest = hashlib.sha256(patch.read_bytes()).hexdigest()
    evidence = {"check": command, "sha256": digest}
    known = record.exists() and kit.load(record) == evidence
    ref = f"refs/remotes/{base}^{{commit}}"
    commit = said("git", "-C", checkout, "rev-parse", "--verify", ref).strip()
    if not known:
        with worktree(checkout, commit) as tree:
            plant(patch, base, tree)
            caught, message = check(settings, tree, base, broken=True)
        yield caught, message
        if not caught:
            return

    with worktree(checkout, commit) as tree:
        if known:
            plant(patch, base, tree, check_only=True)
        good, message = check(settings, tree, base)
        yield good, message
        if not good:
            return
        yield from push_hook(settings, tree, commit)
    if kit.read(factory_settings.chosen())["handover"]["check"] != command or (
        hashlib.sha256(patch.read_bytes()).hexdigest() != digest
    ):
        yield False, "the command or check.patch changed during the check. Repeat the check"
        return
    if not known:
        kit.safe_write.replace(record, json.dumps(evidence) + "\n")


def answers(looks):
    """Print each answer and return how many say NO."""
    bad = 0
    for name, look in looks.items():
        try:
            found = list(look())
        except (Silent, OSError, ValueError) as error:
            found = [(False, f"{name}: {error}")]
        for good, text in found:
            print("ok " if good else "NO ", text)
            bad += not good
    return bad


def main():
    """Judge the settings first, then ask everything else and print each answer."""
    file = factory_settings.chosen()
    if sys.argv[1:]:
        raise SystemExit(__doc__)
    found = factory_settings.read(file, {})
    if why := factory_settings.push_fault(found):
        sys.exit(f"NO  {file}: {why}")
    lead = found.get("lead")
    # The full look below refuses a missing key before it can say which lines to add.
    if "hosted" in found and isinstance(lead, dict) and "children" not in lead:
        sys.exit("\n".join(f"NO  {text}" for _, text in long_checks(found, file)))
    settings = kit.own(file)
    if "before_push" not in settings:
        print("ok  no before_push command configured")
    import rounds

    with rounds.gate() as gate:
        before = gate.read()
    print(f"ok  the settings are complete: {file}")
    looks = {
        "folders": lambda: places(settings),
        "checkout": lambda: repository(settings),
        "programs": lambda: programs(settings, file),
        "long checks": lambda: long_checks(settings, file),
        "other orchestrator": lambda: alone(file),
        "T3": lambda: threads(settings),
        "gauge": lambda: gauge(settings),
        "alarm": lambda: alarm(settings),
        "merges": lambda: limit(settings),
        "pause": lambda: paused(settings),
    }
    # The check can take long. It runs only when nothing else stands in the way.
    final = {name: looks[name] for name in ("other orchestrator", "pause")}
    if bad := answers(looks) or answers({"check": lambda: proof(settings)}) or answers(final):
        sys.exit(f"\nAn orchestrator cannot start yet: {bad} x NO")
    with rounds.gate(exclusive=True) as gate:
        if gate.read() != before:
            sys.exit("REFUSED: Finish ran during the check. Nothing started. Repeat the check")
        gate.truncate(0)
    print("\nAn orchestrator can start. Run each line as a background task of its own:")
    for child in settings["lead"]["children"]:
        print(f"START {child['name']}: exec {shlex.join(child['command'])}")


if __name__ == "__main__":
    main()
