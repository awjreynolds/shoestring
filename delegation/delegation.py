"""Show which work goes to which model on this machine, and notice when that is old.

usage: python3 delegation.py show           the table that holds here, and what is left of each week;
                                            code 1: nothing may start
       python3 delegation.py check          for the orchestrator: silent when all is well
       python3 delegation.py change WORK MODEL EFFORT --reason TEXT [--first]
       python3 delegation.py change WORK --policy                 the policy holds again
       python3 delegation.py change none MODEL --reason TEXT      no: it takes no work
       python3 delegation.py change none MODEL --policy           that no is taken back
       python3 delegation.py reset LEAD (TIME | --none)    set or remove an announced reset
       python3 delegation.py table          the policy as text for README.md
       python3 delegation.py release TAG    refuse a release whose evidence is old

`change` and `reset` write the local file. Run either only after a yes of the user.
"""

import argparse
import contextlib
import datetime
import json
import os
import re
import socket
import sys
import time
from pathlib import Path
from typing import NamedTuple

import fuel
import policy
import prices
import priority
from offers import Silent, offers
from policy import AGAINST, VENDORS, WORKS, Refused

import safe_write

ASKED = "delegation-asked.json"
TAG = re.compile(r"v(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)")
START = "START ONE RESEARCH, see delegation/research.md"
# The mark of a job in queue.json that gives it this kind of work, as dispatch.py reads it.
MARKS = {"small": "small", "hard": "hard", "hard proof": "proof", "risky review": "risky"}
NO_PLAN = "NO PLAN: start no thread with any vendor, and say why"
HEADER = """\
# The subscriptions of this person and what they decided differently from the policy.
# No update of the factory touches this file. Written by the setup and by delegation.py change.
"""


def today():
    return datetime.datetime.now(datetime.UTC).date()


def ago(days):
    return {0: "today", 1: "yesterday"}.get(max(days, 0), f"{days} days ago")


@contextlib.contextmanager
def asked(folder):
    """Give the questions that were put before, each with its day, and keep the new ones.

    The lock lets two orchestrators of one machine never put the same question.
    """
    folder.mkdir(parents=True, exist_ok=True)
    with safe_write.change(folder / ASKED) as draft:
        try:
            known = json.loads(draft.text or "{}")
        except ValueError as error:
            raise Refused(f"REFUSED: {folder / ASKED} is damaged, delete it: {error}") from error
        before = dict(known)
        yield known
        if known != before:
            draft.text = json.dumps(known, indent=1, sort_keys=True) + "\n"


def research(line, key, known, now, again=None):
    """Return the line with the word to start a research, or with the day when it was given."""
    day = known.get(key)
    if day and not (again and (now - datetime.date.fromisoformat(day)).days >= again):
        return f"{line}. A research was asked for on {day}"
    known[key] = now.isoformat()
    return f"{line}. {START}"


def evidence_lines(table, known, now):
    days = policy.evidence_age(table, now)
    if days > policy.FRESH_DAYS:
        line = f"evidence: read on {table.read}, {ago(days)}"
        yield research(line, "evidence", known, now, again=policy.FRESH_DAYS)


def used(machine, vendor):
    """Return each model of a vendor that has work here, with that work."""
    found = {}
    for work in WORKS:
        one = machine.candidate(work, vendor)
        if one:
            found.setdefault(one.model, []).append(work)
    return found


def save_catalog(machine, folder):
    """Publish all successful answers together under the decision lock."""
    file = folder / policy.CATALOG
    if machine.catalog != policy.catalog(file):
        safe_write.replace(file, json.dumps(machine.catalog) + "\n")


