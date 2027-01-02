"""For the tests of the merge program: two real repositories, and stand-ins for GitHub and T3."""

import contextlib
import functools
import importlib.util
import io
import itertools
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import types
import unittest
import unittest.mock
from pathlib import Path

from git_for_tests import CLONE, INIT
from project import github

HERE = Path(__file__).resolve().parent
SETTINGS = (
    """repository = "owner/name"
checkout = "{0}/checkout"
[lead]
folder = "{0}/lead"
[paths]
folder = "{0}/state"
goal = "{0}/goal.md"
worktrees = "{0}/trees"
threads = "a key of another program"
[train]
work = "trunk"
release = "stable"
always = ["Links", "Pins"]
digests = ["docs/evidence.json", "site/reviewed.json"]
check_files = '\\.github/.*|releases\\.json|docs/pins/(?:runs\\.json|passes/.*)"""
    """|scripts/(?:checks|pins|tests)\\.py'
[handover]
join = ["a key of another program"]
check = ["python3", "-B", "scripts/checks.py", "--base"]
[machines]
workflow = "long-checks.yml"
title = 'long-checks (\\S+) ([0-9a-f]{{40}})(?: \\S+)?'
run_minutes = 240
[[machines.needs]]
base = "trunk"
suites = ["long-files"]
changed = '(?:Core|plans)/.*(?<!\\.md)|.*\\.lean|lean-toolchain|lake-manifest\\.json'
[[machines.needs]]
base = "stable"
suites = ["slow-a", "slow-b", "slow-c"]
changed = '.*'
[red_runs]
summaries = ["Summary", "Every part"]
missing_build = """
    + "'''of module \\S+ does not exist|^NO JOB .*needs a build|compiler: command not found'''\n"
)


def load(name, settings):
    """Load the merge program as a module that reads these settings."""
    os.environ["FACTORY_SETTINGS"] = str(settings)
    found = importlib.util.spec_from_file_location(name, HERE / "merge-when-green.py")
    module = importlib.util.module_from_spec(found)
    found.loader.exec_module(module)
    return module


# Ignore the Git settings of this machine.
os.environ |= {"GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_SYSTEM": os.devnull}
ORIGIN = "ssh://github.com/owner/name.git"
HELD = tempfile.TemporaryDirectory(prefix="merge-settings-")
OWN = Path(HELD.name).resolve()
(OWN / "state").mkdir()
(OWN / "lead").mkdir()
(OWN / "lead/grants.md").touch()
os.environ |= github(OWN, OWN)
os.environ["FACTORY_MACHINE"] = str(OWN / "no-list.toml")
(OWN / "factory.toml").write_text(SETTINGS.format(OWN))
sys.path.insert(0, str(HERE))
m = load("merge_program", OWN / "factory.toml")
H = "a" * 40


def view(**k):
    d = {
        "url": "https://github.com/owner/name/pull/1",
        "headRefOid": H,
        "state": "OPEN",
        "mergeable": "MERGEABLE",
        "mergeStateStatus": "CLEAN",
        "baseRefName": "trunk",
        "isCrossRepository": False,
        "isDraft": False,
        "statusCheckRollup": [{"name": n, "conclusion": "SUCCESS"} for n in sorted(m.ALWAYS)],
    }
    d.update(k)
    return d


def also(name, result):
    return view(
        statusCheckRollup=view()["statusCheckRollup"] + [{"name": name, "conclusion": result}]
    )


PROGRAM = """import pathlib, subprocess, sys
total = sum(int(p.read_text()) for p in pathlib.Path(".").glob("part-*"))
head = subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()
print(f"REQUIRED CHECKS GREEN {head}" if total < 2 else f"FAIL total {total}"); sys.exit(total > 1)
"""


CLOCK = itertools.count(1_790_000_000)


def tick():
    """Move the clock of git on by a second.

    Two commits with the same content differ, as they do in rounds that are 45 seconds apart.
    """
    now = f"{next(CLOCK)} +0000"
    os.environ |= {"GIT_AUTHOR_DATE": now, "GIT_COMMITTER_DATE": now}


