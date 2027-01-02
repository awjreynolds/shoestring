"""What the factory needs on this Mac, one Need for each. Nothing here changes anything."""

import contextlib
import functools
import json
import os
import platform
import re
import shlex
import shutil
import signal
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import NamedTuple

from disk import FREE_GIB as DISK
from setup_kit import clone, job, mac
from setup_kit.mac import GIGABYTE, VENDORS, ask, facts

OK, MISSING, UNKNOWN = "ok", "missing", "cannot tell"
MACOS, PYTHON = 13, (3, 13)
MEMORY = 16
# The version of T3 Code whose commands and settings this setup was written for.
T3 = (0, 1, 18)
ANSWERS = "python3 -B setup.py apply --answers FILE, see setup.md"
T3_INSTALL = (
    "brew install --cask t3-code, or https://t3.codes/download. "
    "The app is there: Settings > About > t3 command"
)
T3_PROVIDERS = "T3 Code > Settings > Providers"
# This one drives the apps of the user, so no worker may have it.
DRIVES = "cua_repl"


class Need(NamedTuple):
    """One thing that the factory needs, whether it is there, and what repairs it."""

    name: str
    state: str
    text: str
    repair: str = ""


def numbers(text):
    """Return the first version in a text as numbers."""
    found = re.search(r"\d+(?:\.\d+)+", text)
    return tuple(int(part) for part in found[0].split(".")) if found else ()


def dotted(version):
    return ".".join(map(str, version))


def system():
    version = numbers(ask("sw_vers", "-productVersion").text)
    if not version:
        return Need("macOS", MISSING, f"this is {platform.system()}", "the factory needs a Mac")
    if version[0] < MACOS:
        text = f"{dotted(version)}, and the tools need {MACOS}"
        return Need("macOS", MISSING, text, "System Settings > General > Software Update")
    return Need("macOS", OK, dotted(version))


def memory():
    answer = ask("sysctl", "-n", "hw.memsize")
    if not answer.text.isdigit():
        return Need("memory", UNKNOWN, "sysctl does not say it", "sysctl -n hw.memsize")
    size = int(answer.text)
    slots, job = mac.proposal(size)
    text = f"{size // GIGABYTE} GB. Proposal: {slots} build slots, {job} GB for a job"
    if size < MEMORY * GIGABYTE:
        text += f". Nobody tried less than {MEMORY} GB"
    return Need("memory", OK, text)


def disk(free=None):
    free = (shutil.disk_usage(Path.home()).free if free is None else free) // GIGABYTE
    if free < DISK:
        text = f"{free} GB free. Worktrees and builds want {DISK}"
        return Need("disk", MISSING, text, "System Settings > General > Storage")
    return Need("disk", OK, f"{free} GB free")


def python(version=sys.version_info):
    said = dotted(version[:3])
    if tuple(version[:2]) < PYTHON:
        text = f"{said}, and the factory needs {dotted(PYTHON)}"
        repair = "brew install python3, or https://www.python.org/downloads/macos/"
        return Need("Python", MISSING, text, repair)
    return Need("Python", OK, said)


def git():
    """Look for the developer tools first: without them Apple's git opens a window."""
    repair = "xcode-select --install"
    if mac.tool("git") == "/usr/bin/git" and ask("xcode-select", "-p").code != 0:
        return Need("git", MISSING, "Apple's command line tools are not installed", repair)
    answer = ask("git", "--version")
    if answer.absent:
        return Need("git", MISSING, "not installed", repair)
    if answer.code != 0:
        return Need("git", UNKNOWN, "it does not answer", "git --version")
    return Need("git", OK, dotted(numbers(answer.text)))


def broken_move():
    """Say what stands when a move of this clone broke off, or nothing."""
    try:
        import checkout
    except ImportError:
        return ""  # This Python is too old, and its own need says so.
    try:
        checkout.no_open_move()
    except checkout.Refused as error:
        return checkout.reason(error)
    return ""


def releases():
    """Say whether an update can reach this clone."""
    name, git_need = "the factory follows releases", git()
    if git_need.state != OK:
        return Need(name, UNKNOWN, "it needs git", git_need.repair)
    if broken := broken_move():
        return Need(name, MISSING, broken, "python3 -B checkout.py finish")
    here = clone.look()
    if here.silent:
        return Need(name, UNKNOWN, here.why, here.do)
    if here.release:
        return Need(name, OK, here.release)
    where = f"on the branch {here.branch}" if here.branch else "on no release"
    if here.why:
        return Need(name, MISSING, f"no update reaches it: {here.why}", here.do)
    return Need(name, MISSING, f"{where}. The newest is {here.newest}", ANSWERS)


