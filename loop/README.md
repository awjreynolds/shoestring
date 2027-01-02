# Loop

The programs that the orchestrator keeps running: a watcher, a dispatcher, a merge queue and the watcher of Dot, with the part that all share. Dot is an outside agent with a workspace of its own and no write access: it reads tickets and delivers patches as files. A project without Dot leaves the table `[dot]` out.

| Program | What it does |
| --- | --- |
| [stream.py](stream.py) | The watcher. Wakes the orchestrator only when it has to decide or act: a finished worker, a merge with a next step, a red workflow run, an alarm. `--once` prints what is new and ends; start it again after each event. `--after NUMBER STEP` names a step that waits for a merge or a run. With `[hosted]` the oldest three long checks that have not ended stand below the events, each with its waiting time or its progress |
| [watch.py](watch.py) | What the watcher reads: threads, log, workflow runs, programs, disk and quota |
| [archive.py](archive.py), [usage.py](usage.py) | The watcher calls them: one archives finished Codex sessions of the project, one reads the Codex quota |
| [watch-dot.py](watch-dot.py) | Waits until Dot delivers a file or asks something, then until Dot is quiet for five minutes. Prints the new files in one line and ends. Only the orchestrator starts it again, after each delivery |
| [rounds.py](rounds.py) | Names the live programs of the loop. `rounds.py stop` asks each for a graceful shutdown after its round. Without a word it only says whether each runs [the code on disk](#new-code-on-disk), and which texts changed since `rounds.py read`. The next program that starts cleans what ended ones left. As a module it gives each program its lock and the pause between two rounds |
| [own_code.py](own_code.py) | Says which files here are the code of a program, whether they are at rest, and whether it starts |

Start a program by its path in this checkout:

```sh
python3 -B CHECKOUT/loop/watch-dot.py --settings FILE
```

`--settings FILE` names the settings file, else the variable `FACTORY_SETTINGS` does. `--paths` prints what a program would read and write, and does nothing.

## Jobs and the hand-over

| Program | What it does |
| --- | --- |
| [dispatch.py](dispatch.py) | Starts each job of `queue.json` in T3 when its base is ready and the quota check allows it. It starts no job twice, and tells the lead of a start that T3 does not confirm |
| [brief.py](brief.py) | Prints a brief as a worker gets it: the task, the command of the hand-over with these settings, and `briefs/rules.md` |
| [handover.py](handover.py) | Joins the base, runs the required checks, pushes, opens the pull request and tells the lead. With `--join FOLDER` it does the first three for the merge queue |
| [busy-folder.py](busy-folder.py) | Names the thread of this project that still works in a folder |
| [own_repository.py](own_repository.py) | Tells a folder of the project from a folder of another repository, and an `origin` that is `repository` from one that leads elsewhere. A program asks it before it joins, checks or pushes in a folder |
| [receive-dot.py](receive-dot.py) | Puts a delivery of Dot on its own branch when it is exactly what Dot tested. It runs none of it |
| [done.sh](done.sh), [last.sh](last.sh) | Print the last answers of the threads that a file names |

What holds a start back: a file `PAUSE`, a base that starts with `HOLD` (write `HOLD: the reason. NEXT: the next step`) or is not ready, a subscription at its reserve, another job marked `cargo`, and for such a job less free disk than the limit in [disk.py](../disk.py), 50 GiB. Below that the build queue starts nothing either, what runs goes on, and the watcher tells the lead once to ask the user by the inbox about the list of the [garbage collector](#garbage-collector). No number of workers holds a start back.

`num` in `queue.json` is a number without a zero in front, as text or not. Any other one ends the round before a start.

[job_rows.py](job_rows.py) reads the queue for every program. [state_owner.py](state_owner.py) says whose state a folder holds: a project of the kit has `owner.json` there, and no program of another project reads, writes or stops anything in it.

`handover.py` refuses a folder that does not belong to the repository of `checkout`, or whose `origin` leads elsewhere, before it fetches and again before it pushes. It is done only when GitHub shows the pull request with the repository, the base, the branch and the commit that it pushed.

`receive-dot.py` keeps a delivery as its receipt, whole or not at all. When a run ended before its receipt, the next one names the commands that remove what it left.

## Settings

| Key | Used for |
| --- | --- |
| `order` and `folders` under `[dot]` | The page that Dot reads, and the folders where its files arrive |
| `folder` under `[paths]` | What was told (`dot-seen.json`, replaced as a whole through `dot-seen.json.new`), the heartbeat (`dot-round`) and the lock |
| `folder` under `[lead]` | `rounds/PID.txt`, one file for each live program, and `read.json`, the texts as the orchestrator last read them |
| `checkout` | The checkout of the project: its threads in T3, its repository and its branches |
| `repository` | The repository on GitHub, as `owner/name` |
| `word` under `[threads]` | The word before the number in the title of each job |
| `gauge` under `[threads]` | The command that says who builds, which model at what effort does each kind of work, and the state of both subscriptions: `delegation/fuel.py --json` with `--folder` and the checkout |
| `goal`, `checks_lock`, `dot_inbox`, `worktrees` and, if refusals are logged, `refusals` under `[paths]` | The page of the lead, the lock of the checks, the deliveries and the worktrees |
| `work` and, if there is one, `release` under `[train]` | The branch that work goes into, and the one that nobody pushes to |
| `join`, `check`, `private` and, if there is one, `private_words` under `[handover]` | The commands that join and check a branch in its own folder, the pattern of what may not leave this machine, and a file with more words, one in each line. That file never lies in the repository. [project-check.py](project-check.py) makes a check out of any command. The last line of a green check is `REQUIRED CHECKS GREEN` and the full commit |
| `[handover.statements]`, may be absent | `command` compares published statements again when the join says `STALE RECORD`; `file` is the only file that it may change |
| `[[lead.children]]`, may be absent | The commands that start the programs. `rounds.py` also names a program from their folders that reads no request |

A missing or wrong key is refused by its name. The tables except `[handover]` also hold keys of other programs, so an unknown key is no fault there. A folder or file must stand with its full path, else two projects could share one. `--settings` may stand in a call only once.

Each project has its own settings file, and in it its own folders. This holds for the folders of Dot too: a second project with Dot needs its own folder for deliveries, not the Downloads that another project reads. Both watchers would tell each file in a shared folder. Two folders of one project that have the same name are refused, because the line for the orchestrator could not tell them apart.

## The record of what was told

When `dot-seen.json` is missing, as at the first start, the watcher prints `ALREADY SEEN` with the files that count as told from then on, and ends. Look at each of them, then start it again. When the record is damaged, the watcher names it and ends. It changes nothing.

## Settings of the watcher

| Key | Used for |
| --- | --- |
| `repository`, `checkout` | Which pull requests and runs GitHub is asked for, and the folder by which T3 knows the project |
| `word` under `[threads]` | The word before the number in the titles of the threads, such as `Task` in `Task 12: a title` |
| `folder`, `goal` under `[paths]` | What was told (`watch-place.json`), what was held back and why (`watch-quiet.log`), the steps of `--after` (`watch-steps.json`), the lock (`watch.lock`); the log with the `NEEDS LEAD` lines |
| `folder`, `home`, `closed`, `closed_for_work` under `[lead]` | `rounds/PID.txt`, the folder that holds `.codex`, and the two files that close the build queue until somebody removes them. The last may be absent: then it is `CLOSED-FOR-WORK` beside the other. `CLOSED-FOR-MEMORY` opens by itself, so the watcher does not tell it |

A project may lack each of these. Then the watcher does not look for it:

| Table | Used for |
| --- | --- |
| `[[lead.children]]` | A dispatcher, merge queue or `hosted.py run` that is named here and does not run is a problem. A project with `[hosted]` must name `hosted.py run` here. An event gives the command of the merge queue with `approve` while `grants.md` allows merges, else it says to ask by the inbox, as "Merges" in [the rules](../orchestrator/rules.md#limits) says. With a dispatcher its `queue.json` must exist, else no session is archived |
| `[train]` with `work` and perhaps `release` | A merge into `work` is quiet when no step waits for it. After one into `release` the step is to take it back |
| `[machines]` with `workflow` | The workflow runs |
| `[[programs]]` with the name `memory alarm` and its `mark` | The alarm of the machine must be alive |

It also calls the [health check](../pulse/README.md) with the same settings. That no thread runs, or that it finds a component EMPTY, goes out below the next event. Alone it wakes the orchestrator only after 30 minutes without a break, and restarts do not begin them anew.

A finished worker with a pull request gets one event. The watcher reads the GitHub URL and head from the log line or worker report. A bare PR number uses the project repository. The watcher compares the reported head with the newest head before reading checks.

- A green event says `checks green` and gives the commit. Replace `THREAD` in the suggested approval with the review thread ID or `"lead read it"`.
- Running checks hold only this event. After 30 minutes one event names the checks still running, and their end is told too, also when GitHub did not answer in between. A pull request that is closed or merged while they run ends the wait. A restart keeps the original deadline.
- When the thread of the hand-over runs again, the event waits until it ends. A newer hand-over of the same job, in the form that `handover.py` writes, replaces it. So does a line that begins with the same pull request and `ready`, such as `PR #7 is ready.`, without a commit. Questions are never held.
- A red event starts with `Checks red`, names the checks and says which thread should repair them. For failed jobs the watcher includes the command and the first diagnostic. A stale report says `head is not the newest`. With no answer from GitHub, or a report that names no commit, the watcher says `checks unknown` at once.

## A second project

Each orchestrator starts its own watcher with the settings file of its project. Lock, place, log of what is quiet and list of programs lie in the folders that this file names, so two settings files must never name the same folder.

```sh
python3 -B CHECKOUT/loop/stream.py --settings FILE --once
```

The folders `paths.folder` and `lead.folder` and the file `paths.goal` must exist. At the first start the lines in the log and the workflow runs count as told; this is kept before the first look, so what comes later is new even when the watcher is killed. Threads with the word and a number that ended before are told once.

## Where it lies

The checkout must stay on a branch that has this folder. Without it Python says that it cannot open the file, and ends with code 2. A program that runs already goes on.

Each program holds the file `factory-lock` in the git folder of the checkout, shared, until it ends. An update takes that file alone. So it never moves the checkout under a live program, and a program that starts meanwhile is refused.

The programs must lie in folders without a space in the name: `rounds.py` reads the list of processes word by word.

When the session that started a program is gone, also after a hard kill, the program ends after the round it is in and says so in its log; one that began with process 1 as its parent, as with launchd, or that lost its session in the first moment, while Python still loaded, goes on.

### New code on disk

Between two rounds, about once a minute, each program compares its code with the disk: its script and each file of this checkout that an `import` in them can load, also later. Only the content counts. When it differs, the program becomes the same command again. The process, its number and the background task stay, and a request to stop outlives it. Before that, all of this holds:

- Two looks see the same code. Git and an update do not work on this checkout.
- A trial in a fresh process can load the code with these settings, and passes the checks that the program does before it begins (`may_start`). It does not run a round.
- Nobody asked the program to stop, and Finish did not close the project.
- The last step before the change looks once more: the code is still that of the trial, and no move runs.

The program holds `factory-lock` all the time, so no update comes in between. A merge by hand or by `land.py` takes no lock that would stop it: one that begins while Python loads the new files can end the program.

What the program cannot do it writes once into the log, as a `NEEDS LEAD` line, and works on with the old code. After two starts in a row that did not bring it to the code on disk, it stops trying. `rounds.py` says for each program:

| Word | Meaning |
| --- | --- |
| `current` | It runs the code on disk |
| `old, restarts by itself` | It waits for a pause, for Git, or for the next look |
| `old and cannot: WHY` | It works on with the old code. Once WHY is settled it goes over by itself, except after two starts that did not help |
| `unknown` | It started before programs noted their code. Only a stop and a start help |

A program that still lies elsewhere imports [rounds.py](rounds.py) from here, so that all share one lock, one list and one stop.

## Merge queue

| Program | What it does |
| --- | --- |
| [merge-when-green.py](merge-when-green.py) | Merges what the orchestrator approved at one exact commit into one base, once every check is green. Those ready for `work` merge as one tested batch (`train`), except changes to check files. After a failed batch without a clear culprit, each goes alone. It joins the base into an approved branch that conflicts after a merge, and tidies up what a merged branch leaves |
| [red_runs.py](red_runs.py) | Says why a workflow run is red. Repeats it once when only a time limit or a refused download stopped it |
| [tidy.py](tidy.py) | Removes the folder of a merged pull request and its branch on GitHub, and settles its thread. Uncommitted or unmerged work stays, and so does the local branch |
| [join-push.sh](join-push.sh) | Joins the base into one branch, checks it and pushes. It calls `handover.py` in this folder |

```sh
python3 -B CHECKOUT/loop/merge-when-green.py --settings FILE approve PR COMMIT --reviewer THREAD
python3 -B CHECKOUT/loop/merge-when-green.py --settings FILE run
```

`approve` refuses a pull request that changes a file of the checks, until you add `--read-checks`. It refuses one from a fork. It refuses all while `grants.md` allows no merges, and in the state of another project. `dry` prints what `run` would do now, and behind the verdict of a pull request that cannot join a batch it says why.

### What it merges

Give `--reviewer` the review thread ID or the quoted words `"lead read it"`. Without a reviewer no new approval is written. An approval records the reviewer alongside the repository, base and commit. Earlier approvals still work. Another base or another head ends it, with one line for the orchestrator. It does not come back: approve again. All three are compared before each join, before a pushed join is taken over after a crash, before each merge and before anything is tidied up.

An approved draft keeps its approval and waits. The program joins, starts and merges nothing for it, tells the orchestrator once, and goes on by itself when it is ready for review. When a member of a batch becomes a draft, a workflow run that has begun still ends. Then the batch ends, and the others get a new one. `approve` on a draft says that it is one.

After `rounds.py stop` no new join begins, also within a round. The next start does the joins that are left.

On the work branch, a project with `train.digests`, `handover.join` and `handover.statements` also groups conflicts confined to the listed digests. The join command runs once per head in approval order in a temporary worktree. Its last argument is the incoming commit. The comparison runs once at the end and writes only the configured statement file. A conflict elsewhere leaves the pull request out and names the file. A red run sends the members through one at a time. Worker branches stay unchanged during the group check.

Directly before a merge it looks once more at the base, the head and the required checks, for a batch at those of each member. When no check on GitHub covers the head, `check` under `[handover]` must be green on the result.

One gap is left. GitHub refuses a merge when the head is another one, but it cannot be told which base is meant. A base that somebody changes between the last look and the merge, less than a second, is seen only afterwards. So the program looks after each merge whether the commit lies in the approved base. If not, it writes `merge-halt.txt`, tells the orchestrator, and joins and merges nothing until you call `go-on`. It does not take the merge back. When GitHub names the right base but the branch does not show the merge, it waits five minutes before it stops.

`MERGED` in a line means that GitHub says so. A member whose commit is in the base while its pull request stays open is named after five minutes, and nothing of it is removed.

### Where it writes

It starts only when `origin` of `checkout` is `repository` on github.com, for a fetch and for a push. It asks this again in the folder that acts, before each fetch, push and deletion of a branch. The forms with SSH, with HTTPS and with or without `.git` are the same address. Each call of `git` and `gh` names the folder or the repository of the settings.

Before a join and before it removes a folder it asks Git whether that folder is a worktree of `checkout`. A folder of another repository stays as it is, and one line says so. A branch from a fork is never joined or tidied away.

A merged folder goes only when nothing in it can be lost. It stays, with one line, when at any depth it holds a repository, a worktree of a repository elsewhere, uncommitted files, or a commit that no branch or tag has. A clean worktree inside it goes too when its repository is `checkout` or lies in `build/` of `checkout`. A branch on GitHub is deleted only at the commit that was judged.

An ignored file keeps the folder too, unless it is known build output, such as `node_modules`, `target`, `.venv`, `.lake/build` and `.lake/config`. A project names more such folders under `[tidy]`, for example `disposable = ["build"]`. Each is a folder from the top of the worktree: `build` is not `src/build`. Everything that Git ignores below it is deleted with the worktree. An untracked or changed file, a repository and an unsaved commit in it still keep the folder, and a worktree inside it is judged without this list. An empty entry, `.`, a full path and one with `..` are refused.

The local branch is always kept, and the line names it: `Kept here: the branch NAME`. Another program may add a worktree on it at any moment, and Git has no lock that covers that and a deletion. Delete such branches yourself when nothing else runs in `checkout`.

### After a crash

A line may come twice, but none is lost. A join that was pushed is found again by the head of its branch. A workflow run is asked for once for a commit and found again by the number of its request. The program asks for it by its number first, also after its end. It is never asked for again by itself: see [A start without an answer](#a-start-without-an-answer). The failed jobs of a run are repeated once for each run and attempt. A program that starts while `merge-halt.txt` exists says so.

| Key | Used for |
| --- | --- |
| `repository` and `checkout` | OWNER/NAME on GitHub, and a clone of it where Git knows `user.name` and `user.email` |
| `folder`, `goal` and `worktrees` under `[paths]` | Approvals, state and lock; the page where it tells the orchestrator; the folders of the branches |
| `work` and, if there is one, `release` under `[train]` | The branches it may merge into. It never deletes them, nor the default branch |
| `always` under `[train]` | The checks on GitHub that every pull request needs |
| `check_files` under `[train]` | A pattern of the files that decide what the checks do |
| `digests` under `[train]`, may be absent | The files that a join may write anew |
| `[handover]`, may be absent | `check` runs on what a merge would give. Its last line is `REQUIRED CHECKS GREEN COMMIT` |
| `[machines]`, may be absent | The long workflow runs: `workflow`, `title`, and under `needs` the suites of each base. `title` is the form of the name of a run, with groups for the suite and the commit, and it must allow the request at the end: `'NAME (\S+) ([0-9a-f]{40})(?: \S+)?'`. The program refuses another one when it starts |
| `[red_runs]`, may be absent | `summaries` are checks that only repeat others. `missing_build` finds a missing build in a log |
| `[tidy]`, may be absent | `disposable` lists folders from the top of a worktree whose ignored files may go with it after a merge |

A project with one branch and one check needs only this:

```toml
repository = "OWNER/NAME"
checkout = "/FULL/PATH/checkout"
[lead]
folder = "/FULL/PATH/lead"
[paths]
folder = "/FULL/PATH/state"
goal = "/FULL/PATH/goal.md"
worktrees = "/FULL/PATH/trees"
[train]
work = "BRANCH"
always = ["NAME OF THE CHECK"]
check_files = '\.github/.*'
```

Without `always` it needs `check` under `[handover]`, since something must test a merge.

[merge_faults.py](merge_faults.py) is a mutation test. It plants listed faults in a copy, one at a time, and names the test that catches each.

## Garbage collector

[garbage.py](garbage.py) lists the worktrees that one project left behind, and removes those of merged pull requests.

```sh
python3 -B CHECKOUT/loop/garbage.py --settings FILE
python3 -B CHECKOUT/loop/garbage.py --settings FILE yes CODE
```

Without a word it only lists: size and place of each worktree, and why it is garbage or why it stays. Below stand the totals and a code. Nothing is removed before the user has seen the list and said yes: `yes CODE` keeps that. Another `[tidy]` has another code and needs a new yes.

A worktree goes when its branch is that of a merged pull request of this repository, not of a fork, into `work` or `release`, and its commit is exactly the head of that request. This also finds what the merge queue left: a request that was merged inside another one, or a folder that had to stay then. GitHub is asked for the newest 1000 merged requests, so the worktree of an older one stays.

These stay:

- **Without a merged pull request**, or at another commit. The list says "no merged pull request", and a person decides.
- **Work that is nowhere else:** an uncommitted file, an ignored file that is no known build output, a file whose changes git was told to hide, a merge, rebase or cherry-pick that is not finished.
- **What somebody still needs:** a worktree that is locked or that the factory runs from, one that an open pull request has, and one whose thread works, is pinned, is snoozed or is not settled. A thread in a folder below counts too.
- **What is not clear:** a worktree outside `worktrees`, with another worktree or repository inside, or whose branch is checked out in a second folder, the main checkout too. One with missing files, after a removal that broke off: a person looks at it.
- Every branch and every thread, here and on GitHub.

It has no schedule of its own. The [cost report](../machine/README.md#what-a-merged-pull-request-costs) of each morning calls it as its last step, for each project, and not after a report that failed. It gives one line: what went, how much room that made at most, and what could not go. Before a yes it looks at no worktree.

Directly before each removal it looks at git, T3 and GitHub again. An answer that is not whole removes nothing. What changes in the moment between that look and the removal by git can still be lost when git ignores the file. A commit that only the log of the worktree still knows, as after an amend or on a detached HEAD, is not seen as work. Git deletes it some time later.

It uses the same settings as the merge queue. The yes lies in `garbage.json`, in `folder` under `[paths]`. T3 Code can remove worktrees too, in Settings under Worktrees. Leave that off: it does not ask which ignored files are build output.

The sessions of Codex are not removed. The list ends with how many are older than 30 days.

## Long checks

| Program | What it does |
| --- | --- |
| [hosted.py](hosted.py) | Takes a request for a long check, starts it on GitHub-hosted runners when there is room, judges each part and brings the result to whoever asked |
| [runners.py](runners.py) | The rules for sharing those runners between the listed projects. A module, no command |

```sh
python3 -B CHECKOUT/loop/hosted.py --settings FILE ask COMMIT SUITE FOR
python3 -B CHECKOUT/loop/hosted.py --settings FILE run
python3 -B CHECKOUT/loop/hosted.py --settings FILE status
```

### Ask

- `COMMIT` is the full id with 40 digits. It must be on a branch of the repository.
- `SUITE` is a name under `[hosted.suites]`.
- `FOR` is `lead`, `WORD-NUMBER` or `ticket-NUMBER`. WORD is `word` under `[threads]`, in small letters. A number alone is refused, because threads and tickets can have the same number.
- `--critical` goes before everything else of this project that waits.
- `--read PATCHSHA256` is needed for a commit that is only on a branch `dot/...`. It says: I read exactly this patch.

The result begins with HOSTED, in `inbox/NUMBER.md` in the folder of the state. For `lead` it is a line on the page `goal`. It wakes nobody: look there before you end. Only PASSED is a pass: exactly the parts of the suite ran, and each is green. FAILED names the reason. Up to five indented lines of 200 characters each show the failed command and its output. When the reader finds no reason, it labels the last lines of output. A commit and suite that passed before is answered at once, as long as the name, the workflow, its branch and the number of parts are the same in the settings. The same is compared when the result is handed out: a pass of a suite that changed since is not told, and the run is asked for again. `run` reads the settings when it starts, so restart it after a change. The text of the workflow is not compared. A failed one runs again when you ask again.

The log of a public repository is public. Never ask for a check that shows an unpublished finding.

Dot asks with a file `run-TICKET.json` in its folder, with exactly `ticket`, `suite` and either `commit` or `patchSha256`. It starts nothing: the orchestrator reads the patch and asks. The answer is `dot-result-TICKET-RUN.md` in the same folder, or `-not-started`.

### Shared runners

GitHub limits by account how many jobs run at the same time. So all listed projects with the same owner share one number. The list is that of the [machine](../ROADMAP.md): `~/.config/shoestring/machine.toml`, or the file in the variable `FACTORY_MACHINE`.

```toml
[github]
machines = 20

[[projects]]
name = "NAME"
settings = "/FULL/PATH/factory.toml"
```

- `machines` is the number of jobs that the plan of the account runs at the same time. Without the table it is 20.
- `first = "NAME"` above the tables names one project that goes first. It keeps free what it waits for now, and the others use the rest. So the others wait as long as it always has work. Nothing that runs is stopped.
- Directly before each start the program asks GitHub what runs and waits in every listed project of that owner. All jobs count: long checks, whoever started them, and the ordinary checks of pull requests. A project without long checks counts too. A job that waits for a person holds no runner.
- A long check starts when all its parts fit into what is free at that moment, less one runner for ordinary checks. So long checks take at most 19 of 20. A run that has begun counts with its jobs that have not ended, as soon as GitHub lists all its parts. The names of the parts say how many there are. Until then, and when GitHub gives no usable answer, it counts with the number under `suites`, and with all runners when the settings do not name its suite.
- One project counts and starts at a time. The lock for it is `github.lock` beside the list. Never delete that file: a new one would be a second lock.
- When an answer of GitHub is missing, or has fewer rows than GitHub itself names, nothing starts in that round.
- A start that GitHub does not show yet counts until its run ended.
- A project whose settings or repository are gone counts with its last known runs, its long checks with the number under `suites`, or with all runners when none are known. The program says who does not answer, and tells the orchestrator after ten times in a row. The merge queue does so too.
- After the project named with `first`, the one goes first whose last run is the longest ago. A run that fits may pass one that waits for room, as long as enough runners stay free for that one. Nothing passes a critical run of the same project.
- `runs_at_once` says how many long checks a project may have at the same time, and 1 without it. It includes runs of the merge queue.
- The merge queue starts the runs of its batches itself. They wait for room in the same way, obey `runs_at_once`, and go before the requests of their project. Failed jobs that run again wait like a start. On a machine without a list only `runs_at_once` holds them back.
- `run` refuses a project that is not in the list, because the others could not see its runs.

The count has two limits. Jobs that begin after it are not in it, and neither is a project that is taken out of the list while it runs. Then GitHub lets some jobs wait, and nothing else happens.

`hosted.py --settings FILE status` prints how many runners are in use, what this project waits for, and how long the ordinary checks of all these projects waited for a runner since midnight: median and longest.

### A start without an answer

Each start has a correlation ID, its request number. The program writes it down before the start, and GitHub shows it at the end of the name of the run. A run is found by that number and by nothing else.

When the answer of GitHub is lost, nobody knows whether the run exists. So the request stays open, keeps its runners and is looked for in each round, on all pages. After ten rounds the orchestrator gets one line. It is never started again by itself. When GitHub clearly refuses a start, the request ends as refused.

After that line, look for the number among the runs of the workflow on GitHub. When it is there, do nothing. When it is surely not there:

1. End the programs of the project with `rounds.py --settings FILE stop`.
2. Take the entry with this number out of `hosted-queue.json`, or for the merge queue out of `requests` in `train.json`.
3. Start the programs again, and ask again.

### Private repositories

Long checks run on GitHub only for a public repository, because GitHub charges for the runners of a private one. A request for a private one is refused. The program asks directly before each start, and so does the merge queue, also without a list. The workflow asks once more: none of its jobs runs in a private repository. A private project has no `[hosted]` and no `[machines]`.

### Settings

| Key | Used for |
| --- | --- |
| `repository`, and `workflow` under `[machines]` | OWNER/NAME on GitHub, and the file of the long checks |
| `[hosted]`, may be absent | `name` stands before each title and result file. `suites` gives the jobs of each suite, the most urgent first. `runs_at_once` may be absent, and so may `ref`, the branch that the workflow starts from. Without the table the project has no long checks |
| `work` and, if there is one, `release` under `[train]` | Without `ref` the workflow starts from `release`, else from `work` |
| `folder` and `goal` under `[paths]` | Requests, results, locks and `inbox`; the page where it tells the orchestrator |
| `word` under `[threads]` | The word before a number in the titles of the threads |
| `folder` under `[lead]` | `rounds/PID.txt`, by which `rounds.py stop` reaches `run` |
| `[dot]`, may be absent | `order` lies in the folder of Dot. It then needs `dot_inbox` under `[paths]`, the patches that you received |

### What the workflow must do

Copy [long-checks.yml](long-checks.yml), and change each line with CHANGE.

- It is on the branch it starts from, and takes `commit`, `suite` and `request`. Its `run-name` is `NAME SUITE COMMIT REQUEST`.
- Each job has `if: github.event.repository.private == false`.
- The job of a part has the name `SUITE PART of PARTS`. No other job has a name of that form. By these names the count knows that all parts are listed, so all jobs that can run beside the parts must start no later than they do. What starts after the parts may use at most one runner at a time, all later jobs together, because the count has dropped by then. When all listed jobs of a run have ended and the run has not, it counts with the number under `suites` again.
- Each part uploads `NAME-SUITE-PART-of-PARTS` with one file `result.json`: `commit`, `suite`, `part`, `parts`, `minutes`, `peakMemoryMiB` and `commands`, each with `command`, `exitCode` and `minutes`. `suites` must give the same number of parts, else every run is judged as failed.
- A part ends within 90 minutes.
- With `runs_at_once` above 1 its runs do not wait for each other: only two runs of the same suite and commit share a `concurrency` group. Else a run holds runners here while it waits at GitHub, where a critical one cannot pass it.

`rounds.py stop` ends `run` after its round. A restart finds every run again.

[hosted_faults.py](hosted_faults.py) is a mutation test. It plants listed faults in a copy, one at a time, and names the test that catches each.

## Tests

`python3 -m unittest discover -s loop` works in a temporary folder with test doubles for the other three programs, without a network.

Use [safe_write.py](../safe_write.py) for state. Choose `replace` for a whole file, `change` for a read and update under one lock, or `append` for a line. [The write check](../direct_writes.py) requires a reason on the same line for exceptions such as a lock or a child’s log (`# direct write: REASON`).

For a new program with state, use [stops.py](../stops.py) to test recovery after each write and [TwoProjects](../stand_in.py) to test two projects at once.
