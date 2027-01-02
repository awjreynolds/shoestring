"""Wake the lead only when the lead has to decide or act.

usage: stream.py --settings FILE [--once | --after NUMBER STEP | --paths]
  --once   wait without limit, print what is new, and end. Start it again
           in the background after each event
  (none)   the same without an end
  --after  name the next step that waits for a merge or a green hosted run: only then its good end
           wakes the lead
  --paths  print what it would read and write, and do nothing

Each event has at most six lines. What is held back goes into watch-quiet.log with the
reason. What was told stands in watch-place.json, so nothing is lost or told twice between two
starts. A held merge is named in one line below the next event. That no thread runs or a lane is
empty goes out below the next event too, and alone only after 30 minutes without a break. The
hosted runs that are still open stand once below all events of a print, and wake nobody. The
verdict of a hand-over waits while its thread runs again, and a newer hand-over replaces it. A form
that no rule knows is always told.
"""

import copy
import hashlib
import json
import re
import shlex
import sys
import time
from pathlib import Path
from typing import NamedTuple

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent)]
import grants
import red_runs
import rounds
import watch

import inbox
import safe_write

FOLDER = watch.FOLDER
PLACE = FOLDER / "watch-place.json"
QUIET = FOLDER / "watch-quiet.log"
STEPS = FOLDER / "watch-steps.json"
LOCK = FOLDER / "watch.lock"
SAID = FOLDER / "pulse-said"
OLD = FOLDER / "seen.json"
PULSE = HERE.parent / "pulse/pulse.py"
LANES = Path(watch.SETTINGS["state"]) / "pulse.json" if "state" in watch.SETTINGS else None
READS = [*watch.READS, PLACE, STEPS, OLD, PULSE, FOLDER / "NUMBER-report.md"]
if LANES:
    READS.append(LANES)
WRITES = [
    watch.PIN,
    PLACE,
    STEPS,
    QUIET,
    *map(safe_write.beside, (PLACE, STEPS, QUIET)),
    LOCK,
    SAID,
    rounds.FOLDER,
]
POLL = 60
INBOX_POLL = 15
UNREAD = "Unread in HotL: "
HEALTH_SECONDS = 300
PATIENCE = 600
IDLE_SECONDS = 1800
NO_THREAD = "no thread"
WAIT = "wait for the checks"
UNKNOWN = ("checks unknown", "check the head and checks on GitHub")
EMPTY_LANE = "EMPTY"
FAILURES = 10
OLD_RUNS = 15
LINES, WIDTH = 6, 300
CLEAN = re.compile(
    r": MERGED(?:\. Folder, branch on GitHub and thread are cleaned up"
    r"(?:\. Kept here: the branch \S+)?)?$"
)
DONE = re.compile(r"then approve\W*$", re.IGNORECASE)
ALONE = re.compile(r"\d errors in a row: |waits for a new test$")
ASKS = re.compile(
    r"\bDECIDE\b|\bSTOPPED\b|\bURGENT\b|[Bb]locked|question|\?|\b[Mm]ay I\b|\b[Pp]lease\b"
)
READY = re.compile(r"PR #(\d+) into \w+, head ([0-9a-f]{40}), required checks green")
# The command that starts the merge program, with `approve` for `run`.
STARTS = watch.child("merge-when-green.py")
MERGE = shlex.join([word for word in STARTS if word != "run"] + ["approve"])
WAITS = 'ask by the inbox, see "Merges" in rules.md: grants.md allows no merge'
MERGED = f"merged into {watch.WORK_BRANCH}, and no named next step waits for it"
EMPTY = {
    "lines": [],
    "first": {},
    "threads": {},
    "reported": {},
    "pending": [],
    "hosted": None,
    "problems": {},
    "idle": {},
    "inbox": {},
    "merged": [],
    "outbox": [],
    "said": 0,
}


def write(path, table):
    """Replace a JSON file in one step."""
    safe_write.replace(path, json.dumps(table, indent=1))


def hold(what, why):
    """Note in watch-quiet.log what does not wake the lead, and why."""
    stamp = time.strftime("%Y-%m-%d %H:%M:%S")
    safe_write.append(QUIET, f"{stamp} {why} | {' '.join(what.split())[:WIDTH]}")