def github():
    words = ["gh", "auth", "status", "--active", "--hostname", "github.com", "--json", "hosts"]
    answer = ask(*words)
    if answer.absent:
        return Need("gh", MISSING, "not installed", "brew install gh, or https://cli.github.com")
    hosts = mac.table(facts(answer), "hosts")
    if answer.code != 0 or not isinstance(facts(answer), dict):
        text = "it does not answer, or is too old to say it in JSON"
        return Need("gh", UNKNOWN, text, "gh auth status, brew upgrade gh")
    states = [row.get("state") for row in hosts.get("github.com") or []]
    if not states:
        return Need("gh", MISSING, "nobody is signed in", "gh auth login")
    if states != ["success"]:
        return Need("gh", UNKNOWN, "the sign-in cannot be tested now", "gh auth status")
    return Need("gh", OK, "signed in to github.com")


def t3(usage):
    answer = ask("t3", "--version")
    if answer.absent:
        text = "no t3 command. No other thread runner is supported today"
        return Need("T3 Code", MISSING, text, T3_INSTALL)
    version = numbers(answer.text)
    if answer.code != 0 or not version:
        return Need("T3 Code", UNKNOWN, "it does not tell its version", "t3 --version")
    if usage.code != 0:
        text = f"{dotted(version)} is installed and does not answer"
        return Need("T3 Code", UNKNOWN, text, "open T3 Code, then: t3 usage limits")
    if version < T3:
        text = f"{dotted(version)} answers. This setup knows {dotted(T3)} and later"
        return Need("T3 Code", UNKNOWN, text, "t3 update")
    return Need("T3 Code", OK, f"{dotted(version)} answers")


def signed_in(seat, name):
    """Look at the sign-in of one instance: with its own program and its own home."""
    known = VENDORS[seat.vendor]
    status = {"anthropic": "auth status --json", "openai": "login status"}[seat.vendor]
    plan = {"anthropic": "Claude", "openai": "ChatGPT"}[seat.vendor]
    answer = seat.ask(*status.split())
    if answer.absent:
        if seat.program == known.tool:
            return Need(name, MISSING, "not installed", known.install)
        return Need(name, MISSING, f"there is no program {seat.program}", T3_PROVIDERS)
    if seat.variables:
        names = ", ".join(seat.variables)
        text = f"unknown: {names} in T3 Code can change the sign-in"
        repair = (
            f"to try again alone does not help. Take {names} out of this instance in "
            f"{T3_PROVIDERS}, then check: {seat.command(status)}"
        )
        return Need(name, UNKNOWN, text, repair)
    said = {"anthropic": claude, "openai": codex}[seat.vendor](answer)
    if said is None:
        repair = f"{seat.command(status)}, and try again when it answers"
        return Need(name, UNKNOWN, "unknown: it does not answer", repair)
    if said == "":
        return Need(name, MISSING, "nobody is signed in", seat.command(known.sign_in))
    if said != "subscription":
        text = "signed in, and it names no subscription"
        repair = (
            f"{seat.command(known.sign_in)}, choose the sign-in with {plan}, then check: "
            f"{seat.command(status)}"
        )
        return Need(name, UNKNOWN, text, repair)
    return Need(name, OK, "signed in with a subscription")


def claude(answer):
    """Return `subscription`, another kind of sign-in, an empty text for none, or None."""
    said = facts(answer)
    if not isinstance(said, dict) or "loggedIn" not in said:
        return None
    if not said["loggedIn"]:
        return ""
    return "subscription" if said.get("subscriptionType") else "other"


def codex(answer):
    """Return the same for the text of Codex."""
    if "not logged in" in answer.text.lower():
        return ""
    if answer.code != 0:
        return None
    return "subscription" if "ChatGPT" in answer.text else "other"


def ways(rows, held):
    """Return each different way in which T3 Code starts a program, with its instances.

    An instance that T3 Code does not have yet is left out, apart from the usual lead.
    """
    found = {}
    for row in rows:
        for name in (row["lead"], row["worker"]):
            if name in held or name == VENDORS[row["vendor"]].lead:
                found.setdefault(mac.seat(row["vendor"], held, name), []).append(name)
    return found


