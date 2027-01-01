"""No program of the factory writes a file of state itself."""

import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

import direct_writes
from loop.git_for_tests import INIT

HERE = Path(__file__).resolve().parent
WRITES = (
    "path.write_text('x')",
    "path.write_bytes(b'x')",
    "later(path.write_text)",
    "Path.write_text(path, 'x')",
    "open(path, 'w')",
    "open(path, mode='a')",
    "open(path, 'r+b')",
    "open(path, how)",
    "open(path, **how)",
    "later(open, path, 'w')",
    "path.open('a')",
    "path.open(mode='x')",
    "path.open('w' if new else 'a')",
    "path.open(how)",
    "import io\nio.open(path, 'w')",
    "from io import open as reads\nreads(path, 'w')",
    "from settings import LOG\nLOG.open('a')",
    "import settings\nsettings.LOG.open('a')",
    "import tarfile\ntarfile.open(path, 'w:gz')",
    "import os\nos.open(path, os.O_WRONLY)",
    "import os\nos.open(path, os.O_RDONLY | os.O_CREAT)",
    "import os\nos.open(path, how)",
    "import os as system\nsystem.fdopen(3, 'wb')",
    "import json\njson.dump({}, out)",
    "from json import dump as put\nput({}, out)",
    "import shutil\nshutil.copy(one, two)",
    "import shutil as s\ns.copyfileobj(one, two)",
    "from shutil import move\nmove(one, two)",
)
READS = (
    "open(path)",
    "open(path, 'rb')",
    "open(path, encoding='utf-8')",
    "path.open()",
    "path.open('rb')",
    "path.read_text()",
    "import os\nos.open(path, os.O_RDONLY | os.O_NOFOLLOW)",
    "import tarfile\ntarfile.open(path)",
    "import webbrowser\nwebbrowser.open(page)",
    "import json\njson.dumps({})",
    "import shutil\nshutil.which('git')",
    "import safe_write\nsafe_write.replace(path, 'x')",
)


class DirectWrites(unittest.TestCase):
    def test_no_program_writes_a_file_itself_without_a_reason(self):
        rows = direct_writes.found(HERE)
        self.assertEqual(rows, [], "\n".join(["", *rows]))

    def test_each_form_of_a_write_is_found(self):
        for text in WRITES:
            with self.subTest(text):
                line = len(text.splitlines())
                self.assertEqual([row for row, _ in direct_writes.in_text(text)], [line])

    def test_a_read_is_no_write(self):
        for text in READS:
            with self.subTest(text):
                self.assertEqual(direct_writes.in_text(text), [])

    def test_only_a_reason_on_a_line_of_the_call_counts(self):
        call = "path.write_text(\n    'x'\n)"
        reason = "  # direct write: a page for this run"
        self.assertEqual(direct_writes.in_text(call + reason), [])
        for text in (
            f"{call}  # direct write:",
            f"{call}  # direct write: ok",
            f"{call}  # a page for this run",
            f"{call}\nnote = '# direct write: a page for this run'",
        ):
            with self.subTest(text):
                self.assertEqual([row for row, _ in direct_writes.in_text(text)], [1])
        self.assertEqual([row for row, _ in direct_writes.in_text(f"{call}\n{reason}")], [1, 4])

    def test_a_program_is_checked_and_a_test_is_not(self):
        bare = "from pathlib import Path\nPath('state').write_text('x')\n"
        with tempfile.TemporaryDirectory() as folder:
            top = Path(folder)
            subprocess.run([shutil.which("git"), *INIT, "-q", folder], check=True)
            (top / "loop").mkdir()
            (top / "loop/new.py").write_text(f'"""Do it."""\n{bare}')
            (top / "loop/test_new.py").write_text(bare)
            (top / "loop/world.py").write_text(f'"""For the tests: a world."""\n{bare}')
            rows = direct_writes.found(top)
        self.assertEqual(rows, ["loop/new.py:3: write_text writes a file itself: use safe_write"])


if __name__ == "__main__":
    unittest.main()
