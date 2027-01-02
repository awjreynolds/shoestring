# Machine

Several projects, each with its own orchestrator, share the build slots of one Mac. The orchestrators never talk to each other. One job queue divides the slots. It needs Python 3.13, `git` and macOS.

| Program | What it does |
| --- | --- |
| `heavy.py COMMAND` | Waits for its turn, then runs the command in a slot with a memory limit |
| `capacity.py status` | Says who holds which slot, who waits and who borrows |
| `capacity.py first NAME` | Lets one project go before the others |
| `cost.py [DAYS]` | Prints what a merged pull request cost at list price, for each project. With `--morning` the [garbage collector](../loop/README.md#garbage-collector) runs after it |
| `watch-memory.py start` | Starts the memory alarm, one for the whole machine. Without it no job starts |

The memory rules, the alarm and the gate files hold for the whole machine. A share changes none of them.

## When a command starts, and what that risks

This is the admission control. A command starts when it is its turn, a slot is free, the free memory (`sysctl kern.memorystatus_level`) is 30% or more, and the disk has 50 GiB free. That number stands in [disk.py](../disk.py), for every program of the factory. Below it what runs goes on, and `status` says why nothing starts. Nothing is counted for what the new command or the running ones may still take. One command starts at each look of the alarm, every two to three seconds.

So memory sometimes runs short. Then these limits apply, in this order:

1. **Below 25%** the alarm writes the gate file `CLOSED-FOR-MEMORY`. Nothing new starts, and what runs goes on. The Mac can be slow for a while.
2. **The gate opens by itself** when each look of two minutes found 30% or more and all builds within their limit. A look without an answer, more than 30 seconds between two looks, or a new start of the alarm begins the two minutes anew. Nobody has to do anything.
3. **Above `job_gb`**, its memory limit, that one command ends.
4. **Below 15% every running command ends**, and each must be run again. What they had done since their start is lost, also for a long build that was nearly done. What is committed stays. With more slots more is lost at once.

`CLOSED-FOR-MEMORY` belongs to the alarm alone. Whoever wants the queue to stay closed writes `CLOSED` for danger or `CLOSED-FOR-WORK` for work, in the same folder. Only the user removes `CLOSED`, and the lead removes `CLOSED-FOR-WORK`.

## What the alarm tells about memory

None of this holds a command back or the alarm up, and nothing leaves the Mac. When its thread ends, the log says so once and the alarm goes on. Programs appear by name only, never a file or a window.

- **Traffic.** The line of each minute in `memory-alarm.log` gives the pages a second that went out (compressed or swapped), came back, and did both at once. Each is the highest 30 seconds that ended in that minute. `traffic unknown`: `vm_stat` gave too few answers for 30 seconds.
- **Notice.** When memory has held a command for ten minutes, with a free slot or behind the alarm's own gate, macOS shows one notice. It names the three largest programs that run in no slot, with their helpers. `status` shows it and the watcher wakes the lead once. It ends after 30 seconds in which memory held nobody, with a line in the log.
- **Growth.** A program that was at least 0.1 GB larger at each of six hourly looks in a row gets one line in the log, and the lead is woken once. A look without an answer, or a new start of the alarm, begins the six anew.

## How many slots

At most 10. A job gets 3 threads of Lean or 4 jobs of Cargo, so about four commands fill the fast cores. From the fifth on they share the cores, and each one takes longer. More slots let short commands pass beside long ones.

## Start on a new Mac

1. Copy [machine.toml](machine.toml) to `~/.config/shoestring/machine.toml`. It lies outside every checkout, so no push carries it. Without a `[[projects]]` table it is valid too: no project yet.
2. Set `folder`, `slots` (1 to 10) and `job_gb`, the memory that one job may hold in GB. Without `job_gb` it is 14. A new value holds for jobs that come after it.
3. `python3 machine/watch-memory.py start`. The alarm closes the queue below 25% free memory, or when all build processes together hold more than 24 GB or `job_gb` + 10, whichever is more. It reads `job_gb` when it starts: after a change of `job_gb`, end the alarm and start it again. After a restart of the Mac, start it again too.

## A share

A share is a fair share, not a guarantee or a limit.

- What a project does not use, the others may borrow.
- Waiting projects below their share go before the others, the oldest job first. [Priority](#one-project-goes-first) changes this order. There is no preemption, so behind long jobs this can take hours.
- Inside a project the folders named in the file `FIRST` go first, then the oldest job.
- A share can be 0, for example when there are more projects than slots. All projects with share 0 together then count as one project with a share of 1: their oldest job takes its turn by age. This prevents starvation, and a project with a share can have one slot less for the length of one job. To avoid that, let the shares together stay one below the slots.
- The program finds the project from the folder of the call. A worktree belongs to its checkout. Nobody states a project. When git gives no answer three times, the job counts as of no project, and the queue says so.
- All folders of no listed project together get one slot, when no project waits. The queue says so in one line.

Each new line in `finished.log` gives the local date and time, exit code, peak memory, seconds the job ran and waited for a slot, the commit at launch (`unknown` outside Git), folder and command. Old lines stay in place.

## When a slot is free

A slot belongs to the work, not to the program that started it. `keeper.py` holds the slot before it starts the command, and until the last process of the command has ended, also when somebody kills `heavy.py`. Such a job goes on, and `status` names its processes. The keeper checks both memory limits once a second until the last process has ended, so they hold for it too. When somebody ends the keeper, the queue stops the command; nothing then reserves its process id, so a new process that got the same id in that moment could be hit. Only when neither of the two lives any more can a process of a job run without a slot. A command that ends and leaves a process running keeps its slot in the same way, and the queue says so. A stopped process holds it too. Only the two memory limits end these processes for you. A process that starts a process group of its own, as a daemon does, no longer counts. With fewer slots in the settings, the jobs in the higher ones still count.

## One project goes first

This is priority without preemption.

- `python3 machine/capacity.py first NAME`: this project goes first
- `python3 machine/capacity.py first --none`: the shares alone decide again

- While the first project has a waiting job, it gets each free slot, also above its share. Each other project that waits keeps one slot, so that work that is nearly done can end. All others with share 0 keep one together.
- What the first project does not use, the others use by their shares. No slot stands idle for it.
- It counts from the next free slot on.
- The command changes one line of the settings, `first = "NAME"`. Another program reads it with `shares.first(shares.named([]))`: its table of the list, or `None`.

## Add a project

1. Add a `[[projects]]` table: `name`, `checkout`, `slots`, and `settings`, the full path of the settings file of the project. The number of projects has no limit.
2. Lower other shares until the sum fits the slots. A wrong file is refused with the reason.

A wrong value in one entry is a fault of that project only, and the status shows it as a warning. A wrong `slots` counts as 0. Without a valid `name` and `checkout`, its jobs count as jobs of no project. Two equal names or checkouts, or shares above the slots, make the whole file wrong.

Waiting jobs read the file again each second, so nothing is restarted. While the file is wrong, running jobs go on and nothing new starts. Never change `folder` while a job runs or waits: two folders are two queues.

This is the one list of projects. A project stays in it after its end, with share 0. The list does not say which project works. Other programs read it with `shares.projects(shares.named([]))`. A missing or wrong path in `settings` is a `fault` of that project alone. The queue goes on.

## GitHub-hosted runners

The table `[github]` with `machines`, the limit of concurrent jobs for the account, belongs to another program. The queue does not use it. A wrong value is a warning in the status and stops no build.

## Look

- `python3 machine/capacity.py status`: at most 12 lines
- `python3 machine/capacity.py status --json`: the same facts for a program

## What a merged pull request costs

- `python3 -B machine/cost.py`: the last 7 kept days
- `python3 -B machine/cost.py 1`: only yesterday
- `python3 -B machine/cost.py --morning SETTINGS`: once a day for all projects together, and first what the [inbox](../orchestrator/README.md#the-inbox) holds: open questions and the age of the oldest, in discussion, held back, yesterday's answers, and those that no session has read. What cannot be read is `unknown`, never 0

- For each day and for all days it gives the average list price of a merged pull request: Claude, Codex, both, and the part that went into running the factory. Days are whole days of UTC. A day without a merge has no average. Its cost still counts in "all days".
- **Each day is counted once.** The result stays in `cost-days.jsonl` in the folder of the queue, and a report adds up what stands there. Later prices, moved files or deleted logs do not change a kept day.
- **No history.** The first run counts yesterday. A later run counts the whole days since the last one. Nothing before the first kept day is counted, also not for a project that comes into the list later.
- **A project without an answer** has no row for that day, and the report says why: it is broken, or GitHub gave no whole answer. The next run tries that day again for this project only. While the settings of one project cannot be read, the sessions of no project wait too.
- **"no data"** means that no record exists for that day. A zero is `0`. A review whose first line is not `VERDICT: 2 faults` or `VERDICT: no faults` is not counted. The report says below the table how many there are and names up to three. A repeated review, `NUMBER-review-2.md`, counts as one more by the same rule.
- **Too much in no project:** when more than a tenth of the dollars of a day is in no project, a line above the tables names the day, the dollars and the share. That happens when a folder of worktrees or a repository gets a new name, and also when a project that is not in the list works much.
- **Each session has a row too**, in `session-days.jsonl` beside it, one line for each day and project: the session, the number of its job, vendor, model, effort, tokens by kind, first and last time. It holds no text and no path. The number of the job comes from the name of the branch on which the session began, by `branch` under `[merge]` in the settings of the project. Nothing adds these rows up yet. They are kept because a later release shall say what each line of a goal cost, and by then the sessions are gone. A line that is wrong stops no report: the day is counted again. A step whose count of tokens makes no sense is in no number, here and in the dollars, and the report names up to three of such sessions and counts the others.
- **A file of kept days that cannot be read** is refused with its name and the line. Repair that line by hand. No program changes it.
- **Running the factory** is each session of the project outside a worktree: the orchestrator and its helpers.
- **Which project:** a session in a worktree belongs to the project of the worktree. An orchestrator belongs to the project whose programs it started with `--settings`, also when it sits in the factory's folder. What fits no project, or two, stands below the table with its dollars.
- **Quality:** "3 of 5" are reviews that found faults, from the line `VERDICT:` at the top of each `NUMBER-review.md` in the folder of the jobs. The approvals are those that the merge queue ended for a red check, from the log. "(2d)" says that only two of the days have a record.
- `>` marks an average that is too low, because a model has no price in [prices.toml](../delegation/prices.toml). The line below names it.
- With `--morning` the first call of a day, in local time, prints the report. A later one says in one line who showed it and when. The mark lies in the folder of the queue. A call that failed leaves none. SETTINGS is the settings file of the project that asks. After the report the garbage collector removes, in each project, the worktrees that the user agreed to. That can need minutes.

## Not covered

- **A second home folder of Claude or Codex**, as a second subscription can have, is not in the cost report. Nor are sessions of another machine.
- **A project that is out of the list** is not shown. Its kept days stay in the file.
- **A day that waits for weeks** is counted from the session files that are left by then. When some were deleted meanwhile, its cost is too low.
- **A fork of a Codex session** counts only its own rows, when it says where they begin. Those of subagents do. A fork that does not say it is named in the report, because the history of its parent may count twice.
- **A failed long run on the release branch** is not in the approvals that ended red. The merge queue writes the same words when that run is missing.
- **Codex older than a week** is compressed. Reading it needs the program `zstd`. Without it the report names these sessions.
- **Workers have no limit here.** The quota check alone decides who may start.
- **The weekly quota has no share.** One project can use it up for all.
- **A clock that jumps back** breaks the order of arrival: after a jump of a day, jobs that wait since before it stand behind new ones for a day.
- **A stream of one kind can pass others without end.** While jobs of listed projects always wait, a job of no project does not start. While jobs named in `FIRST` always wait, other jobs of the same project do not start.

## Tests

`test_sharing.py` lets three projects compete with short jobs in a private folder, also while one of them starts and stops going first. No test touches the real queue or the real alarm. Only the tests set the variable `FACTORY_MACHINE`, which names another settings file.