def later_step(green, tested, step=m.step):
    tick()
    step(green, tested)


m.step = later_step


# Keep the unwrapped functions across subtests that call setUp again.
git_command, check_address, run_checks = m.git, m.strangers, m.fault


class Harness(unittest.TestCase):
    """Two real repositories. Only GitHub's own answers are replaced."""

    def setUp(self):
        self.top = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        os.environ["HUB"] = str(self.top)
        self.origin, m.CHECKOUT = self.top / "owner/name", self.top / "checkout"
        m.APPROVED, m.LOG, m.STATE, m.HALT = (
            self.top / name for name in ("a.json", "log", "train.json", "halt")
        )
        self.trains_, self.texts, self.closed, self.asked = {}, {}, {}, []
        self.repositories(OWN / self.template)
        self.start = self.ref("refs/heads/trunk")
        self.reuse_answers()
        self.calls, self.heads, self.merged, self.states, self.tests = [], {}, [], {}, []
        self.addCleanup(setattr, m, "fault", run_checks)
        m.fault = lambda *a: self.tests.append(a) or run_checks(*a)
        m.gh, m.t3 = self.gh, lambda *a: []

    template = "template"

    def ref(self, name):
        """The private origin uses loose refs. Fall back to Git for packed ones."""
        path = self.origin / ".git" / name
        if path.is_file():
            return path.read_text().strip()
        packed = self.origin / ".git/packed-refs"
        if packed.exists() and f" {name}\n" in packed.read_text():
            return self.git("rev-parse", name)
        return None

    def reuse_answers(self):
        """Ask Git once per distinct input. Never remember a push or a failed command."""
        config = m.CHECKOUT / ".git/config"
        original = config.read_bytes()
        answers = {}

        def unchanged(folder):
            return folder == m.CHECKOUT and config.read_bytes() == original

        @functools.cache
        def address(folder, repository):
            return check_address(folder, repository)

        def strangers(folder, repository):
            ask = address if unchanged(folder) else check_address
            return ask(folder, repository)

        def git(*args, where=None):
            if where or not unchanged(m.CHECKOUT):
                return git_command(*args, where=where)
            if args[:-1] in (("ls-remote", "origin"), ("ls-remote", "--exit-code", "origin")):
                # GitHub is a local repository. Read exact branch tips afresh, including
                # pushes made between two looks. Leave patterns and errors to Git.
                name = args[-1]
                if re.fullmatch(r"refs/heads/[\w./-]+", name) and not strangers(m.CHECKOUT, m.REPO):
                    if tip := self.ref(name):
                        return f"{tip}\t{name}"
                    if "--exit-code" not in args:
                        return ""
            if args[:4] != ("fetch", "-q", "--no-write-fetch-head", "origin"):
                return git_command(*args)
            names = args[4:]
            refs = [self.origin / ".git" / name for name in names]
            if not all(p.is_file() for p in refs):
                return git_command(*args, where=where)
            values = tuple(p.read_bytes() for p in refs)
            key = args, values
            if key in answers:
                # A join may have moved the local tracking branch since our last fetch.
                base = names[0].removeprefix("refs/heads/")
                local = m.CHECKOUT / ".git/refs/remotes/origin" / base
                if not local.is_file() or local.read_bytes() != values[0]:
                    return git_command(*args)
            if key not in answers:
                answers[key] = git_command(*args)
            return answers[key]

        self.enterContext(unittest.mock.patch.object(m, "strangers", strangers))
        self.enterContext(unittest.mock.patch.object(m, "git", git))
        self.merged_into = functools.cache(self.is_ancestor)

    def repositories(self, template):
        """Copy the two repositories that each test starts with. The first test makes them."""
        if not template.exists():
            self.origin.mkdir(parents=True)
            self.git(*INIT, "-q", "-b", "trunk")
            self.put("scripts/checks.py", PROGRAM)
            self.put("part-0", "0")
            self.commit("start")
            subprocess.run(["git", *CLONE, "-q", self.origin, m.CHECKOUT], check=True)
            kept = {"user.name": "t", "user.email": "t@localhost", "remote.origin.url": ORIGIN}
            for key, value in kept.items():
                subprocess.run(["git", "config", key, value], cwd=m.CHECKOUT, check=True)
            self.more_files()
            for place in (self.origin, m.CHECKOUT):
                shutil.copytree(place, template / place.relative_to(self.top))
            return
        shutil.copytree(template, self.top, dirs_exist_ok=True)

    def more_files(self):
        """Extra files for the template of a train."""

    def git(self, *a):
        return subprocess.check_output(
            ["git", "-c", "user.name=t", "-c", "user.email=t@localhost", *a],
            cwd=self.origin,
            text=True,
        ).strip()

    def put(self, name, text):
        (self.origin / name).parent.mkdir(parents=True, exist_ok=True)
        (self.origin / name).write_text(text)

    def commit(self, words):
        tick()
        self.git("add", "-A")
        self.git("commit", "-qm", words)
        return self.git("rev-parse", "HEAD")

    def pull(self, number, files, start=None):
        """Write a real pull ref with its files in one Git call, without checking out either tip."""
        tick()
        lines = [
            f"commit refs/pull/{number}/head",
            "mark :1",
            f"committer t <t@localhost> {os.environ['GIT_COMMITTER_DATE']}",
            f"data {len('change ' + number)}",
            f"change {number}",
            f"from {start or self.start}",
        ]
        for name, text in files.items():
            lines.extend([f"M 100644 inline {name}", f"data {len(text.encode())}", text])
        lines.extend(["", "get-mark :1", "done", ""])
        self.heads[number] = subprocess.check_output(
            ["git", "fast-import", "--quiet", "--force"],
            input="\n".join(lines),
            cwd=self.origin,
            text=True,
        ).strip()
        return self.heads[number]

    def is_ancestor(self, commit, tip):
        return (
            subprocess.run(
                ["git", "merge-base", "--is-ancestor", commit, tip],
                cwd=self.origin,
                capture_output=True,
                check=False,
            ).returncode
            == 0
        )

    def shown(self, number):
        """What GitHub says about a pull request. It is merged once its head is in its base."""
        d = view(
            **(
                {
                    "headRefOid": self.heads[number],
                    "headRefName": self.trains_.get(number, f"branch-{number}"),
                    "url": f"https://github.com/owner/name/pull/{number}",
                }
                | self.states.get(number, {})
            )
        )
        tip = self.ref(f"refs/heads/{d['baseRefName']}")
        if (
            tip
            and "state" not in self.states.get(number, {})
            and self.merged_into(d["headRefOid"], tip)
        ):
            d["state"] = "MERGED"
        return d

    def gh(self, *a):
        self.calls.append(a)
        option = lambda name: a[a.index(name) + 1]
        if a[:2] == ("pr", "list"):
            return json.dumps(
                [
                    {"number": int(n), "isCrossRepository": False}
                    for n, name in self.trains_.items()
                    if "--head" in a and name == option("--head")
                ]
            )
        if a[:2] == ("pr", "create"):
            number = str(900 + len(self.trains_))
            name = self.trains_[number] = option("--head")
            self.texts[number] = option("--title"), option("--body")
            self.heads[number] = self.git("rev-parse", f"refs/heads/{name}")
            self.git("update-ref", f"refs/pull/{number}/head", self.heads[number])
            return f"https://github.com/owner/name/pull/{number}\n"
        if a[:2] == ("pr", "close"):
            self.states[a[2]] = {"state": "CLOSED"}
            self.closed[a[2]] = option("--comment")
            return ""
        if a[1] == "view":
            return json.dumps(self.shown(a[2]))
        now = self.shown(a[2])
        self.assertEqual(a[:5], ("pr", "merge", a[2], "--merge", "--match-head-commit"))
        if (now["state"], now["headRefOid"]) != ("OPEN", a[5]):
            raise RuntimeError("Head branch was modified. Review and try the merge again.")
        self.git("checkout", "-q", now["baseRefName"])
        self.git(
            "merge", "-q", "--no-ff", "-m", f"Merge pull request #{a[2]} from x", self.heads[a[2]]
        )
        self.git("checkout", "-q", "trunk")
        self.merged += (
            re.findall(r"#(\d+) at", self.texts[a[2]][1]) if a[2] in self.texts else [a[2]]
        )
        self.asked.append(a[2])
        return ""

    def look(self, times=6):
        green, tested = set(), set()
        for _ in range(times):
            m.step(green, tested)

    def approve(self, number, *words):
        with (
            contextlib.redirect_stdout(io.StringIO()) as out,
            unittest.mock.patch.object(
                sys,
                "argv",
                ["x", "approve", number, self.heads[number], "--reviewer", "mcp:reader", *words],
            ),
        ):
            try:
                m.main()
            except SystemExit as stop:
                return out.getvalue() + str(stop)
        return out.getvalue()


