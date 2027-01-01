"""Hand over a finished branch: join the base, check, push, open the pull request, tell the lead.

usage: handover.py --settings FILE NUMBER --report FILE [--pr TEXTFILE] [--base BASE]
                   [--branch NAME] [--local]
       handover.py --settings FILE --join FOLDER
       handover.py --settings FILE --paths

Run it in your own folder. The last line is HANDED OVER or REFUSED with what is wrong and the next
step. It stops at the first conflict or red check and solves none. A second run goes on from where
you are.
  --pr       the text of the pull request: line 1 is the title, line 2 is empty. Without it the
             open one keeps its text
  --base     the base of the pull request, when it is not `train.work` of the settings
  --branch   the branch of the pull request, when it is not the branch of your folder
  --local    everything without the push and the pull request. Red checks do not stop it: the lead
             reads which are red
  --join     for the merge program: join, check and push a branch that is already on GitHub, and
             tell nobody
  --paths    print each path that a hand-over would read or write, and do nothing
"""

import argparse
import functools
import json
import os
import re
import runpy
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent)]
import private_words
from own_repository import is_own, strangers
from state_owner import stranger

import factory_settings
import safe_write
from factory_settings import OTHERS, PATTERN, PLACE

FORM = {
    "repository": str,
    "checkout": PLACE,
    "paths": {
        **dict.fromkeys(("folder", "goal", "checks_lock"), PLACE),
        "refusals?": PLACE,
        OTHERS: str,
    },
    "train": {"work": str, "release?": str, OTHERS: str},
    # `private_words`: a file on this Mac with more words that may not leave it.
    # `statements`: the command that compares them again, and the one file that it may change.
    "handover": {
        "join": [str],
        "check": [str],
        "private": PATTERN,
        "private_words?": PLACE,
        "statements?": {"command": [str], "file": str},
    },
}
SETTINGS = factory_settings.read(factory_settings.chosen(), FORM)
FOLDER = Path(SETTINGS["paths"]["folder"])
GOAL = Path(SETTINGS["paths"]["goal"])
LOCK = Path(SETTINGS["paths"]["checks_lock"])
REPO, CHECKOUT = SETTINGS["repository"], SETTINGS["checkout"]
WORK, RELEASE = SETTINGS["train"]["work"], SETTINGS["train"].get("release")
JOIN, CHECK = SETTINGS["handover"]["join"], SETTINGS["handover"]["check"]
STATEMENTS = SETTINGS["handover"].get("statements")
PRIVATE = re.compile(SETTINGS["handover"]["private"])
WORDS = SETTINGS["handover"].get("private_words")
REPAIR = "repair it, commit, and run this command again"
NO_FORCE = "look who pushed there with git log, join that commit, and never force"


class Refused(Exception):
    """A reason to stop, with the short name of the rule and the next step."""

    def __init__(self, rule, why, step):
        super().__init__(why)
        self.rule, self.step = rule, step


def record(rule, folder):
    """Add a refusal to the log of all rails, when the settings name one.

    The line has the form of that log. A log that cannot be written changes nothing for the caller.
    """
    if not (log := SETTINGS["paths"].get("refusals")):
        return
    words = time.strftime("%Y-%m-%d %H:%M:%S UTC", time.gmtime()), "refused", "handover", rule
    line = "\t".join(" ".join(str(word).split()) for word in (*words, folder)) + "\n"
    try:
        how = os.O_WRONLY | os.O_APPEND | os.O_CREAT | os.O_NONBLOCK
        handle = os.open(log, how, 0o600)  # direct write: one line in one step, waits for nobody
        try:
            os.write(handle, line.encode("utf-8", "replace"))
        finally:
            os.close(handle)
    except OSError:
        return


class Parser(argparse.ArgumentParser):
    """A parser whose complaint is a refusal like every other."""

    def error(self, message):
        """Refuse a call that cannot be read."""
        raise Refused("call", message, "read the usage with --help")


def run(folder, *command, text=None):
    """Run one command in a folder and return its result."""
    return subprocess.run(
        command, cwd=folder, capture_output=True, text=True, input=text, check=False
    )


def said(rule, step, folder, *command, text=None):
    """Return the output of a command, or refuse with what it said."""
    done = run(folder, *command, text=text)
    if done.returncode:
        raise Refused(
            rule, f"{' '.join(command[:3])}: {(done.stderr + done.stdout).strip()[-1500:]}", step
        )
    return done.stdout.strip()


