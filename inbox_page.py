"""HotL, human over the loop. Start one page for this Mac. Use --demo for examples."""

import argparse
import json
import os
import re
import secrets
import stat
import sys
import time
import webbrowser
from collections import Counter
from datetime import datetime, timedelta
from html import escape as e
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlsplit

import inbox
import inbox_status
from loop import own_code, state_owner

PORT = 8765
UI = Path(__file__).with_name("inbox_ui")
ICONS = {
    "inbox": "M3 13 6 4h12l3 9v6H3z M3 13h5l2 3h4l2-3h5",
    "undo": "m9 5-6 6 6 6 M3 11h11q7 0 7 8",
    "check": "m5 12 4 4L19 6",
    "damage": "M10 5Q12 1 14 5l8 14q1 2-2 2H4q-3 0-2-2z M12 10v4 M12 17v.4",
    "chat": "M21 11a9 8 0 0 1-11 8l-6 2 1-5a9 8 0 1 1 16-5Z M8 10h8 M8 13h5",
    "zoom": "M4 10V4h6 M14 4h6v6 M20 14v6h-6 M10 20H4v-6",
    "pen": "M4 16 16 4l4 4L8 20l-5 1z M13 7l4 4",
    "cross": "M6 6l12 12 M6 18 18 6",
}


def icon(name):
    return f'<svg aria-hidden="true" viewBox="0 0 24 24"><path d="{ICONS[name]}"/></svg>'


def local(stamp):
    return datetime.fromisoformat(stamp).astimezone()


def age(stamp):
    mins = max(0, int((datetime.now().astimezone() - local(stamp)).total_seconds() / 60))
    if mins < 1:
        return "now"
    return f"{mins} min ago" if mins < 60 else f"{mins // 60} h ago"


def pictures(terms):
    return [s for s in terms["evidence"] if Path(s).suffix.lower() in (".png", ".jpg", ".jpeg")][:2]


def picture(one, index, demo):
    """Open the path in the record, component by component, without following links."""
    name = pictures(one["revisions"][-1]["terms"])[index]
    if demo:
        root = UI.resolve()
    else:
        project = inbox.project_of(one["project"])
        if project.name != one["project"]:
            raise ValueError
        root = state_owner.top(project.folder) or project.folder.resolve()
    parts = (root / name).relative_to(root).parts
    if ".." in parts or not parts:
        raise ValueError
    fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY)
    try:
        for part in parts:
            child = os.open(part, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd)
            os.close(fd)
            fd = child
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise ValueError
        with os.fdopen(fd, "rb", closefd=False) as file:
            data = file.read()
    finally:
        os.close(fd)
    png = name.lower().endswith(".png")
    if not data.startswith(b"\x89PNG\r\n\x1a\n" if png else b"\xff\xd8\xff"):
        raise ValueError
    return data, "image/png" if png else "image/jpeg"


def evidence(one):
    terms = one["revisions"][-1]["terms"]
    images, notes = "", ""
    names = pictures(terms)
    for n, name in enumerate(names):
        query = urlencode({"id": one["id"], "rev": one["revision"], "n": n})
        label = e(Path(name).name) if len(names) == 2 else "Enlarge picture"
        images += f"""<button class="picture" data-open="zoom">
          <img src="/picture?{e(query)}" alt="{e(Path(name).name)}">
          <span>{label} · Asked {inbox.clock(one["asked_at"])}{icon("zoom")}</span></button>"""
    for key, label in (
        ("advice", "Session’s advice"),
        ("waiting", "Without an answer"),
        ("target", "Target"),
        ("checked", "Checked against"),
    ):
        if terms[key]:
            notes += f'<p class="{key}"><b>{label}</b> {e(terms[key])}</p>'
    if terms["steps"]:
        notes += "<ol>" + "".join(f"<li>{e(s)}</li>" for s in terms["steps"]) + "</ol>"
    facts = [s for s in terms["evidence"] if s not in names]
    if facts:
        notes += "<h2>Evidence</h2><ul>" + "".join(f"<li>{e(s)}</li>" for s in facts) + "</ul>"
    if "notice" in one:
        notes += "<p>The damage notice failed.</p>"
    comments = one["revisions"][-1]["comments"]
    if comments:
        last = comments[-1]
        status = "In discussion" if one["talk"] else "Comment read by the session"
        notes += f"<p><b>{status} · {inbox.clock(last['at'])}</b>{e(last['words'])}</p>"
    return images + '<div class="summary">' + notes + "</div>"


