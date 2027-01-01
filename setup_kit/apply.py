"""Write what the factory needs into the settings of this Mac, and take exactly that back."""

import hashlib
import json
import os
import re
import shlex
import time
import tomllib
from pathlib import Path

import checkout
import factory_settings
import safe_write
from factory_settings import NUMBER, Refused
from machine import shares
from setup_kit import checks, clone, edits, job, mac
from setup_kit.mac import VENDORS

FORM = {
    "state?": str,
    "slots?": NUMBER,
    "subscriptions": [{"vendor": str, "plan?": str, "lead?": str, "worker?": str}],
}
STATE = "~/.local/state/shoestring"
INSTANCE = re.compile(r"[a-zA-Z][a-zA-Z0-9_-]{0,63}")
RECEIPT, COPIES = "setup-receipt.json", "copies"
# What the receipt says of a file that the setup did not write yet.
NOTHING = {"made": False, "parts": [], "sum": None}
COMPACT_AT = "250000"
# What a worker of Codex needs none of. The servers of the user come beside it, by name.
CODEX_OFF = (
    f"{mac.NO_PLUGINS} features.apps=false features.browser_use=false "
    "features.browser_use_external=false features.computer_use=false "
    "features.image_generation=false features.multi_agent=false agents.enabled=false"
)
ONE_VENDOR = (
    "One vendor only. You lose two things: no second company reviews the work, so a fresh thread "
    "of the same vendor does and each report says so; and nothing takes over when the week is "
    "used up. The setup goes on."
)
TRUST = (
    "Codex runs the hook of its worker only after you trust it once. Run this, type /hooks and "
    "trust it: {}"
)
# Here an earlier version wrote its hooks, for every session of the user.
GLOBAL_HOOK = ["hooks", "PreToolUse", edits.ITEM]


def answers(path):
    """Return the answers of the user with every default filled in, or refuse each wrong one."""
    found = factory_settings.read(path, FORM)
    known = {key.removesuffix("?") for key in FORM}
    wrong = [f"unknown key: {key}" for key in found if key not in known]
    rows = list(filled(found["subscriptions"], wrong))
    names = [row[key] for row in rows for key in ("lead", "worker")]
    wrong += [f"{name!r} is no name for T3" for name in names if not INSTANCE.fullmatch(name)]
    if len(set(names)) < len(names):
        wrong.append("two instances have the same name")
    state = Path(found.get("state", STATE)).expanduser()
    if not state.is_absolute() or state.resolve().is_relative_to(mac.ROOT):
        wrong.append(f"state must be a full path outside of {mac.ROOT}")
    slots, job_gb = proposed()
    slots = found.get("slots", slots)
    if type(slots) is not int or not 1 <= slots <= mac.MOST_SLOTS:
        wrong.append(f"slots must be a whole number from 1 to {mac.MOST_SLOTS}")
    if wrong:
        raise Refused(f"REFUSED: the answers {path} are refused: {'; '.join(wrong)}")
    queue = {"folder": str(state / "heavy-slots"), "slots": slots, "job_gb": job_gb}
    return {
        "state": state,
        "queue": {key: value for key, value in queue.items() if value},
        "subscriptions": rows,
    }


def filled(rows, wrong):
    """Yield each subscription with its defaults, and add what is wrong to a list."""
    seen = set()
    if not rows:
        wrong.append("name at least one subscription")
    for number, row in enumerate(rows, 1):
        known = VENDORS.get(row["vendor"])
        if not known:
            wrong.append(f"subscriptions[{number}].vendor must be one of: {', '.join(VENDORS)}")
        elif row["vendor"] in seen and not ("lead" in row and "worker" in row):
            wrong.append(f"subscriptions[{number}] is the second of its vendor: name lead, worker")
        else:
            yield {"plan": "", "lead": known.lead, "worker": known.worker} | row
        seen.add(row["vendor"])


def proposed():
    """Return the build slots and the gigabytes for a job, or two zeros without a known memory."""
    size = mac.ask("sysctl", "-n", "hw.memsize").text
    return mac.proposal(int(size)) if size.isdigit() else (0, 0)


def digest(data):
    """Return the sum of the bytes of a file, or None without one."""
    return None if data is None else hashlib.sha256(data).hexdigest()


