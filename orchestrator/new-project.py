"""Make the settings, the notes and the prompts with which an orchestrator starts on a repository.

usage: python3 -B new-project.py CHECKOUT --check COMMAND [--fresh]
COMMAND proves a branch of this project on this Mac, as one text for bash: 'npm test && npm run
lint'. Only a new project needs it. It reads the repository and what the setup wrote for this Mac,
and asks GitHub whether the repository is public. It writes one private folder outside of the
repository, and one entry in the list of projects of this Mac. It changes nothing in the repository
and starts nothing. A second run finishes what a broken one left, else it changes nothing.
"""

import argparse
import datetime
import json
import os
import pwd
import re
import shlex
import shutil
from pathlib import Path

import kit
import list_of_projects
from kit import FACTORY, HERE, Refused, Silent, factory_settings, safe_write, said, state_owner

STATES = ".shoestring"
# What setup.py writes for this Mac: the build queue with the list of projects, and the subscriptions.
CONFIG = ".config/shoestring"
SUBSCRIPTIONS = "delegation.toml"
OTHERS, PLACE = factory_settings.OTHERS, factory_settings.PLACE
MACHINE = {
    "queue": {"folder": PLACE, OTHERS: str},
    "alarm?": {"round_seconds?": factory_settings.NUMBER, OTHERS: str},
}
DELEGATION = {"subscriptions": [{"lead": str, "worker": str, OTHERS: str}]}
# A round of the memory alarm, when the settings of this Mac do not say it.
ROUND_SECONDS = 15
FILES = {
    "project.toml": "settings.toml",
    "goal.md": "goal.md",
    "lead/place.md": "place.md",
    "lead/holds.md": "holds.md",
    "lead/grants.md": "grants.md",
    "lead/decisions.md": "decisions.md",
    "lead/faults.md": "faults.md",
    "lead/prompts/hourly.md": "hourly.md",
    "lead/prompts/daily.md": "daily.md",
    "work/briefs/rules.md": "worker-rules.md",
}
# With a history that is empty the first watcher tells each line for the orchestrator, also an old one.
EMPTY = {
    "work/queue.json": "[]\n",
    f"work/{kit.PROOF}": "{}\n",
    **dict.fromkeys(
        ("work/dispatched.json", "work/approved.json", "work/watch-place.json"), "{}\n"
    ),
}
# A new folder waits under a name with a dot in front. No project can have such a name.
OWNER, WORDS, NEW = state_owner.MARK, "private.txt", ".new-"
WORDS_HEAD = """# No commit and no pull request of this project may hold one of these, one word or name in each line.
# new-project.py wrote what it knows of this Mac. Add the names of people and customers. Take out a
# word that is an ordinary one in this project.
"""
DECISIONS = """Only the user can decide. Ask one at a time. Step 4 of the rules says where answers go:
- the direction: "What comes first? Name the file of your roadmap, or we write one together."
- the limits: "What may no agent read or change? For example customer data, payments, live systems,
  private words."
- the merges: "May I merge pull requests here? Yes: I merge each one after its review and a green
  check, and do not ask you again. No: I only prepare them, and each one waits for you."
  It begins with `merge = false`, and only a clear yes of the user changes that."""
# Long checks on the machines of GitHub are only for public repositories.
HOSTING = {
    True: "Public repository: its long checks may run on GitHub's machines. [machines] names them.",
    False: "Private repository: no [hosted] and no [machines]. Its long checks run on this Mac "
    "through the build queue. Ordinary checks of pull requests on GitHub use the included minutes "
    "of the account.",
}


def git(checkout, *words):
    """Return what git says. It writes nothing, not even the index."""
    return said("git", "--no-optional-locks", "-C", str(checkout), *words).strip()


def machine():
    """Return what all projects of this Mac share, from the files that the setup writes."""
    folder = Path.home() / CONFIG
    files = {
        list_of_projects.place(): MACHINE,
        folder / SUBSCRIPTIONS: DELEGATION,
    }
    found = {}
    for file, form in files.items():
        try:
            found |= factory_settings.read(file, form)
        except Refused as error:
            raise Refused(f"{error}. Set up this Mac first: {FACTORY}/setup.md") from error
    if not found["subscriptions"]:
        raise Refused(f"REFUSED: {folder / SUBSCRIPTIONS} names no subscription")
    return found


