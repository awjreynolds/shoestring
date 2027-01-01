#!/usr/bin/env bash
# Join the base for work into the branch of a worktree, run the required checks and push.
# merge-when-green.py calls it; handover.py does it.
# usage: join-push.sh --settings FILE FOLDER | --settings FILE --paths
set -euo pipefail
exec python3 -B "$(dirname "$0")/handover.py" --join "$@"