def button(key, label, verb, value="", style="", glyph=""):
    attr = "data-open" if verb in ("chat", "words") else "data-verb"
    mark = icon(glyph) if glyph else ""
    shortcut = f'aria-keyshortcuts="{key}"' if key else ""
    hint = f"<kbd>{key}</kbd>" if key else ""
    return f"""<button class="{style}" {attr}="{verb}" value="{e(value)}"
      {shortcut}>{mark}{e(label)}{hint}</button>"""


def session(one):
    vendor, _, name = one["owner"].partition(": ")
    if vendor == "Claude" and name:
        return f"the session {name} in your Claude app"
    if vendor == "Codex" and name:
        return f"the session {name} in Codex on your Mac"
    if vendor.startswith("terminal of "):
        return "the " + one["owner"]
    return "the session " + one["owner"]


def actions(one):
    action, terms = one["action"], one["revisions"][-1]["terms"]
    if action == "damage":
        return '<div class="actions">' + button("S", "Seen", "seen", style="primary") + "</div>"
    warning = ""
    if action in inbox.CLICK:
        choices = terms["choices"]
        buttons = (
            "".join(button(str(n), text, "answer", text) for n, text in enumerate(choices, 1))
            if choices
            else button("Y", "Yes", "answer", "yes", "primary", "check")
        )
    else:
        label = "Confirm in chat" if action == "hands" else "Yes, in the chat"
        warning = (
            "You must tell the session when you finish this step."
            if action == "hands"
            else ("Only your own words in the session give permission.")
        )
        warning = f'<p class="gate">{icon("chat")}{warning}</p>'
        buttons = button("Y", label, "chat", glyph="chat")
    no = "None of these" if terms["choices"] else "No"
    buttons += button("N", no, "answer", "no", glyph="cross")
    change = "The screen differs" if action == "hands" else "Suggest a change"
    other = button("B", change, "words", style="quiet", glyph="pen")
    copy = button("D", "Copy for discussion", "copy", style="quiet", glyph="chat")
    return f"""<div class="actions">{warning}<div>{buttons}</div><div>{other}{copy}</div>
        <div id="copied" role="status" hidden></div></div>"""


def dialogs(one):
    back = "<button data-close>Back <kbd>Esc</kbd></button>"
    result = f"""<dialog id="zoom" aria-labelledby="image-title">
      <div class="zoom-head"><h2 id="image-title">Picture</h2>
      <button id="enlarge">Enlarge</button>{back}</div>
      <div id="stage"><img alt=""></div></dialog>"""
    if one["action"] == "damage":
        return result
    hands = one["action"] == "hands"
    if one["action"] not in inbox.CLICK:
        answer = "done" if hands else "yes"
        result += f"""<dialog id="chat" aria-labelledby="chat-title">
          <h2 id="chat-title">Open {e(session(one))}</h2>
          <p>This step needs your own words in the chat.</p>
          <p>To confirm, type <b>{answer} {e(one["id"])}</b> in the chat.</p>
          <p>You have sent no answer yet.</p>{back}</dialog>"""
    change = "What do you see on your screen?" if hands else "What would you change?"
    context = (
        f"Discuss project {inbox.quoted(one['project'])}, question {inbox.quoted(one['id'])}, "
        f"revision {one['revision']}. Title: {inbox.quoted(one['revisions'][-1]['terms']['title'])}. "
        "Summarise the question and give your advice. This is no answer or permission."
    )
    return (
        result
        + f"""<dialog id="words" aria-labelledby="prompt">
      <h2><label id="prompt" for="reply">{change}</label></h2>
      <textarea id="reply" maxlength="1200" rows="4"></textarea>
      <p>Your session gets a comment. The question stays open.</p>
      <div class="buttons">{back}{button("Enter", "Send comment", "talk", style="primary")}</div></dialog>
      <p id="context" hidden data-session="{e(session(one))}">{e(context)}</p>"""
    )


