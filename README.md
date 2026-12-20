# PatchFerry

Hand off unfinished coding work at a verified Git commit and give the receiver a local lease for updating the checkpoint.

PatchFerry is a dependency-free Python CLI for developers and coding agents sharing a trusted machine. The checkpoint carries an exact branch and commit, pending and completed acceptance criteria, reported test results, and a scoped next action. SQLite serializes claims. A generation number fences writes from an old checkpoint owner.

## Two-minute quickstart

Requires Python 3.12+ and Git 2.43+ on PATH. Run from the extracted release directory.

```console
python -B demo.py
```

The demo creates a temporary calculator repo, records a failure, hands the task to a second checkout, reproduces the failure, and finishes after both tests pass. The demo drives both roles with a script.

```json
{"task": "calculator-demo", "recovered_exact_head": true, "reproduced_failing_test": "negative", "final_tests_passed": 2, "status": "done", "generation": 4}
```

## Use in a project

1. Commit partial work on a feature branch and leave a clean checkout. Keep the commits since the base within one directory, or use scope `.` when they span the repository's top-level directories.
2. Run `python relay.py --repo ./worktree draft --task ... --owner ... --pending ... --next-edit ...` to fill in the branch, commits and scope from Git (see the [agent quickstart](docs/agent-quickstart.md)), or fill out [sample-checkpoint.json](sample-checkpoint.json) by hand. Use full object IDs from Git and choose concise, descriptive criterion IDs. Keep the checkpoint JSON and SQLite database outside the checkout.
3. Initialize and interrupt as the sender. Replace paths and IDs for your project.

```console
python relay.py --repo ./worktree validate ./checkpoint.json
python relay.py --repo ./worktree --db ./queue.sqlite init ./checkpoint.json --allow sender --allow receiver --require accepts-valid --require rejects-negative
python relay.py --db ./queue.sqlite interrupt calculator sender 1
```

The receiver prepares a clean checkout of the named branch at the recorded commit. Inspect the queue when the generation is unknown or a previous response was lost.

```console
python relay.py --db ./queue.sqlite inspect calculator
python relay.py --repo ./receiving-checkout --db ./queue.sqlite claim calculator receiver 2
python relay.py --repo ./receiving-checkout --db ./queue.sqlite resume calculator receiver 3
```

Read the returned brief, inspect the code, and choose whether to run the suggested test. After committing progress, update the JSON with the receiving owner, new HEAD, and test state. Use `save` for unfinished work and `finish` once all required checks pass, with empty `pending` and `blockers` and `next: null`.

```console
python relay.py --repo ./receiving-checkout --db ./queue.sqlite finish calculator receiver 3 ./updated-checkpoint.json
```

Queue mutations return the new generation. `inspect`, `resume`, and `validate` are read-only. An interrupted actor stays ineligible for that task. Register enough actors for the handoffs you expect. Rotate to a new task if all registered actors become unavailable.

## What the checks cover

- Full Git object ID matches HEAD on the named branch. Revisions since base must be linear and confined to the declared directory.
- Claim and resume check the checkout. The task's criterion set, base, branch, and scope stay fixed across saves. Save and finish also require the new commit to descend from the previous checkpoint.
- SQLite compares owner and generation inside the write transaction. Competing claims produce one winner, and an uncommitted write rolls back when its process exits.
- Test outcomes are reports supplied by the sender or receiver. Every command except `check --run` only inspects Git and prints JSON, and none of them runs checkpoint text. Git runs only with the controls listed in the [threat model](SECURITY.md#git-invocation-controls). PatchFerry does not make an untrusted checkout safe to validate.

## Re-check claims before you continue

A receiving agent shouldn't trust "tests pass" just because the sender said so. `check` re-runs the checks your repository declares and compares each result with the checkpoint's claim.

1. Commit `.patchferry/checks.json` on a branch you control, such as `main`. It maps criterion IDs to Python modules:

```json
{"version": 1, "checks": {"accepts-valid": {"module": "unittest", "args": ["app.test_calculator"]}}}
```

2. The receiver previews the plan, then runs it:

```console
python relay.py --repo ./receiving-checkout check ./checkpoint.json --policy-ref main
python relay.py --repo ./receiving-checkout check ./checkpoint.json --policy-ref main --run
```

Each claim comes back as `verified`, `contradicted`, `unclaimed` (claimed `not_run`), `not_declared` (no check for it) or `error` (timeout or too much output). The summary line reads, for example, `1 of 2 claims verified; not verified: accepts-valid (claimed pass, observed fail)`. With `--run`, exit code 0 means every pass or fail claim was reproduced. Anything else exits 1, so hooks and CI can stop on it.

Commands come only from the policy ref you name, never from the checkpoint or the task branch. Running a check runs the sender's code, so read [check execution](SECURITY.md#check-execution) first.

Read the [threat model](SECURITY.md) before sharing a queue. See [benchmarks and prior art](BENCHMARKS.md) for the comparison with manual handoffs and transcript-oriented tools.

## Develop

```console
python -B -m unittest -v
python -B demo.py
python -B benchmark.py
```

[MIT license](LICENSE)
