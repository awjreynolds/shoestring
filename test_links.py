"""Each link from a page of this repository to a file or a headline here leads somewhere."""

import re
import subprocess
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent


def prose(page):
    """Return a page without its code."""
    return re.sub(r"```.*?```|`[^`\n]*`", "", page.read_text(encoding="utf-8"), flags=re.DOTALL)


def anchors(page):
    """Return the name that GitHub gives to each headline."""
    text = re.sub(r"```.*?```", "", page.read_text(encoding="utf-8"), flags=re.DOTALL)
    heads = re.findall(r"^#+ +(.+?) *$", text, re.MULTILINE)
    return {re.sub(r"[^\w\- ]", "", head.lower()).replace(" ", "-") for head in heads}


class Links(unittest.TestCase):
    def test_each_link_leads_somewhere(self):
        asked = ["git", "ls-files", "--cached", "--others", "--exclude-standard", "*.md"]
        done = subprocess.run(asked, cwd=HERE, capture_output=True, text=True, check=True)
        seen = 0
        for name in done.stdout.splitlines():
            page = HERE / name
            for link in re.findall(r"\]\(([^)\s]+)\)", prose(page)):
                if re.match(r"[a-z]+:", link):
                    continue
                seen += 1
                with self.subTest(page=name, link=link):
                    path, _, head = link.partition("#")
                    target = page.parent / path if path else page
                    self.assertTrue(target.exists())
                    if head:
                        self.assertIn(head, anchors(target))
        self.assertGreater(seen, 0)


if __name__ == "__main__":
    unittest.main()