def git(folder, *arguments):
    """Return the output of git, or refuse."""
    return said("git", REPAIR, folder, "git", *arguments)


def own_state():
    """Refuse settings that name the state of another project."""
    if why := stranger(SETTINGS):
        raise Refused("other state", why, "tell the lead to correct the settings")


def own_folder(folder):
    """Refuse a folder of another repository: it would be pushed there and reported here."""
    if not is_own(CHECKOUT, folder):
        raise Refused(
            "other repository",
            f"{folder} is no folder of the repository in {CHECKOUT}",
            "run this command in your own folder, with --settings of its own project",
        )
    if others := strangers(folder, REPO):
        raise Refused(
            "other repository",
            f"origin of {folder} leads to {', '.join(others)}, not to {REPO} on GitHub",
            "correct it with `git remote set-url`, for a fetch and for a push",
        )


def branch_of(folder):
    """Return the branch of a clean folder; refuse the bases and uncommitted files."""
    branch = run(folder, "git", "symbolic-ref", "--short", "HEAD").stdout.strip()
    if branch in ("", RELEASE, WORK):
        raise Refused(
            "branch", f"this folder is on {branch or 'no branch'}", "switch to your own branch"
        )
    if changed := git(folder, "status", "--porcelain"):
        raise Refused(
            "uncommitted files", f"uncommitted files:\n{changed}", "commit or remove them"
        )
    return branch


def shells(table, me):
    """Return the commands that run beside this one, and those that run it, from a table of ps."""
    rows = [re.match(r"\s*(\d+)\s+(\d+)\s+(.*)", line) for line in table.splitlines()]
    rows = {row[1]: (row[2], row[3]) for row in rows if row}
    above, now = set(), str(me)
    while now in rows and now not in above:
        above.add(now)
        now = rows[now][0]
    calls = {
        pid: (parent, words)
        for pid, (parent, words) in rows.items()
        if "/shell-snapshots/snapshot-" in words
    }
    beside = [
        found[1] if (found := re.search(r"\beval '([^']{1,60})", words)) else words[-60:]
        for pid, (parent, words) in calls.items()
        if parent in above and pid not in above
    ]
    own = [
        match[1].replace("'\"'\"'", "'").partition(r"\012")[0]
        for pid, (_, words) in calls.items()
        if pid in above and (match := re.search(r"""\beval '((?:'"'"'|[^'])*)'""", words))
    ]
    return beside, own


def still_running(tasks, table, me):
    """Return what still runs beside this command.

    T3 also names the task that runs it, by the first line of its text.
    """
    beside, own = shells(table, me)
    left = list(tasks)
    if mine := next((task for task in tasks if task in own), None):
        left.remove(mine)
    return [task or "a task without a name" for task in left] + beside


def ask_t3(ask, *words):
    """Return the answer of T3, or refuse with what it said."""
    try:
        return ask(*words)
    except (subprocess.SubprocessError, ValueError) as error:
        heard = (getattr(error, "stderr", "") or str(error)).strip()[-500:]
        raise Refused(
            "t3",
            f"T3 does not say who works here:\n{heard}",
            "run this command again in a minute, and when it stays so write it into your report "
            "and end",
        ) from error


def nobody_works(folder):
    """Refuse a folder where another thread works, or whose thread still runs a background task."""
    tools = runpy.run_path(str(HERE / "busy-folder.py"))
    t3 = functools.partial(tools["t3"], CHECKOUT)
    rows, own = ask_t3(t3, "list"), os.environ.get("T3CODE_THREAD_ID")
    others = [row for row in rows if row["threadId"] != own]
    if title := tools["busy"](folder, others, lambda name: ask_t3(t3, "show", name)):
        raise Refused(
            "busy folder", f"the thread '{title}' still works in this folder", "wait until it ended"
        )
    mine = [row for row in rows if row["threadId"] == own]
    place = ask_t3(t3, "show", own)["thread"].get("worktreePath") if mine else None
    if not place or Path(place).resolve() != Path(folder).resolve():
        return
    tasks = [
        str(task.get("description") or task.get("taskId"))
        for task in mine[0].get("pendingBackgroundTasks") or []
    ]
    tasks = still_running(
        tasks, run(folder, "ps", "-axwwo", "pid=,ppid=,args=").stdout, os.getpid()
    )
    if tasks:
        raise Refused(
            "background task",
            f"a background task of this thread still runs: {'; '.join(tasks)}",
            "stop it and run this command again, alone, in the foreground, with the timeout "
            "3300000",
        )


