"""What the sessions of Claude and Codex on this machine used, and which project each belongs to.

cost.py calls this. It reads only. A session belongs to a project in this order:
  1. It began in a worktree of the project: this is work, not running the factory.
  2. It started a program of `[[lead.children]]` with the settings file of the project: it leads it.
  3. It began in the checkout. The factory's own folder does not count here, because the
     orchestrators of all projects sit in it.
  4. It called another program of the factory with the settings file of the project.
A helper of a session and a folder that carries the number of a session go with that session. What
fits none of these, or two projects at once, belongs to no project, and the report names it.
"""

import contextlib
import json
import os
import re
import subprocess
from pathlib import Path
from typing import NamedTuple

CLAUDE = ".claude/projects"
CODEX = (".codex/sessions", ".codex/archived_sessions")
# Claude Code makes worktrees of its own below a checkout.
OWN_TREES = ".claude/worktrees"
CALL = re.compile(
    r"""(?:^|[\n;&|("'`])[ \t]*(?:exec[ ]+)?(?:\S*/)?python[\d.]*[ ]+(?:-B[ ]+)?(?:\S*/)?([\w-]+\.py)[ ]+"""
    r"""--settings[ =]\\?["']?([^\s"'\\;&|)]+)\\?["']?[ ]*([\w-]*)"""
)
# The words that may follow in the call of a program that runs on, as in loop/rounds.py.
RUNS_ON = {"", "run", "--once"}
DATE = re.compile(r"-\d{8}$|\[.*\]$")
FACTORY = "in the folder of the factory, and it led no project"
OUTSIDE = "in no folder of a project"
SEVERAL = "two projects or more fit"
TORN = "some rows are broken or of an unknown form, the others count"
FORK = "a fork does not say which rows it copied from its parent, so they may count twice"


class Unreadable(Exception):
    """A session cannot be read. The text says why."""


class Tokens(NamedTuple):
    """The tokens of one step. The order is that of KINDS in prices.py."""

    input: int
    output: int
    cache_read: int
    cache_write: int
    cache_write_long: int


# No step has more tokens of a kind than this.
MOST = 10**8


class Step(NamedTuple):
    day: str
    model: str
    tokens: Tokens
    at: str = ""
    effort: str = ""


class Session(NamedTuple):
    """One file. `root` is the session whose helper it is, or its own number."""

    vendor: str
    number: str
    root: str
    folder: str
    calls: frozenset
    steps: dict
    why: str = ""
    branch: str = ""


class Ground(NamedTuple):
    """Where the sessions of one project lie, and what its orchestrator starts. No path is a link."""

    name: str
    settings: str
    checkout: Path
    worktrees: tuple[Path, ...]
    programs: frozenset


class Place(NamedTuple):
    """The project of a session, or nothing with the reason. `running`: it runs the factory."""

    project: str | None
    running: bool = False
    why: str = ""


def calls_in(command):
    """Return each call of a program with a settings file: the program, the file, the next word."""
    return {found.groups() for found in CALL.finditer(command.partition("<<")[0])}


def give(lines, words, take):
    """Give each row with one of some words to `take`. Return TORN when one was lost, or "".

    Only a last row without its end is no loss: the session is still writing it.
    """
    lost = False
    for line in lines:
        whole = line.startswith("{") and line.rstrip().endswith("}")
        if whole and not any(word in line for word in words) or not line.strip():
            continue
        try:
            take(json.loads(line))
        except (AttributeError, KeyError, TypeError, ValueError):
            lost = lost or line.endswith("\n")
    return TORN if lost else ""


def amount(count):
    """Return a count of tokens. A wrong one is a fault of its row, so it reaches no sum."""
    if count is not None and (type(count) is not int or not 0 <= count <= MOST):
        raise ValueError(f"{count!r} is no count of tokens")
    return count or 0


def text(value):
    """Return a text. What is none counts as absent."""
    return value if isinstance(value, str) else ""


def claude_step(row):
    """Return the number and the step of one answer of Claude."""
    message = row["message"]
    use = message.get("usage") or {}
    hour = amount((use.get("cache_creation") or {}).get("ephemeral_1h_input_tokens"))
    written = amount(amount(use.get("cache_creation_input_tokens")) - hour)
    given, output, read = (
        amount(use.get(name))
        for name in ("input_tokens", "output_tokens", "cache_read_input_tokens")
    )
    tokens = Tokens(given, output, read, written, hour)
    model = DATE.sub("", message.get("model") or "unknown")
    if use.get("speed") == "fast":
        model += " in fast mode"
    at = row.get("timestamp", "")
    step = Step(at[:10], model, tokens, at, text(row.get("effort")))
    return message.get("id") or row.get("uuid"), step