class File:
    """One settings file: how it is, how it becomes, and which parts of it are of the setup.

    `entry` is what the receipt says of it, and `state` the one of its states that holds.
    """

    def __init__(self, path, entry):
        self.path, self.entry = path, entry
        # The file itself, behind every link of the path.
        self.real = Path(os.path.realpath(path))
        try:
            self.before = path.read_bytes()
            self.text = self.before.decode("utf-8")
        except FileNotFoundError:
            self.before, self.text = None, ""
        except (OSError, UnicodeDecodeError) as error:
            raise Refused(f"REFUSED: cannot read {path}: {error}") from error
        self.state = self.holding()
        self.made = self.before is None or self.state["made"]
        self.parts = list(self.state["parts"])
        self.shown = []

    @property
    def after(self):
        return self.text.encode("utf-8")

    @property
    def changed(self):
        return self.after != (self.before or b"")

    @property
    def empty(self):
        """Say whether the setup made the file and nothing is left in it."""
        return self.made and not self.parts and self.text.strip() in ("", "{}")

    def holding(self):
        """Return the state that the file on the disk is in: the finished one or the open one."""
        done, begun = self.entry.get("done") or NOTHING, self.entry.get("open")
        if not begun:
            return done
        now = digest(self.before)
        if now == begun["sum"]:
            return begun
        if now in (begun["before"], done["sum"]):
            return done
        # Somebody changed it since the setup broke off. The state of which more is left holds.
        return max(done, begun, key=self.left_of)

    def left_of(self, state):
        """Return how many parts of a state are in the file, and how few of them are not."""
        there = [self.removable(part) is not None for part in state["parts"] if self.text]
        return there.count(True), there.count(True) - len(state["parts"])

    def show(self, place, old, new):
        """Remember a change for the user: only text of the setup, never what stands around it."""
        self.shown.append(f"  {place}")
        for sign, text in (("-", old), ("+", new)):
            self.shown += [f"  {sign} {line}" for line in text.splitlines() if line]

    def json(self):
        """Return the table in the file."""
        try:
            found = json.loads("{}" if self.before is None and not self.text else self.text)
        except json.JSONDecodeError as error:
            raise Refused(
                f"REFUSED: {self.path} is broken: line {error.lineno}: {error.msg}. Repair it and "
                "run this again"
            ) from None
        if not isinstance(found, dict):
            raise Refused(f"REFUSED: {self.path} holds no table")
        return found

    def toml(self):
        try:
            return tomllib.loads(self.text)
        except tomllib.TOMLDecodeError as error:
            raise Refused(f"REFUSED: {self.path} is broken: {error}. Repair it") from None

    def mine(self, kind, path=None, word=""):
        """Return the part with this word in it that the setup wrote at a place, or None."""
        same = (one for one in self.parts if one["kind"] == kind and one.get("path") == path)
        return next((one for one in same if word in json.dumps(one)), None)

    def removable(self, part):
        """Return the text without a part of the setup, or None when the part is not intact."""
        if part["kind"] == "whole":
            return "" if digest(self.after) == part["sum"] else None
        if part["kind"] == "json":
            self.json()
            return edits.take(self.text, part["path"], part["value"], part["before"])
        self.toml()
        return edits.take_block(self.text, part["text"], part["path"], part["value"])

    def text_of_user(self):
        """Say whether a file that the setup wrote as a whole is there with another text."""
        part = self.mine("whole")
        return self.before is not None and (not part or self.removable(part) is None)

    def replaced(self, part):
        """Take an older part of the setup out, and return what the user sees of it."""
        text = self.removable(part) if part and self.text else None
        if part:
            self.parts.remove(part)
        if text is None:
            return ""
        self.text = text
        return part.get("text") or pretty(part["value"])

    def put(self, path, value, old=None):
        """Write a value at a path in JSON, in the place of an older part of the setup."""
        # What was there before the setup counts, also when another part of it was first.
        first = [one["before"] for one in self.parts if one.get("path", [])[:-1] == path[:-1]]
        was = self.replaced(old)
        base = self.text or "{}\n"
        try:
            self.text, before = edits.put(base, path, value)
        except ValueError as error:
            raise Refused(f"REFUSED: {self.path}: {error}") from None
        if edits.take(self.text, path, value, before) != base:
            raise Refused(f"REFUSED: {self.path} has a form that the setup cannot change safely")
        before = min(before, *first) if first else before
        self.parts.append({"kind": "json", "path": path, "value": value, "before": before})
        place = ".".join("a new item" if key is edits.ITEM else key for key in path)
        self.show(place, was, pretty(value))

    def put_block(self, name, block):
        """Write tables at the end of TOML, in the place of those that the setup wrote before."""
        was = self.replaced(self.mine("block", name))
        self.text, text = edits.put_block(self.text, block)
        value = tomllib.loads(text)[name]
        self.parts.append({"kind": "block", "path": name, "value": value, "text": text})
        self.show("at the end", was, text)


