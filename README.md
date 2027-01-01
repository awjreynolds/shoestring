# Shoestring

Give a coding agent a goal. The agent splits the work into jobs, starts workers in separate Git worktrees and arranges a review. You decide whether to allow merges.

You need a Mac with macOS 13 and Python 3.13 or newer, [T3 Code](https://t3.codes/download), a project on GitHub and one subscription to Claude or ChatGPT. T3 Code runs the worker threads and reports usage. Long checks of a private project run on your Mac; those of a public one can also run on GitHub.

It is young. There is no release yet, and only its author has used it.

Shoestring uses AI only where judgement is needed. Everything else is a program. This does not hold for [each step](ROADMAP.md) yet. What it costs to run the factory is shown, as a part of the cost of each merged pull request.

It also fits a private repository with only `main`, and a single vendor: a fresh thread then reviews each change. Both were tested with local repositories and stand-ins, not yet on GitHub.

1. Run `git clone https://github.com/awjreynolds/shoestring`. Its path may hold no space. In that folder, the factory folder, run `claude` or `codex`. Codex needs your help watching the terminals and running reminders. See [Start](orchestrator/README.md#start).
2. Say “set up”. The agent asks which subscription you use and shows the changes before writing. You handle sign-ins.
3. Say “add /path/to/repo”. Replace the path with your checkout, the local Git folder of your project. Give the command you use to check a branch, such as `npm test`.
4. Describe the first job and what to leave alone. Say “Finish” to stop taking new work and save progress. Keep the terminals open until the workers finish and the programs exit.

Tomorrow, open a new session in the factory folder and choose your project by name.

Once there are releases, a session asks before updating the factory. To return to the previous version, run `python3 -B update.py back`.

The [project guide](orchestrator/README.md) covers permissions, saved work and recovery.
