"""Reuse the selected Git in tests which launch many short Git commands."""

import functools
import os
import shutil
import subprocess
import sys
from pathlib import Path

# Put the settings in each repository. Copies, worktrees and commands with a clean
# environment then share them, even when a test changes Git's global configuration.
_TEMPLATE = f"--template={Path(__file__).resolve().with_name('git-template')}"
INIT = ("init", _TEMPLATE)
CLONE = ("clone", _TEMPLATE)


@functools.cache
def git_exec_path():
    """A symlink in a private bin directory still needs Git's own helpers."""
    return subprocess.check_output(["git", "--exec-path"], text=True).strip()


@functools.cache
def git_path():
    """Apple's /usr/bin/git finds the developer tools on every call. Ask once."""
    path = os.environ["PATH"]
    if sys.platform == "darwin" and shutil.which("git") == "/usr/bin/git":
        tools = git_exec_path()
        if (Path(tools) / "git").is_file():
            return tools + os.pathsep + path
    return path
