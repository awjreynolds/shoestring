"""Exit 1 with the title when a T3 thread that is running or waiting works in the given folder.

usage: busy-folder.py [--settings FILE] FOLDER
It asks T3 for the project of `checkout` in the settings, whatever folder it is called from.
"""

import json
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path


def t3(checkout, *args):
    """Return the answer of T3 for the project of a checkout."""
    done = subprocess.run(
        ["t3", "thread", *args, "--json"],
        cwd=checkout,
        capture_output=True,
        text=True,
        check=True,
        timeout=60,
    )
    return json.loads(done.stdout)


def busy(folder, threads, show):
    open_rows = [
        row
        for row in threads
        if row["status"] in ("running", "waiting") or row.get("pendingBackgroundTasks")
    ]
    with ThreadPoolExecutor(8) as pool:
        shown = pool.map(lambda row: show(row["threadId"])["thread"].get("worktreePath"), open_rows)
        for row, path in zip(open_rows, shown, strict=True):
            if path and Path(path).resolve() == Path(folder).resolve():
                return row["title"]
    return None


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    import factory_settings

    settings = factory_settings.read(
        factory_settings.chosen(), {"checkout": factory_settings.PLACE}
    )
    checkout = settings["checkout"]
    if factory_settings.wants_paths():
        sys.exit(factory_settings.show([checkout], []))
    title = busy(sys.argv[1], t3(checkout, "list"), lambda thread: t3(checkout, "show", thread))
    if title:
        sys.exit(f"refused: the thread '{title}' still works in this folder")
