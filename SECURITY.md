# Security

Read this page before you use Shoestring on your Mac.

**Agents run commands on your Mac and do not ask you first. They use your macOS user and your sign-ins.** An agent is a worker, a reviewer or the lead. The controls on this page find mistakes. They do not stop a person or an agent that wants to avoid them.

## Access of each agent

We saw these modes with T3 Code on 1 January 2027. Shoestring does not select them, and they can change.

| Agent | Access |
| --- | --- |
| Claude worker or reviewer | T3 Code starts it with `full-access`. Claude Code then uses the mode `bypassPermissions`. It does not ask you before a command |
| Codex worker or reviewer | T3 Code starts it with `full-access`. Codex then has no sandbox. It does not ask you before a command |
| Lead | You start this session. Your settings of Claude Code or Codex control its questions. The programs that the lead starts can start workers and do not ask you |

To see the modes on your Mac, run `t3 thread list --json` in the folder of your project. Read the value of `runtimeMode`. While a Claude worker runs, run `ps axo command` and find `--permission-mode`.

- Workers and reviewers can read and change all files that your macOS user can read and change. They can use the network. A separate worktree does not prevent this.
- Agents can use your subscription, `git`, `gh` and all other programs that have a sign-in on this Mac. They can do all that your GitHub sign-in permits, in all its repositories.
- A reviewer must not change the code that it reads. Only its instructions tell it this. Its access is the same as the access of a worker.
- The setup makes workers with fewer tools. It does not change a worker that you made, or disable tools that you add later. All workers can run shell commands.
- **Agents can change Shoestring itself.** If a file of a running program changes, the program loads the new code and starts again. It does not ask you.

## Controls and their limits

- **Guard.** The [guard](guard/README.md) reads the text of the shell commands of workers. It refuses `pkill`, `killall` and some commands that delete folders. It prevents mistakes. It is not a lock.
  - It does not read the commands of the lead or of your own sessions. It does not read the contents of a script. It has no rule against `gh pr merge` or a forced push. If the guard is missing or has an error, it refuses nothing.
  - A Codex worker does not use the guard until you trust it. The [setup](setup.md) gives you the command for this.
- **Hand-over.** This program runs the check of your project. Then it pushes the branch and opens a pull request. A worker can push without it.
  - It looks for private words in the pull request text, the commit messages and the lines that the full branch adds.
  - **It does not examine earlier versions of a file.** If one commit adds a secret and the next commit removes it, the push sends the secret to GitHub.
  - It does not examine file names or binary files. It cannot find private data in other words.
- **Merge permission.** A new project starts with `merge = false` in the file `grants.md`. This line controls only the [merge program](loop/README.md#merge-program).
  - **Agents can change this file.** The program does not know who changed it.
  - It does not control `gh pr merge`, [land.py](door/land.py) or [joined.py](door/joined.py). An agent can merge with each of them.
  - After you permit merges, the lead approves one commit. If the program then joins the newest base, it can move the approval to the new commit. It does not ask again.
- **Rules.** The standard rules of a worker prohibit work on live systems, with real money or with customer data. A model reads these rules. No program makes sure that the model obeys them.

## Text and code from external sources

Agents read tickets, pull requests, web pages and logs. This text can contain instructions that try to control an agent.

- The rules of the lead and the standard rules of a worker tell them to use such text only as information. No program makes sure that they obey. No program finds or removes such instructions.
- A worker does not get the standard rules if its brief has a line that starts with `RULES`. An update does not change the rules of an existing project.
- **Text from a fork can reach the lead before a person reads the pull request.** If a check on GitHub fails, the merge program copies its name or parts of its log into the notes of the lead.
- The merge program and `land.py` refuse to merge a pull request from a fork. `joined.py` does not.
- A [different program](loop/receive-dot.py) receives patches from an external agent. It compares the files and the checksums with a list. It does not run the patch, and it does not examine the safety of the code.
- **The code of a project runs with your access.** This is true for its check, its tests and its push hook. The check and the hook can run before the first job starts. The lead also obeys the rules in the repository.

Before you use Shoestring, obey these instructions:

- Add only a project that you trust. Read its rules, its check and its push hook first.
- Do not add a project if agents will use tickets or code from unknown persons before you read them.
- Remove sign-ins to live systems, payment systems and production clouds from this Mac.
- Use a GitHub sign-in that can access only the necessary repositories.
- Do not keep customer data on this Mac.
- Do not keep data on this Mac that the supplier of the model must not receive. The supplier can receive your messages, the files that an agent reads and the output of its commands. No program removes private words from them.

## Report a vulnerability

Do not report a vulnerability in a public issue.

1. Open the [form "Report a vulnerability"](https://github.com/awjreynolds/shoestring/security/advisories/new) on GitHub.
2. Describe the vulnerability and its effect. Write the steps that show it, and the full commit ID of your version.
3. Remove keys and private data from the report. Submit the report.

One person maintains this project. There is no guaranteed time for an answer. Corrections go into `main`, and a later release carries them.
