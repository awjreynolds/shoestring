"""What the three programs of the kit share: the form of the settings, the page and the prompt."""

import hashlib
import importlib
import json
import os
import re
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
FACTORY = HERE.parent
sys.path[:0] = [str(FACTORY / "loop"), str(FACTORY)]
import job_rows
import state_owner

import factory_settings
import inbox
import project_list
import safe_write

Refused = factory_settings.Refused

OTHERS, PLACE = factory_settings.OTHERS, factory_settings.PLACE
FORM = {
    "repository": str,
    "checkout": PLACE,
    "threads": {"title": factory_settings.PATTERN, "queue": PLACE, "started": PLACE,
                "gauge": [str], OTHERS: str},
    "handover": {"check": [str], OTHERS: str},
    "paths": {"folder": PLACE, "goal": PLACE, "checks_lock": PLACE, OTHERS: str},
    "train": {"work": str, OTHERS: str},
    "lead": {"folder": PLACE, "closed": PLACE, "prompts": [PLACE],
             "children": [factory_settings.COMMAND], OTHERS: str},
    "alarm": {"mark": PLACE, "round_seconds": factory_settings.NUMBER, OTHERS: str},
}  # fmt: skip
PAGE, RULES = "place.md", HERE / "rules.md"
# Each heavy command of every project goes through this program.
QUEUE = FACTORY / "machine/heavy.py"
# The present prompt with which a fresh session goes on. It lies beside the page.
CONTINUE = "continue.md"
NOTES = (PAGE, "holds.md", "grants.md", "decisions.md")
DONE, OPEN, WAITS = "Done", "Open, and why", "Waits for the user"
NEXT, WHERE = "Next", "Where things lie"
PARTS = (DONE, OPEN, WAITS, NEXT, WHERE)
NOTHING = "Nothing."
# What finish-project.py puts into the page, between its headline and the last line.
COUNTED = "Counted by finish-project.py"
ON_GITHUB = "- Waits for a person on GitHub: "
# While this file lies in the folder of the state, the dispatcher starts no job.
PAUSE = "PAUSE"
# New projects start with an empty proof. Older projects have no such file.
PROOF = "check-proof.json"
LOOP_LOCKS = ("dispatch.lock", "watch.lock", "merge.lock", "watch-dot.lock", "hosted-run.lock")
# Set in a hook of git, these send git to another repository than the named folder.
ELSEWHERE = {"GIT_DIR", "GIT_WORK_TREE", "GIT_COMMON_DIR", "GIT_INDEX_FILE", "GIT_PREFIX"}


class Silent(Exception):
    """A program gave no usable answer. The text says why."""


def said(*command, where=None, seconds=60):
    """Return the output of a command. A failure or a late answer is Silent."""
    rest = {name: value for name, value in os.environ.items() if name not in ELSEWHERE}
    try:
        run = subprocess.run(
            command, cwd=where, capture_output=True, text=True, timeout=seconds, check=False,
            stdin=subprocess.DEVNULL, env=rest,
        )  # fmt: skip
    except (OSError, subprocess.TimeoutExpired) as error:
        raise Silent(f"{Path(command[0]).name}: {error}") from error
    if run.returncode:
        why = (run.stderr.strip() or run.stdout.strip() or "it said nothing").splitlines()[-1]
        raise Silent(f"{Path(command[0]).name} ended with code {run.returncode}: {why}")
    return run.stdout


def rows(form, *command):
    """Return the list that T3 or GitHub gives as JSON.

    Args:
        form: the kind of each field that a row must have. Another answer is Silent, never empty.
        command: the question.
    """
    who = " ".join(command[:3])
    try:
        found = json.loads(said(*command))
    except ValueError as error:
        raise Silent(f"{who} gave no JSON: {error}") from error
    if not isinstance(found, list):
        raise Silent(f"{who} gave no list, so its form is not the known one")
    for row in found:
        check_row(row, form, who)
    return found


def check_row(row, form, who):
    """Check a single answer as strictly as a row in a list."""
    known = row if isinstance(row, dict) else {}
    if wrong := [key for key, kind in form.items() if type(known.get(key)) is not kind]:
        raise Silent(f"{who} has missing or invalid fields: {', '.join(wrong)}")


