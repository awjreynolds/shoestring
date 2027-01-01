"""Publish the Claude Code week as one snapshot and keep the two older files current.

usage: python3 week.py [PROGRAM]
The status line of Claude Code can write them only while a terminal is open. launchd starts this
program every 10 minutes instead (setup.py installs that). It asks Claude Code itself, with the
`get_usage` request of its Agent SDK. The question reaches no model. PROGRAM is the claude to ask.
Without a sound answer both files stay as they are, the reason is printed, and the code is 1.
"""

import json
import math
import os
import sys
import time
from pathlib import Path
from typing import NamedTuple

import offers
from fuel import WEEK_FILES, WEEK_SNAPSHOT, moment
from offers import Silent

# Without `skip_behaviors` it also reads the session logs of the last days.
ASK = {"subtype": "get_usage", "skip_behaviors": True}
QUESTION = {"type": "control_request", "request_id": "1", "request": ASK}


class Week(NamedTuple):
    """What is left in percent, when the week ends, and when the vendor said so."""

    left: float
    resets_at: int
    read_at: float


def seven_day(limits, now):
    """Return the week of all models from the limits in an answer, or raise Silent."""
    week = (limits or {}).get("seven_day")
    if not week:
        raise Silent("claude names no week: nobody is signed in with a subscription, or no network")
    if isinstance(week["utilization"], bool):
        raise TypeError("expected a percentage")
    used, end = float(week["utilization"]), moment(week["resets_at"])
    if not math.isfinite(used) or used < 0:
        raise ValueError(f"{used} percent used")
    if end <= now:
        raise Silent("claude names a week that is over")
    # Without a network Claude Code gives its last answer again. This is the time of that one.
    said = (limits.get("seven_day_breakdown") or {}).get("as_of")
    return Week(max(0.0, 100 - used), int(end), min(now, moment(said)) if said else now)


def week(program, ask=offers.said):
    """Ask Claude Code for its week, or raise Silent."""
    command = (program, *offers.CLAUDE[1:])
    try:
        for line in ask(command, json.dumps(QUESTION) + "\n").splitlines():
            row = json.loads(line)
            if row.get("type") == "control_response":
                return seven_day(row["response"]["response"]["rate_limits"], time.time())
    except (ValueError, KeyError, TypeError, AttributeError, OverflowError) as error:
        raise Silent(f"its answer about the week has another form: {error!r}") from error
    raise Silent("claude answered without its use")


def write(home, found):
    """Publish one reading first. Keep the two older files for setup and older readers."""
    files = [home / name for name in (WEEK_SNAPSHOT, *WEEK_FILES)]
    nexts = [file.with_name(f".{file.name}.{os.getpid()}") for file in files]
    try:
        files[0].parent.mkdir(exist_ok=True)
        nexts[0].write_text(
            json.dumps(found._asdict()) + "\n"
        )  # direct write: staged snapshot, published before both legacy files
        for new, value in zip(nexts[1:], (found.left, found.resets_at), strict=True):
            text = f"{value:g}\n" if isinstance(value, float) else f"{value}\n"
            new.write_text(text)  # direct write: stage with the reading time before publication
            os.utime(new, (found.read_at, found.read_at))
        for new, file in zip(nexts, files, strict=True):
            new.replace(file)
    finally:
        for new in nexts:
            new.unlink(missing_ok=True)


def main():
    if len(sys.argv) > 2 or sys.argv[1:2] in (["-h"], ["--help"]):
        raise SystemExit(__doc__)
    try:
        write(Path.home(), week(*sys.argv[1:] or ["claude"]))
    except OSError as error:
        raise SystemExit(
            f"Could not finish publishing the week: {error}. Run week.py again"
        ) from error
    except Silent as error:
        raise SystemExit(f"The week files stay as they are: {error}") from error


if __name__ == "__main__":
    main()
