"""What tokens cost at list price: the one reader of prices.toml."""

import datetime
from pathlib import Path
from typing import NamedTuple

import factory_settings

PLACE = Path(__file__).resolve().with_name("prices.toml")
NUMBER = factory_settings.NUMBER
# The order of the tokens of one step in machine/sessions.py.
KINDS = ("input", "output", "cache_read", "cache_write", "cache_write_long")
EACH = dict.fromkeys(("input", "output", "cache_read", "cache_write?", "cache_write_long?"), NUMBER)
FORM = {
    "read": str,
    "pages": {str: str},
    "models": {str: EACH | {"above?": NUMBER, "over?": EACH}},
}


class Prices(NamedTuple):
    """The day on which the pages were read, and the dollars of each model."""

    read: datetime.date
    models: dict

    def dollars(self, model, tokens):
        """Return what one request cost, or nothing when a price for it is missing."""
        each = self.models.get(model, {})
        if sum(tokens) - tokens[KINDS.index("output")] > each.get("above", float("inf")):
            each = each["over"]
        if any(count and kind not in each for count, kind in zip(tokens, KINDS, strict=True)):
            return None
        parts = zip(tokens, KINDS, strict=True)
        return sum(count * each.get(kind, 0) for count, kind in parts) / 1e6


def read(path=PLACE):
    """Return the prices of this release, or raise Refused."""
    table = factory_settings.read(path, FORM)
    try:
        day = datetime.date.fromisoformat(table["read"])
    except ValueError as error:
        raise factory_settings.Refused(f"REFUSED: {path}: read is no day: {error}") from error
    for name, each in table["models"].items():
        if ("above" in each) != ("over" in each):
            raise factory_settings.Refused(f"REFUSED: {path}: {name} needs both above and over")
    return Prices(day, table["models"])
