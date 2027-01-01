"""Tests of the reader for the settings file."""

import contextlib
import copy
import io
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import factory_settings

FORM = {
    "name": str,
    "limit": factory_settings.NUMBER,
    "mark?": str,
    "wait?": factory_settings.LIMIT,
    "form?": factory_settings.PATTERN,
    "days": {str: factory_settings.NUMBER},
    "rules": [{"base": str, "suites": [str]}],
    "lanes": [{"by kind": factory_settings.LANES}],
}
DOT = {"name": "D", "kind": "dot", "quiet_minutes": 1}
WORKERS = {"name": "W", "kind": "workers", "quiet_minutes": 1.5, "fuel": "f", "instances": ["i"]}
GOOD = {
    "name": "x",
    "limit": 5,
    "days": {"any name": 8},
    "rules": [{"base": "b", "suites": ["s"]}],
    "lanes": [DOT, WORKERS],
}


class Faults(unittest.TestCase):
    def says(self, change):
        settings = copy.deepcopy(GOOD)
        change(settings)
        return sorted(factory_settings.faults(settings, FORM))

    def test_the_right_form_passes_with_and_without_the_free_key(self):
        self.assertEqual(self.says(lambda s: None), [])
        self.assertEqual(self.says(lambda s: s.update(mark="m")), [])

    def test_missing_and_unknown_keys_are_named_with_their_place(self):
        cases = {
            "missing key: name": lambda s: s.pop("name"),
            "missing key: rules[1].base": lambda s: s["rules"][0].pop("base"),
            "unknown key: rules[1].bse": lambda s: s["rules"][0].update(bse="x"),
            "missing key: lanes[2].fuel": lambda s: s["lanes"][1].pop("fuel"),
            "unknown key: lanes[1].fuel": lambda s: s["lanes"][0].update(fuel="f"),
        }
        for text, change in cases.items():
            with self.subTest(text):
                self.assertEqual(self.says(change), [text])

    def test_the_pulse_accepts_the_word_that_the_loop_reads(self):
        form = {"threads": factory_settings.PULSE["threads"]}
        threads = {"title": "x", "queue": "/q", "started": "/s", "gauge": ["g"]}
        self.assertEqual(list(factory_settings.faults({"threads": threads}, form)), [])
        named = {"threads": threads | {"word": "Task"}}
        self.assertEqual(list(factory_settings.faults(named, form)), [])

    def test_a_table_of_another_program_is_no_fault(self):
        self.assertEqual(self.says(lambda s: s.update(lead={"x": 1}, gates=[{"file": "f"}])), [])
        self.assertEqual(self.says(lambda s: s.update(folder="f")), [])

    def test_a_table_with_keys_of_other_programs_is_judged_by_the_named_ones(self):
        form = {"lead": {"folder": str, "limit?": int, factory_settings.OTHERS: str}}
        for lead, wanted in (
            ({"folder": "f", "home": 1}, []),
            ({"home": 1}, ["missing key: lead.folder"]),
            ({"folder": 1}, ["lead.folder must be a text"]),
        ):
            with self.subTest(lead):
                self.assertEqual(list(factory_settings.faults({"lead": lead}, form)), wanted)

    def test_every_wrong_key_is_named_at_once(self):
        self.assertEqual(
            self.says(lambda s: (s.pop("name"), s["rules"][0].update(a=1, b=1))),
            ["missing key: name", "unknown key: rules[1].a", "unknown key: rules[1].b"],
        )

    def test_a_number_that_never_ends_a_wait_is_refused(self):
        never = (0, -1, float("nan"), float("inf"), float("-inf"), 10**400, 366 * 1440 + 1)
        text = "must be a number above 0 up to 527040"
        for limit in never:
            with self.subTest(limit):
                self.assertEqual(self.says(lambda s, n=limit: s.update(wait=n)), [f"wait {text}"])
        self.assertEqual(self.says(lambda s: s.update(wait=0.5)), [])
        self.assertEqual(self.says(lambda s: s["days"].update(x=0)), [])
        self.assertEqual(len(self.says(lambda s: s["days"].update(x=float("nan")))), 1)

    def test_a_value_of_another_kind_is_named(self):
        cases = {
            "name must be a text": {"name": 1},
            "form is no regular expression: nothing to repeat at position 0": {"form": "*"},
            "limit must be a number": {"limit": True},
            "days must be a table": {"days": []},
            "days.x must be a number": {"days": {"x": "8"}},
            "rules must be a list": {"rules": {}},
            "rules[1] must be a table": {"rules": ["x"]},
            "lanes[1].kind must be one of: dot, machines, merge, programs, workers": {
                "lanes": [DOT | {"kind": "dott"}]
            },
            "lanes[2].kind must be one of: dot, machines, merge, programs, workers": {
                "lanes": [DOT, DOT | {"kind": ["dot"]}]
            },
        }
        for text, wrong in cases.items():
            with self.subTest(text):
                self.assertEqual(self.says(lambda s, wrong=wrong: s.update(wrong)), [text])