def pretty(value):
    return json.dumps(value, indent=2, ensure_ascii=False)


class Plan:
    """All changes of one run. Nothing is written before every one of them is known."""

    def __init__(self, asked):
        self.asked, self.receipt = asked, read_receipt()
        self.files, self.notes, self.clone, self.job = {}, [], clone.Clone(), False

    def file(self, path):
        """Return the one File for a path. Two paths can lead to the same one."""
        real = os.path.realpath(path)
        if real not in self.files:
            known = self.receipt["files"]
            same = (name for name, entry in known.items() if entry["real"] == real)
            name = str(path) if str(path) in known else next(same, str(path))
            file = File(Path(name), known.get(name, {}))
            if elsewhere(file):
                raise Refused(f"REFUSED: {elsewhere(file)}. Put that back, then run this again")
            self.files[real] = file
        return self.files[real]

    def code(self):
        """Return a short sum of the plan and of all that it was made from.

        The yes of the user is for this code. Another plan has another one.
        """
        files = [
            [str(file.path), str(file.real), digest(file.before), digest(file.after)]
            for file in self.files.values()
        ]
        whole = [str(mac.ROOT), self.asked, files, self.notes, self.clone, self.job]
        return digest(json.dumps(whole, default=str).encode("utf-8"))[:10]

    @property
    def changes(self):
        return [file for file in self.files.values() if file.shown]


def elsewhere(file):
    """Say so when a path leads to another file than it did when the setup wrote there."""
    was = file.entry.get("real", str(file.real))
    if was == str(file.real):
        return ""
    return f"{file.path} led to {was} when the setup wrote it, and leads to {file.real} now"


def read_receipt():
    """Return what the setup wrote before: its parts by file, and the move of the clone."""
    path = mac.config() / RECEIPT
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {"files": {}}
    except (OSError, ValueError) as error:
        raise Refused(f"REFUSED: cannot read {path}: {error}") from error


def quoted(value):
    return json.dumps(value, ensure_ascii=False)


def plan_subscriptions(plan, rows):
    """Write delegation.toml. The changes that the user decided stay in it as they are."""
    file = plan.file(mac.config() / "delegation.toml")
    held = file.toml().get("subscriptions")
    keys = ("vendor", "plan", "lead", "worker")
    wanted = [{key: row[key] for key in keys} for row in rows]
    if (
        isinstance(held, list)
        and all(isinstance(row, dict) for row in held)
        and [{key: row.get(key) for key in keys} for row in held] == wanted
    ):
        return
    old = file.mine("block", "subscriptions")
    if held is not None and (not old or file.removable(old) is None):
        raise Refused(
            f"REFUSED: {file.path} names other subscriptions, and the setup did not write them "
            "so. Change them there by hand"
        )
    tables = [
        "\n".join(["[[subscriptions]]", *(f"{key} = {quoted(row[key])}" for key in keys)])
        for row in wanted
    ]
    head = "# The subscriptions of this person, written by setup.py. No update touches this file.\n"
    file.put_block("subscriptions", head + "\n\n".join(tables) + "\n")


