"""The guard, a hook of Claude Code before each shell command.

usage: python3 fuel_guard.py [--logs FOLDER]
It refuses a `t3 thread start` against the gauge and the policy, and a `t3 thread send` to a thread
whose cache is gone. A start, or a `t3 thread configure` that names a model, must name its effort.
The project of a start is that of its folder, for the project that goes first.
FUEL_REASON='the order of the user' in front of the command passes it, except for a missing effort.
FOLDER keeps refusals.log and fuel-overrides.log. Without it they lie beside the local file.
"""

import argparse
import json
import os
import re
import subprocess
import sys
import time
from datetime import datetime
from itertools import pairwise
from pathlib import Path
from typing import NamedTuple

import fuel
import policy
import priority
from policy import VENDORS
from shell_words import flat, steps

import safe_write

REASON = "FUEL_REASON="
ASSIGNMENT = re.compile(r"[A-Za-z_]\w*\+?=")
UNNAMED = "name the effort: "
COLD_MINUTES = 50
ENDED = {"completed", "failed", "interrupted", "idle"}
# What a worker does. A lead or a research starts only on an order of the user.
WORKER = ("coding", "small", "hard", "hard proof", "security", "review", "risky review")


class Start(NamedTuple):
    """One asked start: the subscription, model and effort, and the title in small letters."""

    who: policy.Subscription
    model: str
    effort: str
    title: str

    @property
    def pair(self):
        return self.model, self.effort

    @property
    def name(self):
        return VENDORS[self.who.vendor].name

    def names(self, label):
        return re.search(rf"\b{label}\b", self.title) is not None

    def at(self, candidate):
        """Return how T3 is told the effort of a candidate."""
        return f"{VENDORS[self.who.vendor].option}={candidate.effort}"


# The options of `t3 thread start` that take no value.
FLAGS = {"--generate-title", "--wait", "--json"}


def commands(command, folder):
    """Return each simple command without its assignments, with its reason and its folder."""
    outside = []
    for step in steps(command):
        if step == "open":
            outside.append(folder)
        elif step == "close" and outside:
            folder = outside.pop()
        words, reason = [flat(word) for word in step] if isinstance(step, list) else [], ""
        while words and ASSIGNMENT.match(words[0]):
            word = words.pop(0)
            reason = word.removeprefix(REASON) if word.startswith(REASON) else reason
        if words[:1] == ["cd"] and len(words) > 1:
            folder = os.path.join(folder, os.path.expanduser(words[-1]))
        yield words, reason, folder


def unvalued(words):
    """Return the words that are not the value of an option."""
    value = False
    for word in words:
        if not value:
            yield word
        value = not value and word.startswith("--") and "=" not in word and word not in FLAGS


def orders(command, verb, folder="."):
    """Return each `t3 thread VERB` that the shell would run: its words, reason and folder."""
    return [
        (words[3:], reason, place)
        for words, reason, place in commands(command, folder)
        if words[:3] == ["t3", "thread", verb] and not {"--help", "-h"} & set(unvalued(words[3:]))
    ]


def values(words, name):
    """Return the value of each option with this name."""
    for word, after in pairwise([*words, ""]):
        flag, joined, value = word.partition("=")
        if flag == f"--{name}":
            yield value if joined else after


def option(words, name):
    """Return the value of the first option with this name, or an empty string."""
    return next(values(words, name), "")


def named_effort(words, name):
    """Return the level that the options give under this name, or an empty string."""
    levels = dict(one.partition("=")[::2] for one in values(words, "option"))
    return levels.get(name, "").strip()


def vendor_of(words, machine):
    """Return the vendor by the provider, else by the model, or None when neither is known."""
    if not machine:
        return None
    provider = option(words, "provider")
    for one in machine.subscriptions:
        if provider in (one.lead, one.worker):
            return one.vendor
    return machine.policy.models.get(option(words, "model"), {}).get("vendor")


def effort_refusal(words, machine):
    """Refuse an order without an effort, which would take the default of the session."""
    vendor = vendor_of(words, machine)
    names = [VENDORS[one].option for one in ([vendor] if vendor in VENDORS else VENDORS)]
    if any(named_effort(words, name) for name in names):
        return ""
    other = "" if len(names) == 1 else f" (for Codex {names[1]}=LEVEL)"
    return f"{UNNAMED}--option {names[0]}=LEVEL{other}"


def models(machine, vendor):
    """Return the models that a worker of this vendor may have, without a repetition."""
    found = (machine.candidate(work, vendor) for work in WORKER)
    return tuple(dict.fromkeys(one.model for one in found if one))


def named_work(start):
    """Return the kind of work that the title names and that has one fixed model and effort."""
    if start.names("review"):
        return "risky review" if start.names("risky") else "review"
    if start.names("hard proof"):
        return "hard proof"
    return ""


