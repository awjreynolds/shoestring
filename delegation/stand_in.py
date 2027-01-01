"""A fixed policy, subscriptions and homes for the tests, so that no fresh policy changes a test."""

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import policy

COPY = """
read = "2026-12-30"
[first]
pace = 0.75
why = "x"
{work}
[[models]]
id = "claude-opus-5-6"
name = "Opus 5.6"
vendor = "anthropic"
not_at = {{medium = "no gain"}}
[[models]]
id = "claude-sonnet-5-6"
name = "Sonnet 5.6"
vendor = "anthropic"
[[models]]
id = "claude-fable-5-2"
name = "Fable 5.2"
vendor = "anthropic"
[[models]]
id = "claude-next-7"
name = "Next 7"
vendor = "anthropic"
[[models]]
id = "gpt-6.3-astra"
name = "Astra 6.3"
vendor = "openai"
[[models]]
id = "gpt-6.2-sol"
name = "Sol 6.2"
vendor = "openai"
against = "open"
[[pages]]
name = "A page"
url = "https://example.org/a"
use = "each week"
"""
OPUS, SONNET, ASTRA = "claude-opus-5-6", "claude-sonnet-5-6", "gpt-6.3-astra"
# The policy knows it and gives it no work, until a test says else.
NEXT = "claude-next-7"
TABLE = {
    "lead": [(OPUS, "high"), (ASTRA, "high")],
    "coding": [(OPUS, "low"), (ASTRA, "medium")],
    "small": [(SONNET, "medium"), (ASTRA, "medium")],
    "hard": [(OPUS, "high"), (ASTRA, "high")],
    "hard proof": [(ASTRA, "high"), (OPUS, "high")],
    "security": [(OPUS, "high")],
    "review": [(ASTRA, "medium"), (OPUS, "high")],
    "risky review": [(ASTRA, "high"), (OPUS, "high")],
    "research": [("claude-fable-5-2", "high"), (ASTRA, "high")],
}
CLAUDE = ("anthropic", "", "claudeAgent", "claudeWorker")
CODEX = ("openai", "", "codex", "codexWorker")
CLAUDE_2 = ("anthropic", "a second plan", "claude2", "claude2Worker")
CODEX_2 = ("openai", "", "codex2", "codex2Worker")
HOUR = 3600


def vendor(model):
    return "openai" if model.startswith("gpt") else "anthropic"


def policy_text(table=None):
    """Return a policy file with this table of model and effort for each kind of work."""
    rows = []
    for name, pairs in (TABLE | (table or {})).items():
        cells = [
            f'{{vendor = "{vendor(model)}", model = "{model}", effort = "{effort}", why = "x"}}'
            for model, effort in pairs
        ]
        rows.append(f"""[[work]]
name = "{name}"
what = "The {name}"
candidates = [{", ".join(cells)}]""")
    return COPY.format(work="\n".join(rows))


def local_text(subscriptions, changes=()):
    """Return a local file. A change is its work, model and effort, and perhaps its vendor."""
    lines = []
    for one in subscriptions:
        keys = zip(("vendor", "plan", "lead", "worker"), one, strict=True)
        lines += ["[[subscriptions]]", *(f"{key} = {json.dumps(value)}" for key, value in keys)]
    for one in changes:
        names = ("work", "model", "effort", "vendor")
        lines += ["[[changes]]", 'reason = "tried it"', 'date = "2026-12-31"']
        lines += [f"{key} = {json.dumps(value)}" for key, value in zip(names, one, strict=False)]
    return "\n".join(lines) + "\n"


class World(unittest.TestCase):
    """A home folder with a local file, and a policy file.

    T3, Claude Code and Codex give no answer here, whatever this machine has, until a test says else.
    """

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.home = Path(folder.name).resolve()
        self.local, self.shipped = self.home / policy.PLACE, self.home / "policy.toml"
        self.local.parent.mkdir(parents=True)
        self.bin = self.home / "bin"
        self.bin.mkdir()
        for name in ("t3", "claude", "codex"):
            self.stand_in(name, "exit 1")
        path = f"{self.bin}{os.pathsep}{os.environ['PATH']}"
        self.enterContext(mock.patch.dict(os.environ, {"PATH": path}))
        self.release()
        self.write(CLAUDE, CODEX)

    def stand_in(self, name, body):
        """Let a program that the tests start find these lines of the shell under this name."""
        program = self.bin / name
        program.write_text(f"#!/bin/sh\n{body}\n")
        program.chmod(0o755)

    def release(self, **table):
        """Bring another policy. A name with _ stands for one with a space."""
        table = {name.replace("_", " "): row for name, row in table.items()}
        self.shipped.write_text(policy_text(table))

    def write(self, *subscriptions, changes=()):
        self.local.write_text(local_text(subscriptions, changes))

    def machine(self):
        return policy.machine(self.shipped, self.local)

    def refused(self, *words):
        """Read the machine, which must be refused with these words."""
        with self.assertRaises(policy.Refused) as caught:
            self.machine()
        for word in words:
            self.assertIn(word, str(caught.exception))


def machine(*subscriptions, changes=(), **table):
    """Return the joined table without a folder that stays."""
    with tempfile.TemporaryDirectory() as folder:
        shipped, local = Path(folder, "policy.toml"), Path(folder, "delegation.toml")
        shipped.write_text(policy_text({k.replace("_", " "): v for k, v in table.items()}))
        local.write_text(local_text(subscriptions or (CLAUDE, CODEX), changes))
        return policy.machine(shipped, local)