def plan_queue(plan, wanted):
    """Write the table [queue] of machine.toml. The projects in it belong to other programs."""
    file = plan.file(mac.machine_file())
    held = file.toml().get("queue")
    if held == wanted:
        return
    old = file.mine("block", "queue")
    if held is not None and (not old or file.removable(old) is None):
        plan.notes.append(f"{file.path} has a [queue] already. It stays as it is.")
        return
    head = "# One build queue for all projects of this Mac, written by setup.py.\n"
    rows = "".join(f"{key} = {quoted(value)}\n" for key, value in wanted.items())
    file.put_block("queue", f"{head}[queue]\n{rows}")
    try:
        shares.checked(file.toml(), file.path)
    except Refused as error:
        raise Refused(f"{error}. Check the queue and project shares before retrying") from error


def plan_worker_file(plan, folders):
    """Write the settings of a slim Claude worker, with the plugins of the user switched off."""
    slim = json.loads((mac.ROOT / "setup_kit/claude-worker.json").read_text(encoding="utf-8"))
    names = {
        name
        for folder in folders
        for name in mac.table(plan.file(folder / "settings.json").json(), "enabledPlugins")
    }
    if names:
        slim["enabledPlugins"] = dict.fromkeys(sorted(names), False)
    slim["hooks"] = mac.claude_hooks()
    file, text = plan.file(mac.config() / "claude-worker.json"), json.dumps(slim, indent=2) + "\n"
    old = file.mine("whole")
    if file.text == text:
        return file.path
    if file.before is not None and (not old or file.removable(old) is None):
        plan.notes.append(f"{file.path} is not as the setup writes it. It stays as it is.")
        return file.path
    file.show("the whole file", file.text, text)
    file.text, file.parts = text, [{"kind": "whole", "sum": digest(text.encode("utf-8"))}]
    return file.path


def codex_arguments(instances, lead):
    """Return the launch arguments of a slim Codex worker, with the servers of the user off."""
    need = checks.signed_in(mac.seat("openai", instances, lead), lead)
    if need.state == checks.MISSING:
        raise Refused(f"REFUSED: {lead}: {need.text}. Repair: {need.repair}")
    known = mac.codex_servers(instances, lead)
    if known is None:
        raise Refused(
            "REFUSED: Codex does not tell its servers (codex mcp list --json), so a slim worker "
            "cannot switch them off"
        )
    on = [name for name, live in known.items() if live and re.fullmatch(r"[\w-]+", name)]
    words = [f"mcp_servers.{name}.enabled=false" for name in sorted(on)] + CODEX_OFF.split()
    return " ".join([*(f"-c {word}" for word in words), mac.codex_hook()])


def plan_instance(plan, row, arguments):
    """Write the slim worker of one subscription into T3 Code, beside its lead."""
    file, known = plan.file(mac.t3_settings()), VENDORS[row["vendor"]]
    held = mac.table(file.json(), "providerInstances")
    lead, now = held.get(row["lead"]), held.get(row["worker"])
    if lead is None and row["lead"] != known.lead:
        raise Refused(
            f"REFUSED: T3 Code has no instance {row['lead']}. Add it first: "
            f"{checks.T3_PROVIDERS} > Add provider"
        )
    for name, one in ((row["lead"], lead), (row["worker"], now)):
        if one is not None and mac.table(held, name).get("driver") != known.lead:
            raise Refused(f"REFUSED: {name} in T3 Code is not for {known.title}")
    paths = ("binaryPath", "homePath", "shadowHomePath")
    config = {key: value for key, value in mac.table(lead, "config").items() if key in paths}
    if row["vendor"] == "anthropic":
        config["autoCompactWindow"] = COMPACT_AT
    if mac.table(held, row["lead"]).get("environment"):
        plan.notes.append(f"{row['lead']} has variables. {row['worker']} does not take them over.")
    wanted = {
        "driver": known.lead,
        "displayName": f"{known.title} worker (slim)",
        "enabled": True,
        "config": config | {"launchArgs": arguments},
    }
    path = ["providerInstances", row["worker"]]
    old = file.mine("json", path)
    if now == wanted:
        return
    if now is not None and (not old or old["value"] != now):
        plan.notes.append(f"T3 Code has a {row['worker']} already. It stays as it is.")
        return
    file.put(path, wanted, old)
    before = str(mac.table(now, "config").get("launchArgs"))
    if row["vendor"] == "openai" and mac.codex_hook() not in before:
        plan.notes.append(TRUST.format(mac.trust_command(held, row["lead"])))


