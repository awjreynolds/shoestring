# Guard

`never_guard.py` is a hook that looks at each shell command before it runs. It holds for every project of this machine and for this repository. A refusal gives its reason and the right way in one line.

| Refused | Because |
| --- | --- |
| `pkill`, `killall` | They can hit the programs of others |
| `rm -r` with a target that can be empty, with a wildcard outside the build output, or outside the own folder | It can hit what is not its own. The own named folder below `/tmp` is free |
| `rm`, `rmdir`, `unlink`, `trash`, `find` with `-delete` or `-exec rm`, and `git worktree remove` in the folders of another project | A worker of one project deletes nothing of another |
| `git worktree remove` while a thread works there, or when T3 Code gives no answer in 7 seconds | The thread would lose its work |

A bare `lake` or `cargo` is only counted.

`git worktree remove NAME` means the worktree of that name in the repository of the command: the last `-C`, or the folder. When the command does not show that folder, the name is looked up in every project that the session may clean.

## Who may clean what

| The session works in | It cleans |
| --- | --- |
| A worktree | That worktree, a second one of its project that no thread has, and its own reports |
| The checkout of a project | The project and this repository: the build output of each worktree, and the state |
| The checkout of this repository | The same in every project, because the orchestrators work here |

## The projects

They come from `[[projects]]` in `~/.config/shoestring-factory/machine.toml`, or in the file that `FACTORY_MACHINE` names. The guard reads that file once for each command and needs two keys: `checkout`, and `settings`, the settings file of the project. The worktrees lie in `~/.t3/worktrees/NAME`, where NAME is the last part of `checkout`. When two checkouts have the same name, the `.git` of a worktree says to which it belongs.

From the settings of a project:

| Key | Used for |
| --- | --- |
| `folder` under `[paths]` | The state. A worker deletes there only what begins with the number of its job |
| `branch` under `[merge]` | Finds that number in the name of the worktree |
| `refusals` under `[paths]` | The log: time, rule and folder, never the command. Without it: `refusals.log` beside the list |

Each may be missing. The rules stay, but then no folder outside the worktree counts as its own.

**Without a sound list** (missing, damaged, empty, or with an entry that has no `checkout`), `pkill` and `killall` stay refused in every worktree of T3 Code and in this repository. All rules stay for each entry that can be read, and for the project that `git config factory.settings` of this repository names. Every other command passes.

## Check before pushing

Set the optional top-level key in the project settings, before the first table.

```toml
before_push = ["python3", "-B", "scripts/required-checks.py", "--base", "origin/main", "links", "pins"]
```

When your check takes a base, name the real one in the command, as `--base origin/main` here, and run `git fetch origin` before it. Without it the check can be green here and red on GitHub, because it does not see that the branch lacks the newest base, or it picks fewer tests.

Commit the work, then run `python3 -B CHECKOUT/guard/never_guard.py --before-push` from the project worktree. The runner starts the command at the root of the worktree. A zero exit with a clean worktree and unchanged HEAD writes the green mark in Git's common directory. A new commit needs a new check, even with the same tree. Changing the command also invalidates the mark.

The shell hook checks each branch source before a push, including the first push for a new pull request. A refusal names the command. Branch deletions and destinations under `backup/` pass. Without `before_push` no mark is needed. Give explicit branches for bulk pushes. The hook sees shell commands only. A script calling Git internally runs outside this hook.

## The hook

[The setup](../setup.md) writes it for Claude Code and Codex, as a group of its own. In the settings of Claude Code it stands under `PreToolUse` with the matcher `Bash`, with a timeout of 10 seconds:

```
[ ! -f "CHECKOUT/guard/never_guard.py" ] || [ ! -r "CHECKOUT/guard/never_guard.py" ] || python3 -B "CHECKOUT/guard/never_guard.py"
```

Python ends with 2 when it cannot open a file, because it is missing or may not be read, and 2 refuses every command. So the shell looks first. Codex gives its hooks the same fields and takes the same code, so the same line fits its `hooks.json`. Codex runs a new hook only after a person trusts it with `/hooks`.

## Limits

- It is a rail against mistakes, no lock. It reads the shell text, not what a script or another program does. `mv`, `git clean` and `>` are not judged.
- An error in the guard itself lets the command pass. So does input that is no call of a hook.
- It imports [shell_words.py](../delegation/shell_words.py), which it shares with the guard of the delegation, and the rule for an open thread from [busy-folder.py](../loop/busy-folder.py).

## Tests

`python3 guard/test_never_guard.py` works with made-up projects in a temporary folder and a stand-in for T3 Code.
