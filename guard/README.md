# Guard of the workers

[worker_guard.py](worker_guard.py) looks at each shell command of a worker before it runs. It is a rail against mistakes, no lock. Your own sessions and the lead do not have it. A refusal gives its reason and the right way in one line.

| Refused | Because | The right way |
| --- | --- | --- |
| `pkill`, `killall` | They can hit the programs of another worker | `kill ID`, with the ID of the program that you started |
| A recursive `rm` whose target can be empty | `rm -r "$X/"` deletes `/` when `X` is empty | Write the full path, or set the variable in the same command |
| A recursive `rm` with a wildcard outside the worktree and the scratch folders, or without a name before it | It can hit the files of others | `/tmp/NAME*` |
| A recursive `rm` of a target outside the worktree and the scratch folders | It cannot be undone | Delete only inside the worktree, or below your own name in `/tmp` |

The scratch folders are `/tmp` and the temporary folder of the user. There a target needs a name: `/tmp/job43*` and `${TMPDIR}rehearse-*` pass, `/tmp/*` does not.

A variable counts as not empty after a test that fails when it is empty: `[ -n "$D" ]`, `[ "$D" ]`, `[[ -n $D ]]`, `[ "$D" != "" ]`, or `-d`, `-e` and `-f`. `-z` proves it only for what follows an `||`: `[ -z "$D" ] || rm -r "$D"`. A test of `${D:-/tmp}` proves nothing about `$D`. Each word of `{a,b}` is judged like a target, and so is a default as in `${OUT:-build}`, unless `OUT` has a value that is not empty. Before `..` a link leads to its real place.

The guard needs no list of projects and asks no other program. A text that only mentions `pkill` passes.

## Where it hangs

[The setup](../setup.md) writes the hook only into what starts a worker:

- **Claude:** the file `~/.config/shoestring/claude-worker.json`. T3 Code gives it to the worker with `--settings`.
- **Codex:** the launch arguments of `codexWorker` in T3 Code, as `-c 'hooks.PreToolUse=…'`. Codex skips the hook until you trust it once. The setup and its check print the command that opens Codex with this hook. Run it, type `/hooks` and trust the hook.

Both workers get this line, with a timeout of 10 seconds:

```
[ ! -f "CHECKOUT/guard/worker_guard.py" ] || [ ! -r "CHECKOUT/guard/worker_guard.py" ] || python3 -B "CHECKOUT/guard/worker_guard.py"
```

Python ends with code 2 when it cannot open a file, and code 2 refuses the command. So the shell looks first: without the file each command passes.

## Limits

- It reads the text of a command, not what a script or another program does. It does not judge `mv`, `git clean`, `find -delete` or `>`.
- An error in the guard lets the command pass.
- A worker that you made yourself has no hook until you add it. `setup.py check` says so.
- The log is `~/.config/shoestring/refusals.log`: time, rule and folder, never the command.

## Tests

`python3 guard/test_worker_guard.py` needs no other program.