def event(*lines, step=""):
    """One event of at most six lines. The next step is the last one and is never cut."""
    lines = [" ".join(line.split()) for line in lines if line.strip()]
    lines = [line if len(line) <= WIDTH else line[:WIDTH] + " ..." for line in lines]
    return "\n   ".join([*lines[: LINES - bool(step)], *([f"NEXT: {step}"] if step else [])])


def approval(command):
    """Return a command that approves, or what to do instead while the user allows no merge."""
    if not grants.advises(rounds.LEAD["folder"]):
        return WAITS
    return command + " --reviewer THREAD" if command.startswith(MERGE + " ") else command


def waiting(target, text):
    """The sentence of the log that names a next step after a merge or a run, or an empty string."""
    name = rf"(?<![\w])#?{target}(?!\w)"
    direct = re.compile(
        rf"\b(?:after|when|once|until|behind)\b[^.;]{{0,60}}{name}|\border\b[^.]{{0,80}}{name}",
        re.IGNORECASE,
    )
    follows = re.compile(
        r"(?:after (?:it|its merge|the merge)|when (?:it|merged)|then|next)\b", re.IGNORECASE
    )
    for line in reversed(
        [line for line in text if target in line and "NEEDS LEAD merge" not in line]
    ):
        last = ""
        for sentence in re.split(r"(?<=[.;]) (?=\S)", line):
            if direct.search(sentence) or last == target and follows.match(sentence):
                return "" if DONE.match(sentence) else sentence
            last = ([last, *re.findall(r"#(\d+)", sentence)])[-1]
    return ""


def step_after(target, text):
    """The next step that waits for a merge or a run: named by --after, else by the log."""
    named = json.loads(STEPS.read_text()) if STEPS.exists() else {}
    return ("; ".join(named.get(target, [])) or waiting(target, text))[:WIDTH]


def merge_line(block, text, base_of):
    """Judge a line of the merge program. Return the event, or nothing and why it is held.

    `base_of` gives the base of a merged pull request, or nothing while GitHub does not answer.
    """
    first, *more = block.split("\n")
    pull = re.search(r"PR (\d+) at ([0-9a-f]+)", first)
    step = step_after(pull[1], text) if pull and ": MERGED" in first else ""
    if CLEAN.search(first) and pull and not step:
        base = base_of(pull[1])
        if base == watch.WORK_BRANCH:
            return "", MERGED
        back = f"close its tickets and take {base} back into {watch.WORK_BRANCH}"
        step = back if base == watch.RELEASE_BRANCH else ""
    if ALONE.search(first):
        return "", "the merge program goes on by itself"
    if head := re.search(r"the head is now ([0-9a-f]{40})", first):
        step = f"read {pull[2][:9]}..{head[1][:9]}, then {approval(f'{MERGE} {pull[1]} {head[1]}')}"
    elif pull and "not approved: red" not in first and ": MERGED" not in first:
        then = approval("approve the new head")
        step = f"the approval of #{pull[1]} ended: repair it, then {then}"
    return event(first, *more, step=step), ""


REFUSAL = "this response cannot be shown as this session was not authenticated"


class Refusal(NamedTuple):
    files: str


def uncommitted(folder):
    if folder:
        try:
            changes = watch.said(
                "git",
                "--no-optional-locks",
                "-C",
                folder,
                "status",
                "--porcelain",
                "--untracked-files=all",
                seconds=10,
            )
            return ", ".join(row[3:] for row in changes.splitlines()) or "none"
        except (OSError, ValueError, watch.subprocess.SubprocessError):
            pass
    return "unknown, check git status in the worker folder"


def report_of(task, line, thread):
    """Read the report or the last message. The event shows the first two lines."""
    name = re.search(rf"\b({task}[\w-]*\.md)\b", line or "")
    path = FOLDER / (name[1] if name else f"{task}-report.md")
    made = (
        watch.datetime.datetime.fromisoformat(thread["createdAt"].replace("Z", "+00:00"))
        if thread
        else None
    )
    shown = None
    if thread and thread["status"] in ("failed", "interrupted"):
        try:
            shown = watch.show(thread)
        except (OSError, ValueError, watch.subprocess.SubprocessError):
            pass
        if REFUSAL in json.dumps([thread, shown, line]).lower():
            folder = (shown or {}).get("thread", {}).get("worktreePath") or thread.get(
                "worktreePath"
            )
            return Refusal(uncommitted(folder))
    if path.is_file() and (name or made and path.stat().st_mtime >= made.timestamp()):
        return [text for text in path.read_text(errors="replace").splitlines() if text.strip()]
    if not thread:
        return []
    try:
        said = [
            row["text"]
            for row in (shown or watch.show(thread))["messages"]
            if row["role"] == "assistant"
        ]
    except (OSError, ValueError, KeyError, watch.subprocess.SubprocessError) as error:
        return [f"no report, and T3 does not give its last message: {error!r}"]
    return [f"last message: {text}" for text in "".join(said[-1:]).splitlines() if text.strip()]


