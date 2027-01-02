"""What the programs of the loop have in common: one of each, and an end on request between rounds.

usage: rounds.py [--settings FILE] [stop | read]
  (none)  name each live program of the loop and whether it runs the code on disk, and the texts
          that changed since the orchestrator read them. Change nothing
  stop    ask each to end after its round, wait up to nine minutes, and name those that are still
          busy. The request stands, so a second call goes on waiting. Nothing is started and
          nothing is killed.
  read    the orchestrator says that it has read its rules and brought its prompts up to date

A program whose code changed on disk starts itself anew between two rounds: the same process with
the same command (own_code.py). It waits until the code is at rest and a trial has loaded it. What
it cannot do it tells the lead once, and works on with the old code.

rounds/PID.txt in `lead.folder` of the settings belongs to one run. The program writes `run` with its
number and start time, because a number is used again, `listens`, and `code` with the signature of
what it runs. `stop` adds the request, and the program reads it between two rounds only, adds
`ended` and ends. `anew` and `cannot` tell of its own restarts, and a request outlives them. The
file of a run that is over goes at the next start or stop. Without a request a program ends between
two rounds when the process that started it is gone.

Nothing is read or stopped in the state folder of another project (state_owner.py).

A process that names a settings file belongs to that project, whatever a file says of its number.
"""

import calendar
import contextlib
import fcntl
import hashlib
import json
import os
import re
import shlex
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent)]
import own_code
import state_owner

import factory_settings
import safe_write

SETTINGS = factory_settings.chosen()
PROJECT = factory_settings.read(SETTINGS, factory_settings.ROUNDS)
LEAD = PROJECT["lead"]
FOLDER = Path(LEAD["folder"]) / "rounds"
JOURNAL = FOLDER / f"{os.getpid()}.txt"
NAMES = {"dispatch.py", "hosted.py", "merge-when-green.py", "stream.py", "watch-dot.py"}
SHORT_CALLS = {"approve", "ask", "dry", "status", "--after", "--paths"}
WAIT = 540
# In seconds: so often a program compares its code with the disk. So often it starts itself anew
# for code that then is not the one it runs.
LOOK, TRIES = 60, 2
# In seconds: so far apart two answers of ps can be for the start of one run. Linux counts it from a
# boot time that moves when the clock is set. No number is used again so soon after a start.
MOVES = 60
HELD, STAY, CODE = [], [], []
# A program that starts itself anew names here the open lock of the checkout for the new code.
PASSED = "FACTORY_CHECKOUT_LOCK"
# The process that started this program: with Claude Code the session itself. After a start anew it
# is the one from before, so a session that ended meanwhile is noticed too.
SESSION = "FACTORY_SESSION"
PARENT = int(os.environ.pop(SESSION, os.getppid()))
LOGS = []
READ = Path(LEAD["folder"]) / "read.json"


def own_state():
    """End here when the settings name the state of another project."""
    if why := state_owner.stranger(PROJECT):
        sys.exit(f"REFUSED: {why}. Correct {SETTINGS}. Nothing was read, started or stopped")


def stay():
    """Hold the lock of the checkout, shared, until this program ends: no update moves it then.

    checkout.py takes it alone. A text in it tells of a move that broke off. After a start anew the
    new code takes over the lock that is open already, so it is never free in between.
    """
    git = own_code.git_folder(HERE.parent)
    if not git.is_dir():
        return
    path = git / "factory-lock"
    file = taken_over(path) or path.open("a+")  # direct write: a lock, this only reads it
    try:
        fcntl.flock(file, fcntl.LOCK_SH | fcntl.LOCK_NB)
    except BlockingIOError:
        sys.exit("The factory is being updated now. This program ends, start it again after that")
    file.seek(0)
    if file.read():
        sys.exit("An update of the factory broke off. start.py says how to end it. Nothing began")
    STAY.append(file)


def taken_over(path):
    """Return the lock that this process held before it started itself anew, or None."""
    number = os.environ.pop(PASSED, "")
    if not number.isdigit():
        return None
    try:
        if not os.path.samestat(os.fstat(int(number)), path.stat()):
            return None
    except OSError:
        return None
    os.set_inheritable(int(number), False)
    return os.fdopen(int(number), "a+")  # direct write: a lock, this only reads it


