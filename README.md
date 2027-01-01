# Shoestring

**You say what right means. AI writes it. Programs decide whether it holds.**

Shoestring pairs your Claude and Codex subscriptions in a software factory on one Mac. Either subscription works alone. T3 Code runs the agents. GitHub hosts the repository.

**Shoestring starts at the roadmap.** You define the product. You supply the roadmap or write one with the AI lead. You accept or reject the result.

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="assets/factory-dark.svg">
    <img src="assets/factory-light.svg" width="620" alt="You approve the roadmap. The lead sends questions and evidence to you. A failed check sends the change back to the worker. For a repeated fault, the lead adds an earlier check. Circles identify AI agents. Squares identify programs.">
  </picture>
</p>

The lead takes the next item from the [roadmap you approved](orchestrator/rules.md#the-agreed-roadmap). You answer open questions. Independent work continues. A successful test does not prove the specification is complete.

**Use AI for tasks which need judgement.** Programs wait for events without an AI call. They test each change. With your permission, a program merges approved changes. The lead uses faults and costs to [improve the factory](#improvement-loops).

[Verification](#verification) · [Weekly limits](#subscriptions-and-builds) · [Setup](#set-up-shoestring) · [Factory guide](docs/factory.md)

## One session for each repository

After setup, open a session in the Shoestring checkout. Enter `start`. Choose a project from the [list](start.py). For a second project, open a separate session in the same checkout.

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="assets/projects-dark.svg">
    <img src="assets/projects-light.svg" width="548" alt="Session 1 leads repo 1. Session 2 leads repo 2. Each lead has a separate roadmap and queue. Both projects use one Shoestring checkout and share the build slots.">
  </picture>
</p>

One [session](orchestrator/README.md#start) leads one repository. The same rule applies to a monorepo. Each project has its own [settings and notes](orchestrator/README.md#what-belongs-to-a-project). Each project runs a separate set of programs.

- The dispatcher starts each worker in a separate Git worktree.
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
    <img src="assets/code-light.svg" width="360" alt="Types reject a number in place of a path. Tests cover their inputs. A TLA+ model exposes races within the model. Lean checks a proof. A theorem might omit a requirement.">
  </picture>
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="assets/review-dark.svg">
    <img src="assets/review-light.svg" width="360" alt="A reviewer looks for cases the worker missed. Deliberate faults expose weak tests. The test count detects an empty run. Approval applies to one head commit. A test of the joined tree misses later changes.">
  </picture>
</p>

A [random test](loop/test_stream_orders.py) found a result for the wrong commit after a push. The [factory guide](docs/factory.md#verification) shows how to repeat the test.

A [TLA+ trial](docs/factory.md#formal-verification) exposed a race at restart. A compiler project used Lean. New projects have neither check by default.

### The job and the watcher

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="assets/job-dark.svg">
    <img src="assets/job-light.svg" width="360" alt="The lead adds a job to the queue. The dispatcher starts a worker. If a test fails at hand-over, the worker repairs the code.">
  </picture>
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="assets/watcher-dark.svg">
    <img src="assets/watcher-light.svg" width="360" alt="The watcher checks for events without AI. When an event needs action, the watcher tells the lead.">
  </picture>
</p>

**The job.** The lead writes a [short brief](loop/brief.py) with one outcome. The [dispatcher](loop/dispatch.py) waits for the base commit and an available subscription. If a check fails, the [hand-over](loop/handover.py) stops before the push. The worker repairs the code and repeats the hand-over. After the checks pass, the hand-over opens a pull request.

**The watcher.** When a job ends, the [watcher](loop/stream.py) records the event in a file. A duplicate report needs no AI call. The watcher sends unknown events to the lead.

### The review and the merge

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="assets/reviewer-dark.svg">
    <img src="assets/reviewer-light.svg" width="360" alt="The reviewer reports a fault. The worker repairs the code until the tests pass.">
  </picture>
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="assets/merge-dark.svg">
    <img src="assets/merge-light.svg" width="360" alt="The lead approves a head commit. The merge program tests the joined tree again if the base changes. GitHub checks the head commit at the merge.">
  </picture>
</p>

**The review.** When both subscriptions permit work, one vendor writes the code and the other [reviews the change](orchestrator/rules.md#work). With one available vendor, a new thread does the review. The reviewer tries to make each test fail. A review cannot override a failed check.

**The merge.** New projects start without [permission for merges](loop/grants.py). Until you give permission, the pull request waits. Approval applies to one exact head commit. GitHub rejects a different head commit. The base branch might still change after the last test.

After the merge, the [merge program](loop/merge-when-green.py) compares the result with the tree from the test. A difference stops further merges. The program does not undo the merge.

## Improvement loops

### Faults and new checks

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="assets/fault-dark.svg">
    <img src="assets/fault-light.svg" width="360" alt="The test must pass on the original code and fail on a copy with a deliberate fault. If both pass, the worker revises the test.">
  </picture>
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="assets/earlier-dark.svg">
    <img src="assets/earlier-light.svg" width="360" alt="The lead selects an earlier check. The check must fail before the repair and pass afterwards. If the fault rate does not fall, the lead replaces the check.">
  </picture>
</p>

**Test the tests.** On 1 January 2027, the Shoestring tests detected **116 of 116 [deliberate faults](door/faults.toml)**. The [fault test](door/faults.py) used a separate copy for each fault. [Try the example](docs/factory.md#a-check-to-copy) with a test suite which skips every test.

**Move the check earlier.** The lead records each fault a check missed. If the cause recurs or causes damage, the lead selects the [earliest effective check](orchestrator/improve.md#the-loop). The lead tries a type check first. If types cannot express the rule, the lead considers lint before a test.

**Partial automation.** The lead counts faults by cause and compares rates for equal amounts of work. The [roadmap](ROADMAP.md#how-we-improve-it) includes a plan to automate the count.

### Costs and program changes

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="assets/cost-dark.svg">
    <img src="assets/cost-light.svg" width="360" alt="Each day, the lead uses the cost report to find repeated work. The next reports show the cost and the faults after a change.">
  </picture>
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="assets/restart-dark.svg">
    <img src="assets/restart-light.svg" width="360" alt="When the code changes, a trial process loads the new code. If the load fails, the program keeps the old code. Otherwise, the program restarts between rounds.">
  </picture>
</p>

**Cost.** On 31 December 2026, one project averaged **$13.52 per merged pull request** at API list prices. The [cost report](machine/cost.py) attributed 18% to the lead and its helpers. Subscriptions covered the work.

The report excludes other Macs and extra home folders.

The [model policy](delegation/policy.toml) assigns a cheaper model to small jobs with an automatic check. The [cost target](ROADMAP.md#lower-cost-per-result) requires lower use per merge without an increase in faults.

**Program changes.** You need a session for Shoestring only if you change the factory itself. Other projects use the same checkout. Between rounds, each [loop program](loop/rounds.py) checks for new code. If the [trial load](loop/own_code.py) fails, the old code stays in use. The trial does not test behaviour.

### Design and model choice

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="assets/design-dark.svg">
    <img src="assets/design-light.svg" width="360" alt="On request, one agent proposes a design. An agent from the other vendor looks for faults. The first agent revises the design. You decide.">
  </picture>
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="assets/model-dark.svg">
    <img src="assets/model-light.svg" width="360" alt="A new model or old evidence starts a comparison. The lead checks the proposal. You decide whether to change the model policy.">
  </picture>
</p>

**Design.** Before work starts, you choose whether to request a [design review](delegation/policy.toml). Both agents might accept the same wrong assumption.

**Models.** For a new model or old evidence, a [program](delegation/delegation.py) requests research. The [comparison](delegation/research.md) requires the same benchmark version and effort. If the difference lies within the measurement error, the lead recommends no change.

## Subscriptions and builds

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="assets/week-dark.svg">
    <img src="assets/week-light.svg" width="360" alt="The gauge checks the weekly allowance of each subscription. At the reserve, the gauge blocks new workers on the subscription until the allowance permits a start.">
  </picture>
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="assets/slots-dark.svg">
    <img src="assets/slots-light.svg" width="360" alt="A build waits for memory and a free slot. The last process in the group releases the slot.">
  </picture>
</p>

**Weekly limits.** The [gauge](delegation/fuel.py) compares each allowance with the time until the next reset. At the reserve, the gauge checks the other subscription, if available. If no subscription has enough allowance, new jobs wait.

**Worker settings.** For a new Claude worker, [setup](setup_kit/apply.py) disables your plugins. For a new Codex worker, setup disables your MCP servers.

**The Mac.** Projects share [build slots](machine/heavy.py). A project borrows unused slots. When memory runs low, the [memory alarm](machine/watch-memory.py) closes the gate to new builds. Once the memory checks pass for the full interval, the alarm opens the gate again. If the battery level falls too low, you or the lead must [open a separate gate](machine/README.md#when-a-command-starts-and-what-that-risks).

**GitHub.** For public repositories, the optional [scheduler](loop/hosted.py) runs long checks on GitHub. For a private repository, long checks run on the Mac.

**Dot.** The optional cloud agent Dot sends [patches](loop/receive-dot.py). The program accepts a patch only if the result matches the tree Dot tested. A patch still needs review.

## Set up Shoestring

The author is the only user. Shoestring has no [release](CHANGELOG.md) yet.

**Agents use your sign-ins. They run commands on your Mac without a prompt.**

### Requirements

- macOS only (version 13 or later) and Python 3.13 or later
- Git and [T3 Code](https://t3.codes/download)
- A local checkout with GitHub as `origin`
- Claude Code with a Claude subscription or Codex CLI with a ChatGPT subscription

### First project

For unattended work, use Claude Code as the lead. For [supervised Codex](orchestrator/README.md#supervised-codex), replace `claude` with `codex`.

Sign in to your AI account. Use a path without spaces.

```sh
repo=awjreynolds/shoestring
git clone "https://github.com/$repo"
cd shoestring
claude
```

1. When Claude asks, trust the folder.
2. Enter `set up`. Review the [setup changes](setup.md#3-write) before you approve them.
3. In a separate terminal, run `git fetch origin` in your project checkout.
4. In the session, enter `add PATH` with the path to your main checkout.
5. If the lead asks, supply your test command, for example `npm test`.
6. Give the lead your first order.

```text
Show all products for an empty query.
Do not change the payment code.
```

After each restart of your Mac, start the [memory alarm](machine/README.md#start-on-a-new-mac).

[Project guide](orchestrator/README.md) · [MIT licence](LICENSE)