PULL = re.compile(r"https://github\.com/([\w.-]+/[\w.-]+)/pull/(\d+)|\bPR #(\d+)", re.IGNORECASE)
# A hand-over in the words of a worker. What follows `ready` without a stop is a note of progress.
SAYS_READY = re.compile(
    r": (?:https://github\.com/\S+/pull/\d+|PR #\d+)(?: into \S+)?(?: is)? ready(?=[.,;]|$)",
    re.IGNORECASE | re.MULTILINE,
)
HEAD = re.compile(r"\b(?:head|commit|pushed)\b[ :=\x60]*([0-9a-f]{7,40})\b", re.IGNORECASE)


def destination(text):
    pull = PULL.search(text)
    if pull:
        head = HEAD.search(text) or re.search(r"\b([0-9a-f]{40})\b", text)
        number = pull[2] or pull[3]
        repo = next((m[1] for m in PULL.finditer(text) if m[2] == number), watch.GITHUB)
        return repo, number, head[1].lower() if head else ""


def log_api(repo, path):
    try:
        return watch.said("gh", "api", f"repos/{repo}/{path}", seconds=10)
    except (OSError, watch.subprocess.SubprocessError) as error:
        raise RuntimeError("GitHub did not return the log") from error


def hosted_reasons(run, attempt):
    try:
        path = f"actions/runs/{run}/attempts/{attempt}/jobs?per_page=100"
        jobs = json.loads(log_api(watch.GITHUB, path))["jobs"]
        return red_runs.job_reasons(jobs, lambda path: log_api(watch.GITHUB, path))
    except (RuntimeError, ValueError, KeyError, TypeError):
        return ["GitHub did not return the failed jobs"]


class NoAnswer(Exception):
    """GitHub did not say how the checks are."""


def checked(target, since, thread):
    """Return the check line and next step, or None while the checks run."""
    repo, number, head = target
    if not head:
        return UNKNOWN
    try:
        view = json.loads(
            watch.said(
                "gh",
                "pr",
                "view",
                number,
                "-R",
                repo,
                "--json",
                "headRefOid,state,statusCheckRollup",
                seconds=10,
            )
        )
        current = view["headRefOid"]
        if not re.fullmatch("[0-9a-f]{40}", current):
            raise ValueError(f"no commit: {current}")
        if not current.startswith(head):
            return f"head is not the newest: {current}", "read the new head"
        checks, red = red_runs.results(view)
        if not checks or not all(isinstance(name, str) and name for name in checks):
            return UNKNOWN
        if red:
            jobs = []
            for row in red_runs.newest(view["statusCheckRollup"]):
                job = re.search(r"/job/(\d+)", row.get("detailsUrl") or "")
                if job and row.get("conclusion") in red_runs.RED:
                    jobs.append(row | {"id": job[1], "conclusion": row["conclusion"].lower()})
            reasons = red_runs.job_reasons(jobs, lambda path: log_api(repo, path))
            return "Checks red: " + ", ".join(red), f"send back to {thread}", reasons
        running = [name for name, states in checks.items() if set(states) - red_runs.FINISHED]
        if running:
            if view.get("state") in ("CLOSED", "MERGED"):
                ended = f"the pull request is {view['state'].lower()}, checks not ended: "
                return ended + ", ".join(running), "do not wait for the checks"
            if 0 <= time.time() - since < 1800:
                return None
            return "checks still running: " + ", ".join(running), WAIT
        if not any("SUCCESS" in states for states in checks.values()):
            return UNKNOWN
        action = "" if repo.lower() == watch.GITHUB.lower() else f"review {repo}#{number}"
        return f"checks green at {current}", action
    except (
        OSError,
        ValueError,
        KeyError,
        TypeError,
        AttributeError,
        watch.subprocess.SubprocessError,
    ) as error:
        raise NoAnswer from error