def foreign(settings, folder):
    """Say why a folder is not a checkout or a worktree of this project. An empty text: it is."""
    checkout, name = settings["checkout"], settings["repository"]
    form = ("rev-parse", "--path-format=absolute", "--show-toplevel", "--git-common-dir")
    try:
        (top, own), (_, shared) = (
            map(Path.resolve, map(Path, said("git", "-C", str(place), *form).splitlines()))
            for place in (folder, checkout)
        )
        if top != Path(folder).resolve():
            return f"{folder} is no checkout of its own, it lies inside of {top}"
        if own != shared:
            return f"{folder} belongs to {own}, not to {checkout}"
        url = said("git", "-C", str(folder), "remote", "get-url", "origin").strip()
    except Silent as error:
        return f"{folder} cannot be judged: {error}"
    if not url.removesuffix("/").removesuffix(".git").endswith((f"/{name}", f":{name}")):
        return f"origin of {folder} is not {name}: correct the settings"
    return ""


def read(file):
    """Return the settings in a file, judged for the pulse and for the kit."""
    factory_settings.read(file, factory_settings.PULSE)
    return factory_settings.read(file, FORM)


def own(file):
    """Return the settings in a file. A state of another project, or of nobody, is refused."""
    settings = read(file)
    if why := state_owner.stranger(settings, marked=True):
        raise Refused(f"REFUSED: {why}. Correct {file}. Nothing was asked, changed or ended")
    return settings


def lines(path):
    """Return the lines of a note without the remarks, which begin with `#`."""
    rows = map(str.strip, Path(path).read_text(encoding="utf-8").splitlines())
    return [row for row in rows if row and not row.startswith("#")]


def load(path, kind=dict):
    """Return what a file of the programs holds. Another kind is Silent, never empty."""
    try:
        found = json.loads(Path(path).read_text(encoding="utf-8"))
    except ValueError as error:
        raise Silent(f"Repair {path}: {error}") from error
    if not isinstance(found, kind):
        raise Silent(f"{path} holds no {kind.__name__}")
    return found


def queue(settings):
    """Read even a partial job for the continuation prompt."""
    path = settings["threads"]["queue"]
    try:
        rows = job_rows.numbered(load(path, list))
        for row in rows:
            check_row(row, {"title": str, "base": str}, f"{path} job {row['num']}")
        return rows
    except (ValueError, TypeError, KeyError) as error:
        raise Silent(f"Repair {path}: {error}") from error


def jobs(settings):
    """Before starting or stopping, check every field the dispatcher reads unconditionally."""
    rows = queue(settings)
    fields = {"cargo": bool, "branch": str, "file": str}
    for row in rows:
        check_row(row, fields, f"Repair {settings['threads']['queue']} job {row['num']}")
    return rows


def watcher(settings):
    """Read the watcher's partial or complete record, including older outbox pairs."""
    path = Path(settings["paths"]["folder"]) / "watch-place.json"
    record = load(path)
    for key, kind in (("threads", dict), ("lines", list), ("outbox", list)):
        if key in record and not isinstance(record[key], kind):
            raise Silent(f"Repair {path}: {key} must be a {kind.__name__}")
    for item in record.get("outbox", []):
        text = item[-1] if isinstance(item, list) and item else item
        if not isinstance(text, str) or not text.strip():
            raise Silent(f"Repair {path}: invalid outbox entry")
    return record


def schedules(settings):
    """Read all schedule lines before any program receives a stop request."""
    found = {}
    for name in settings["lead"]["prompts"]:
        first = Path(name).read_text(encoding="utf-8").partition("\n")[0]
        if not re.fullmatch(r"cron:(?:\s+\S+){5}\s*", first):
            raise Silent(f"Repair {name}: the first line needs cron: and five fields")
        found[Path(name).stem] = first
    return found


def page(path):
    """Return the text of each part of the state page.

    A part that is missing or empty is refused, and so is a part "Waits for the user" in another
    form than `Nothing.` or lines that begin with `- `.
    """
    pieces = re.split(r"^## +(.+?) *$", Path(path).read_text(encoding="utf-8"), flags=re.MULTILINE)
    parts = {name: text.strip() for name, text in zip(pieces[1::2], pieces[2::2], strict=True)}
    if empty := [name for name in PARTS if not parts.get(name)]:
        raise Refused(f"REFUSED: {path} says nothing under: {', '.join(empty)}")
    rows = parts[WAITS].splitlines()
    if parts[WAITS] != NOTHING and not all(re.match(r"- |\s+\S", row) for row in rows):
        raise Refused(
            f"REFUSED: {path}: under {WAITS} write one line `- ...` for each decision, or {NOTHING}"
        )
    return parts


def held(settings):
    """Return each job that is on hold and never started."""
    started = load(settings["threads"]["started"])
    return [row for row in queue(settings) if job_rows.held(row) and row["num"] not in started]


