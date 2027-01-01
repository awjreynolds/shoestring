import pathlib
import re
import subprocess
import tempfile

CHROME = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"


def chrome(*a):
    with tempfile.TemporaryDirectory() as d:
        return subprocess.run(
            [
                CHROME,
                "--headless=new",
                "--disable-gpu",
                f"--user-data-dir={d}",
                "--virtual-time-budget=5000",
                *a,
            ],
            check=True,
            capture_output=True,
            text=True,
            timeout=60,
        ).stdout


here = pathlib.Path.cwd()
dom = chrome("--window-size=1280,4000", "--dump-dom", (here / "index.html").as_uri())


def pick(i):
    return re.search(rf'<svg id="{i}".*?</svg>', dom, re.DOTALL)[0]


mac, dot, gh = pick("mac"), pick("dotm"), pick("gh")
name = re.search(r'<h1 class="name">.*?</h1>', dom, re.DOTALL)[0]
who = [
    re.findall(r"<strong>([^<]+)</strong>(?:, ([a-z ]+))?(?:<i>([^<]*)</i>)?", r)
    for r in re.findall(r"<div><span class=\"in\">.*?</div>", dom, re.DOTALL)
]
tasks = [
    re.search(r"</b></span><span>([^<]+)</span>", r)[1]
    for r in re.findall(r"<div><span class=\"in\">.*?</div>", dom, re.DOTALL)
]
assert len(who) == 10 == len(tasks) and all(len(w) == 2 for w in who), (len(who), who)


def table(rows):
    def cell(m):
        return f"<td><b>{m[0]}</b>{', ' + m[1] if m[1] else ''}<i>{m[2]}</i></td>"

    return (
        "<table><tr><th>Task</th><th>Primary</th><th>Backup</th></tr>"
        + "".join(f"<tr><td>{tasks[i]}</td>{cell(who[i][0])}{cell(who[i][1])}</tr>" for i in rows)
        + "</table>"
    )


def card(t, w="", x="", c=""):
    return (
        f'<div class="card" style="{f"border-color:var(--{c})" if c else ""}"><h3>{t}</h3>'
        + (f"<strong>{w}</strong>" if w else "")
        + (f"<p>{x}</p>" if x else "")
        + "</div>"
    )


def box(y, c, t, a, b):
    return f'<rect x="140" y="{y}" width="640" height="180" rx="16" style="stroke:var(--{c});stroke-width:7;fill:none"/><text x="172" y="{y + 52}" class="t" style="fill:var(--{c})">{t}</text><text x="172" y="{y + 100}">{a}</text><text x="172" y="{y + 142}">{b}</text>'


def ln(d, c, dash=""):
    return f'<path d="{d}" style="stroke:var(--{c});{dash}"/>'


def tip(x, y, r, c):
    return f'<path d="M-13 -12L0 0L-13 12" transform="translate({x} {y}) rotate({r})" style="stroke:var(--{c})"/>'


def lab(x, y, t, r=0, a="middle"):
    return f'<text class="l" transform="translate({x} {y}) rotate({r})" text-anchor="{a}" dy="9">{t}</text>'


D = "stroke-dasharray:1 15"


def hook(y, c, t):
    return (
        ln(f"M134 {y}H104V{y + 52}H124", c) + tip(130, y + 52, 0, c) + lab(92, y + 26, t, 0, "end")
    )


flow = (
    '<svg class="map" viewBox="0 0 920 1070" style="overflow:visible"><rect width="920" height="92" rx="16" style="fill:var(--ink)"/><text x="32" y="58" class="t" style="fill:var(--bg)">You</text><text x="130" y="57" style="fill:var(--bg)">over the loop: the last word</text>'
    + ln("M300 104V158", "ink", D)
    + tip(300, 170, 90, "ink")
    + lab(326, 136, "direction and decisions", 0, "start")
    + ln("M690 172V122", "ink", D)
    + tip(690, 106, -90, "ink")
    + lab(714, 136, "claims to accept", 0, "start")
    + box(
        184, "blue", "Orchestrator", "Opus 5.6 high, one session", "Approves one exact commit SHA"
    )
    + box(
        430,
        "amber",
        "Implementers",
        "Opus 5.6 low, one worktree per task",
        "Dot: tickets in, patches out",
    )
    + box(
        676,
        "green",
        "Verification",
        "Astra 6.3 reviews once",
        "GitHub Actions, then the merge program",
    )
    + ln("M460 370V412", "ink")
    + tip(460, 420, 90, "ink")
    + ln("M460 616V658", "ink")
    + tip(460, 666, 90, "ink")
    + ln("M786 730H832V540H796", "amber")
    + tip(790, 540, 180, "amber")
    + lab(832, 635, "repair", -90)
    + ln("M786 800H894V274H796", "blue")
    + tip(790, 274, 180, "blue")
    + lab(894, 537, "delivery", -90)
    + hook(200, "violet", "watch")
    + hook(290, "pink", "tuning")
    + hook(740, "green", "shift left")
    + ln("M700 862V914", "green")
    + tip(700, 924, 90, "green")
    + '<rect x="490" y="936" width="430" height="124" rx="16" style="fill:var(--green)"/><text x="518" y="986" class="t d">Next</text><text x="518" y="1030" class="d">Approved SHA, green</text><rect y="936" width="420" height="124" rx="16" style="fill:var(--green)"/><text x="28" y="986" class="t d">Main</text><text x="28" y="1030" class="d">Same SHA, long proofs</text>'
    + ln("M482 998H440", "green")
    + tip(430, 998, 180, "green")
    + "</svg>"
)


