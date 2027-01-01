"""Say in a few lines why a hosted run is red.

Repeat it once if only a time limit or a refused download stopped it.
"""

import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import factory_settings

# Without the table no check sums up others, and no log line means a missing build.
FORM = {"red_runs?": {"summaries": [str], "missing_build": factory_settings.PATTERN}}
SETTINGS = factory_settings.read(factory_settings.chosen(), FORM).get("red_runs", {})
LINES = 5
WIDTH = 196  # Leave room for the four spaces before a reason.
BAD = {"failure", "cancelled", "timed_out", "startup_failure", "action_required", "stale"}
RED = {state.upper() for state in BAD} | {"ERROR"}
FINISHED = {"SUCCESS", "SKIPPED", "NEUTRAL"}
SUMMARIES = set(SETTINGS.get("summaries", []))
LIMIT = "stopped at its time limit"
UNBUILT = "needs a build that this job lacks"
CANCELLED = "cancelled before its end"
REFUSED = re.compile(
    r"The requested URL returned error: (?:403|429|5\d\d)|caused by: error during download"
    r"|Could not resolve host"
)
MISSING = re.compile(SETTINGS.get("missing_build", "(?!)"), re.MULTILINE)
HEAD = re.compile(r"(?:FAIL (?=\S)|NO JOB )")
DETAIL = re.compile(r"\berror:|\bFAIL\b|^##\[error\]", re.IGNORECASE)
LOCATION = re.compile(r"^\S+\.\w+: ")
EXIT = re.compile(r"^== exit (-?\d+)\b")
STAMP = re.compile(r"^\ufeff?\d{4}-\d\d-\d\dT[\d:.]+Z ?", re.MULTILINE)
COLOUR = re.compile(r"\x1b\[[\d;]*m")


def failed_steps(log):
    """Return the text of each step that ended with an error."""
    log = COLOUR.sub("", STAMP.sub("", log))
    steps = re.split(r"^##\[group\]Run ", log, flags=re.MULTILINE)
    if len(steps) == 1:
        # Plain output has no command heading. Keep its first line as evidence.
        return ["\n" + log.split("##[error]Process completed")[0]]
    return [step.split("##[error]Process completed")[0] for step in steps if "##[error]" in step]


def output(step):
    """Separate the runner's script and environment from the output of the failed command."""
    header, end, text = step.partition("##[endgroup]")
    if end:
        script = header.split("\nshell:", 1)[0].strip().splitlines()
        command = script[-1] if script else ""
    else:
        command, _, text = step.partition("\n")
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    # A long check prints each command and its exit before dumping the result file.
    for i in reversed(range(len(lines))):
        if (match := EXIT.match(lines[i])) and match[1] != "0":
            for j in reversed(range(i)):
                if lines[j].startswith("== "):
                    return lines[j][3:], lines[j + 1 : i], True
            return command, lines[:i], True
    return command, lines, False


def from_log(log):
    """Prefer the first diagnostic to later summaries of the same failure."""
    steps = failed_steps(log)
    if not steps:
        tail = COLOUR.sub("", STAMP.sub("", log)).strip().splitlines()
        return ["its log names no reason", *tail[-2:]]
    reasons = []
    for step in steps:
        command, lines, exited = output(step)
        text = "\n".join(lines)
        blocks = re.split(r"^(?=FAIL (?!:)\S|NO JOB )", text, flags=re.MULTILINE)
        heads = {
            block.splitlines()[0]: (f": {UNBUILT}" if MISSING.search(block) else "")
            for block in blocks
            if HEAD.match(block)
        }
        details = [
            line + heads.get(line, "") for line in lines if line in heads or DETAIL.search(line)
        ]
        if not heads and MISSING.search(text) and all(MISSING.search(line) for line in details):
            details = [UNBUILT]
        if not details and exited:
            details = lines[-1:]
        if not details:
            details = [line for line in lines if LOCATION.match(line)]
        if not details:
            details = ["its log names no reason", *lines[-2:]]
        reasons.append(details[0])
        if command:
            reasons.append(f"Run {command}")
        reasons.extend(details[1:])
    return reasons


