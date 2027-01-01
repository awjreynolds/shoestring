# Shoestring

**You say what right means. AI writes it. Programs decide whether it holds.**

Shoestring is a software factory for AI agents. You supply a roadmap or write one with the lead. You answer open questions and decide whether to accept the result.

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="assets/factory-dark.svg">
    <img src="assets/factory-light.svg" width="640" alt="You approve the roadmap. The lead sends a brief to a worker. Programs check the code. You receive questions and evidence. If a check fails, a worker repairs the code. If a fault recurs, the lead adds an earlier check.">
  </picture>
</p>

The [dispatcher](docs/factory.md#from-a-brief-to-a-merge) starts workers in separate Git worktrees. Programs run your checks. If you allow merges, the lead approves a specific head commit for each pull request.

## Checks to copy

**Test the tests.** On 1 January 2027, the Shoestring tests detected **116 of 116 [deliberate faults](door/faults.toml)**. The [fault test](docs/factory.md#a-check-to-copy) used a separate copy for each fault.

**Match results to commits.** In a [random test](loop/test_stream_orders.py), a hand-over omitted the commit ID. After a push, the watcher reported success for the wrong commit. Now the watcher reports `checks unknown`.

**Test changes together.** In a [test](docs/factory.md#the-merge-check), two branches pass separately but fail together. The merge program tests the change with `main`. After the merge, the program compares `main` with the tree from the test. A difference stops further merges. The program does not undo the merge.

The [verification guide](docs/factory.md#verification) shows where AI review and program checks fail. A Lean proof covers only the rule you specify.

## How the factory improves

For repeated faults, the lead adds an earlier check. The check must fail before the repair and pass afterwards. The lead [compares fault rates](docs/factory.md#improvement-loops) for equal amounts of work.

On 31 December 2026, one project averaged **$13.52 per merged pull request** at API list prices. The [cost report](machine/README.md#what-a-merged-pull-request-costs) attributed 18% to the lead and its helpers. Subscriptions covered the work.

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