def worker(task, lines, thread, report, status="", action="", reasons=()):
    """The one event of a worker, from its new lines and its thread."""
    state = thread["status"] if thread else "no thread"
    title = f"{thread['title']}, {thread['threadId']}" if thread else f"{watch.WORD} {task}"
    word = state if lines or state != "completed" else "completed WITHOUT a new line in the log"
    last = lines[-1] if lines else ""
    step = ""
    if isinstance(report, Refusal):
        return event(
            f"WORKER {word}: {title}",
            "The provider refused the answer.",
            step=f"Give the task unchanged to the other provider. Uncommitted files: {report.files}",
        )
    if ready := READY.search(last):
        step = f"read it, then {approval(f'{MERGE} {ready[1]} {ready[2]}')}"
    elif "REQUIRED CHECKS RED" in last:
        step = f"read {task}-checks.txt and decide who repairs it"
    elif state in ("failed", "interrupted"):
        step = "start it again or give the work to another"
    heads = [
        commit for commit in re.findall(r"\b[0-9a-f]{40}\b", last) if commit not in last[:WIDTH]
    ][:1]
    earlier = f"and {len(lines) - 1} earlier lines of {task} in the log" if len(lines) > 1 else ""
    return event(
        status,
        f"WORKER {word}: {title}",
        *reasons,
        last,
        *(f"commit {commit}" for commit in heads),
        earlier,
        *report[:2],
        step=action or step,
    )


def named(row):
    """A hand-over that waits for its checks, in the words of its worker."""
    return " ".join(row["lines"][-1:] or [f"{watch.WORD} {row['task']}", *row["report"]])


def hands_over(block):
    """Whether a line for the lead is a hand-over, and no note about the work."""
    return bool(watch.job_rows.HAND_OVER.match(block, watch.LINE.match(block).end()))


def ready_without_commit(block):
    """The repository and number that a line calls ready without a commit, or nothing."""
    if SAYS_READY.match(block, watch.LINE.match(block).end()):
        *pull, head = destination(block)
        return None if head else pull
    return None


def keys(blocks):
    """Each line for the lead by a name that stays when others change. Equal ones differ."""
    seen, found = {}, {}
    for place, block in enumerate(blocks):
        if watch.LINE.match(block):
            name = hashlib.sha256(block.encode()).hexdigest()[:16]
            seen[name] = seen.get(name, 0) + 1
            found[f"{name}:{seen[name]}"] = place
    return found


