"""The delegation policy of this release, joined with the local file of this machine.

policy.toml comes with each release. The local file names the subscriptions of one person and what
they decided differently. No update touches it. A model that they said no to takes no work, whatever
a release says.
"""

import datetime
import json
import re
import sys
from pathlib import Path
from typing import NamedTuple

sys.path.append(str(Path(__file__).resolve().parent.parent))
import factory_settings
import safe_write
from factory_settings import Refused

HERE = Path(__file__).resolve().parent
PLACE = ".config/shoestring-factory/delegation.toml"
# Beside the local file: who had each kind of work when `remember` ran last.
WORKED = "delegation-worked.json"
CATALOG = "delegation-offers.json"
WORKS = (
    *("lead", "coding", "small", "hard", "hard proof"),
    *("security", "review", "risky review", "research"),
)
# The `work` of a local change that says: this model was looked at, and it takes no work.
AGAINST = "none"
FRESH_DAYS = 7


def texts(names):
    """Return the form of a table whose keys are all texts."""
    return dict.fromkeys(names.split(), str)


CANDIDATE = texts("vendor model effort why")
POLICY = {
    "read": str,
    "first": {"pace": factory_settings.NUMBER, "why": str},
    "work": [texts("name what") | {"candidates": [CANDIDATE], "nobody?": str}],
    "models": [texts("id name vendor") | {"against?": str, "not_at?": {str: str}}],
    "pages": [texts("name url use")],
}
LOCAL = {
    "subscriptions": [texts("vendor plan lead worker announced?")],
    "changes?": [texts("work model effort reason date") | {"vendor?": str}],
}


class Vendor(NamedTuple):
    """The program of a vendor, and the name that T3 gives to the effort of its models."""

    name: str
    option: str


VENDORS = {"anthropic": Vendor("Claude", "effort"), "openai": Vendor("Codex", "reasoningEffort")}


class Candidate(NamedTuple):
    vendor: str
    model: str
    effort: str
    why: str

    @property
    def pair(self):
        return self.model, self.effort


class Subscription(NamedTuple):
    """One subscription, with the T3 provider instances for its lead and its workers."""

    vendor: str
    plan: str
    lead: str
    worker: str
    announced: str = ""


class Policy(NamedTuple):
    """The table. `work` holds the candidates of each kind of work in their order."""

    read: datetime.date
    work: dict[str, list[Candidate]]
    rows: dict[str, dict]
    models: dict[str, dict]
    pages: list[dict]
    first: dict

    def name(self, model):
        """Return the short name of a model, or its id when only the local file knows it."""
        return self.models[model]["name"] if model in self.models else model


class Machine(NamedTuple):
    """The table that holds here: `policy` has the local changes in it, `shipped` has not.

    `former` has each work in which a no left a vendor without a model: the former candidates that
    go on there, or None when nobody knows them.
    """

    policy: Policy
    shipped: Policy
    subscriptions: list[Subscription]
    changes: list[dict]
    former: dict[str, list[Candidate] | None]
    catalog: dict[str, dict[str, list[str]]]

    def missing(self, vendor, model, effort):
        """A silent program or an omitted Claude effort list proves no loss."""
        if vendor not in self.catalog:
            return False
        levels = self.catalog[vendor].get(model)
        return levels is None or (effort not in levels and (vendor != "anthropic" or bool(levels)))

    def candidates(self, work):
        """Return the candidates that this person has a subscription for."""
        vendors = {one.vendor for one in self.subscriptions}
        return [one for one in self.policy.work[work] if one.vendor in vendors]

    def candidate(self, work, vendor):
        """Return who does this work at this vendor, or None."""
        return next((one for one in self.candidates(work) if one.vendor == vendor), None)

    def label(self, subscription):
        """Return the name of its vendor, with the instance when the vendor stands there twice."""
        name = VENDORS[subscription.vendor].name
        same = [one for one in self.subscriptions if one.vendor == subscription.vendor]
        return name if len(same) == 1 else f"{name} ({subscription.lead})"


def checked(path, form):
    """Return a settings file that has no unknown key, also none outside its tables."""
    found = factory_settings.read(path, form)
    if unknown := sorted(found.keys() - {key.removesuffix("?") for key in form}):
        raise Refused(f"REFUSED: {path}: unknown key: {', '.join(unknown)}")
    return found


def day(text, path):
    try:
        return datetime.date.fromisoformat(text)
    except ValueError as error:
        raise Refused(f"REFUSED: {path}: {text!r} is no date like 2026-12-30") from error


def twice(names):
    return sorted({name for name in names if names.count(name) > 1})