def failed_jobs(jobs):
    failed = [job for job in jobs if job["conclusion"] in BAD]
    return [job for job in failed if job["name"] not in SUMMARIES] or failed


def job_reasons(jobs, api):
    """Read failed jobs for a notification. Never restart a run from a watcher."""
    lines = []
    for job in failed_jobs(jobs):
        number = job.get("id") or job.get("databaseId")
        if not number:
            continue
        try:
            reasons = why(job | {"id": number}, job["conclusion"] == "timed_out", api)
        except (OSError, ValueError):
            reasons = ["its log cannot be read"]
        lines.extend(f"{job['name']}: {line}" for line in dict.fromkeys(reasons))
        if len(lines) >= LINES:
            break
    return short(lines)


def at_limit(job, api):
    """Whether GitHub stopped a job at its time limit.

    Such a job looks cancelled, only its annotation says why.
    """
    if job["conclusion"] == "timed_out":
        return True
    if job["conclusion"] != "cancelled":
        return False
    notes = json.loads(api(f"check-runs/{job['id']}/annotations"))
    return any("exceeded the maximum execution time" in note["message"] for note in notes)


def why(job, limit, api):
    if limit:
        return [LIMIT]
    if job["conclusion"] == "cancelled":
        return [CANCELLED]
    try:
        return from_log(api(f"actions/jobs/{job['id']}/logs"))
    except RuntimeError as error:
        return [f"its log cannot be read: {error}"]


def short(lines):
    """Keep at most LINES lines."""
    lines = [" ".join(line.splitlines())[:WIDTH] for line in lines]
    if len(lines) > LINES:
        lines = [*lines[: LINES - 1], f"and {len(lines) - LINES + 1} more"]
    return lines


def explain(run, api, restart):
    """Return the reasons of a red run, or None while it runs again or its end is needed first.

    `restart` starts the failed jobs of an attempt again, once, and says whether the next attempt
    may still come. It is called only when every failed job was stopped at the limit or names a
    refused download as its reason, and the run is in its first attempt.
    """
    facts = json.loads(api(f"actions/runs/{run}"))
    jobs = json.loads(api(f"actions/runs/{run}/jobs?per_page=100"))["jobs"]
    jobs = failed_jobs(jobs)
    reasons = [why(job, at_limit(job, api), api) for job in jobs]
    passing = [
        lines == [LIMIT]
        or (
            any(REFUSED.search(line) for line in lines if not line.startswith("Run "))
            and not any(HEAD.match(line) for line in lines)
        )
        for lines in reasons
    ]
    if (not jobs or any(passing)) and facts["status"] != "completed":
        return None
    if facts["conclusion"] == "success":
        return None
    if not jobs:
        return [f"the run ended as {facts['conclusion']} without a red job"]
    if all(passing) and facts["run_attempt"] == 1 and restart(run, 1):
        return None
    return [
        f"{job['name']}: {line}"
        for job, lines in zip(jobs, reasons)
        for line in dict.fromkeys(lines)
    ]


def newest(rows):
    """Leave out a check that ran again in a later run of the same workflow.

    A check without a run number always counts.
    """
    last = {}
    for row in rows:
        run = re.search(r"/runs/(\d+)/job/(\d+)", row.get("detailsUrl") or "")
        order = tuple(map(int, run.groups())) if run else None
        key = (row.get("workflowName"), row.get("name")) if run else object()
        if key not in last or order > last[key][0]:
            last[key] = order, row
    return [row for _, row in last.values()]


def results(view):
    """Return the results of each check by its name, and the names of the red ones."""
    checks = {}
    for row in newest(view["statusCheckRollup"]):
        name = row.get("name") or row.get("context")
        checks.setdefault(name, []).append(row.get("conclusion") or row.get("state") or "")
    return checks, sorted(name for name, states in checks.items() if RED.intersection(states))


if __name__ == "__main__":
    if not factory_settings.wants_paths():
        sys.exit("merge-when-green.py calls this. Alone it only knows --paths")
    factory_settings.show([], [])
