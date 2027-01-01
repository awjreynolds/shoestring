# Door

One program, `door.py`, looks at each commit that is not old: every file and file name in it, its message, its author and committer. It also looks at each tag and at the name of the branch. A word that one commit adds and the next removes is found too.

| Where | When | Looks for |
| --- | --- | --- |
| GitHub, [door.yml](../.github/workflows/door.yml) | Each push, with all tests and ruff, joined with `main` | General forms: a home folder path, an e-mail address that is not a no-reply address, the usual forms of a secret |
| This machine, [pre-push](hooks/pre-push) | Before each `git push`, only commits that the destination does not have yet | The same, and each line of a private list |

When `main` moves, GitHub does not test the open pull requests again, so the check that decides is `joined.py`, right before a merge.

A refusal names the commit, the file and the line. It gives the line of the private list, never the word.

## Set up once for each clone

```
git config core.hooksPath door/hooks
git config factory.settings FILE
git config user.email ID+LOGIN@users.noreply.github.com
```

`FILE` is the settings file of the factory. Its key `words` under `[door]` names the private list, which must lie outside this repository. Each line of the list is one regular expression, upper and lower case alike; `#` starts a comment.

## Old commits

`old_commits` in [door.toml](door.toml) names the last commit that is not checked, for a repository that is older than its door. That commit and all before it stay as they are. When it is empty, every commit is checked. A commit that the clone does not have is refused. Each run says what it did not check.

A merge with the button of GitHub writes a new commit with the address of the account, and then the check on `main` is red. Merge with `joined.py` instead. A red `main` blocks no push of a new branch, because that commit is out already. The hook asks the destination of the push which commits it has. When it gets no answer, it checks everything. When the destination is ahead of this clone, run `git fetch` first, or the hook also checks commits that are out.

## Merge

```
uv run --no-project --python 3.13 python -B door/joined.py HEAD --merge PR --author-email ID+LOGIN@users.noreply.github.com
```

[joined.py](joined.py) joins HEAD with the newest `main` in a temporary clone. It runs every test file, ruff and the private words there, also after a red one, and names all red ones. A test file is green only when its run came to the end and a test ran. A check that changes the files of the clone makes the result red. With a conflict HEAD alone is checked, and the result stays red. It merges only when the pull request still has this head and `main` did not move. When `main` moved, it starts again, at most twice. After the merge it looks whether `main` has exactly the checked tree. GitHub cannot promise that `main` stays still in the last second; then the program says that `main` is unchecked. Without `--merge` it only checks. The list of checks stands in this program and nowhere else.

For several pull requests give each number and full commit in order.

```
uv run --no-project --python 3.13 python -B door/joined.py NUMBER:SHA NUMBER:SHA --author-email ID+LOGIN@users.noreply.github.com
```

Each check starts on the newest `main`. The first refusal stops the command with a failure code and leaves later pull requests untouched. The last summary lists `Merged` and `Not merged`. When GitHub gives no answer after a failure, check the named pull request before trying again.

## Land a request that was read

```
python3 -B door/land.py --settings FILE NUMBER HEAD
```

[land.py](land.py) does everything between "I read this commit" and "it runs here". The orchestrator starts it as one background task and reads its last lines. `HEAD` is the full commit that was read. The steps, in order:

1. It looks whether the request is open, no draft, goes into `main`, comes from this repository and still has this head. It waits up to 90 minutes for the checks on GitHub, and up to 10 for the first one to appear. A red one ends it.
2. It waits up to 90 minutes until the load of the last minute is below the number of cores. Then it looks at the request and its checks again.
3. It lets the `joined.py` beside it check and merge, in a clone that goes away afterwards. The words of `joined.py` go to `land-NUMBER.log` in the folder of the state.
4. When `checkout` in FILE is the one that it runs from, it moves that to the new `main`, only forward. When the move changes a program, it first asks the own programs to end, as `loop/rounds.py stop` does, and prints the commands that start them again. A program is any `.py` that is no test and not in `setup_kit/`. Programs of other projects go on, and it names them.
5. It adds one line to the goal file.

A refusal says its reason and ends with 1. Before the merge it changes nothing. When `joined.py` said `UNCHECKED MAIN`, it takes nothing in until somebody checked `main` and removed that log. A checkout with uncommitted changes, on another branch or with commits of its own stays as it is, and the last lines say so.

Call it again after a kill or a refusal: a request that is merged already goes on with step 4. `land.json` in the folder of the state remembers that programs were stopped for a move. While it is there, no other request lands. It goes after the last lines are printed. A second landing at the same time waits for the first.

| Key in FILE | Use |
| --- | --- |
| `author_email` under `[door]` | The address of the merge commit. It ends with `@users.noreply.github.com`. Only `land.py` needs it |
| `words` under `[door]` | The private list that the check uses |
| `repository`, `checkout` | `origin` of the checkout must lead to this repository |
| `folder` and `goal` under `[paths]` | The log, the lock and the open move, and the file that gets the line |
| `[[lead.children]]` | The commands that it prints after a stop |

## Faults

```
uv run --no-project --python 3.13 python -B door/faults.py TABLE CHECKOUT
```

[faults.py](faults.py) shows that the tests catch a fault. It plants each fault of a table in a copy and runs the test that must catch it. It refuses to start when a test is red without a fault. A fault counts as caught only when the named test ran and failed; "by an error" stands in the line when it was no failed assertion. A failed import, a run that ended early and a time limit inside the test are "not judged". That, the time limit and a missing line are failures. [faults.toml](faults.toml) is the table for `faults.py`, `joined.py`, `land.py` and the start anew in `loop/rounds.py`.

## Limits

- It finds words and forms. It does not see a private fact in plain sentences, in a picture or in compressed data such as a PDF.
- It does not see the text of a pull request, an issue or a comment.
- `git push --no-verify` goes past the check on this machine. A branch without this folder has no such check.
- GitHub sees a push only after it arrived. There the check is an alarm, not a lock.

- A check that changes a file and puts it back can go unseen by `joined.py`.
- `faults.py` and `joined.py` end the process group of each test. A child that makes its own session goes on, but it holds nobody up.

## Tests

The tests use small repositories in a temporary folder and no network.
