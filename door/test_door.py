"""Tests of the door on small repositories. Each private form is put together here, never written."""

import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent / part) for part in ("pulse", "loop")]
from git_for_tests import CLONE, INIT, git_path
from test_pulse import SETTINGS

AT, HOME = "@", "/" + "Users/"
GOOD_MAIL = f"1+someone{AT}users.noreply.github.com"
BAD_MAIL = f"jane.doe{AT}example.org"
ENV = {key: value for key, value in os.environ.items() if not key.startswith(("GIT_", "FACTORY_"))}
ENV["PATH"] = git_path()
ENV |= {"GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_SYSTEM": os.devnull}
# The default branch is main in one git and master in another. A test that relies on it fails here.
ENV |= {"GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": "init.defaultBranch"}
ENV |= {"GIT_CONFIG_VALUE_0": "unnamed"}
for who in ("AUTHOR", "COMMITTER"):
    ENV |= {f"GIT_{who}_NAME": "Someone", f"GIT_{who}_EMAIL": GOOD_MAIL}
SECRETS = {
    "private key": "-----BEGIN RSA " + "PRIVATE KEY-----",
    "GitHub": "ghp" + "_" + "a1" * 18,
    "GitHub fine": "github" + "_pat_" + "a1" * 12,
    "model vendor": "sk" + "-ant-" + "a1" * 12,
    "payment": "sk" + "_live_" + "a1" * 12,
    "Slack": "xoxb" + "-" + "12" * 8,
    "Amazon": "AKIA" + "A1" * 8,
    "Google": "AIza" + "a1b2c" * 7,
    "web token": "eyJ" + "a1" * 8 + ".eyJ" + "b2" * 8,
    "address": "postgres:/" + "/user:pass" + AT + "host/db",
    "assignment": "api_key" + ' = "' + "a1" * 8 + '"',
}