@contextlib.contextmanager
def gate(*, exclusive=False):
    """Finish excludes registration from its first count through the saved prompt."""
    path = Path(LEAD["folder"]) / "start.lock"
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a+") as file:  # direct write: gate shared by Finish and program starts
        try:
            mode = fcntl.LOCK_EX if exclusive else fcntl.LOCK_SH
            fcntl.flock(file, mode | fcntl.LOCK_NB)
        except BlockingIOError as error:
            raise factory_settings.Refused(
                "REFUSED: Finish or a start is in progress. Nothing changed. "
                "Let it end before retrying. After Finish run check-project.py first"
            ) from error
        file.seek(0)
        yield file


def begin(lock, log=None):
    """Take the lock of this program until it ends, then say that it reads requests.

    `log` writes a line into the log of the program. Without it the line stands in its journal.

    A second one is refused, and so is one with the state of another project or during an update.
    The look of another program at the lock ends within a moment.
    """
    own_state()
    stay()
    with gate() as starts:
        if starts.read():
            sys.exit(
                "REFUSED: Finish closed this project. Nothing started. "
                "Follow the continuation prompt and run check-project.py first"
            )
        register(lock)
    LOGS.append(log or (lambda text: safe_write.append(JOURNAL, text)))
    # A stop that came while this process started itself anew, or a session that ended.
    between()
    with_session()


def register(lock):
    """Keep the start gate until the program has a lock and a visible stop journal."""
    file = lock.open("a+")  # direct write: this lock holds the owner PID
    for _ in range(20):
        with contextlib.suppress(BlockingIOError):
            fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
            break
        time.sleep(0.1)
    else:
        file.seek(0)
        sys.exit(
            f"{Path(sys.argv[0]).name} runs already as process {file.read() or 'unknown'}. "
            "This one ends, nothing is lost"
        )
    HELD.append(file)
    file.truncate(0)
    file.write(str(os.getpid()))
    file.flush()
    FOLDER.mkdir(parents=True, exist_ok=True)
    pid = str(os.getpid())
    start = processes("-p", pid)[pid][0]
    with safe_write.change(JOURNAL) as draft:
        rows = draft.text.splitlines()
        # The same run stands there already when this process started itself anew.
        kept = [row for row in rows if row == "stop" or row.startswith("anew ")]
        code = Code(start, kept if same_run(rows, pid, start) else [])
        draft.text = "\n".join([identity(pid, start), "listens", *code.rows, ""])
    CODE.append(code)
    clean()