class Places(unittest.TestCase):
    def test_a_folder_or_file_without_its_full_path_is_named_by_its_key(self):
        dot = {"order": "/d/to-dot.md", "folders": ["/d", "/e"]}
        good = {"dot": dot, "paths": {"folder": "/s"}, "lead": {"folder": "/l"}}
        form = factory_settings.WATCH_DOT | factory_settings.ROUNDS
        self.assertEqual(list(factory_settings.faults(good, form)), [])
        for table, key, name in (
            ("dot", "order", "dot.order"),
            ("dot", "folders", "dot.folders[2]"),
            ("paths", "folder", "paths.folder"),
            ("lead", "folder", "lead.folder"),
        ):
            for bad in ("state", "./state", "../state", "~/state", ""):
                with self.subTest(name, bad=bad):
                    wrong = copy.deepcopy(good)
                    wrong[table][key] = ["/d", bad] if key == "folders" else bad
                    said = list(factory_settings.faults(wrong, form))
                    self.assertEqual(said, [f"{name} must be a full path that begins with /"])

    def test_the_paths_of_the_pulse_and_the_door_are_judged_too(self):
        for form, key in (
            (factory_settings.PULSE, "state"),
            (factory_settings.PULSE, "checkout"),
            (factory_settings.PULSE["threads"], "queue"),
            (factory_settings.PULSE["threads"], "started"),
            (factory_settings.PULSE["dot?"], "order"),
            (factory_settings.PULSE["machines?"], "approved"),
            (factory_settings.PULSE["programs"][0], "mark"),
            (factory_settings.DOOR["door"], "words"),
        ):
            with self.subTest(key):
                said = list(factory_settings.faults({key: "a/b"}, form))
                self.assertIn(f"{key} must be a full path that begins with /", said)


class Read(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "f.toml"

    def refused(self, text):
        with self.assertRaisesRegex(factory_settings.Refused, text):
            factory_settings.read(self.path, {"name": str})

    def test_it_returns_the_settings(self):
        self.path.write_text('name = "é"', encoding="utf-8")
        self.assertEqual(factory_settings.read(self.path, {"name": str}), {"name": "é"})

    def test_a_file_that_cannot_be_used_is_refused(self):
        self.refused("cannot read the settings")
        self.path.write_text("name =")
        self.refused("cannot read the settings")
        self.path.write_text("")
        self.refused("missing key: name")


class Call(unittest.TestCase):
    def setUp(self):
        self.enterContext(mock.patch.dict(os.environ))
        os.environ.pop("FACTORY_SETTINGS", None)

    def chosen(self, *words, variable=None):
        """Return the file of a call and the words that are left."""
        if variable is not None:
            os.environ["FACTORY_SETTINGS"] = variable
        with mock.patch.object(sys, "argv", ["program", *words]):
            file = factory_settings.chosen()
            self.assertEqual(factory_settings.chosen(), file)
            self.assertEqual(os.environ["FACTORY_SETTINGS"], str(file))
            return str(file), sys.argv[1:]

    def test_the_word_goes_before_the_variable_and_is_taken_out(self):
        for words in (["1", "--settings", "x", "--paths"], ["1", "--settings=x", "--paths"]):
            with self.subTest(words):
                file, left = self.chosen(*words, variable="/y")
                self.assertEqual((file, left), (os.path.abspath("x"), ["1", "--paths"]))

    def test_two_files_in_any_spelling_are_refused_before_anything_changes(self):
        for words in (
            ["--settings", "/a", "--settings", "/b"],
            ["--settings=/a", "--settings=/b"],
            ["--settings", "/a", "--settings=/b", "--paths"],
            ["--settings=/a", "stop", "--settings", "/b"],
            ["--settings", "--settings=/b"],
            ["--settings", "/a", "--settings"],
            ["--settings", "/a", "--settings", "/a"],
        ):
            os.environ["FACTORY_SETTINGS"] = "/y"
            with self.subTest(words), mock.patch.object(sys, "argv", ["program", *words]):
                with self.assertRaisesRegex(
                    factory_settings.Refused, "^REFUSED: --settings .*once"
                ):
                    factory_settings.chosen()
                self.assertEqual(sys.argv[1:], words)
                self.assertEqual(os.environ["FACTORY_SETTINGS"], "/y")

    def test_the_variable_names_the_file_with_its_full_path(self):
        self.assertEqual(self.chosen("stop", variable="y"), (os.path.abspath("y"), ["stop"]))

    def test_a_call_that_names_no_file_is_refused(self):
        for words, variable, why in (
            ([], None, "no settings file"),
            ([], "", "no settings file"),
            (["--settings"], "/y", "--settings names no file"),
            (["--settings="], None, "no settings file"),
        ):
            refused = self.assertRaisesRegex(factory_settings.Refused, f"REFUSED: {why}")
            with self.subTest(words, variable=variable), refused:
                self.chosen(*words, variable=variable)

    def test_the_paths_are_sorted_and_name_the_settings(self):
        said = io.StringIO()
        with mock.patch.object(sys, "argv", ["program", "--settings", "/x", "--paths"]):
            self.assertTrue(factory_settings.wants_paths())
            with contextlib.redirect_stdout(said):
                factory_settings.show(["/d", "/d"], ["/b c", "/a"])
            sys.argv.remove("--paths")
            self.assertFalse(factory_settings.wants_paths())
        self.assertEqual(said.getvalue(), "read /d\nread /x\nwrite /a\nwrite /b c\n")


if __name__ == "__main__":
    unittest.main()
