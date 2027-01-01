"""A push or a deletion reaches only the repository of the settings and only what is merged."""

import contextlib
import subprocess
import unittest
import unittest.mock

from git_for_tests import CLONE, INIT
from merge_world import Train, m

OTHER = "ssh://github.com/two/beta"


class Address(Train):
    """Another repository has the same branches. `origin` begins to lead there."""

    def setUp(self):
        super().setUp()
        self.other = self.top / "two/beta"
        subprocess.run(["git", *INIT, "-q", "--bare", self.other], check=True)
        self.here("config", "extensions.worktreeConfig", "true")

    def copy(self):
        self.git("push", "-q", str(self.other), "refs/heads/*:refs/heads/*")
        self.before = self.refs()

    def refs(self):
        return self.here("for-each-ref", where=self.other)

    def test_a_worktree_with_another_address_is_never_joined(self):
        for key in ("pushurl", "url"):
            with self.subTest(key=key):
                self.setUp()
                self.branch("1", {"site/reviewed.json": "one\n"})
                place = self.branch("2", {"site/reviewed.json": "two\n"})
                self.here("config", "--worktree", f"remote.origin.{key}", OTHER, where=place)
                self.approve("1")
                self.approve("2")
                self.copy()
                self.look(3)
                self.assertEqual((self.joined.exists(), self.merged), (False, ["1"]))
                self.assertEqual((m.load(), self.refs()), ({}, self.before))
                self.assertIn(f"trunk is newer, and origin of {place} is {OTHER}", self.told())

    def test_a_train_is_not_pushed_to_another_address(self):
        for number in "12":
            self.pull(number, {f"part-{number}": "0"})
            self.approve(number)
        self.copy()
        self.here("config", "remote.origin.pushurl", OTHER)
        with self.assertRaisesRegex(RuntimeError, f"origin of .* is {OTHER}, not owner/name"):
            self.look(2)
        self.assertEqual((self.refs(), self.trains(), self.asked), (self.before, [], []))

    def test_an_address_that_changes_directly_before_a_push_gets_nothing(self):
        def elsewhere():
            self.here("config", "remote.origin.pushurl", OTHER)

        for numbers, push in (("1", "push -q --force-with-lease"), ("12", "push -q")):
            with self.subTest(numbers=numbers):
                self.setUp()
                for number in numbers:
                    self.branch(number, {f"part-{number}": "0"})
                    self.approve(number)
                self.copy()
                self.at(push, elsewhere)
                with contextlib.suppress(RuntimeError):
                    self.look(3)
                self.assertEqual(self.refs(), self.before)
                self.assertRegex(self.here("remote", "get-url", "--push", "origin"), "two/beta")

    def leads_elsewhere_after_the_merge(self, address):
        self.at("pr merge", lambda: self.here("config", "remote.origin.pushurl", address))

    def test_no_branch_is_deleted_at_another_address(self):
        for place in (OTHER, "{0}/owner/name.git", "{0}/two/beta"):
            with self.subTest(place=place):
                self.setUp()
                folder = self.branch("1", {"part-1": "0"})
                self.approve("1")
                self.copy()
                self.leads_elsewhere_after_the_merge(place.format(self.top))
                with self.assertRaisesRegex(RuntimeError, "not owner/name"):
                    self.look(3)
                self.assertEqual(self.refs(), self.before)
                self.assertTrue(folder.exists() and self.head("1"))
                self.assertTrue(self.here("rev-parse", "refs/heads/work-1"))
                self.here("config", "--unset", "remote.origin.pushurl")
                self.look(1)
                self.assertIn("PR 1 at", self.told())
                self.assertFalse(folder.exists())


class Fork(Train):
    """Somebody else's pull request has a branch with the name of one of ours."""

    def test_a_pull_request_from_a_fork_is_not_approved(self):
        self.pull("1", {"part-1": "0"})
        self.states["1"] = {"isCrossRepository": True}
        self.assertIn("REFUSED: #1 is not approved, it comes from a fork", self.approve("1"))
        self.assertEqual(m.load(), {})

    def test_a_pull_request_from_a_fork_is_never_joined(self):
        self.branch("1", {"site/reviewed.json": "one\n"})
        self.branch("2", {"site/reviewed.json": "two\n"})
        self.approve("1")
        self.approve("2")
        self.states["2"] = {"isCrossRepository": True}
        self.look(3)
        self.assertEqual((self.joined.exists(), self.merged, m.load()), (False, ["1"], {}))
        self.assertIn("it is not joined with trunk, it comes from a fork", self.told())

    def test_a_pull_request_from_a_fork_is_never_tidied_away(self):
        place = self.branch("1", {"part-1": "0"})
        self.approve("1")
        self.states["1"] = {"isCrossRepository": True}
        self.look(3)
        self.assertEqual(self.merged, ["1"])
        self.assertIn("MERGED. NOT CLEANED UP: it comes from a fork", self.told())
        self.assertTrue(place.exists() and self.head("1"))
        self.assertTrue(self.here("rev-parse", "refs/heads/work-1"))


