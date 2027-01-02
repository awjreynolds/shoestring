"""Read HotL status on demand. Only the short history of weekly balances goes to disk."""

import json
import re
import shutil
import subprocess
import sys
import threading
import time
from collections import Counter, defaultdict
from datetime import UTC, datetime, timedelta
from html import escape as e
from pathlib import Path
from urllib.parse import urlencode

import inbox
import overview
import project_list
import safe_write
import start
import update
from machine import capacity, cost_days, keeper

sys.path.append(str(Path(__file__).resolve().parent / "delegation"))
import fuel
import policy

DAY = 24 * 3600
KINDS = {
    overview.NOW: "Running",
    overview.NEXT: "Next",
    overview.HELD: "Held",
    overview.HANDED: "Open request",
}


def unknown(why):
    return f'<span class="unknown">Not known · {e(why)}</span>'


def age(stamp):
    minutes = max(0, int((time.time() - stamp) / 60))
    text = (
        "now" if not minutes else f"{minutes} min ago" if minutes < 60 else f"{minutes // 60} h ago"
    )
    return f'<time datetime="{datetime.fromtimestamp(stamp, UTC).isoformat()}">{text}</time>'


def forecast(tank, mode, at, points):
    """Project the observed change over up to one day, within a single week."""
    left, end = tank.left, tank.resets_at
    if mode == "reserve":
        return "At your reserve"
    if not points or not 3600 <= at - points[0][0] <= DAY:
        return "No forecast yet. Need readings an hour apart."
    then, before = points[0]
    if before <= left:
        return "No forecast. No drop in the balance."
    burn = mode == "burn" or end - at <= fuel.LAST_HOURS * 3600
    reserve = fuel.BURN_RESERVE if burn else fuel.RESERVE
    if tank.announced:
        reserve = fuel.ANNOUNCED_RESERVE
    rate = (before - left) / (at - then)
    unused = round(left - rate * (end - at))
    if unused > reserve:
        return f"About {unused}% unused at the reset"
    if unused == reserve:
        return "On pace"
    hit = at + (left - reserve) / rate
    return f"Reaches your {reserve}% reserve about {fuel.clock(hit)}, {(end - hit) / 3600:.1f} hours before the reset"


def keep(readings, now):
    """Keep only fresh observations, one per hour and subscription, until a rise or reset."""
    path = project_list.place(None).with_name("status-fuel.json")
    if path.is_symlink() or safe_write.beside(path).is_symlink():
        raise ValueError("Expected a history file here")
    with safe_write.change(path) as draft:
        previous, kept = json.loads(draft.text or "{}"), {}
        for name, (tank, at, _) in readings.items():
            if (
                not tank
                or not -fuel.CLOCK_SKEW <= now - at <= fuel.OLD_SECONDS
                or now >= tank.resets_at
            ):
                continue
            reset, points, last = previous.get(name, (None, [], None))
            if reset != tank.resets_at or (last is not None and last < tank.left):
                points = []
            points = [[t, n] for t, n in points if at - DAY <= t <= at and 0 <= n <= 100]
            if not points or at - points[-1][0] >= 3600:
                points.append([at, tank.left])
            kept[name] = [tank.resets_at, points, tank.left]
        draft.text = json.dumps(kept) if kept or draft.text else ""
    return {name: points for name, (_, points, _) in kept.items()}


def balances():
    machine = policy.machine()
    read = fuel.readings(machine.subscriptions, Path.home())
    now = time.time()
    try:
        modes = fuel.plan(machine, read, now)["states"]
    except fuel.Refused:
        modes = {}
    try:
        points = keep(read, now)
    except (OSError, ValueError, TypeError, AttributeError, LookupError):
        points = None
    return [
        (
            machine.label(s),
            read[s.lead],
            s.announced,
            modes.get(s.lead),
            None if points is None else points.get(s.lead, []),
        )
        for s in machine.subscriptions
    ]


