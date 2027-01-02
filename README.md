# Shoestring

**You set the requirements. AI writes the code. Programs run the tests for each change.**

Shoestring is a software factory for your Claude and Codex subscriptions. You need only one subscription. In the Shoestring folder, open one Claude Code or Codex session for each repository. T3 Code runs the workers and reviewers on your Mac.

[Setup](#set-up-shoestring) · [Verification](#verification) · [Resources](#subscriptions-and-builds) · [Guide](docs/factory.md)

<p align="center">
  <picture>
    <source media="(max-width: 739px) and (prefers-color-scheme: dark)" srcset="assets/map-phone-dark.svg">
    <source media="(max-width: 739px)" srcset="assets/map-phone-light.svg">
    <source media="(prefers-color-scheme: dark)" srcset="assets/map-dark.svg">
    <img src="assets/map-light.svg" width="800" alt="1. You approve each roadmap, answer questions and examine evidence. 2. Sessions A, B and C each deliver the roadmap for their own repository. 3. For an optional design review, one agent writes the design, another checks the design and you decide. The lead writes a brief. A job waits in the queue until ready. A worker writes code. Programs run tests. The other vendor reviews the code if available. Otherwise, a new thread does the review. Tests and review send faults back to the worker. With your permission and lead approval for one commit, the merge program tests the joined tree before the merge. For a repeated fault, the lead adds an earlier check. 4. Each dispatcher checks the weekly Claude or Codex quota and reserve. The Mac build queue shares slots as memory permits. The GitHub scheduler shares runners for long checks on public repositories only. The usual account limit is 20. Optional Dot sends patches for review. 5. A watcher calls the lead. Tests must detect a deliberate fault. The lead shows costs each day. You approve model changes. A trial loads new code before a restart.">
  </picture>
</p>

## Your roadmap

**1.** Supply a roadmap or write one with the [lead](orchestrator/rules.md#the-agreed-roadmap). Approve the roadmap before work starts. Examine the results as work continues. A successful test does not prove the specification is complete.

## One session for each repository

**2.** Open a session in the Shoestring checkout. Enter `start`. After setup, select a project from the [list](start.py). For a second project, open a new session in the same checkout.

A monorepo is one repository, so one [session](orchestrator/README.md#start) leads all its work. Each project has its own [settings and notes](orchestrator/README.md#what-belongs-to-a-project). Each project has its own programs.

- The dispatcher starts each worker in its own Git worktree.
- The watcher reports events to this lead.
- The merge program checks pull requests for this repository.

All sessions share the [weekly allowances](#subscriptions-and-builds) and the memory alarm. To give a project [priority](machine/capacity.py), enter `NAME goes first`. Current builds continue.

## Verification

**3. Test the changes together.** In a [Shoestring test](docs/factory.md#the-merge-check) on 1 January 2027, each branch added one. The sum had to stay below two.

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="assets/sum-dark.svg">
    <img src="assets/sum-light.svg" width="548" alt="Branch A and branch B each pass alone. Together the branches give a sum of two. The check fails.">
  </picture>
</p>

The [merge program](loop/merge-when-green.py) merged the first branch and rejected the second.

### What each check detects

**Each project** gets a review and a [test with one deliberate fault](orchestrator/check-project.py). Before a merge, the merge program checks the head commit and runs the tests on the joined tree.

Your [test command](loop/project-check.py) supplies the other checks. If the command skips all tests and returns zero, the project check can pass.

**Shoestring** has [additional checks](docs/factory.md#verification) for its own code.

- Random inputs for the watcher
- A list of deliberate faults
- A test count to find empty test runs

### The job and the watcher

**The job.** The lead writes a [short brief](loop/brief.py) with one outcome. The [dispatcher](loop/dispatch.py) waits for the base commit and an available subscription. The weekly quota limits worker starts. There is no fixed worker count. If a check fails, the [hand-over](loop/handover.py) stops before the push. The worker repairs the code and starts the hand-over again. After the checks pass, the hand-over opens a pull request.

**The watcher.** The [watcher](loop/stream.py) tells the lead when a job ends or a merge has a next step. A duplicate report uses no AI tokens. The lead also does a [short check each hour](orchestrator/templates/hourly.md).

### The review and the merge

**The review.** When both subscriptions are available, one vendor writes the code and the other [reviews the change](orchestrator/rules.md#work). With one available vendor, a new thread does the review. The reviewer tries to make each test fail. A review cannot override a failed check.

**The merge.** New projects start without [permission for merges](loop/grants.py). Until you give permission, the pull request waits. Approval applies to one exact head commit. GitHub rejects a different head commit. The base branch can still change after the last test.

After the merge, the [merge program](loop/merge-when-green.py) compares the result with the tree from the test. A difference stops more merges. The program does not undo the merge.

## Subscriptions and builds

**4.** Each project has a dispatcher. The Mac build queue and the GitHub scheduler work separately. Neither moves a build from the Mac to GitHub.

**Weekly limits.** The [gauge](delegation/fuel.py) compares the percentage of the allowance left with the percentage of the week left. If one vendor has less than half the allowance for an even pace, the gauge looks for another available vendor. In the last 12 hours before a reset, the gauge uses what is left above a [small reserve](docs/factory.md#weekly-allowance) first.

The usual [reserve](docs/factory.md#weekly-allowance) is 10%. At the reserve, no new worker starts on that subscription. Before a reset, the gauge gives priority to a subscription with extra allowance.

**Worker settings.** For a new Claude worker, [setup](setup_kit/apply.py) disables your plugins. For a new Codex worker, setup disables your MCP servers. This decreases the initial context and the number of tokens per worker at startup.

**The Mac.** Projects share [build slots](machine/heavy.py). A project can use slots that other projects do not use. The [memory alarm](machine/watch-memory.py) monitors the Mac.

- Below 25% free memory, the alarm closes the gate to new builds.
- Below 15% free memory, the [build queue](machine/heavy.py) stops all builds that it controls.
- When the memory checks pass for two minutes at 30% free memory or more, the alarm opens the memory gate.

**GitHub.** For public repositories, the optional [scheduler](loop/hosted.py) runs long checks on GitHub. Projects with the same owner share [runners](loop/runners.py). The usual limit is 20 runners per account. For a private repository, run long checks on the Mac.

**Dot.** The optional cloud agent Dot sends [patches](loop/receive-dot.py). The program accepts a patch only if the result matches the tree that Dot tested. A review of the patch is still necessary.

## Improvement loops

**5.** The [watcher](#the-job-and-the-watcher) reports events. The lead uses test results and costs to select changes.

### Faults and new checks

**Test the tests.** Before work starts, your test command must fail with one deliberate fault. The same command must pass without the fault. [Try the example](docs/factory.md#a-check-to-copy) with a test suite that skips all tests.

On 1 January 2027, the Shoestring tests found **116 of 116 [deliberate faults](door/faults.toml)**. The [fault test](door/faults.py) used a new copy for each fault. Most faults test the repository checks. Others test restarts and the watcher. The list does not include the merge program.

**Move the check earlier.** The lead records each fault that a check missed. If the cause occurs again or causes damage, the lead selects the [earliest effective check](orchestrator/improve.md#the-loop). The lead tries a type check first. If types cannot express the rule, the lead considers a lint rule before a test.

The lead counts faults by hand and compares rates for equal amounts of work. The [roadmap](ROADMAP.md#how-we-improve-it) includes a plan for programs to do this work.

### Costs and program changes

**Cost.** On 31 December 2026, the [cost report](machine/cost.py) for one project showed **$13.52 per merged pull request** at API list prices. The lead and its helpers used 18% of the total. Subscriptions covered the work.

The lead still does some repeated tasks. The [daily procedure](orchestrator/improve.md#the-daily-look) uses the fault list to select tasks for a program.

The [model policy](delegation/policy.toml) assigns a cheaper model to small jobs with an automatic check. The [target](ROADMAP.md#lower-cost-per-result) is to use less of the subscription per merge with no increase in faults.

**Program changes.** A session for Shoestring is necessary only if you change the factory. Other projects use the same checkout. Between rounds, each [loop program](loop/rounds.py) checks for new code. If the [trial load](loop/own_code.py) fails, the old code stays in use. The trial does not test behavior.

### Design and model choice

**Design.** Before work starts, you can tell the lead to start a [design review](orchestrator/rules.md#work). With one vendor, the second agent uses a new thread. Both agents can make the same error. Implementation waits for your approval.

**Models.** For a new model or old evidence, a [program](delegation/delegation.py) starts the research procedure. The [comparison](delegation/research.md) must use the same benchmark version and effort. If the difference is less than the measurement error, the lead recommends no change.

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

The session checks your Mac and tells you what is missing.

- macOS only (version 13 or later) and Python 3.13 or later
- Git and [GitHub CLI](https://cli.github.com)
- [T3 Code](https://t3.codes/download)
- Claude Code with a Claude subscription or Codex CLI with a ChatGPT subscription
- A local checkout of your repository with GitHub as `origin`

Clone Shoestring into a path without spaces. For unattended work, use Claude Code as the lead.

The author is the only user. The first release is [version 0.1.0](CHANGELOG.md).

[Project guide](orchestrator/README.md) · [Contribute](CONTRIBUTING.md) · [MIT license](LICENSE)