def work_faults(row, models):
    """Say what is wrong with the candidates of one kind of work."""
    for vendor in twice([one["vendor"] for one in row["candidates"]]):
        yield f"{row['name']}: two candidates of {vendor}"
    for one in row["candidates"]:
        model = models.get(one["model"], {})
        if model.get("vendor") != one["vendor"]:
            yield f"{row['name']}: {one['vendor']} has no model {one['model']} under [[models]]"
        elif "against" in model or one["effort"] in model.get("not_at", {}):
            yield f"{row['name']}: the policy itself is against {one['model']} {one['effort']}"


def policy_faults(found, models):
    """Say what in the policy contradicts itself."""
    names = [row["name"] for row in found["work"]]
    if sorted(names) != sorted(WORKS):
        yield f"the kinds of work must be: {', '.join(WORKS)}"
    if not 0 < found["first"]["pace"] <= 1:
        yield "first.pace must be above 0 and at most 1"
    for model in twice([row["id"] for row in found["models"]]):
        yield f"model {model} stands there twice"
    for row in found["models"]:
        if row["vendor"] not in VENDORS:
            yield f"model {row['id']}: unknown vendor {row['vendor']}"
    for row in found["work"]:
        yield from work_faults(row, models)


def shipped(path=HERE / "policy.toml"):
    """Return the policy of this release, or raise Refused."""
    found = checked(path, POLICY)
    models = {row["id"]: row for row in found["models"]}
    if wrong := sorted(policy_faults(found, models)):
        raise Refused(f"REFUSED: {path}: {'; '.join(wrong)}")
    work = {row["name"]: [Candidate(**one) for one in row["candidates"]] for row in found["work"]}
    rows = {row["name"]: row for row in found["work"]}
    return Policy(day(found["read"], path), work, rows, models, found["pages"], found["first"])


def local_file():
    return Path.home() / PLACE


def reset_time(value):
    """Read a reset with an explicit zone, independent of the machine's clock zone."""
    if re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:Z|[+-](?:[01]\d|2[0-3]):[0-5]\d)", value):
        try:
            return datetime.datetime.fromisoformat(value).timestamp()
        except ValueError:
            pass
    raise Refused('REFUSED: use a time with a zone like announced = "2027-01-02T00:00:00Z"')


def subscription_faults(found):
    if not found["subscriptions"]:
        yield "it names no subscription"
    for one in found["subscriptions"]:
        if "announced" in one:
            reset_time(one["announced"])
        if one["vendor"] not in VENDORS:
            yield f"unknown vendor {one['vendor']}, known: {', '.join(VENDORS)}"
    owners = set()
    for one in found["subscriptions"]:
        for key in ("lead", "worker"):
            if one[key] in owners:
                yield f"two subscriptions have the {key} {one[key]}. Give each its own instance"
        owners.update((one["lead"], one["worker"]))


def refused(changes):
    """Return each model that the user said no to, with the day."""
    return {one["model"]: one["date"] for one in changes if one["work"] == AGAINST}


def change_faults(changes, vendors):
    for model in sorted({one["model"] for one in changes if one["work"] != AGAINST}):
        if model in refused(changes):
            yield f"{model} has a yes and a no: take one of them out"
    changed = [(one["work"], vendor) for one, vendor in zip(changes, vendors, strict=True)]
    for work, vendor in changed:
        if work not in (*WORKS, AGAINST):
            yield f"unknown work {work}"
        elif work != AGAINST and vendor not in VENDORS:
            yield f"a change of {work} names a model that the policy does not know: add its vendor"
    for work, vendor in twice([one for one in changed if one[0] != AGAINST]):
        yield f"two changes of {work} for {vendor}"


def local(policy, path):
    """Return the subscriptions and the changes of the local file, or raise Refused."""
    if not path.exists():
        raise Refused(f"REFUSED: no subscription is written down: {path} does not exist")
    found = checked(path, LOCAL)
    changes = found.get("changes", [])
    vendors = [
        one.get("vendor") or policy.models.get(one["model"], {}).get("vendor") for one in changes
    ]
    wrong = sorted({*subscription_faults(found), *change_faults(changes, vendors)})
    if wrong:
        raise Refused(f"REFUSED: {path}: {'; '.join(wrong)}")
    for one, vendor in zip(changes, vendors, strict=True):
        day(one["date"], path)
        one["vendor"] = vendor or ""
    return [Subscription(**one) for one in found["subscriptions"]], changes