def weekly(rows, alerts):
    html, now = "", time.time()
    for name, (raw, at, why), announced, mode, points in rows:
        if not raw:
            html += f"<section><b>{e(name)}</b> {unknown(why)}</section>"
            continue
        tank = fuel.effective(raw, now, announced)
        mode = mode or fuel.state(tank, now)
        if now >= raw.resets_at:
            html += f"<section><b>{e(name)}</b> {age(at)}<p>{unknown('waiting for a reading after the reset')}. No forecast.</p></section>"
            continue
        elif not -fuel.CLOCK_SKEW <= now - at <= fuel.OLD_SECONDS:
            note = "No forecast. The reading is old or the clock is wrong."
        else:
            if mode == "reserve":
                alerts.append(f"{e(name)} at reserve")
            note = (
                "No forecast. History unavailable."
                if points is None
                else forecast(tank, mode, at, points)
            )
        end = fuel.reset_label(tank if tank.announced else raw)
        tone = "quiet" if note.startswith("No forecast") else "" if note == "On pace" else "warn"
        html += f"""<section class="tank {tone}"><div><b>{e(name)}</b>{age(at)}</div>
          <strong>{raw.left:g}% left</strong> · Reset {end}
          <progress value="{raw.left}" max="100" aria-label="{e(name)} left"></progress>
          <p>{note}</p></section>"""
    return html


def cards():
    damage, waits, *_ = inbox.queue(inbox.asks_of())
    return damage + waits


def link(card):
    query = urlencode({"project": card["project"], "focus": card["id"], "all": 1})
    title = e(card["revisions"][-1]["terms"]["title"])
    return f'<a href="/?{e(query)}">{title}</a>'


def pull(repo, row):
    label = f"{'Draft ' if row['isDraft'] else ''}PR #{int(row['number'])} · {e(row['title'])}"
    if re.fullmatch(r"[\w.-]+/[\w.-]+", repo):
        return f'<a href="https://github.com/{repo}/pull/{int(row["number"])}">{label}</a>'
    return label


def fold(title, body):
    return (
        f"<details><summary>{title}</summary><div>{body}</div></details>"
        if body
        else f"<p>{title}</p>"
    )


def jobs(one):
    groups = {overview.key(w): w for w in one["workstreams"]}
    entries, totals, loose = defaultdict(list), Counter(), False
    missing = one["unknown"]
    for kind, number, title, key, pulls in overview.entries(one):
        links = "".join(f"<p>{pull(one['repository'], pr)}</p>" for pr in pulls)
        if kind == overview.LOOSE:
            loose |= not pulls
            text = (
                fold("No matching job", links) if links else f"<p>{e(title)} · No matching job</p>"
            )
        else:
            if kind in (overview.NEXT, overview.HELD) and missing & {"threads", "requests"}:
                continue
            totals[kind] += 1
            job = f"{e(title)} · {e(number)}" if title else unknown("missing title")
            label = f"<span>{job}</span> <small>{KINDS[kind]}</small>"
            text = fold(label, links)
        entries[groups.get(key, "No workstream")].append(text)
    tree = "".join(
        fold(f"{e(name)} <small>{len(rows)}</small>", "".join(rows))
        for name, rows in entries.items()
    )
    reasons = [e(reason) for reason in one["missing"]]
    if loose:
        reasons.append("T3 Code lists work without a matching job.")
    counts = ""
    totals[overview.HANDED] = len(one["requests"])
    for kind in KINDS:
        unsure = bool(missing & {"threads", "started"}) or loose
        if kind in (overview.NEXT, overview.HELD):
            unsure |= bool(missing & {"queue", "requests"})
        if kind == overview.HANDED:
            unsure = "requests" in missing
        count = '<small class="unknown">Not known</small>' if unsure else str(totals[kind])
        counts += f"<b>{count}</b>"
    return counts, tree + "".join(f'<p class="unknown">{r}</p>' for r in reasons)


