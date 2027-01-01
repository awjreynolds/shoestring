"""A delivery of Dot lands on its own branch only when it is exactly what Dot tested."""

import hashlib
import json
import os
import re
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from git_for_tests import INIT
from project import Project, load


def sha(data):
    return hashlib.sha256(data).hexdigest()


class Receive(unittest.TestCase):
    def setUp(self):
        self.top = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.project = Project(self.top, work="trunk")
        self.r = load("receive-dot.py", self.project.settings)
        self.repo, self.inbox = self.top / "checkout", self.top / "dot-inbox"
        self.git(*INIT, "-q")
        (self.repo / "a").write_text("old\n")
        (self.repo / "z").write_text("z\n")
        self.git("add", ".")
        self.git("commit", "-qm", "x")
        self.base = self.git("rev-parse", "HEAD")
        self.git("update-ref", "refs/remotes/origin/trunk", self.base)

    def git(self, *words):
        who = ["-c", "user.name=t", "-c", "user.email=noreply@example.invalid"]
        done = subprocess.run(
            ["git", *who, *words], cwd=self.repo, check=True, capture_output=True, text=True
        )
        return done.stdout.strip()

    def make(self, new=None, files=("a",), digests=None, **change):
        """Write a delivery with these new files. `files` is what it says that it changed."""
        for name, text in (new or {"a": "new\n"}).items():
            (self.repo / name).unlink()
            path = self.repo / name
            path.symlink_to(text.name) if isinstance(text, Path) else path.write_text(text)
        self.git("add", "-A")
        tree = self.git("write-tree")
        asked = ["git", "diff", "--cached", "--binary", "HEAD"]
        done = subprocess.run(asked, cwd=self.repo, capture_output=True, text=True, check=True)
        digests = digests or {name: sha((self.repo / name).read_bytes()) for name in files}
        data = {"issue": 1, "base": self.base, "tree": tree, "patch": done.stdout}
        data |= {"patchSha256": sha(done.stdout.encode()), "evidence": "ran", "files": digests}
        self.git("reset", "-q", "--hard")
        out = self.top / "x.json"
        out.write_text(json.dumps(data | change))
        return out

    def go(self, path):
        trees = self.top / "trees"
        return self.r.receive(path, {"1": ["a"]}, trees, repo=self.repo, inbox=self.inbox)

    def refused(self, text, path):
        with self.assertRaisesRegex(self.r.Refused, text):
            self.go(path)
        self.assertEqual(self.git("branch", "--list", "dot/*"), "")
        self.assertEqual(list((self.top / "trees").glob("dot-1*")), [])
        self.assertFalse(self.inbox.exists())

    def test_exact(self):
        self.assertEqual((self.go(self.make())[1] / "a").read_text(), "new\n")

    def test_same_twice(self):
        path = self.make()
        self.go(path)
        self.assertEqual([f.read_text() for f in self.inbox.iterdir()], [path.read_text()])
        with self.assertRaisesRegex(self.r.Refused, "already received as dot/1-"):
            self.go(self.make(evidence="ran again"))

    def test_half_a_receipt_never_counts_as_received(self):
        path = self.make()
        full = mock.patch.object(os, "fsync", side_effect=OSError("no space left"))
        with full, self.assertRaisesRegex(OSError, "no space left"):
            self.go(path)
        self.assertEqual(self.git("branch", "--list", "dot/*"), "")
        self.assertEqual(list(self.inbox.iterdir()), [])
        name = f"1-{json.loads(path.read_text())['patchSha256'][:12]}.json"
        (self.inbox / name).write_text(path.read_text()[:5])
        self.go(path)
        self.assertEqual((self.inbox / name).read_text(), path.read_text())

    def test_after_a_crash_the_next_run_says_exactly_what_to_remove(self):
        real, path = self.r.git, self.make()

        def before_the_folder(*words, **more):
            if words[:2] == ("worktree", "add"):
                self.git("branch", words[4], words[6])
                raise KeyboardInterrupt
            return real(*words, **more)

        def before_the_patch(*words, **more):
            if words[0] == "apply":
                raise KeyboardInterrupt
            return real(*words, **more)

        for place, name, crash in (
            (self.r, "git", before_the_folder),
            (self.r, "git", before_the_patch),
            (os, "replace", mock.Mock(side_effect=KeyboardInterrupt)),
        ):
            with mock.patch.object(place, name, crash), self.assertRaises(KeyboardInterrupt):
                self.go(path)
            with self.assertRaisesRegex(self.r.Refused, "ended before its receipt") as caught:
                self.go(path)
            for command in re.findall("^  (git .*)$", str(caught.exception), re.MULTILINE):
                subprocess.run(command, shell=True, check=True, capture_output=True, cwd="/")
            self.assertEqual(self.git("branch", "--list", "dot/*"), "")
        self.assertEqual((self.go(path)[1] / "a").read_text(), "new\n")
        self.assertEqual([file.suffix for file in self.inbox.iterdir()], [".json"])

    def test_corrected_version(self):
        self.go(self.make())
        self.go(self.make({"a": "newer\n"}))
        self.assertEqual(len(self.git("branch", "--list", "dot/1-*").splitlines()), 2)

    def test_refused_may_come_again(self):
        self.refused("Dot tested", self.make(tree="0" * 40))
        self.go(self.make())

    def test_patch_changed(self):
        self.refused("not the one that was hashed", self.make(patchSha256="0" * 64))

    def test_other_tree(self):
        self.refused("Dot tested", self.make(tree="0" * 40))

    def test_other_digest(self):
        self.refused("another digest", self.make(digests={"a": "0" * 64}))

    def test_outside(self):
        self.refused("outside the issue", self.make({"z": "q"}, ("z",)))

    def test_hidden_file(self):
        self.refused("patch and list differ", self.make({"a": "q", "z": "q"}))

    def test_link(self):
        self.refused("not an ordinary file", self.make({"a": Path("z")}))

    def test_unknown_issue(self):
        self.refused("not reserved", self.make(issue=2))

    def test_no_evidence(self):
        self.refused("no evidence", self.make(evidence=" "))

    def test_base_not_on_the_work_branch(self):
        self.git("commit", "-q", "--allow-empty", "-m", "side")
        self.base = self.git("rev-parse", "HEAD")
        self.refused("merge-base", self.make())

    def test_the_command_uses_the_folders_of_its_settings_only(self):
        (self.top / "state/dot-scopes.json").write_text('{"1": ["a"]}')
        code, out, error = self.project.call("receive-dot.py", self.make())
        self.assertEqual((code, error), (0, ""))
        branch = self.git("branch", "--list", "--format=%(refname:short)", "dot/*")
        place = self.top / "trees" / branch.replace("/", "-")
        self.assertTrue(out.startswith(f"RECEIVED {branch} in {place}, tree "), out)
        self.assertEqual(len(list(self.inbox.iterdir())), 1)
        code, out, error = self.project.call("receive-dot.py", self.make())
        self.assertEqual((code, out), (1, ""))
        self.assertIn("REFUSED x.json: already received", error)

    def test_the_paths(self):
        top = self.top
        rows = [f"read {top}/{n}" for n in ("factory.toml", "state/dot-scopes.json", "dot-inbox")]
        rows += [f"write {top}/{n}" for n in ("dot-inbox", "checkout", "trees")]
        before = self.project.files()
        said = self.project.call("receive-dot.py", "--paths")
        self.assertEqual(said, (0, "\n".join(sorted(rows)) + "\n", ""))
        self.assertEqual(self.project.files(), before)

    def test_a_project_without_dot_is_told_which_key_is_missing(self):
        text = self.project.settings.read_text()
        self.project.settings.write_text(text.replace("dot_inbox", "another_key"))
        code, _, error = self.project.call("receive-dot.py", "x.json")
        self.assertEqual(code, 1)
        self.assertIn("missing key: paths.dot_inbox", error)


if __name__ == "__main__":
    unittest.main()