def joined(candidates, changes):
    """Return the candidates of one kind of work with the local changes.

    One change takes the place of the candidate of its vendor, or the last place. Several changes
    go first, in the order of the file.
    """
    mine = [Candidate(one["vendor"], one["model"], one["effort"], one["reason"]) for one in changes]
    by_vendor = {one.vendor: one for one in mine}
    if len(mine) > 1:
        return mine + [one for one in candidates if one.vendor not in by_vendor]
    kept = [by_vendor.pop(one.vendor, one) for one in candidates]
    return kept + list(by_vendor.values())


def worked(file):
    """Return who had each kind of work when `remember` ran last, or raise Refused."""
    if not file.exists():
        return {}
    try:
        found = json.loads(file.read_text(encoding="utf-8"))
        return {work: [Candidate(*one) for one in rows] for work, rows in found.items()}
    except (OSError, ValueError, TypeError, AttributeError) as error:
        raise Refused(f"REFUSED: {file} is damaged, delete it: {error}") from error


def remember(machine, file):
    """Keep who has each kind of work now, for the day when a release and a no take somebody out.

    A work whose former candidates nobody knows is left out, so that this stays said.
    """
    work = machine.policy.work
    known = {name: rows for name, rows in work.items() if machine.former.get(name, []) is not None}
    with safe_write.change(file) as draft:
        before = worked(file)
        if before != before | known:
            draft.text = json.dumps(before | known, indent=1) + "\n"


def without(candidates, against, before):
    """Return the candidates without the models that have a no, and the former ones that go on.

    A no changes nothing: the former model of that vendor goes on in its former place.
    """
    left = [one for one in candidates if one.model not in against]
    gone = {one.vendor for one in candidates} - {one.vendor for one in left}
    former = [one for one in before if one.vendor in gone and one.model not in against]
    if not former:
        return left, former
    order = [one.vendor for one in before] + [one.vendor for one in left]
    return sorted([*former, *left], key=lambda one: order.index(one.vendor)), former


def catalog(file):
    """Read the last successful lists, shared by the gauge and the hook."""
    try:
        data = json.loads(file.read_text(encoding="utf-8"))
        if wrong := list(factory_settings.faults(data, {str: {str: [str]}})):
            raise ValueError(", ".join(wrong))
        return data
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as error:
        raise Refused(
            f"REFUSED: cannot read {file}: {error}. Move it aside and run delegation.py check"
        ) from error


def machine(policy_path=HERE / "policy.toml", path=None):
    """Return the table that holds on this machine, or raise Refused.

    A model that the user said no to is no candidate. The one that its vendor had for this work
    before the update goes on.
    """
    policy, path = shipped(policy_path), path or local_file()
    subscriptions, changes = local(policy, path)
    work, former, against = {}, {}, refused(changes)
    for name, candidates in policy.work.items():
        work[name] = joined(candidates, [one for one in changes if one["work"] == name])
        if any(one.model in against for one in work[name]):
            before = worked(path.with_name(WORKED)).get(name)
            work[name], back = without(work[name], against, before or [])
            former[name] = None if before is None else back
    return Machine(
        policy._replace(work=work),
        policy,
        subscriptions,
        changes,
        former,
        catalog(path.with_name(CATALOG)),
    )


def evidence_age(policy, today):
    """Return how many days ago the evidence was read. A date in the future is refused."""
    days = (today - policy.read).days
    # The day of a person can be one ahead of UTC.
    if days < -1:
        raise Refused(f"REFUSED: the evidence was read on {policy.read}, which is in the future")
    return days


def cell(policy, one):
    return f"**{policy.name(one.model)} {one.effort}**: {one.why}"


def page(policy):
    """Return the policy as the text of README.md."""
    lines = [
        f"Evidence read on {policy.read}.",
        "",
        "| Work | First | Then |",
        "| --- | --- | --- |",
    ]
    for name, row in policy.rows.items():
        cells = [cell(policy, one) for one in policy.work[name]]
        cells += [row.get("nobody", "Nobody")] * (2 - len(cells))
        lines.append(f"| **{name}**: {row['what']} | {' | '.join(cells)} |")
    lines += ["", "| Not used | Why |", "| --- | --- |"]
    for row in policy.models.values():
        if "against" in row:
            lines.append(f"| {row['name']} | {row['against']} |")
        lines += [f"| {row['name']} {at} | {why} |" for at, why in row.get("not_at", {}).items()]
    held = f"below {policy.first['pace']:.0%} of an even pace. {policy.first['why']}."
    lines += ["", f"The others wait for the first project {held}"]
    lines += ["", "| Evidence | Read it |", "| --- | --- |"]
    lines += [f"| [{one['name']}]({one['url']}) | {one['use']} |" for one in policy.pages]
    return "\n".join(lines) + "\n"