def project(pair, asks, alerts, programs, stamp):
    item, one = pair
    name, state = e(item.name), one["state"]
    status = state["state"].capitalize()
    if state.get("since"):
        when = datetime.fromisoformat(state["since"]).astimezone(UTC)
        label = "Since" if status == "Working" else "Last sign"
        status += f" · {label} {when:%d %b %H:%M} UTC"
    elif status != "Broken":
        status += " · Time not known, no record"
    notes = e(state.get("why", ""))
    if status == "Broken":
        programs.append((None, f"<p>{name} · {unknown(state['why'])}</p>"))
    if state["state"] == "working":
        expected = {Path(w).name for cmd in item.commands for w in cmd if w.endswith(".py")}
        absent = expected - set(state["programs"].values())
        if absent:
            alerts.append(f"{name} · {e(', '.join(sorted(absent)))} stopped")
    for pid, program in state.get("programs", {}).items():
        code = one["standing"].get(pid)
        status_code = code if code in ("old", "current") else unknown("no code record")
        programs.append((code, f"<p>{name} · {e(program)} · {status_code}</p>"))
    counts, tree = jobs(one)
    mine = [link(a) for a in asks if a["project"] == item.name]
    wait = f'<small class="warn">{len(mine)} for you</small>' if mine else ""
    links = "".join(f"<p>{a}</p>" for a in mine)
    return fold(
        f'<span class="numbers"><span>{name}{wait}</span>{counts}</span><small>{status} · {age(stamp)}</small>',
        links + notes + tree or "No jobs",
    )


def merges(kept):
    today = datetime.now(UTC).date()
    weeks = ""
    for offset in (0, 7):
        days, total, gaps = "", 0, []
        for n in range(offset + 1, offset + 8):
            day = today - timedelta(days=n)
            date, shares = str(day), []
            names = kept.opened.get(date, [])
            if len(set(names)) != len(names):
                raise ValueError(f"Duplicate project on {date}")
            for name in names:
                row = kept.rows.get((date, name))
                if row is not None:
                    if type(row["merged"]) is not int:
                        raise ValueError(f"Invalid count on {date}")
                    shares.append((name, row["merged"]))
            if date not in kept.opened or len(shares) != len(kept.opened[date]):
                gaps.append(day.strftime("%d %b"))
                days += f"<p>{day:%d %b} · {unknown('missing count')}</p>"
            else:
                value = sum(n for _, n in shares)
                total += value
                days += fold(
                    f"{day:%d %b} · {value}", "".join(f"<p>{e(k)} · {v}</p>" for k, v in shares)
                )
        label = unknown("missing " + ", ".join(gaps)) if gaps else f"<strong>{total}</strong>"
        end = today - timedelta(days=offset + 1)
        weeks += fold(f"<span>7 days to {end:%d %b}</span>{label}", days)
    return f'<div class="weeks">{weeks}</div>'


def slots(data):
    rows = "".join(
        f"<p>Slot {row['slot']} · {e(row.get('project') or 'Project not known')}</p>"
        for row in data["running"]
    )
    return fold(f"Build slots <b>{len(data['running'])} of {data['slots']} in use</b>", rows)


def version():
    # The local half of update.check. The release check can fetch Git objects.
    local = update.own_version()
    here = update.here(local)
    if not here["commit_here"]:
        return f"Shoestring {local} · Commit not known. Git gave no answer."
    return start.running({"local": local, **here})


def read(call):
    try:
        return call()
    except overview.FAULTS + (
        LookupError,
        AttributeError,
        ArithmeticError,
        subprocess.SubprocessError,
    ) as error:
        return unknown(str(error))


def machine():
    settings = capacity.shares.read(project_list.place(None))
    folder = Path(settings["queue"]["folder"])
    if not folder.is_dir():
        raise ValueError("No build queue folder")
    return folder, settings


