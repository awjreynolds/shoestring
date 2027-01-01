"""Wait until Dot delivers a file or asks something; then until Dot is quiet for five minutes.

usage: watch-dot.py [--settings FILE] [--paths]
It prints one line with the new files and ends. A file counts as seen only after that line.
Without a record of what was told it names the files that count as seen from then on, and ends.
"""

import json
import re
import sys
from pathlib import Path

import rounds

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import factory_settings
import safe_write

SETTINGS = factory_settings.read(factory_settings.chosen(), factory_settings.WATCH_DOT)
DRIVE = Path(SETTINGS["dot"]["order"]).parent
FOLDERS = {}
for folder in map(Path, SETTINGS["dot"]["folders"]):
    shown = "Drive" if folder == DRIVE else folder.name
    if shown in FOLDERS:
        both = f"{FOLDERS[shown]} and {folder}"
        raise factory_settings.Refused(f"REFUSED: dot.folders: {both} are both shown as {shown}")
    FOLDERS[shown] = folder
NAME = re.compile(r"((dot|review)-(\d+|test).*\.(json|patch|md)|^from-dot.*\.(md|txt|gdoc))$")
ASKS = re.compile(r"\?|block|cannot|low, stopping|question|unclear|conflict", re.IGNORECASE)
SEEN = Path(SETTINGS["paths"]["folder"]) / "dot-seen.json"
ROUND = SEEN.with_name("dot-round")
LOCK = SEEN.with_name("watch-dot.lock")
REPAIR = "Nothing was changed. Move it away: the next start names the files that count as seen"


def files() -> dict[str, str]:
    """Return the size and time of each file of Dot, by its folder and name."""
    found = {}
    for place, folder in FOLDERS.items():
        for path in folder.iterdir():
            if NAME.search(path.name):
                facts = path.stat()
                found[f"{place} {path.name}"] = f"{facts.st_size} {facts.st_mtime_ns}"
    return found


def asks() -> bool:
    """Return whether the newest part of Dot's page needs an answer."""
    text = (DRIVE / "from-dot.md").read_text()
    return bool(ASKS.search(text.split("\n\n", 1)[0]))


def settled(now: dict[str, str]) -> dict[str, str]:
    """Wait until nothing changes for five minutes and return the files."""
    while True:
        rounds.rest(300)
        ROUND.touch()
        later = files()
        if later == now:
            return now
        now = later


def unseen(now: dict[str, str], old: dict[str, str]) -> list[str]:
    """Return the files that are new or changed since the last delivery."""
    return [name for name, state in now.items() if old.get(name, "0") != state]


def tells(new: list[str]) -> bool:
    """Return whether the new files are for the lead. Dot's page alone is only when it asks."""
    return bool(new) and (new != ["Drive from-dot.md"] or asks())


def remember(now: dict[str, str]) -> None:
    """Replace the record as a whole: an end at any moment leaves the old one or the new one."""
    safe_write.replace(SEEN, json.dumps(now, indent=1, sort_keys=True))


def told() -> dict[str, str]:
    """Return the record of what was told."""
    try:
        record = json.loads(SEEN.read_text())
    except ValueError as error:
        raise SystemExit(f"REFUSED: {SEEN} is damaged: {error}. {REPAIR}") from error
    if not isinstance(record, dict):
        raise SystemExit(f"REFUSED: {SEEN} is damaged: it is no table. {REPAIR}")
    return record


def deliver(now: dict[str, str]) -> bool:
    """Print what the lead does not know yet, then record it. Return whether there was something."""
    if not SEEN.exists():
        if now:
            names = ", ".join(sorted(now))
            print(
                f"ALREADY SEEN: {SEEN} is missing. These files count as told: {names}", flush=True
            )
        remember(now)
        return bool(now)
    old = told()
    if not tells(unseen(now, old)):
        return False
    now = settled(now)
    new = unseen(now, old)
    if not tells(new):
        return False
    print("FROM DOT:", ", ".join(sorted(new)), flush=True)
    remember(now)
    return True


def main() -> None:
    if factory_settings.wants_paths():
        reads = [*FOLDERS.values(), DRIVE / "from-dot.md", SEEN]
        factory_settings.show(reads, [SEEN, safe_write.beside(SEEN), ROUND, LOCK, rounds.FOLDER])
        return
    rounds.begin(LOCK)
    errors = 0
    while True:
        try:
            now = files()
            errors = 0
        except OSError as error:
            errors += 1
            if errors == 10:
                raise SystemExit(f"The folders failed 10 times in a row: {error}") from error
            rounds.rest(120)
            continue
        if deliver(now):
            return
        ROUND.touch()
        rounds.rest(120)


if __name__ == "__main__":
    main()
