# PatchFerry

Hit your usage limit halfway through a task? Let another coding agent pick it up at the exact commit, with the remaining work written down.

```console
pip install patchferry
```

Needs Python 3.12+ and Git 2.43+. No other dependencies, no account, no network calls.

## What it does

You commit what you have and write a short checkpoint: the branch, the commit, what is done, what is left. The next agent claims it. PatchFerry refuses the handoff if the code is not where the checkpoint says it is, and stops the first agent from writing over the second.

```console
# the agent that has to stop
patchferry --repo . validate ../handoff/checkpoint.json
patchferry --repo . --db ../handoff/queue.sqlite init ../handoff/checkpoint.json \
  --allow claude --allow codex --require accepts-valid --require rejects-negative
patchferry --db ../handoff/queue.sqlite interrupt fix-totals claude 1

# the agent that picks it up, in its own checkout
patchferry --repo . --db ../handoff/queue.sqlite claim fix-totals codex 2
patchferry --repo . --db ../handoff/queue.sqlite resume fix-totals codex 3
```

The number at the end is the turn. Every command prints the next one.

To watch a full handoff in a throwaway folder, clone this repository and run `python examples/demo.py`.

For your own project, start from [examples/checkpoint.json](examples/checkpoint.json), or follow the [step-by-step guide](docs/guide.md).

## When not to use it

- **You want the whole conversation to move.** PatchFerry moves the state of the work, not the chat. Codex can import Claude Code chats on its own.
- **One agent will finish the task.** You don't need this.
- **You want proof that the tests pass.** PatchFerry records the results an agent reports. It does not run them.

## Status

Small and stable. It gets bug and security fixes; no large features are planned.

[Guide](docs/guide.md) · [Security](SECURITY.md) · [Contributing](CONTRIBUTING.md) · [MIT license](LICENSE)