class Watcher:
    """The place in every source, and the events that are ready to be told."""

    def __init__(self):
        """Take up the place of the last start, or that of the old watcher.

        The first picture of the log and of the hosted runs is kept before the first look, so what
        comes after it is new, whenever the watcher ends.
        """
        if not PLACE.exists():
            write(PLACE, take_over())
        self.place = EMPTY | json.loads(PLACE.read_text())
        self.place["outbox"] = [
            row if isinstance(row, str) else row[-1] for row in self.place["outbox"]
        ]
        self.found, self.failures, self.checked = None, 0, None
        self.quiet, self.heard, self.true = [], False, set()
        if self.place["hosted"] is None:
            if "watching_since" not in self.place:
                self.place["watching_since"] = int(time.time())
                self.save()
            self.ask(self.hosted)

    def hold(self, what, why):
        """Hold something back; it is written when its place is saved."""
        self.quiet.append((what, why))

    def save(self):
        """Write what is held back, then the place. Only then the words of the pulse may go."""
        for row in self.quiet:
            hold(*row)
        self.quiet = []
        write(PLACE, self.place)
        if self.heard:
            SAID.unlink()
            self.heard = False

    def tell(self, text):
        """Put an event in the outbox."""
        self.place["outbox"].append(text)

    def problems(self, now, source):
        """Tell each new problem of a source once. It counts as gone after two looks without it."""
        known = self.place["problems"]
        for text in now:
            if text not in known:
                self.tell(event(f"PROBLEM: {text}"))
            known[text] = [source, 0]
        for text, (origin, missed) in list(known.items()):
            if origin == source and text not in now:
                known[text] = [source, missed + 1]
                if missed:
                    del known[text]

    def ask(self, source):
        """Run one source. When it fails, nothing that it began counts. Return the error."""
        place, quiet = copy.deepcopy(self.place), list(self.quiet)
        try:
            source()
        except (
            OSError,
            ValueError,
            KeyError,
            TypeError,
            watch.subprocess.SubprocessError,
        ) as error:
            self.place, self.quiet = place, quiet
            self.hold(f"{source.__name__}: {error!r}", "no answer, asked again")
            return error
        return None

    def look(self):
        """Look once at every source. A source that fails does not stop the others."""
        self.true = set()
        error = self.ask(self.threads)
        self.failures = self.failures + 1 if error else 0
        problems = [f"T3 gave no thread list {FAILURES} times"] if self.failures >= FAILURES else []
        if isinstance(error, watch.job_rows.WrongProject):
            problems = [str(error)]
        self.problems(problems, "threads")
        broken = self.ask(self.log)
        self.problems([f"the log cannot be judged: {broken!r}"] if broken else [], "log")
        self.ask(self.ends)
        self.ask(self.pending)
        self.ask(self.memory)
        self.no_thread()
        now = time.monotonic()
        if self.checked is None or now - self.checked >= HEALTH_SECONDS:
            self.checked = now
            for source in (self.health, self.thread_health, self.tidy, self.hosted):
                self.ask(source)
        self.ask(self.pulse)
        self.tell_idle()

    def idle(self, name, text):
        """Let an idle notice wait. New words about the same lane do not begin its time anew."""
        _, since = self.place["idle"].get(name, [text, time.time()])
        self.place["idle"][name] = [text, since]

    def busy(self, name):
        """Drop an idle notice that is no longer true."""
        if name in self.place["idle"]:
            text, _ = self.place["idle"].pop(name)
            self.hold(text, "idle notice, no longer true before the next event")

    def tell_idle(self):
        """Tell the idle notices that this look found true: below an event, or when one is due."""
        now, waiting = time.time(), self.place["idle"]
        ready = [name for name in waiting if name in self.true]
        due = any(not 0 <= now - waiting[name][1] < IDLE_SECONDS for name in ready)
        if not due and not self.place["outbox"]:
            return
        for name in ready:
            text, _ = waiting.pop(name)
            if name == NO_THREAD:
                self.problems([text], NO_THREAD)
            else:
                self.tell(text)

    def no_thread(self):
        """Note whether a thread runs. Without a thread list nobody knows, so nothing changes."""
        if self.found is None:
            return
        text = watch.idle(self.found)
        if not text:
            self.busy(NO_THREAD)
            self.problems([], NO_THREAD)
        elif text in self.place["problems"]:
            self.problems([text], NO_THREAD)
        else:
            self.idle(NO_THREAD, text)
            self.true.add(NO_THREAD)

    def lanes(self):
        """The answer of each lane by the beginning of its EMPTY line, or nothing when unread."""
        if not LANES:
            return {}
        try:
            rows = json.loads(LANES.read_text())["lanes"]
            return {f"{EMPTY_LANE} {row['name']}: ": row["answer"] for row in rows}
        except (OSError, ValueError, KeyError, TypeError):
            return {}

    def empty_lanes(self, lanes):
        """Judge the waiting notices by the last pulse. An UNKNOWN lane proves nothing."""
        for name in [name for name in self.place["idle"] if name != NO_THREAD]:
            answer = lanes.get(name)
            if answer == EMPTY_LANE:
                self.true.add(name)
            elif lanes and answer != "UNKNOWN":
                self.busy(name)

    def pulse(self):
        """Tell what the pulse check of all lanes finds new.

        It writes into a file before it marks that as told. `said` counts the bytes of this file
        that are in the outbox. It is 0 on the disk before the pulse begins a new file.
        """
        if self.place["said"] > (SAID.stat().st_size if SAID.exists() else 0):
            self.place["said"] = 0
            self.save()
        command = [
            sys.executable,
            "-B",
            str(PULSE),
            "--settings",
            str(watch.factory_settings.chosen()),
            "--changes",
        ]
        with SAID.open("a") as out:  # direct write: the output of a child, `said` counts it
            watch.subprocess.run(
                command, stdout=out, stderr=watch.subprocess.DEVNULL, timeout=30, check=True
            )
        text, lanes = SAID.read_bytes(), self.lanes()
        for line in text[self.place["said"] :].decode(errors="replace").splitlines():
            name = next((name for name in lanes if line.startswith(name)), None)
            if name:
                self.idle(name, line)
            else:
                self.tell(line)
        self.empty_lanes(lanes)
        self.place["said"] = len(text)
        self.heard = True

    def threads(self):
        """Read the threads."""
        self.found = None
        self.found = watch.threads()

    def log(self):
        """Judge each new line for the lead. Those of a worker wait for the end of its thread."""
        blocks = watch.blocks()
        named, old = keys(blocks), set(self.place["lines"])
        first, workers = self.place["first"], {}
        for key, place in named.items():
            if key in old:
                continue
            block, task = blocks[place], watch.LINE.match(blocks[place])[1]
            if task == "merge":
                self.merge(key, block, blocks[:place], old)
            elif not task.isdigit():
                self.tell(event(*block.split("\n")))
                old.add(key)
            else:
                workers.setdefault(task, {})[key] = block
        for task, lines in workers.items():
            thread = self.of(task)
            for key, block in list(lines.items()):
                if ASKS.search(block):
                    self.replace_older(task, [block])
                    self.tell(worker(task, [block], thread, report_of(task, block, thread)))
                    old.add(key)
                    del lines[key]
            if lines:
                if self.wait(lines, thread):
                    continue
                self.finished(task, list(lines.values()), thread)
                old |= lines.keys()
                if thread:
                    self.place["reported"][task] = thread["latestRunId"]
            if thread and thread["status"] not in watch.LIVE:
                self.place["threads"][thread["threadId"]] = [
                    thread["status"],
                    thread["latestRunId"],
                ]
        self.place["lines"] = sorted(old)
        self.place["first"] = {key: when for key, when in first.items() if key not in old}

    def merge(self, key, block, text, old):
        """Tell or hold a line of the merge program. It stays new while its base is unknown."""
        first, unknown = self.place["first"].setdefault(key, time.time()), []

        def base_of(pull):
            try:
                return watch.base(pull)
            except (OSError, ValueError, watch.subprocess.SubprocessError):
                unknown.append(pull)
                return ""

        told, why = merge_line(block, text, base_of)
        if unknown and 0 <= time.time() - first < PATIENCE:
            return
        old.add(key)
        if told:
            self.tell(told)
            return
        self.hold(block, why)
        if why == MERGED:
            self.place["merged"].append(re.search(r"PR (\d+)", block)[1])

    def of(self, task):
        """The thread of a number: one that works, or the newest."""
        own = [t for t in self.found or [] if watch.number(t) == task]
        return max(own, key=lambda t: (t["status"] in watch.LIVE, t["updatedAt"]), default=None)

    def wait(self, lines, thread):
        """Whether lines wait for the end of their thread.

        A question never waits, and nothing longer than PATIENCE.
        """
        first, now = self.place["first"], time.time()
        for key, block in lines.items():
            if key not in first:
                first[key] = now
                self.hold(
                    block,
                    f"new line, told with the end of its thread or in {PATIENCE // 60} minutes",
                )
        works = self.found is None or thread and thread["status"] in watch.LIVE
        return works and all(0 <= now - first[key] < PATIENCE for key in lines)

    def finished(self, task, lines, thread):
        last = lines[-1] if lines else ""
        report = report_of(task, last, thread)
        target = None if isinstance(report, Refusal) else destination("\n".join([last, *report]))
        self.replace_older(task, lines)
        waits = target and any(
            row["task"] == task and tuple(row["target"]) == target for row in self.place["pending"]
        )
        if not target or waits:
            self.tell(worker(task, lines, thread, report))
            return
        details = {key: thread[key] for key in ("threadId", "status", "title")} if thread else None
        self.place["pending"].append(
            {
                "task": task,
                "lines": lines,
                "thread": details,
                "run": thread["latestRunId"] if thread else None,
                "report": report[:2],
                "target": target,
                "since": time.time(),
            }
        )

    def replace_older(self, task, lines):
        """Hold the earlier hand-overs of a job for good when one of its new lines is a hand-over.

        One that names no commit replaces only those of its own pull request.
        """
        every, pulls = any(map(hands_over, lines)), [*map(ready_without_commit, lines)]
        waiting = []
        for row in self.place["pending"]:
            if row["task"] == task and (every or list(row["target"][:2]) in pulls):
                self.hold(named(row), "a newer hand-over of the same job came")
            else:
                waiting.append(row)
        self.place["pending"] = waiting

    def again(self, row):
        """Whether the thread of a hand-over runs again after it.

        A thread that never stopped since does not count. Without a thread list the last answer
        stays.
        """
        thread, before = row["thread"], row.get("again", False)
        if self.found is None or not thread:
            return before
        now = next((t for t in self.found if t["threadId"] == thread["threadId"]), None)
        row["again"] = bool(
            now
            and now["status"] in watch.LIVE
            and (
                thread["status"] not in watch.LIVE
                or row.get("run") not in (None, now["latestRunId"])
            )
        )
        if row["again"] and not before:
            self.hold(named(row), "its thread runs again, the verdict waits for its end")
        return row["again"]

    def pending(self):
        """Keep the report across restarts, even after its thread leaves the list."""
        waiting = []
        for row in self.place["pending"]:
            if self.again(row):
                waiting.append(row)
                continue
            task, thread = row["task"], row["thread"]
            name = thread["threadId"] if thread else f"{watch.WORD} {task}"
            try:
                verdict = checked(row["target"], row["since"], name)
                mark, stays = "late", verdict is None or verdict[1] == WAIT
            except NoAnswer:
                verdict, mark, stays = UNKNOWN, "lost", row.get("late", False)
            if stays:
                waiting.append(row)
            if verdict is None or stays and row.get(mark):
                continue
            self.tell(worker(task, row["lines"], thread, row["report"], *verdict))
            row[mark] = True
        self.place["pending"] = waiting

    def ends(self):
        """Tell the end of each thread that no line told already."""
        for t in self.found or []:
            now, task = [t["status"], t["latestRunId"]], watch.number(t)
            if t["status"] in watch.LIVE or self.place["threads"].get(t["threadId"]) == now:
                continue
            self.place["threads"][t["threadId"]] = now
            good = t["status"] == "completed"
            if good and self.place["reported"].get(task) == t["latestRunId"]:
                self.hold(f"{t['title']} {t['status']}", "its hand-over was told already")
            elif good and " reader: " in t["title"]:
                self.hold(f"{t['title']} {t['status']}", "a reader thread that ended well")
            else:
                self.finished(task, [], t)

    def memory(self):
        """Tell the closed gates and the alarm of memory."""
        self.problems(watch.alarms(), "memory")

    def tidy(self):
        """Archive finished sessions and tell what went wrong."""
        self.problems(watch.tidy(), "tidy")

    def health(self):
        """Tell the problems of programs, disk and allowance."""
        self.problems(watch.health(), "health")

    def thread_health(self):
        """Check threads independently of machine alarms."""
        if self.found is not None:
            self.problems(watch.thread_health(self.found, self.hold), "thread health")

    def hosted(self):
        """Tell a red hosted run that no program judges, and a green one with a next step."""
        ended, judged = watch.hosted(), watch.judged()
        first = self.place["hosted"] is None
        if first:
            self.place["hosted"] = []
        for key, (title, result, updated) in ended.items():
            if key in self.place["hosted"]:
                continue
            self.place["hosted"].append(key)
            run, text = key.split()[0], f"HOSTED {key.split()[0]} {title}: {result}"
            step = step_after(run, watch.blocks())
            if (
                first
                and not step
                and self.place["watching_since"] <= time.time()
                and (
                    not updated
                    or watch.datetime.datetime.fromisoformat(updated).timestamp()
                    < self.place["watching_since"]
                )
            ):
                self.hold(text, "hosted run from before the first look")
            elif run in judged:
                self.hold(text, f"the merge program judges it for #{judged[run]}")
            elif result != "success" or step:
                reasons = hosted_reasons(run, key.split()[1]) if result != "success" else []
                self.tell(
                    event(
                        text,
                        *reasons,
                        step=step or f"gh run view {run} -R {watch.GITHUB} --log-failed",
                    )
                )
            else:
                self.hold(text, "green, and no named next step waits for it")
        if first:
            self.save()

    def replies(self):
        """Report new words once, then remind the lead after a long pause, even across starts."""
        settings = watch.factory_settings.chosen()
        try:
            asks = [one for one in inbox.asks_of() if inbox.unread(one)[0]]
            own = inbox.found_project(str(settings)) if asks else None
        except inbox.Refused as error:
            self.problems([str(error)], "inbox")
            return
        self.problems([], "inbox")
        before, now, waiting, new = self.place["inbox"], time.time(), {}, []
        for one in asks:
            if not own or own.why or one["project"] != own.name:
                continue
            name = one["id"]
            latest = max(row["at"] for _, row in inbox.said_in(one["revisions"][-1]))
            stamp, when = before.get(name, [None, 0])
            if stamp != latest or not 0 <= now - when < IDLE_SECONDS:
                new.append(inbox.quoted(name))
                when = now
            waiting[name] = [latest, when]
        self.place["inbox"] = waiting
        if new:
            command = shlex.join(
                ["python3", "-B", str(HERE.parent / "inbox.py"), "mine", str(settings)]
            )
            self.tell(event(UNREAD + ", ".join(new), step=command))

    def next(self):
        """Wait for the next events, print them and forget them.

        A kill in between repeats them, it loses none.
        """
        left = 0
        while not self.place["outbox"]:
            self.ask(self.replies)
            if left <= 0 and not self.place["outbox"]:
                self.look()
                left = POLL
                self.save()
            elif self.place["outbox"]:
                self.save()
            if not self.place["outbox"]:
                rounds.rest(min(left, INBOX_POLL))
                left -= INBOX_POLL
        merged = ", ".join(f"#{pull}" for pull in self.place["merged"])
        rows = list(self.place["outbox"])
        if merged:
            rows.append(f"ALSO merged into {watch.WORK_BRANCH}: {merged}")
        if not all(row.startswith(UNREAD) for row in self.place["outbox"]):
            rows.extend(watch.open_hosted())
        text = "\n".join(rows)
        # Nobody would hear it: the next session gets it. The question above can take seconds.
        rounds.with_session()
        print(text, flush=True)
        self.place["outbox"], self.place["merged"] = [], []
        self.save()
        rounds.between()


