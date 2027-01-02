"""Show what the factory works on, or worked on, on this machine, and whether a newer one is out.

usage: python3 -B start.py [--settings FILE] [--json | NAME]
  (none)  the version, what the checks of this machine and of the delegation say, then each
          project: working or stopped, since when, its state page. In Claude Code also a hint
          when Remote Control does not seem to be on
  NAME    the prompt with which a session goes on with that project, and nothing else
  --json  the same facts for a program
FILE is the settings file of the machine. Without it: the variable FACTORY_MACHINE, then
~/.config/shoestring/machine.toml. Without that folder nothing is set up, and it says only
that. After an update that broke off it says only what stands and how to end it. Nothing is
started, stopped or changed.
"""

import argparse
import concurrent.futures
import contextlib
import datetime
import json
import os
import re
import socket
import subprocess
import sys

import checkout
import factory_settings
import project_list
import update

PAGE, PROMPT = "place.md", "continue.md"
ADD = "python3 -B orchestrator/new-project.py CHECKOUT --check 'COMMAND'"
WIDTH = 100
# A line that tells what is wrong may fill two lines.
LONG = 2 * WIDTH
# Claude Code sets it while Remote Control is connected.
BRIDGE = "CLAUDE_CODE_BRIDGE_SESSION_ID"
PHONE = (
    "Phone may not reach this chat. Not listed in the Claude app? Then type /remote-control here"
)
# So much of a state page is read.
PAGE_SIZE = 10_000
SETUP = "python3 -B setup.py check"
DELEGATION = "delegation/delegation.py"
# The checks may ask the network too. They run at the same time as the question for a version.
CHECK_SECONDS = update.SESSION_SECONDS


def short(text, width=WIDTH):
    return project_list.short(text, width)


def first_line(folder):
    """Return the first line of the state page that is no heading."""
    try:
        text = project_list.beginning(folder / PAGE, PAGE_SIZE)
    except FileNotFoundError:
        return "No state page yet"
    except OSError as error:
        return f"The state page cannot be read: {error.strerror}"
    rows = text.decode("utf-8", errors="replace").splitlines()
    return next((row.strip() for row in rows if row.strip() and row[0] != "#"), "Empty state page")


def begun(numbers):
    """Return when the oldest of some processes began, or nothing when all have ended."""
    asked = ["ps", "-o", "lstart=", "-p", ",".join(numbers)]
    done = subprocess.run(
        asked,
        env=os.environ | {"LC_ALL": "C"},
        capture_output=True,
        text=True,
        check=False,
        timeout=project_list.SECONDS,
    )
    form = "%a %b %d %H:%M:%S %Y"
    times = [datetime.datetime.strptime(row.strip(), form) for row in done.stdout.splitlines()]
    return min(times).astimezone() if times else None


def last_sign(project):
    """Return the last round of a stopped project, or when its prompt was written."""
    for paths in (project.marks, [project.folder / PROMPT]):
        if times := [path.stat().st_mtime for path in paths if path.exists()]:
            return datetime.datetime.fromtimestamp(max(times)).astimezone()
    return None


def facts(project, standing=None):
    """Return what is known of a project now. A broken one has the state "broken" and a reason."""
    row = {"name": project.name, "checkout": project.checkout, "settings": project.settings}
    row["first"] = project.first
    try:
        if project.why:
            raise factory_settings.Refused(project.why)
        programs = project_list.live(project, standing)
        since = begun(programs) if programs else last_sign(project)
    except (factory_settings.Refused, OSError, subprocess.TimeoutExpired, ValueError) as error:
        return row | {"state": "broken", "why": project_list.reason(error)}
    return row | {
        "state": "working" if programs else "stopped",
        "since": since and since.isoformat(timespec="seconds"),
        "programs": programs,
        "page": first_line(project.folder),
    }


def prompt(projects, name):
    """Rebuild kit prompts from local state. Older projects supply their own text."""
    named = [project for project in projects if project.name == name]
    if not named:
        known = ", ".join(project.name for project in projects) or "none"
        raise factory_settings.Refused(f"REFUSED: no project {name} in the list. Known: {known}")
    if named[0].why:
        raise factory_settings.Refused(f"REFUSED: {name}: {named[0].why}")
    one = named[0]
    if project_list.state_owner.top(one.folder):
        from orchestrator import kit

        try:
            settings = kit.own(one.settings)
            try:
                saved = project_list.whole(one.folder / PROMPT)
            except (FileNotFoundError, UnicodeError):
                saved = ""
            return kit.present(settings, one.settings, saved=saved) + "\n"
        except (kit.Silent, OSError, ValueError, KeyError, TypeError) as error:
            raise factory_settings.Refused(
                f"REFUSED: {name}: {error}. Nothing started. Repair the project notes and queue"
            ) from error
    try:
        return project_list.whole(one.folder / PROMPT)
    except (OSError, ValueError) as error:
        raise factory_settings.Refused(f"REFUSED: {name} has no prompt: {error}") from error


def points(program, out, error="", code=0):
    """Keep instructions whole and strip terminal controls. An ok line needs no space."""
    rows = [short(row, len(row)) for row in out.splitlines() if row.strip()]
    rows = [row for row in rows if not re.match(r"ok\b", row, re.IGNORECASE)]
    errors = error.strip().splitlines()
    if code and (errors or not rows):
        why = errors[-1] if errors else f"code {code}"
        rows.append(f"{program} check: failed: {short(why, len(why))}")
    return rows


