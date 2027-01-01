"""Bring this Mac from a fresh clone to "ready for the first project". setup.md says how.

usage: python3 -B setup.py check [--vendor anthropic|openai|both] [--json]
       python3 -B setup.py apply --answers FILE [--yes CODE]
       python3 -B setup.py undo
  check  one line for each need: ok, missing or cannot tell, and what repairs it. Changes nothing
  apply  shows each change of a settings file, and a code. With --yes and this code it writes them
         and keeps a copy. It refuses a code when the changes are other ones by now
  undo   takes back exactly what apply wrote
Code 0: all is well. 1: something is missing, or was refused.
"""

import argparse
import json
import sys

from setup_kit import checks, job, mac


def check(as_json, vendor):
    """Print each need. A line about something that is there begins with ok."""
    needs = checks.all_needs(vendor)
    good = all(need.state == checks.OK for need in needs)
    if as_json:
        print(json.dumps({"ready": good, "needs": [need._asdict() for need in needs]}, indent=1))
        return 0 if good else 1
    for need in needs:
        repair = f". Repair: {need.repair}" if need.repair else ""
        print(f"{need.state:<11} {need.name}: {need.text}{repair}")
    if good:
        print(f"ok          The next step: {mac.NEXT}")
    return 0 if good else 1


def show(plan):
    """Print each change of a plan and what the user must know of it."""
    for change in plan.changes:
        kind = "new" if change.before is None else "made by the setup"
        print(f"{change.path} ({kind if change.made else 'yours, a copy is kept'})")
        print("\n".join(change.shown), end="\n\n")
    if plan.clone.target:
        print(f"{mac.ROOT} (the clone)\n  to the release {plan.clone.newest}, on no branch\n")
    if plan.job:
        print(f"launchd loads {job.path()} and starts it now and every 10 minutes.\n")
    for note in plan.notes:
        print(note)


def apply(file, yes):
    """Show every change, and write them after a yes to exactly these."""
    import checkout
    from setup_kit import apply as work

    checkout.no_open_move()
    asked = work.answers(file)
    work.ready()
    try:
        plan = work.make_plan(asked)
    except work.Refused as error:
        raise SystemExit(f"{error}. Nothing was changed") from error
    show(plan)
    if not plan.changes and not plan.clone.target and not plan.job:
        print("Nothing to change.")
    elif not yes:
        print(f"Nothing is written yet. After a yes: the same command with --yes {plan.code()}")
        return 0
    elif yes != plan.code():
        raise SystemExit(
            f"REFUSED: the yes was for {yes}, and these changes are other ones. Nothing was "
            "changed. Run this without --yes, show the user what it prints, and ask again"
        )
    else:
        work.carry_out(plan)
        print(f"{len(plan.changes)} files written.")
        if plan.clone.target:
            print(f"The clone is on {plan.clone.newest}.")
    print(f"The next step: {mac.NEXT}")
    return 0


def main():
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    todo = parser.add_subparsers(dest="todo", required=True)
    look = todo.add_parser("check")
    look.add_argument("--json", action="store_true")
    look.add_argument("--vendor", choices=(*mac.VENDORS, "both"))
    words = todo.add_parser("apply")
    words.add_argument("--answers", metavar="FILE", required=True)
    words.add_argument(
        "--yes", metavar="CODE", help="the user agreed to the changes with this code"
    )
    todo.add_parser("undo")
    asked = parser.parse_args()
    if asked.todo != "undo" and " " in str(mac.ROOT):
        why = f"{mac.ROOT}: its path may hold no space"
        repair = "Clone the factory into another folder"
        if asked.todo == "check" and asked.json:
            need = checks.Need("factory folder", checks.MISSING, why, repair)
            print(json.dumps({"ready": False, "needs": [need._asdict()]}, indent=1))
            return 1
        raise SystemExit(f"REFUSED: {why}. {repair}")
    if asked.todo == "check":
        return check(asked.json, asked.vendor)
    need = checks.python()
    if need.state != checks.OK:
        raise SystemExit(f"REFUSED: Python {need.text}. Install it: {need.repair}")
    if asked.todo == "apply":
        return apply(asked.answers, asked.yes)
    import checkout
    from setup_kit import apply as work

    checkout.no_open_move()
    said = list(work.undo())
    print("\n".join(line for line in said if line))
    return 1 if None in said else 0


if __name__ == "__main__":
    sys.exit(main())