def question(one, demo, skip):
    action = one["action"]
    terms = one["revisions"][-1]["terms"]
    kind = {"choose": "Choice", "look": "Design review", "hands": "Manual task"}.get(
        action, action.title()
    )
    mark = icon("damage") if action == "damage" else ""
    example = "Example · " if demo else ""
    return f"""<article class="{action}">
      <div class="body"><div class="project">{e(one["project"])}{skip}</div>
      <div class="meta"><strong>{mark}{kind}</strong>{age(one["asked_at"])}
      <small>{example}{e(one["id"])} · rev {one["revision"]}</small></div>
      <p class="about">{e(terms["about"])}</p>
      <h1 tabindex="-1">{e(terms["title"])}</h1>{evidence(one)}</div>
      {actions(one)}</article>{dialogs(one)}"""


def answers(asks):
    """The latest answer on each card, plus a count only where the record gives a time."""
    today, rows, read = datetime.now().date(), [], 0
    for one in asks:
        part = one["revisions"][-1]
        if "reply" not in part:
            continue
        reply = part["reply"]
        if "read_at" in one and local(one["read_at"]).date() >= today - timedelta(days=1):
            read += 1
        stamp = local(reply["at"])
        if stamp.date() != today and one["state"] not in inbox.REPLIED:
            continue
        state = {
            "answered": "Saved",
            "read": "Read by the session",
            "done": "Done",
            "withdrawn": "Withdrawn",
        }[one["state"]]
        if part.get("outcome"):
            state += " · " + part["outcome"]
        if (
            one["state"] == "answered"
            and (datetime.now().astimezone() - stamp).total_seconds() >= 3600
        ):
            state += f" · Still unread. Check python3 -B start.py {one['project']}"
        rows.append(
            {
                "id": one["id"],
                "rev": one["revision"],
                "state": state,
                "undo": one["state"] == "answered" and reply["via"] == "page",
                "time": reply["at"],
                "today": stamp.date() == today,
                "via": reply["via"],
                "title": part["terms"]["title"],
                "answer": reply["words"],
            }
        )
    return sorted(rows, key=lambda row: row["time"], reverse=True), read


def state(asks, run):
    damage, waits, *_ = inbox.queue(asks)
    rows, read = answers(asks)
    return {
        "comments": {
            i["id"]: [i["talk"], len(i["revisions"][-1]["comments"])] for i in damage + waits
        },
        "run": run,
        "known": {i["id"]: i["revision"] for i in damage + waits},
        "answers": rows,
        "read": read,
    }


def history(rows, latest):
    items = ""
    for row in rows:
        stamp = local(row["time"])
        when = stamp.strftime("%H:%M" if row["today"] else "%d %b")
        key = "U" if row is latest else ""
        undo = button(key, "Undo", "undo", style="quiet", glyph="undo") if row["undo"] else ""
        items += f"""<li data-id="{e(row["id"])}" data-rev="{row["rev"]}"><time>{when}</time>
          <div><b>{e(row["title"])}</b> · {e(row["answer"])}
          <small>{e(row["id"])} · {e(row["via"])} · <span>{e(row["state"])}</span></small></div>{undo}</li>"""
    return f"<ol>{items}</ol>" if items else ""