def fixed_refusal(start, work, machine):
    """Judge a start whose title names its kind of work."""
    wanted = machine.candidate(work, start.who.vendor)
    if wanted and start.pair == wanted.pair:
        return ""
    if not wanted:
        return f"{start.name} has no model for a {work}"
    if refused := small_refusal(start, machine):
        return refused
    said = f"a {work} by {start.name} runs on {wanted.model} at {start.at(wanted)}"
    return said + ("; Risky in the title means a risky review" if "review" in work else "")


def always(start, machine):
    """Return whether this start is right whoever builds: security, or hard work at its lead."""
    security = machine.candidate("security", start.who.vendor)
    if start.names("security") and security and start.pair == security.pair:
        return True
    hard = machine.candidates("hard")
    return bool(hard) and hard[0].vendor == start.who.vendor and start.pair == hard[0].pair


def is_small(start, machine):
    small = machine.candidate("small", start.who.vendor)
    named = start.names("small") and not (start.names("security") or start.names("review"))
    return bool(small) and named and start.pair == small.pair


def small_refusal(start, machine):
    """Refuse a model that is there for small work only, when the work is not small."""
    vendor = start.who.vendor
    others = [machine.candidate(work, vendor) for work in ("coding", "hard")]
    small = machine.candidate("small", vendor)
    if not small or start.model != small.model or is_small(start, machine):
        return ""
    if start.model in [one.model for one in others if one]:
        return ""
    short = machine.policy.name(small.model).split()[0]
    return (
        f"{short} takes only small work with an automatic check, at {start.at(small)}, "
        "with Small in the title"
    )


def idle_refusal(start, now_plan, machine):
    """Refuse a start on a subscription that does not build now."""
    labels = {one.lead: machine.label(one) for one in machine.subscriptions}
    builds, own = labels.get(now_plan["build"], "nobody"), labels[start.who.lead]
    hard = machine.candidates("hard")
    if hard and hard[0].vendor == start.who.vendor:
        takes = f"takes only hard, security and review work, at {start.at(hard[0])}"
        return f"{builds} builds now; {own} {takes}"
    return f"{own} only reviews now, {builds} builds"


def builder_refusal(start, now_plan, machine):
    """Judge the model and the effort on the subscription that builds now."""
    coding, hard = (machine.candidate(work, start.who.vendor) for work in ("coding", "hard"))
    if hard and start.pair == hard.pair:
        return ""
    if hard and now_plan["states"][start.who.lead] == "burn":
        return f"the {start.name} week burns down now: use {hard.model} at {start.at(hard)}"
    if start.pair == coding.pair or is_small(start, machine):
        return ""
    more = f", or {hard.model} at {start.at(hard)} for hard work" if hard else ""
    return f"{start.name} builds at {start.at(coding)} with {coding.model}{more}"


def open_refusal(start, now_plan, machine):
    """Judge coding, small, hard and security work, which depends on who builds now."""
    if always(start, machine):
        return ""
    if refused := small_refusal(start, machine):
        return refused
    if now_plan["build"] != start.who.lead:
        return idle_refusal(start, now_plan, machine)
    return builder_refusal(start, now_plan, machine)


def refusal(words, now_plan, machine):
    """Return why this start is against the plan, or an empty string."""
    workers = {one.worker: one for one in machine.subscriptions}
    known = {name: models(machine, one.vendor) for name, one in workers.items()}
    provider, model = option(words, "provider"), option(words, "model")
    if provider not in workers or model not in known[provider]:
        return f"name a provider with its model: {known}"
    who = workers[provider]
    if unnamed := effort_refusal(words, machine):
        return unnamed
    if waiting := now_plan.get("waiting", {}).get(who.lead):
        return waiting
    if now_plan["states"][who.lead] == "reserve":
        return f"{provider} is at its reserve, which is for the user and running threads"
    if now_plan["states"][who.lead] == "unknown":
        return f"the week of {provider} cannot be read, so it takes no new thread"
    effort = named_effort(words, VENDORS[who.vendor].option)
    if machine.missing(who.vendor, model, effort):
        return f"{model} at {effort} is no longer offered. Hold this work and ask the user"
    start = Start(who, model, effort, option(words, "title").lower())
    if start.names("security") and not machine.candidate("security", who.vendor):
        able = [VENDORS[one.vendor].name for one in machine.candidates("security")]
        stay = f"stay on {' or '.join(able)}" if able else "have no model here"
        return f"security tests {stay}; else ask the user"
    work = named_work(start)
    if work == "hard proof" and now_plan["states"][who.lead] == "save":
        hard = machine.candidates("hard")
        if not hard or hard[0].vendor != who.vendor:
            return idle_refusal(start, now_plan, machine)
    if work:
        return fixed_refusal(start, work, machine)
    return open_refusal(start, now_plan, machine)


def check(command, plan_for, machine, folder="."):
    """Return the refusals of all starts in one command, and the reasons given to pass.

    Args:
        command: The shell command.
        plan_for: Returns the plan of the gauge for a start in a folder.
        machine: The table that holds here.
        folder: Where the command runs.
    """
    refusals, reasons = [], []
    for words, reason, place in orders(command, "start", folder):
        project = next((word for word in unvalued(words) if not word.startswith("--")), "")
        if reason:
            reasons.append(reason)
            found = effort_refusal(words, machine)
        else:
            found = refusal(
                words, plan_for(os.path.join(place, os.path.expanduser(project))), machine
            )
        if found:
            refusals.append(found)
    return refusals, reasons


