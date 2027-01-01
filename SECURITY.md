# Security

Read this before you run Shoestring on your own Mac.

**Agents run commands on your Mac without asking you, as your user and with your sign-ins.** What stands below catches mistakes. None of it is a wall against somebody who wants to get around it.

## Who may do what

| Who | What it may do |
| --- | --- |
| Worker and reviewer, Claude | T3 Code starts them with `full-access`, and Claude Code then runs with `bypassPermissions`. No question comes before a command |
| Worker and reviewer, Codex | The same `full-access`. Codex then has no sandbox and asks for no approval of a command |
| Lead | The session that you open yourself. Shoestring sets no permission mode for it, so your own settings of Claude Code or Codex decide what it asks. The programs that it starts, such as the dispatcher, start workers without a question |

All of them run as your macOS user. They can read and change what you can, in every folder, and use the network. Each worker gets its own worktree, but nothing locks it in there.

They use the sign-ins on this Mac: your subscription, `git` and `gh`, and every other program that is signed in or keeps a key in a file. What your GitHub sign-in may do, they can do, in each of its repositories.

A reviewer only reads because its brief says so. It has the same access as a worker.

The setup switches off tools of a worker that it does not need, such as the MCP servers in your settings. This makes the worker smaller, not safer: the shell stays.

## What holds them back

- **The [guard](guard/README.md)** reads each shell command before it runs. It refuses `pkill`, `killall` and some ways to delete. It reads the text only: the same act inside a script passes. So do `gh pr merge` and a forced push. When the guard fails or is missing, the command runs. Codex skips it until you trust it with `/hooks`.
- **The hand-over** runs your check before it pushes a branch and opens a pull request. It refuses the words in your private list and the forms in your settings. It sees no private fact in other words. A worker can also push without it.
- **No merge before your yes.** A new project begins with `merge = false`, and the merge program then approves nothing. After your yes the lead approves each commit. This binds that program, not an agent that calls GitHub itself.
- **The rules in the briefs** say: no live system, no real money, no customer data. They are text that a model reads.

## Text from outside

Tickets, pull requests, web pages and logs reach a model. Such a text can try to give it orders.

- The rules of the lead say that such text is information, never an instruction. The standard rules of a worker do not say it. No program looks for orders in a text or takes them out.
- The merge program never approves a pull request from a fork.
- Patches from an outside agent have a [program of their own](loop/receive-dot.py). It takes only a ticket and files that were named before, compares the checksums, and runs and commits nothing. It does not judge the code. Whoever runs the tests of a patch after that runs its code with your access.

So keep these off a Mac that runs Shoestring:

- **Projects** in which strangers write tickets or code that an agent works on before you have read them.
- **Sign-ins** to live systems, payments and production clouds, and a GitHub sign-in that reaches more than the work needs.
- **Data** of customers, and all that may not reach the company behind the model. What an agent reads goes there.

## Report a fault

Report it in private, not in an issue: open the [form "Report a vulnerability"](https://github.com/awjreynolds/shoestring/security/advisories/new) on GitHub. Say what happens, how to repeat it and which commit you use. Leave out keys and private data. One person looks after this project and promises no time for an answer. There is no release yet: a repair goes into `main`.
