"""Plant one fault at a time in a copy of a checkout and see whether the named test catches it.

usage: python3 -B door/faults.py TABLE [CHECKOUT] [--seconds N]
TABLE is a TOML file with one [[fault]] for each fault. All five keys are needed:
    name = "the limit is not kept"
    file = "loop/rounds.py"
    old = 'if age > LIMIT:'
    new = 'if False:'
    test = "loop/test_rounds.py Rounds.test_the_limit"    (or a class, or only the file)
The copy holds the files of CHECKOUT as they are now, without the ignored ones. No fault is planted
when a named test is red or missing without one, or when an old text is not there exactly once.
A fault is caught only when the named test ran and failed. When the run did not come to its end, a
module could not be imported or the test met a time limit of its own, the fault is not judged.
Exit 0: every fault has its line and was caught.
"""

import argparse
import shutil
import sys
import tempfile
from concurrent.futures import as_completed
from pathlib import Path

import bounded
import recorded

import factory_settings

FORM = {"fault": [dict.fromkeys(("name", "file", "old", "new", "test"), str)]}
JOBS = 6
GREEN, CAUGHT, BY_ERROR = "MISSED", "caught", "caught by an error"
TIME_LIMIT, NOT_JUDGED, NOTHING = "TIME LIMIT", "NOT JUDGED", "no test ran"


def copy(checkout, place):
    """Make a repository with the files of the checkout as they are now, committed or not."""
    bounded.git(checkout, "clone", "-q", "--no-hardlinks", "--no-checkout", ".", str(place))
    bounded.git(place, "remote", "remove", "origin")
    names = bounded.git(checkout, "ls-files", "-z", "--cached", "--others", "--exclude-standard")
    for name in set(names.split("\0")[:-1]):
        source, target = checkout / name, place / name
        if source.is_symlink() or source.is_file():
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, target, follow_symlinks=False)  # direct write: test copy
    bounded.git(place, "reset", "-q")


class Runner:
    def __init__(self, top, clean, seconds):
        self.top, self.clean, self.seconds = top, clean, seconds

    def run(self, label, test, fault=None):
        """Run a test in its own copy. Return the word for it and what the test said."""
        place, log = self.top / label, self.top / f"{label}.log"
        shutil.copytree(self.clean, place, symlinks=True)  # direct write: isolated test copy
        if fault:
            file = place / fault["file"]
            text = file.read_bytes().decode()
            file.write_bytes(
                text.replace(fault["old"], fault["new"]).encode()
            )  # direct write: inject a fault in the disposable copy
        record = self.top / f"{label}.json"
        code = bounded.run(recorded.command(record, test), place, self.seconds, log)
        shutil.rmtree(place, ignore_errors=True)
        return verdict(code, recorded.read(record))


def wrong_text(fault, clean):
    """Say why a fault cannot be planted, or nothing."""
    file = (clean / fault["file"]).resolve()
    if not file.is_relative_to(clean) or not file.is_file():
        return f"no file {fault['file']} in the checkout"
    text = file.read_bytes().decode(errors="replace")
    if (count := text.count(fault["old"]) if fault["old"] else 0) != 1:
        return f"the old text is there {count} times, not once"
    if fault["old"] == fault["new"]:
        return "the new text is the old text"
    if file.suffix == ".py":
        try:
            compile(text.replace(fault["old"], fault["new"]), fault["file"], "exec")
        except (SyntaxError, ValueError) as error:
            return f"with the new text the file is no Python: {error}"
    return ""


def verdict(code, record):
    """Return the word for a run and what the test said. Only a test that ran can catch a fault."""
    if code is None:
        return TIME_LIMIT, ""
    if record is None:
        return NOT_JUDGED, f"the tests did not come to their end, exit {code}"
    ran = [row for row in record["wrong"] if row["test"] in record["ran"]]
    judged = [row for row in ran if row["type"] not in recorded.NO_PROOF]
    for kind, word in ((recorded.FAILURE, CAUGHT), (recorded.ERROR, BY_ERROR)):
        for row in judged:
            if row["kind"] == kind:
                return word, words(row)
    if record["wrong"]:
        return NOT_JUDGED, words(record["wrong"][0])
    return (GREEN, "") if record["ran"] else (NOT_JUDGED, NOTHING)


def words(row):
    return f"{row['type']}: {row['words']}"[:110]


def wrong_test(test, word, error):
    """Say why a test is no proof, from its run without a fault, or nothing."""
    if word == GREEN:
        return ""
    if error == NOTHING:
        return f"no such test ran: {test}"
    if word == TIME_LIMIT:
        return f"without a fault this test ends in the time limit: {test}"
    return f"without a fault this test is red: {test} {error}".rstrip()


def refusals(faults, runner, pool):
    """Give each reason not to start."""
    names = [fault["name"] for fault in faults]
    yield from (f"two faults have the name: {name}" for name in names if names.count(name) > 1)
    for fault in faults:
        if why := wrong_text(fault, runner.clean):
            yield f"{fault['name']}: {why}"
    runs = {}
    for number, test in enumerate(dict.fromkeys(fault["test"] for fault in faults)):
        file = (runner.clean / test.partition(" ")[0]).resolve()
        if file.is_relative_to(runner.clean) and file.is_file():
            runs[test] = pool.submit(runner.run, f"clean-{number}", test)
        else:
            yield f"no such test ran: {test}"
    for test, run in runs.items():
        if why := wrong_test(test, *run.result()):
            yield why


def plant(faults, runner, pool):
    """Print one line for each fault as it ends. Return the verdict of each that has a line."""
    runs = {
        pool.submit(runner.run, f"fault-{number}", fault["test"], fault): (number, fault)
        for number, fault in enumerate(faults, 1)
    }
    lines = {}
    for run in as_completed(runs):
        number, fault = runs[run]
        try:
            word, error = run.result()
        except (OSError, shutil.Error) as reason:
            print(f"{number} could not run: {reason}", file=sys.stderr, flush=True)
            continue
        lines[fault["name"]] = word
        print(f"{number} {word}: {fault['name']} | {fault['test']} | {error}", flush=True)
    return lines


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("table", type=Path)
    parser.add_argument("checkout", type=Path, nargs="?", default=Path.cwd())
    parser.add_argument("--seconds", type=int, default=300, help="the time limit of each run")
    words = parser.parse_args()
    faults = factory_settings.read(words.table, FORM)["fault"]
    if not faults:
        sys.exit(f"REFUSED: {words.table} names no fault")
    checkout = Path(bounded.git(words.checkout, "rev-parse", "--show-toplevel"))
    with tempfile.TemporaryDirectory(prefix="faults-", ignore_cleanup_errors=True) as top:
        runner = Runner(Path(top).resolve(), Path(top).resolve() / "clean", words.seconds)
        copy(checkout, runner.clean)
        with bounded.workers(JOBS) as pool:
            if reasons := list(refusals(faults, runner, pool)):
                sys.exit("\n".join(["REFUSED, no fault was planted", *reasons]))
            lines = plant(faults, runner, pool)
    lost = [fault["name"] for fault in faults if fault["name"] not in lines]
    caught = sum(word in (CAUGHT, BY_ERROR) for word in lines.values())
    print(f"{len(faults)} faults, {len(lines)} lines, {caught} caught", flush=True)
    if lost:
        print("\n".join(f"NO LINE: {name}" for name in lost), flush=True)
    sys.exit(caught != len(faults))


if __name__ == "__main__":
    main()