class Code:
    """The code of this run, and its way to the code on disk."""

    def __init__(self, start, kept):
        """Take the signature of what this process loaded, from `kept` rows of its journal too.

        It is empty when a file changed since the process began: then nobody knows which text it
        loaded, and a start anew settles that. After one, the trial has named the text.
        """
        self.script = os.path.abspath(sys.argv[0])
        self.root = str(HERE.parent)
        disk = own_code.signature(self.script, self.root)
        anew = [row.partition(" ")[2] for row in kept if row.startswith("anew ")]
        if anew:
            sure = anew[-1] == disk
        else:
            # In whole seconds, and on Linux up to two too early. Then a file that was written just
            # before counts as changed, and the program starts itself anew once more than it must.
            sure = not own_code.changed_since(moment(start), self.script, self.root)
        self.runs, self.tries = disk if sure else "", 0 if sure else len(anew)
        self.seen, self.noted, self.next = None, set(), time.monotonic() + LOOK
        rows = kept if self.tries else [row for row in kept if row == "stop"]
        self.rows = [f"code {json.dumps([self.runs, self.script, self.root])}", *rows]

    def look(self):
        """Compare the code with the disk, and start anew when all is ready for it."""
        if time.monotonic() < self.next:
            return
        try:
            self.compare()
        finally:
            # A trial can take as long as the time between two looks.
            self.next = time.monotonic() + LOOK

    def compare(self):
        """Do one look."""
        disk = own_code.signature(self.script, self.root)
        before, self.seen = self.seen, disk
        if disk == self.runs or disk != before:
            return
        file, stale = own_code.moving(self.root)
        if file:
            if stale:
                self.cannot(disk, f"{file} says that Git still works there, and it is old")
            return
        if self.tries >= TRIES:
            why = f"it started itself anew {self.tries} times and never ran the code on disk"
        else:
            why = own_code.trial(self.script, self.root, sys.argv[1:])
        if why:
            self.cannot(disk, why)
        else:
            self.start_anew(disk)

    def start_anew(self, disk):
        """Become the same command again. A request to stop and a finish go before it.

        The lock of the checkout stays held, so no update comes in between. The lock of the program
        is free until the new code takes it, as at any start: one that took it ends this one. A
        merge by hand or by land.py asks for no lock. So the last look for one is the last step.
        """
        with contextlib.suppress(factory_settings.Refused), gate() as starts:
            if starts.read() or own_code.moving(self.root)[0]:
                return
            between()
            safe_write.append(JOURNAL, f"anew {disk}")
            sys.stdout.flush()
            sys.stderr.flush()
            try:
                if own_code.signature(self.script, self.root) == disk:
                    self.replace()
            except OSError as error:
                self.cannot(disk, str(error))
            with safe_write.change(JOURNAL) as draft:
                draft.text = draft.text.replace(f"anew {disk}\n", "")

    def replace(self):
        """Hand the open lock of the checkout to the new code. This returns only when a move runs."""
        environ = os.environ | {SESSION: str(PARENT)}
        for file in STAY:
            environ[PASSED] = str(file.fileno())
            os.set_inheritable(file.fileno(), True)
        try:
            if not own_code.moving(self.root)[0]:
                os.execve(sys.executable, [sys.executable, *sys.orig_argv[1:]], environ)
        finally:
            for file in STAY:
                os.set_inheritable(file.fileno(), False)

    def cannot(self, disk, why):
        """Note why the code on disk does not run, and tell the lead once for each such code."""
        if disk in self.noted:
            return
        self.noted.add(disk)
        text = (
            f"- NEEDS LEAD code: {Path(self.script).name}, process {os.getpid()}, goes on with its "
            f"old code. The code on disk cannot take over: {why}"
        )
        goal = PROJECT.get("paths", {}).get("goal")
        if goal:
            safe_write.append(goal, text)
        else:
            print(text, flush=True)
        safe_write.append(JOURNAL, f"cannot {disk} {why}")


def between():
    """End here when somebody asked for it. Call it only where nothing is half done."""
    if JOURNAL.exists() and "stop" in JOURNAL.read_text().splitlines():
        safe_write.append(JOURNAL, "ended")
        sys.exit(0)


def with_session():
    """End here when the session that started this program is gone. Call it only between two rounds.

    Who starts with process 1 as its parent never had a session, and goes on.
    """
    if os.getppid() != PARENT:
        for log in LOGS:
            log("the session that started it is gone, so this program ends")
        safe_write.append(JOURNAL, "ended")
        sys.exit(0)


def rest(seconds):
    """Sleep between two rounds and answer a request within a second. Look at the own code too.

    What a look takes counts as sleep: a trial can last as long as the whole pause.
    """
    while seconds > 0:
        between()
        with_session()
        began = time.monotonic()
        for code in CODE:
            code.look()
        seconds -= time.monotonic() - began
        if seconds > 0:
            time.sleep(min(1, seconds))
        seconds -= 1
    between()
    with_session()


def processes(*which):
    """Return the start time and the command of processes by their number."""
    asked = ["ps", *which, "-wwo", "pid=,lstart=,command="]
    # The same start gives the same text in every caller only with one language and one time zone.
    form = os.environ | {"LC_ALL": "C", "TZ": "UTC"}
    done = subprocess.run(asked, capture_output=True, text=True, check=True, env=form)
    rows = (row.split(None, 6) for row in done.stdout.splitlines())
    return {row[0]: (" ".join(row[1:6]), "".join(row[6:])) for row in rows}


def identity(pid, start):
    return f"run {pid} {start}"


