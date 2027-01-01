"""Write files of state so that an end at any moment leaves the old text or the new one, whole.

`replace` writes a new text, `change` reads the present one first, `append` adds a line to a file
that grows. Each waits until no other program does one of the three to the same file, so no change
is lost between them. After a minute it gives up with a TimeoutError. Logs of a running child and
lock files are no files of state.

The next text waits in NAME.new beside the file, on the disk, until it takes the name of the file.
Who holds the lock of NAME.new may write. That file goes at the end, so no lock is left behind, and
what a killed program left there is written over. A link stays a link: its target gets the text.
"""

import contextlib
import errno
import fcntl
import os
import stat
import time
import types
from pathlib import Path

# So long a program waits for its turn. A write takes far less, also a slow one.
SECONDS = 60


def beside(file):
    """Return where the next text of a file waits."""
    real = Path(os.path.realpath(file))
    return real.with_name(f"{real.name}.new")


def _is_there(out, path):
    """Return whether an open file still has this name."""
    try:
        return os.path.samestat(os.fstat(out.fileno()), path.stat())
    except FileNotFoundError:
        return False


def _lock(file, out, end):
    """Take the lock of an open file, or raise a TimeoutError when another keeps it too long."""
    while True:
        try:
            fcntl.flock(out, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return
        except BlockingIOError:
            if time.monotonic() > end:
                raise TimeoutError(
                    f"another program changes {file} for {SECONDS} seconds already. Run this again"
                ) from None
            time.sleep(0.01)


@contextlib.contextmanager
def _turn(file):
    """Wait for the turn to write a file. Give the open file for its next text."""
    new, end = beside(file), time.monotonic() + SECONDS
    while True:
        with new.open("ab") as out:  # direct write: this is the helper itself
            _lock(file, out, end)
            # The one before gave its file another name or took it away. Then this one counts not.
            if not _is_there(out, new):
                continue
            try:
                yield out
            finally:
                if _is_there(out, new):
                    new.unlink()
            return


def _put(file, out, text):
    """Fill the next text of a file and let it take the place of the old one."""
    real = Path(os.path.realpath(file))
    if real.exists():
        os.fchmod(out.fileno(), stat.S_IMODE(real.stat().st_mode))
    out.truncate(0)
    out.write(text.encode("utf-8", "surrogateescape"))
    out.flush()
    os.fsync(out.fileno())
    os.replace(beside(file), real)


def replace(file, text):
    """Write the whole text of a file. An existing one keeps its mode."""
    with _turn(file) as out:
        _put(file, out, text)


@contextlib.contextmanager
def change(file):
    """Give the text of a file as `.text`, and write what stands there at the end of the block.

    Nobody else changes the file meanwhile. The text of a missing file is empty. An error in the
    block leaves the file as it is.
    """
    with _turn(file) as out:
        path = Path(file)
        before = path.read_bytes().decode("utf-8", "surrogateescape") if path.exists() else ""
        draft = types.SimpleNamespace(text=before)
        yield draft
        if draft.text != before:
            _put(file, out, draft.text)


def append(file, line):
    """Add one line to a file, in one step. After half a line it begins a new one."""
    with _turn(file):
        how = os.O_RDWR | os.O_APPEND | os.O_CREAT
        number = os.open(file, how, 0o666)  # direct write: this is the helper itself
        try:
            size = os.fstat(number).st_size
            broken = size and os.pread(number, 1, size - 1) != b"\n"
            data = f"{'\n' if broken else ''}{line}\n".encode("utf-8", "surrogateescape")
            if os.write(number, data) != len(data):
                raise OSError(errno.ENOSPC, "only a part of the line was written", str(file))
            os.fsync(number)
        finally:
            os.close(number)