def plan_no_global_hooks(plan):
    """Take out the hooks that an earlier version wrote for every session of the user."""
    for name, entry in plan.receipt["files"].items():
        file = File(Path(name), entry)
        parts = [part for part in file.parts if part.get("path") == GLOBAL_HOOK]
        if not parts or file.before is None:
            continue
        file = plan.file(Path(name))
        for part in reversed(parts):
            if file.removable(part) is not None:
                file.show("hooks.PreToolUse", file.replaced(part), "")
            elif part["value"]["hooks"][0]["command"] in mac.hook_commands(file.json()):
                plan.notes.append(f"You changed a hook of the setup in {name}, so it stays there.")


def plan_week(plan, rows, held, folder):
    """Let launchd ask Claude Code for its week, unless a status line writes it already."""
    path = job.path()
    if len(rows) > 1:
        plan.notes.append("No job for the week of Claude Code: T3 Code is asked for each of them.")
        return
    file, seat = plan.file(path), mac.seat("anthropic", held, rows[0]["lead"])
    old = file.mine("whole")
    if file.before is None:
        if job.status_line(plan.file(folder / "settings.json").json(), ours=bool(old)):
            plan.notes.append("The status line of Claude Code writes its week, so no job does.")
            return
    elif not old or file.removable(old) is None:
        plan.notes.append(f"{path} is not as the setup writes it. It stays as it is.")
        return
    if seat.variables:
        names = ", ".join(seat.variables)
        plan.notes.append(f"No job for the week of Claude Code: {names} in T3 Code can change it.")
        return
    text = job.text(mac.tool(seat.program), seat.home)
    if file.text != text:
        file.show("the whole file", file.text, text)
        file.text, file.parts = text, [{"kind": "whole", "sum": digest(text.encode("utf-8"))}]
    plan.job = bool(file.shown) or not job.loaded()


def ready():
    """Refuse when something is missing without which the setup cannot go on."""
    if (mac.ROOT / ".git").is_file():
        raise Refused(f"REFUSED: {mac.ROOT} is a worktree. Run this in the main checkout")
    if mac.tool("t3") is None:
        raise Refused(
            f"REFUSED: T3 Code is missing. Install it: {checks.T3_INSTALL}. The factory runs its "
            "threads with T3 Code. Another thread runner is not supported today"
        )
    if not mac.t3_settings().parent.is_dir():
        raise Refused("REFUSED: T3 Code never ran on this Mac. Open it once, then run this again")


def make_plan(asked):
    """Work out every change for the answers. Nothing is written."""
    plan, rows = Plan(asked), asked["subscriptions"]
    if len({row["vendor"] for row in rows}) == 1:
        plan.notes.append(ONE_VENDOR)
    plan_subscriptions(plan, rows)
    plan_queue(plan, asked["queue"])
    held = mac.table(plan.file(mac.t3_settings()).json(), "providerInstances")
    for row in rows:
        known, program = VENDORS[row["vendor"]], mac.seat(row["vendor"], held, row["lead"]).program
        if mac.tool(program) is None:
            repair = f"Install it: {known.install}"
            if program != known.tool:
                repair = f"T3 Code names {program} for {row['lead']}: {checks.T3_PROVIDERS}"
            raise Refused(f"REFUSED: {known.title} is missing. {repair}")
    homes = {(r["vendor"], mac.folder(r["vendor"], held, r["lead"])): None for r in rows}
    claude = [folder for vendor, folder in homes if vendor == "anthropic"]
    file = plan_worker_file(plan, claude) if claude else None
    for row in rows:
        if row["vendor"] == "anthropic":
            arguments = f"--strict-mcp-config --settings {shlex.quote(str(file))}"
        else:
            arguments = codex_arguments(held, row["lead"])
        plan_instance(plan, row, arguments)
    plan_no_global_hooks(plan)
    if claude:
        plan_week(plan, [row for row in rows if row["vendor"] == "anthropic"], held, claude[0])
    plan_clone(plan)
    return plan


def plan_clone(plan):
    """Put the clone on the newest release, or say why it stays."""
    here = clone.look()
    if here.release:
        return
    if here.why:
        plan.notes.append(f"The clone stays as it is: {here.why}. Later: {here.do}.")
    else:
        try:
            clone.check_projects()
            plan.clone = clone.chosen(here)
        except Refused as error:
            plan.notes.append(f"The clone stays as it is: {checkout.reason(error)}.")