def main_checkout(path):
    """Return the main checkout of a repository, or refuse."""
    try:
        top = Path(git(path, "rev-parse", "--show-toplevel"))
        own, common = (
            Path(git(path, "rev-parse", "--path-format=absolute", word))
            for word in ("--git-dir", "--git-common-dir")
        )
    except Silent as error:
        raise Refused(f"REFUSED: {path} is no checkout of a repository. {error}") from error
    if own != common:
        raise Refused(f"REFUSED: {top} is a worktree. Name the main checkout: {common.parent}")
    return top


def github(checkout):
    """Return owner and name on GitHub."""
    try:
        url = git(checkout, "remote", "get-url", "origin")
    except Silent as error:
        raise Refused(f"REFUSED: {checkout} has no remote named origin") from error
    found = re.search(r"github\.com(?::\d+)?[:/]([\w.-]+/[\w.-]+?)(?:\.git)?/?$", url)
    if not found:
        raise Refused(f"REFUSED: origin of {checkout} is not on GitHub, and work goes there")
    return found[1]


def hosting(repository):
    """Return in one line where long checks may run. What GitHub does not call public is private."""
    asked = ("gh", "repo", "view", repository, "--json", "visibility")
    try:
        told = json.loads(said(*asked))["visibility"]
    except (Silent, ValueError, KeyError, TypeError) as error:
        why = " ".join(str(error).split())
        return f"Visibility not read ({why}), so it counts as private. {HOSTING[False]}"
    return HOSTING[told == "PUBLIC"]


def default_branch(checkout):
    """Return the branch that GitHub shows first, as this checkout knows it, else as GitHub says."""
    head = "refs/remotes/origin/"
    try:
        branch = git(checkout, "symbolic-ref", f"{head}HEAD").removeprefix(head)
    except Silent:
        try:
            told = git(checkout, "ls-remote", "--symref", "origin", "HEAD")
        except Silent as error:
            raise Refused(f"REFUSED: nobody names the default branch. {error}") from error
        found = re.match(r"ref: refs/heads/(\S+)\s+HEAD", told)
        branch = found[1] if found else "HEAD"
    try:
        git(checkout, "rev-parse", "--verify", "--quiet", f"{head}{branch}^{{commit}}")
    except Silent as error:
        raise Refused(
            f"REFUSED: {checkout} does not have origin/{branch}. Run git fetch origin there"
        ) from error
    return branch


def workflow(text):
    """Return the name of a workflow and of its jobs. It knows the usual indent of two spaces."""
    name = re.search(r"^name: *(.+?) *$", text, re.MULTILINE)
    jobs = re.split(r"^jobs: *$", text, maxsplit=1, flags=re.MULTILINE)[1:]
    found = []
    for piece in re.split(r"^  (?=[\w-]+: *$)", "".join(jobs), flags=re.MULTILINE)[1:]:
        named = re.search(r"^    name: *(.+?) *$", piece, re.MULTILINE)
        found.append(named[1] if named else piece.partition(":")[0])
    return (name[1].strip("'\"") if name else ""), [job.strip("'\"") for job in found]


def facts(checkout):
    """Return what the repository says about itself, read from its default branch."""
    repository, branch = github(checkout), default_branch(checkout)
    commit = f"refs/remotes/origin/{branch}"
    names = git(checkout, "ls-tree", "-r", "--name-only", "-z", commit).split("\0")
    rules = [name for name in ("AGENTS.md", "CLAUDE.md") if name in names]
    flows = []
    for name in names:
        if re.fullmatch(r"\.github/workflows/[^/]+\.ya?ml", name):
            title, jobs = workflow(git(checkout, "show", f"{commit}:{name}"))
            flows.append(f"{title or Path(name).name} ({', '.join(jobs) or 'no job found'})")
    return {
        "repository": repository,
        "checkout": str(checkout),
        "branch": branch,
        "project rules": " and ".join(rules) or "README.md",
        "workflows": "; ".join(flows) or "none",
    }


def rows(table, name, many=False):
    """Return a table as text for a settings file."""
    head = f"[[{name}]]" if many else f"[{name}]"
    return "\n".join([head, *(f"{key} = {quoted(value)}" for key, value in table.items())])


def quoted(value):
    """Return a text, a number or a list in the form of a settings file."""
    return json.dumps(value, ensure_ascii=False)


def lane(subscription):
    """Return the lane of the workers of one subscription, as text for the settings."""
    lead, worker = subscription["lead"], subscription["worker"]
    row = {"name": lead, "kind": "workers", "quiet_minutes": 60}
    return rows(row | {"fuel": lead, "instances": [worker, lead]}, "lanes", many=True)


