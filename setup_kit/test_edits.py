"""A change of one place in a text, and the way back, leave every other byte alone."""

import json
import random
import tomllib
import unittest

from setup_kit import edits
from setup_kit.edits import ITEM

HOOK = {"matcher": "Bash", "hooks": [{"command": "[ ! -f 'a b' ] || \"x\""}]}
PATH = ["hooks", "PreToolUse", ITEM]


def made_up(chance, depth=0):
    """Return a random table, often with the keys of the path in it."""
    table = {}
    for _ in range(chance.randrange(4)):
        key = chance.choice(["hooks", "PreToolUse", "é ü", 'a"b', "x,}", ""])
        kind = chance.randrange(6 if depth < 3 else 4)
        flat = (None, 1.5, 'text "{[,', "\\u00e9 \\")
        table[key] = flat[kind] if kind < 4 else made_up(chance, depth + 1) if kind == 4 else [{}]
    return table


class Json(unittest.TestCase):
    def there_and_back(self, text, path=PATH, value=HOOK):
        new, before = edits.put(text, path, value)
        self.assertEqual(edits.take(new, path, value, before), text)
        return new

    def test_each_form_of_a_file_comes_back_byte_for_byte(self):
        for text in (
            "{}",
            "{ }\n",
            "\n{\n}\n\n",
            '{"a":1}',
            '{\r\n    "a": 1\r\n}\r\n',
            '{\n\t"hooks": {\n\t\t"Stop": []\n\t}\n}',
            '{"hooks": {"PreToolUse": [ ]}}',
            '{"hooks": {"PreToolUse": [{"matcher": "Read"}, 7]}, "z": 1}',
            '{\n  "hooks": {\n    "PreToolUse": [\n      1\n    ],\n    "Stop": 2\n  }\n}\n',
        ):
            with self.subTest(text=text):
                wanted = json.loads(text)
                wanted.setdefault("hooks", {}).setdefault("PreToolUse", []).append(HOOK)
                self.assertEqual(json.loads(self.there_and_back(text)), wanted)

    def test_made_up_files_come_back_byte_for_byte(self):
        chance, tried = random.Random(7), 0
        for number in range(3000):
            table = made_up(chance)
            text = json.dumps(table, indent=chance.choice([None, 1, 4, "\t"]))
            try:
                self.there_and_back(text)
                tried += 1
            except ValueError as error:
                self.assertRegex(str(error), "is no (list|table)", f"{number}: {text}")
        self.assertGreater(tried, 1000)

    def test_the_new_text_has_the_indent_of_the_file(self):
        new = self.there_and_back('{\n    "a": {\n        "b": 1\n    }\n}\n', ["a", "c"], [2])
        self.assertIn('"b": 1,\n        "c": [\n', new)
        self.assertIn("2\n        ]\n    }\n}\n", new)

    def test_a_file_with_tabs_gets_tabs(self):
        new = self.there_and_back('{\n\t"a": 1\n}\n')
        self.assertIn('\n\t\t"PreToolUse": [', new)
        self.assertNotIn("\n ", new)

    def test_a_table_that_was_empty_before_stays(self):
        self.there_and_back('{"hooks": {}, "b": {"hooks": {}}}')

    def test_what_a_user_added_beside_it_stays(self):
        new, before = edits.put("{}", PATH, HOOK)
        table = json.loads(new)
        table["hooks"]["PreToolUse"].insert(0, {"own": 1})
        left = edits.take(json.dumps(table), PATH, HOOK, before)
        self.assertEqual(json.loads(left), {"hooks": {"PreToolUse": [{"own": 1}]}})

    def test_a_changed_or_missing_value_is_not_taken(self):
        new, before = edits.put("{}", ["a", "b"], {"c": 1})
        for text in (new.replace("1", "2"), "{}", '{"a": 3}', '{"a": {}}'):
            self.assertIsNone(edits.take(text, ["a", "b"], {"c": 1}, before), text)
        self.assertIsNone(edits.take('{"hooks": {"PreToolUse": 1}}', PATH, HOOK, 0))

    def test_a_path_through_something_else_is_refused(self):
        for text in ("[]", '{"hooks": 1}', '{"hooks": {"PreToolUse": {}}}'):
            with self.assertRaises(ValueError):
                edits.put(text, PATH, HOOK)


class Toml(unittest.TestCase):
    BLOCK = '# mine\n[[one]]\na = "x"\n\n[[one]]\na = "y"\n'
    VALUE = tomllib.loads(BLOCK)["one"]

    def test_the_tables_come_back_byte_for_byte(self):
        for text in ("", "a = 1", "a = 1\n", "# [[one]]\n[other]\nb = 2\n\n\n"):
            new, block = edits.put_block(text, self.BLOCK)
            self.assertEqual(tomllib.loads(new)["one"], self.VALUE)
            self.assertEqual(edits.take_block(new, block, "one", self.VALUE), text)

    def test_the_tables_go_also_when_a_program_wrote_the_file_again(self):
        text = "# head\n[[one]]\na='x'\n[[one]]\na='y'\n# own words\n[[changes]]\nb = 1\n"
        left = edits.take_block(text, self.BLOCK, "one", self.VALUE)
        self.assertEqual(left, "# head\n# own words\n[[changes]]\nb = 1\n")

    def test_a_key_that_the_user_added_to_a_table_is_not_lost(self):
        self.assertIsNone(edits.take_block(self.BLOCK + "b = 1\n", self.BLOCK, "one", self.VALUE))

    def test_a_form_that_cannot_be_cut_is_left(self):
        text = 'one = [{a = "x"}, {a = "y"}]\n'
        self.assertIsNone(edits.take_block(text, self.BLOCK, "one", self.VALUE))


if __name__ == "__main__":
    unittest.main()
