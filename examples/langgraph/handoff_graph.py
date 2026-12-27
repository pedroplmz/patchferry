"""Hand unfinished coding work between two LangGraph nodes with PatchFerry.

LangGraph's own checkpointer persists graph state. PatchFerry covers the part it
does not: the receiving agent resumes at the exact Git commit, on the declared
branch, with the acceptance criteria and test state the sender recorded, and a
generation number fences out a stale owner.

The two "agents" here are plain functions so the example runs offline and
deterministically. Replace their bodies with your LLM-backed nodes; keep the
PatchFerry calls at the boundaries.

    python -m pip install langgraph
    python examples/langgraph/handoff_graph.py

Set PATCHFERRY to the command that runs the CLI, for example PATCHFERRY=patchferry after
`pip install patchferry` (default: this checkout with the current interpreter).
"""
import json
import os
from pathlib import Path
import shlex
import subprocess
import sys
import tempfile
from typing import TypedDict

from langgraph.graph import END, START, StateGraph

ROOT = Path(__file__).resolve().parents[2]
CLI = shlex.split(os.environ.get("PATCHFERRY", "")) or [sys.executable, "-B", str(ROOT / "src" / "patchferry" / "cli.py")]
GIT_ENV = dict(os.environ, GIT_AUTHOR_NAME="Example", GIT_AUTHOR_EMAIL="example@example.invalid",
               GIT_COMMITTER_NAME="Example", GIT_COMMITTER_EMAIL="example@example.invalid",
               PYTHONDONTWRITEBYTECODE="1")
TEST = "app/test_calc.py"


class Handoff(TypedDict, total=False):
    workdir: str
    db: str
    task: str
    generation: int
    sender: str
    receiver: str
    checkpoint: dict
    tests_pass: bool
    log: list


def git(repo, *args):
    return subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True,
                          text=True, env=GIT_ENV).stdout.strip()


def patchferry(*args, repo=None, db=None):
    """Run one CLI operation and return its JSON result; raise with its error otherwise."""
    cmd = [*CLI, *(["--repo", str(repo)] if repo else []), *(["--db", str(db)] if db else []), *map(str, args)]
    done = subprocess.run(cmd, capture_output=True, text=True)
    if done.returncode:
        raise RuntimeError(done.stderr.strip() or f"patchferry exited {done.returncode}")
    return json.loads(done.stdout)


def write_checkpoint(state, name, checkpoint):
    path = Path(state["workdir"]) / name   # outside both checkouts
    path.write_text(json.dumps(checkpoint), encoding="utf-8")
    return path


def commit(repo, path, text, message):
    target = Path(repo) / path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text, encoding="utf-8", newline="\n")
    git(repo, "add", path)
    git(repo, "commit", "-q", "-m", message)
    return git(repo, "rev-parse", "HEAD")


def run_test(repo):
    return subprocess.run([sys.executable, TEST], cwd=repo, capture_output=True, text=True, env=GIT_ENV)


def sender(state: Handoff) -> Handoff:
    """Agent A writes a test and a partial fix, records where it stopped, and steps away."""
    repo = Path(state["workdir"]) / "sender"
    git(state["workdir"], "init", "-q", "-b", "feature/calc", str(repo))
    git(repo, "config", "core.autocrlf", "false")
    base = commit(repo, TEST, "import unittest\nfrom core import total\n"
                  "class Checks(unittest.TestCase):\n"
                  "    def test_positive(self):\n        self.assertEqual(total(5, 2), 7)\n"
                  "    def test_negative(self):\n"
                  "        with self.assertRaises(ValueError):\n            total(5, -2)\n"
                  "if __name__ == '__main__':\n    unittest.main()\n", "Add calculator checks")
    head = commit(repo, "app/core.py", "def total(a, b):\n    return a + b\n", "Add total")
    checkpoint = {"version": 1, "task": state["task"], "owner": "agent-a", "branch": "feature/calc",
                  "base": base, "head": head, "scope": "app", "completed": ["positive"],
                  "pending": ["negative"], "tests": {"positive": "pass", "negative": "fail"},
                  "next": {"kind": "test", "path": TEST}, "blockers": []}
    path = write_checkpoint(state, "checkpoint-a.json", checkpoint)
    patchferry("validate", path, repo=repo)
    patchferry("init", path, "--allow", "agent-a", "--allow", "agent-b",
               "--require", "positive", "--require", "negative", repo=repo, db=state["db"])
    lease = patchferry("interrupt", state["task"], "agent-a", 1, db=state["db"])
    return {"sender": str(repo), "generation": lease["generation"],
            "log": [*state["log"], f"agent-a stopped at {head[:12]}; generation {lease['generation']}"]}