def claude_calls(row):
    for block in row["message"].get("content") or []:
        command = block.get("input", {}).get("command") if isinstance(block, dict) else None
        if isinstance(command, str) and "--settings" in command:
            yield from calls_in(command)


def keep(steps, number, step):
    """Keep one step for each number, the one with the most output: that is the finished one."""
    if number not in steps or step.tokens.output > steps[number].tokens.output:
        steps[number] = step


def claude_session(path, root):
    """Read one file of Claude Code. Helpers lie in a folder with the number of their session."""
    number = Path(path).relative_to(root).parts[1].removesuffix(".jsonl")
    folders, branches, calls, steps = [], [], set(), {}

    def take(row):
        if text(row.get("cwd")):
            folders.append(row["cwd"])
            branches.append(text(row.get("gitBranch")))
        if row.get("type") == "assistant":
            calls.update(claude_calls(row))
            keep(steps, *claude_step(row))

    with open(path, errors="replace") as lines:
        why = give(lines, ('"assistant"', '"cwd"'), take)
    folder, branch = (rows[0] if rows else "" for rows in (folders, branches))
    return Session("Claude", Path(path).stem, number, folder, frozenset(calls), steps, why, branch)


@contextlib.contextmanager
def opened(path):
    """Give the lines of a Codex session. Codex compresses it after about a week."""
    if Path(path).suffix != ".zst":
        with open(path, errors="replace") as lines:
            yield lines
        return
    command = ["zstd", "-dcq", "--", path]
    try:
        child = subprocess.Popen(
            command, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, errors="replace"
        )
    except FileNotFoundError as error:
        raise Unreadable("compressed, and there is no program zstd") from error
    with child:
        yield child.stdout
    if child.returncode:
        raise Unreadable("compressed, and zstd cannot read it")


def codex_step(row, model, effort):
    """Return the step of one count of tokens. Codex counts cached tokens as input too."""
    use = row["payload"]["info"]["last_token_usage"]
    read, written = (
        amount(use.get(name)) for name in ("cached_input_tokens", "cache_write_input_tokens")
    )
    fresh = amount(amount(use["input_tokens"]) - read - written)
    tokens, at = (
        Tokens(fresh, amount(use["output_tokens"]), read, written, 0),
        text(row["timestamp"]),
    )
    return Step(at[:10], model, tokens, at, effort)


def codex_calls(data):
    """Return the calls in one tool call of Codex. Its text is a script, or arguments in JSON."""
    if data["type"] == "custom_tool_call":
        return calls_in(str(data.get("input")).replace("\\n", "\n"))
    given = json.loads(data["arguments"])
    command = given.get("cmd") or given.get("command") or ""
    return calls_in(command if isinstance(command, str) else "\n".join(command))


class Codex:
    """What was read of one file of Codex.

    A fork begins with copied rows of its parent. Its first row gives the ordinal of its own first
    one. What lies before that was counted in the parent.
    """

    def __init__(self):
        self.head, self.model, self.effort, self.last = {}, "unknown", "", None
        self.calls, self.steps = set(), {}

    def take(self, row):
        data, kind = row.get("payload") or {}, row.get("type")
        if kind == "session_meta":
            self.head = self.head or dict(data)
        elif kind == "turn_context":
            self.model = text(data.get("model")) or self.model
            self.effort = text(data.get("effort"))
        elif row.get("ordinal", self.start) < self.start:
            return
        elif data.get("type") == "token_count" and data.get("info"):
            self.count(row, data["info"])
        elif data.get("type") == "custom_tool_call" or "--settings" in str(data.get("arguments")):
            self.calls |= codex_calls(data)

    @property
    def start(self):
        return self.head.get("subagent_history_start_ordinal") or 0

    def count(self, row, info):
        """Count a step. A row that says the same total again is no new step."""
        if info["total_token_usage"] != self.last:
            self.steps[len(self.steps)] = codex_step(row, self.model, self.effort)
            self.last = info["total_token_usage"]