def model_lines(machine, vendor, known, now, ask):
    """Compare the models that have work here with those that the program of the vendor offers."""
    program = VENDORS[vendor].name
    try:
        found = ask(vendor)
    except Silent as error:
        yield f"unknown: nobody knows which models {program} offers: {error}"
        return
    machine.catalog[vendor] = {model: list(one.efforts) for model, one in found.items()}
    for model, works in used(machine, vendor).items():
        name, work = f"{machine.policy.name(model)} ({model})", ", ".join(works)
        missing = sorted(
            {
                one.effort
                for kind in works
                if (one := machine.candidate(kind, vendor)) and machine.missing(vendor, *one.pair)
            }
        )
        if missing:
            what = "any more" if model not in found else "at the required effort"
            line = f"gone: {program} does not list {name} {what}, which has: {work}"
            line += (
                f". Hold {model} at {', '.join(missing)} and ask the user before changing policy"
            )
            key = f"gone {model}" if model not in found else f"gone {model} {' '.join(missing)}"
            yield research(line, key, known, now)
        elif found[model].replaced_by:
            line = f"replaced: {program} puts {found[model].replaced_by} in place of {name}"
            yield research(f"{line}, which has: {work}", f"gone {model}", known, now)
    decided = machine.policy.models.keys() | {one["model"] for one in machine.changes}
    for model in sorted(found.keys() - decided):
        line = f"new: {program} offers {model}. The policy does not know it, so nothing uses it"
        yield research(line, f"model {model}", known, now)


def said(candidates):
    return ", then ".join(f"{one.model} {one.effort}" for one in candidates)


class Difference(NamedTuple):
    """A question: this release contradicts a decision of the user about a work, or about a model.

    `key` is what the memory of asked questions knows it by.
    """

    key: str
    line: str
    work: str
    model: str = ""

    def answered(self, words):
        """Return whether this decision of the user is an answer to it."""
        return self.work == words.work or (words.work == AGAINST and self.model == words.model)


def holder(machine, work):
    """Say who has a work here from which a no took a model of the release."""
    here, former = said(machine.candidates(work)) or "nobody", machine.former.get(work, [])
    if former:
        return f"Until then {work} stays as before the update: {here}"
    gap = f"But nobody knows which model of this vendor had {work} before the update. "
    return f"{gap * (former is None)}Until then {work} goes to {here}"


def differences(machine):
    """Return each local decision that the policy of this release, as delivered, contradicts."""
    found, against = [], policy.refused(machine.changes)
    for work in dict.fromkeys(one["work"] for one in machine.changes if one["work"] != AGAINST):
        here, there = machine.policy.work[work], machine.shipped.work[work]
        mine = [one for one in here if one not in (machine.former.get(work) or [])]
        if said(mine) != said(one for one in there if one.model not in against):
            key = f"differs {work}: {said(here)} / {said(there)}"
            line = (
                f"differs: for {work} this release has {said(there)}. You decided {said(here)}. "
                f"Which holds? Yours does, until you say: change {work} --policy"
            )
            found.append(Difference(key, line, work))
    for work, candidates in machine.shipped.work.items():
        for one in candidates:
            if day := against.get(one.model):
                line = (
                    f"differs: this release gives {work} to {one.model} {one.effort}, which you "
                    f"turned down on {day}. Which holds? Your no does, until you say: change "
                    f"{work} {one.model} {one.effort}. {holder(machine, work)}"
                )
                key = f"differs {work}: not {one.model} since {day}"
                found.append(Difference(key, line, work, one.model))
    return found


def difference_lines(machine, known, now):
    """Return each new difference between this release and the local file, once."""
    for one in differences(machine):
        if one.key not in known:
            known[one.key] = now.isoformat()
            yield one.line


def check(table, read_machine, folder, now, ask=offers):
    """Keep the lock until the caller has delivered every line."""
    with asked(folder) as known:
        lines = list(evidence_lines(table, known, now))
        try:
            machine = read_machine()
            policy.remember(machine, folder / policy.WORKED)
        except Refused as error:
            lines.append(f"setup: {str(error).removeprefix('REFUSED: ')}")
        else:
            for vendor in dict.fromkeys(one.vendor for one in machine.subscriptions):
                lines += model_lines(machine, vendor, known, now, ask)
            save_catalog(machine, folder)
            lines += difference_lines(machine, known, now)
        # A standalone check prints each line before resuming this generator. At startup
        # only the parent knows when the whole screen has been printed and flushed.
        display = os.environ.pop("_START_DISPLAY_FD", None)
        if display is None:
            yield from lines
        else:
            with socket.socket(fileno=int(display)) as channel:
                channel.sendall(json.dumps("\n".join(lines)).encode() + b"\n")
                if channel.recv(1) != b"1":
                    raise SystemExit(0)


