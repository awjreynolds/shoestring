"""The gauge: what is left of each week, who builds, who reviews, and at what effort.

usage: python3 fuel.py [--json] [--folder FOLDER]
Reads the policy, the local file and the use of each subscription. A use that cannot be read is
said with its reason. When a vendor has no subscription that can be read, there is no plan.
FOLDER is where a thread would start; without it the present folder. When another project goes
first on this machine and works, a week far below its even pace is at the reserve for this one.
"""

import argparse
import datetime
import json
import os
import subprocess
import time
from pathlib import Path
from typing import NamedTuple

import policy
import priority
from policy import VENDORS, Refused

WEEK = 168 * 3600
BURN_HOURS = 48
LAST_HOURS = 12
RESERVE = 10
BURN_RESERVE = 3
ANNOUNCED_RESERVE = 1
OLD_SECONDS = 3600
CLOCK_SKEW = 60
RESET_JITTER = 3600
T3_SECONDS = 10
WEEK_FILES = (".claude/week-left.txt", ".claude/week-reset.txt")
WEEK_SNAPSHOT = ".claude/factory-week.json"
CODEX_LOGS = (".codex/sessions", ".codex/archived_sessions")
# The week of all models of a vendor in the answer of T3. Another week there is of one model only.
T3_WEEKS = {"anthropic": ("seven_day",), "openai": ("primary", "secondary")}
SHARED = "two subscriptions of one vendor share the files of its program"
REFRESH = "in T3 Code open Usage, then Limits, and press Refresh limits"


class Unreadable(Exception):
    """The use of a subscription cannot be read. The text says why."""


class Never(Unreadable):
    """The program of this vendor never wrote its use on this machine."""


class Tank(NamedTuple):
    left: float
    resets_at: float
    announced: bool = False


class Reading(NamedTuple):
    """What was read of one subscription: a tank and its time, or why there is none."""

    tank: Tank | None
    read_at: float | None = None
    why: str = ""


def expired(tank, now):
    return now - tank.resets_at > OLD_SECONDS


def current(tank, now):
    """Bridge the first hour after a reset, then wait for a fresh sample."""
    if now < tank.resets_at:
        return tank
    if expired(tank, now):
        return Tank(0, tank.resets_at)
    return Tank(100.0, tank.resets_at + WEEK)


def effective(tank, now, announced):
    """Only a vendor reset refills the tank. An earlier announcement changes the pace."""
    if announced and now < (end := policy.reset_time(announced)) < tank.resets_at:
        return Tank(tank.left, end, announced=True)
    return current(tank, now)


def reset_label(tank):
    return clock(tank.resets_at) + (" announced by the user" if tank.announced else "")


def state(tank, now):
    """Return `burn`, `normal`, `save` or `reserve`: what is left compared with an even pace.

    In the last hours before a reset the even pace does not count: what is left would be lost.
    """
    seconds = tank.resets_at - now
    even = 100 * seconds / WEEK
    burn_reserve = ANNOUNCED_RESERVE if tank.announced else BURN_RESERVE
    reserve = ANNOUNCED_RESERVE if tank.announced else RESERVE
    enough = burn_reserve if seconds <= LAST_HOURS * 3600 else max(even, burn_reserve)
    if seconds <= BURN_HOURS * 3600 and tank.left > enough:
        return "burn"
    if tank.left <= reserve:
        return "reserve"
    return "save" if tank.left < even / 2 else "normal"


def waits(tank, pace, now):
    """Return when a held week is free again if nobody uses it, or None when it is free now.

    That is when this part of an even pace is reached, or when the last hours begin. A week is held
    only above its reserve, which is never below that of a burn down. So it burns in those hours.
    """
    at_pace = tank.resets_at - tank.left * WEEK / (100 * pace)
    again = min(at_pace, tank.resets_at - LAST_HOURS * 3600)
    return again if again > now else None


def clock(when):
    return time.strftime("%d %b %H:%M UTC", time.gmtime(when))