def seats(rows, held):
    """Return each of these ways with the name of its need."""
    found = ways(rows, held)
    vendors = [seat.vendor for seat in found]
    for seat, names in found.items():
        title = VENDORS[seat.vendor].title
        yield seat, title if vendors.count(seat.vendor) == 1 else f"{title} of {', '.join(names)}"


def subscriptions():
    """Return the subscriptions in delegation.toml and its fault. No file is no fault."""
    file = mac.config() / "delegation.toml"
    if not file.exists():
        return [], ""
    try:
        import tomllib

        rows = tomllib.loads(file.read_text(encoding="utf-8")).get("subscriptions", [])
        good = [{key: row[key] for key in ("vendor", "lead", "worker")} for row in rows]
        if all(row["vendor"] in VENDORS for row in good):
            return good, ""
        return [], "it names a vendor that the factory does not know"
    except ImportError:
        return [], "this Python is too old to read it"
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as error:
        return [], f"{type(error).__name__}: {error}"


def chosen(rows, fault, vendor):
    name = "subscriptions"
    if fault:
        return Need(name, UNKNOWN, f"delegation.toml: {fault}", f"repair {mac.config()}")
    if not rows:
        if not vendor:
            return Need(
                name,
                MISSING,
                "Ask first: Claude, ChatGPT or both?",
                "python3 -B setup.py check --vendor VENDOR (anthropic, openai or both)",
            )
        if vendor in VENDORS:
            other = next(v.title for key, v in VENDORS.items() if key != vendor)
            extra = " and weekly job" if vendor == "openai" else ""
            text = f"{other} install, sign-in, worker, hook, gauge{extra} optional"
        else:
            text = "both vendors selected, save the subscriptions"
        return Need(name, MISSING, text, ANSWERS)
    text = ", ".join(VENDORS[row["vendor"]].title for row in rows)
    if len({row["vendor"] for row in rows}) == 1:
        text += ". One vendor: no second company reviews, and no backup when the week is used up"
    return Need(name, OK, text)


def instances(row, found):
    """Look at the two instances of one subscription in T3 Code."""
    name = f"T3 instances {row['lead']}, {row['worker']}"
    known = VENDORS[row["vendor"]]
    if isinstance(found, str):
        return Need(name, UNKNOWN, f"the settings of T3 Code are broken: {found}", "t3 doctor")
    held = mac.table(found, "providerInstances")
    # T3 Code has the instance with the name of the driver also without an entry.
    lead = held.get(row["lead"], {"driver": known.lead} if row["lead"] == known.lead else None)
    worker = held.get(row["worker"])
    for title, one in ((row["lead"], lead), (row["worker"], worker)):
        if one is None:
            repair = ANSWERS if one is worker else f"{T3_PROVIDERS} > Add provider"
            return Need(name, MISSING, f"there is no {title}", repair)
        if not isinstance(one, dict) or one.get("driver") != known.lead:
            return Need(name, MISSING, f"{title} is not for {known.title}", T3_PROVIDERS)
        if one.get("enabled") is False:
            return Need(name, MISSING, f"{title} is switched off", T3_PROVIDERS)
    fault = servers(held, row["worker"]) if row["vendor"] == "openai" else None
    return Need(name, MISSING, *fault) if fault else Need(name, OK, "both are there")


def servers(held, worker):
    """Say what is wrong with the servers of a worker of Codex and what repairs it, or None."""
    listed = mac.codex_servers(held, worker)
    if listed is None:
        return None
    off = mac.switched_off(mac.table(held[worker], "config").get("launchArgs"))
    if gone := [one for one in off if one not in listed]:
        text = f"Codex cannot start: {worker} switches off {gone[0]}, which is not in its settings"
        return text, f"take it out of {T3_PROVIDERS} > Launch arguments"
    if listed.get(DRIVES) and DRIVES not in off:
        words = f"-c mcp_servers.{DRIVES}.enabled=false"
        text = f"{worker} does not switch off the server {DRIVES}"
        return text, f"{T3_PROVIDERS} > Launch arguments, add: {words}"
    return None


def readings(rows, usage):
    """Return what the gauge itself reads of each subscription now, by its lead. None: too old.

    T3 Code is asked once for the whole check, so the gauge gets that answer.
    """
    if sys.version_info[:2] < PYTHON:
        return None
    fuel, policy = mac.delegation("fuel"), mac.delegation("policy")

    def accounts():
        said = facts(usage.result()) if usage.result().code == 0 else None
        if not isinstance(mac.table({"said": said}, "said").get("accounts"), list):
            raise fuel.Unreadable("T3 Code gives no use")
        return said["accounts"]

    keys = policy.Subscription._fields
    known = [policy.Subscription(**{key: row.get(key, "") for key in keys}) for row in rows]
    return fuel.readings(known, Path.home(), accounts)