def show(thread):
    """Return what T3 knows about a thread, or None when it does not know it."""
    run = subprocess.run(
        ["t3", "thread", "show", thread, "--messages", "1", "--json"],
        capture_output=True, text=True, timeout=15, check=False,
    )  # fmt: skip
    return json.loads(run.stdout)["thread"] if run.returncode == 0 else None


def cold(command, now, look=show):
    """Return why messages would wake a thread whose cache is gone, and the reasons to pass."""
    refusals, reasons = [], []
    for words, reason, _ in orders(command, "send"):
        if reason:
            reasons.append(reason)
            continue
        name = words[0] if words else ""
        thread = look(name)
        if thread is None:
            unknown = name or "this thread"
            refusals.append(f"T3 does not know {unknown}: write the thread id itself")
        elif thread["status"] in ENDED:
            idle = (now - datetime.fromisoformat(thread["updatedAt"]).timestamp()) / 60
            if idle > COLD_MINUTES:
                refusals.append(
                    f"{thread['title']} ended {idle:.0f} minutes ago and its cache is gone: "
                    "start a fresh thread from its report and branch"
                )
    return refusals, reasons


def judged_starts(command, starts, folder):
    """Judge the starts by the gauge. A gauge without an answer refuses each start without order."""
    machine = None
    try:
        machine = policy.machine()
        read = fuel.readings(machine.subscriptions, Path.home())
        now = time.time()

        def plan_for(place):
            return fuel.plan(machine, read, now, priority.before(place))

        return check(command, plan_for, machine, folder)
    except (OSError, ValueError, KeyError, SystemExit) as error:
        reasons = [reason for _, reason, _ in starts if reason]
        why = str(error).removeprefix("REFUSED: ")
        bare = len(reasons) < len(starts)
        found = [f"the fuel gauge gives no plan ({why})"] if bare else []
        unnamed = (effort_refusal(words, machine) for words, reason, _ in starts if reason)
        return found + [one for one in unnamed if one], reasons


def judged_changes(command):
    """Judge each `t3 thread configure` that names a model."""
    changes = [
        (words, reason)
        for words, reason, _ in orders(command, "configure")
        if next(values(words, "model"), None) is not None
    ]
    if not changes:
        return [], []
    try:
        machine = policy.machine()
    except (OSError, ValueError, KeyError, SystemExit):
        machine = None
    found = (effort_refusal(words, machine) for words, _ in changes)
    return [one for one in found if one], [reason for _, reason in changes if reason]


def judged_messages(command):
    try:
        return cold(command, time.time())
    except (OSError, ValueError, KeyError, subprocess.TimeoutExpired) as error:
        return [f"T3 gives no answer about the thread ({error!r})"], []


def note(file, line):
    """Add one line to a log. A log that cannot be written changes no decision."""
    try:
        file.parent.mkdir(parents=True, exist_ok=True)
        safe_write.append(file, line)
    except OSError as error:
        print(f"{file} cannot be written: {error}", file=sys.stderr)


def refused_text(found):
    """Say what was refused. A missing effort gets no advice to override, as nothing passes it."""
    said = f"Refused by fuel_guard.py: {'; '.join(found)}. Rules: {policy.HERE / 'README.md'}."
    if all(one.startswith(UNNAMED) for one in found):
        return said
    advice = "FUEL_REASON='<their order>' t3 thread ..."
    return f"{said} Only when the user ordered something else: {advice}"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--logs", type=Path, default=policy.local_file().parent)
    logs = parser.parse_args().logs
    asked = json.load(sys.stdin)
    command = asked.get("tool_input", {}).get("command", "")
    starts, folder = orders(command, "start"), asked.get("cwd") or "."
    if not starts and not orders(command, "send") and not orders(command, "configure"):
        return 0
    refusals, reasons = judged_starts(command, starts, folder) if starts else ([], [])
    changed, ordered = judged_changes(command)
    asleep, allowed = judged_messages(command)
    stamp = time.strftime("%Y-%m-%d %H:%M:%S UTC", time.gmtime())
    if refusals or changed or asleep:
        print(refused_text(refusals + changed + asleep), file=sys.stderr)
        broken = {"thread start": refusals, "thread configure": changed, "cold thread": asleep}
        for rule in [name for name, found in broken.items() if found]:
            row = (stamp, "refused", "fuel_guard", rule, asked.get("cwd") or "-")
            note(logs / "refusals.log", "\t".join(" ".join(word.split()) for word in row))
        return 2
    for reason in reasons + ordered + allowed:
        minute = f"{stamp[:16]} UTC"
        note(logs / "fuel-overrides.log", f"{minute} {' '.join(reason.split())}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
