"""The policy as data: the page equals it, and a wrong file is refused with its fault."""

import datetime
import tempfile
import threading
import types
import unittest
from pathlib import Path

import policy

from stand_in import ASTRA, CLAUDE, CLAUDE_2, CODEX, OPUS, SONNET, World, policy_text

CODE = (
    *("fuel.py", "fuel_guard.py", "delegation.py", "offers.py", "policy.py", "priority.py"),
    "shell_words.py",
)


class Shipped(unittest.TestCase):
    def test_the_page_and_the_data_are_the_same(self):
        text = (policy.HERE / "README.md").read_text()
        part = text.partition("<!-- policy -->\n")[2].partition("<!-- end of policy -->")[0]
        self.assertEqual(part, policy.page(policy.shipped()), "run: delegation.py table")

    def test_the_code_names_no_model(self):
        table = policy.shipped()
        names = [name for row in table.models.values() for name in (row["id"], row["name"])]
        for file in CODE:
            text = (policy.HERE / file).read_text().lower()
            found = [name for name in names if name.lower() in text]
            words = {"opus", "sonnet", "fable", "haiku", "astra", "sol", "terra", "luna"}
            found += sorted(words & set(text.replace("-", " ").replace('"', " ").split()))
            # The older form of a list, in a comment of offers.py.
            self.assertEqual(found, ["opus"] if file == "offers.py" else [], file)


class Remember(unittest.TestCase):
    def test_what_another_program_keeps_at_the_same_time_stays(self):
        one, two = ([policy.Candidate("v", name, "low", "x")] for name in ("one", "two"))
        table = types.SimpleNamespace(work={"coding": one})
        machine = types.SimpleNamespace(policy=table, former={})
        with tempfile.TemporaryDirectory() as folder:
            file = Path(folder) / policy.WORKED
            later = threading.Thread(target=policy.remember, args=(machine, file))
            with policy.safe_write.change(file) as draft:
                later.start()
                later.join(0.5)
                draft.text = policy.json.dumps({"review": two})
            later.join(20)
            self.assertEqual(policy.worked(file), {"review": two, "coding": one})


class Forms(World):
    def test_a_wrong_policy_is_refused(self):
        good = policy_text()
        for old, new, words in (
            ('read = "2026-12-30"', 'read = "yesterday"', "is no date"),
            ('read = "2026-12-30"', 'read = "2026-12-30"\nspeed = "x"', "unknown key: speed"),
            ("pace = 0.75", "pace = 0", "first.pace must be above 0"),
            ("pace = 0.75", "pace = 1.1", "at most 1"),
            ("pace = 0.75", 'pace = "x"', "first.pace must be a number"),
            ('name = "small"', 'name = "tiny"', "the kinds of work must be"),
            ('name = "small"', 'name = "coding"', "the kinds of work must be"),
            (f'id = "{SONNET}"', f'id = "{OPUS}"', "stands there twice"),
            (f'id = "{ASTRA}"', 'id = "x"', f"openai has no model {ASTRA}"),
            (f'"{OPUS}", effort = "low"', f'"{OPUS}", effort = "medium"', "is against"),
            (f'"{ASTRA}", effort = "high"', '"gpt-6.2-sol", effort = "high"', "is against"),
            ('vendor = "openai"\nagainst', 'vendor = "other"\nagainst', "unknown vendor other"),
        ):
            self.assertIn(old, good)
            self.shipped.write_text(good.replace(old, new, 1))
            self.refused(words)

    def test_two_candidates_of_one_vendor_are_refused(self):
        self.release(coding=[(OPUS, "low"), (OPUS, "high")])
        self.refused("coding: two candidates of anthropic")

    def test_provider_instance_cannot_belong_to_two_subscriptions(self):
        first = ("openai", "", "one", "workerOne")
        second = ("openai", "", "workerOne", "workerTwo")
        for pair in ((first, second), (second, first)):
            with self.subTest(pair=pair):
                self.write(*pair)
                self.refused("two subscriptions", "workerOne")

    def test_a_wrong_local_file_is_refused(self):
        for subscriptions, changes, words in (
            ((), (), "subscription"),
            ([("other", "", "a", "b")], (), "unknown vendor other"),
            ([CLAUDE, CLAUDE], (), "two subscriptions have the lead claudeAgent"),
            ([CLAUDE], [("cooking", OPUS, "low")], "unknown work cooking"),
            ([CLAUDE], [("coding", "gpt-7", "low")], "add its vendor"),
            ([CLAUDE], [("coding", OPUS, "low"), ("coding", OPUS, "high")], "two changes"),
        ):
            self.write(*subscriptions, changes=changes)
            self.refused(words)

    def test_an_unknown_key_and_a_wrong_date_are_refused(self):
        good = self.local.read_text()
        self.local.write_text(f'token = "x"\n{good}')
        self.refused("unknown key: token")
        self.local.write_text(good.replace('plan = ""', 'plan = ""\nemail = "x"', 1))
        self.refused("email")
        self.write(CLAUDE, changes=[("coding", OPUS, "high")])
        self.local.write_text(self.local.read_text().replace("2026-12-31", "31.12."))
        self.refused("is no date")

    def test_a_missing_local_file_is_said(self):
        self.local.unlink()
        self.refused("no subscription is written down", str(self.local))


class Joined(World):
    def pairs(self, work):
        return [one.pair for one in self.machine().candidates(work)]

    def test_no_change_is_the_policy(self):
        self.assertEqual(self.pairs("coding"), [(OPUS, "low"), (ASTRA, "medium")])

    def test_a_vendor_without_subscription_has_no_candidate(self):
        self.write(CODEX)
        self.assertEqual(self.pairs("coding"), [(ASTRA, "medium")])
        self.assertEqual(self.pairs("security"), [])

    def test_one_change_keeps_the_place_of_its_vendor(self):
        self.write(CLAUDE, CODEX, changes=[("coding", ASTRA, "high")])
        self.assertEqual(self.pairs("coding"), [(OPUS, "low"), (ASTRA, "high")])

    def test_several_changes_give_the_order(self):
        self.write(CLAUDE, CODEX, changes=[("coding", ASTRA, "high"), ("coding", OPUS, "low")])
        self.assertEqual(self.pairs("coding"), [(ASTRA, "high"), (OPUS, "low")])

    def test_a_change_for_a_vendor_without_a_place_goes_last(self):
        self.write(CLAUDE, CODEX, changes=[("security", ASTRA, "high")])
        self.assertEqual(self.pairs("security"), [(OPUS, "high"), (ASTRA, "high")])

    def test_the_label_names_the_instance_only_when_needed(self):
        for subscriptions, wanted in (
            ((CLAUDE, CODEX), ["Claude", "Codex"]),
            ((CLAUDE, CLAUDE_2), ["Claude (claudeAgent)", "Claude (claude2)"]),
        ):
            self.write(*subscriptions)
            table = self.machine()
            self.assertEqual([table.label(one) for one in table.subscriptions], wanted)

    def test_evidence_from_the_future_is_refused(self):
        table = self.machine().policy
        self.assertEqual(policy.evidence_age(table, datetime.date(2026, 12, 29)), -1)
        with self.assertRaisesRegex(policy.Refused, "in the future"):
            policy.evidence_age(table, datetime.date(2026, 12, 28))


if __name__ == "__main__":
    unittest.main()