def gauge(row, name, read):
    """Say whether the gauge knows what is left of the week of one subscription."""
    if read.result() is None:
        return Need(name, UNKNOWN, "this Python is too old to ask it", "see Python")
    fuel, found = mac.delegation("fuel"), read.result()[row["lead"]]
    if found.tank:
        now = time.time()
        text = f"{fuel.current(found.tank, now).left:.0f}% of the week left"
        if found.read_at:
            text += f", read {(now - found.read_at) / 3600:.0f} h ago"
        return Need(name, OK, text)
    why, _, repair = found.why.partition(". To do: ")
    if why.startswith(fuel.SHARED):
        repair = f"use {row['lead']} once in T3 Code, {T3_PROVIDERS} > Show in Usage"
    return Need(name, UNKNOWN, why, repair or f"open a session of {VENDORS[row['vendor']].title}")


def week(folder):
    """Look at what writes the week of Claude Code: a status line, or the job of launchd."""
    name = "week of Claude Code"
    try:
        held = job.read()
        writer = job.status_line(mac.settings(folder / "settings.json"), ours=False)
    except ValueError as error:
        return Need(name, UNKNOWN, f"a file is broken: {error}", "repair that file")
    if not held:
        if writer:
            return Need(name, OK, "the status line writes it")
        return Need(name, MISSING, "nothing writes it while no terminal is open", ANSWERS)
    program = Path(held["ProgramArguments"][2])
    if not os.access(program, os.R_OK):
        text = f"launchd starts {program}, which is gone or cannot be read"
        return Need(name, MISSING, text, ANSWERS)
    live = job.loaded()
    if live is None:
        return Need(name, UNKNOWN, "launchd does not answer", f"launchctl print {job.target()}")
    if not live:
        return Need(name, MISSING, "launchd does not run its job", ANSWERS)
    age = job.age()
    if age is None or age > job.OLD_SECONDS:
        text = "its job wrote nothing yet" if age is None else f"last read {age / 3600:.0f} h ago"
        return Need(name, MISSING, text, f"see why: {shlex.join(held['ProgramArguments'])}")
    return Need(name, OK, "a job of launchd writes it every 10 minutes")


def end(server):
    """End a program that this check started, with the programs that it started itself."""
    with contextlib.suppress(ProcessLookupError, PermissionError):
        os.killpg(server.pid, signal.SIGKILL)


def state(row):
    """Return the trust of a hook in the list of Codex, or why it guards nothing."""
    if not row["enabled"] or row["eventName"] != "preToolUse":
        return "off"
    if row.get("async"):
        return "async"
    return row["trustStatus"] if mac.covers_bash(row["matcher"]) else "matcher"


def trust(folder, command, program, arguments):
    """Return what Codex says about a hook of a worker, such as trusted or untrusted, or nothing.

    It is "off" when the user switched the hook off, "async" when Codex does not wait for it, and
    "matcher" when it does not look at shell commands.

    Codex gets the launch arguments of the worker, because the hook is one of them.
    """
    path = mac.tool(program)
    if not path:
        return ""
    client = {"clientInfo": {"name": "factory-setup", "version": "1"}}
    asked = [
        {"id": 1, "method": "initialize", "params": client},
        {"method": "initialized"},
        {"id": 2, "method": "hooks/list", "params": {"cwds": [str(Path.home())]}},
    ]
    quiet = {"stderr": subprocess.DEVNULL, "text": True, "errors": "replace"}
    server = subprocess.Popen(
        [path, "app-server", *shlex.split(arguments)],
        env={**os.environ, "CODEX_HOME": str(folder)},
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        start_new_session=True,
        **quiet,
    )
    clock = threading.Timer(mac.SECONDS, end, [server])
    clock.start()
    try:
        server.stdin.write("".join(json.dumps(one) + "\n" for one in asked))
        server.stdin.flush()
        for line in server.stdout:
            said = json.loads(line)
            if said.get("id") == 2:
                rows = [row for entry in said["result"]["data"] for row in entry["hooks"]]
                return next((state(row) for row in rows if row.get("command") == command), "")
    except (OSError, ValueError, KeyError, TypeError):
        return ""
    finally:
        clock.cancel()
        end(server)
        server.communicate()
    return ""