def moment(start):
    """Return the start time that `processes` gives as seconds."""
    return calendar.timegm(time.strptime(start, "%a %b %d %H:%M:%S %Y"))


def same_run(rows, pid, start):
    """Return whether the rows of a file name the process that has this number now."""
    runs = [row for row in rows if row.startswith("run ")]
    head = identity(pid, "")
    if len(runs) != 1 or not runs[0].startswith(head):
        return False
    return abs(moment(runs[0].removeprefix(head)) - moment(start)) <= MOVES


def settings_of(command):
    """Separate the settings from the command that ps printed without argument boundaries.

    Only run and --once can follow the file in a long call. If both readings name files,
    leave the decision to the journal of this run.
    """
    found = re.search(r"\s--settings[ =](.+)", command)
    if not found:
        return command, None
    name = found[1]
    paths = {Path(name), Path(name.removesuffix(" run")), Path(name.removesuffix(" --once"))}
    # A short call can include a step longer than a file name. It is no candidate path.
    files = [path for path in paths if path.is_absolute() and os.path.isfile(path)]
    if not files:
        return command, None
    return command[: found.start()], files[0] if len(files) == 1 else None


def rows_of(path):
    """Return the rows of the file of a run, or None when another program took it away."""
    try:
        return path.read_text().splitlines()
    except FileNotFoundError:
        return None


def this_project(file):
    """Return whether the settings file that a process names is this one, or None when it is gone."""
    own = SETTINGS.stat()
    try:
        return os.path.samestat(file.stat(), own)
    except FileNotFoundError:
        return None


def belongs(rows, pid, start):
    """Return whether the rows of a file are of the process that has its number now."""
    # A program that started before the files held a run is asked to end like any other.
    if not any(row.startswith("run ") for row in rows):
        return "ended" not in rows
    return same_run(rows, pid, start)


def program(command):
    """Return the script of a command when it is a program of the loop that runs on."""
    first, *words = command.split() or [""]
    script = next((word for word in words if not word.startswith("-")), "")
    if "python" not in first.lower() or Path(script).name not in NAMES:
        return ""
    # A script such as "stream.py copy" also starts with the name of a program.
    args = words[words.index(script) + 1 :]
    if args and args[0] in ("run", "--once"):
        args = args[1:]
    return script if not args or args[0].partition("=")[0] == "--settings" else ""


def places():
    """Return the other folders that the settings start programs from.

    This one is not among them: the programs of all projects run from here, and each has its file.
    """
    scripts = [program(" ".join(child["command"])) for child in LEAD.get("children", [])]
    return {Path(script).parent for script in scripts if script} - {HERE}


def look():
    """Return the number and name of each live program, the files of runs that are over, and the
    file of each live run.
    """
    own = {}
    files = {path.stem: path for path in FOLDER.glob("*.txt")}
    # Before the look at the processes: a program that begins after it may just write its file.
    half = list(FOLDER.glob("*.txt.new"))
    known, found, now = places(), {}, processes("-ax")
    for pid, (start, command) in now.items():
        script = program(command)
        rows = rows_of(files[pid]) if pid in files else []
        if rows is None:
            # Gone is not over: a new program with this number can write it again before a clean.
            del files[pid]
        if not script:
            # A process that starts itself anew shows no command for a moment, only its name, but
            # the same run. One that ended and waits to be collected is "<defunct>".
            mine = rows and same_run(rows, pid, start)
            bare = len(command.split()) < 2 and "<defunct>" not in command
            if mine and bare:
                script = (code_row(rows) or ["", ""])[1]
                found[pid] = Path(script).name or "starts-itself-anew"
                own[pid] = files.pop(pid)
            continue
        call, file = settings_of(command)
        ours = this_project(file) if file else None
        if SHORT_CALLS.intersection(call.split()) or ours is False:
            continue
        # A gone settings file says nothing: then the file of the run decides, as for two readings.
        journal = pid in files and belongs(rows, pid, start)
        if journal:
            own[pid] = files.pop(pid)
        if journal or ours or call == command and Path(script).parent in known:
            found[pid] = Path(script).name
    # A program that was killed in its first moment left only the text for its file.
    half = [path for path in half if path.name.partition(".")[0] not in now]
    return found, [*files.values(), *half], own