def values(top, own, shared):
    """Return the text for each name in the templates."""
    home, queue = Path.home(), Path(shared["queue"]["folder"])
    threads = Path(os.environ.get("T3CODE_HOME") or home / ".t3").expanduser()
    names = [*FILES, *EMPTY, "work", "lead", "work/pulse", "work/checks.lock", "work/merge-round"]
    names += ["work/dispatch-round", "work/train.json", WORDS]
    programs = ("stream.py", "dispatch.py", "rounds.py", "project-check.py", "merge-when-green.py")
    loop = {name: FACTORY / "loop" / name for name in programs}
    found = {
        **own,
        **{name: top / name for name in names},
        **loop,
        "pulse": FACTORY / "pulse/pulse.py",
        "rules.md": kit.RULES,
        "improve.md": HERE / "improve.md",
        "day": f"{datetime.date.today():%d %b %Y}",
        "home": home,
        "quoted checkout": shlex.quote(own["checkout"]),
        "private": rf"{re.escape(str(home.parent))}/|/Volumes/|{re.escape(STATES)}/|\bJob \d+\b",
        "worktrees": threads / "worktrees" / Path(own["checkout"]).name,
        "refusals": home / CONFIG / "refusals.log",
        "fuel.py": FACTORY / "delegation/fuel.py",
        "closed": queue / "CLOSED",
        "closed_for_work": queue / "CLOSED-FOR-WORK",
        "alarm mark": queue.with_name("memory-round"),
        "heavy.py": kit.QUEUE,
        "inbox.py": FACTORY / "inbox.py",
    }
    return {name: str(value) for name, value in found.items()}


def filled(template, texts, tables=None):
    """Return a template with its names filled in. In settings each text is quoted."""
    text = (HERE / "templates" / template).read_text(encoding="utf-8")
    known = {name: quoted(value) for name, value in texts.items()} if tables else texts
    known = known | (tables or {})
    form = "|".join(map(re.escape, sorted(known, key=len, reverse=True)))
    return re.sub(rf"\{{({form})\}}", lambda found: known[found[1]], text)


def private_words(checkout, repository):
    """Return what of this Mac may not leave it. A name that the address on GitHub shows may."""
    found = [str(Path.home()), pwd.getpwuid(os.getuid()).pw_name]
    for key in ("user.name", "user.email"):
        try:
            found.append(git(checkout, "config", key))
        except Silent:
            continue
    public = {word.lower() for word in repository.split("/")}
    words = [word for word in dict.fromkeys(found) if word and word.lower() not in public]
    return [word for word in words if not word.endswith("@users.noreply.github.com")]


def write(top, own, shared, place):
    """Write the whole folder beside its place, judge the settings, then move it there at once."""
    texts = values(top, own, shared)
    tables = {
        "lanes": "\n\n".join(map(lane, shared["subscriptions"])),
        "round_seconds": str(shared.get("alarm", {}).get("round_seconds", ROUND_SECONDS)),
        "hosting": place,
    }
    words = "\n".join(private_words(own["checkout"], own["repository"]))
    made = EMPTY | {OWNER: state_owner.mark(own), WORDS: f"{WORDS_HEAD}{words}\n"}
    new = top.with_name(f"{NEW}{top.name}")
    new.mkdir(mode=0o700)
    try:
        for name, template in FILES.items():
            settings = name == "project.toml"
            (new / name).parent.mkdir(parents=True, exist_ok=True)
            text = filled(template, texts, tables if settings else None)
            (new / name).write_text(text)  # direct write: the whole folder gets its name at the end
        for name, text in made.items():
            (new / name).write_text(text)  # direct write: the same folder, without its name yet
        settings = kit.read(new / "project.toml")
        text = kit.prompt(settings, top / "project.toml", kit.page(new / "lead" / kit.PAGE), [])
        file = new / "lead" / kit.CONTINUE
        file.write_text(f"{text}\n")  # direct write: the same folder, without its name yet
        new.rename(top)
    finally:
        shutil.rmtree(new, ignore_errors=True)


def clean(top):
    """Delete what a call for this very project left when it broke off.

    The lock of the list says that no other call runs.
    """
    new = top.with_name(f"{NEW}{top.name}")
    if new.is_dir() and not new.is_symlink():
        shutil.rmtree(new)


