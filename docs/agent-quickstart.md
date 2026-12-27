# Agent quickstart

**Hit your usage limit halfway through a fix? Hand the task to another agent, Claude Code to Codex or back, at a verified commit.** PatchFerry hands off the *work*, not the chat: the receiver resumes on the recorded branch and commit, sees which acceptance criteria are done and which are pending, reproduces the last failing test, and holds a lease that fences out the previous owner. Chat-context tools tell the next agent what you said; PatchFerry checks that the code is where you said it is.

This page is for a coding agent (Claude Code, Codex, Cursor, Aider, a LangGraph node) or the developer configuring one. It covers the two moments PatchFerry is for: stopping before the work is done, and picking up work someone else stopped.

You need Python 3.12+ and Git 2.43+. PatchFerry has no dependencies.

```console
python -m pip install patchferry      # or: pipx install patchferry
patchferry --version
```

Without installing, `python relay.py` from a [release](https://github.com/pedroplmz/patchferry/releases) works the same way.

## Before you start: one clean feature branch

- Commit your work on a feature branch (not `main`, `master` or `HEAD`) and leave `git status` empty.
- Every commit since the base touches files inside one directory, the `scope`. Use `.` when your changes span top-level directories, such as `src/` and `tests/`. Hidden paths such as `.github/` are outside every scope.
- Keep the checkpoint JSON and the SQLite queue outside the checkout, for example in `../handoff/`.

## When you have to stop

1. Commit what you have, even if tests fail.
2. Write a checkpoint. `draft` is not in version 0.1.1 on PyPI yet: install from this repository to use it (`pip install git+https://github.com/pedroplmz/patchferry`), or write the file by hand as shown below. `draft` reads the branch, head, base and scope from Git, so you only state the criteria and the next step:

```console
patchferry --repo . draft --task fix-negative-totals --owner claude \
  --done accepts-valid --result accepts-valid=pass \
  --pending rejects-negative --result rejects-negative=fail \
  --next-test app/test_calculator.py > ../handoff/checkpoint.json
```

`base` defaults to the task's recorded base when `--db` names a queue that holds the task, and otherwise to the merge base with `origin/HEAD`, `main` or `master`, skipping any of those that is your own branch (as `origin/HEAD` is after `git clone --branch`); pass `--base <commit>` to choose it yourself. `scope` defaults to the deepest directory every commit since `base` stays in, or `.` when there is none. When it picks `.`, it prints one line on stderr naming the top-level files and directories that forced it. Scope is fixed once the task is registered, so pass `--scope` then if a stray file widened it. Every completed criterion needs a `--result`: `draft` never records a pass you didn't observe. It prints only checkpoints that `validate` accepts, so commit first and keep `git status` empty.

To write it by hand instead, use full 40-character commit IDs from `git rev-parse`:

```json
{
  "version": 1,
  "task": "fix-negative-totals",
  "owner": "claude",
  "branch": "feature/negative-totals",
  "base": "<commit before your first change>",
  "head": "<output of git rev-parse HEAD>",
  "scope": "app",
  "completed": ["accepts-valid"],
  "pending": ["rejects-negative"],
  "tests": {"accepts-valid": "pass", "rejects-negative": "fail"},
  "next": {"kind": "test", "path": "app/test_calculator.py"},
  "blockers": []
}
```

Criterion IDs are short names for acceptance checks. `tests` holds what you observed (`pass`, `fail`, `not_run`); PatchFerry records it, it does not run it. `next` is the one action you would take next: `test` a Python file or `edit` a file, inside `scope`.

3. Validate, register and release the task.

```console
patchferry --repo . validate ../handoff/checkpoint.json
patchferry --repo . --db ../handoff/queue.sqlite init ../handoff/checkpoint.json \
  --allow claude --allow codex --require accepts-valid --require rejects-negative
patchferry --db ../handoff/queue.sqlite interrupt fix-negative-totals claude 1
```

Every queue change prints the new `generation`. You need the current one for your next write.

## When you pick up work

```console
patchferry --db ../handoff/queue.sqlite inspect fix-negative-totals
git clone --branch feature/negative-totals <source> ../receiver   # or a fresh worktree
patchferry --repo ../receiver --db ../handoff/queue.sqlite claim fix-negative-totals codex 2
patchferry --repo ../receiver --db ../handoff/queue.sqlite resume fix-negative-totals codex 3
```

`resume` checks the checkout again and prints the brief: head, pending criteria, the last test results and `next_argv`, the suggested command. Run it from the checkout root. It is `python -B -m unittest discover -s <test dir> -p <test file>`: both the checkout root and the test's directory are on the import path, so `tests/test_x.py` can import your package and `app/test_x.py` can import its neighbours, and `-B` leaves no `__pycache__` behind to make the checkout dirty. It uses the Python that runs PatchFerry, so if PatchFerry is installed with pipx, run the same arguments with your project's Python. For pytest-style tests, run pytest on the same file instead. Read the diff since `base` before you run anything. Then reproduce the recorded failure first, so you know you are looking at the same problem. Treat `tests` as the sender's report, not proof: re-run anything marked `pass` that your change could affect.

When you have committed progress, draft the new checkpoint with `--db`. With the queue named, `draft` takes the task's recorded base and scope from it, so your clone's default branch doesn't matter. Then record it:

```console
patchferry --repo ../receiver --db ../handoff/queue.sqlite draft --task fix-negative-totals --owner codex \
  --done accepts-valid --done rejects-negative \
  --result accepts-valid=pass --result rejects-negative=pass > ../handoff/done.json
patchferry --repo ../receiver --db ../handoff/queue.sqlite finish fix-negative-totals codex 3 ../handoff/done.json
```

Use `save` instead of `finish` for unfinished work, with `--pending` and a `--next-test` or `--next-edit` in the draft. Each write returns the next generation: after a `save` that returns 4, `finish` uses 4.

`finish` needs empty `pending` and `blockers`, `next: null`, and every required test `pass`. Task, base, branch, scope and the set of criteria cannot change between saves.

## Errors you will see

| Message | Meaning | Do this |
|---|---|---|
| `stale lease generation` | Someone else wrote since you last read | `inspect`, then retry with the current generation |
| `stale checkpoint revision` | HEAD is not the recorded commit | `git switch <branch>` and `git reset --hard <head>` in a disposable checkout |
| `dirty checkout` | Uncommitted or untracked files | Commit or remove them; use a clean clone |
| `revision changes outside scope` | A commit since base touches another directory | Narrow the commits or start a new task with a wider scope |
| `provider marked unavailable` | This actor interrupted the task earlier | Hand off to another registered actor |
| `checkpoint policy changed` | Task, owner, base, scope or branch differs | Keep those fields as recorded |

### Errors an agent can parse

Add `--errors json` before the command to get each error as one JSON object on stderr instead of the `patchferry: <message>` line. The exit code is still 2 and stdout stays empty. `error` is the same message as in the table above; `details` appears when PatchFerry knows what to fix:

```console
$ patchferry --errors json --db ../handoff/queue.sqlite claim fix-negative-totals codex 7
{"error": "stale lease generation", "details": {"current": 2, "given": 7}, "exit_code": 2}
```

| Message | `details` |
|---|---|
| `stale lease generation` | `current`, `given` |
| `stale checkpoint revision` | `expected`, `actual` (commit IDs) |
| `wrong checked-out branch` | `expected`, `actual` |
| `dirty checkout` | `paths` |
| `revision changes outside scope` | `scope`, `paths` |
| `missing required test result` | `missing` |

Lists hold at most 20 items; a longer list ends with `"and N more"`. Usage mistakes (a missing argument, an unknown command) are reported the same way, with `error` starting `usage: `.

In both formats, characters a terminal would act on (control, format and bidirectional characters, line breaks) are printed as escapes such as `\x1b`, and a message longer than 2,000 characters is cut short, so printing an error from someone else's checkpoint can't drive your terminal.

## Put it in your agent's instructions

Paste this into `CLAUDE.md`, `AGENTS.md` or your system prompt, adjusting paths:

```markdown
## Handing off unfinished work
- If you must stop before the task is done, commit on the feature branch, write a PatchFerry checkpoint to ../handoff/, run `validate`, then `save` (or `init` + `interrupt` for a new task). Report the generation you got back.
- When you are asked to continue a task, run `inspect`, `claim` and `resume` before reading or changing code. Reproduce the recorded failing test before fixing it.
- Never edit the checkpoint of a task you do not hold, and never reuse an old generation.
```

## Limits

PatchFerry is for agents and developers sharing one trusted machine. It does not authenticate actors, isolate untrusted repositories, or prove a test ran. Read the [threat model](../SECURITY.md).

See [examples/langgraph](../examples/langgraph/) for a runnable two-agent graph.
