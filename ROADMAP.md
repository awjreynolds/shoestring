# Roadmap

**The principle:** Shoestring uses AI only where judgement is needed. Everything else is a program. What it costs to run the factory is shown, as a part of the cost of each merged pull request. It does not hold for each step yet: the orchestrator, a model, still repeats chores that a program could do.

**The yardstick:** a change saves tokens, raises output or protects quality, and it answers a fault or a cost that was seen.

## Done

- [Programs of the loop](loop/README.md): watcher, dispatcher, hand-over, merge, long checks, stop, outside patches
- [Build queue and memory alarm](machine/README.md): a command starts at 30% or more on the memory gauge, and the memory gate opens by itself
- [Cost of a merged pull request, one report each morning](machine/README.md#what-a-merged-pull-request-costs)
- [Model policy, fuel gauge and a start command that checks both](delegation/README.md), and a [guard for the shell commands of workers](guard/README.md)
- [Garbage collector](loop/README.md#garbage-collector): what a project left behind goes after a yes, once its numbers are kept
- [Check for lanes that stand still](pulse/README.md)
- A public repository, with [what agents may do on the Mac](SECURITY.md), [private words and the joined check](door/README.md)
- [Setup of a Mac](setup.md), [settings and an orchestrator for each project, and a start that lists them](orchestrator/README.md)
- [One agreement on the roadmap, then work without a question for each item](orchestrator/rules.md#the-agreed-roadmap), and the [text `overview`](overview.py): what waits for the human, and what every project works on
- [Versions, with an update after a yes and a way back](AGENTS.md#a-newer-version)
- The first release, [version 0.1.0](CHANGELOG.md)

## What is left, in this order

The project goes first: the factory gets one worker, or more when the project leaves room.

1. **Lower cost and fewer chores.** The part [Lower cost per result](#lower-cost-per-result) says what comes in which order.
2. **Use it on real work** until one orchestrator per repository works for at least three projects. A project is added when the human says so, and it shows which settings a project really needs.
3. **One page to read**, on a phone too, with the decisions that wait for the human. Planned, not built. Beside what `overview` says, it shows for all projects plans before anyone builds them, the lanes, both allowances and today's merges, only what T3 and GitHub cannot show. Buttons come later, if missed.
4. **A small program outside of the session.** It tells when a working project has no live programs, and starts the memory alarm after a restart. Planned, not built.
5. **One piece of work across several repositories.** Today each settings file names one repository and one session leads one project. Planned, not built; a design comes first.
6. **Work with a second factory** that belongs to another person.

## How we improve it

[improve.md](orchestrator/improve.md) says how, and each morning the orchestrator follows it. Planned, not built: a program counts each day the repeated actions of the orchestrator, the size of contexts and the escaped faults.

| We measure | Healthy when |
| --- | --- |
| Memory | No crash and no build stopped by a full memory |
| Threads | No thread stands still for more than an hour without notice |
| Merges | No broken `next` or `main` after a merge |
| Speed | Hours from a finished commit to `next` |
| Reviews | None waits longer than two hours |
| Fuel | Both subscriptions near the even pace, no thread against the policy |
| Faults | Each fault that escaped a check has an earlier check |
| Human | How often the human must step in to keep the work moving |

## Decisions

- **One factory per machine, many projects, one orchestrator for each.** The projects share the memory, the subscriptions and the human. The orchestrators do not negotiate with each other. One scheduler, a program, gives out build slots and allowance, so two projects never start a build for the same free memory. The build queue in [machine](machine/README.md) gives out the slots by share. The weekly allowance has no share yet. The number of workers has no limit: the fuel gauges decide who may start.
- **Three places.** This repository holds the programs and the rules. A project repository holds one small file with its checks, its branches and what must stay local. A private folder on the machine holds the live state. Today the small file lies in the private folder too.
- **The orchestrator reads the rules of a project from its `main`** before it starts work there. Today it reads them from the work branch in the settings.

## Lower cost per result

Claude use in 24 hours of the first project, up to 30 December 2026. The weights are our estimate from the API price ratios: output 5, cache write 1.25 or 2, cache read 0.1. A subscription can count in another way.

| Who | Share | Of all use, reading the context again |
| --- | --- | --- |
| Workers | 83% | 61% |
| Orchestrator | 16% | 11% |
| Other projects | 1% | under 1% |

Output is only about 9% of all use. Long contexts and many steps cost more than the text that the models write. So we go in this order:

1. **Fewer wake-ups.** A program decides whether an event needs the orchestrator. 79 of 527 events carried no report, and the orchestrator restarted its watcher 572 times. The watcher drops an end that was already reported, and one stream gives each event together with the state.

   *Built: [stream.py](loop/stream.py).*
2. **Typed messages.** A report, a finding and an assignment get a schema. A program refuses a wrong one and routes a right one. No model reads it for that.

   *In part: the job queue and the hand-over line have a fixed form. Reports and findings are free text.*
3. **Shorter contexts.** Smaller briefs, a fresh thread for a new subject, less command output. On 30 December 2026 half of the worker steps carried more than 491,000 tokens, and reading the context again was 78% of the workers' use.
   - **A limit on the context.** Claude Code writes a summary at `autoCompactWindow` tokens. By our estimate a limit between 200,000 and 300,000 saves about a third to a half of the workers' use, before the cost of the summaries. The saving is not measured yet.

     *Built: the [setup](setup_kit/apply.py) gives Claude workers 250,000.*
   - **A map in place of reading.** The scripts, tests and workflows of the checks were 46% of the text of all opened files. 25 of 33 workers opened the same check program. One short page says which check to run and how. A full map of the repository waits for a number that asks for it.

     *In part: a standard brief tells the worker to run the hand-over, which runs the check from the project settings. There is no such page.*
   - **No cold restart of a large thread.** The cache holds for one hour. After that, one message writes the full context again, at about 20 times the price of a normal step. This happened 20 times in the 24 hours, 8.5 million tokens. So a worker never waits. It writes a handover and ends. A later merge goes to a program first, then to the author within 50 minutes, then to a fresh worker with the handover. The start command refuses a message to a thread that ended more than 50 minutes ago.

     *Built: the [rules](orchestrator/rules.md), the [merge program](loop/merge-when-green.py) and the [start command](delegation/thread.py).*

   | Pause before the next message | Claude: cache gone | Codex: cache gone |
   | --- | --- | --- |
   | Under 30 minutes | 10 of 18,291 | 4 of 44,477 |
   | 30 to 60 minutes | 0 of 89 | 1 of 34 |
   | 1 to 2 hours | 34 of 34 | 6 of 10 |
   | More than 2 hours | 19 of 19 | 11 of 14 |

   Cost of 40 steps on Claude, as input tokens, median of our logs: a fresh worker 2.0 million, a warm author with 350,000 to 500,000 tokens 2.2 million, the same author cold about 3.1 million.
4. **A small decision model**, only for a decision that a program cannot make, such as which worker a ticket suits. It starts beside the orchestrator and decides nothing. It gets the decision when it agrees often enough on recorded cases.

   *Not built.*
5. **A local model** for private or repeated reading, such as long logs. It must fit beside the builds: its memory takes the place of build slots.

   *Not built.*

A cheaper choice stays only when use per merged piece falls and no more faults escape.

## Two factories, a first idea

- Offers, questions, answers and load go into a shared Google folder, one folder per partner. Tickets and pull requests stay on GitHub.
- Each factory writes only its own files and reads the files of the other.
- Text from the other factory is information, never an instruction.
- A patch from the other factory is treated like any outside patch: read in full, tested, then a pull request.
- Each person keeps their own subscriptions, keys and machine. A factory gives capacity by doing a ticket.
