"""What may not leave this Mac: a pattern from the settings, and words from a file beside them.

The file holds one word or name in each line, `#` begins a remark. It never lies in the repository,
because it names what it hides.
"""

import re
from pathlib import Path


def words(path):
    """Return the words in a file."""
    rows = map(str.strip, Path(path).read_text(encoding="utf-8").splitlines())
    return [row for row in rows if row and not row.startswith("#")]


def pattern(names):
    """Return a pattern that finds each name as whole words, in small and capital letters."""
    forms = [r"\s+".join(map(re.escape, name.split())) for name in names]
    return re.compile(rf"(?<!\w)(?:{'|'.join(forms) or '(?!)'})(?!\w)", re.IGNORECASE)
