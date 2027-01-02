# Pulse check

A health check reads every component of the factory and gives one of four answers. It needs Python 3.13, `git`, `gh` and `t3`. It starts, stops and repairs nothing.

| Answer | Meaning | `--changes` says it |
| --- | --- | --- |
| WORKS | Something runs, or work waits within the limit | never |
| QUIET | Work waits and nothing moves for longer than the limit | at once, then each hour |
| EMPTY | No work waits | once, until it changes |
| UNKNOWN | The component cannot be read, with the reason | at once, then each hour |

- `python3 pulse/pulse.py --settings factory.toml`: the table for a person
- `python3 pulse/pulse.py --settings factory.toml --changes`: what the lead must know since the last call
- `python3 pulse/pulse.py --check new.toml`: judge a new settings file, write nothing

The watcher calls `--changes` as often as it likes. Within five minutes of the last pulse the call does nothing. Each pulse and each table for a person starts one `gh` command for the tickets, the pull requests and the long runs, and one for each workflow of `main`. A `gh` command sends more than one request when a list is long.

## Components

In the settings: `lanes`.

| Kind | Stands still when |
| --- | --- |
| `workers` | A thread makes no step or waits for an answer, or the queue does not start |
| `dot` | An open ticket is not named in the order file, or no file comes back |
| `machines` | A finished or approved commit has no started or green long check, a run waits in the queue or does not end, or a workflow on `main` is red or did not run |
| `merge` | A pull request is ready, red, in conflict or in its checks for too long, without progress |
| `programs` | A program did not finish a round in time. Its heartbeat, `mark`, is a file that it touches after each round |

Progress on a pull request is a new commit, a started long run, a worker that runs or started within the limit, or a new report. A worker belongs to it when it made the branch or has its number in the title. Its report is the file `NUMBER-report.md` beside the queue. A worker in the queue has not started, and one that waits for an answer does nothing: neither counts.

A commit waits for its long check since the pulse first saw it. Quick checks that end later do not start the wait again. A green or started run on an earlier commit counts too, when no path of `changed` in `[[machines.needs]]` differs since. The merge queue has the same rule. A head commit that the checkout does not have yet is fetched first, alone: no branch there moves. A run in the queue has the limit of a start, which is `quiet_minutes`. A run that started has `run_minutes`. While the merge queue has a batch open, a pull request from a branch `train/...`, nothing is said about long checks of pull requests into the same base. The batch itself never waits for approval.

A heartbeat more than a minute in the future is no proof: UNKNOWN. A program without `mark` is the one that calls `--changes`. The last pulse is its heartbeat. Another program must watch the age of `pulse.json` in the `state` folder, because a dead pulse is silent too.

## Data

The file `pulse.json` in the `state` folder holds the components of the last `--changes` pulse as plain data under `lanes`. The table is printed from the same data. Under `seen` the file holds when the pulse first saw an item of the queue, or a commit that needs a long check or has a conflict. A saved time in the future is thrown away.

## Settings

The settings name the project, the folders and the limits, so they stay outside this repository. A missing or unknown key is refused by its name, and so is a limit that is not above 0 and at most a year, a wrong regular expression, or a folder or file without its full path. The pulse is strict inside the tables that it reads and silent about others, such as those of another program. The text `SETTINGS` in [test_pulse.py](test_pulse.py) is a complete example.

Run `--check` on a new settings file before it replaces the live one. It also judges the table of the [door](../door/README.md). When the live settings are refused, `--changes` says so with the name of the key, at once and then each hour, and ends with code 0. It reads no component until they are repaired. Any other failure of the pulse gives one such line too. After the line is printed, the pulse remembers it in the file `FILE.refused` beside the settings.

## Limits

- `named` finds a ticket number anywhere in the order file, also in old text. A ticket that is only named there becomes QUIET after the limit of the component.
- A joined commit without a new change to the files that need it counts as untested until it has its own long check.
- The pulse reads the newest 300 tickets and pull requests, and the newest 300 long runs of the last 3 days. A long run that is older does not count. When a list is longer, it says UNKNOWN with this limit. The same holds for a pull request with no checks, or with 100 or more, because `gh` gives no more than 100. It is told from the second pulse on, because GitHub needs some seconds to list the checks of a new commit.
- For each workflow of `main` it reads the newest 100 ended runs.
- T3 gives no start time for an author that starts again on an old thread. It counts while it runs, and then by its commit or report.

## Tests

`python3 pulse/test_pulse.py` uses recorded answers and no network.