@functools.cache
def named_words():
    """Return the pattern of the words in the file of this Mac, or refuse.

    The file may not lie in a checkout of the repository: a push would carry it.
    """
    if not WORDS:
        return private_words.pattern([])
    place = Path(WORDS).resolve()
    if is_own(CHECKOUT, place.parent):
        raise Refused(
            "private words",
            f"{WORDS} lies in the repository, and it holds private words",
            "keep that file in the state folder of the project and name it there",
        )
    try:
        return private_words.pattern(private_words.words(place))
    except (OSError, ValueError) as error:
        raise Refused(
            "private words",
            f"cannot read the private words in {WORDS}: {error}",
            "tell the lead: without that file nothing is handed over",
        ) from error


def private(text):
    """Return whether a text holds something that may not leave this Mac."""
    return PRIVATE.search(text) or named_words().search(text)


def pull_text(path):
    """Return the title and the body of a pull request; refuse another form and private words."""
    lines = Path(path).read_text().rstrip().split("\n")
    if len(lines) < 3 or not lines[0].strip() or lines[1].strip():
        raise Refused(
            "text form",
            f"line 1 of {path} is the title, line 2 stays empty, then comes the text",
            "correct the file",
        )
    if found := [f"line {place}: {line}" for place, line in enumerate(lines, 1) if private(line)]:
        raise Refused(
            "private words", f"private words in {path}:\n" + "\n".join(found), "take them out"
        )
    return lines[0].strip(), "\n".join(lines[2:]) + "\n"


def nothing_private(folder, base, head=None):
    """Refuse private words in new commits: message, addresses, and the lines that they add.

    The address of a commit is judged by the pattern alone: git writes the one of the user.
    """
    if head is None:
        head = git(folder, "rev-parse", "HEAD")
    log = git(
        folder, "log", "--format=%x00%h %ae %ce%x01%B", head, "--not", "--remotes=origin"
    ).split("\0")
    entries = [entry.partition("\1") for entry in log]
    if found := [
        who.split()[0] for who, _, text in entries if PRIVATE.search(who) or private(text)
    ]:
        raise Refused(
            "private words",
            f"private words in the message or the address of {', '.join(found)}",
            "write these commits again, with the address of `git config user.email`: they are not "
            "on GitHub yet",
        )
    name, found = "", []
    for line in git(
        folder, "diff", "--no-color", "--no-ext-diff", f"origin/{base}...{head}"
    ).splitlines():
        if line.startswith("+++ "):
            name = line[6:]
        elif line.startswith("+") and private(line[1:]):
            found.append(f"{name}: {line[1:].strip()[:120]}")
    if found:
        raise Refused(
            "private words", "the branch adds private words:\n" + "\n".join(found[:10]), REPAIR
        )


def not_behind(folder, branch, head):
    """Refuse when the branch on GitHub has a commit that is not here."""
    there = run(
        folder, "git", "rev-parse", "--verify", "-q", f"refs/remotes/origin/{branch}"
    ).stdout.strip()
    if there and run(folder, "git", "merge-base", "--is-ancestor", there, head).returncode:
        raise Refused(
            "other commits", f"{branch} on GitHub has commits that are not here", NO_FORCE
        )
    return there


def join(folder, base, before):
    """Join the base and return the commit to check, including any new digest."""
    step = "join by hand as it says, commit, and run this command again"
    told = said("join", step, folder, *JOIN, f"origin/{base}")
    print(told)
    if any(line.startswith("STALE RECORD") for line in told.splitlines()):
        compare_statements(folder)
    head = git(folder, "rev-parse", "HEAD")
    if head != before:
        nothing_private(folder, base, head)
    return head


def compare_statements(folder):
    """Compare the statements again and put the new digest of their files into the join.

    Refuse any other change.
    """
    step = "read what changed in the statements, commit, and run this command again"
    if not STATEMENTS:
        why = "the join names a stale record, and the settings have no table handover.statements"
        raise Refused("statements", why, step)
    said("statements", step, folder, *STATEMENTS["command"])
    changed = git(folder, "diff", "--name-only").splitlines()
    if changed != [STATEMENTS["file"]]:
        names = ", ".join(changed) or "nothing"
        why = f"the comparison changed {names}, not only {STATEMENTS['file']}"
        raise Refused("statements", why, step)
    git(folder, "commit", "-q", "--amend", "--no-edit", "--", STATEMENTS["file"])


