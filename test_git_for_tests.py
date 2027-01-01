"""A temporary repository must never start work which outlives its test."""

import ast
import re
import subprocess
import unittest
from pathlib import Path

from loop.git_for_tests import INIT
from stand_in import World

ROOT = Path(__file__).resolve().parent


def creates_repository(node):
    """Find literal Git commands in helpers, subprocess arguments and shell stand-ins."""
    if isinstance(node, ast.Call):
        name = getattr(node.func, "id", None) or getattr(node.func, "attr", None)
        words = node.args
        if name in ("run", "Popen", "call", "check_call", "check_output", "system") and words:
            command = words[0]
            if isinstance(command, ast.Constant) and isinstance(command.value, str):
                return re.match(r"\s*git\s+(?:init|clone)\b", command.value)
        if name != "git":
            return False
    elif isinstance(node, (ast.List, ast.Tuple)):
        words = node.elts
        if not any(isinstance(w, ast.Constant) and w.value == "git" for w in words):
            return False
    elif isinstance(node, ast.Constant) and isinstance(node.value, str):
        return "\n" in node.value and re.search(r"(?m)^\s*git\s+(?:init|clone)\b", node.value)
    else:
        return False
    return any(isinstance(w, ast.Constant) and w.value in ("init", "clone") for w in words)


class TestWorlds(unittest.TestCase):
    def test_all_test_repositories_use_the_shared_template(self):
        files = subprocess.check_output(["git", "ls-files", "-z", "*.py"], cwd=ROOT, text=True)
        missed = []
        for name in files.split("\0")[:-1]:
            # The Door programs themselves clone the code they are checking.
            if name in ("door/joined.py", "door/faults.py", "door/land.py"):
                continue
            tree = ast.parse((ROOT / name).read_text(), filename=name)
            for node in ast.walk(tree):
                if creates_repository(node):
                    missed.append(f"{name}:{node.lineno}")
        self.assertFalse(missed, "Use *INIT or *CLONE from git_for_tests")


class LocalSettings(World):
    def test_settings_are_local_in_every_kind_of_repository(self):
        bare = self.top / "bare"
        self.git(*INIT, "--bare", "-q", bare)
        for repo in (self.source, self.factory, bare):
            for key in ("gc.auto", "maintenance.auto"):
                with self.subTest(repo=repo.name, key=key):
                    value = self.git("config", "--local", "--bool", "--get", key, where=repo)
                    self.assertEqual(value, "false")