def guarded(row, name, held):
    """Look at the hook that calls the guard in the worker of one subscription."""
    vendor, worker = row["vendor"], row["worker"]
    arguments = str(mac.table(held.get(worker), "config").get("launchArgs") or "")
    try:
        command = mac.worker_hook(vendor, arguments)
        called = mac.guard_file(command) if command else None
    except ValueError as error:
        return Need(name, UNKNOWN, f"the settings of {worker} are broken: {error}", ANSWERS)
    if not called:
        text = f"no hook of {worker} calls it before each shell command"
        return Need(name, MISSING, text, ANSWERS)
    if not called.exists():
        return Need(name, MISSING, f"the hook calls {called}, which is gone", ANSWERS)
    if not os.access(called, os.R_OK):
        text = f"{called} cannot be read, so it guards nothing"
        return Need(name, MISSING, text, f"chmod u+r {shlex.quote(str(called))}")
    if vendor == "anthropic":
        return Need(name, OK, "the hook calls it")
    program = mac.seat(vendor, held, worker).program
    said = trust(mac.folder(vendor, held, worker), command, program, arguments)
    repair = f"{mac.trust_command(held, worker)}, then type /hooks and trust it"
    if said in ("untrusted", "modified"):
        return Need(name, MISSING, "Codex skips it until you trust it", repair)
    if said == "off":
        repair = f"{mac.trust_command(held, worker)}, then type /hooks and switch it on"
        return Need(name, MISSING, "the hook is switched off in Codex", repair)
    place = f"{T3_PROVIDERS} > Launch arguments of {worker}, hooks.PreToolUse"
    if said == "async":
        text = "Codex does not wait for the hook, so it refuses nothing"
        return Need(name, MISSING, text, f"{place}: take async out")
    if said == "matcher":
        repair = f'{place}: matcher="Bash"'
        return Need(name, MISSING, "the matcher of the hook leaves shell commands out", repair)
    if said != "trusted":
        return Need(name, UNKNOWN, "Codex does not say whether it trusts it", repair)
    return Need(name, OK, "the hook calls it")


def alarm():
    """Ask the queue whether the alarm still watches this machine."""
    name, file, program = "memory alarm", mac.machine_file(), mac.ROOT / "machine/watch-memory.py"
    if not file.exists():
        return Need(name, MISSING, f"there is no {file}", ANSWERS)
    if sys.version_info[:2] < PYTHON:
        return Need(name, UNKNOWN, "this Python is too old", python().repair)
    from machine import shares

    try:
        watch = shares.Alarm(file, shares.read(file))
        fault = watch.fault()
    except (shares.Refused, OSError, ValueError) as error:
        return Need(name, UNKNOWN, str(error), f"repair {file}")
    if fault:
        return Need(name, MISSING, fault, f"python3 -B {program} start")
    return Need(name, OK, "it runs")


def all_needs(vendor=None):
    """Return every Need in a fixed order. The programs are asked side by side."""
    rows, fault = subscriptions()
    if not rows and not vendor and not fault:
        return [chosen(rows, fault, vendor)]
    known = [{"vendor": key, "lead": v.lead, "worker": v.worker} for key, v in VENDORS.items()]
    if vendor in VENDORS:
        known = [row for row in known if row["vendor"] == vendor]
    looked = rows or known
    try:
        found = mac.settings(mac.t3_settings())
    except ValueError as error:
        found = str(error)
    held = mac.table(found, "providerInstances")
    with ThreadPoolExecutor() as pool:
        usage = pool.submit(ask, "t3", "usage", "limits")
        read = pool.submit(readings, looked, usage)
        looks = [system, memory, disk, python, git, releases, github, lambda: t3(usage.result())]
        looks += [functools.partial(signed_in, *one) for one in seats(looked, held)]
        looks.append(functools.partial(chosen, rows, fault, vendor))
        looks += [functools.partial(instances, row, found) for row in looked]
        vendor_of = [row["vendor"] for row in looked]
        for row in looked:
            alone = vendor_of.count(row["vendor"]) == 1
            title = VENDORS[row["vendor"]].title if alone else row["lead"]
            looks.append(functools.partial(gauge, row, f"gauge of {title}", read))
            looks.append(functools.partial(guarded, row, f"worker guard of {title}", held))
        if vendor_of.count("anthropic") == 1:
            lead = looked[vendor_of.index("anthropic")]["lead"]
            looks.append(functools.partial(week, mac.folder("anthropic", held, lead)))
        looks.append(alarm)
        return [look.result() for look in [pool.submit(look) for look in looks]]
