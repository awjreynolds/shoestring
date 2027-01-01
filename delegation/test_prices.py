"""Tests of the reader of prices.toml, and that this release has a price for each model it uses."""

import tempfile
import unittest
from pathlib import Path

import policy
import prices

MADE = """
read = "2027-01-01"
[pages]
maker = "https://example.com/prices"
[models.long]
input = 1
output = 10
cache_read = 0.1
above = 1000
[models.long.over]
input = 2
output = 15
cache_read = 0.2
[models.hour]
input = 4
output = 20
cache_read = 0.5
cache_write = 5
cache_write_long = 8
"""
MILLION = 1_000_000


class Prices(unittest.TestCase):
    def setUp(self):
        self.file = Path(self.enterContext(tempfile.TemporaryDirectory())) / "prices.toml"

    def read(self, text=MADE):
        self.file.write_text(text)
        return prices.read(self.file)

    def test_each_kind_of_token_has_its_own_price(self):
        for place, dollars in enumerate((4, 20, 0.5, 5, 8)):
            tokens = [MILLION if place == at else 0 for at in range(5)]
            self.assertAlmostEqual(self.read().dollars("hour", tokens), dollars)

    def test_a_long_request_costs_more_for_all_its_tokens(self):
        dollars = self.read().dollars
        self.assertAlmostEqual(dollars("long", (400, 100, 600, 0, 0)) * 1e6, 400 + 1000 + 60)
        self.assertAlmostEqual(dollars("long", (401, 100, 600, 0, 0)) * 1e6, 802 + 1500 + 120)

    def test_a_missing_price_is_never_zero(self):
        dollars = self.read().dollars
        self.assertIsNone(dollars("new", (1, 0, 0, 0, 0)))
        self.assertIsNone(dollars("long", (1, 0, 0, 1, 0)))
        self.assertEqual(dollars("new", (0, 0, 0, 0, 0)), 0)

    def test_a_wrong_file_is_refused(self):
        for old, new in (
            ("2027-01-01", "soon"),
            ("above = 1000", ""),
            ("cache_read = 0.5", ""),
            ("input = 4", 'input = "4"'),
        ):
            with self.subTest(new), self.assertRaises(prices.factory_settings.Refused):
                self.read(MADE.replace(old, new))

    def test_each_model_of_the_policy_has_a_price(self):
        known = prices.read().models
        table = policy.shipped(policy.HERE / "policy.toml")
        used = {one.model for work in table.work.values() for one in work}
        self.assertTrue(used)
        self.assertEqual(used - known.keys(), set())


if __name__ == "__main__":
    unittest.main()