def collect(publish):
    publish("cards", cards)
    publish("slots", lambda: slots(capacity.facts(machine()[1], time.time())))
    publish("memory", lambda: f"{keeper.memory_left()}%")
    publish("disk", lambda: f"{shutil.disk_usage(machine()[0]).free / 2**30:.1f} GiB")
    publish("version", lambda: e(version()))
    publish("merges", lambda: cost_days.read(machine()[0] / cost_days.NAME))
    publish("fuel", balances)

    def listed():
        file = project_list.place(None)
        if not file.is_file():
            raise ValueError("No project list")
        return project_list.read(file)

    projects = publish("list", listed)
    if isinstance(projects, list):
        for item in projects:
            publish((item.name, item.settings), lambda item=item: (item, overview.facts(item)))


class Reader:
    """One pass per minute at most. Only a visit starts a pass."""

    def __init__(self):
        self.lock = threading.Lock()
        self.data = {}
        self.after = 0
        self.started = 0

    def snapshot(self):
        with self.lock:
            if time.monotonic() >= self.after:
                self.after = float("inf")
                self.started = time.time()
                threading.Thread(target=self.refresh, daemon=True).start()
            return self.data | {None: (self.started, None)}

    def refresh(self):
        def publish(name, call):
            stamp = time.time()
            value = read(call)
            with self.lock:
                self.data[name] = stamp, value
            return value

        try:
            collect(publish)
        finally:
            with self.lock:
                self.after = time.monotonic() + 60


def show(data):
    alerts, programs = [], []

    def part(key, draw=lambda x: x):
        if key not in data:
            if None in data and time.time() - data[None][0] > project_list.SECONDS:
                return unknown("still waiting for a reading")
            return "Reading…"
        stamp, value = data[key]
        if time.time() - stamp > 120:
            return unknown("reading is over two minutes old")
        return value if isinstance(value, str) else read(lambda: draw(value))

    def when(key):
        return age(data[key][0]) if key in data else ""

    def panel(title, key, body, style=""):
        return f'<article class="{style}"><h2>{title}{when(key)}</h2>{body}</article>'

    asks = part("cards")
    if isinstance(asks, list):
        for damage, label in [(True, "damage notice"), (False, "question")]:
            count = sum((a["action"] == "damage") == damage for a in asks)
            if count:
                plural = "s" if count != 1 else ""
                alerts.append(f'<a href="/">{count} {label}{plural} for you</a>')
        note = ""
    else:
        note, asks = f"<p>Decisions · {asks}</p>", []
    tanks = panel("Weekly fuel", "fuel", part("fuel", lambda rows: weekly(rows, alerts)))

    def projects(items):
        rows = ""
        for item in items:
            key = item.name, item.settings
            row = part(
                key, lambda pair, key=key: project(pair, asks, alerts, programs, data[key][0])
            )
            if not row.startswith("<details>"):
                row = f"<p>{e(item.name)} · {row}</p>"
                programs.append((None, row))
            rows += row
        if not items:
            return "<p>No projects listed</p>"
        return f"""<div class="numbers"><span>Project</span><span>Running</span>
          <span>Next</span><span>Held</span><span>PRs</span></div>{rows}"""

    rows = part("list", projects)
    work = panel("Sessions and jobs", "list", rows, "jobs")
    values = part("slots")
    for name, key in [("Free memory", "memory"), ("Free disk", "disk"), ("Version", "version")]:
        values += f"<p><span>{name} {when(key)}</span><b>{part(key)}</b></p>"
    code = "".join(row for _, row in programs)
    if not code and isinstance(part("list"), list):
        code = "<p>No programs running</p>"
    states = {state for state, _ in programs}
    verdict = " · Current" if states == {"current"} else " · Old code" if "old" in states else ""
    values += fold("Running programs" + verdict, code or rows)
    mac = panel("This Mac", "slots", values, "mac")
    totals = panel("Merged requests · UTC", "merges", part("merges", merges))
    title = " · ".join(alerts) or (
        "All goes on" if "Reading…" not in tanks + work + note else "Reading status…"
    )
    tone = "warn" if alerts else "ok" if title == "All goes on" else ""
    return f"""<div class="headline {tone}"><h1>{title}</h1>{when("cards")}</div>{note}
       <div>{tanks}{work}</div><div>{mac}{totals}</div>"""