class Inside(Train):
    """What lies in a folder that Git ignores."""

    def merge(self, change):
        place = self.branch("1", {"part-1": "0"})
        (m.CHECKOUT / ".git/info/exclude").write_text("build/\nout/\n")
        self.approve("1")
        change(place)
        self.look(2)
        self.assertEqual(self.merged, ["1"])
        return place

    def clone(self, place):
        subprocess.run(["git", *CLONE, "-q", self.origin, place], check=True)
        for key, value in {"user.name": "t", "user.email": "t@localhost"}.items():
            self.here("config", key, value, where=place)
        return place

    def add(self, source, place, *words):
        self.here("worktree", "add", "-q", *(words or ["--detach"]), str(place), where=source)
        return place

    def stays(self, place, inner, why):
        self.assertTrue(inner.exists())
        self.assertIn(f"NOT CLEANED UP: {place} stays, {why.format(inner)}", self.told())
        self.assertTrue(self.head("1") and self.here("rev-parse", "refs/heads/work-1"))

    def test_a_worktree_of_another_project_stays_at_every_depth(self):
        for name, dirty, why in (
            ("build/experiments/B", True, "uncommitted files in {}"),
            ("build/experiments/B", False, "{} belongs to a repository outside"),
            ("out/a/b/c/B", False, "{} belongs to a repository outside"),
        ):
            with self.subTest(name=name, dirty=dirty):
                self.setUp()
                other = self.clone(self.top / "other-project")

                def change(place, other=other, name=name, dirty=dirty):
                    self.add(other, place / name)
                    if dirty:
                        (place / name / "new").write_text("x")

                place = self.merge(change)
                self.stays(place, place / name, why)

    def test_a_repository_stays_at_every_depth(self):
        for name, words in (("build/a/own", ()), ("out/a/own.git", ("--bare",))):
            with self.subTest(name=name):
                self.setUp()
                command = ["git", *INIT, "-q", *words]
                place = self.merge(
                    lambda place, command=command, name=name: subprocess.run(
                        [*command, place / name], check=True
                    )
                )
                self.stays(place, place / name, "{} is a repository of its own")

    def helper(self, place, name="build/a/b/helper"):
        """A worktree of a repository in the build/ of the checkout, as the helpers make them."""
        source = m.CHECKOUT / "build/helper"
        return self.add(source if source.exists() else self.clone(source), place / name)

    def test_clean_helpers_go_at_every_depth(self):
        def change(place):
            self.helper(place)
            self.helper(place, "build/a/b/helper/build/inner")
            exclude = m.CHECKOUT / "build/helper/.git/info/exclude"
            exclude.write_text("build/\n")

        place = self.merge(change)
        self.assertFalse(place.exists())
        self.assertIn(f"MERGED. {m.tidy.CLEAN}", self.told())
        left = self.here("worktree", "list", where=m.CHECKOUT / "build/helper").splitlines()
        self.assertEqual(len(left), 1)

    def commit_in(self, inner):
        self.here("commit", "-q", "--allow-empty", "-m", "only here", where=inner)

    def test_a_helper_with_a_commit_that_is_nowhere_else_stays(self):
        place = self.merge(lambda place: self.commit_in(self.helper(place)))
        self.stays(place, place / "build/a/b/helper", "{} has a commit that is nowhere else")

    def test_an_own_worktree_goes_only_when_a_branch_keeps_its_commit(self):
        for words, goes in ((("-b", "kept"), True), (("--detach",), False)):
            with self.subTest(words=words):
                self.setUp()
                place = self.merge(
                    lambda place, words=words: self.commit_in(
                        self.add(m.CHECKOUT, place / "build/x/own", *words)
                    )
                )
                self.assertEqual(place.exists(), not goes)
                if goes:
                    self.assertTrue(self.here("rev-parse", "refs/heads/kept"))

    def test_a_folder_that_cannot_be_read_keeps_everything(self):
        def change(place):
            (place / "build/closed").mkdir(parents=True)
            (place / "build/closed").chmod(0)
            self.addCleanup((place / "build/closed").chmod, 0o700)

        place = self.merge(change)
        self.stays_whole(place)

    def stays_whole(self, place):
        self.assertTrue((place / "source").exists())
        self.assertIn("NOT CLEANED UP: cannot look for repositories in", self.told())


class LocalBranch(Train):
    """No lock covers both a deletion here and a worktree that another program adds."""

    def merged_line(self):
        self.look(3)
        self.assertTrue(self.here("rev-parse", "refs/heads/work-1"))
        self.assertEqual(self.git("branch", "--list", "work-1"), "")
        return self.told().strip().split(": MERGED. ")[1]

    def test_the_local_branch_is_kept_and_named(self):
        place = self.branch("1", {"part-1": "0"})
        self.approve("1")
        line = self.merged_line()
        self.assertEqual(line, f"{m.tidy.CLEAN}. Kept here: the branch work-1")
        self.assertFalse(place.exists())

    def test_a_worktree_that_is_added_at_the_last_moment_keeps_its_commit(self):
        moments = "for-each-ref --format=%(objectname) refs/heads/work-1", "worktree remove"
        for late, moment in enumerate(moments):
            with self.subTest(moment=moment):
                self.setUp()
                self.branch("1", {"part-1": "0"})
                self.approve("1")
                second = self.top / "second"
                add = "worktree", "add", "-q", "--force", str(second), "work-1"
                self.at(moment, lambda add=add: self.here(*add), late=bool(late))
                self.merged_line()
                self.assertEqual(self.here("rev-parse", "HEAD", where=second), self.heads["1"])
                self.assertEqual(self.here("status", "--porcelain", where=second), "")

    def test_a_branch_that_was_never_here_is_not_named(self):
        self.branch("1", {"part-1": "0"}, folder=False)
        self.approve("1")
        self.look(3)
        self.assertTrue(self.told().strip().endswith(f"MERGED. {m.tidy.CLEAN}"))


if __name__ == "__main__":
    unittest.main()
