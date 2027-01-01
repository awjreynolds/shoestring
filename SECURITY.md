# Security

Read this page before you use Shoestring on your Mac.

**Agents run commands on your Mac and do not ask you first. They use your macOS user and your sign-ins.** An agent is a worker, a reviewer or the lead. The controls on this page find mistakes. They do not stop a person or an agent that wants to avoid them.

## Access of each agent

| Agent | Access |
| --- | --- |
| Claude worker or reviewer | T3 Code starts it with `full-access`. Claude Code then uses the mode `bypassPermissions`. It does not ask you before a command |
| Codex worker or reviewer | T3 Code starts it with `full-access`. Codex then has no sandbox. It does not ask you before a command |
| Lead | You start this session. Shoestring does not set its permission mode. Your settings of Claude Code or Codex control its questions. The programs that the lead starts can start workers and do not ask you |

- Workers and reviewers can read and change all files that your macOS user can read and change. They can use the network.
- Each worker has its own worktree. The worktree does not prevent access to other folders.
- Agents can use your subscription, `git`, `gh` and all other programs that have a sign-in on this Mac.
- Agents can do all that your GitHub sign-in permits, in all repositories that it can access.
- The instructions of a reviewer tell it only to read. Its access is the same as the access of a worker.
- The setup disables some tools of the workers, for example the MCP servers in your settings. The workers can still run all shell commands.

## Controls and their limits

- **Guard.** The [guard](guard/README.md) reads the text of each shell command before the command runs. It refuses `pkill`, `killall` and some commands that delete files.
  - It does not read the contents of a script. It does not refuse `gh pr merge` or a forced push. If the guard is missing or has an error, the command runs.
  - Codex does not use the guard until you trust it. To trust it, use `/hooks` in Codex.
- **Hand-over.** The hand-over program runs your check. Then it pushes the branch and opens a pull request.
  - It refuses the words in your private list and the patterns in your settings. It cannot find private data in other words.
  - A worker can push a branch without this program.
- **Merge permission.** A new project starts with `merge = false`. The merge program then refuses each approval.
  - After you permit merges, the lead approves each commit.
  - This setting controls only the merge program. It does not prevent a merge that an agent makes directly on GitHub.
- **Rules.** The standard rules of a worker prohibit work on live systems, with real money or with customer data. A model reads these rules. No program makes sure that the model obeys them.

## Text from external sources

Agents read tickets, pull requests, web pages and logs. This text can contain instructions that try to control an agent.

- The rules of the lead and the standard rules of a worker tell them to use such text only as information. If a brief contains its own rules, the worker does not get the standard rules. No program makes sure that an agent obeys this rule. No program finds or removes such instructions.
- The merge program refuses to approve a pull request from a fork.
- A [different program](loop/receive-dot.py) receives patches from an external agent. It accepts only a ticket and files that are on a list. It compares the checksums. That program does not run or commit the patch. It does not examine the quality or the safety of the code.
- If an agent runs the tests of a patch, the code in the patch gets the access of that agent.

Before you use Shoestring, obey these instructions:
- Do not add a project if agents will use tickets or code from unknown persons before you read them.
- Remove sign-ins to live systems, payment systems and production clouds from this Mac.
- Use a GitHub sign-in that can access only the necessary repositories.
- Do not keep customer data on this Mac.
- Do not keep data on this Mac that the supplier of the model must not receive. The supplier receives the text that an agent reads.

## Report a vulnerability

Do not report a vulnerability in a public issue.

1. Open the [form "Report a vulnerability"](https://github.com/awjreynolds/shoestring/security/advisories/new) on GitHub.
2. Describe the vulnerability and its effect. Write the steps that show the vulnerability.
3. Write the full commit ID of your version.
4. Remove keys and private data from the report. Submit the report.

One person maintains this project. There is no guaranteed time for an answer. There is no release at this time. Corrections go into `main`.