def page(http, asks, args):
    current = state(asks, http.run)
    damage, waits, *_ = inbox.queue(asks)
    names = Counter(i["project"] for i in damage + waits)
    focus, project = args.get("focus"), args.get("project", "")
    if project not in names:
        project = ""
    more = len(waits) - inbox.LIMIT
    show = "all" in args or (
        project and not any(i["project"] == project for i in damage + waits[: inbox.LIMIT])
    )
    shown = damage + (waits if show else waits[: inbox.LIMIT])
    selected = [i for i in shown if not project or i["project"] == project]
    tabs = ""
    for name, count in [("", len(damage) + len(waits)), *names.items()]:
        selected_tab = 'aria-current="page"' if name == project else ""
        link = "/?" + urlencode({"project": name}) if name else "/"
        tabs += f'<a href="{e(link)}" {selected_tab}>{e(name) or "All"} <b>{count}</b></a>'
    if more > 0 and not show:
        tabs += f'<a href="/?all=1">Show all · {more} more</a>'
    rows = current["answers"]
    if selected:
        one = next((i for i in selected if i["id"] == focus), selected[0])
        after = selected[(selected.index(one) + 1) % len(selected)]
        link = urlencode({"project": project, "focus": after["id"]} | ({"all": 1} if show else {}))
        skip = f'<a href="/?{e(link)}">Next →</a>' if after != one else ""
        body = question(one, http.demo, skip)
        reading, revision = one["id"], one["revision"]
    else:
        reading, revision = "", 0
        read = current["read"]
        since = ""
        if read:
            noun = "answer" if read == 1 else "answers"
            since = f"<p>Since yesterday, sessions read {read} {noun}.</p>"
        body = f"""<article class="body digest"><div class="complete">{icon("check")}</div>
          <h1 tabindex="-1">Nothing waits for you</h1><p>New questions appear here automatically.</p>{since}</article>"""
    saved = next((r for r in rows if r["id"] == args.get("saved")), None)
    latest = next((row for row in rows if row["undo"]), None)
    count = sum(row["today"] for row in rows)
    receipt = ""
    if saved and selected:
        rows.remove(saved)
        receipt = (
            '<section class="digest receipt" role="status">'
            + history([saved], latest)
            + "</section>"
        )
    today = [row for row in rows if row["today"]]
    older = history([row for row in rows if not row["today"]], latest)
    return f"""<!doctype html><html lang="en"><head><meta charset="utf-8">
      <meta name="viewport" content="width=device-width, initial-scale=1">
      <meta name="csrf-token" content="{http.token}">
      <title>HotL</title><link rel="icon" href="data:,"><link rel="stylesheet" href="/page.css">
      <script src="/page.js" defer></script></head>
      <body data-run="{http.run}" data-id="{e(reading)}" data-rev="{revision}"
        data-known="{e(json.dumps(current["known"], separators=(",", ":")))}"
        data-comments="{e(json.dumps(current["comments"].get(reading)))}">
      <div id="news" role="status" hidden><a href="/"></a></div>
      <main><header><div class="brand">{icon("inbox")}HotL <small>human over the loop</small></div>
        <a href="/status">Status</a>{"<b>Demo</b>" if http.demo else ""}</header>
      <nav aria-label="Projects">{tabs}</nav><div class="content">{receipt}{body}
      <section class="digest" aria-live="polite"><h2>Your answers today · {count}</h2>{history(today, latest)}
      {"<h2>Earlier answers</h2>" if older else ""}{older}</section></div></main></body></html>"""


def status(http):
    body = (
        "<p>Demo · Status needs a live project list.</p>"
        if http.demo
        else inbox_status.show(http.reader.snapshot())
    )
    return f"""<!doctype html><html lang="en"><head><meta charset="utf-8">
      <meta name="viewport" content="width=device-width, initial-scale=1">
      <title>Status · HotL</title><link rel="icon" href="data:,"><link rel="stylesheet" href="/page.css">
      <script src="/status.js" defer></script></head><body><main class="status">
      <header><nav aria-label="Views"><a href="/">{icon("inbox")}Decisions</a>
      <a href="/status" aria-current="page"><svg aria-hidden="true" viewBox="0 0 24 24">
      <path d="M2 12h5l3-9 4 18 3-9h5"/></svg>Status</a></nav></header>
      <div id="status">{body}</div></main></body></html>"""