class Repository(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.top = Path(folder.name).resolve()
        self.root, self.settings = self.top / "work", self.top / "factory.toml"
        self.git(*INIT, "-q", "-b", "main", str(self.root), folder=self.top)
        self.words("# a comment", "", "zebra", "caf\u00e9", r"\bowl\b")
        self.old("")
        self.commit("Start")

    def words(self, *lines):
        self.settings.write_text(SETTINGS.replace("ROOT", str(self.top)))
        (self.top / "words.txt").write_text("\n".join(lines), encoding="utf-8")

    def old(self, commit):
        self.put("door/door.toml", f'old_commits = "{commit}"\n')

    def git(self, *words, folder=None, code=0, **env):
        done = subprocess.run(
            ["git", "-C", str(folder or self.root), *words],
            capture_output=True, text=True, env=ENV | env, check=False,
        )  # fmt: skip
        self.assertEqual(done.returncode, code, done.stderr)
        return (done.stdout + done.stderr).strip()

    def put(self, name, text):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(text if isinstance(text, bytes) else text.encode())

    def commit(self, message, **env):
        self.git("add", "-A")
        self.git("commit", "-q", "--allow-empty", "-m", message, **env)
        return self.git("rev-parse", "HEAD")[:9]

    def door(self, *words, private=True):
        words = [*words, "--settings", str(self.settings)] if private else words
        return subprocess.run(
            [sys.executable, "-B", str(HERE / "door.py"), *words],
            cwd=self.root, capture_output=True, text=True, env=ENV, check=False,
        )  # fmt: skip

    def passes(self, *words, **how):
        done = self.door(*words, **how)
        self.assertEqual((done.returncode, done.stderr), (0, ""))
        return done.stdout

    def refused(self, *lines, private=True, words=()):
        """Expect exactly these lines and that no private form comes back in the answer."""
        done = self.door(*words, private=private)
        self.assertEqual(done.returncode, 1, done.stdout + done.stderr)
        self.assertEqual(done.stderr.splitlines(), ["REFUSED", *lines])
        self.assertNotRegex(done.stdout + done.stderr, "(?i)zebra|jane|kim")


class Forms(Repository):
    """What the general half finds in one line of a file."""

    def lines(self, texts, kind):
        """Put each text on its own line. Every line must be refused as this kind, or none."""
        self.put("notes.txt", "\n".join(texts))
        commit = self.commit("Add notes")
        if not kind:
            return self.passes(private=False)
        where = f"commit {commit}, file notes.txt, line"
        numbers = range(1, len(texts) + 1)
        return self.refused(*[f"{where} {number}: {kind}" for number in numbers], private=False)

    def test_home_folders(self):
        slash = "\\"
        texts = (
            f"see {HOME}kim/x",
            f"file://{HOME}kim",
            "/ho" + "me/kim/x",
            f"C:{slash}Users{slash}kim",
            f"C:{slash * 2}Users{slash * 2}kim",
            "projects/-Us" + "ers-kim-Work",
            "%2FUs" + "ers%2Fkim",
        )
        self.lines(texts, "home folder path")

    def test_mail_addresses(self):
        texts = (
            BAD_MAIL,
            f"<{BAD_MAIL.upper()}>",
            BAD_MAIL.replace(AT, "%40"),
            f"x{GOOD_MAIL}.example.org",
            f"kim.noreply{AT}example.org",
        )
        self.lines(texts, "e-mail address")

    def test_secrets(self):
        self.lines(SECRETS.values(), "secret")

    def test_what_is_allowed(self):
        texts = (
            f"By Someone <{GOOD_MAIL}>.",
            f"Write to {GOOD_MAIL}.",
            f"noreply{AT}github.com, no-reply{AT}example.org",
            "https://example.org/home/page and /Users/ alone",
            f"actions/checkout{AT}v7.0.1 @media(max-width:820px)",
            'token = "${{ github.token }}" and risk-assessment-of-every-long-word',
            "https://example.org:8080/a" + AT + "b",
        )
        self.lines(texts, None)

    def test_a_text_in_two_byte_letters_is_read(self):
        self.put("wide.txt", BAD_MAIL.encode("utf-16"))
        commit = self.commit("Add")
        self.refused(f"commit {commit}, file wide.txt, line 1: e-mail address", private=False)


class Places(Repository):
    """Each place where a commit or a tag can carry a private word."""

    def test_a_clean_repository_passes_and_states_the_limits(self):
        said = self.passes()
        self.assertIn("Checked: 1 commits.", said)
        self.assertIn("Private list: 3.", said)
        self.assertIn("does not see a private fact in plain sentences, in a picture", said)
        self.assertIn("not used", self.passes(private=False))

    def test_a_private_word_in_a_file(self):
        self.put("a.txt", "one\ntwo\nThe ZEBRA_file\n")
        commit = self.commit("Add")
        self.passes(private=False)
        self.refused(f"commit {commit}, file a.txt, line 3: line 3 of the private list")

    def test_a_private_word_with_an_accent_in_two_signs(self):
        self.put("a.txt", "cafe\u0301")
        commit = self.commit("Add")
        self.refused(f"commit {commit}, file a.txt, line 1: line 4 of the private list")

    def test_the_list_holds_expressions(self):
        self.put("a.txt", "owlish")
        self.commit("Add")
        self.passes()

    def test_a_word_that_the_next_commit_removes(self):
        self.put("a.txt", "zebra")
        commit = self.commit("Add")
        self.put("a.txt", "clean")
        self.commit("Remove")
        self.refused(f"commit {commit}, file a.txt, line 1: line 3 of the private list")

    def test_a_file_name_and_a_folder_name(self):
        self.put("zebra/a.txt", "clean")
        commit = self.commit("Add")
        self.refused(f"commit {commit}, file name ***/a.txt: line 3 of the private list")

    def test_a_known_content_under_a_private_name(self):
        self.put("a.txt", "clean")
        self.commit("Add")
        self.put("zebra.txt", "clean")
        commit = self.commit("Copy")
        self.refused(f"commit {commit}, file name ***.txt: line 3 of the private list")

    def test_a_link_to_a_home_folder(self):
        (self.root / "link").symlink_to(f"{HOME}kim")
        commit = self.commit("Add")
        self.refused(f"commit {commit}, file link, line 1: home folder path")

    def test_a_message(self):
        commit = self.commit(f"Title\n\nText\nBy {BAD_MAIL}")
        self.refused(f"commit {commit}, message line 4: e-mail address")

    def test_author_and_committer(self):
        for who in ("author", "committer"):
            for field, value, kind in (
                ("EMAIL", BAD_MAIL, "e-mail address"),
                ("NAME", "Zebra", "line 3 of the private list"),
            ):
                with self.subTest(who=who, field=field):
                    commit = self.commit("Add", **{f"GIT_{who.upper()}_{field}": value})
                    self.refused(f"commit {commit}, field {who}: {kind}")
                    self.git("reset", "-q", "--hard", "HEAD~1")

    def test_a_merge_that_adds_a_word_of_its_own(self):
        self.git("checkout", "-q", "-b", "side")
        self.commit("Side")
        self.git("checkout", "-q", "main")
        self.commit("Main")
        self.git("merge", "-q", "--no-commit", "--no-ff", "side")
        self.put("a.txt", "zebra")
        commit = self.commit("Merge")
        self.refused(f"commit {commit}, file a.txt, line 1: line 3 of the private list")

    def test_a_tag_its_text_its_author_and_its_name(self):
        self.git("tag", "-a", "v1", "-m", "Title", "-m", "zebra", GIT_COMMITTER_EMAIL=BAD_MAIL)
        self.git("tag", "zebra-1")
        self.refused(
            "tag refs/tags/v1, field tagger: e-mail address",
            "tag refs/tags/v1, message line 3: line 3 of the private list",
            "name refs/tags/***-1: line 3 of the private list",
        )

    def test_a_tag_of_a_tag(self):
        self.git("tag", "-a", "inner", "-m", "zebra")
        self.git("tag", "-a", "outer", "-m", "clean", "inner")
        self.git("tag", "-d", "inner")
        self.refused("tag refs/tags/outer, message line 1: line 3 of the private list")

    def test_a_commit_that_only_a_tag_holds(self):
        self.git("checkout", "-q", "-b", "side")
        commit = self.commit("zebra")
        self.git("tag", "v1")
        self.git("checkout", "-q", "main")
        self.refused(f"commit {commit}, message line 1: line 3 of the private list")

    def test_a_tag_of_a_file_is_refused(self):
        self.git("tag", "v1", "HEAD:door/door.toml")
        self.assertIn("REFUSED: refs/tags/v1 is a blob, not a commit", self.door().stderr)

    def test_a_replaced_commit_does_not_hide_the_real_one(self):
        self.commit("zebra")
        bad = self.git("rev-parse", "HEAD")
        self.git("replace", bad, "HEAD~1")
        self.refused(f"commit {bad[:9]}, message line 1: line 3 of the private list")


class OldCommits(Repository):
    def test_old_commits_are_not_checked_and_the_answer_says_so(self):
        self.commit("zebra", GIT_AUTHOR_EMAIL=BAD_MAIL)
        old = self.git("rev-parse", "HEAD")
        self.old(old)
        self.commit("Set the door")
        said = self.passes()
        self.assertIn("1 commits", said)
        self.assertIn(f"Not checked: commit {old[:9]} and all before it", said)

    def test_a_file_that_an_old_commit_left_is_checked(self):
        self.put("a.txt", "zebra")
        self.commit("Add")
        self.old(self.git("rev-parse", "HEAD"))
        commit = self.commit("Set the door")
        self.refused(f"commit {commit}, file a.txt, line 1: line 3 of the private list")

    def test_an_old_commit_that_is_not_here_is_refused(self):
        self.old("1" * 40)
        self.assertRegex(self.door().stderr, "REFUSED: git rev-list: .*bad object")


class PrivateList(Repository):
    def wrong(self, text):
        done = self.door()
        self.assertEqual(done.returncode, 1)
        self.assertRegex(done.stderr, f"^REFUSED: .*{text}")

    def test_a_list_that_cannot_be_used_is_refused(self):
        self.words("# only a comment")
        self.wrong("is empty")
        self.words("zebra", "(")
        self.wrong("words.txt: ")
        (self.top / "words.txt").unlink()
        self.wrong("No such file")

    def test_a_list_in_the_repository_is_refused(self):
        inside = SETTINGS.replace("ROOT/words", "ROOT/work/words").replace("ROOT", str(self.top))
        self.settings.write_text(inside)
        self.wrong("lies in the repository")

    def test_settings_without_the_list_are_refused_by_name(self):
        self.settings.write_text(SETTINGS.replace("words =", "wrods ="))
        self.wrong("missing key: door.words; unknown key: door.wrods")


class Push(Repository):
    """Real pushes to a repository beside it, through the hook of this folder."""

    def setUp(self):
        super().setUp()
        self.git(*INIT, "-q", "--bare", "-b", "main", str(self.top / "there"), folder=self.top)
        self.git("remote", "add", "origin", str(self.top / "there"))
        self.git("config", "core.hooksPath", str(HERE / "hooks"))
        self.git("config", "factory.settings", str(self.settings))

    def there(self):
        names = self.git("for-each-ref", "--format=%(refname)", folder=self.top / "there")
        return names.split()

    def test_a_clean_branch_a_tag_and_a_deletion_pass(self):
        self.git("tag", "-a", "v1", "-m", "clean")
        self.assertIn("Checked: 1 commits.", self.git("push", "origin", "main", "v1"))
        self.git("tag", "-a", "v2", "-m", "zebra")
        self.assertIn("tag refs/tags/v2", self.git("push", "origin", "v2", code=1))
        self.git("push", "origin", ":v1")
        self.assertEqual(self.there(), ["refs/heads/main"])

    def test_a_private_word_stays_here(self):
        self.put("a.txt", "zebra")
        self.commit("Add")
        self.put("a.txt", "clean")
        self.commit("Remove")
        self.assertIn("file a.txt, line 1", self.git("push", "origin", "main", code=1))
        self.assertEqual(self.there(), [])

    def out(self):
        """Bring a commit with a private address, message and file to the other side, as a merge
        with the button of GitHub does."""
        self.put("a.txt", "zebra")
        self.commit("Add zebra", GIT_COMMITTER_EMAIL=BAD_MAIL)
        self.git("push", "--no-verify", "origin", "main")
        self.git("switch", "-q", "-c", "work")

    def test_a_bad_commit_that_the_other_side_has_blocks_no_clean_one(self):
        self.out()
        self.put("b.txt", "clean")
        self.commit("Clean")
        self.assertIn("Checked: 1 commits.", self.git("push", "origin", "work"))
        self.assertEqual(self.there(), ["refs/heads/main", "refs/heads/work"])

    def test_a_bad_new_commit_on_top_of_it_is_refused(self):
        self.out()
        self.put("b.txt", "zebra again")
        new = self.commit("Add", GIT_COMMITTER_EMAIL=BAD_MAIL)
        said = self.git("push", "origin", "work", code=1)
        self.assertIn(f"commit {new}, field committer: e-mail address", said)
        self.assertIn(f"commit {new}, file b.txt, line 1", said)
        self.assertNotIn("a.txt", said)
        self.assertEqual(self.there(), ["refs/heads/main"])

    def test_a_stale_name_of_the_remote_hides_nothing(self):
        self.out()
        self.put("b.txt", "clean")
        self.commit("Clean")
        self.git(*INIT, "-q", "--bare", "-b", "main", str(self.top / "empty"), folder=self.top)
        self.git("remote", "set-url", "origin", str(self.top / "empty"))
        self.assertTrue(self.git("rev-parse", "origin/main"))
        self.assertIn("file a.txt, line 1", self.git("push", "origin", "work", code=1))

    def test_a_destination_that_has_more_than_this_clone(self):
        self.out()
        other = self.top / "clone"
        self.git(*CLONE, "-q", "-b", "main", str(self.top / "there"), str(other), folder=self.top)
        self.git("commit", "-q", "--allow-empty", "-m", "New", folder=other)
        self.git("push", "-q", "origin", "main", folder=other)
        self.commit("Clean")
        self.assertIn("(git fetch)", self.git("push", "origin", "work", code=1))
        self.git("fetch", "-q")
        self.assertIn("Checked: 1 commits.", self.git("push", "origin", "work"))

    def test_when_the_destination_is_silent_everything_is_checked(self):
        self.out()
        self.commit("Clean")
        head = self.git("rev-parse", "HEAD")
        words = ["--push", str(self.top / "nowhere"), "--settings", str(self.settings)]
        done = subprocess.run(
            [sys.executable, "-B", str(HERE / "door.py"), *words],
            cwd=self.root, capture_output=True, text=True, env=ENV, check=False,
            input=f"refs/heads/work {head} refs/heads/work {'0' * 40}\n",
        )  # fmt: skip
        self.assertEqual(done.returncode, 1, done.stderr)
        self.assertIn("file a.txt, line 1", done.stderr)
        self.assertIn("Checked: 3 commits.", done.stdout)
        self.assertIn("The destination did not say what it has", done.stdout)

    def test_what_one_remote_has_is_new_for_another(self):
        self.out()
        self.git(*INIT, "-q", "--bare", "-b", "main", str(self.top / "other"), folder=self.top)
        self.git("remote", "add", "other", str(self.top / "other"))
        for name in ("other", str(self.top / "other")):
            self.assertIn("file a.txt, line 1", self.git("push", name, "work", code=1))

    def test_the_name_on_the_other_side_is_checked(self):
        said = self.git("push", "origin", "main:refs/heads/zebra", code=1)
        self.assertIn("name refs/heads/***: line 3 of the private list", said)

    def test_only_what_is_pushed_is_checked(self):
        self.git("tag", "zebra")
        self.git("push", "origin", "main")

    def test_without_settings_nothing_is_pushed(self):
        self.git("config", "--unset", "factory.settings")
        said = self.git("push", "origin", "main", code=1)
        self.assertIn("git config factory.settings FILE", said)
        self.assertEqual(self.there(), [])


class Workflow(unittest.TestCase):
    TEXT = (HERE.parent / ".github/workflows/door.yml").read_text()

    def test_it_only_reads_and_names_each_action_by_its_commit(self):
        uses = re.findall(r"uses: (\S+)", self.TEXT)
        self.assertTrue(uses)
        for action in uses:
            self.assertRegex(action, r"@[0-9a-f]{40}$")
        self.assertEqual(
            re.findall(r"permissions:\n((?:  .*\n)+)", self.TEXT), ["  contents: read\n"]
        )
        self.assertNotIn("secrets.", self.TEXT)


if __name__ == "__main__":
    unittest.main()
