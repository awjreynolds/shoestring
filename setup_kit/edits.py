"""Changes of one place in a JSON or TOML text. Every other byte stays as it is."""

import json
import re
import tomllib
from json.decoder import scanstring
from typing import NamedTuple

DECODER = json.JSONDecoder()
SPACE = re.compile(r"[ \t\n\r]*")
# In a path to a place this stands for one item of a list.
ITEM = None
ABSENT = object()


class Member(NamedTuple):
    """One member of an object or list: its key, and where key, value and end lie in the text."""

    key: str | int
    begin: int
    value: int
    end: int


def skip(text, at):
    return SPACE.match(text, at).end()


def members(text, start):
    """Return the members of the object or list that begins at a place of a valid text."""
    closing = "}" if text[start] == "{" else "]"
    at, found = skip(text, start + 1), []
    while text[at] != closing:
        begin, key = at, len(found)
        if closing == "}":
            key, at = scanstring(text, at + 1)
            at = skip(text, skip(text, at) + 1)
        end = DECODER.raw_decode(text, at)[1]
        found.append(Member(key, begin, at, end))
        at = skip(text, end)
        if text[at] == ",":
            at = skip(text, at + 1)
    return found


def member(text, start, key):
    """Return the last member with a key, as each reader of JSON takes it, or None."""
    if text[start] != "{":
        return None
    return next((one for one in reversed(members(text, start)) if one.key == key), None)


def value_at(text, path):
    """Return the value at a path of keys, or ABSENT."""
    found = json.loads(text)
    for key in path:
        if not isinstance(found, dict) or key not in found:
            return ABSENT
        found = found[key]
    return found


def written(value, before):
    """Return a value as text, with the indent of the text before it."""
    line = before[before.rfind("\n") + 1 :]
    indent = re.match(r"[ \t]*", line)[0]
    unit = "\t" if "\t" in indent else "  "
    newline = "\r\n" if "\r\n" in before else "\n"
    text = json.dumps(value, indent=unit, ensure_ascii=False)
    return text.replace("\n", newline + indent)


def insert(text, start, key, value):
    """Add a member behind the last one of an object or list."""
    known = members(text, start)
    at = known[-1].end if known else start + 1
    gap = text[start + 1 : known[0].begin] if known else ""
    name = "" if key is ITEM else f"{json.dumps(key, ensure_ascii=False)}: "
    comma = "," if known else ""
    if known and "\n" not in gap:
        gap = " "
    body = written(value, text[:at] + (gap if "\n" in gap else ""))
    return text[:at] + comma + gap + name + body + text[at:]


def cut(text, start, one):
    """Take one member out. What `insert` added goes without a trace."""
    known = members(text, start)
    place = known.index(one)
    if place:
        return text[: known[place - 1].end] + text[one.end :]
    if len(known) > 1:
        return text[: one.begin] + text[known[1].begin :]
    return text[: start + 1] + text[one.end :]


def put(text, path, value):
    """Add a value at a path that has none, and what is missing above it.

    Returns:
        The new text, and how many tables or lists of the path were there before.

    Raises:
        ValueError: The path leads through something that is no table or list.
    """
    start = skip(text, 0)
    for depth, key in enumerate(path):
        wanted = "[" if key is ITEM else "{"
        if text[start] != wanted:
            name = ".".join(map(str, path[:depth])) or "it"
            raise ValueError(f"{name} is no {'list' if key is ITEM else 'table'}")
        inner = path[depth + 1 :]
        next_one = member(text, start, key) if inner else None
        if next_one is None:
            for above in reversed(inner):
                value = [value] if above is ITEM else {above: value}
            return insert(text, start, key, value), depth + 1
        start = next_one.value
    raise ValueError("the path is empty")


def take(text, path, value, before):
    """Take a value out at a path, and each empty table or list above it that was not there before.

    Returns:
        The new text, or None when the value is not there as it was written.
    """
    starts = [skip(text, 0)]
    for key in path[:-1]:
        found = member(text, starts[-1], key)
        if found is None:
            return None
        starts.append(found.value)
    if path[-1] is ITEM:
        listed = members(text, starts[-1]) if text[starts[-1]] == "[" else []
        same = [one for one in listed if DECODER.raw_decode(text, one.value)[0] == value]
        found = same[-1] if same else None
    else:
        found = member(text, starts[-1], path[-1])
        if found and DECODER.raw_decode(text, found.value)[0] != value:
            return None
    if found is None:
        return None
    text = cut(text, starts[-1], found)
    for depth in range(len(path) - 1, before - 1, -1):
        if members(text, starts[depth]):
            break
        text = cut(text, starts[depth - 1], member(text, starts[depth - 1], path[depth - 1]))
    return text


def put_block(text, block):
    """Add tables at the end of a TOML text. Returns the new text and exactly what was added."""
    gap = "" if not text else "\n" if text.endswith("\n") else "\n\n"
    tomllib.loads(text + gap + block)
    return text + gap + block, gap + block


def without(text, name):
    """Leave out the lines of the tables with a name, and keep each comment between them."""
    kept, inside = [], False
    for line in text.splitlines(keepends=True):
        if line.lstrip().startswith("["):
            inside = line.strip() in (f"[{name}]", f"[[{name}]]")
        if not inside or line.lstrip().startswith("#"):
            kept.append(line)
    return "".join(kept)


def take_block(text, block, name, value):
    """Take out the tables that `put_block` added, also when a program wrote them in another form.

    Returns:
        The new text, or None when the tables do not hold the value that was written.
    """
    rest = tomllib.loads(text)
    if rest.pop(name, None) != value:
        return None
    for left in (text.replace(block, "", 1), without(text, name)):
        try:
            if tomllib.loads(left) == rest:
                return left
        except tomllib.TOMLDecodeError:
            continue
    return None
