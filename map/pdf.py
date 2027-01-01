import pathlib
import re
import struct
import subprocess
import tempfile

CHROME = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
s = pathlib.Path("index.html").read_text()


def drop_media(t):
    while m := re.search(r"@media\s*\([^)]*max-width[^{]*\{", t):
        i, depth = m.end(), 1
        while depth:
            depth += {"{": 1, "}": -1}.get(t[i], 0)
            i += 1
        t = t[: m.start()] + t[i:]
    return t


for kind, hide in (("long", ""), ("short", "main>section:not(:has(.fleet)){display:none}\n")):
    head = pathlib.Path(f"shoestring-factory-{kind}.png").read_bytes()[:24]
    h = struct.unpack(">II", head[16:24])[1] // 2 + 40
    t = drop_media(s.replace('<html lang="en">', '<html lang="en" data-theme="dark">'))
    i = t.index("</style>")
    css = f"{hide}@page{{size:1280px {h}px;margin:0}}*{{-webkit-print-color-adjust:exact;print-color-adjust:exact}}html{{background:#0e1116}}html,body{{width:1280px}}\n"
    page = pathlib.Path(f"tmp-{kind}.html")
    page.write_text(t[:i] + css + t[i:])  # direct write: a page for this run only
    with tempfile.TemporaryDirectory() as d:
        subprocess.run(
            [
                CHROME,
                "--headless=new",
                "--disable-gpu",
                "--no-pdf-header-footer",
                f"--user-data-dir={d}",
                "--virtual-time-budget=5000",
                "--window-size=1280,4000",
                f"--print-to-pdf={pathlib.Path.cwd()}/shoestring-factory-{kind}.pdf",
                page.resolve().as_uri(),
            ],
            check=True,
            capture_output=True,
            timeout=60,
        )
    page.unlink()
