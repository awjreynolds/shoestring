# Shoestring

Shoestring turns a list of jobs into tested pull requests on GitHub, with coding agents on your Mac. **[Try it](#try-it)**

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="assets/banner-dark.svg">
  <img src="assets/banner-light.svg" width="100%" alt="Shoestring, written with one shoelace that ends in a bow. You say what right means. AI writes it. Programs decide whether it holds.">
</picture>

[![Door](https://github.com/awjreynolds/shoestring/actions/workflows/door.yml/badge.svg?branch=main)](https://github.com/awjreynolds/shoestring/actions/workflows/door.yml)
[![Licence: MIT](https://img.shields.io/badge/MIT-e2521b)](LICENSE)
[![macOS 13 or newer](https://img.shields.io/badge/macOS-13%2B-3a4152)](#where-it-stands)
[![Python 3.13 or newer](https://img.shields.io/badge/Python-3.13%2B-1d5796)](#try-it)

**You go to bed. In the morning there are tested changes that wait for your yes, or a clear question.** Once you allow merges, they can be merged by then. Agents write and review the code, and programs run your own test command on every change. A night without you needs [Claude as the lead](orchestrator/README.md#supervised-codex).

## How it works

<p align="center">
<picture>
  <source media="(prefers-color-scheme: dark)" srcset="assets/how-dark.svg">
  <img src="assets/how-light.svg" width="540" alt="A laced shoe. AI on the left, programs on the right, and the lace runs between them. You say what must be true when it is done. 1: the lead splits your goal into jobs. 2: the dispatcher starts jobs while the week has room. 3: workers write code, each in its own worktree. 4: the hand-over runs your check and opens the request. 5: another vendor or a fresh thread reviews. 6: once you allow it, the merge program tests the join, merges and compares. In the morning you find tested changes that wait for your yes, or a clear question.">
</picture>
</p>

The lead is the session you talk to. It approves each merge, once you allow merges. "The week" is the weekly limit of your subscription.

## What is different

- **AI only where judgement is needed.** Programs start the jobs, run the tests and merge. This does not hold for [each step](ROADMAP.md) yet.
- **Another vendor reviews.** ChatGPT reads what Claude wrote, and the other way round. When only one of them has room, a fresh thread of the same vendor reviews, and the report says so.
- **The joined result is tested.** Before a merge your check runs on the change [joined with the newest base](loop/README.md#merge-program). After it, a program compares the base with what was tested. If they differ, that merge stays, but no other one follows until the lead has looked.
- **It watches your limits.** A [gauge](delegation/README.md#what-is-left-decides) reads what is left of each week and decides who builds. When a subscription is at its reserve, no new worker starts on it.
- **Several projects share one Mac.** One [queue](machine/README.md) gives out the build slots, and closes when memory runs short.
- **All state is plain files.** A fresh session reads them and goes on, [tomorrow or in a month](orchestrator/README.md#stop-and-go-on-later).

## Try it

You need a Mac with macOS 13 and Python 3.13 or newer, [T3 Code](https://t3.codes/download), a project on GitHub, and one subscription to Claude or ChatGPT. T3 Code runs the worker threads and reports usage. Before you begin, install Git, and Claude Code or the Codex CLI, and sign in.

Agents run commands on your Mac without asking, with your sign-ins: read [what that means](SECURITY.md) first.

**1. Get it and open a session.** The path may hold no space. Trust the folder when Claude asks, or its limits for long commands do not count. With ChatGPT, type `codex` in place of `claude`. It then [needs your help](orchestrator/README.md#supervised-codex) with watching the terminals and running reminders.

```sh
git clone https://github.com/awjreynolds/shoestring
cd shoestring
claude
```

**2. Set up this Mac, once.** The agent asks which subscription you use and shows each change before it writes. You handle the sign-ins.

```text
set up
```

**3. Add your project.** Name its main checkout on your Mac, with GitHub as `origin`. The agent asks for the command that checks a branch, such as `npm test`, unless the rules of the project name one.

```text
add /path/to/your/repo
```

**4. Say what must be true, and what to leave alone.** For example:

```text
Search finds a product with one typo.
Do not touch the payment code.
```

Say "overview" at any time. The program behind it asks no model. This is its output from a test run with two made-up projects, without the line with the time and without the second project:

```text
WAITS FOR YOU: 1
 maps: 31 Dec: Keep maps for 30 days?

TEAPOTS working, threads at work: 1
 teapots : Checkout in two steps
   now 12 One page for the address
   handed over, not merged:
     13 (#41) Keep the basket
 teapots : Search that forgives typos
   next 14 Accept one wrong letter
```

Say "You may merge pull requests here" when you trust it that far. Say "Finish" to stop taking new work and save progress. Keep the terminals open until the workers finish and the programs exit. Tomorrow, open a new session in the same folder and choose your project by name.

## Where it stands

Shoestring is young. It has one author, who is its only user so far, and no release yet. It runs on macOS only.

<details>
<summary><b>What is tested, and what is not yet</b></summary>

- **A private repository with only `main`, and a single vendor:** both fit, and both were tested with local repositories and stand-ins, not yet on GitHub.
- **Checks on GitHub:** long checks of a private project run on your Mac, and those of a public one can also run on GitHub. The ordinary checks of private pull requests use the included minutes of your GitHub account.
- **After a restart of the Mac** the [memory alarm](setup.md#3-write) must be started again. Without it no build starts.
- **Cost:** a [report](machine/README.md#what-a-merged-pull-request-costs) shows the average cost of a merged pull request at list price, and the part that went into running the factory.
- **Updates:** once there are releases, a session asks before it updates the factory. `python3 -B update.py back` returns to the version before.

</details>

## Where to read on

| Page | What it answers |
| --- | --- |
| [Project guide](orchestrator/README.md) | What you can say, permissions, saved work, recovery |
| [Setup](setup.md) | What is written on your Mac, and how to undo it |
| [Models](delegation/README.md) | Which model does which work, and on what evidence |
| [Loop](loop/README.md), [Machine](machine/README.md), [Door](door/README.md), [Guard](guard/README.md) | How the programs work, and their limits |
| [Roadmap](ROADMAP.md) | What is built, and what comes next |

[MIT licence](LICENSE).
