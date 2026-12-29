# Command output

On success the commands below write one JSON object to stdout and exit 0.
The examples come from a single local handoff on a scratch feature branch.
The task is `neg`, and the two actors are `a` and `b`. Commit IDs, times
and the Python path will depend on the checkout and machine.

## Checkpoints: `draft` and `validate`

`draft` prints a checkpoint. `validate` checks a supplied checkpoint against
the checkout and prints the checkpoint itself, not just a success flag.
Here is the output shared by both commands for the same work:

```json
{
  "base": "a6583f6ca1cc26985ceae4037b8a105c898dd9a4",
  "blockers": [],
  "branch": "feature/negative-totals",
  "completed": [
    "valid"
  ],
  "head": "10f276e133e5a6a0fbd34c7d6df5f61c44ef6190",
  "next": {
    "kind": "test",
    "path": "tests/test_calc.py"
  },
  "owner": "a",
  "pending": [
    "negative"
  ],
  "scope": ".",
  "task": "neg",
  "tests": {
    "negative": "fail",
    "valid": "pass"
  },
  "version": 1
}
```

- `version` identifies the checkpoint format. `task` and `owner` identify the work and its current holder.
- `branch`, `base`, `head` and `scope` describe the Git history and directory being handed off.
- `completed` and `pending` list criteria. `tests` maps IDs to results; `blockers` lists obstacles.
- `next` gives the kind of action and its path, or is `null` when done.

## Queue writes

Each write returns `task`, `owner`, `generation` and `status`.
Use the returned generation for the next operation that takes one.
Here are the five responses in order, one per line:

```jsonl
{"generation": 1, "owner": "a", "status": "active", "task": "neg"}
{"generation": 2, "owner": "a", "status": "interrupted", "task": "neg"}
{"generation": 3, "owner": "b", "status": "active", "task": "neg"}
{"generation": 4, "owner": "b", "status": "active", "task": "neg"}
{"generation": 5, "owner": "b", "status": "done", "task": "neg"}
```

1. `init` registers the task at generation 1.
2. `interrupt` makes it available to another actor. The owner is still `a`.
3. `claim` transfers it to `b`.
4. `save` records unfinished work and advances the generation even though ownership stays the same.
5. `finish` records the final checkpoint and marks the task done.

## Reading the queue

Neither read advances the generation.

### `inspect`

After the interrupt, `inspect neg` shows the task, owner, generation and
status, plus the checkpoint's `head`, its update time (`checkpointed_at`)
and the actors still available (`available`):

```json
{
  "available": [
    "b"
  ],
  "checkpointed_at": "2026-12-29T05:13:30.522889+00:00",
  "generation": 2,
  "head": "10f276e133e5a6a0fbd34c7d6df5f61c44ef6190",
  "owner": "a",
  "status": "interrupted",
  "task": "neg"
}
```

### `resume`

After the claim, `resume neg b 3` returns the verified checkpoint **at the
top level**, plus `generation`, `status`, `checkpointed_at` and `next_argv`.
The last field is a suggested argument list for a test, or `null` if
the next step isn't a test. Review the changes before running it.

```json
{
  "base": "a6583f6ca1cc26985ceae4037b8a105c898dd9a4",
  "blockers": [],
  "branch": "feature/negative-totals",
  "checkpointed_at": "2026-12-29T05:13:30.656490+00:00",
  "completed": [
    "valid"
  ],
  "generation": 3,
  "head": "10f276e133e5a6a0fbd34c7d6df5f61c44ef6190",
  "next": {
    "kind": "test",
    "path": "tests/test_calc.py"
  },
  "next_argv": [
    "/usr/bin/python3",
    "-B",
    "-m",
    "unittest",
    "discover",
    "-s",
    "tests",
    "-p",
    "test_calc.py"
  ],
  "owner": "b",
  "pending": [
    "negative"
  ],
  "scope": ".",
  "status": "active",
  "task": "neg",
  "tests": {
    "negative": "fail",
    "valid": "pass"
  },
  "version": 1
}
```

## Errors

After the save, repeating `resume neg b 3` exits **2**, leaves stdout
empty and writes this line to stderr:

```text
patchferry: stale lease generation
```

With `--errors json` before the command, the same error still goes to
stderr with exit status 2. Read `error` and `exit_code`; `details` is optional.

```json
{"error": "stale lease generation", "details": {"current": 4, "given": 3}, "exit_code": 2}
```

See the [guide](guide.md) for the corresponding commands and how to recover.
