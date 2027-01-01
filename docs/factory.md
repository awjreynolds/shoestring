# Shoestring factory guide

[Shoestring](../README.md) · [Verification](#verification) · [Improvement loops](#improvement-loops) · [Operation](#operation)

You define the product. The AI lead uses the version of the roadmap you approve. For each requirement, you decide what evidence you need. A successful check tells you nothing about a requirement you omit.

## From a brief to a merge

The lead writes a [brief and a queue entry](../orchestrator/rules.md#work) for each job. The example uses `main` as the base branch. By default, a new project has no [permission for merges](../orchestrator/rules.md#limits).

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="../assets/job-dark.svg">
    <img src="../assets/job-light.svg" width="360" alt="The AI lead adds a job to the queue. The dispatcher starts a worker in T3 Code. The worker writes code in a Git worktree. If the check fails, the hand-over stops before the push.">
  </picture>
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="../assets/merge-dark.svg">
    <img src="../assets/merge-light.svg" width="360" alt="The reviewer reports faults. With your permission, the lead approves a commit. The merge program tests the change with main. If the head commit changes, GitHub refuses the merge.">
  </picture>
</p>

After the checks pass, the [hand-over](../loop/handover.py) pushes the branch and opens a pull request. The [watcher](../loop/stream.py) reports the result to the lead. Without your permission for merges, the pull request waits.

## Verification

The project supplies the [check command](../loop/project-check.py). You choose which requirements need a test or a proof.

### Checks in Shoestring

| Method | Detects | Does not detect |
| --- | --- | --- |
| [Types](../factory_settings.py) | A number in place of a path | A path to the wrong project |
| [Lint](../ruff.toml) | An unused import | A wrong result |
| [Example](../door/test_joined.py) | A file with only skipped tests | A weak assertion |
| [Random inputs](../loop/test_stream_orders.py) | A result for the wrong commit | A fault outside the sample |
| [Deliberate faults](../door/faults.toml) | A test with a false pass | A fault outside the list |

**A case from Shoestring.** The [watcher test](../loop/test_stream_orders.py) changes the order of events and simulates restarts. The test reduced a failure in the old watcher to these events.

1. A hand-over names a pull request without a commit ID.
2. A worker pushes a new commit.

The watcher reported the result for the new commit under the previous hand-over. If the hand-over omits the commit ID, the [watcher](../loop/stream.py) now reports `checks unknown`.

**Review.** If the other AI vendor has enough [weekly allowance](../delegation/fuel.py), the lead requests a reviewer from this vendor. Otherwise, a new thread from the same vendor does the review. The reviewer looks for cases the worker missed.

The [review brief](../orchestrator/rules.md#work) asks the reviewer to make each test fail. Both agents might miss the same case. A review does not override a failed check.

### A check to copy

In this example, the test process skips all tests and exits with code zero. The [Shoestring test runner](../door/joined.py) rejects this result. The [test for an empty run](../door/test_joined.py) must detect a change to this rule.

1. Run the test on the original code.
2. If the test passes, put the fault below in a copy of the code.
3. Run the same test on the copy.
4. Confirm the test ran and failed.

```diff
- return "RED, no test ran"
+ return GREEN
```

The [fault test](../door/faults.py) counts assertion failures and other errors from tests which ran. The report identifies errors separately. The fault test excludes timeouts and import errors.

To repeat the full test, run this command in the Shoestring checkout.

```sh
python3 -B door/faults.py \
  door/faults.toml .
```

For your project, the lead puts a known fault in `check.patch`. The [project check](../orchestrator/check-project.py) requires a failure with the patch and a pass without the patch. A change to the command or the patch requires a new run.

### The merge check

The lead [approves a head commit](../loop/README.md#what-it-merges) for a specific base branch in a specific repository. If a worker pushes a new commit, the old approval no longer applies.

In a [test of the merge program](../loop/test_merge_when_green.py), each branch adds a file. Each file passes the check alone. The sum of the values in both files exceeds the [limit](../loop/merge_world.py). The merge program merges the first branch and rejects the second.

GitHub checks the head commit at the merge. The base branch might change after the last check. After the merge, the program [compares the trees](../loop/merge-when-green.py). A difference stops further merges. The program does not undo the merge.

### Formal verification

| Method | Evidence | Limit |
| --- | --- | --- |
| TLA+ model | In a trial, the model exposed races between programs at a restart. | A wrong assumption hid another race. The model does not run the program. |
| Lean proof | A compiler project used Lean to check proofs for all inputs in a theorem. | The theorem might omit a requirement. The proof applies only to the code in the theorem. |

The [merge program](../loop/merge-when-green.py) checks proof results for projects with Lean checks. The TLA+ trial was a separate experiment. A new project has neither check by default.

## Improvement loops

### A fault reaches review

The lead follows a [daily procedure](../orchestrator/improve.md#the-loop). The lead decides which check to add.

1. Record the cause of the fault and the first check able to detect the fault.
2. If the cause recurs or causes damage, add the earliest effective check.
3. Confirm the check fails on the old commit.
4. Confirm the check passes after the repair.
5. After an equal amount of work, compare fault rates for the same cause.
6. If the rate does not fall, remove the change.
7. If you remove the change, select a different check.

The same procedure applies to Shoestring. A repeated manual task becomes a setting or a program. The lead still counts these tasks and faults. The [roadmap](../ROADMAP.md#how-we-improve-it) includes a plan to automate the count.

### Automatic checks

| Trigger | Response | Next check |
| --- | --- | --- |
| A subscription reaches its reserve. | The [gauge](../delegation/README.md#what-is-left-decides) blocks new workers on this subscription. | Before the next start, the dispatcher checks the allowance again. |
| The code on disk changes. | The [program](../loop/README.md#new-code-on-disk) restarts after a successful trial load. | `rounds.py` compares the code in use with the code on disk. |

The [loop programs](../loop/README.md) restart between rounds when the files are stable. A successful load does not test behaviour.

### Decisions after a check

**Cost.** The [cost report](../machine/README.md#what-a-merged-pull-request-costs) divides the total token cost at API list prices by the number of merged pull requests. Sessions outside worktrees count as factory costs. The report omits other Macs and extra home folders.

The lead uses the report and the log to find repeated work. The [roadmap](../ROADMAP.md#lower-cost-per-result) sets a condition for a cheaper model. The cost per merged pull request must fall without an increase in the fault rate.

**Models.** When a new model appears or the evidence gets old, a [program](../delegation/delegation.py) requests research. The lead compares results for the same benchmark version at the same effort. You decide whether to [change the policy](../delegation/research.md).

**Design review.** On request, an agent proposes a design. An agent from the other vendor looks for faults in the proposal. The first agent revises the design. You decide whether to accept the revision. The [model policy](../delegation/README.md#the-policy) supports this optional review.

## Operation

- The [dispatcher](../loop/dispatch.py) waits for the base and an available subscription. A job on hold needs a reason and a next step.
- Projects share a [build queue](../machine/README.md). A slot stays in use until the last process in the group ends. A process outside the group does not count towards this limit.
- After a restart of the Mac, run `python3 machine/watch-memory.py start` in the Shoestring checkout. Without the memory alarm, the queue starts no builds.
- The [guard](../guard/README.md) refuses specific shell commands. A worktree does not isolate a worker from your accounts.
- For private projects, long checks run on the Mac. Ordinary checks on GitHub use your account minutes. The author tested a single vendor and a private repository with local substitutes for external services.
- To see open questions, enter `overview`. To stop new work, enter `Finish`. The lead saves [a prompt for the next session](../orchestrator/README.md#stop-and-go-on-later).
