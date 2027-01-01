"""For the tests of the long checks: private projects and a stand-in for gh. Nothing reaches GitHub.

`github/OWNER/NAME.json` is what GitHub says about one repository. The calls go to `calls`.
"""

import contextlib
import datetime
import fcntl
import importlib.util
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

from world import PATIENCE, waited_for

HERE = Path(__file__).resolve().parent
A, B, D, P = "a" * 40, "b" * 40, "d" * 40, "c" * 64
WORKFLOW = "long.yml"
OTHER = ".github/workflows/checks.yml"
# The list of this machine in most tests: 16 machines for long checks and one that stays free.
SIXTEEN = "[github]\nmachines = 17\n"
SUITES = {"slow-b": 1, "build": 1, "slow-a": 16}
FAKE = """#!{python} -ISB
import fcntl, json, os, pathlib, re, sys, time
root, a = pathlib.Path({root!r}), sys.argv[1:]
if a[0] == "api":
    repo = "/".join(a[1].split("?")[0].split("/")[1:3])
elif "-R" in a:
    repo = a[a.index("-R") + 1]
else:
    sys.exit("no repository named")
lock = (root / "gh.lock").open("a")
fcntl.flock(lock, fcntl.LOCK_EX)
with (root / "calls").open("a") as out:
    out.write(json.dumps([repo, *a]) + "\\n")
place = root / "github" / (repo + ".json")
w = json.loads(place.read_text())
def fail(text):
    sys.exit(text)
def keep():
    new = place.with_suffix(".new")
    new.write_text(json.dumps(w))
    new.replace(place)
def pick(row, names):
    return {{name: row[name] for name in names.split(",")}}
def pages(rows, line):
    # As gh does: without --paginate only the first page, and never more than 100 rows in one.
    given = re.search("per_page=([0-9]+)", a[1])
    size = min(int(given[1]) if given else 30, 100)
    for first in range(0, len(rows) or 1, size):
        if a[3:4] == ["--jq"] and "total_count" in a[4]:
            print("all", len(rows) + w["short"], sep="\\t")
        for row in rows[first:first + size]:
            print(line(row))
        if "--paginate" not in a:
            break
def tell(row):
    fields = a[a.index("--jq") + 1].split("[]|[")[1].split("])")[0].split(",")
    return "\\t".join(str(row[field]) for field in fields)
def shown(rows):
    return {{n: row for n, row in rows.items() if n not in w["hidden"]}}
def long(row):
    return row.get("path", "/{workflow}").endswith("/{workflow}")
if w["down"]:
    fail("error connecting to api.github.com")
if a[0] == "api":
    path, _, query = a[1].removeprefix(f"repos/{{repo}}").strip("/").partition("?")
    if path == "":
        if w["gone"]:
            fail("gh: Not Found (HTTP 404)")
        print({{".private": json.dumps(w["private"]), ".full_name": repo}}[a[3]])
    elif path.startswith("commits/"):
        if path[8:] not in w["exists"]:
            fail("gh: No commit found for SHA (HTTP 422)")
        print(path[8:])
    elif path == "branches":
        pages(list(w["branches"].items()), "\\t".join)
        if w["turns"]:
            w["private"] = True
            keep()
    elif path.startswith("compare/"):
        print("ahead" if path[8:] in w["contains"] else "diverged")
    elif path.endswith("/artifacts"):
        pages(w["runs"][path.split("/")[2]]["names"], str)
    elif path == "actions/workflows/{workflow}/runs":
        pages([{{".id": n, ".display_title": row["displayTitle"], ".status": row["status"],
                '.conclusion // ""': row.get("conclusion", "")}}
               for n, row in reversed(shown(w["runs"]).items()) if long(row)], tell)
    elif path == "actions/runs":
        key, _, value = query.split("&")[0].partition("=")
        found = []
        for number, row in shown(w["runs"]).items():
            made = row["createdAt"] >= value.removeprefix("%3E%3D")
            if row["status"] == value or key == "created" and made:
                own = row.get("path", ".github/workflows/{workflow}")
                found.append({{".id": number, ".path": own, ".status": row["status"],
                              ".display_title": row["displayTitle"]}})
        pages(found, tell)
        for number in w.pop("moves", []):
            w["runs"][str(number)]["status"] = "in_progress"
        keep()
    elif re.fullmatch("actions/runs/[0-9]+/jobs", path):
        pages([{{".id": n, ".status": job["status"], '.conclusion // ""': job.get("conclusion", ""),
                ".name": job.get("name", ""), ".created_at": job.get("made", ""), '.started_at // ""': job.get("startedAt", "")}}
               for n, job in enumerate(w["runs"][path.split("/")[2]].get("jobs", []))], tell)
    else:
        fail("unknown " + path)
elif a[:2] == ["run", "list"]:
    if a[a.index("--workflow") + 1] != "{workflow}":
        fail("another workflow")
    if not w["workflow"]:
        fail("HTTP 404: workflow {workflow} not found on the default branch")
    print(json.dumps([
        pick(row, "createdAt,displayTitle,event,headBranch,status,url") | {{"databaseId": int(n)}}
        for n, row in sorted(shown(w["runs"]).items(), key=lambda run: run[1]["createdAt"])[::-1]
        if long(row)
    ][:int(a[a.index("--limit") + 1]) if "--limit" in a else 20]))
elif a[:2] == ["run", "view"]:
    if w["unseen"]:
        fail("failed to get run: HTTP 404: Not Found")
    run = w["runs"][a[2]]
    print(json.dumps({{k: v for k, v in run.items() if k not in ("files", "names")}}))
elif a[:2] == ["run", "cancel"]:
    pass
elif a[:2] == ["run", "download"]:
    if w["nofiles"]:
        fail("error downloading")
    folder = pathlib.Path(a[a.index("-D") + 1])
    folder.mkdir(parents=True)
    file = w["runs"][a[2]]["files"][a[a.index("-n") + 1]]
    (folder / "result.json").write_text(json.dumps(file))
elif a[:2] == ["workflow", "run"]:
    if w["refuse"]:
        fail(w["refuse"])
    v = dict(x.split("=") for x in a if "=" in x)
    number = str(w["next"])
    w["next"] += 1
    url = f"https://github.com/{{repo}}/actions/runs/{{number}}"
    now = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    w["runs"][number] = dict(
        attempt=1, conclusion="", createdAt=now, event="workflow_dispatch",
        displayTitle=f"long-checks {{v['suite']}} {{v['commit']}} {{v['request']}}",
        headBranch=a[a.index("--ref") + 1], jobs=[], status="queued", url=url, names=[], files={{}},
    )
    if w["late"]:
        w["hidden"].append(number)
    w["runs"] |= w.pop("arrive", {{}})
    keep()
    if w["lose"]:
        fail("connection reset")
    print(url)
else:
    fail("unknown command")
"""
SETTINGS = """repository = "{repository}"
[threads]
word = "{word}"
title = "a key of another program"
[paths]
folder = "{top}/state"
goal = "{top}/goal.md"
dot_inbox = "{top}/dot-inbox"
checks_lock = "a key of another program"
[lead]
folder = "{top}/lead"
[train]
work = "next"
release = "main"
[dot]
order = "{top}/drive/to-dot.md"
labels = ["a key of another program"]
[machines]
workflow = "long.yml"
title = "a key of another program"
[[machines.needs]]
base = "next"
suites = ["build"]
changed = ".*"
[hosted]
name = "long-checks"
[hosted.suites]
slow-b = 1
build = 1
slow-a = 16
"""