def show_table(machine):
    """Return the table of this machine: each kind of work, who does it, and who says so."""
    rows = [("WORK", "FIRST", "THEN", "DECIDED BY")]
    local = {one["work"] for one in machine.changes}
    local |= {one.work for one in differences(machine)}
    for work in WORKS:
        names = [f"{machine.policy.name(o.model)} {o.effort}" for o in machine.candidates(work)]
        names = names or ["nobody"]
        names += ["-"] * (2 - len(names))
        who = "you" if work in local else "the policy"
        rows.append((work, *names, "before the update" if machine.former.get(work) else who))
    widths = [max(map(len, column)) for column in zip(*rows, strict=True)]
    for row in rows:
        yield "  ".join(map(str.ljust, row, widths)).rstrip()


def work_lines(machine):
    """Return what each kind of work is, and the limits that no table of models shows."""
    yield "What each kind of work is, and the mark of its job in the queue:"
    for work in WORKS:
        row = machine.policy.rows[work]
        mark = f'. Queue: "{MARKS[work]}": true' if work in MARKS else ""
        without = f". Without its model: {row['nobody']}" if "nobody" in row else ""
        yield f"  {work}: {row['what']}{mark}{without}"
    yield "lead and research start only on an order of the user, who also starts another lead,"
    yield "after a written handover. The one thread that `check` asks for is not this research."
    yield "`delegation.py change` and `reset` run only after a yes of the user."


def limit(machine, lead, state, build):
    """Return what a subscription in this state may still take, or an empty string."""
    if state == "unknown":
        return f"{lead} cannot be read: no new thread on it"
    if state == "reserve":
        return f"{lead} is at its reserve: no new thread on it"
    if state == "burn" and lead == build:
        return f"{lead} burns down: it builds, with its candidate for hard work"
    if state != "save":
        return ""
    if lead == build:
        return f"{lead} is dialled down and still builds: the critical path only"
    hard = machine.candidates("hard")
    vendor = next(one.vendor for one in machine.subscriptions if one.lead == lead)
    leads = hard and hard[0].vendor == vendor
    takes = "hard, security and review work" if leads else "reviews"
    return f"{lead} is dialled down: it takes only {takes}"


def plan_lines(machine, read, now, turn):
    """Return the plan with its limits. It ends with NO_PLAN when nothing may start."""
    try:
        result = fuel.report(machine, read, now, turn)
    except Refused as error:
        return [str(error).removeprefix("REFUSED: "), NO_PLAN]
    build = result["build"]
    limits = [limit(machine, lead, one, build) for lead, one in result["states"].items()]
    if any(limits):
        limits.append("A mode changes who works and how hard. It drops no review and no check,")
        limits.append("and it invents no work.")
    lines = [*result["waiting"].values(), fuel.plan_line(result), *filter(None, limits)]
    return lines + [NO_PLAN] * (build == "none")


def show(machine, read, now, turn=priority.NOBODY):
    """Return the whole state of the delegation on this machine. NO_PLAN: nothing may start."""
    day = datetime.datetime.fromtimestamp(now, datetime.UTC).date()
    days = policy.evidence_age(machine.policy, day)
    old = ", OLD" if days > policy.FRESH_DAYS else ""
    lines = [f"Evidence read on {machine.policy.read}, {ago(days)}{old}", ""]
    lines += [*show_table(machine), "", *work_lines(machine), ""]
    for one in machine.subscriptions:
        lines.append(f"{one.lead}: {VENDORS[one.vendor].name}, plan: {one.plan or 'not named'}")
    if len({one.vendor for one in machine.subscriptions}) == 1:
        lines.append(
            "One vendor only: a fresh thread of the SAME VENDOR reviews. Its review says so"
        )
    lines += ["", *fuel.week_lines(machine, read, now)]
    lines += plan_lines(machine, read, now, turn)
    if machine.changes:
        lines.append("")
    for one in machine.changes:
        what = f"not {one['model']}" if one["work"] == AGAINST else f"{one['work']}: "
        what += "" if one["work"] == AGAINST else f"{one['model']} {one['effort']}"
        lines.append(f"You decided on {one['date']}: {what}. {one['reason']}")
    return "\n".join([*lines, *(one.line for one in differences(machine))])