def wait_lines(tanks, states, before, pace, now):
    """Return for each subscription on which only the first project may start: one sentence."""
    found = {}
    for lead, tank in tanks.items():
        again = waits(tank, pace, now)
        if before and again and states[lead] in ("normal", "save"):
            found[lead] = (
                f"{before} goes first and {lead} is below {pace:.0%} of its even pace, so the "
                f"other projects start there again from {clock(again)} if nobody uses it until "
                f"then, and at the reset on {reset_label(tank)} at the latest"
            )
    return found


def exists(path):
    """Return whether something is there, also when it cannot be read."""
    try:
        os.lstat(path)
    except FileNotFoundError:
        return False
    return True


def moment(text):
    """Return epoch seconds for a timestamp with an explicit zone."""
    when = datetime.datetime.fromisoformat(text)
    if when.tzinfo is None:
        raise ValueError("missing time zone")
    return when.timestamp()


def sample(percent, reset, read_at, *, used=False):
    """Validate the numbers before a sample reaches a plan or a clock."""
    if type(percent) not in (int, float) or not 0 <= percent <= 100:
        raise ValueError("expected a percentage from 0 to 100")
    if type(reset) not in (int, float) or not 0 < reset < 253402300800:
        raise ValueError("expected reset in epoch seconds")
    if type(read_at) not in (int, float) or not 0 <= read_at < 253402300800:
        raise ValueError("expected sample time in epoch seconds")
    return Reading(Tank(100 - percent if used else percent, reset), read_at)


def claude_tank(home):
    """Read the two files that the status line of Claude Code writes, or else week.py."""
    try:
        files = [home / name for name in WEEK_FILES]
        snapshot = home / WEEK_SNAPSHOT
        # Read the legacy pair first. A concurrent week.py publishes the snapshot
        # before replacing either file, so even its first publication wins.
        legacy = None
        if all(file.exists() for file in files):
            oldest = min(file.stat().st_mtime_ns for file in files)
            legacy = [file.read_text() for file in files]
        if exists(snapshot):
            with snapshot.open() as stream:
                # A status line takes over only after it has written both files.
                if legacy is None or oldest <= os.fstat(stream.fileno()).st_mtime_ns:
                    data = json.load(stream)
                    return sample(data["left"], data["resets_at"], data["read_at"])
        if legacy is None:
            if not any(map(exists, files)):
                raise Never("the status line of Claude Code left no week on this machine")
            raise ValueError("incomplete week files")
        left, reset = map(float, legacy)
        return sample(left, reset, oldest / 1e9)
    except (OSError, ValueError, KeyError, TypeError) as error:
        raise Unreadable(f"the status line of Claude Code left no week: {error}") from error


def no_codex_logs(home):
    """Raise Never when Codex wrote no log, or the error of a folder that cannot be read."""

    def stop(error):
        if not isinstance(error, FileNotFoundError):
            raise error

    for place in CODEX_LOGS:
        for _ in os.walk(home / place, onerror=stop):
            pass
    raise Never("Codex left no session log on this machine")