def beside(path):
    """Return the place where the next text of a file waits. What a stop left there goes later."""
    return path.with_name(f".setup-{path.name}")


def prepare(path, data, mode=0o600):
    """Write the next text of a file beside it, for the user only until its rights are set."""
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    beside(path).unlink(missing_ok=True)
    how = os.O_WRONLY | os.O_CREAT | os.O_EXCL
    number = os.open(beside(path), how, 0o600)  # direct write: safe_write knows no receipt
    with os.fdopen(number, "wb") as out:  # direct write: the same
        out.write(data)
        os.fchmod(number, mode)


def write(path, data):
    """Put a file of the setup itself in its place at once. Only the user can read it."""
    prepare(path, data)
    os.replace(beside(path), path)


def write_receipt(receipt):
    write(mac.config() / RECEIPT, (json.dumps(receipt, indent=1) + "\n").encode("utf-8"))


def write_copy(file, name):
    """Keep the file as it was. It can hold keys, so nobody else gets into the folder."""
    folder = mac.config() / COPIES
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    folder.chmod(0o700)
    write(folder / name, file.before)


def same_as_read(file):
    """Refuse when another program wrote the file since it was read, or moved it."""
    now = file.path.read_bytes() if file.path.exists() else None
    if now != file.before or os.path.realpath(file.path) != str(file.real):
        raise Refused(f"REFUSED: {file.path} was changed just now, so it stays as it is")


def change(file, receipt, state, copy=""):
    """Bring one file into its next state. The list of the projects is changed under its lock."""
    if file.path != mac.machine_file():
        put_state(file, receipt, state, copy)
        return
    file.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    try:
        # Only the turn is taken here. The setup writes by itself, with its receipt.
        with safe_write.change(file.path):
            put_state(file, receipt, state, copy)
    except TimeoutError as error:
        raise Refused(f"REFUSED: {error}") from error


def put_state(file, receipt, state, copy):
    """Put the next state of a file on the disk. The receipt keeps the last one until it is there.

    Args:
        file: the file, as it was read.
        receipt: all that the setup wrote. It is on the disk before the file changes.
        state: the next state: `made`, `parts` and `sum`. Without a sum the file goes.
        copy: the name for a copy of the file as it was, or nothing.
    """
    same_as_read(file)
    name, former = str(file.path), receipt["files"].get(str(file.path))
    copies = [*file.entry.get("copies", []), *([copy] if copy else [])]
    done = None if file.state is NOTHING else file.state
    entry = {"real": str(file.real), "done": done, "copies": copies}
    receipt["files"][name] = entry | {"open": state | {"before": digest(file.before)}}
    try:
        write_receipt(receipt)
        if state["sum"]:
            mode = file.real.stat().st_mode & 0o777 if file.before is not None else 0o600
            prepare(file.real, file.after, mode)
        if copy:
            write_copy(file, copy)
        same_as_read(file)
        if state["sum"]:
            os.replace(beside(file.real), file.real)
        else:
            file.real.unlink()
    except (Refused, OSError):
        beside(file.real).unlink(missing_ok=True)
        if copy:
            (mac.config() / COPIES / copy).unlink(missing_ok=True)
        receipt["files"].pop(name)
        if former:
            receipt["files"][name] = former
        write_receipt(receipt)
        raise
    receipt["files"][name] = entry | {"done": state, "open": None}
    write_receipt(receipt)


def carry_out(plan):
    """Write each change. The clone moves after that, because the programs that run here lie in it.

    The job of launchd comes last: it starts a program in the clone at once.
    """
    for file in plan.changes:
        same_as_read(file)
    for number, file in enumerate(plan.changes):
        copy = ""
        if file.before is not None and not file.made:
            copy = f"{time.strftime('%Y%m%dT%H%M%S')}-{digest(file.before)[:8]}-{file.path.name}"
        state = {"made": file.made, "parts": file.parts, "sum": digest(file.after)}
        if file.empty:
            state = dict(NOTHING)
        try:
            change(file, plan.receipt, state, copy)
        except Refused as error:
            raise Refused(f"{error}. Files written before it: {number}. Run this again") from error
    if plan.clone.target:
        move_clone(plan)
    if plan.job:
        job.load()