class Handler(BaseHTTPRequestHandler):
    def valid(self):
        host = f"127.0.0.1:{self.server.server_port}"
        origin = self.headers.get_all("Origin", [])
        if (
            self.headers.get_all("Host") != [host]
            or (origin or self.command == "POST")
            and origin != ["http://" + host]
        ):
            self.send_error(403)
            return False
        return True

    def send(self, content, kind="text/html; charset=utf-8", status=200):
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(content)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "same-origin")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'self'; img-src 'self' data:; frame-ancestors 'none'; form-action 'self'; base-uri 'none'",
        )
        self.end_headers()
        self.wfile.write(content)

    def do_GET(self):
        if not self.valid():
            return
        try:
            url = urlsplit(self.path)
            args = {k: v[0] for k, v in parse_qs(url.query).items()}
            if url.path == "/status":
                return self.send(status(self.server).encode())
            if url.path in ("/page.js", "/page.css", "/status.js"):
                kind = "text/javascript" if url.path.endswith(".js") else "text/css"
                return self.send(self.server.files[UI / url.path[1:]], kind)
            asks = inbox.asks_of()
            if url.path == "/":
                return self.send(page(self.server, asks, args).encode())
            if url.path == "/state":
                return self.send(
                    json.dumps(state(asks, self.server.run)).encode(), "application/json"
                )
            if url.path == "/picture" and args["n"] in ("0", "1"):
                for one in asks:
                    if (
                        one["state"] == "open"
                        and one["id"] == args["id"]
                        and str(one["revision"]) == args["rev"]
                    ):
                        return self.send(*picture(one, int(args["n"]), self.server.demo))
        except inbox.Refused as error:
            return self.send(str(error).encode(), "text/plain; charset=utf-8", 503)
        except (LookupError, ValueError, OSError):
            pass
        self.send_error(404)

    def do_POST(self):
        if not self.valid():
            return
        length = self.headers.get("Content-Length", "")
        if (
            self.path != "/"
            or self.headers.get_content_type() != "application/x-www-form-urlencoded"
            or not re.fullmatch("[0-9]{1,5}", length)
            or not 0 < int(length) <= 32768
        ):
            return self.send_error(400)
        try:
            params = parse_qs(
                self.rfile.read(int(length)).decode(), max_num_fields=5, keep_blank_values=True
            )
            form = {k: v[0] for k, v in params.items() if len(v) == 1}
            if not secrets.compare_digest(
                form.pop("token", "").encode(), self.server.token.encode()
            ):
                return self.send(b"This page is old. Reload", "text/plain", 403)
            if set(form) != {"id", "rev", "verb", "words"} or len(form) + 1 != len(params):
                raise ValueError
            inbox.from_page(form["id"], int(form["rev"]), form["verb"], form["words"])
        except (KeyError, ValueError):
            return self.send_error(400)
        except (inbox.Refused, OSError) as error:
            return self.send(
                str(error).removeprefix("REFUSED: ").encode(), "text/plain; charset=utf-8", 409
            )
        self.send(b"", "text/plain", 204)


def sources():
    """Keep the browser files with the Python version which serves them."""
    files = own_code.files(__file__, UI.parent)
    return files | {
        path: own_code.content(path) for path in (UI / "page.js", UI / "page.css", UI / "status.js")
    }


def serve(http):
    """Return for a restart after two seconds without another change."""
    http.timeout = 0.5
    previous, check, since = http.files, 0, 0
    while True:
        http.handle_request()
        now = time.monotonic()
        if now < check:
            continue
        check = now + http.timeout
        current = sources()
        if current != previous:
            previous, since = current, now
        elif current != http.files and now - since >= 2:
            return


def server(port, demo=False):
    http = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    http.token, http.run = secrets.token_urlsafe(), secrets.token_urlsafe(12)
    http.reader = inbox_status.Reader()
    http.demo, http.files = demo, sources()
    return http


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--demo", action="store_true")
    parser.add_argument("--port", type=int, default=PORT)
    parser.add_argument("--open", dest="browser", action="store_true", help="open a browser tab")
    options = parser.parse_args()
    try:
        with server(options.port, options.demo) as http:
            if options.demo:
                import inbox_demo

                demo = inbox_demo.start()
            address = f"http://127.0.0.1:{http.server_port}/"
            print(f"HotL at {address}", flush=True)
            if options.browser:
                webbrowser.open_new_tab(address)
            serve(http)
        args = [sys.executable, "-B", __file__, "--port", str(http.server_port)]
        if options.demo:
            demo.cleanup()
            args.append("--demo")
        os.execv(sys.executable, args)
    except KeyboardInterrupt:
        pass
    except OSError as error:
        parser.error(str(error))
