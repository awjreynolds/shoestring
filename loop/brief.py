"""Print a brief as a worker gets it: the task, how to hand over, and the rules of the project.

usage: brief.py --settings FILE NUMBER [BRIEF]     BRIEF is briefs/NUMBER.md in `paths.folder`
       brief.py --settings FILE --paths

A brief that already holds a line RULES comes out unchanged. dispatch.py does the same for its
queue.
"""

import re
import shlex
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import factory_settings
from factory_settings import OTHERS, PLACE

FORM = {
    "paths": {"folder": PLACE, "goal": PLACE, OTHERS: str},
    "train": {"work": str, OTHERS: str},
}
FILE = factory_settings.chosen()
SETTINGS = factory_settings.read(FILE, FORM)
FOLDER, GOAL = Path(SETTINGS["paths"]["folder"]), SETTINGS["paths"]["goal"]
HANDOVER = (
    "WHEN YOU FINISH. Commit, write {folder}/{number}-report.md, stop your background tasks, "
    "then run in your folder:\n"
    "`python3 -B {program} --settings {settings} {number} --report {report} "
    "--pr TEXTFILE --base {base}`\n"
    "TEXTFILE: line 1 is the title, line 2 is empty, then what the code does now and what did not "
    "run. The command joins {work}, runs the required checks, pushes and opens the pull request; "
    "do none of that by hand. Run it alone, in the foreground, with the timeout 3300000: do not "
    "wait for it in a second command. No push allowed: `--local` in place of `--pr TEXTFILE`. The "
    "pull request has another branch than yours: add `--branch ITS_BRANCH`. End after HANDED "
    "OVER.\n"
    "A review or research without commits ends with its report and one line "
    "`- NEEDS LEAD {number}: ...` in {goal} instead."
)


def complete(text, number):
    """Return a brief with the hand-over and the rules, or unchanged when it holds its own rules."""
    if re.search(r"^RULES\b", text, re.MULTILINE):
        return text
    rules = (FOLDER / "briefs/rules.md").read_text().strip()
    end = HANDOVER.format(
        program=shlex.quote(str(HERE / "handover.py")),
        settings=shlex.quote(str(FILE)),
        report=shlex.quote(f"{FOLDER}/{number}-report.md"),
        base=shlex.quote(SETTINGS["train"]["work"]),
        folder=FOLDER,
        number=number,
        goal=GOAL,
        work=SETTINGS["train"]["work"],
    )
    return f"{text.strip()}\n\n{end}\n\n{rules}\n"


def main():
    if factory_settings.wants_paths():
        factory_settings.show([FOLDER / "briefs/rules.md", FOLDER / "briefs/NUMBER.md"], [])
        return
    if len(sys.argv) not in (2, 3) or not sys.argv[1].isdigit():
        sys.exit(__doc__)
    number = sys.argv[1]
    source = Path(sys.argv[2]) if len(sys.argv) == 3 else FOLDER / f"briefs/{number}.md"
    text = source.read_text()
    if not text.strip():
        sys.exit(f"{source} is empty")
    print(complete(text, number), end="")


if __name__ == "__main__":
    main()
