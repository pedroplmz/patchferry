"""Pass a half-finished fix from one agent to another, in a temporary folder.

    python examples/demo.py
"""
import json
from pathlib import Path
import subprocess
import sys
import tempfile

CLI = Path(__file__).resolve().parents[1] / "src" / "patchferry" / "cli.py"
TASK = "reject-negatives"
BROKEN = "def total(a, b):\n    return a + b\n"
FIXED = "def total(a, b):\n    if a < 0 or b < 0:\n        raise ValueError\n    return a + b\n"
TESTS = """import unittest
from calc import total

class Total(unittest.TestCase):
    def test_adds(self):
        self.assertEqual(total(5, 2), 7)

    def test_rejects_negatives(self):
        with self.assertRaises(ValueError):
            total(5, -2)
"""


def git(folder, *args):
    # Keep line endings as written: PatchFerry ignores system Git settings such as autocrlf.
    settings = ["-c", "user.name=Demo", "-c", "user.email=demo@example.invalid", "-c", "core.autocrlf=false"]
    return subprocess.run(["git", "-C", str(folder), *settings, *args], check=True,
                          capture_output=True, text=True).stdout.strip()


def commit(folder, message, **files):
    (folder / "app").mkdir(exist_ok=True)
    for name, text in files.items():
        (folder / "app" / f"{name}.py").write_text(text, encoding="utf-8", newline="\n")
    git(folder, "add", ".")
    git(folder, "commit", "-qm", message)
    return git(folder, "rev-parse", "HEAD")


def patchferry(*args):
    return subprocess.run([sys.executable, "-B", str(CLI), *map(str, args)],
                          capture_output=True, text=True)


def ok(*args):
    done = patchferry(*args)
    if done.returncode:
        sys.exit(done.stderr)
    return json.loads(done.stdout)


def tests_pass(folder):
    return subprocess.run([sys.executable, "-B", "-m", "unittest", "discover", "-s", "app"],
                          cwd=folder, capture_output=True).returncode == 0


def main():
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        first, second, queue, note = root / "first", root / "second", root / "queue.sqlite", root / "note.json"
        first.mkdir()
        git(first, "init", "-q", "-b", "fix/negatives")
        base = commit(first, "Add total", calc=BROKEN)
        head = commit(first, "Add tests", test_calc=TESTS)
        checkpoint = {"version": 1, "task": TASK, "owner": "claude", "branch": "fix/negatives",
                      "base": base, "head": head, "scope": "app",
                      "completed": ["adds"], "pending": ["rejects-negatives"],
                      "tests": {"adds": "pass", "rejects-negatives": "fail"},
                      "next": {"kind": "edit", "path": "app/calc.py"}, "blockers": []}
        note.write_text(json.dumps(checkpoint))
        ok("--repo", first, "--db", queue, "init", note, "--allow", "claude", "--allow", "codex",
           "--require", "adds", "--require", "rejects-negatives")
        ok("--db", queue, "interrupt", TASK, "claude", 1)
        print(f"1. claude stops at {head[:7]} with one test still failing")

        git(root, "clone", "-q", "--branch", "fix/negatives", str(first), str(second))
        ok("--repo", second, "--db", queue, "claim", TASK, "codex", 2)
        brief = ok("--repo", second, "--db", queue, "resume", TASK, "codex", 3)
        print(f"2. codex picks it up at {brief['head'][:7]}; left to do: {', '.join(brief['pending'])}")

        late = patchferry("--db", queue, "interrupt", TASK, "claude", 1)
        if late.returncode == 0:
            sys.exit("an old owner was able to write")
        print(f"3. claude tries to write again: {late.stderr.strip()}")

        before = tests_pass(second)
        fixed = commit(second, "Reject negative numbers", calc=FIXED)
        if before or not tests_pass(second):
            sys.exit("the demo fix did not behave as expected")
        checkpoint.update(owner="codex", head=fixed, completed=["adds", "rejects-negatives"], pending=[],
                          tests={"adds": "pass", "rejects-negatives": "pass"}, next=None)
        note.write_text(json.dumps(checkpoint))
        done = ok("--repo", second, "--db", queue, "finish", TASK, "codex", 3, note)
        print(f"4. codex fixes it at {fixed[:7]}, both tests pass, task {done['status']}")


if __name__ == "__main__":
    main()