def iso(minutes=0):
    """Return a time some minutes ago as GitHub writes it."""
    when = datetime.datetime.now(datetime.UTC) - datetime.timedelta(minutes=minutes)
    return when.strftime("%Y-%m-%dT%H:%M:%SZ")


def result(commit=A, suite="build", part=1, parts=1):
    """Return a good result file."""
    return {
        "commit": commit,
        "suite": suite,
        "part": part,
        "parts": parts,
        "minutes": 40.5,
        "peakMemoryMiB": 8000,
        "commands": [
            {"command": "make build", "exitCode": 0, "minutes": 40},
            {"command": "test", "exitCode": 0, "minutes": 0.5},
        ],
    }


def remove(folder):
    """Remove a folder of a test. A question of a killed program can still write there."""
    for _ in range(PATIENCE * 10):
        with contextlib.suppress(OSError):
            return shutil.rmtree(folder)
        time.sleep(0.1)
    shutil.rmtree(folder)


class Project:
    """One project: its settings, its state, its page, and what GitHub says about it."""

    def __init__(self, root, name, word="Job", text=SETTINGS, owner="own"):
        self.root, self.name, self.repository = root, name, f"{owner}/{name}"
        self.top = root / name
        self.home, self.drive = self.top / "state", self.top / "drive"
        for folder in (self.home / "inbox", self.drive, root / "github" / owner):
            folder.mkdir(parents=True, exist_ok=True)
        self.settings = self.top / "project.toml"
        filled = text.format(top=self.top, repository=self.repository, word=word)
        self.settings.write_text(filled)
        self.place = root / "github" / f"{self.repository}.json"
        flags = ["down", "gone", "refuse", "lose", "nofiles", "late", "private", "turns", "unseen"]
        self.put(
            dict.fromkeys(flags, False)
            | {
                "workflow": True,
                "hidden": [],
                "short": 0,
                "exists": [A, B, D],
                "branches": {"main": A, "topic": B, f"dot/77-{P[:12]}": D},
                "contains": [],
                "runs": {},
                "moves": [],
                "next": 500,
            }
        )
        self.fresh()

    def fresh(self):
        """Load the program again, as after a restart."""
        os.environ["FACTORY_SETTINGS"] = str(self.settings)
        spec = importlib.util.spec_from_file_location("hosted", HERE / "hosted.py")
        self.m = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.m)

    def world(self):
        return json.loads(self.place.read_text())

    def put(self, world):
        new = self.place.with_suffix(".put")
        new.write_text(json.dumps(world))
        new.replace(self.place)

    def set(self, **values):
        self.put(self.world() | values)

    def calls(self, *start):
        log = self.root / "calls"
        rows = [json.loads(line) for line in log.read_text().splitlines()] if log.exists() else []
        own = [row[1:] for row in rows if row[0] == self.repository]
        return [row for row in own if row[: len(start)] == list(start)]

    def starts(self):
        calls = self.calls("workflow", "run")
        words = ("commit=", "suite=")
        return [[w.split("=")[1] for w in call if w.startswith(words)] for call in calls]

    def queue(self):
        path = self.home / "hosted-queue.json"
        return json.loads(path.read_text()) if path.exists() else {"asked": []}

    def write_queue(self, table):
        (self.home / "hosted-queue.json").write_text(json.dumps(table))

    def results(self):
        path = self.home / "hosted-results.json"
        return json.loads(path.read_text()) if path.exists() else []

    def goal(self):
        path = self.top / "goal.md"
        return path.read_text() if path.exists() else ""

    def inbox(self, number):
        path = self.home / f"inbox/{number}.md"
        return path.read_text() if path.exists() else ""

    def runs(self, number, title, status="in_progress", **fields):
        """Let GitHub have a run that somebody else started."""
        world = self.world()
        world["runs"][str(number)] = {
            "status": status,
            "displayTitle": title,
            "createdAt": iso(5),
            "event": "workflow_dispatch",
            "headBranch": "main",
            "url": "u",
        } | fields
        self.put(world)

    def ordinary(self, number, *jobs, status="in_progress", **fields):
        """Let GitHub have a run that is no long check, with jobs in these states."""
        jobs = [{"status": job} if isinstance(job, str) else job for job in jobs]
        self.runs(number, "Fix a thing", status, path=OTHER, jobs=jobs, **fields)

    def end(self, number=500, conclusion="success", **fields):
        """Let a run end well, unless the words say otherwise."""
        world = self.world()
        run = world["runs"][str(number)]
        _, suite, commit, *_ = run["displayTitle"].split()
        parts = self.m.SUITES[suite]
        names = [f"long-checks-{suite}-{part}-of-{parts}" for part in range(1, parts + 1)]
        jobs = [f"{suite} {part} of {parts}" for part in range(1, parts + 1)]
        job = {"status": "completed", "conclusion": "success"}
        job |= {"startedAt": iso(48), "completedAt": iso(0)}
        run.update(
            status="completed",
            conclusion=conclusion,
            names=names,
            files={name: result(commit, suite, n, parts) for n, name in enumerate(names, 1)},
            jobs=[
                {**job, "name": name} for name in ["Accept the request", *jobs, "Every part ran"]
            ],
        )
        run.update(fields)
        self.put(world)
        return run

    def alive(self):
        """Hold the lock of `hosted.py run` as a live program does. The caller ends it."""
        lock = (self.home / "hosted-run.lock").open("w")
        fcntl.flock(lock, fcntl.LOCK_EX)
        return lock

    def start(self, *words, code=""):
        """Start the program as its own process. `code` runs in it before the program."""
        program = str(HERE / "hosted.py")
        command = [program, "--settings", str(self.settings), *words]
        if code:
            folders = [str(HERE), str(HERE.parent)]
            code = (
                f"import runpy, sys\nsys.path[:0] = {folders!r}\nsys.argv = {command!r}\n{code}\n"
            )
            command = ["-c", f"{code}runpy.run_path({program!r}, run_name='__main__')"]
        return subprocess.Popen(
            [sys.executable, "-B", *command],
            env={key: v for key, v in os.environ.items() if key != "FACTORY_SETTINGS"},
            cwd=self.root,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )

    def call(self, *words):
        """Run a short call to its end and return its code and both outputs."""
        child = self.start(*words)
        try:
            said = child.communicate(timeout=PATIENCE)
        except subprocess.TimeoutExpired:
            child.kill()
            child.communicate()
            raise
        return child.returncode, *said