def text(value):
    """Return a text in the form that TOML reads back unchanged."""
    return json.dumps(value, ensure_ascii=False).replace("\x7f", "\\u007f")


def write(path, subscriptions, changes):
    """Replace the local file in one step."""
    tables = [("subscriptions", one._asdict()) for one in subscriptions]
    tables += [("changes", one) for one in changes]
    parts = [
        "\n".join(
            [
                f"[[{name}]]",
                *(
                    f"{key} = {text(row[key])}"
                    for key in row
                    if row[key] or key not in ("vendor", "announced")
                ),
            ]
        )
        for name, row in tables
    ]
    safe_write.replace(path, HEADER + "\n" + "\n\n".join(parts) + "\n")


def offered(machine, model, effort, ask):
    """Return the vendor that offers a model here at this effort, or raise Refused."""
    unread = []
    for vendor in dict.fromkeys(one.vendor for one in machine.subscriptions):
        try:
            found = ask(vendor)
        except Silent as error:
            unread.append(f"{VENDORS[vendor].name} cannot be asked: {error}")
            continue
        if model in found:
            if effort in found[model].efforts:
                machine.catalog[vendor] = {name: list(one.efforts) for name, one in found.items()}
                return vendor
            ways = ", ".join(found[model].efforts)
            raise Refused(f"REFUSED: {model} has no effort {effort!r}, but: {ways}")
    why = "; ".join([f"no program here offers {model}", *unread])
    raise Refused(f"REFUSED: {why}")


def changed(machine, wanted, first):
    """Return the changes of one kind of work, with the wanted one at its place.

    One change alone keeps the place of its vendor. For another order all are written down.
    """
    work = wanted["work"]
    mine = [one for one in machine.changes if one["work"] == work]
    if not first and all(one["vendor"] == wanted["vendor"] for one in mine):
        return [wanted]
    rows = {one["vendor"]: one for one in mine}
    kept = "stays as it was, written down for the order"
    for one in machine.policy.work[work]:
        row = {"work": work, "model": one.model, "effort": one.effort, "reason": kept}
        rows.setdefault(one.vendor, row | {"date": wanted["date"], "vendor": one.vendor})
    order = [one.vendor for one in machine.policy.work[work]]
    if wanted["vendor"] not in order:
        order.append(wanted["vendor"])
    if first:
        order.sort(key=lambda vendor: vendor != wanted["vendor"])
    return [(rows | {wanted["vendor"]: wanted})[vendor] for vendor in order]


def change(machine, words, now, ask=offers):
    """Return the changes of the local file after one decision of the user.

    A yes and a no to the same model take the place of each other. The no to another model stays.
    """
    if words.policy and words.work != AGAINST:
        return [one for one in machine.changes if one["work"] != words.work]
    if not words.model or not (words.reason or words.policy):
        raise Refused("REFUSED: a change needs a model and --reason")
    kept = [o for o in machine.changes if (o["work"], o["model"]) != (AGAINST, words.model)]
    if words.policy:
        return kept
    day = {"reason": words.reason, "date": now.isoformat()}
    if words.work == AGAINST:
        rows = machine.policy.work.items()
        if has := [work for work, row in rows if words.model in [one.model for one in row]]:
            raise Refused(f"REFUSED: {words.model} has {', '.join(has)}: change that first")
        return [*kept, {"work": AGAINST, "model": words.model, "effort": ""} | day]
    others = [one for one in kept if one["work"] != words.work]
    if not words.effort:
        raise Refused("REFUSED: a change needs an effort")
    vendor = offered(machine, words.model, words.effort, ask)
    wanted = {"work": words.work, "model": words.model, "effort": words.effort}
    return others + changed(machine, wanted | day | {"vendor": vendor}, words.first)