def move_clone(plan):
    """Move the clone. The receipt says so first, and no more when nothing moved."""
    former = plan.receipt.get("clone")
    was = former or {"branch": plan.clone.branch, "was": plan.clone.commit}
    plan.receipt["clone"] = was | {"commit": plan.clone.target}
    write_receipt(plan.receipt)
    try:
        clone.move(plan.clone)
    except Refused as error:
        if not checks.broken_move():
            plan.receipt.pop("clone")
            if former:
                plan.receipt["clone"] = former
            write_receipt(plan.receipt)
        raise Refused(
            f"REFUSED: the files are written, and the clone is not moved: {checkout.reason(error)}"
        ) from error


def named(part):
    """Return the place of a part as the user knows it."""
    path = part.get("path", "the whole file")
    return path if isinstance(path, str) else ".".join(filter(None, path))


def take_back(file):
    """Take every part of the setup out of a file. Return the places that the user changed."""
    left = []
    for part in reversed(list(file.parts)):
        text = file.removable(part)
        if text is None:
            left.append(named(part))
        else:
            file.text = text
            file.parts.remove(part)
    return left


def undo():
    """Take back what the receipt names. Yields one line for each file, and None after a failure."""
    receipt = read_receipt()
    if not any(receipt.values()):
        yield "The setup wrote nothing here, so there is nothing to take back."
    for name, entry in reversed(list(receipt["files"].items())):
        try:
            yield undo_file(File(Path(name), entry), receipt)
        except Refused as error:
            yield f"{error}. Then run undo again."
            yield None
    if "clone" in receipt:
        try:
            yield clone.move_back(receipt["clone"])
            del receipt["clone"]
            write_receipt(receipt)
        except Refused as error:
            yield f"{error}. Then run undo again."
            yield None
    if not any(receipt.values()):
        clear()


def clear():
    """Delete the receipt and the folders of the setup, when nothing else is in them."""
    for path in (mac.config() / RECEIPT, beside(mac.config() / RECEIPT)):
        path.unlink(missing_ok=True)
    if safe_write.beside(mac.machine_file()).exists():
        # A stop left it there. Who gets the turn takes it away again.
        with safe_write.change(mac.machine_file()):
            pass
    for folder in (mac.config() / COPIES, mac.config()):
        if folder.is_dir() and not any(folder.iterdir()):
            folder.rmdir()


def leave(file):
    """Leave a file alone whose path leads elsewhere now. Refuse while a part is in one of both."""
    looked = [File(place, {}) for place in (file.path, Path(file.entry["real"]))]
    left = [
        named(part)
        for part in file.parts
        if any(one.text and one.removable(part) is not None for one in looked)
    ]
    if left:
        raise Refused(
            f"REFUSED: {elsewhere(file)}. Both stay as they are. Put that back, or take out by "
            f"hand: {'; '.join(left)}"
        )
    return "leads to another file now, and nothing of the setup is left"


def undo_file(file, receipt):
    """Take the setup out of one file and delete its copies. Returns what happened."""
    beside(Path(file.entry["real"])).unlink(missing_ok=True)
    if file.path == job.path() and not elsewhere(file) and not file.text_of_user():
        job.unload()
    if elsewhere(file):
        said = leave(file)
    elif file.before is None:
        said = "is gone already"
    else:
        said = take_file_back(file, receipt)
    for name in file.entry["copies"]:
        copy = mac.config() / COPIES / name
        beside(copy).unlink(missing_ok=True)
        copy.unlink(missing_ok=True)
    del receipt["files"][str(file.path)]
    write_receipt(receipt)
    return f"{file.path} {said}."


def take_file_back(file, receipt):
    """Write one file without the parts of the setup, and say what happened."""
    left = take_back(file)
    said = "stays as it is"
    if file.empty or file.changed:
        total = None if file.empty else digest(file.after)
        change(file, receipt, {"made": False, "parts": [], "sum": total})
        said = "is without the parts of the setup"
    if file.empty:
        said = "is deleted, because the setup made it and nothing else is in it"
    if left:
        said += f". You changed this part, so it stays: {'; '.join(left)}"
    return said
