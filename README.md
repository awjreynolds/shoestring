# Shoestring

**You set the requirements. AI writes the code. Programs run the tests for each change.**

**Few tokens. Many workers.** Shoestring is a software factory for your Claude and Codex subscriptions. You can use both subscriptions or only one. T3 Code runs the agents on one Mac.

- **You are over the loop.** You give approval for the roadmap and answer questions. Programs start the jobs.
- **AI only for judgment.** Programs wait without AI tokens. With your permission, they merge changes after review and approval.
- **Weekly allowance.** The gauge compares the allowance left with the time to the reset. It selects a vendor for each job.
- **Many workers.** The number of workers has no fixed limit. Your weekly allowance controls how many workers start.
- **Available CPU.** Projects share Mac build slots. GitHub can run long checks for public repositories. Dot can send patches.

**Shoestring starts at the roadmap.** You supply the roadmap or write one with the [lead](orchestrator/rules.md#the-agreed-roadmap).

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="assets/factory-dark.svg">
    <img src="assets/factory-light.svg" width="660" alt="The lead sends questions and evidence to you. The worker repairs faults from tests and review. Before the merge, the lead must give approval. If a fault occurs again, the lead selects an earlier check.">
  </picture>
</p>

You examine the result as work continues. A successful test does not prove that the specification is complete.

[Verification](#verification) · [Weekly limits](#subscriptions-and-builds) · [Setup](#set-up-shoestring) · [Factory guide](docs/factory.md)

## One session for each repository

After setup, open a session in the Shoestring checkout. Enter `start`. Select a project from the [list](start.py). For a second project, open a new session in the same checkout.

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="assets/projects-dark.svg">
    <img src="assets/projects-light.svg" width="548" alt="Session 1 leads repo 1. Session 2 leads repo 2. Each lead has a separate roadmap and queue. Both projects use one Shoestring checkout and share the build slots.">
  </picture>
</p>

A monorepo is one repository, so one [session](orchestrator/README.md#start) leads all its work. Each project has its own [settings and notes](orchestrator/README.md#what-belongs-to-a-project). Each project has its own programs.

- The dispatcher starts each worker in its own Git worktree.
- The watcher reports events to this lead.
- The merge program checks pull requests for this repository.

All sessions share the [weekly allowances](#subscriptions-and-builds) and the memory alarm. To give a project [priority](machine/capacity.py), enter `NAME goes first`. Current builds continue.

## Verification

**Test the changes together.** In a [Shoestring test](docs/factory.md#the-merge-check) on 1 January 2027, each branch added one. The sum had to stay below two.

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="assets/sum-dark.svg">
    <img src="assets/sum-light.svg" width="548" alt="Branch A and branch B each pass alone. Together the branches give a sum of two. The check fails.">
  </picture>
</p>

The [merge program](loop/merge-when-green.py) merged the first branch and rejected the second.

### What each check detects

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="assets/code-dark.svg">
    <img src="assets/code-light.svg" width="360" alt="A type check in your project can reject a number in place of a path. Tests cover their inputs. TLA+ exposes races in the model. Lean checks a proof. A theorem can omit a requirement.">
  </picture>
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="assets/review-dark.svg">
    <img src="assets/review-light.svg" width="360" alt="A reviewer looks for cases that the worker missed. Deliberate faults expose weak tests. The test count detects an empty run. Approval applies to one head commit. A test of the joined tree misses later changes.">
  </picture>
</p>

**Each project** gets a review and a [test with one deliberate fault](orchestrator/check-project.py). Before a merge, the merge program checks the head commit and runs the tests on the joined tree.

Your [test command](loop/project-check.py) supplies the other checks. If the command skips all tests and returns zero, the project check can pass.

**Shoestring** has [additional checks](docs/factory.md#verification) for its own code.

- Random inputs for the watcher
- A list of deliberate faults
- A test count to find empty test runs

### The job and the watcher

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="assets/job-dark.svg">
    <img src="assets/job-light.svg" width="360" alt="The lead adds a job to the queue. The dispatcher starts a worker. If a test fails at hand-over, the worker repairs the code.">
  </picture>
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="assets/watcher-dark.svg">
    <img src="assets/watcher-light.svg" width="360" alt="The watcher checks for events without AI. When action is necessary, the watcher tells the lead.">
  </picture>
</p>

**The job.** The lead writes a [short brief](loop/brief.py) with one outcome. The [dispatcher](loop/dispatch.py) waits for the base commit and an available subscription. If a check fails, the [hand-over](loop/handover.py) stops before the push. The worker repairs the code and starts the hand-over again. After the checks pass, the hand-over opens a pull request.

**The watcher.** The [watcher](loop/stream.py) tells the lead when a job ends or a merge has a next step. A duplicate report uses no AI tokens. The lead also does a [short check each hour](orchestrator/templates/hourly.md).

### The review and the merge

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="assets/reviewer-dark.svg">
    <img src="assets/reviewer-light.svg" width="360" alt="The reviewer reports a fault. The worker repairs the code until the tests pass.">
  </picture>
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="assets/merge-dark.svg">
    <img src="assets/merge-light.svg" width="360" alt="The lead gives approval for one head commit. The merge program tests the joined tree again if the base changes. GitHub checks the head commit at the merge.">
  </picture>
</p>

**The review.** When both subscriptions are available, one vendor writes the code and the other [reviews the change](orchestrator/rules.md#work). With one available vendor, a new thread does the review. The reviewer tries to make each test fail. A review cannot override a failed check.

**The merge.** New projects start without [permission for merges](loop/grants.py). Until you give permission, the pull request waits. Approval applies to one exact head commit. GitHub rejects a different head commit. The base branch can still change after the last test.

After the merge, the [merge program](loop/merge-when-green.py) compares the result with the tree from the test. A difference stops more merges. The program does not undo the merge.

## Improvement loops

### Faults and new checks

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="assets/fault-dark.svg">
    <img src="assets/fault-light.svg" width="360" alt="The test must pass on the original code and fail on a copy with a deliberate fault. If both pass, the worker revises the test.">
  </picture>
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="assets/earlier-dark.svg">
    <img src="assets/earlier-light.svg" width="360" alt="The lead selects an earlier check. The check must fail before the repair and pass after the repair. If the fault rate does not fall, the lead replaces the check.">
  </picture>
</p>

**Test the tests.** Before work starts, your test command must fail with one deliberate fault. The same command must pass without the fault. [Try the example](docs/factory.md#a-check-to-copy) with a test suite that skips all tests.

On 1 January 2027, the Shoestring tests found **116 of 116 [deliberate faults](door/faults.toml)**. The [fault test](door/faults.py) used a new copy for each fault. Most faults test the repository checks. Others test restarts and the watcher. The list does not include the merge program.

**Move the check earlier.** The lead records each fault that a check missed. If the cause occurs again or causes damage, the lead selects the [earliest effective check](orchestrator/improve.md#the-loop). The lead tries a type check first. If types cannot express the rule, the lead considers a lint rule before a test.

The lead counts faults by hand and compares rates for equal amounts of work. The [roadmap](ROADMAP.md#how-we-improve-it) includes a plan for programs to do this work.

### Costs and program changes

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="assets/cost-dark.svg">
    <img src="assets/cost-light.svg" width="360" alt="Each day, the lead shows you the cost report. The lead finds repeated work in the fault list. After a change, the lead compares costs and faults.">
  </picture>
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="assets/restart-dark.svg">
    <img src="assets/restart-light.svg" width="360" alt="When the code changes, a trial process loads the new code. If the load fails, the program keeps the old code. Otherwise, the program restarts between rounds.">
  </picture>
</p>

**Cost.** On 31 December 2026, the [cost report](machine/cost.py) for one project showed **$13.52 per merged pull request** at API list prices. The lead and its helpers used 18% of the total. Subscriptions covered the work.

The lead still does some repeated tasks. The [daily procedure](orchestrator/improve.md#the-daily-look) uses the fault list to select tasks for a program.

The [model policy](delegation/policy.toml) assigns a cheaper model to small jobs with an automatic check. The [target](ROADMAP.md#lower-cost-per-result) is to use less of the subscription per merge with no increase in faults.

**Program changes.** A session for Shoestring is necessary only if you change the factory. Other projects use the same checkout. Between rounds, each [loop program](loop/rounds.py) checks for new code. If the [trial load](loop/own_code.py) fails, the old code stays in use. The trial does not test behavior.

### Design and model choice

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="assets/design-dark.svg">
    <img src="assets/design-light.svg" width="360" alt="With both vendors, one agent writes the design and the other looks for faults. The first agent changes the design. The lead shows you the result. Implementation waits for your approval.">
  </picture>
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="assets/model-dark.svg">
    <img src="assets/model-light.svg" width="360" alt="For a new model or old evidence, an agent compares results. The lead examines the proposal. You accept or reject the change.">
  </picture>
</p>

**Design.** Before work starts, you can tell the lead to start a [design review](orchestrator/rules.md#work). With one vendor, the second agent uses a new thread. Both agents can make the same error. Implementation waits for your approval.

**Models.** For a new model or old evidence, a [program](delegation/delegation.py) starts the research procedure. The [comparison](delegation/research.md) must use the same benchmark version and effort. If the difference is less than the measurement error, the lead recommends no change.

## Subscriptions and builds

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="assets/week-dark.svg">
    <img src="assets/week-light.svg" width="360" alt="Near the reset, the gauge gives priority to a vendor with extra allowance. If one vendor has too little, the gauge selects the other vendor if possible. When all subscriptions reach the reserve, new jobs wait.">
  </picture>
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="assets/slots-dark.svg">
    <img src="assets/slots-light.svg" width="360" alt="A build waits for memory and a free slot. The last process in the group releases the slot.">
  </picture>
</p>

**Weekly limits.** The [gauge](delegation/fuel.py) compares the percentage of the allowance left with the percentage of the week left. If one vendor has less than half the allowance for an even pace, the gauge looks for another available vendor.

The usual [reserve](docs/factory.md#weekly-allowance) is 10%. At the reserve, no new worker starts on that subscription. Before a reset, the gauge gives priority to a subscription with extra allowance.

**Worker settings.** For a new Claude worker, [setup](setup_kit/apply.py) disables your plugins. For a new Codex worker, setup disables your MCP servers. This decreases the initial context and the number of tokens per worker at startup.

**The Mac.** Projects share [build slots](machine/heavy.py). A project can use slots that other projects do not use. The [memory alarm](machine/watch-memory.py) monitors the Mac.

- Below 25% free memory, the alarm closes the gate to new builds.
- Below 15% free memory, the [build queue](machine/heavy.py) stops all builds that it controls.
- When the memory checks pass for two minutes at 30% free memory or more, the alarm opens the memory gate.
- If the Mac runs on battery power, the alarm closes a second gate below 40% charge. Only you can remove the file `CLOSED` to open this gate.

**GitHub.** For public repositories, the optional [scheduler](loop/hosted.py) runs long checks on GitHub. For a private repository, long checks run on the Mac.

**Dot.** The optional cloud agent Dot sends [patches](loop/receive-dot.py). The program accepts a patch only if the result matches the tree that Dot tested. A review of the patch is still necessary.

## Set up Shoestring

The author is the only user. The first release is [version 0.1.0](CHANGELOG.md).

**[Agents use your sign-ins.](SECURITY.md) Workers and reviewers run commands on your Mac without a prompt.**

### Requirements

- macOS only (version 13 or later) and Python 3.13 or later
- Git and [GitHub CLI](https://cli.github.com)
- [T3 Code](https://t3.codes/download)
- A local checkout with GitHub as `origin`
- Claude Code with a Claude subscription or Codex CLI with a ChatGPT subscription

### First project

For unattended work, use Claude Code as the lead. For [supervised Codex](orchestrator/README.md#supervised-codex), replace `claude` with `codex`.

Sign in to your AI account. To sign in to GitHub, run `gh auth login`. Use a path without spaces.

Run `git clone https://github.com/awjreynolds/shoestring`.

Start Claude Code in the new checkout.

```sh
cd shoestring
claude
```

1. At the Claude Code prompt, trust the folder.
2. Enter `set up`. Examine the [setup changes](setup.md#3-write) before you give approval.
3. In a second terminal, run `git fetch origin` in your project checkout.
4. In the session, enter `add PATH` with the path to your main checkout.
5. If the lead has no test command, supply one, for example `npm test`.
6. Give the lead your roadmap or write one with the lead.
7. Select the first item on the roadmap.
8. Tell the lead which data and systems the agents must not read or change.
9. To give approval for merges, enter `You may merge pull requests here`.

After each restart of your Mac, start the [memory alarm](machine/README.md#start-on-a-new-mac).

[Project guide](orchestrator/README.md) · [Contribute](CONTRIBUTING.md) · [MIT license](LICENSE)
