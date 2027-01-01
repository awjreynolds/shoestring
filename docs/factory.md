# Shoestring factory guide

[Shoestring](../README.md) · [Verification](#verification) · [Improvement loops](#improvement-loops) · [Operation](#operation)

Use the examples below to check a factory of your own. The commands run from the Shoestring checkout. The tests use local substitutes for GitHub and T3 Code.

## From a brief to a merge

For each job, the [lead](../orchestrator/rules.md#work) records the outcome and the limits. The [dispatcher](../loop/dispatch.py) reads the queue. The [brief program](../loop/brief.py) adds the project rules and the hand-over command.

| Record | Contents | Reason |
| --- | --- | --- |
| Roadmap | Path and commit ID | A later edit needs your approval. |
| Job | Base commit or branch of a previous job | The dispatcher waits for the correct base. |
| Job on hold | Reason and next step | The lead knows how to resume work. |
| [Hand-over](../loop/handover.py) | Pull request and head commit | The watcher checks the result for this commit. |
| [Approval](../loop/README.md#what-it-merges) | Repository, base branch and head commit | A new head commit needs a new approval. |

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

Repeat the [random test](../loop/test_stream_orders.py).

```sh
python3 -B loop/test_stream_orders.py
```

A failure gives a seed and a sequence of events. The test also rejects a run with too few comparisons.

### A check to copy

In this example, the test process skips all tests and exits with code zero. The [Shoestring test runner](../door/joined.py) rejects this result. The [test for an empty run](../door/test_joined.py) must detect a change to this rule.

1. Run this command on the original code.

   ```sh
   python3 -B door/test_joined.py \
     -k runs_nothing
   ```

2. If the test passes, apply this change to `door/joined.py` in a separate checkout.
3. In the separate checkout, run the same test.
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

Run the [test with two branches](../loop/test_merge_when_green.py).

```sh
python3 -B \
  loop/test_merge_when_green.py \
  -k green_alone
```

The [test setup](../loop/merge_world.py) creates local Git repositories. Each branch adds a file with the value one. The check adds the values from all `part-*` files.

The test requires both results below.

- The merge program merges only the first branch.
- The log for the second branch contains `FAIL total 2`.

A successful test confirms the refusal. The test does not merge a pull request on GitHub.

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

If a program now enforces a written project rule, remove the rule from the brief. For a repeated manual task, compare the number of actions before and after the change.

### Cost and quality

The [cost report](../machine/README.md#what-a-merged-pull-request-costs) divides the total token cost at API list prices by the number of merged pull requests. Sessions outside worktrees count as factory costs. The calculation includes costs on days without a merge.

1. Compare the cost per merged pull request for equal amounts of work.
2. Compare the share of reviews with faults.
3. Check how often a failed check cancelled an approval.
4. If a model has no price, exclude the incomplete estimate from the comparison.

The report marks an incomplete price with `>`. API list prices do not measure your weekly allowance.

## Operation

- The [gauge](../delegation/README.md#what-is-left-decides) reports the allowance before each start. If no subscription for a vendor gives a usable value, the dispatcher waits.
- The [build queue](../machine/README.md) limits builds. A slot stays in use until the last process in the group ends. A process outside the group does not count towards this limit.
- After a restart of the Mac, run `python3 machine/watch-memory.py start` in the Shoestring checkout. Without the memory alarm, the queue starts no builds.
- The [guard](../guard/README.md) refuses specific shell commands. A worktree does not isolate a worker from your accounts.
- For private projects, ordinary checks on GitHub use your account minutes. The author tested a single vendor and a private repository with local substitutes for external services.
- To see open questions, enter `overview`. To stop new work, enter `Finish`. The lead saves [a prompt for the next session](../orchestrator/README.md#stop-and-go-on-later).
