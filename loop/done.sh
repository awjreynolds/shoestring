#!/bin/bash
# Print the time, a file that names threads, the last answer of each thread, and the last starts.
# usage: done.sh [--settings FILE] TEXTFILE | --paths
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd -P)
if [[ ${1:-} == --settings ]]; then
  FACTORY_SETTINGS=$(realpath "$2")
  export FACTORY_SETTINGS
  shift 2
fi
folder=$(python3 -B - "$(dirname "$here")" <<'END'
import sys

sys.path.insert(0, sys.argv[1])
import factory_settings as settings

form = {"paths": {"folder": settings.PLACE, settings.OTHERS: str}}
print(settings.read(settings.chosen(), form)["paths"]["folder"])
END
)
# The count of the use is another program of this folder. Without it nothing is counted.
usage=$here/usage.py
if [[ ${1:-} == --paths ]]; then
  echo "read $folder/dispatch.log"
  [[ -f $usage ]] || exit 0
  exec python3 -B "$usage" --paths
fi
cd "$folder"
date +%H:%M
cat "$1"
for t in $(grep -oE 'mcp:[0-9a-f-]+' "$1"); do
  echo "== $t"
  bash "$here/last.sh" "$t"
done
tail -4 dispatch.log
[[ ! -f $usage ]] || python3 -B "$usage" | tail -1