JOIN = """set -e
[ "$1" = --settings ]; cd "$3"; echo x >> "%(calls)s"
git fetch -q origin
%(before)s
git -c user.name=t -c user.email=t@l merge -q --no-ff --no-commit origin/trunk >/dev/null || true
git checkout -q --ours site/reviewed.json 2>/dev/null || true
echo "digest $(git rev-parse MERGE_HEAD)" > site/reviewed.json
%(more)s
git add -A; git -c user.name=t -c user.email=t@l commit -qm joined
%(end)s
git push -q origin HEAD
"""


class Train(Harness):
    template = "train-template"

    def more_files(self):
        self.put("site/reviewed.json", "start\n")
        self.put("source", "1\n2\n3\n4\n5\n6\n7\n8\n9\n")
        self.commit("more")

    def setUp(self):
        super().setUp()
        m.JOIN, self.joined = self.top / "join.sh", self.top / "joined"
        self.script()
        self.branches, self.runs, self.started, self.again, self.cancelled, self.ids = (
            {},
            [],
            [],
            [],
            [],
            {},
        )
        self.threads, self.settled, self.answers, self.opened = [], [], {}, []
        self.ahead = time.time()
        self.later(0)
        m.t3, m.api = self.t3, lambda path: self.answers[path]
        self.requests, self.private = {}, "false"
        # Runs on later pages only, and the number of those that GitHub counts but does not show.
        self.beyond, self.hidden = [], 0
        # The numbers that GitHub does not know when it is asked for one run.
        self.lost = set()
        self.addCleanup(setattr, m.runners, "gh", m.runners.gh)
        m.runners.gh = self.machines

    def machines(self, *a):
        """What GitHub says to `runners`, which names the repository in each call."""
        if a[:2] == ("api", "repos/owner/name"):
            return self.private
        if a[0] == "api" and "/jobs?" in a[1]:
            return "all\t0"
        if a[0] == "api" and "/actions/runs?status=" in a[1]:
            state = a[1].partition("=")[2].partition("&")[0]
            rows = [run for run in [*self.runs, *self.beyond] if run["status"] == state]
            path = ".github/workflows/long-checks.yml"
            lines = [f"{run['databaseId']}\t{run['displayTitle']}\t{path}" for run in rows]
            return "\n".join([f"all\t{len(rows)}", *lines])
        if a[0] == "api":
            workflow = "repos/owner/name/actions/workflows/long-checks.yml/runs?per_page=100"
            self.assertEqual(a[1:3], (workflow, "--paginate"))
            fields = ("databaseId", "displayTitle", "status", "conclusion")
            rows = [[str(run[name]) for name in fields] for run in [*self.runs, *self.beyond]]
            rows.insert(0, ["all", str(len(rows) + self.hidden)])
            return "\n".join("\t".join(row) for row in rows)
        place = a.index("-R")
        self.assertEqual(a[place + 1], "owner/name")
        return m.gh(*a[:place], *a[place + 2 :])

    def allow(self, runs):
        """Let the project have so many long checks at the same time."""
        old, m.FILE = m.FILE, self.top / "several.toml"
        self.addCleanup(setattr, m, "FILE", old)
        more = f'[hosted]\nname = "long-checks"\nruns_at_once = {runs}\n'
        m.FILE.write_text(f"{old.read_text()}{more}[hosted.suites]\nlong-files = 12\n")

    def script(self, before="", more="", end=""):
        m.JOIN.write_text(JOIN % {"calls": self.joined, "before": before, "more": more, "end": end})

    def here(self, *a, where=None):
        return subprocess.check_output(
            ["git", *a], cwd=where or m.CHECKOUT, text=True, stderr=subprocess.DEVNULL
        ).strip()

    def head(self, number):
        return self.git("rev-parse", f"refs/heads/{self.branches[number]}")

    def branch(self, number, files, start=None, folder=True):
        """A pull request with a branch on GitHub and here, its own folder and a finished thread."""
        name = self.branches[number] = f"work-{number}"
        self.git("branch", name, self.pull(number, files, start))
        self.here("fetch", "-q", "origin")
        place = self.top / f"folder-{number}"
        if folder:
            self.here("worktree", "add", "-q", "-b", name, str(place), f"origin/{name}")
        self.threads.append(
            {
                "projectId": "own",
                "threadId": number,
                "title": f"Task {number}",
                "status": "completed",
                "settled": False,
                "worktreePath": str(place),
            }
        )
        return place

    def t3(self, *a):
        if a[0] == "list":
            return self.threads
        if a[0] == "show":
            return {"thread": next(t for t in self.threads if t["threadId"] == a[1])}
        self.settled.append(a[1])

    def gh(self, *a):
        for number, name in self.branches.items():
            head = self.ref(f"refs/heads/{name}")
            if head and head != self.heads[number]:
                self.heads[number] = head
                self.git("update-ref", f"refs/pull/{number}/head", head)
        if a[:2] == ("pr", "list") and "--limit" in a:
            plain = {
                "isCrossRepository": False,
                "headRefName": "x",
                "headRefOid": "",
                "state": "OPEN",
            }
            rows = [plain | {"statusCheckRollup": []} | row for row in self.opened]
            if "--state" not in a:
                rows = [row for row in rows if row["state"] == "OPEN"]
            for flag, field in (("--head", "headRefName"), ("--base", "baseRefName")):
                if flag in a:
                    rows = [row for row in rows if row.get(field) == a[a.index(flag) + 1]]
            return json.dumps(rows[: int(a[a.index("--limit") + 1])])
        if a[:2] == ("run", "list"):
            return json.dumps(self.runs[: int(a[a.index("--limit") + 1])])
        if a[:2] == ("run", "rerun"):
            self.again.append(a[2:])
            return ""
        if a[:2] == ("run", "cancel"):
            self.cancelled.append(a[2])
            commit = next(commit for commit, number in self.ids.items() if str(number) == a[2])
            others = [run for run in self.runs if str(run["databaseId"]) != a[2]]
            self.runs = [self.run_of(commit, conclusion="cancelled"), *others]
            return ""
        if a[:2] == ("run", "view"):
            if a[2] in self.lost:
                raise RuntimeError("failed to get run: HTTP 404: Not Found")
            own = {str(number): commit for commit, number in self.ids.items()}
            run = next(
                (r for r in [*self.runs, *self.beyond] if str(r["databaseId"]) == a[2]),
                self.run_of(own.get(a[2]), "queued", "", int(a[2])),
            )
            place = "https://github.com/owner/name/actions/runs"
            return json.dumps({"url": f"{place}/{a[2]}"} | run)
        if a[:2] == ("workflow", "run"):
            commit, request = a[6].removeprefix("commit="), a[-1].removeprefix("request=")
            self.assertEqual(
                a[2:],
                (
                    "long-checks.yml",
                    "--ref",
                    "trunk",
                    "-f",
                    f"commit={commit}",
                    "-f",
                    "suite=long-files",
                    "-f",
                    f"request={request}",
                ),
            )
            self.assertRegex(request, "^[0-9a-f]{16}$")
            self.assertEqual(m.state()["requests"][commit]["request"], request)
            self.assertTrue(
                f"train/trunk-{commit[:12]}" in self.trains() or commit in self.heads.values(),
                "the suite refuses a commit without a branch",
            )
            self.started.append(commit)
            self.ids[commit], self.requests[commit] = 1000 + len(self.started), request
            return f"https://github.com/owner/name/actions/runs/{self.ids[commit]}\n"
        answer = super().gh(*a)
        return (
            json.dumps(json.loads(answer) | {"headRefName": self.branches[a[2]]})
            if a[1] == "view" and a[2] in self.branches
            else answer
        )

    def run_of(self, commit, status="completed", conclusion="success", number=None):
        """A run on a commit, by default the one that the program started."""
        number = number or self.ids.get(commit, 50)
        own = f" {self.requests[commit]}" if number == self.ids.get(commit) else ""
        return {
            "databaseId": number,
            "displayTitle": f"long-checks long-files {commit}{own}",
            "status": status,
            "conclusion": conclusion,
        }

    def trains(self):
        return self.git("for-each-ref", "--format=%(refname:short)", "refs/heads/train").split()

    def told(self):
        return m.LOG.read_text() if m.LOG.exists() else ""

    def failed(
        self,
        run,
        log="",
        conclusion="failure",
        name="tests",
        attempt=1,
        status="completed",
        note="",
    ):
        """GitHub's answers about a red job. Return its row in the pull request."""
        job = run * 10
        self.answers |= {
            f"actions/runs/{run}": json.dumps(
                {"status": status, "conclusion": "failure", "run_attempt": attempt}
            ),
            f"actions/runs/{run}/jobs?per_page=100": json.dumps(
                {
                    "jobs": [
                        {"id": job, "name": name, "conclusion": conclusion},
                        {"id": 9, "name": "Summary", "conclusion": "failure"},
                    ]
                }
            ),
            f"check-runs/{job}/annotations": json.dumps([{"message": note}]),
            f"actions/jobs/{job}/logs": log,
        }
        return {
            "name": name,
            "conclusion": conclusion.upper(),
            "completedAt": f"t{attempt}",
            "detailsUrl": f"https://x/actions/runs/{run}/job/{job}",
        }

    def red(self, number, row):
        self.states[number] = {"statusCheckRollup": view()["statusCheckRollup"] + [row]}

    def aboard(self, base="trunk"):
        return [n for n, _ in m.state()["trains"][base]["members"]]

    def later(self, minutes):
        """The clock of the program goes forward."""
        self.ahead += 60 * minutes
        m.time = types.SimpleNamespace(time=lambda: self.ahead)

    def move(self, number, files):
        """Somebody pushes one more commit to a pull request."""
        self.pull(number, files, self.heads[number])

    def at(self, wanted, change, late=False):
        """Do something once, just before or after a call of gh or git with the wanted words."""
        for name in ("gh", "git"):
            real = getattr(m, name)

            def call(*a, real=real, **k):
                hit = change_once and wanted == " ".join(map(str, a))[: len(wanted)]
                if hit and not late:
                    change_once.pop()()
                answer = real(*a, **k)
                if hit and late:
                    change_once.pop()()
                return answer

            self.addCleanup(setattr, m, name, real)
            setattr(m, name, call)
        change_once = [change]

    def ready(self, name="Core/A.lean"):
        self.pull("1", {name: "x"})
        self.approve("1")
        return self.heads["1"]

    def tree(self, commit, where=None):
        return self.here("rev-parse", f"{commit}^{{tree}}", where=where)

    def three(self, make=None, **files):
        """Three approved pull requests that wait for one run."""
        for n in "312":
            (make or self.pull)(n, files.get(f"f{n}") or {f"Core/{n}.lean": "x"})
            self.approve(n)
        self.look(3)
        self.assertEqual((self.merged, len(self.started)), ([], 1))
        return self.started[0]

    def fails(self, commit, log):
        run = self.ids.get(commit, 50)
        self.failed(
            run,
            f"##[group]Run x\n{log}\n##[error]Process completed with exit code 1.",
            name="long-files 6 of 12",
        )
        self.runs = [self.run_of(commit, conclusion="failure", number=run), *self.runs]
