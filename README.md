# Shoestring

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="assets/banner-dark.svg">
  <img src="assets/banner-light.svg" width="100%" alt="Shoestring, written with one shoelace that ends in a bow. You say what right means. AI writes it. Programs decide whether it holds.">
</picture>

[![Door](https://github.com/awjreynolds/shoestring/actions/workflows/door.yml/badge.svg?branch=main)](https://github.com/awjreynolds/shoestring/actions/workflows/door.yml)
[![Licence: MIT](https://img.shields.io/badge/licence-MIT-e2521b)](LICENSE)
[![macOS 13 or newer](https://img.shields.io/badge/macOS-13%2B-3a4152)](#where-it-stands)
[![Python 3.13 or newer](https://img.shields.io/badge/Python-3.13%2B-1d5796)](#try-it)

Shoestring lets coding agents work through a list of jobs on your Mac: they write and review the code, and programs run your own test command before anything is merged. **You go to bed, and in the morning there are merged, tested changes, or a clear question.** It merges only after you allow it; until then, tested pull requests wait for you.

## How it works

<p align="center">
<picture>
  <source media="(prefers-color-scheme: dark)" srcset="assets/how-dark.svg">
  <img src="assets/how-light.svg" width="540" alt="A laced shoe. AI on the left, programs on the right, and the lace runs between them. You say what must be true. 1: the lead splits your goal into jobs. 2: the dispatcher starts a job when the week has room. 3: workers write the code, each in its own worktree. 4: the hand-over runs your check and opens the request. 5: the other vendor reviews the change, and the lead approves. 6: the merge program tests the joined result and merges that. In the morning you find merged, tested changes or a clear question.">
</picture>
</p>

The lead is the session you talk to. "The week" is the weekly limit of your subscription.

## What is different

- **AI only where judgement is needed.** Programs start the jobs, run the tests and merge. This does not hold for [each step](ROADMAP.md) yet.
- **The other vendor reviews.** ChatGPT reads what Claude wrote, and the other way round. With one subscription a fresh thread reviews, and the report says so.
- **What was tested is what gets merged.** Your check runs on the change [joined with the newest base](loop/README.md#merge-program). If the base then holds anything else, merging stops.
- **It watches your limits.** A [gauge](delegation/README.md#what-is-left-decides) reads what is left of each week and decides who builds. At the reserve no new worker starts.
- **Several projects share one Mac.** One [queue](machine/README.md) gives out the build slots, and closes when memory runs short.
- **All state is plain files.** A fresh session reads them and goes on, [tomorrow or in a month](orchestrator/README.md#stop-and-go-on-later).

## Try it

You need a Mac with macOS 13 and Python 3.13 or newer, [T3 Code](https://t3.codes/download), a project on GitHub, and one subscription to Claude or ChatGPT. T3 Code runs the worker threads and reports usage.

**1. Get it and open a session.** The path may hold no space. With ChatGPT, type `codex` in place of `claude`. It then [needs your help](orchestrator/README.md#supervised-codex) with watching the terminals and running reminders.

```sh
git clone https://github.com/awjreynolds/shoestring
cd shoestring
claude
```

**2. Set up this Mac, once.** The agent asks which subscription you use and shows each change before it writes. You handle the sign-ins.

```text
set up
```

**3. Add your project.** Name your local checkout. The agent asks for the command that checks a branch, such as `npm test`.

```text
add /path/to/your/repo
```

**4. Say what must be true, and what to leave alone.** For example:

```text
The search finds a product when one letter is wrong. Do not touch the payment code.
```

Ask for the "overview" at any time. A program prints it, and no model is asked. This one comes from a test run with made-up projects, cut after the first:

```text
WAITS FOR YOU: 1
 lighthouse: 31 Dec: May the app keep maps for 30 days? It
   needs 200 MB.

TEAPOT-SHOP working, threads at work: 1
 teapot-shop : Checkout in two steps
   now 12 One page for address and payment
   handed over, not merged:
     13 (#41) Keep the basket after a reload
 teapot-shop : Search that forgives typos
   next 14 Accept one wrong letter
```

Say "You may merge pull requests here" when you trust it that far. Say "Finish" to stop taking new work and save progress. Keep the terminals open until the workers finish and the programs exit. Tomorrow, open a new session in the same folder and choose your project by name.

## Where it stands

Shoestring is young. It has one author, who is its only user so far, and no release yet. It runs on macOS only.

<details>
<summary><b>What is tested, and what is not yet</b></summary>

- **A private repository with only `main`, and a single vendor:** both fit, and both were tested with local repositories and stand-ins, not yet on GitHub.
- **A night without you** needs Claude as the lead. ChatGPT can lead too, [with you at the terminals](orchestrator/README.md#supervised-codex).
- **Long checks** of a private project run on your Mac. Those of a public one can also run on GitHub.
- **Cost:** a [report](machine/README.md#what-a-merged-pull-request-costs) shows the list price of a merged pull request, and the part that went into running the factory.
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