def receiver_claim(state: Handoff) -> Handoff:
    """Agent B takes a clean clone of the branch and claims the task at the recorded commit."""
    repo = Path(state["workdir"]) / "receiver"
    git(state["workdir"], "clone", "-q", "--no-local", "-c", "core.autocrlf=false", state["sender"], str(repo))
    current = patchferry("inspect", state["task"], db=state["db"])   # recover generation if lost
    lease = patchferry("claim", state["task"], "agent-b", current["generation"], repo=repo, db=state["db"])
    brief = patchferry("resume", state["task"], "agent-b", lease["generation"], repo=repo, db=state["db"])
    try:   # a late write from the old owner is fenced out by the generation number
        patchferry("interrupt", state["task"], "agent-a", 1, db=state["db"])
        fenced = "accepted (unexpected)"
    except RuntimeError as exc:
        fenced = f"rejected ({exc})"
    return {"receiver": str(repo), "generation": brief["generation"], "checkpoint": brief,
            "log": [*state["log"], f"agent-b resumed at {brief['head'][:12]}, pending {brief['pending']}",
                    f"stale write from agent-a: {fenced}"]}


def receiver_work(state: Handoff) -> Handoff:
    """Agent B reproduces the recorded failure first, then fixes it within the declared scope."""
    repo = state["receiver"]
    before = run_test(repo)
    log = [*state["log"], f"reproduced failure: {before.returncode != 0}"]
    commit(repo, "app/core.py", "def total(a, b):\n    if min(a, b) < 0:\n"
           "        raise ValueError('negative input')\n    return a + b\n", "Reject negative input")
    after = run_test(repo)
    return {"tests_pass": after.returncode == 0, "log": [*log, f"tests pass after fix: {after.returncode == 0}"]}


def receiver_finish(state: Handoff) -> Handoff:
    repo, brief = state["receiver"], state["checkpoint"]
    final = {k: brief[k] for k in ("version", "task", "owner", "branch", "base", "scope", "blockers")}
    final.update(head=git(repo, "rev-parse", "HEAD"), completed=["positive", "negative"], pending=[],
                 tests={"positive": "pass", "negative": "pass"}, next=None)
    path = write_checkpoint(state, "checkpoint-b.json", final)
    done = patchferry("finish", state["task"], "agent-b", state["generation"], path, repo=repo, db=state["db"])
    return {"generation": done["generation"], "log": [*state["log"], f"task {done['status']}"]}


def receiver_save(state: Handoff) -> Handoff:
    # A real agent would record its progress with `save` and hand off again here.
    return {"log": [*state["log"], "tests still failing; save progress and hand off"]}


def build():
    graph = StateGraph(Handoff)
    graph.add_node("sender", sender)
    graph.add_node("receiver_claim", receiver_claim)
    graph.add_node("receiver_work", receiver_work)
    graph.add_node("receiver_finish", receiver_finish)
    graph.add_node("receiver_save", receiver_save)
    graph.add_edge(START, "sender")
    graph.add_edge("sender", "receiver_claim")
    graph.add_edge("receiver_claim", "receiver_work")
    graph.add_conditional_edges("receiver_work", lambda s: "receiver_finish" if s["tests_pass"] else "receiver_save")
    graph.add_edge("receiver_finish", END)
    graph.add_edge("receiver_save", END)
    return graph.compile()


def main():
    with tempfile.TemporaryDirectory() as workdir:
        result = build().invoke({"workdir": workdir, "db": str(Path(workdir) / "queue.sqlite"),
                                 "task": "calc-langgraph", "log": []})
        print("\n".join(result["log"]))
        print(json.dumps({"task": result["task"], "generation": result["generation"],
                          "tests_pass": result["tests_pass"]}))
        return 0 if result["tests_pass"] else 1


if __name__ == "__main__":
    sys.exit(main())
