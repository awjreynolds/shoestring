"""Run unittest and write what happened to a file, only when the run has come to its end.

usage: recorded.py RECORD FILE [NAME]      (NAME is a class, or a class and a test)
An exit code does not say whether a test failed or never ran: a module that cannot be imported and
a process that ends early give the same codes. The record names each test that ran and each failure.
"""

import json
import os
import sys
import unittest
from pathlib import Path

NO_MODULE, FAILURE, ERROR = "unittest.loader._FailedTest", "failure", "error"
# These say that something else is wrong than what the test looks for.
NO_PROOF = {"ImportError", "ModuleNotFoundError", "TimeoutExpired"}


class Recorder(unittest.TextTestResult):
    def __init__(self, *words, **how):
        super().__init__(*words, **how)
        self.ran, self.wrong = {}, []

    def note(self, test, kind, error):
        # For a module that cannot be imported the reason stands in the last line.
        line = -1 if test.id().startswith(NO_MODULE) else 0
        words = (str(error[1]).strip().splitlines() or [""])[line]
        name = error[0].__name__
        self.wrong.append({"test": test.id(), "kind": kind, "type": name, "words": words})

    def startTest(self, test):
        super().startTest(test)
        # A module that cannot be imported comes as a test of this class.
        if not test.id().startswith(NO_MODULE):
            self.ran[test.id()] = True

    def addSkip(self, test, reason):
        super().addSkip(test, reason)
        self.ran.pop(test.id(), None)

    def addFailure(self, test, err):
        super().addFailure(test, err)
        self.note(test, FAILURE, err)

    def addError(self, test, err):
        super().addError(test, err)
        self.note(test, ERROR, err)

    def addSubTest(self, test, subtest, err):
        super().addSubTest(test, subtest, err)
        if err:
            self.note(test, FAILURE if issubclass(err[0], test.failureException) else ERROR, err)

    def addUnexpectedSuccess(self, test):
        super().addUnexpectedSuccess(test)
        self.note(test, FAILURE, (AssertionError, "unexpected success"))


def command(record, test):
    """Return the call for `FILE` or `FILE NAME`."""
    file, _, name = test.partition(" ")
    call = [sys.executable, "-B", str(Path(__file__).resolve()), str(record), file]
    return [*call, name] if name else call


def read(record):
    """Return the record of a run, or None when the run did not come to its end."""
    try:
        return json.loads(record.read_text(encoding="utf-8"))
    except (FileNotFoundError, ValueError):
        return None


def main():
    record, file, *name = sys.argv[1:]
    record, file = Path(record).resolve(), Path(file)
    # The tests see the path and the words that `python -m unittest` gives them.
    sys.path[0] = os.getcwd()
    sys.argv = ["python -m unittest", "discover", "-s", str(file.parent), "-p", file.name]
    for one in name:
        sys.argv += ["-k", f"*{file.stem}.{one}", "-k", f"*{file.stem}.{one}.*"]
    runner = unittest.TextTestRunner(resultclass=Recorder)
    result = unittest.main(module=None, argv=sys.argv, testRunner=runner, exit=False).result
    good = result.wasSuccessful()
    said = {"good": good, "ran": list(result.ran), "wrong": result.wrong}
    record.write_text(
        json.dumps(said), encoding="utf-8"
    )  # direct write: one run only, incomplete records fail the check
    sys.exit(not good)


if __name__ == "__main__":
    main()
