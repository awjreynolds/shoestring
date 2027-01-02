# Shoestring

**You set the requirements. AI writes the code. Programs run the tests for each change.**

Shoestring is a software factory for your Claude and Codex subscriptions. You need only one subscription. In the Shoestring folder, open one terminal with a Claude Code or Codex session for each repository.

[Setup](#set-up-shoestring) · [Verification](#verification) · [Resources](#subscriptions-and-builds) · [Guide](docs/factory.md)

<p align="center">
  <picture>
    <source media="(max-width: 739px) and (prefers-color-scheme: dark)" srcset="assets/map-phone-dark.svg">
    <source media="(max-width: 739px)" srcset="assets/map-phone-light.svg">
    <source media="(prefers-color-scheme: dark)" srcset="assets/map-dark.svg">
    <img src="assets/map-light.svg" width="800" alt="1. You, the human over the loop, approve roadmaps, answer questions and examine evidence. The attention firewall shows decisions, manual tasks and urgent damage on HotL, a local web page. On your phone, open HotL through T3 Code. The factory handles all else and keeps a log. On Mac or phone, you talk to a session directly, past the box. 2. Sessions A, B and C each deliver one repository roadmap. All sessions start in one Shoestring folder, each in its own terminal. 3. Optional design review: one agent writes, another checks, you decide. The orchestrator writes a brief. The job queue holds waiting jobs. A worker writes code. The test suite runs before the push. The other vendor does the code review if available, otherwise a new thread. Tests and review send faults back to the worker. With your permission and orchestrator approval for one commit, the merge queue tests the joined tree. For a repeated fault, the orchestrator adds an earlier check. A frame, &quot;T3 Code runs the workers and reviewers&quot;, holds worker, test suite and code review. 4. The job scheduler of each project keeps a weekly quota reserve. It falls back to the other vendor, or waits. The Mac build queue has a concurrency limit and admission control by free memory. The CI job scheduler shares GitHub-hosted runners for long checks on public repositories only. The usual account limit is 20. Optional Dot sends patches for review. 5. The event monitor wakes the orchestrator. The mutation test must detect a deliberate fault. The cost report comes each day. For model routing, you approve changes. The preflight check loads new code before a restart.">
  </picture>
</p>

[T3 Code](https://t3.codes), another company's product, is the agent runtime. It starts, holds and shows the workers and reviewers. It does not show a session in a terminal. To talk to a Claude Code session from your phone, use its [remote control](https://code.claude.com/docs/en/remote-control).

The **attention firewall** is the aim that only decisions, manual tasks and urgent damage reach you. A [rule](orchestrator/rules.md#ask-the-user) puts all projects' questions in one queue. Sessions show the queue and give one daily report for all projects. They log routine progress. It is no security boundary. An [article by Steve Yegge](https://steve-yegge.medium.com/meet-the-yes-no-machine-62c8fa57ea01) gave us the idea.

**HotL (human over the loop)** shows one question at a time for all projects on your Mac.
In a terminal in the Shoestring folder, run `python3 -B inbox_page.py`. Start the page again after each Mac restart.
Open `http://127.0.0.1:8765/` in a Mac browser or through T3 Code on your phone.
Choose an option, give feedback or say no. To give permission, type your answer in the session named on the card.
If T3 Code stops, the Mac browser still works. If the Mac sleeps, both screens lose access. Questions wait in the queue.

## Terms

| Name | Known term | Here |
| --- | --- | --- |
| T3 Code | Agent runtime | Starts, holds and shows workers and reviewers |
| lead | Orchestrator | AI session that leads one project |
| dispatcher | Job scheduler | Starts each ready job |
| check | Test suite | Your test command |
| slot | Concurrency limit | At most 10 builds on the Mac |
| share, first | Fair share, priority | Build slots for each project |
| gate | Admission control | Holds new builds when memory is low |
| gauge, fuel | Quota check | Selects a vendor for new work |
| policy | Model routing | Model for each kind of work |
| train | Merge queue batch | Tests approved pull requests together |
| hosted, machines | CI job scheduler, GitHub-hosted runners | Long checks |
| watcher | Event monitor | Wakes the orchestrator |
| mark | Heartbeat | File touched each round |
| pulse, lane | Health check, component | Finds stalled work |
| trial | Preflight check | Loads new code without a run |
| faults | Mutation test | Uses a fixed list of faults |
| door | Commit scan | Finds secrets and private words |
| guard | Deny rules | Refuse some worker commands. Not a security boundary |

## Your roadmap

**1.** Supply a roadmap or write one with the [orchestrator](orchestrator/rules.md#the-agreed-roadmap). Approve it before work starts. A successful test does not prove the specification is complete.

## One session for each repository

**2.** A Mac has one Shoestring folder: set it up once and start every session there. Your repositories stay where they are. In the session, enter `start`. After setup, select a project from the [list](start.py).

A monorepo is one repository, so one [session](orchestrator/README.md#start) leads all its work. Each project has its own [settings and notes](orchestrator/README.md#what-belongs-to-a-project), job scheduler, event monitor and merge queue. Each worker has its own Git worktree.

All sessions share the [weekly quotas](#subscriptions-and-builds) and the memory alarm. To give a project [priority](machine/capacity.py), enter `NAME goes first`.

## Verification

**3. Test the changes together.** In a [Shoestring test](docs/factory.md#the-merge-check) on 1 January 2027, each branch added one. The sum had to stay below two.

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="assets/sum-dark.svg">
    <img src="assets/sum-light.svg" width="548" alt="Branch A and branch B each pass alone. Together the branches give a sum of two. The check fails.">
  </picture>
</p>

The [merge queue](loop/merge-when-green.py) merged the first branch and rejected the second.

### What each check detects

**Each project** gets a review and a [test with one deliberate fault](orchestrator/check-project.py). Before a merge, the queue checks the head commit and runs the tests on the joined tree.

Your [test command](loop/project-check.py) supplies the other checks. If the command skips all tests and returns zero, the project check can pass.

**Shoestring** has [additional checks](docs/factory.md#verification) for its own code: random inputs for the event monitor, a mutation test and a test count to find empty runs.

### The job and the event monitor

**The job.** The orchestrator writes a [short brief](loop/brief.py) with one outcome. The [job scheduler](loop/dispatch.py) waits for the base commit and an available subscription. The weekly quota limits worker starts, with no fixed worker count. If a check fails, the [hand-over](loop/handover.py) stops before the push and the worker repairs the code. After the checks pass, it opens a pull request.

**The [event monitor](loop/stream.py)** tells the orchestrator when a job ends or a merge has a next step. The orchestrator also does a [short check each hour](orchestrator/templates/hourly.md).

### The review and the merge

**The code review.** If available, the other vendor [reviews the change](orchestrator/rules.md#work). Otherwise, a new thread does the review. The reviewer tries to make each test fail. A review cannot override a failed check.

**The merge.** New projects start without [permission for merges](loop/grants.py). Approval applies to one exact head commit. GitHub rejects any other. The base branch can still change after the last test.

After the merge, the [merge queue](loop/merge-when-green.py) compares the result with the tree from the test. A difference stops more merges, but does not undo the merge.

## Subscriptions and builds

**4.** The Mac build queue and CI job scheduler work separately.

**Weekly limits.** The [quota check](delegation/fuel.py) compares the percentages of the quota and the week left. If one vendor has less than half the quota for an even pace, the check looks for another available vendor. In the last 12 hours before a reset, the check first uses what is left above a [small reserve](docs/factory.md#weekly-quota).

The usual [reserve](docs/factory.md#weekly-quota) is 10%. At the reserve, no new worker starts on that subscription.

**Worker settings.** [Setup](setup_kit/apply.py) disables your plugins for new Claude workers and your MCP servers for new Codex workers.

**The Mac.** Projects share [build slots](machine/heavy.py). A project can use free slots of other projects. Each start needs 30% free memory.

- Below 25% free memory, the [memory alarm](machine/watch-memory.py) closes the build gate.
- Below 15%, the build queue stops all its builds.
- When the memory checks pass for two minutes at 30% or more, the alarm opens the gate.

**GitHub.** For public repositories, the optional [CI job scheduler](loop/hosted.py) runs long checks on GitHub. Projects with the same owner share [runners](loop/runners.py). For a private repository, run long checks on the Mac.

**Dot.** The optional cloud agent Dot sends [patches](loop/receive-dot.py). The program accepts a patch only if the result matches the tree that Dot tested.

## Improvement loops

**5.** The orchestrator uses [events](#the-job-and-the-event-monitor), test results and costs to select changes.

### Faults and new checks

**Test the tests.** Before work starts, your test command must fail with one deliberate fault and pass without the fault. [Try the example](docs/factory.md#a-check-to-copy) with a test suite that skips all tests.

On 1 January 2027, the Shoestring tests found **116 of 116 [deliberate faults](door/faults.toml)**. The [mutation test](door/faults.py) used a new copy for each fault. The list does not include the merge queue.

**Move the check earlier.** The orchestrator records each fault that a check missed. If the cause occurs again or causes damage, the orchestrator selects the [earliest effective check](orchestrator/improve.md#the-loop). The order is type check, lint rule, test.

### Costs and program changes

**Cost.** The daily [cost report](machine/cost.py) shows the cost per merged pull request at API list prices.

The [model routing](delegation/policy.toml) assigns a cheaper model to small jobs with an automatic check.

**Program changes.** Between rounds, each [loop program](loop/rounds.py) checks for new code. If the [preflight check](loop/own_code.py) fails, the old code stays in use. The check does not test behavior.

### Design and model choice

**Design.** You can ask for a [design review](orchestrator/rules.md#work) before work starts. Both agents can make the same error. Implementation waits for your approval.

**Models.** For a new model or old evidence, a [program](delegation/delegation.py) starts the research procedure. The [comparison](delegation/research.md) must use the same benchmark version and effort. If the difference is less than the measurement error, the orchestrator recommends no change.

## Set up Shoestring

**[Agents use your sign-ins.](SECURITY.md) Workers and reviewers run commands on your Mac without a prompt.**

For [supervised Codex](orchestrator/README.md#supervised-codex), replace the last line with `codex`.

```sh
git clone https://github.com/awjreynolds/shoestring
cd shoestring
claude
```

Trust the folder when the program asks. Then enter `start`.

The session does the remaining steps and asks one question at a time:

- It finds what is missing on your Mac. It asks before each installation. You do each sign-in.
- It asks for your subscriptions and shows the [setup changes](setup.md#3-write). It writes them only after your approval.
- It asks for your first repository and proposes the test command.
- It asks for your roadmap and for the data and systems that agents must not read or change.
- It asks if it can merge pull requests. Without your approval, each pull request waits for you.

After a restart of your Mac, open the session and enter `start`. This also starts the memory alarm.

### Requirements

- macOS only (version 13 or later) and Python 3.13 or later
- Git and [GitHub CLI](https://cli.github.com)
- [T3 Code](https://t3.codes/download)
- Claude Code with a Claude subscription or Codex CLI with a ChatGPT subscription
- A local checkout of your repository with GitHub as `origin`

Clone Shoestring into a path without spaces. For unattended work, use Claude Code as the orchestrator.

The author is the only user. The first release is [version 0.1.0](CHANGELOG.md).

[Project guide](orchestrator/README.md) · [Contribute](CONTRIBUTING.md) · [MIT license](LICENSE)
