#!/bin/bash
# Print the last answer of a thread. usage: last.sh [--settings FILE] THREAD | --paths
set -euo pipefail
[[ ${1:-} != --settings ]] || shift 2
if [[ ${1:-} == --paths ]]; then exit; fi
t3 thread show "$1" --json 2>/dev/null | python3 -c '
import json, sys
def walk(x):
    if isinstance(x, dict):
        if x.get("role") == "assistant" and isinstance(x.get("text"), str): yield x["text"]
        for v in x.values(): yield from walk(v)
    elif isinstance(x, list):
        for v in x: yield from walk(v)
texts = list(walk(json.load(sys.stdin)))
print(texts[-1] if texts else "no reply")'
