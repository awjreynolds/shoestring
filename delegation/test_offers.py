"""What Claude Code and Codex say about their models, in the forms that they were seen to use."""

import json
import subprocess
import unittest
from unittest import mock

import offers
from offers import Offer, Silent


def claude_says(*rows):
    lines = [
        {"type": "system", "subtype": "hook_started"},
        {"type": "control_response", "response": {"response": {"models": rows}}},
    ]
    return lambda command, text="": "\n".join(map(json.dumps, lines))


def codex_row(slug, visibility="list", upgrade=None):
    levels = [{"effort": "low", "description": "x"}, {"effort": "high", "description": "x"}]
    row = {"slug": slug, "visibility": visibility, "supported_reasoning_levels": levels}
    return row | {"upgrade": upgrade}


def codex_says(*rows):
    return lambda command, text="": json.dumps({"models": rows})


class Offers(unittest.TestCase):
    def test_claude_gives_full_ids_and_efforts(self):
        ask = claude_says(
            {"value": "default", "resolvedModel": "claude-a-1", "supportedEffortLevels": ["low"]},
            {"value": "a[1m]", "resolvedModel": "claude-a-1[1m]", "supportedEffortLevels": ["low"]},
            {"value": "b", "resolvedModel": "claude-b-2"},
        )
        self.assertEqual(
            offers.offers("anthropic", ask),
            {"claude-a-1": Offer(("low",)), "claude-b-2": Offer(())},
        )

    def test_claude_is_asked_without_a_message(self):
        asked = []
        with self.assertRaises(Silent):
            offers.claude(lambda command, text="": asked.append((command, text)) or "")
        ((command, text),) = asked
        self.assertEqual(json.loads(text)["request"], {"subtype": "initialize"})
        self.assertIn("--no-session-persistence", command)

    def test_codex_gives_what_it_shows_and_what_replaces_it(self):
        ask = codex_says(
            codex_row("gpt-a"),
            codex_row("gpt-b", upgrade={"model": "gpt-a", "reasoning_effort_mapping": None}),
            codex_row("gpt-hidden", "hide"),
        )
        wanted = {"gpt-a": Offer(("low", "high")), "gpt-b": Offer(("low", "high"), "gpt-a")}
        self.assertEqual(offers.offers("openai", ask), wanted)

    def test_another_form_is_said_and_never_guessed(self):
        for vendor, ask in (
            ("anthropic", claude_says({"value": "opus"})),
            ("anthropic", claude_says()),
            ("anthropic", lambda *_: "no json"),
            ("anthropic", lambda *_: "[]"),
            ("openai", codex_says({"slug": "gpt-a"})),
            ("openai", codex_says(codex_row("gpt-a", "hide"))),
            ("openai", lambda *_: ""),
            ("openai", lambda *_: "[]"),
        ):
            with self.assertRaisesRegex(Silent, "another form|without a list|is empty"):
                offers.offers(vendor, ask)

    def test_a_program_that_is_missing_or_fails(self):
        for answer, words in (
            (FileNotFoundError("codex"), "codex gives no answer: FileNotFoundError"),
            (subprocess.TimeoutExpired("codex", 1), "codex gives no answer: TimeoutExpired"),
            ([subprocess.CompletedProcess([], 1, "", "")], "codex ended with code 1"),
        ):
            with (
                mock.patch.object(subprocess, "run", side_effect=answer),
                self.assertRaisesRegex(Silent, words),
            ):
                offers.offers("openai")


if __name__ == "__main__":
    unittest.main()