def check(folder, base, log, head):
    """Run the required checks under the lock into a file. Return the green line of this head."""
    with open(log, "w") as out:  # direct write: the output of a child, judged by its last line
        code = subprocess.run(
            ["lockf", "-k", str(LOCK), *CHECK, f"origin/{base}"],
            cwd=folder,
            stdout=out,
            stderr=subprocess.STDOUT,
            check=False,
        ).returncode
    lines = Path(log).read_text(errors="replace").splitlines()
    if code == 0 and lines and re.match(rf"REQUIRED CHECKS GREEN {head}\b", lines[-1]):
        return lines[-1]
    red = [line for line in lines if re.match(r"FAIL|NOT RUN|REQUIRED", line)] or lines
    red.sort(key=lambda line: not line.startswith("NOT RUN"))
    raise Refused(
        "required checks",
        "\n".join(["the required checks are not green:", *red[-15:]]),
        f"read {log}, {REPAIR}",
    )


def unchanged(folder, head):
    """Refuse a different commit even when the checks passed."""
    if git(folder, "rev-parse", "HEAD") != head:
        raise Refused(
            "changed head",
            f"HEAD moved from {head} during checks. Nothing was pushed or reported",
            "review the new commit and run this command again",
        )


def push(folder, branch, head):
    """Push only the checked commit, even if the branch moves as Git starts."""
    own_folder(folder)
    said("push", NO_FORCE, folder, "git", "push", "-q", "origin", f"{head}:refs/heads/{branch}")


def gh(folder, *arguments, text=None):
    """Return the output of gh, or refuse."""
    return said(
        "pull request",
        "correct it and run this command again",
        folder,
        "gh",
        "pr",
        *arguments,
        "-R",
        REPO,
        text=text,
    )


def open_pull(folder, branch, base, has_text):
    """Return the number of the open pull request of a branch, or an empty string."""
    rows = json.loads(
        gh(folder, "list", "--head", branch, "--state", "open", "--json", "number,baseRefName")
    )
    if rows and rows[0]["baseRefName"] != base:
        raise Refused(
            "base",
            f"#{rows[0]['number']} goes into {rows[0]['baseRefName']}, not {base}",
            "name the right --base",
        )
    if not rows and not has_text:
        raise Refused(
            "pull request",
            f"{branch} has no open pull request",
            "write its text into a file and add --pr FILE",
        )
    return str(rows[0]["number"]) if rows else ""


def write_pull(folder, branch, base, number, text):
    """Open or update the pull request and return its number."""
    if number and text:
        gh(folder, "edit", number, "--title", text[0], "--body-file", "-", text=text[1])
    elif not number:
        url = gh(
            folder,
            "create",
            "--base",
            base,
            "--head",
            branch,
            "--title",
            text[0],
            "--body-file",
            "-",
            text=text[1],
        )
        found = re.search(r"/pull/([1-9][0-9]*)$", url)
        if not found:
            raise Refused(
                "pull request",
                f"gh named no pull request: {url[-300:] or 'it said nothing'}",
                "the branch is pushed: run this command again",
            )
        number = found[1]
    return number


def this_pull(folder, branch, base, number, head):
    """Refuse unless GitHub shows this pull request with the base, the branch and the pushed commit.

    GitHub may need some seconds to show a push.
    """
    wanted = {"baseRefName": base, "headRefName": branch, "headRefOid": head}
    for pause in (0, 2, 4, 8):
        time.sleep(pause)
        row = json.loads(gh(folder, "view", number, "--json", f"url,{','.join(wanted)}"))
        if row["headRefOid"] == head:
            break
    wrong = [
        f"its {key} is {row[key]}, not {want}" for key, want in wanted.items() if row[key] != want
    ]
    if not row["url"].lower().endswith(f"/{REPO}/pull/{number}".lower()):
        wrong.append(f"its url is {row['url']}, not in {REPO}")
    if wrong:
        raise Refused(
            "pull request",
            f"#{number} is not the pull request of this push: {'; '.join(wrong)}",
            "look at it on GitHub, then run this command again",
        )