def take_over():
    """The place of the old watcher: what it told is told."""
    place = json.loads(json.dumps(EMPTY))
    if not OLD.exists():
        place["lines"] = list(keys(watch.blocks()))
        hold(f"{len(place['lines'])} lines", "from before the first start")
        return place
    old, blocks = json.loads(OLD.read_text()), watch.blocks()
    heads = [block.partition("\n")[0] for block in blocks]
    asked = [
        n
        for n, line in enumerate(heads)
        if line.startswith("- ")
        and "NEEDS LEAD" in line[:60]
        and ": LEAD" not in line
        and ": package " not in line
    ]
    count = old.get("asked", len(asked))
    border = asked[count] if count < len(asked) else asked[-1] + 1 if asked else 0
    place["lines"] = [key for key, n in keys(blocks).items() if n < border]
    place["threads"] = {key: value for key, value in old.items() if ":" in key}
    if "hosted" in old:
        older = sorted(watch.hosted(), key=lambda key: int(key.split()[0]))[:-OLD_RUNS]
        place["hosted"] = [*(f"{run} 1" for run in old["hosted"]), *older]
    for t in watch.threads():
        now = [t["status"], t["latestRunId"]]
        reported = old.get("reported", {}).get(watch.number(t)) == t["latestRunId"]
        if t["status"] == "completed" and reported:
            place["threads"][t["threadId"]] = now
    return place


def name_step(target, step):
    """Add a next step. Two calls at once keep both."""
    with safe_write.change(STEPS) as draft:
        steps = json.loads(draft.text or "{}")
        steps[target] = [*steps.get(target, []), step]
        draft.text = json.dumps(steps, indent=1)


def may_start():
    """Refuse a call that is not for a watcher."""
    if sys.argv[1:] not in ([], ["--once"]):
        raise SystemExit(__doc__)


def main():
    """Read the call, take the lock and wait."""
    if watch.factory_settings.wants_paths():
        watch.factory_settings.show([*READS, inbox.place(), inbox.project_list.place(None)], WRITES)
        return
    words = sys.argv[1:]
    if words[:1] == ["--after"] and len(words) == 3 and words[1].lstrip("#").isdigit():
        rounds.own_state()
        name_step(words[1].lstrip("#"), words[2])
        return
    may_start()
    rounds.begin(LOCK, lambda why: hold("stream.py", why))
    watcher = Watcher()
    watcher.next()
    while not words:
        watcher.next()


if __name__ == "__main__":
    try:
        main()
    except watch.job_rows.WrongProject as error:
        sys.exit(str(error))
