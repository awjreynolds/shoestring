"""Drive HotL over HTTP against a private queue shared with the command line."""

import json
import os
import signal
import subprocess
import sys
import tempfile
import threading
import unittest
from contextlib import closing
from html.parser import HTMLParser
from http.client import HTTPConnection
from pathlib import Path
from unittest.mock import patch
from urllib.parse import urlencode

import inbox
import inbox_page
import project_list


class Card(HTMLParser):
    def __init__(self, html):
        super().__init__()
        self.tags = []
        self.buttons = []
        self.images = []
        self.form = {}
        self.feed(html)

    def handle_starttag(self, tag, pairs):
        self.tags.append(tag)
        attrs = dict(pairs)
        if tag == "meta" and attrs.get("name") == "csrf-token":
            self.form["token"] = attrs["content"]
        if tag == "body":
            self.form.update(id=attrs["data-id"], rev=attrs["data-rev"])
        if tag == "button":
            self.buttons.append(attrs)
        if tag == "img" and "src" in attrs:
            self.images.append(attrs["src"])

    def answers(self):
        return [b["value"] for b in self.buttons if b.get("data-verb") == "answer"]


class Page(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.root = self.home / "state"
        self.root.mkdir()
        self.machine = self.home / "machine.toml"
        self.machine.write_text(
            f'[[projects]]\nname="shop"\nsettings="{self.home}/shop.toml"\ncheckout="{self.home}"\nslots=1\n'
        )
        (self.home / "shop.toml").write_text(
            f'checkout="{self.home}"\n[lead]\nfolder="{self.root}"\n'
        )
        self.enterContext(patch.dict(os.environ, FACTORY_MACHINE=str(self.machine)))
        self.enterContext(patch.object(inbox_page.Handler, "log_message", lambda *_: None))
        self.http = self.enterContext(inbox_page.server(0))
        self.host = f"127.0.0.1:{self.http.server_port}"
        self.origin = "http://" + self.host
        self.assertEqual(self.http.server_address[0], "127.0.0.1")
        worker = threading.Thread(target=self.http.serve_forever, args=(0.01,))
        worker.start()
        self.addCleanup(worker.join)
        self.addCleanup(self.http.shutdown)

    def request(self, path="/", status=200, form=None, **headers):
        method, body = "GET", None
        if form is not None:
            method, body = "POST", urlencode(form)
            headers = {
                "Content-Type": "application/x-www-form-urlencoded",
                "Origin": self.origin,
            } | headers
        with closing(HTTPConnection(self.host, timeout=5)) as client:
            client.request(method, path, body, {k: v for k, v in headers.items() if v is not None})
            response = client.getresponse()
            self.headers = response.headers
            data = response.read()
            self.assertEqual(response.status, status, data[:200])
            return data

    def ask(self, action="look", project="shop", owner="Claude: Shop", key="sign", **extra):
        terms = dict.fromkeys(inbox.TEXTS, "") | {name: [] for name in inbox.LISTS}
        terms.update(
            about="Shop signs", title="Is the sign clear?", advice="Larger", waiting="Print run"
        )
        terms |= extra
        with inbox.changed() as asks:
            inbox.put(
                asks,
                project_list.Project(project),
                {"action": action, "source": "shop", "object": key},
                terms,
                owner,
            )
        return Card(self.request().decode())

    def click(self, card, words="", verb="answer", status=204, **more):
        return self.request(status=status, form=card.form | {"verb": verb, "words": words} | more)

    def test_demo_command_only_sees_examples(self):
        self.ask()
        before = inbox.place().read_bytes()
        command = [sys.executable, "-B", inbox_page.__file__, "--demo", "--port", "0"]
        with subprocess.Popen(
            command, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True
        ) as child:
            try:
                line = child.stdout.readline()
                self.assertTrue(line.startswith("HotL at http://127.0.0.1:"), line)
                self.origin = line.split()[-1].rstrip("/")
                self.host = self.origin.split("//")[1]
                page = self.request().decode()
                self.assertIn("Example", page)
                self.assertNotIn("Shop signs", page)
                card = Card(page)
                self.assertEqual(self.headers["X-Content-Type-Options"], "nosniff")
                self.assertTrue(self.request(card.images[0]).startswith(b"\x89PNG"))
                self.click(card, card.answers()[0])
                self.assertIn(b"Saved", self.request())
            finally:
                child.send_signal(signal.SIGINT)
                child.communicate(timeout=10)
        self.assertEqual(inbox.place().read_bytes(), before)

    def test_discussion_context_is_no_answer_and_names_the_session(self):
        card = self.ask("publish")
        html = self.request().decode()
        self.assertIn("Copy for discussion", html)
        self.assertIn("the session Shop in your Claude app", html)
        context = html.split('id="context"')[1].split("</p>")[0]
        for word in ("shop-1", "Is the sign clear?", "shop"):
            self.assertIn(word, context)
        self.assertNotIn("yes", context)
        self.assertNotIn("href=", context)
        self.assertFalse(inbox.asks_of()[0]["talk"])
        self.click(card, "yes", "talk")
        self.assertEqual(inbox.asks_of()[0]["state"], "open")
        self.click(card, "no", "talk", 409)
        self.assertEqual(inbox.asks_of()[0]["state"], "open")

    def test_never_undo_the_session_answer(self):
        card = self.ask("merge")
        inbox.run_known(
            inbox.parser().parse_args(["answer", "shop-1", "1", "yes", "--via", "own chat"])
        )
        self.assertNotIn(b'data-verb="undo"', self.request())
        self.click(card, verb="undo", status=409)
        self.assertEqual(inbox.asks_of()[0]["state"], "answered")

    def test_all_damage_stays_ahead_of_the_limit(self):
        for n in range(inbox.LIMIT + 1):
            self.ask(key=str(n))
        self.assertIn(b"Show all", self.request())
        self.assertEqual(Card(self.request("/?all=1&focus=shop-8").decode()).form["id"], "shop-8")
        self.ask("damage", title="Flood")
        self.assertIn(b"Flood", self.request())

    def test_buttons_and_requests_for_every_action(self):
        for action in inbox.ACTIONS:
            with self.subTest(action=action):
                options = ["Green", "Blue"] if action == "choose" else []
                card = self.ask(action, choices=options)
                if action == "reply":
                    self.assertEqual(card.form["id"], "")
                    card.form.update(id=inbox.asks_of()[-1]["id"], rev="1")
                first = inbox.place().read_bytes()
                self.click(card, "yes", status=400, via="own chat")
                self.click(card, "other", status=409)
                self.click(card, verb="done", status=409)
                if action != "damage":
                    self.click(card, verb="seen", status=409)
                if action != "look":
                    self.click(card, "yes", status=409)
                self.assertEqual(inbox.place().read_bytes(), first)
                if action in ("reply", "damage"):
                    self.assertEqual(card.answers(), [])
                    self.click(card, "no", status=409)
                    if action == "damage":
                        self.assertIn("seen", [b.get("data-verb") for b in card.buttons])
                        self.click(card, verb="seen")
                    continue
                if action in inbox.CLICK:
                    self.assertEqual(card.answers(), options or ["yes", "no"])
                else:
                    self.assertEqual(card.answers(), ["no"])
                    self.assertTrue(any(b.get("data-open") == "chat" for b in card.buttons))
                    self.click(card, "done", status=409)
                self.click(card, card.answers()[0])
                one = inbox.asks_of()[-1]
                reply = one["revisions"][-1]["reply"]
                self.assertEqual(
                    (one["state"], reply["via"], reply["answer"]),
                    ("answered", "page", card.answers()[0]),
                )

    def test_host_origin_token_and_headers(self):
        card = self.ask()
        self.assertEqual(card.form.get("token"), self.http.token)
        self.assertEqual(self.headers["Referrer-Policy"], "same-origin")
        self.assertIn("frame-ancestors 'none'", self.headers["Content-Security-Policy"])
        self.assertEqual(self.headers["Cache-Control"], "no-store")
        for field in ("Host", "Origin"):
            self.request(status=403, **{field: "elsewhere"})
            self.request(status=403, form=card.form, **{field: "elsewhere"})
        self.request(status=403, form=card.form, Origin=None)
        self.http.token = "new"
        self.assertIn(b"This page is old. Reload", self.click(card, "yes", status=403))
        self.assertEqual(inbox.asks_of()[0]["state"], "open")

    def test_comment_and_two_tabs_and_a_new_revision(self):
        old = self.ask()
        fresh = self.ask(title="Which sign?")
        self.assertIn(b"changed", self.click(old, "yes", status=409))
        self.click(fresh, "larger", "talk")
        self.assertTrue(inbox.asks_of()[0]["talk"])
        self.click(fresh, "yes")
        before = inbox.place().read_bytes()
        self.assertIn(b"answered", self.click(fresh, "no", status=409))
        self.click(fresh, "text", "talk", 409)
        self.assertEqual(inbox.place().read_bytes(), before)
        self.click(fresh, verb="undo")
        self.click(fresh, "yes", status=409)
        self.assertTrue(inbox.asks_of()[0]["talk"])
        self.assertEqual(inbox.asks_of()[0]["state"], "open")

    def test_undo_ends_at_read_and_receipts_follow_the_record(self):
        card = self.ask()
        self.click(card, "yes")

        def check(label, undo=False):
            html = self.request().decode()
            self.assertIn("Nothing waits for you", html)
            self.assertIn(label, html)
            self.assertEqual('data-verb="undo"' in html, undo)
            row = json.loads(self.request("/state"))["answers"][0]
            self.assertEqual((row["state"], row["undo"]), (label, undo))

        check("Saved", True)
        inbox.run_known(inbox.parser().parse_args(["read", "shop-1", "1"]))
        self.click(card, verb="undo", status=409)
        check("Read by the session")
        inbox.run_known(inbox.parser().parse_args(["done", "shop-1", "1", "--outcome", "Printed"]))
        check("Done · Printed")
        self.assertIn(b"Since yesterday", self.request())

    def test_one_shortcut_for_the_latest_undo(self):
        self.click(self.ask(), "yes")
        self.click(self.ask(key="door"), "no")
        page = self.request().decode()
        self.assertEqual(page.count('data-verb="undo"'), 2)
        self.assertEqual(page.count('aria-keyshortcuts="U"'), 1)

    def test_record_text_stays_text(self):
        text = '"><script>alert(1)</script><iframe src="https://example.org">'
        card = self.ask(
            project=text,
            owner=text,
            **dict.fromkeys(inbox.TEXTS, text),
            **{name: [text] for name in inbox.LISTS},
        )
        self.assertEqual(card.answers(), [text])
        self.click(card, text)
        for view in (card, Card(self.request().decode())):
            self.assertEqual(view.tags.count("script"), 1)
            self.assertNotIn("iframe", view.tags)
        self.assertIn(b"&lt;script&gt;", self.request())

    def test_only_named_pictures_in_this_state_folder(self):
        data = b"\x89PNG\r\n\x1a\nimage"
        (self.root / "sign.png").write_bytes(data)
        (self.root / "old.jpg").write_bytes(b"\xff\xd8\xffpicture")
        (self.home / "other.png").write_bytes(data)
        (self.root / "alias.png").symlink_to(self.home / "other.png")
        (self.root / "fake.png").write_bytes(b"<html>")
        card = self.ask(evidence=["sign.png", "old.jpg", "other.png"])
        self.assertEqual(len(card.images), 2)
        self.assertEqual(self.request(card.images[0]), data)
        self.assertEqual(self.request(card.images[1]), b"\xff\xd8\xffpicture")
        self.request("/sign.png", 404)
        self.request(card.images[0].replace("n=0", "n=2"), 404)
        for bad in (
            "alias.png",
            "../other.png",
            str(self.home / "other.png"),
            "fake.png",
            "https://example.org/bad.png",
        ):
            view = self.ask(evidence=[bad])
            self.assertTrue(view.images[0].startswith("/picture?"))
            self.request(view.images[0], 404)
        fresh = self.ask(evidence=["old.jpg"])
        self.assertEqual(self.request(fresh.images[0]), b"\xff\xd8\xffpicture")
        self.request(card.images[0], 404)

    def test_damaged_store_is_never_empty(self):
        self.assertNotIn(b"Since yesterday", self.request())
        self.assertNotIn(b"Example", self.request())
        card = self.ask()
        inbox.place().write_text("{")
        for path in ("/", "/state"):
            self.assertIn(b"damaged", self.request(path, 503))
        self.click(card, "no", status=409)
        self.assertEqual(inbox.place().read_text(), "{")


if __name__ == "__main__":
    unittest.main()