def prompt(settings, file, parts, on_hold, interrupted=False, steps=()):
    """Return the prompt with which a fresh session goes on. It is the same at each start.

    Args:
        settings: the settings of the project, and `file` is where they lie.
        parts: the parts of the state page.
        on_hold: the jobs on hold.
        steps: what goes before the rest. With one the roadmap is not empty.
    """
    header = [
        f"You are the orchestrator of the repository {settings['repository']}.",
        f"Its folder: {settings['checkout']}",
        "Read these first, in full:",
        f"- the settings: {file}",
        f"- the state page: {Path(settings['lead']['folder']) / PAGE}",
        f"- the rules: {RULES}",
        *(asked := from_inbox(file)),
        *steps,
    ]
    holds = (
        ["These jobs are on hold:", *(f"- {why_held(job)}" for job in on_hold)] if on_hold else []
    )
    summary = f"{len(on_hold)} jobs on hold. Read the full list in {settings['threads']['queue']}."
    for rows in (holds, [summary] if holds else []):
        text = "\n".join([*header, *work(parts, rows, interrupted, bool(steps or asked[1:]))])
        if len(text.encode()) + 1 <= project_list.SIZE:
            return text
    text = "\n".join(
        [
            *header,
            summary,
            "Reconcile the log, jobs and threads.",
            "Read all open work and questions on the state page and in decisions.md before starting.",
        ]
    )
    if len(text.encode()) + 1 > project_list.SIZE:
        raise Refused("REFUSED: project paths exceed the start limit. Shorten them and retry")
    return text


def from_inbox(file):
    """Return what the inbox holds for the lead. One that cannot be read is told, never empty."""
    try:
        return inbox.for_prompt(file)
    except (Refused, OSError) as error:
        why = project_list.reason(error)
        return [f"What waits in the inbox is unknown, and nothing in it is a yes: {why}"]


def counted(parts):
    """Read the last count, including pages written by earlier versions."""
    for name, text in reversed(parts.items()):
        if name.startswith(COUNTED):
            return text.splitlines()
    return []


def work(parts, on_hold, interrupted, agreed):
    """Return the lines of the prompt that say what is left to do, the decisions of the user last."""
    waits = [] if parts[WAITS] == NOTHING else parts[WAITS].splitlines()
    still = " ".join(parts[OPEN].split())
    if parts[OPEN] in (NOTHING, "Nothing. The project has no direction yet."):
        still = ""
    facts = counted(parts)
    runs = [f"- {row.removeprefix(ON_GITHUB)}" for row in facts if row.startswith(ON_GITHUB)]
    pulls = [row.partition(":")[0] for row in facts if row.startswith("- Open pull request #")]
    if not (waits or still or on_hold or runs or pulls or interrupted or agreed):
        return [
            "The roadmap is empty. Ask the user for the new direction.",
            "Start nothing before the answer.",
        ]
    found = []
    if interrupted:
        found.append(
            "Reconcile the log, jobs and threads with open pull requests and questions "
            "before starting work or deciding the roadmap is clear."
        )
    found.append(f"Go on with: {parts[NEXT].splitlines()[0].removeprefix('- ')}")
    if still:
        found.append(f"Still open: {still}")
    found.extend(pulls)
    found.extend(on_hold)
    if runs:
        found += ["At the last finish these waited for a person on GitHub:", *runs]
    if waits:
        found += ["It waited for the user:", *waits, "The user has decided: "]
    return found


def why_held(job):
    """Return one line for a job on hold: why it waits, and what comes next."""
    told = job_rows.reason(job)
    if told is None:
        return f"{job['title']}. Nobody wrote why it waits: ask the user"
    return f"{job['title']}. It waits because: {told[0]}. Next step: {told[1]}."


def dot_watcher(file):
    """The watcher reads settings on import. Hide start.py's machine arguments from it."""
    args, previous = sys.argv, os.environ.get("FACTORY_SETTINGS")
    try:
        sys.argv = [args[0], "--settings", str(file)]
        return importlib.import_module("watch-dot")
    finally:
        sys.argv = args
        if previous is None:
            os.environ.pop("FACTORY_SETTINGS", None)
        else:
            os.environ["FACTORY_SETTINGS"] = previous