class World(unittest.TestCase):
    """A test with the list of this machine and one project in it."""

    def setUp(self):
        self.root = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(remove, self.root)
        (self.root / "bin").mkdir()
        tool = self.root / "bin/gh"
        code = FAKE.format(python=sys.executable, root=str(self.root), workflow=WORKFLOW)
        tool.write_text(code)
        tool.chmod(0o755)
        old = dict(os.environ)
        self.addCleanup(lambda: (os.environ.clear(), os.environ.update(old)))
        self.list = self.root / "machine.toml"
        path = f"{self.root / 'bin'}:{os.environ['PATH']}"
        os.environ.update(PATH=path, HOME=str(self.root), FACTORY_MACHINE=str(self.list))
        self.projects = []
        self.one = self.add("large")
        self.m = self.one.m

    def add(self, name, listed=True, **more):
        """Make a project, put it into the list and return it."""
        project = Project(self.root, name, **more)
        if listed:
            self.projects.append(project)
        self.write_list()
        return project

    def write_list(self, first=SIXTEEN):
        rows = [
            f'[[projects]]\nname = "{one.name}"\nslots = 1\nsettings = "{one.settings}"\n'
            for one in self.projects
        ]
        self.list.write_text(first + "".join(rows))

    def live(self, project):
        """Let the program of a project live until the test ends or closes it."""
        lock = project.alive()
        self.addCleanup(lock.close)
        return lock

    @staticmethod
    def quiet(project):
        """Do one round and return what it printed."""

        with contextlib.redirect_stdout(io.StringIO()) as out:
            project.m.step()
        return out.getvalue()

    @staticmethod
    def look(project):
        """Count the other projects as a round does, without its words."""
        with contextlib.redirect_stdout(io.StringIO()):
            return project.m.runners.look_around(project.m.ME, project.m.tell)

    def until(self, check):
        end = time.monotonic() + PATIENCE
        while not check():
            if time.monotonic() >= end:
                self.fail(f"after {PATIENCE} s it did not happen: {waited_for(check)}")
            time.sleep(0.02)
