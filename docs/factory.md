# Shoestring factory guide

[Shoestring](../README.md) · [Verification](#verification) · [Improvement loops](#improvement-loops) · [Operation](#operation)

Use the examples below to check a factory of your own. The commands run from the Shoestring checkout. The tests use local substitutes for GitHub and T3 Code.

## From a brief to a merge

For each job, the [lead](../orchestrator/rules.md#work) records the outcome and the limits. The [dispatcher](../loop/dispatch.py) reads the queue. The [brief program](../loop/brief.py) adds the project rules and the hand-over command.

| Record | Contents | Reason |
| --- | --- | --- |
| Roadmap | Path and commit ID | You must give approval for a later edit. |
| Job | Base commit or branch of a previous job | The dispatcher waits for the correct base. |
| Job on hold | Reason and next step | The lead knows how to resume work. |
| [Hand-over](../loop/handover.py) | Pull request and head commit | The watcher checks the result for this commit. |
| [Approval](../loop/README.md#what-it-merges) | Repository, base branch and head commit | For a new head commit, the lead must give approval again. |

## Verification

### Checks in Shoestring

| Method | Detects | Does not detect |
| --- | --- | --- |
| [Settings reader](../factory_settings.py) | A number in place of a path | A path to the wrong project |
| [Lint](../ruff.toml) | An unused import | A wrong result |
| [Example](../door/test_joined.py) | A file with only skipped tests | A weak assertion |
| [Random inputs](../loop/test_stream_orders.py) | A result for the wrong commit | A fault outside the sample |
| [Deliberate faults](../door/faults.toml) | A test with a false pass | A fault outside the list |

**A case from Shoestring.** The [watcher test](../loop/test_stream_orders.py) changes the order of events and simulates restarts. The test reduced a failure in the old watcher to these events.

1. A hand-over names a pull request without a commit ID.
2. A worker pushes a new commit.

The watcher reported the result for the new commit under the previous hand-over. If the hand-over omits the commit ID, the [watcher](../loop/stream.py) now reports `checks unknown`.

Run the [random test](../loop/test_stream_orders.py).

```sh
python3 -B loop/test_stream_orders.py
```

A failure gives a seed and a sequence of events. The test also rejects a run with less than the minimum number of comparisons.

### A check to copy

In this example, the test process skips all tests and exits with code zero. The [Shoestring test runner](../door/joined.py) rejects this result. The [test for an empty run](../door/test_joined.py) must detect a change to this rule.

1. Run this command on the original code.

   ```sh
   python3 -B door/test_joined.py \
     -k runs_nothing
   ```

2. If the test passes, apply this change to `door/joined.py` in a second checkout.
3. In the second checkout, run the same test.
4. Make sure that the test ran and failed.

```diff
- return "RED, no test ran"
+ return GREEN
```

The [fault test](../door/faults.py) counts assertion failures and other errors from tests that ran. The report identifies errors separately. The fault test does not count timeouts and import errors.

For the full test, run this command in the Shoestring checkout.

```sh
python3 -B door/faults.py \
  door/faults.toml .
```

For your project, the lead puts a known fault in `check.patch`. The [project check](../orchestrator/check-project.py) must fail with the patch and pass without the patch. After a change to the command or the patch, run the check again.

### The merge check

Run the [test with two branches](../loop/test_merge_when_green.py).

```sh
python3 -B \
  loop/test_merge_when_green.py \
  -k green_alone
```

The [test setup](../loop/merge_world.py) creates local Git repositories. Each branch adds a file with the value one. The check adds the values from all `part-*` files.

The test must give these two results.

- The merge program merges only the first branch.
- The log for the second branch contains `FAIL total 2`.

The test does not merge a pull request on GitHub.

### Formal verification

| Method | Evidence | Limit |
| --- | --- | --- |
| TLA+ model | In a trial, the model exposed races between programs at a restart. | A wrong assumption hid another race. The model does not run the program. |
| Lean proof | A compiler project used Lean to check proofs for all inputs in a theorem. | The theorem can omit a requirement. The proof applies only to the code in the theorem. |

The [merge program](../loop/merge-when-green.py) checks proof results for projects with Lean checks. The TLA+ trial was an experiment. A new project has neither check by default.

## Improvement loops

### A fault reaches review

The lead follows a [daily procedure](../orchestrator/improve.md#the-loop). The lead decides which check to add.

1. Record the cause of the fault and the first check that can find the fault.
2. If the cause occurs again or causes damage, add the earliest effective check.
3. Make sure that the check fails on the old commit.
4. Make sure that the check passes after the repair.
5. After an equal amount of work, compare fault rates for the same cause.
6. If the rate does not fall, remove the change.
7. If you remove the change, select a different check.

If a program now enforces a written project rule, remove the rule from the brief. For a repeated manual task, compare the number of actions before and after the change.

### Cost and quality

The [cost report](../machine/README.md#what-a-merged-pull-request-costs) divides the total token cost at API list prices by the number of merged pull requests. Sessions outside worktrees count as factory costs. The calculation includes costs on days without a merge.

1. Compare the cost per merged pull request for equal amounts of work.
2. Compare the share of reviews with faults.
3. Check how often a failed check canceled an approval.
4. If a model has no price, do not use the incomplete estimate.

The report does not include other Macs or additional home folders. The report marks an incomplete price with `>`. API list prices do not measure your weekly allowance.

## Weekly quota

The [quota check](../delegation/fuel.py) calculates an even pace for each subscription. At an even pace, the percentage of the quota left equals the percentage of the week left.

- **Normal.** The first available vendor in the [model policy](../delegation/policy.toml) supplies the worker.
- **Low quota.** At less than half the even pace, unless the rule before the reset applies, the quota check selects a vendor at normal pace if possible. If all vendors have low quota, the quota check keeps one available for critical work.
- **Before the reset.** In the last 48 hours, the quota check gives priority to a vendor above the even pace with more than 3% left. In the last 12 hours, more than 3% left is sufficient. If both qualify, the earlier reset has priority.
- **Reserve.** At 10% or less, a subscription gets no new workers unless the rule before the reset applies. If you record an [early reset](../delegation/README.md#what-is-left-decides), the quota check uses 1% in place of both 10% and 3%.

If the quota check cannot read any quota for a vendor, the dispatcher waits.

## Operation

- The [build queue](../machine/README.md) limits builds. The queue holds a slot until the last process in the group ends. The queue does not count processes outside the group.
- After a restart of the Mac, run `python3 machine/watch-memory.py start` in the Shoestring checkout. Without the memory alarm, the queue starts no builds.
- The [guard](../guard/README.md) refuses specific shell commands of workers. A worktree does not isolate a worker from your accounts.
- For private projects, ordinary checks on GitHub use your account minutes. The author tested a single vendor and a private repository with local substitutes for external services.
- To see open questions, enter `overview`. To stop new work, enter `Finish`. The lead saves [a prompt for the next session](../orchestrator/README.md#stop-and-go-on-later).
