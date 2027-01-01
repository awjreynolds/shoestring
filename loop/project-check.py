"""Run the check of a project and end with the line that a hand-over and a merge ask for.

usage: project-check.py COMMAND BASE
COMMAND is one text for bash, as the user names it, for example 'npm test && npm run lint'. It runs
in the folder of the call. A pipe fails with any of its parts. BASE is the branch that the work goes
into; the command finds it in the variable BASE. When the command ends well, the last line is
REQUIRED CHECKS GREEN and the full commit, else it says why not.
"""

import os
import subprocess
import sys

BASH = ("/bin/bash", "-e", "-o", "pipefail", "-c")


def head():
    asked = ["git", "rev-parse", "HEAD"]
    return subprocess.run(asked, capture_output=True, text=True, check=True).stdout.strip()


def main():
    """Read the call, run the command and judge its end."""
    if len(sys.argv) != 3 or not sys.argv[1].strip():
        raise SystemExit(__doc__)
    command, base = sys.argv[1:]
    before, last = head(), ""
    env = {key: value for key, value in os.environ.items() if not key.startswith("FACTORY_")}
    with subprocess.Popen(
        [*BASH, command], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT, text=True, errors="replace", env=env | {"BASE": base},
    ) as child:  # fmt: skip
        for line in child.stdout:
            print(line, end="", flush=True)
            last = line.strip() or last
    if child.returncode:
        why = f"`{command}` ended with code {child.returncode}. Its last line: {last or 'none'}"
        sys.exit(f"\nREQUIRED CHECKS RED: {why}")
    if head() != before:
        sys.exit(f"\nREQUIRED CHECKS RED: `{command}` changed the commit {before}")
    print(f"\nREQUIRED CHECKS GREEN {before}")


if __name__ == "__main__":
    main()