def reset(lead, announced):
    """Change only the announced reset of the named subscription under the decision lock."""
    path = policy.local_file()
    with asked(path.parent):
        machine = policy.machine(path=path)
        subscriptions = {one.lead: one for one in machine.subscriptions}
        if lead not in subscriptions:
            raise Refused(
                f"REFUSED: unknown subscription {lead}, known: {', '.join(subscriptions)}"
            )
        if announced is not None:
            policy.reset_time(announced)
        subscriptions[lead] = subscriptions[lead]._replace(announced=announced or "")
        write(path, subscriptions.values(), machine.changes)
    return f"{lead}: announced reset {announced or 'removed'}"


def decide(words, shipped=policy.HERE / "policy.toml", ask=offers):
    """Write one decision of the user into the local file. It answers only its own question."""
    path, now = policy.local_file(), today()
    with asked(path.parent) as known:
        before = policy.machine(shipped, path)
        write(path, before.subscriptions, change(before, words, now, ask))
        save_catalog(before, path.parent)
        machine = policy.machine(shipped, path)
        policy.remember(machine, path.with_name(policy.WORKED))
        questions = [*differences(before), *differences(machine)]
        answered = [one.key for one in questions if one.answered(words)]
        known.update(dict.fromkeys(answered, now.isoformat()))
    return "\n".join(show_table(machine))


def release(tag, table, now, priced):
    """Refuse a release tag when its policy or its prices were read more than seven days ago."""
    if not TAG.fullmatch(tag):
        return f"{tag} is no release"
    days = policy.evidence_age(table, now)
    if days > policy.FRESH_DAYS:
        raise Refused(
            f"REFUSED: {tag} would carry a delegation policy whose evidence was read on "
            f"{table.read}, {ago(days)}. At most {policy.FRESH_DAYS}: do the research of "
            "delegation/research.md, renew delegation/policy.toml, then tag"
        )
    if (now - priced).days > policy.FRESH_DAYS:
        raise Refused(
            f"REFUSED: {tag} would carry prices that were read on {priced}, "
            f"{ago((now - priced).days)}. At most {policy.FRESH_DAYS}: look up each model at the "
            "pages in delegation/prices.toml, renew that file, then tag"
        )
    return f"{tag}: the evidence of the delegation is {days} days old"


def arguments():
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("show", "check", "table"):
        commands.add_parser(name)
    commands.add_parser("release").add_argument("tag")
    reset_parser = commands.add_parser("reset")
    reset_parser.add_argument("lead")
    choice = reset_parser.add_mutually_exclusive_group(required=True)
    choice.add_argument("time", nargs="?")
    choice.add_argument("--none", action="store_true")
    one = commands.add_parser("change")
    one.add_argument("work", choices=(*WORKS, AGAINST))
    one.add_argument("model", nargs="?")
    one.add_argument("effort", nargs="?")
    one.add_argument("--reason", default="")
    one.add_argument("--first", action="store_true", help="this vendor goes before the others")
    one.add_argument(
        "--policy", action="store_true", help="drop the local change of this work, or this no"
    )
    return parser.parse_args()


def main():
    words = arguments()
    if words.command == "reset":
        print(reset(words.lead, words.time))
        return
    if words.command == "change":
        print(decide(words))
        return
    table = policy.shipped()
    if words.command == "table":
        print(policy.page(table), end="")
    elif words.command == "release":
        print(release(words.tag, table, today(), prices.read().read))
    elif words.command == "check":
        for line in check(table, policy.machine, policy.local_file().parent, today()):
            print(line, flush=True)
    else:
        machine = policy.machine()
        read = fuel.readings(machine.subscriptions, Path.home())
        shown = show(machine, read, time.time(), priority.before("."))
        print(shown)
        return int(NO_PLAN in shown.splitlines())
    return 0


if __name__ == "__main__":
    sys.exit(main())