def live():
    """Return the number and name of each live program. It changes nothing."""
    return look()[0]


def clean():
    """Take away the files of runs that are over, and return what is live as `live` does.

    The file of this run stays.
    """
    found, over, _ = look()
    for path in over:
        if path != JOURNAL:
            path.unlink(missing_ok=True)
    return found


def stop():
    """Ask each live program to end, and wait. Return those that are still there."""
    end, asked = time.time() + WAIT, {}
    while True:
        left = clean()
        for pid in asked.keys() - left.keys():
            print(f"ended: {asked.pop(pid)}, process {pid}", flush=True)
        if not left or time.time() > end:
            return {
                pid: name + ("" if pid in asked else " (reads no request)")
                for pid, name in left.items()
            }
        for pid in left.keys() - asked.keys():
            file = FOLDER / f"{pid}.txt"
            if not file.exists():
                continue
            # In one step: a file that another program takes away meanwhile stays away.
            with safe_write.change(file) as draft:
                if "listens" in draft.text:
                    draft.text += ("" if draft.text.endswith("\n") else "\n") + "stop\n"
                    asked[pid] = left[pid]
        time.sleep(1)


def code_row(rows):
    """Return the signature, the script and the checkout that a run noted, or None."""
    row = next((row for row in rows if row.startswith("code ")), None)
    return row and json.loads(row.removeprefix("code "))


def standing(journal):
    """Say whether a live program runs the code on disk, from the file of its run or None."""
    rows = []
    # It can end, and somebody takes its file away, while this looks.
    with contextlib.suppress(FileNotFoundError):
        rows = journal.read_text().splitlines() if journal else []
    if not (code := code_row(rows)):
        return "unknown"
    runs, script, root = code
    disk = own_code.signature(script, root)
    if runs == disk:
        return "current"
    note = f"cannot {disk} "
    why = [row.removeprefix(note) for row in rows if row.startswith(note)]
    return f"old and cannot: {why[-1]}" if why else "old, restarts by itself"


def texts():
    """Return the digest of each text that the orchestrator follows from its memory, by path."""
    if "rules" not in LEAD:
        return {}
    kit = HERE.parent / "orchestrator"
    names = ("rules.md", "templates/hourly.md", "templates/daily.md")
    files = [Path(LEAD["rules"]), *(kit / name for name in names)]
    return {
        str(path): hashlib.sha256(path.read_bytes()).hexdigest() for path in files if path.is_file()
    }


def unread():
    """Return the line that names the texts that changed since the orchestrator read them."""
    known = {}
    with contextlib.suppress(FileNotFoundError, ValueError):
        known = json.loads(READ.read_text())
    changed = [path for path, digest in texts().items() if known.get(path) != digest]
    call = ["python3", "-B", str(HERE / "rounds.py"), "--settings", str(SETTINGS), "read"]
    return changed and (
        f"READ AGAIN, changed since you said that you read it: {', '.join(changed)}. Bring your "
        f"prompts and their schedule up to a changed template. Then say so: {shlex.join(call)}"
    )


def main():
    """Read the call."""
    words = sys.argv[1:]
    if words not in ([], ["stop"], ["read"]):
        raise SystemExit(__doc__)
    own_state()
    if words == ["read"]:
        safe_write.replace(READ, json.dumps(texts(), indent=1) + "\n")
        return print("Noted as read: " + ", ".join(texts()))
    if words and (left := stop()):
        names = ", ".join(f"{name}, process {pid}" for pid, name in left.items())
        sys.exit(
            f"STILL BUSY: {names}. Nothing was cut off. "
            "Call stop again to go on waiting, and start nothing"
        )
    left, _, files = look()
    rows = [f"{name}, process {pid}: {standing(files.get(pid))}" for pid, name in left.items()]
    print(f"LIVE: {'; '.join(rows)}" if rows else "No program of the loop lives")
    if line := not words and unread():
        print(line)
    return None


if __name__ == "__main__":
    main()