def pending(settings, file):
    """Read outstanding work, leaving historical results and receipts alone."""
    folder = Path(settings["paths"]["folder"])
    train = folder / "train.json"
    if train.exists():
        state = load(train)
        left = [key for key in ("trains", "ended", "join", "joining", "clean") if state.get(key)]
        if any(not row["ended"] for row in state.get("requests", {}).values()):
            left.append("requests")
        if left:
            yield f"{train.name} still holds {', '.join(left)}. Resume merge-when-green.py run"
    hosted = folder / "hosted-queue.json"
    if hosted.exists():
        queue = load(hosted)
        if queue.get("asked") or queue.get("letters"):
            yield f"{hosted.name} has requests or undelivered results. Resume hosted.py run"
    if "dot" in settings:
        dot = dot_watcher(file)
        old = dot.told() if dot.SEEN.exists() else {}
        new = dot.unseen(dot.files(), old)
        if new and (not dot.SEEN.exists() or dot.tells(new)):
            yield f"Unseen Dot delivery: {', '.join(sorted(new))}. Resume watch-dot.py"


def checkpoint(settings):
    """Identify the local records seen at Finish, including the last loop process IDs."""
    folder = Path(settings["paths"]["folder"])
    paths = [
        Path(settings["paths"]["goal"]),
        Path(settings["threads"]["queue"]),
        Path(settings["threads"]["started"]),
        folder / "approved.json",
        folder / "watch-place.json",
        Path(settings["lead"]["folder"]) / "decisions.md",
    ]
    paths.extend(folder / name for name in LOOP_LOCKS)
    digest = hashlib.sha256()
    for path in paths:
        digest.update(hashlib.sha256(path.read_bytes() if path.exists() else b"").digest())
    return f"<!-- Local state {digest.hexdigest()} -->"


def outside(text):
    """Return a note without its HTML comments and code blocks. One without an end takes the rest."""
    fence = r"^ {0,3}(```+|~~~+)[^`\n]*\n.*?(?:^ {0,3}\1[`~]*[ \t]*$|\Z)"
    hidden = rf"<!--.*?(?:-->|\Z)|{fence}|^(?: {{4}}|\t)[^\n]*"
    return re.sub(hidden, "", text, flags=re.MULTILINE | re.DOTALL)


def agreement(note, parts):
    """Return the line that sends a session to the agreed roadmap, while an item of it is left."""
    sign, text = r"^ {0,3}[-*]?[ \t]*", outside(Path(note).read_text(encoding="utf-8"))
    found = re.findall(rf"{sign}roadmap[ \t]*=.*", text, re.MULTILINE)
    agreed = len(found) == 1 and re.search(r"=\s*[^\s,][^,]*\s[0-9a-f]{7,40}\s*,", found[0])
    marker = rf"{sign}Every +agreed +item +is +done\.[ \t]*$"
    done = re.search(marker, outside(parts[DONE]), re.MULTILINE)
    return [f"Go on with the agreed roadmap. The agreement: {note}"] if agreed and not done else []


def present(settings, file, saved=None):
    """Return the prompt that fits the page and the queue as they are now."""
    lead = Path(settings["lead"]["folder"])
    parts = page(lead / PAGE)
    # The decisions list owns the questions. Keep page-only questions and their
    # indented conditions, and supply every missing entry from the list.
    questions = lines(lead / "decisions.md")
    if questions:
        waits = [] if parts[WAITS] == NOTHING else parts[WAITS].splitlines()
        for question in questions:
            bullet = f"- {question.removeprefix('- ')}"
            if bullet not in waits:
                waits.append(bullet)
        parts[WAITS] = "\n".join(waits)
    on_hold, agreed = held(settings), agreement(lead / "grants.md", parts)
    if steps := list(pending(settings, file)):
        return prompt(settings, file, parts, on_hold, interrupted=True, steps=[*steps, *agreed])
    text = prompt(settings, file, parts, on_hold, steps=agreed)
    folder = Path(settings["paths"]["folder"])
    if records := counted(parts):
        changed = checkpoint(settings) not in records
    else:
        changed = (
            queue(settings)
            or load(settings["threads"]["started"])
            or questions
            or load(folder / "approved.json")
            or load(folder / "watch-place.json")
            or not Path(settings["paths"]["goal"]).read_text().rstrip().endswith("## Log")
            or (lead / "rounds").exists()
        )
    if changed or (saved is not None and (saved != text + "\n" or (folder / PAUSE).exists())):
        return prompt(settings, file, parts, on_hold, interrupted=True, steps=agreed)
    return text


def leave(settings, text):
    """Keep the prompt beside the page, whole or not at all. The same text is not written again."""
    path = Path(settings["lead"]["folder"]) / CONTINUE
    if not path.is_file() or path.read_text(encoding="utf-8", errors="replace") != f"{text}\n":
        safe_write.replace(path, f"{text}\n")


def block(text):
    """Return a text between two lines, so that it is easy to copy."""
    return f"{'-' * 30} copy from here\n{text}\n{'-' * 30} to here"
