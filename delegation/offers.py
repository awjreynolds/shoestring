"""Ask Claude Code and Codex which models they offer. No question here reaches a model.

Claude Code answers the `initialize` request of its Agent SDK with its list, which holds only the
newest model of each family. `codex debug models` prints the catalog that Codex sees; its manual
calls it experimental. T3 Code tells its list to an agent (`orchestrator_capabilities`), but it has
no command for it, so this program cannot ask T3.
"""

import json
import re
import subprocess
from typing import NamedTuple

SECONDS = 30
HELLO = {"type": "control_request", "request_id": "1", "request": {"subtype": "initialize"}}
CLAUDE = (
    *("claude", "-p", "--input-format", "stream-json", "--output-format", "stream-json"),
    *("--verbose", "--safe-mode", "--no-session-persistence"),
)
CODEX = ("codex", "debug", "models")


class Silent(Exception):
    """A program gave no list of models. The text says why."""


class Offer(NamedTuple):
    """A model that a program offers, with its efforts and the model that replaces it, if any."""

    efforts: tuple[str, ...] = ()
    replaced_by: str = ""


def said(command, text=""):
    """Return what a program prints, or raise Silent."""
    try:
        done = subprocess.run(
            command, input=text, capture_output=True, text=True, timeout=SECONDS, check=False
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        raise Silent(f"{command[0]} gives no answer: {type(error).__name__}") from error
    if done.returncode:
        raise Silent(f"{command[0]} ended with code {done.returncode}")
    return done.stdout


def claude(ask=said):
    """Return each model that Claude Code lists, by its full id."""
    for line in ask(CLAUDE, json.dumps(HELLO) + "\n").splitlines():
        row = json.loads(line)
        if row.get("type") == "control_response":
            rows = row["response"]["response"]["models"]
            # Before version 2.1.197 the list held short names such as "opus" only.
            return {
                re.sub(r"\[.*\]$", "", one["resolvedModel"]): Offer(
                    tuple(one.get("supportedEffortLevels", ()))
                )
                for one in rows
            }
    raise Silent("claude answered without a list of models")


def codex(ask=said):
    """Return each model that Codex shows to a person."""
    found = {}
    for one in json.loads(ask(CODEX))["models"]:
        if one["visibility"] == "list":
            efforts = tuple(level["effort"] for level in one["supported_reasoning_levels"])
            found[one["slug"]] = Offer(efforts, (one.get("upgrade") or {}).get("model", ""))
    return found


def offers(vendor, ask=said):
    """Return the models that the program of this vendor offers here, or raise Silent."""
    try:
        found = {"anthropic": claude, "openai": codex}[vendor](ask)
    except (ValueError, KeyError, TypeError, AttributeError) as error:
        raise Silent(f"its list of models has another form: {error!r}") from error
    if not found:
        raise Silent("its list of models is empty")
    return found
