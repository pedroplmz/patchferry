"""The documented hand-off, end to end, on a typical project layout.

The sender stops with a failing test in a project that keeps its package and its tests in
separate top-level directories. The receiver follows docs/agent-quickstart.md literally:
clone the branch, claim, resume, run `next_argv` from the checkout, fix, draft and finish.
"""
import os
import subprocess
import sys
import unittest

import test_relay
from test_relay import commit, git

TEST = """import unittest
from calc import total

class Total(unittest.TestCase):
    def test_accepts_valid(self):
        self.assertEqual(total([1, 2]), 3)

    def test_rejects_negative(self):
        with self.assertRaises(ValueError):
            total([1, -2])

if __name__ == "__main__":
    unittest.main()
"""


class Flow(unittest.TestCase):
    setUp = test_relay.Fixture.setUp
    call = test_relay.Fixture.call
    argv = test_relay.Fixture.argv

    def run_next(self, argv):
        # As an agent would: from the checkout root, with Python writing bytecode as usual.
        env = {k: v for k, v in os.environ.items() if k != "PYTHONDONTWRITEBYTECODE"}
        env["PYTHONPATH"] = "."
        return subprocess.run(argv, cwd=self.repo, capture_output=True, text=True, env=env)

    def test_claude_to_codex_on_a_package_plus_tests_layout(self):
        sender = self.root / "sender"
        sender.mkdir()
        git(sender, "init", "-q", "-b", "main")
        git(sender, "config", "user.name", "Synthetic")
        git(sender, "config", "user.email", "synthetic@example.invalid")
        commit(sender, "calc/__init__.py", "def total(xs):\n    return sum(xs)\n")
        git(sender, "switch", "-qc", "feature/negative-totals")
        commit(sender, "tests/test_calc.py", TEST)
        commit(sender, "calc/__init__.py", "# reject negatives next\ndef total(xs):\n    return sum(xs)\n")

        # Sender: draft, register, interrupt. Changes span calc/ and tests/.
        self.repo = sender
        cp = self.call("draft", "--task", "neg", "--owner", "claude",
                       "--done", "accepts-valid", "--result", "accepts-valid=pass",
                       "--pending", "rejects-negative", "--result", "rejects-negative=fail",
                       "--next-test", "tests/test_calc.py")
        self.assertEqual(cp["scope"], ".")
        self.call("init", "--allow", "claude", "--allow", "codex", "--require", "accepts-valid",
                  "--require", "rejects-negative", checkpoint=cp)
        self.call("interrupt", "neg", "claude", 1)

        # Receiver: a clone of the branch, as the quickstart shows.
        self.repo = self.root / "receiver"
        git(self.root, "clone", "-q", "--no-local", "-c", "core.autocrlf=false",
            "--branch", "feature/negative-totals", str(sender), str(self.repo))
        git(self.repo, "config", "user.name", "Synthetic")
        git(self.repo, "config", "user.email", "synthetic@example.invalid")
        self.call("claim", "neg", "codex", 2)
        brief = self.call("resume", "neg", "codex", 3)
        self.assertEqual((brief["head"], brief["pending"]), (cp["head"], ["rejects-negative"]))

        replay = self.run_next(brief["next_argv"])
        self.assertEqual(replay.returncode, 1, replay.stderr)
        self.assertIn("test_rejects_negative", replay.stderr)

        commit(self.repo, "calc/__init__.py",
               "def total(xs):\n    if any(x < 0 for x in xs):\n        raise ValueError('negative')\n"
               "    return sum(xs)\n")
        fixed = self.run_next(brief["next_argv"])
        self.assertEqual(fixed.returncode, 0, fixed.stderr)

        done = self.call("draft", "--task", "neg", "--owner", "codex",
                         "--done", "accepts-valid", "--done", "rejects-negative",
                         "--result", "accepts-valid=pass", "--result", "rejects-negative=pass")
        self.assertEqual((done["base"], done["scope"]), (cp["base"], "."))
        self.assertEqual(self.call("finish", "neg", "codex", 3, checkpoint=done)["status"], "done")


if __name__ == "__main__":
    unittest.main()