def tank(n, pc, m, r):
    return f'<div class="tank"><h3>{n}: {pc}% left</h3><div class="g"><i style="width:{pc}%"></i><u></u><s style="left:{m}%"></s></div><p>Reset: {r}</p></div>'


loops = [
    ("blue", "Delivery", "Rolling, no batches. Critical path first."),
    ("amber", "Repair", "The author repairs. A new SHA needs a new approval."),
    (
        "green",
        "Shift left",
        "An escaped fault becomes an earlier check. A repeated AI decision becomes a program.",
    ),
    ("violet", "Watch", "Hourly check for stopped threads. Memory alarm."),
    ("pink", "Tuning", "Weekly benchmark check changes the model table."),
]
S = [
    f'{name}<p class="lead">One developer, one laptop, two subscriptions, $300 a month.</p><p class="lead soft">A long project runs in the background.</p><div class="cover"><div>{mac}</div><div>{dot}</div></div>{gh}',
    f"<h2>The map</h2>{flow}",
    "<h2>Five loops</h2>"
    + "".join(
        f'<div class="loop" style="border-color:var(--{c})"><h3>{t}</h3><p>{x}</p></div>'
        for c, t, x in loops
    ),
    '<h2>Two vendors</h2><div class="wide">'
    + card(
        "Cross-vendor review",
        "",
        "One vendor builds, the other attacks. Each model runs in its own harness.",
    )
    + card("2 × $100 beats 1 × $200", "", "Claude Max and ChatGPT Pro. Floor: $100 and $20.")
    + card(
        "Dot is a bonus", "", "Not metered on the ChatGPT tank today. Never on the critical path."
    )
    + "</div>",
    "<h2>Capability routing</h2>"
    + card("Claude", "Code, tests, proofs, security", "Never: its own reviews")
    + card("Codex", "Reviews, difficult proofs", "Never: security")
    + card(
        "Dot", "Source comparison, blind reviews, small programs", "Never: Lean, Docker, secrets"
    )
    + card("GitHub Actions", "Long builds and proof runs", "Never: agents, secrets"),
    "<h2>Models that build</h2>"
    + table([0, 1, 2, 3, 4, 9])
    + '<p class="n">Points, cost and steps per task: Artificial Analysis Coding Agent Index 2.1. Proofs: Vals Autoform-Hard, effort not stated. API prices, 30 December 2026.</p>',
    "<h2>Models that verify</h2>"
    + table([6, 7, 8, 5])
    + '<p class="n">Faults: share of known faults found, Macroscope. Security row: Artificial Analysis Coding Agent Index 2.1. API prices, 30 December 2026.</p>',
    "<h2>Fuel policy</h2>"
    + tank("Claude Ultra", 59, 71, "4 January")
    + tank("ChatGPT Pro", 87, 95, "6 January")
    + '<p class="n">Line: even pace. Stripes: reserve. 30 December.</p><div class="two">'
    + card("Balanced", "Near the even pace", "Claude builds low, Codex reviews medium.")
    + card("Burn down", "48 h to the reset, above the pace", "This vendor builds, at high effort.")
    + card("Dial down", "Below half of the pace", "Only lead, hard and security work, or reviews.")
    + card("Reserve", "10%, or 3% in a burn down", "No new threads.")
    + '</div><p class="n">Enforced by a PreToolUse hook. A human override is logged.</p>',
    "<h2>Dot without write access</h2>"
    + card("1. Ticket", "GitHub", "Claude writes it.", "blue")
    + card("2. Work", "Dot's own workspace", "Reads the public repository.", "amber")
    + card("3. Patch", "Google Docs folder", "Also questions and answers.", "amber")
    + card("4. Pull request", "GitHub", "Claude reads, tests and opens it.", "amber"),
    f'<h2>One laptop, up to 17 other machines</h2><div class="cover"><div>{mac}<h3>MacBook</h3><p>48 GB. Six heavy slots, 14 GB cap per job.</p></div><div>{dot}<h3>Dot</h3><p>Its own workspace. Light work.</p></div></div>{gh}<h3>GitHub Actions</h3><p>16 standard runners, free for public repositories. 90 minutes per job, no secrets.</p><p class="big">6 h 41 min of jobs in 42 minutes</p>',
]
css = """@page{size:1080px 1350px;margin:0}*{box-sizing:border-box;margin:0;-webkit-print-color-adjust:exact;print-color-adjust:exact}
:root{--bg:#0e1116;--ink:#f4f4f2;--soft:#b7bbc2;--rule:#343a43;--blue:#5b93ff;--amber:#ffb400;--green:#25c57d;--violet:#b48cff;--pink:#ff74ab}
body{width:1080px;background:var(--bg);color:var(--ink);font:400 34px/1.35 Figtree,sans-serif}
.s{width:1080px;height:1350px;padding:80px 80px 90px;position:relative;overflow:hidden;break-after:page;display:flex;flex-direction:column;background:var(--bg)}.s:last-child{break-after:auto}
.f{position:absolute;left:80px;right:80px;bottom:34px;display:flex;justify-content:space-between;font-size:22px;color:var(--soft)}
h2{font-size:68px;line-height:1.05;font-weight:800;letter-spacing:-.02em;margin-bottom:44px}h3{font-size:40px;line-height:1.15;font-weight:800;margin-bottom:8px}p{color:var(--soft)}
.name{margin:10px 0 44px;line-height:0}.name svg{width:100%;overflow:visible}.name text{font:800 122px Figtree;fill:var(--ink)}.name .small{font-size:64px}.name path{fill:none}.name .l1{stroke:var(--ink);stroke-width:15}.name .l2{stroke:var(--bg);stroke-width:10}.name .l3{stroke:var(--ink);stroke-width:4;stroke-dasharray:3 6}.name .knot{fill:var(--bg);stroke:var(--ink);stroke-width:4}.name .tip{fill:var(--ink)}
.lead{font-size:50px;line-height:1.25;color:var(--ink)}.lead.soft{color:var(--soft);margin:14px 0 50px}
.cover{display:grid;grid-template-columns:1fr 1fr;gap:50px;margin-bottom:40px;align-items:start}.cover svg{height:250px;width:100%;display:block;margin-bottom:16px}#gh{width:100%;display:block;margin-bottom:20px}#mac,#dotm,#gh{fill:none}#mac text{font:600 14px Figtree;text-anchor:middle}
.map{width:100%;margin-top:-10px}.map path{fill:none;stroke-width:7;stroke-linecap:round;stroke-linejoin:round}.map text{font:400 29px Figtree;fill:var(--ink)}.map .t{font-weight:800;font-size:38px}.map .d{fill:#0e1116}.map .d:not(.t){font-weight:600}.map .l{font-weight:600;font-size:25px;paint-order:stroke;stroke:var(--bg);stroke-width:14px}
.loop{border-top:9px solid;padding:24px 0 52px;font-size:38px}.loop h3{font-size:46px}.wide .card{padding:44px 44px;margin-bottom:36px;font-size:42px}.wide h3{font-size:54px;margin-bottom:14px}.card{border:3px solid var(--rule);border-radius:20px;padding:28px 34px;margin-bottom:24px}.card strong{display:block;font-weight:600;margin-bottom:4px}
.two{display:grid;grid-template-columns:1fr 1fr;gap:20px;margin-top:20px}.two .card{margin:0;padding:22px 26px;font-size:28px}.two h3{font-size:34px}
table{border-collapse:collapse;width:100%;font-size:29px}th{text-align:left;font-weight:400;color:var(--soft);font-size:25px}td,th{padding:20px 16px 20px 0;border-bottom:2px solid var(--rule);vertical-align:top;line-height:1.3}table{table-layout:fixed}th:first-child{width:25%}td b{white-space:nowrap}td i{display:block;font-style:normal;color:var(--soft);font-size:24px}td i:empty{display:none}
.n{font-size:25px;margin-top:22px}.big{font-size:52px;font-weight:800;line-height:1.1;color:var(--ink);margin-top:34px}
.tank{margin-bottom:22px}.g{position:relative;height:44px;border:4px solid var(--ink);border-radius:12px;margin:10px 0 8px}.g i{position:absolute;inset:0 auto 0 0;background:var(--ink)}.g u{position:absolute;inset:0 auto 0 0;width:10%;background:repeating-linear-gradient(135deg,#0e1116 0 6px,#f4f4f2 6px 12px)}.g s{position:absolute;top:-14px;bottom:-14px;width:8px;background:var(--ink);outline:5px solid var(--bg)}.tank p{font-size:27px}"""
page = here / "tmp-linkedin.html"
page.write_text(
    '<!DOCTYPE html><html lang="en"><head><meta charset="utf-8"><title>Shoestring</title><link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=Figtree:wght@400;600;800&display=swap"><style>'
    + css
    + "</style></head><body>"
    + "".join(
        f'<div class="s">{x}<div class="f"><span>Shoestring</span><span>{i} / {len(S)}</span></div></div>'
        for i, x in enumerate(S, 1)
    )
    + "</body></html>"
)  # direct write: a page for this run only
chrome(
    "--no-pdf-header-footer",
    f"--print-to-pdf={here}/shoestring-factory-linkedin.pdf",
    page.as_uri(),
)
page.unlink()
