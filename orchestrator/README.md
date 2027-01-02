# One orchestrator for one repository

An orchestrator is one session that leads the work on one repository. Several can lead on one Mac at the same time, each with its own repository. They share the programs in this checkout, the build queue, the memory alarm and the gauges.

Shoestring begins general and becomes yours. What you correct once stays corrected, as a check in your project or as a [rule of your own](improve.md#own-rules) that no update touches.

`FACTORY` is the folder of this checkout, `CHECKOUT` the folder of your repository.

## Start

1. Open a session with `cd FACTORY && codex` or `cd FACTORY && claude`. Say “start”, the first time and each later time. For Codex, follow [Supervised Codex](#supervised-codex) below. Trust the folder when Claude asks, otherwise its limits for long commands do not count.
2. On a new Mac it leads you through [setup](../setup.md) and then asks for your first repository. Later it shows the projects of this Mac: choose one, or name one more repository. When the memory alarm does not run, for example after a restart of the Mac, it starts it.
3. For a new project it runs `git fetch origin`, looks for the test command and proposes it. That makes a private folder `~/.shoestring/NAME` and changes nothing in the repository. Then it asks three questions: what comes first, what nobody may read or change, such as customer data, payments and live systems, and whether it may merge.
4. The orchestrator checks that all is there, tells you what only you can do, and starts to work.

To see which version runs, read the first line of `python3 -B start.py`: the version alone means the unchanged release, and else it names the commit, what came after the release and whether you changed a tracked file.

In Claude Code, `start.py` says when your phone may not reach the session: [Remote Control](https://code.claude.com/docs/en/remote-control) stores its conversation on the servers of Anthropic, so turning it on is your choice, and the factory never does it by itself. The line can be a false alarm, for example with a Claude Code older than 2.1.199, and `/remote-control` in a connected session can disconnect it, so look in the Claude app first. `/config`, "Enable Remote Control for all sessions", connects every interactive session from then on.

Long checks run on GitHub's machines only for a public repository. Those of a private one run on this Mac, and only its ordinary checks of pull requests use the included minutes of your account.

One session leads one project. For a second project open a second session, also in FACTORY.

Setup runs once for each Mac, before the first project. It writes the build queue and your subscriptions into `~/.config/shoestring/`, and every project uses them. Without it no project can be added.

## Supervised Codex

Codex CLI 0.180.0-alpha.5.1 reached sign-in in an empty home. In a local test with scripted replies, `codex exec` returned a session ID for a two-second command. The run ended before the command wrote its file. The tool showed no lifetime guarantee. We saw no recurring scheduler. `codex queue` queues one message.

Keep the lead open. Run each START line in its own terminal in FACTORY. Report exits to the lead immediately, including each watcher event. The lead checks the running programs with `rounds.py` as described in [the rules](rules.md#start).

Set two reminders in your calendar for the times on the first lines of the hourly and daily prompt files. Ask the lead for the paths and times. At each reminder, tell the same session to read and run the corresponding prompt. Check both reminders in the calendar and remove both at Finish. If you need unattended work, use a Claude lead with background tasks and session scheduling.

## What belongs to a project

| In `~/.shoestring/NAME` | What it is |
| --- | --- |
| `owner.json` | The repository and the checkout to which the folder belongs. Every program looks at it before it reads, writes or stops anything, and refuses the folder of another project |
| `project.toml` | The settings. `check` under `[handover]` holds your command. [project-check.py](../loop/project-check.py) runs it and writes the line that a hand-over asks for, so your command needs no special last line |
| `private.txt` | Words that no commit and no pull request may hold, one in each line. It begins with your home folder, your user name, and your name and address in Git. Add the names of people and customers |
| `lead/`, `work/`, `goal.md` | The notes, the briefs with the queue, and the log |

If a listed project loses its folder, restore the whole folder at the original path. The settings and prompts contain absolute paths. For a prelisted checkout with no history, or an intentional empty start, run `python3 -B orchestrator/new-project.py CHECKOUT --fresh --check 'COMMAND'`. Existing folders stay intact.

The first nonempty T3 list with a single project ID sets `work/t3-project-id`. A mixed list or a different ID stops the operation. Check the checkout and the recorded thread IDs before resuming.

Each project check saves its output in `work/check-project-*.log`. A failed check prints the log path and up to three different failure lines: those in which unittest or pytest names a failed test, or without one the first lines with a word such as FAIL or ERROR. When the check is green, the pre-push hook of the project runs in the same temporary worktree, as Git runs it for a new branch. Without `work/check.patch` there is no such worktree, and the hook does not run. Nothing is pushed. A hook that refuses stops the start. A hook that holds only the command of the check does not run again.

The folder lies outside of every repository, also behind a link. No page or note in it may be a link out of it.

NAME is the folder name of the checkout. When another project has that name, the folder above goes in front of it (`beta/app` becomes `beta-app`), and when that is taken too, a number goes behind. A project that stands in the list already keeps the name that it has there, and only its state folder is called as here. `new-project.py` says the name before it makes anything. One repository has one project.

`~/.config/shoestring/machine.toml` lists the projects. Each program that changes it does so through [safe_write.py](../safe_write.py): one at a time, and the file is replaced as a whole.

## What you say

| You want | You say |
| --- | --- |
| New work | What must be true when it is done. The orchestrator splits it into jobs |
| To know how it goes | "Status" |
| To see what waits for you | "Inbox" |
| Merges without a question each time | Yes, when it asks at the start, or later "You may merge pull requests here". Before that it only prepares them |
| Something left alone | "Do not touch ..." |
| Something done differently in all projects | "From now on ..." |
| Fewer faults and chores | "Can we shift anything left?" |
| An end | "Finish" |

It comes to you by itself for money, publishing, live systems, a deletion of what it did not make, a change of direction, something that only your hands can do, and urgent damage. Once a day one session gives one report for all projects. All else is in `goal.md`: say "Status".

The lead writes what you allow into `grants.md`, and the merge program reads its line `merge`. An agent can change that file too. It is no lock on the Mac: workers run commands without asking, with your sign-ins. [SECURITY.md](../SECURITY.md) says what they can do and what holds them back.

## The inbox

The orchestrators (leads) of this Mac put their questions into one queue, [inbox.py](../inbox.py). Say "inbox" in any session and it shows the same list: damage first, then at most 7 questions, and since when the oldest waits. The same question comes once, and an answer is kept until its lead has acted on it, also when a session closes.

- The list shows for every question the project, what it is about, the question and the advice. All else stays with the project that asked. What may not stand in this list, a lead asks in its own chat only.
- A yes to merge, publish, release, pay, delete, write to a person outside, allow more or change the direction counts only when you type it in the chat of the lead that asked. The list names that chat. Elsewhere such a yes is kept as a comment.
- Say a plain yes. "Yes, but only after the tests" is kept as a comment, and the question stays open. What begins with "no" or "stop" is a no, in every chat.
- You can change your mind until the lead has acted. Whatever else you say after a yes, such as "wait", ends that yes, in every chat, and the lead asks you once more. A yes after a no does the same.
- Any session can pass on your answer to a choice inside what is allowed already, or your words about a thing to look at.
- "Let us discuss shop-12" is no answer. The question stays open.
- No answer grants nothing, and nothing happens at a date. An open question waits.

The record is `~/.config/shoestring/inbox.json`. No program that merges, publishes or pays reads it. An older `decisions.md` of a project is not read any more: its lead asks each open line again and then deletes the file.

## Stop, and go on later

Say "Finish". It also finishes by itself when the roadmap is empty or all that is left waits for you. The workers end, `finish-project.py` asks the programs of this project to end, and the last words are one prompt. After that nothing of this project uses your allowance. Other projects go on.

To go on, type `/clear` and paste that prompt, tomorrow or in a month. Or open a session in FACTORY and choose the project: `~/.shoestring/NAME/lead/continue.md` holds the prompt. When the prompt ends with "The user has decided:", write your decision behind it.

**When the session of the lead ends without "Finish"**, nobody tells you, and nothing that ended starts again by itself.

- Workers go on in T3 Code.
- With Claude, the programs are background tasks of the session and the reminders belong to it. Claude Code ends them when it exits. After a crash each ends by itself after its round, within seconds when it rests.
- With Codex, the programs run in your own terminals and go on until you close these.
- A dispatcher that goes on still starts jobs, and a merge program still merges what is approved. The watcher ends after one event.

Run `python3 -B start.py` in FACTORY. "working" means that at least one program runs, not that a lead is there: end the programs with the first step below. "stopped" says nothing about workers: look in T3 Code. Then choose the project in a new session.

When an orchestrator does not answer:

1. Run `python3 -B FACTORY/loop/rounds.py --settings ~/.shoestring/NAME/project.toml stop`. It asks the programs to end and cuts nothing off.
2. Stop the workers of this project in T3, and close the session.
3. Open a new session in FACTORY and choose the project.

## The files here

| File | What it does |
| --- | --- |
| [new-project.py](new-project.py) | Makes the settings, the notes and the prompts. A second run finishes what a broken one left, else it changes nothing |
| [check-project.py](check-project.py) | Says in plain lines whether an orchestrator can start, and runs the check of the project once, then its pre-push hook without a push |
| [list_of_projects.py](list_of_projects.py) | The entry of a project in the list of this Mac |
| [finish-project.py](finish-project.py) | Refuses while something is open, ends the programs, prints the prompt |
| [rules.md](rules.md) | The one source of the rules for each orchestrator |
| [improve.md](improve.md) | How a repeated fault becomes a check, and where your own rules go |
| [templates](templates) | The settings, notes and prompts of a new project |
