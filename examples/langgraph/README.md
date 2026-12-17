# LangGraph hand-off example

Two LangGraph nodes stand in for two coding agents. Agent A writes a failing test and a partial fix, records a PatchFerry checkpoint and steps away. Agent B claims the task, resumes at the exact commit, reproduces the recorded failure, fixes it and finishes. A late write from agent A is rejected by the generation fence.

```console
python -m venv .venv
.venv/bin/python -m pip install -r examples/langgraph/requirements.txt   # Windows: .venv\Scripts\python
.venv/bin/python -B examples/langgraph/handoff_graph.py
```

Expected output (commit IDs differ):

```
agent-a stopped at 7db8fcad9bc9; generation 2
agent-b resumed at 7db8fcad9bc9, pending ['negative']
stale write from agent-a: rejected (patchferry: stale lease generation)
reproduced failure: True
tests pass after fix: True
task done
{"task": "calc-langgraph", "generation": 4, "tests_pass": true}
```

Everything runs in a temporary directory with no network access and no model calls. Requires Python 3.12+, Git 2.43+ and LangGraph 1.x (tested with 1.3.3).

## How it fits with LangGraph's checkpointer

LangGraph checkpointers persist graph state: messages, node outputs and where the graph stopped. PatchFerry records something different, the state of the code: which branch and commit to resume from, which acceptance criteria are done or pending, the last reported test results, and who holds the lease. Use both. Keep only the task ID and generation in graph state and treat PatchFerry as the source of truth for the checkout.

To adapt it, replace the bodies of `sender` and `receiver_work` with your model-backed nodes and keep the `patchferry(...)` calls at the boundaries. Set `PATCHFERRY` to the command that runs the CLI if it is not this checkout's `relay.py`.