def setup_points(file):
    program = "setup.py"
    if not (update.ROOT / program).is_file():
        return [f"{program} check: this version does not have it"]
    try:
        done = subprocess.run(
            [sys.executable, "-B", update.ROOT / program, "check"], stdin=subprocess.DEVNULL,
            env=os.environ | {"FACTORY_MACHINE": str(file)},
            capture_output=True, text=True, errors="replace", timeout=CHECK_SECONDS, check=False,
        )  # fmt: skip
    except subprocess.TimeoutExpired:
        return [f"{program} check: no answer in {CHECK_SECONDS} seconds"]
    return points(program, done.stdout, done.stderr, done.returncode)


@contextlib.contextmanager
def questions(side):
    """Keep the delegation check under its lock until the whole screen has reached stdout."""
    program = update.ROOT / DELEGATION
    if not program.is_file():
        yield [f"{DELEGATION} check: this version does not have it"]
        return
    ours, theirs = socket.socketpair()
    with (
        ours,
        theirs,
        subprocess.Popen(
            [sys.executable, "-B", program, "check"],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            errors="replace",
            pass_fds=(theirs.fileno(),),
            env=os.environ | {"_START_DISPLAY_FD": str(theirs.fileno())},
        ) as child,
    ):
        theirs.close()
        done = side.submit(child.communicate)
        ours.settimeout(CHECK_SECONDS)
        try:
            with ours.makefile("r", encoding="utf-8") as channel:
                message = channel.readline()
        except TimeoutError:
            child.kill()
            done.result()
            yield [f"{DELEGATION} check: no answer in {CHECK_SECONDS} seconds"]
            return
        if not message:
            # A check that failed or ended without asking for a receipt.
            out, error = done.result()
            yield points(DELEGATION, out, error, child.returncode)
            return
        try:
            yield points(DELEGATION, json.loads(message))
            with contextlib.suppress(BrokenPipeError):
                ours.sendall(b"1")
        finally:
            ours.close()
            _, error = done.result()
        if child.returncode:
            print(
                error.strip() or f"{DELEGATION} check: failed to record questions", file=sys.stderr
            )


def version_now(file):
    """Return the status of the version. One that cannot be read is told and hides no project."""
    try:
        return update.check(file)
    except factory_settings.Refused as error:
        return {"status": "broken", "local": None, "why": project_list.reason(error)}


def running(version):
    """Name what runs: the version alone only for the unchanged commit of its release."""
    name, commit = f"Shoestring {version['local']}", version["commit_here"]
    if commit is None:
        return f"{name}, commit unknown"
    if version["on_release"] and not version["changed"]:
        return name
    if later := version["later"]:
        name += f" and {later} later commit{'s' if later > 1 else ''}"
    elif later is None:
        name += ", no release"
    elif not version["on_release"]:
        name += ", not the release"
    changes = ", with local changes" if version["changed"] else ""
    return f"{name}, {commit[:7]}{changes}"


def headlines(version):
    """Give the lines about the version."""
    if version["status"] == "broken":
        yield short(f"Shoestring BROKEN: {version['why']}", LONG)
        return
    yield running(version)
    if version["status"] == "setup-required":
        yield f"v{version['remote']} is out."
        yield "To follow releases, preview setup again: python3 -B setup.py apply --answers FILE"
    if version["status"] in ("blocked", "update-available"):
        news = version["changes"] or "CHANGELOG.md says nothing about it"
    if version["status"] == "blocked":
        yield f"v{version['remote']} is out: {news}"
        yield short(f"Update blocked: {version['why']}", LONG)
    if version["status"] == "update-available":
        yield f"Update available (v{version['local']} → v{version['remote']}): {news}"
        yield f"  After a yes: python3 -B update.py apply v{version['remote']} {version['commit']}"


def screen(version, checks, file, rows):
    """Give the lines for a person."""
    yield from headlines(version)
    yield from checks
    if os.environ.get("CLAUDECODE") == "1" and not os.environ.get(BRIDGE):
        yield PHONE
    yield ""
    if not rows:
        yield f"No project yet in {file}. Add one: {ADD}"
        return
    wide = max(len(short(row["name"])) for row in rows)
    for row in rows:
        name = f"{short(row['name']):<{wide}}"
        first = "goes first, " if row["first"] else ""
        if row["state"] == "broken":
            yield f"{name}  {short(f'{first}BROKEN: ' + row['why'], LONG - wide)}"
            continue
        since = f" since {row['since'][:16].replace('T', ' ')}" if row["since"] else ""
        yield f"{name}  {first}{row['state']}{since}  {short(row['checkout'])}"
        yield f"{'':<{wide}}  {short(row['page'], WIDTH - wide - 2)}"
    yield ""
    yield "The prompt to go on with one: python3 -B start.py NAME"
    yield "What every project works on: python3 -B overview.py"


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("name", nargs="?", help="print the prompt of this project")
    parser.add_argument("--settings", metavar="FILE", help="the settings file of the machine")
    parser.add_argument("--json", action="store_true", help="the facts for a program")
    words = parser.parse_args()
    if words.name and words.json:
        parser.error("NAME prints one prompt. It goes without --json")
    checkout.no_open_move()
    file = project_list.place(words.settings)
    if words.name:
        sys.stdout.write(prompt(project_list.read(file), words.name))
        return
    if not file.parent.is_dir():
        print(json.dumps({"set_up": False}) if words.json else f"not set up yet: {SETUP}")
        return
    with concurrent.futures.ThreadPoolExecutor() as side:
        asked = side.submit(version_now, file)
        setup = side.submit(setup_points, file)
        with questions(side) as pending:
            checks = setup.result() + pending
            rows = [facts(project) for project in project_list.read(file, checks)]
            version = asked.result()
            if words.json:
                known = {"set_up": True, "version": version, "checks": checks, "list": str(file)}
                print(json.dumps(known | {"projects": rows}, indent=1), flush=True)
            else:
                print("\n".join(screen(version, checks, file, rows)), flush=True)


if __name__ == "__main__":
    main()