def hand_over(call, folder):
    """Do every step for a worker and return the last line."""
    report = call.report
    if not report.is_file() or not report.read_text().strip():
        raise Refused("report", f"the report {report} is missing or empty", "write it first")
    here = branch_of(folder)
    branch, text = call.branch or here, pull_text(call.pr) if call.pr else None
    if branch in (RELEASE, WORK):
        raise Refused(
            "branch", f"nobody pushes to {branch}", "name the branch of your pull request"
        )
    nobody_works(folder)
    git(folder, "fetch", "-q", "origin")
    before = git(folder, "rev-parse", "HEAD")
    not_behind(folder, branch, before)
    if git(folder, "rev-list", "--count", f"origin/{call.base}..{before}") == "0":
        raise Refused(
            "no commits",
            f"this branch has nothing that {call.base} does not have",
            "commit your work first",
        )
    nothing_private(folder, call.base, before)
    pull = "" if call.local else open_pull(folder, branch, call.base, bool(text))
    head = join(folder, call.base, before)
    try:
        green = check(folder, call.base, report.parent / f"{call.number}-checks.txt", head)
        rest = green.partition(head)[2]
        checks = f"required checks green{rest}"
    except Refused as error:
        if not call.local or error.rule != "required checks":
            raise
        checks = "REQUIRED CHECKS RED: " + "; ".join(str(error).splitlines()[1:])
    unchanged(folder, head)
    place = f"head {head} on {here}, not pushed"
    if not call.local:
        push(folder, branch, head)
        pull = write_pull(folder, branch, call.base, pull, text)
        this_pull(folder, branch, call.base, pull, head)
        place = f"PR #{pull} into {call.base}, head {head}"
    line = f"- NEEDS LEAD {call.number}: {place}, {checks}. Report: {report.name}"
    safe_write.append(GOAL, line)
    where = "not pushed" if call.local else f"#{pull}"
    red = ", checks red" if "RED" in checks else ""
    return f"HANDED OVER {call.number}, head {head}, {where}{red}"


def join_push(folder):
    """Join the base for work into a branch that is on GitHub, check it and push it."""
    branch = branch_of(folder)
    nobody_works(folder)
    git(folder, "fetch", "-q", "origin")
    before = git(folder, "rev-parse", "HEAD")
    if not_behind(folder, branch, before) != before:
        raise Refused(
            "other commits",
            f"{branch} here is not the commit on GitHub",
            "push it or fetch it first",
        )
    head = join(folder, WORK, before)
    green = check(folder, WORK, FOLDER / f"join-{branch.replace('/', '-')}-checks.txt", head)
    unchanged(folder, head)
    push(folder, branch, head)
    print(green)
    return f"pushed {head} to {branch}"


def read_call(arguments):
    """Return the call, or refuse it."""
    parser = Parser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("number", nargs="?")
    for name in ("--report", "--pr", "--branch", "--join"):
        parser.add_argument(name)
    parser.add_argument("--base", default=WORK)
    parser.add_argument("--local", action="store_true")
    call = parser.parse_args(arguments)
    call.report, call.pr = (
        Path(name).resolve() if name else None for name in (call.report, call.pr)
    )
    if not call.join and not (call.report and (call.number or "").isdigit()):
        parser.error("name your number and --report FILE")
    return call


def paths():
    """Print each path that a hand-over reads or writes, beside those that the call names."""
    log = SETTINGS["paths"].get("refusals")
    rest = [
        FOLDER / "NUMBER-checks.txt",
        FOLDER / "join-BRANCH-checks.txt",
        *([log] if log else []),
    ]
    factory_settings.show([CHECKOUT], [GOAL, safe_write.beside(GOAL), LOCK, *rest])
    return 0


def main():
    if factory_settings.wants_paths():
        return paths()
    folder = os.getcwd()
    try:
        call = read_call(sys.argv[1:])
        own_state()
        folder = git(call.join or folder, "rev-parse", "--show-toplevel")
        own_folder(folder)
        os.chdir(folder)
        print(join_push(folder) if call.join else hand_over(call, folder))
        return 0
    except Refused as error:
        rule, why, step = error.rule, error, error.step
    except (OSError, ValueError, KeyError, subprocess.SubprocessError) as error:
        rule, why, step = (
            "broken",
            f"{type(error).__name__}: {error}",
            "write this into your report and end",
        )
    record(rule, folder)
    first, *details = str(why).splitlines() or [rule]
    print(
        "".join(f"  {line}\n" for line in details) + f"REFUSED: {first.rstrip('.:')}. Next: {step}."
    )
    return 1


if __name__ == "__main__":
    sys.exit(main())
