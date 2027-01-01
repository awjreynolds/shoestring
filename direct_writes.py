"""For the tests: find each place where a program writes a file itself and not with `safe_write`.

usage: python3 -B direct_writes.py [FOLDER]     the checkout, or this one

A program that is stopped inside such a write leaves half a file, and two at once lose a change. An
exception says its reason on a line of the call: `# direct write: REASON`. Tests and their
stand-ins, whose first line says "for the tests", may write as they like.
"""

import ast
import io
import re
import subprocess
import sys
import tokenize
from pathlib import Path

REASON = re.compile(r"# direct write:(.*)")
METHODS = {"write_text", "write_bytes"}
CALLS = {
    *("json.dump", "pickle.dump", "marshal.dump", "plistlib.dump", "os.truncate"),
    *("shutil.copy", "shutil.copy2", "shutil.copyfile", "shutil.copyfileobj"),
    *("shutil.copytree", "shutil.move"),
}
# These have the way to open a file as their second word.
OPENS = {"open", "io.open", "codecs.open", "os.fdopen", "os.open"}
READS = {"O_RDONLY", "O_CLOEXEC", "O_NOFOLLOW", "O_DIRECTORY", "O_NONBLOCK"}


def names(tree):
    """Return what each imported name stands for, as `shutil.copy` for `copy`."""
    found = {"open": "open"}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for one in node.names:
                first = one.name.partition(".")[0]
                found[one.asname or first] = one.name if one.asname else first
        elif isinstance(node, ast.ImportFrom) and node.module:
            for one in node.names:
                found[one.asname or one.name] = f"{node.module}.{one.name}"
    return found


def full(node, known):
    """Return the whole name of a function of a module, or nothing for a method of a value."""
    if isinstance(node, ast.Name):
        return known.get(node.id)
    if isinstance(node, ast.Attribute) and (before := full(node.value, known)):
        return f"{before}.{node.attr}"
    return None


def modes(call, name):
    """Return the expressions of a call that can say how it opens a file."""
    named = [word.value for word in call.keywords if word.arg in ("mode", "flags", None)]
    if name in OPENS:
        return [*call.args[1:2], *named]
    # The first word is the way for a path, and the file for a module such as `tarfile`.
    return [*(word for word in call.args[:2] if name is None or a_mode(word)), *named]


def a_mode(how):
    """Return whether an expression is a text such as `rb` or `w:gz`."""
    text = isinstance(how, ast.Constant) and isinstance(how.value, str)
    return text and bool(re.fullmatch(r"[rwaxbt+]{1,4}([:|]\w*)?", how.value))


def only_reads(how, name):
    """Return whether such an expression surely opens a file for reading and nothing else."""
    if name == "os.open":
        parts = [node for node in ast.walk(how) if isinstance(node, ast.Name | ast.Attribute)]
        said = {node.attr if isinstance(node, ast.Attribute) else node.id for node in parts}
        return said - {"os"} <= READS
    return a_mode(how) and not re.search("[wax+]", how.value)


def written(tree):
    """Yield each node that writes a file itself, with its name."""
    known = names(tree)
    calls = {id(node.func): node for node in ast.walk(tree) if isinstance(node, ast.Call)}
    for node in ast.walk(tree):
        if not isinstance(node, ast.Name | ast.Attribute):
            continue
        method = node.attr if isinstance(node, ast.Attribute) else ""
        name, call = full(node, known), calls.get(id(node))
        opens = name in OPENS or method == "open"
        # Without a call the function is given to somebody else, who can write with it.
        reads = call and all(only_reads(how, name) for how in modes(call, name))
        if method in METHODS or name in CALLS or (opens and not reads):
            yield call or node, name or method


def in_text(text):
    """Return the line and the fault of each direct write in a program without a reason."""
    tokens = tokenize.generate_tokens(io.StringIO(text).readline)
    said = {
        token.start[0]: found[1].split()
        for token in tokens
        if token.type == tokenize.COMMENT and (found := REASON.search(token.string))
    }
    faults, used = [], set()
    for node, name in written(ast.parse(text)):
        lines = [line for line in range(node.lineno, node.end_lineno + 1) if line in said]
        used.update(lines)
        if not any(len(said[line]) > 1 for line in lines):
            faults.append((node.lineno, f"{name} writes a file itself: use safe_write"))
    faults += [(line, "a reason, and no direct write") for line in said.keys() - used]
    return sorted(set(faults))


def for_tests(name, text):
    """Return whether a file is a test or a stand-in of one."""
    first = (ast.get_docstring(ast.parse(text)) or "").partition("\n")[0]
    return Path(name).name.startswith("test_") or "for the tests" in first.lower()


def programs(folder):
    """Return the text of each program of a checkout, also of one that is not committed yet."""
    asked = ["git", "ls-files", "-z", "-co", "--exclude-standard", "*.py"]
    done = subprocess.run(asked, cwd=folder, capture_output=True, text=True, check=True)
    files = sorted(name for name in set(done.stdout.split("\0")) if (folder / name).is_file())
    texts = {name: (folder / name).read_text("utf-8") for name in files}
    return {name: text for name, text in texts.items() if not for_tests(name, text)}


def found(folder):
    """Return one row for each direct write in the programs of a checkout."""
    return [
        f"{name}:{line}: {fault}"
        for name, text in programs(folder).items()
        for line, fault in in_text(text)
    ]


if __name__ == "__main__":
    rows = found(Path(sys.argv[1]) if sys.argv[1:] else Path(__file__).resolve().parent)
    print("\n".join(rows))
    sys.exit(bool(rows))