def codex_session(path, _):
    """Read one file of Codex."""
    found = Codex()
    words = ('"session_meta"', '"turn_context"', '"token_count"', "--settings")
    with opened(path) as lines:
        why = give(lines, words, found.take)
    head = found.head
    if head.get("forked_from_id") and not found.start:
        why = FORK
    number = text(head.get("id")) or Path(path).name
    root = text(head.get("session_id")) or text(head.get("parent_thread_id")) or number
    steps = {(number, place): step for place, step in found.steps.items()}
    folder = text(head.get("cwd"))
    tree = head.get("git")
    branch = text(tree.get("branch")) if isinstance(tree, dict) else ""
    return Session("Codex", number, root, folder, frozenset(found.calls), steps, why, branch)


READERS = {"Claude": claude_session, "Codex": codex_session}


def read_one(job):
    """Read one file. One that cannot be read is told with its reason and stops no other."""
    vendor, path, root = job
    try:
        return READERS[vendor](path, root)
    except Unreadable as error:
        why = str(error)
    except OSError as error:
        why = error.strerror or repr(error)
    return Session(vendor, Path(path).name.partition(".")[0], "", "", frozenset(), {}, why)


def files(home, since):
    """Return each session file that was written after a time, in a fixed order."""
    for vendor, place, form in (
        ("Claude", CLAUDE, "*/**/*.jsonl"),
        *(("Codex", place, "**/rollout-*.jsonl*") for place in CODEX),
    ):
        root = home / place
        for path in sorted(root.glob(form)):
            # Codex may archive one just now. Then it is found in the next folder.
            with contextlib.suppress(FileNotFoundError):
                if path.suffix in (".jsonl", ".zst") and path.stat().st_mtime >= since:
                    yield vendor, str(path), str(root)


def once(sessions):
    """Count each message once: Claude repeats one in several files, Codex may move a file."""
    best = {}
    for place, session in enumerate(sessions):
        for number, step in session.steps.items():
            known = best.get((session.vendor, number))
            if not known or step.tokens.output > known[1].tokens.output:
                best[session.vendor, number] = place, step
    kept = [{} for _ in sessions]
    for (_, number), (place, step) in best.items():
        kept[place][number] = step
    return [one._replace(steps=steps) for one, steps in zip(sessions, kept, strict=True)]


def worktree_of(folder, grounds):
    """Return the projects with the nearest folder of worktrees around a folder."""
    found = {}
    for one in grounds:
        for tree in (*one.worktrees, one.checkout / OWN_TREES):
            if folder.is_relative_to(tree):
                found.setdefault(len(tree.parts), set()).add(one.name)
    return found[max(found)] if found else set()


def led(calls, grounds):
    """Return the projects that a session started programs of, and those it called others of."""
    starts, others = set(), set()
    for program, file, word in calls:
        for one in grounds:
            if os.path.realpath(file) == one.settings:
                start = program in one.programs and word in RUNS_ON
                (starts if start else others).add(one.name)
    return starts, others


def settle(names, running):
    """Return the one project of some names, or why there is none."""
    return Place(*names, running) if len(names) == 1 else Place(None, why=SEVERAL)


def place(folder, calls, grounds, factory):
    """Return where a session belongs, by the order at the top of this file."""
    if trees := worktree_of(folder, grounds):
        return settle(trees, running=False)
    starts, others = led(calls, grounds)
    if starts:
        return settle(starts, running=True)
    home = folder in factory or any(one in factory for one in folder.parents)
    around = [one for one in grounds if folder.is_relative_to(one.checkout) and not home]
    if around:
        deepest = max(len(one.checkout.parts) for one in around)
        return settle(
            {one.name for one in around if len(one.checkout.parts) == deepest}, running=True
        )
    if others:
        return settle(others, running=True)
    return Place(None, why=FACTORY if home else OUTSIDE)


def places(sessions, grounds, factory):
    """Return the place of each session. Helpers and folders of a session go with it."""
    calls, folders = {}, {}
    for one in sessions:
        calls[one.root] = calls.get(one.root, frozenset()) | one.calls
        if one.number == one.root:
            folders[one.root] = one.folder
    found = []
    for one in sessions:
        folder, root = Path(os.path.realpath(one.folder or "/")), one.root
        if not worktree_of(folder, grounds):
            root = next((part for part in folder.parts if part in folders), root)
            folder = Path(os.path.realpath(folders.get(root) or folder))
        found.append(place(folder, calls[root], grounds, factory))
    return found


def programs(commands):
    """Return the names of the scripts that an orchestrator starts."""
    return frozenset(
        Path(word).name for command in commands for word in command if word.endswith(".py")
    )