def codex_week(limits):
    primary, secondary = limits.get("primary"), limits.get("secondary")
    # Older logs gave only a primary allowance without a duration.
    if primary and secondary is None and "window_minutes" not in primary:
        return primary
    weeks = [w for w in (primary, secondary) if w and w.get("window_minutes") == WEEK // 60]
    if len(weeks) != 1:
        raise Unreadable("Codex names no unique week. Refresh the session limits")
    return weeks[0]


def codex_tank(home):
    """For the single account in these logs, keep peak usage in the latest week."""
    peaks, bad = {}, None
    latest_valid = -1
    logs = [log for place in CODEX_LOGS for log in (home / place).rglob("*.jsonl")]
    try:
        if not logs:
            no_codex_logs(home)
        for log in sorted(logs, key=lambda file: file.stat().st_mtime)[-12:]:
            with log.open(errors="replace") as lines:
                for line in lines:
                    if '"used_percent"' not in line:
                        continue
                    event = json.loads(line)
                    limits = (event.get("payload") or {}).get("rate_limits") or {}
                    if not limits:
                        continue
                    stamp = moment(event["timestamp"])
                    try:
                        week = codex_week(limits)
                        used, reset = week["used_percent"], week["resets_at"]
                        reading = sample(used, reset, stamp, used=True)
                    except (Unreadable, ValueError, KeyError, TypeError, AttributeError) as error:
                        if bad is None or stamp > bad[0]:
                            bad = (stamp, error)
                        continue
                    latest_valid = max(latest_valid, stamp)
                    # A worker may report an older balance, even after a reset.
                    if reset not in peaks or (used, stamp) > peaks[reset][:2]:
                        peaks[reset] = (used, stamp, reading)
        # A fresh reading clears an earlier fault. Never hide a broken latest sample.
        if bad and bad[0] >= latest_valid:
            raise bad[1]
        if peaks:
            # Compare every reset with the latest, never with its neighbour.
            latest = max(peaks)
            cutoff = latest - RESET_JITTER
            # Keep the peak's age, but never refill before the last reset in its group.
            peak = max(row for reset, row in peaks.items() if reset > cutoff)[2]
            return Reading(Tank(peak.tank.left, latest), peak.read_at)
    except (OSError, OverflowError, ValueError, KeyError, TypeError, AttributeError) as error:
        raise Unreadable(f"a session log of Codex cannot be read: {error!r}") from error
    raise Unreadable("the 12 newest session logs of Codex name no allowance")


def t3_accounts():
    """Return the accounts whose use T3 Code keeps. They hold an address: never print them."""
    try:
        done = subprocess.run(
            ["t3", "usage", "limits"], stdin=subprocess.DEVNULL, capture_output=True, text=True,
            timeout=T3_SECONDS, check=False,
        )  # fmt: skip
        if done.returncode == 0:
            return json.loads(done.stdout)["accounts"]
    except (OSError, ValueError, KeyError, TypeError, subprocess.TimeoutExpired) as error:
        raise Unreadable(f"T3 Code gives no use: {type(error).__name__}") from error
    raise Unreadable("T3 Code gives no use")


def t3_tank(subscription, accounts):
    """Return what T3 read last for the account of this subscription."""
    ends = tuple(f":{name}" for name in (subscription.lead, subscription.worker))
    try:
        mine = [one["limits"] for one in accounts if one["id"].endswith(ends)]
        if len(mine) != 1:
            raise Unreadable(f"T3 Code names {len(mine)} accounts for {subscription.lead}, not one")
        ids = T3_WEEKS[subscription.vendor]
        weeks = [one for one in mine[0]["windows"] if one["kind"] == "weekly" and one["id"] in ids]
        if not weeks:
            raise Unreadable(f"T3 Code names no week for {subscription.lead}")
        if len(weeks) != 1:
            raise Unreadable(f"T3 Code names several weeks for {subscription.lead}")
        reset, read_at = moment(weeks[0]["resetsAt"]), moment(mine[0]["checkedAt"])
        if read_at > time.time() + CLOCK_SKEW:
            raise Unreadable("T3 Code reports a check in the future. Check the system clock")
        return sample(weeks[0]["usedPercent"], reset, read_at, used=True)
    except (OSError, OverflowError, ValueError, KeyError, TypeError, AttributeError) as error:
        raise Unreadable(f"T3 Code gives another form of use: {error!r}") from error


OWN = {"anthropic": claude_tank, "openai": codex_tank}


def fresh(reading):
    """A recent check must also report a usable week."""
    now = time.time()
    if now - reading.read_at > OLD_SECONDS:
        raise Unreadable("T3 Code read it more than an hour ago")
    if expired(reading.tank, now):
        raise Unreadable("T3 Code also reports an expired week")
    return reading


def asked(subscription, why, known, silent):
    """Return what T3 says of a subscription, or why it does not count and what to do."""
    try:
        if silent:
            raise silent
        reading = t3_tank(subscription, known)
        return reading if why == SHARED else fresh(reading)
    except Unreadable as error:
        todo = "" if why == SHARED else f". To do: {REFRESH}"
        return Reading(None, why=f"{why}; {error}{todo}")


def readings(subscriptions, home, accounts=t3_accounts):
    """Return for each subscription, by its lead instance, what was read.

    The files of a program do not say whose they are. So they count only for the one subscription
    of a vendor. Ask T3 once for shared accounts, missing files and expired weeks.
    For missing or expired readings, its answer must be at most an hour old.
    """
    vendors, found, ask = [one.vendor for one in subscriptions], {}, {}
    for one in subscriptions:
        try:
            if vendors.count(one.vendor) > 1:
                ask[one.lead] = SHARED
                found[one.lead] = Reading(None)
                continue
            reading = OWN[one.vendor](home)
            if expired(reading.tank, time.time()):
                ask[one.lead] = f"{VENDORS[one.vendor].name} week expired over an hour ago"
            found[one.lead] = reading
        except Unreadable as error:
            found[one.lead] = Reading(None, why=str(error))
            if isinstance(error, Never):
                ask[one.lead] = str(error)
    known, silent = [], None
    try:
        known = accounts() if ask else []
    except Unreadable as error:
        silent = error
    for one in subscriptions:
        if one.lead in ask:
            found[one.lead] = asked(one, ask[one.lead], known, silent)
    return found


def builder(machine, states, resets):
    """Return the subscription that builds, or None, and why."""
    if not machine.candidates("coding"):
        return None, "nobody has coding: ask the user"
    order = [
        one
        for candidate in machine.candidates("coding")
        for one in machine.subscriptions
        if one.vendor == candidate.vendor and states[one.lead] != "unknown"
    ]
    burning = [one for one in order if states[one.lead] == "burn"]
    if burning:
        return min(burning, key=lambda one: resets[one.lead]), "burn down before the reset"
    for place, one in enumerate(order):
        if states[one.lead] == "normal":
            before = [machine.label(other) for other in order[:place]]
            verb = "is" if place == 1 else "are"
            return one, f"{' and '.join(before)} {verb} dialled down" if before else "balanced"
    whole = {1: "the only one is", 2: "both are"}.get(len(order), "all are")
    for one in order:
        if states[one.lead] == "save":
            return one, f"{whole} short: critical path only"
    return None, f"{whole} at the reserve: ask the user"


def reviewer(machine, build, states):
    """Return who reviews: the other vendor, unless it has nothing left for a new thread."""
    for candidate in machine.candidates("review"):
        for one in machine.subscriptions:
            free = states[one.lead] not in ("reserve", "unknown")
            if one.vendor == candidate.vendor != build.vendor and free:
                return one
    return build


def no_plan(machine, read):
    """Raise Refused when a vendor has no subscription whose use can be read."""
    known = {one.vendor for one in machine.subscriptions if read[one.lead].tank}
    if all(one.vendor in known for one in machine.subscriptions):
        return
    why = [f"{lead} cannot be read: {one.why}" for lead, one in read.items() if not one.tank]
    raise Refused(f"REFUSED: no plan without the use of each vendor: {'; '.join(why)}")


def plan(machine, read, now, turn=priority.NOBODY):
    """Return who builds and who reviews, each named by the lead instance of its subscription.

    Args:
        machine: The table that holds here.
        read: What was read of each subscription.
        now: The time in seconds.
        turn: The project that goes before the one that asks, if any.
    """
    no_plan(machine, read)
    tanks = {
        one.lead: effective(tank, now, one.announced)
        for one in machine.subscriptions
        if (tank := read[one.lead].tank)
    }
    states = {lead: state(tanks[lead], now) if lead in tanks else "unknown" for lead in read}
    pace = machine.policy.first["pace"]
    waiting, note = wait_lines(tanks, states, turn.before, pace, now), []
    if waiting:
        short = f"{' and '.join(waiting)} below {pace:.0%} of the even pace"
        note = [f"{turn.before} goes first, {short}{turn.doubt and f': {turn.doubt}'}"]
    waiting = {} if turn.doubt else waiting
    expired = [lead for lead, tank in tanks.items() if tank.resets_at <= now]
    for lead in expired:
        waiting[lead] = f"{lead} reset over an hour ago. No new starts until you refresh its usage"
        note.append(waiting[lead])
    states |= dict.fromkeys(waiting, "reserve")
    build, why = builder(machine, states, {lead: tank.resets_at for lead, tank in tanks.items()})
    burns = build and states[build.lead] == "burn"
    first = machine.candidates("coding")
    chosen = first[0] if first else None
    if build:
        chosen = machine.candidate("coding", build.vendor)
        chosen = (burns and machine.candidate("hard", build.vendor)) or chosen
        if machine.missing(build.vendor, *chosen.pair):
            build = chosen = None
            why = "builder held"
    review = reviewer(machine, build, states) if build else None
    if review:
        candidate = machine.candidate("review", review.vendor)
        if not candidate or machine.missing(review.vendor, *candidate.pair):
            review = None
    held = sorted(
        {
            f"{one.model} {one.effort}"
            for work in policy.WORKS
            for one in machine.candidates(work)
            if machine.missing(one.vendor, *one.pair)
        }
    )
    if held:
        note.append(
            f"not offered: {', '.join(held)}. Hold this work and ask the user before changing policy"
        )
    return {
        "build": build.lead if build else "none",
        "model": chosen.model if build else "none",
        "effort": chosen.effort if chosen else "none",
        "review": review.lead if review else "none",
        "same_vendor": bool(review) and build.vendor == review.vendor,
        "why": "; ".join([why] * bool(build or not waiting) + note),
        "states": states,
        "waiting": waiting,
        "expired": expired,
        "unread": {lead: one.why for lead, one in read.items() if not one.tank},
    }


def benchmarks(read, today):
    """Return `current`, or `read again` when the evidence is older than seven days."""
    return "read again" if (today - read).days > policy.FRESH_DAYS else "current"


def works(machine, vendor):
    """Return for each work of a vendor its model, and its effort as T3 is told it."""
    found = {}
    for work in policy.WORKS:
        if (one := machine.candidate(work, vendor)) and not machine.missing(vendor, *one.pair):
            found[work] = [one.model, f"{VENDORS[vendor].option}={one.effort}"]
    return found


def report(machine, read, now, turn=priority.NOBODY):
    """Return what the gauge knows now, as plain data. Raise Refused when there is no plan."""
    result = plan(machine, read, now, turn)
    today = datetime.datetime.fromtimestamp(now, datetime.UTC).date()
    result["benchmarks"] = benchmarks(machine.policy.read, today)
    result["workers"] = {one.lead: one.worker for one in machine.subscriptions}
    result["models"] = {one.lead: works(machine, one.vendor) for one in machine.subscriptions}
    if any(one.read_at and now - one.read_at > OLD_SECONDS for one in read.values()):
        result["week_files"] = "older than an hour"
    return result


def week_lines(machine, read, now):
    """Return for each subscription what is left of its week, or why nobody knows."""
    for one in machine.subscriptions:
        found = read[one.lead]
        expired = one.announced and policy.reset_time(one.announced) <= now
        note = ". The announced reset is over. You can remove the announced line" if expired else ""
        if not found.tank:
            yield f"{one.lead}: cannot be read: {found.why}{note}"
            continue
        tank = effective(found.tank, now, one.announced)
        if tank.resets_at <= now:
            yield f"{one.lead}: week expired, refresh usage before starting new work{note}"
            continue
        hours = (tank.resets_at - now) / 3600
        end, mode = reset_label(tank), state(tank, now)
        said = f"{tank.left:.0f}% left, {hours:.0f} h to the reset ({end}), {mode}"
        yield f"{one.lead}: {said}{note}"
        if found.read_at and now - found.read_at > OLD_SECONDS:
            yield (
                f"The {VENDORS[one.vendor].name} week was read more than an hour ago: "
                "open a session of it, so that it is read again"
            )


def plan_line(result):
    """Return who builds and who reviews as one sentence."""
    said = f"build: {result['build']} at {result['effort']}, review: {result['review']}"
    if result["same_vendor"]:
        said += ", a fresh thread of the SAME VENDOR"
    return f"{said} ({result['why']}), benchmarks: {result['benchmarks']}"


def main():
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--folder", default=".")
    words = parser.parse_args()
    now, machine = time.time(), policy.machine()
    read = readings(machine.subscriptions, Path.home())
    result = report(machine, read, now, priority.before(words.folder))
    waiting = result.pop("waiting")
    if words.json:
        # Only who is held. The sentences hold times that move, and a reader compares this text.
        print(json.dumps(result | {"waiting": sorted(waiting)}))
        return
    print("\n".join([*week_lines(machine, read, now), *waiting.values()]))
    print(plan_line(result))


if __name__ == "__main__":
    main()