def known(top, own):
    """Return the settings of a project that is there. Those of another project are refused."""
    settings = kit.own(top / "project.toml")
    same = list_of_projects.same(settings["checkout"], own["checkout"])
    if settings["repository"] != own["repository"] or not same:
        raise Refused(
            f"REFUSED: {top} belongs to the project {settings['repository']} in "
            f"{settings['checkout']}, and this is {own['repository']} in {own['checkout']}"
        )
    return settings


def outside(path, checkouts):
    """Refuse a path inside of a repository, where one push could carry private notes away."""
    real = Path(os.path.realpath(path))
    inside = next((one for one in checkouts if real.is_relative_to(os.path.realpath(one))), None)
    if inside is None:
        try:
            near = next(folder for folder in (real, *real.parents) if folder.is_dir())
            inside = git(near, "rev-parse", "--show-toplevel")
        except Silent:
            return
        try:
            git(inside, "check-ignore", "--quiet", real)
            return
        except Silent:
            pass
    raise Refused(f"REFUSED: {path} lies inside of the repository {inside}, at {real}")


def named(states, listed, own, fresh):
    """Return the state folder of a project, and the list with its entry, or nothing when it is there."""
    top = states / list_of_projects.name(listed, states, own)
    row = list_of_projects.row(top.name, own["checkout"], top / "project.toml")
    new = list_of_projects.joined(listed, row)
    if not new and not os.path.lexists(top) and not fresh:
        raise Refused(
            f"REFUSED: {list_of_projects.called(listed, own, top.name)} has no state at {top}. "
            f"Please restore the original folder there. For an empty start or a prelisted "
            "checkout with no previous state, repeat with --fresh and --check COMMAND"
        )
    return top, new


def asked():
    """Return the checkout and the command of this call."""
    parser = argparse.ArgumentParser(usage=__doc__.partition("usage: ")[2])
    parser.add_argument("checkout")
    parser.add_argument("--check", default="")
    parser.add_argument(
        "--fresh",
        action="store_true",
        help="start with empty state for a listed checkout whose folder is missing",
    )
    words = parser.parse_args()
    return Path(words.checkout).resolve(), words.check.strip(), words.fresh


def main():
    """Look at everything first, then change the state and the list under one lock."""
    path, command, fresh = asked()
    checkout = main_checkout(path)
    own = facts(checkout) | {"check": command}
    states, listed = Path.home() / STATES, list_of_projects.place()
    if spaced := [str(path) for path in (FACTORY, states) if re.search(r"\s", str(path))]:
        raise Refused(f"REFUSED: loop/rounds.py cannot read a path with a space: {spaced[0]}")
    shared = machine()
    top, _ = named(states, listed, own, fresh)
    others = [known["checkout"] for known in list_of_projects.entries(listed)]
    for place in (top, listed):
        outside(place, [checkout, FACTORY, *others])
    old = os.path.lexists(top)
    if not old and not command:
        raise Refused(
            "REFUSED: nobody named the command that proves a branch of this project. Add it: "
            f"--check 'COMMAND'. The workflows of the project: {own['workflows']}. Its name here "
            f"will be {list_of_projects.called(listed, own, top.name)}"
        )
    place = "" if old else hosting(own["repository"])
    states.mkdir(mode=0o700, exist_ok=True)
    with safe_write.change(listed) as draft:
        # Another call can have taken the name since.
        top, new = named(states, listed, own, fresh)
        called = list_of_projects.called(listed, own, top.name)
        clean(top)
        if made := not os.path.lexists(top):
            write(top, own, shared, place)
        settings = known(top, own)
        text = kit.present(settings, top / "project.toml")
        kit.leave(settings, text)
        if new:
            draft.text = new
    tell(top, own, settings, called, place if made else "")
    if new:
        print(f"\nAdded {own['repository']} to the list {listed}, with no share of the slots.")
    print('\nNext, unless python3 -B start.py calls this project "working",')
    print(f"in a session in {FACTORY} that leads no project yet, also in this one:\n")
    print(kit.block(text))


def tell(top, own, settings, called, place):
    """Say what this call made. Without a place for its long checks the project was there."""
    if not place:
        print(f"{top} is there already and stays as it is.")
        print(f"Its check: {shlex.join(settings['handover']['check'])}")
        return
    print(f"Made {top} for {own['repository']}, branch {own['branch']}.")
    print(f"The name of the project here is {called}.")
    print("The repository was not changed, and nothing was started.")
    print(f"Rules of the project: {own['project rules']}. Workflows: {own['workflows']}.")
    print(place)
    print(f"\n{DECISIONS}")
    print(f"Add names that nobody outside may read to {top / WORDS}.")


if __name__ == "__main__":
    main()
