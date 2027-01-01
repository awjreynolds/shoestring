"""Print how the used part of the Codex allowance grew, and its last value.

usage: usage.py --settings FILE [--paths]
The allowance belongs to the subscription, so all projects with the same `lead.home` see one value.
"""

import datetime
import glob
import json
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import factory_settings

FORM = {"lead": {"home": factory_settings.PLACE, factory_settings.OTHERS: str}}
SETTINGS = factory_settings.read(factory_settings.chosen(), FORM)
LOGS = SETTINGS["lead"]["home"] + "/.codex/sessions/202[67]/*/*/*.jsonl"
DAYS = 5


def points():
    """Return each time, used part and reset that the sessions of the last days name, in order."""
    found = []
    for path in glob.glob(LOGS):
        if time.time() - os.path.getmtime(path) > DAYS * 86400:
            continue
        with open(path, errors="replace") as lines:
            rows = [line for line in lines if '"used_percent"' in line]
        for line in rows:
            try:
                row = json.loads(line)
            except ValueError:
                continue
            limit = ((row.get("payload") or {}).get("rate_limits") or {}).get("primary") or {}
            if limit.get("used_percent") is not None:
                found.append((row["timestamp"], limit["used_percent"], limit.get("resets_at")))
    return sorted(found)


def at(stamp):
    return datetime.datetime.fromisoformat(stamp)


def main():
    if factory_settings.wants_paths():
        factory_settings.show([LOGS], [])
        return
    found, seen = points(), {}
    if not found:
        print(f"no Codex session names its allowance in the last {DAYS} days")
        return
    for stamp, used, reset in found:
        seen.setdefault((reset and round(reset / 3600), used), stamp)
    for (_, used), stamp in sorted(seen.items(), key=lambda item: item[1]):
        print(stamp[5:19], f"{used}%")
    hours = (at(found[-1][0]) - at(found[0][0])).total_seconds() / 3600
    _, percent, reset = found[-1]
    if reset and time.time() >= reset:
        percent = 0.0
    when = datetime.datetime.fromtimestamp(reset, datetime.UTC) if reset else None
    print("resets", when.strftime("%d %b %H:%M UTC") if when else "unknown")
    print(f"now {percent}% after {hours:.2f} h")


if __name__ == "__main__":
    main()
