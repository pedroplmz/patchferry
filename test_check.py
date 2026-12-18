"""Tests for `patchferry check`: re-run the repository's declared checks on resume."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from test_relay import CLI, commit, git

CHECKS = ".patchferry/checks.json"
TEST = ("import unittest\n"
        "from app.core import x\n"
        "class T(unittest.TestCase):\n"
        "    def test_x(self):\n"
        "        self.assertEqual(x, 1)\n")


def spec(**checks):
    return json.dumps({"version": 1, "checks": checks})


class Check(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.repo = self.root / "repo"
        self.repo.mkdir()
        self.db = self.root / "relay.sqlite"
        self.json = self.root / "checkpoint.json"
        git(self.repo, "init", "-q", "-b", "relay-demo")
        git(self.repo, "config", "user.name", "Synthetic")
        git(self.repo, "config", "user.email", "synthetic@example.invalid")
        git(self.repo, "config", "core.autocrlf", "false")
        commit(self.repo, "app/__init__.py", "")
        commit(self.repo, "app/core.py", "x = 1\n")
        commit(self.repo, "app/test_core.py", TEST)
        # Base declares one check; the sender's head starts at base.
        base = commit(self.repo, CHECKS, spec(unit={"module": "unittest", "args": ["app.test_core"]}))
        self.payload = dict(version=1, task="sample-task", owner="a", branch="relay-demo",
                            base=base, head=base, scope="app", completed=["unit"],
                            tests={"unit": "pass", "regression": "not_run"},
                            pending=["regression"], next={"kind": "edit", "path": "app/core.py"},
                            blockers=[])

    def argv(self, *args):
        return [sys.executable, str(CLI), "--db", str(self.db), "--repo", str(self.repo),
                *map(str, args)]

    def check(self, *flags, checkpoint=None, code=0):
        self.json.write_text(json.dumps(checkpoint or self.payload))
        result = subprocess.run(self.argv("check", self.json, *flags), capture_output=True, text=True)
        self.assertEqual(result.returncode, code, result.stderr)
        return json.loads(result.stdout) if code in (0, 1) else result.stderr

    def by_id(self, report):
        return {r["criterion"]: r for r in report["results"]}

    def test_dry_run_plans_without_executing(self):
        sentinel = self.root / "ran"
        report = self.check()
        self.assertFalse(report["executed"])
        unit = self.by_id(report)["unit"]
        self.assertEqual(unit["verdict"], "planned")
        self.assertEqual(unit["argv"][-3:], ["-m", "unittest", "app.test_core"][-3:])
        self.assertNotIn("observed", unit)
        self.assertFalse(sentinel.exists())
        self.assertIn("dry run", report["summary"])

    def test_true_claim_is_verified(self):
        report = self.check("--run")
        unit = self.by_id(report)["unit"]
        self.assertEqual((unit["observed"], unit["verdict"], unit["exit_code"]), ("pass", "verified", 0))
        self.assertEqual(len(unit["output_sha256"]), 64)
        self.assertEqual(self.by_id(report)["regression"]["verdict"], "not_declared")
        self.assertEqual(report["summary"], "1 of 1 claims verified")
        self.assertTrue(report["tree_clean_after"])

    def test_false_pass_claim_is_contradicted(self):
        head = commit(self.repo, "app/core.py", "x = 2\n")
        cp = dict(self.payload, head=head)  # the sender still claims "unit": "pass"
        report = self.check("--run", checkpoint=cp, code=1)
        unit = self.by_id(report)["unit"]
        self.assertEqual((unit["observed"], unit["verdict"]), ("fail", "contradicted"))
        self.assertEqual(report["contradicted"], 1)
        self.assertIn("contradicted: unit (claimed pass, observed fail)", report["summary"])

    def test_claimed_failure_that_still_fails_is_verified(self):
        head = commit(self.repo, "app/core.py", "x = 2\n")
        cp = dict(self.payload, head=head, tests={"unit": "fail", "regression": "not_run"},
                  completed=[], pending=["unit", "regression"])
        self.assertEqual(self.by_id(self.check("--run", checkpoint=cp))["unit"]["verdict"], "verified")

    def test_checks_added_after_base_are_ignored(self):
        # The sender controls head: a command it adds there must never run.
        sentinel = self.root / "sender-ran"
        evil = spec(unit={"module": "unittest", "args": ["app.test_core"]},
                    regression={"module": "app.evil"})
        commit(self.repo, "app/evil.py", f"open({str(sentinel)!r}, 'w').close()\n")
        (self.repo / CHECKS).write_text(evil)
        git(self.repo, "add", "--", CHECKS)
        git(self.repo, "commit", "-qm", "sender edits checks")
        # The scope check rejects edits outside app/ before anything runs.
        cp = dict(self.payload, head=git(self.repo, "rev-parse", "HEAD"))
        self.assertIn("outside scope", self.check("--run", checkpoint=cp, code=2))
        self.assertFalse(sentinel.exists())

    def test_no_checks_file_means_nothing_runs(self):
        git(self.repo, "rm", "-q", "--", CHECKS)
        git(self.repo, "commit", "-qm", "no checks")
        bare = git(self.repo, "rev-parse", "HEAD")
        cp = dict(self.payload, base=bare, head=bare)
        report = self.check("--run", checkpoint=cp)
        self.assertTrue(all(r["verdict"] == "not_declared" for r in report["results"]))
        self.assertIn("no checks declared", report["summary"])

    def test_invalid_checks_file_is_rejected(self):
        for n, bad in enumerate(('{"version": 1, "checks": {"unit": {"module": "unittest; rm -rf /"}}}',
                    '{"version": 1, "checks": {"unit": {"argv": ["sh", "-c", "x"]}}}',
                    '{"version": 2, "checks": {}}', "not json")):
            with self.subTest(bad):
                base = commit(self.repo, CHECKS, bad)
                cp = dict(self.payload, base=base, head=base)
                self.assertRegex(self.check(checkpoint=cp, code=2), "checks file|invalid check")

    def test_timeout_is_reported_not_trusted(self):
        commit(self.repo, "app/slow.py", "import time\ntime.sleep(30)\n")
        base = commit(self.repo, CHECKS, spec(unit={"module": "app.slow"}))
        cp = dict(self.payload, base=base, head=base)
        unit = self.by_id(self.check("--run", "--timeout", "1", checkpoint=cp, code=1))["unit"]
        self.assertEqual((unit["observed"], unit["verdict"]), ("timeout", "contradicted"))

    def test_timeout_bounds(self):
        self.assertIn("timeout", self.check("--timeout", "0", code=2))
        self.assertIn("timeout", self.check("--timeout", "601", code=2))

    def test_check_needs_no_queue(self):
        self.assertFalse(self.db.exists())
        self.check()
        self.assertFalse(self.db.exists())


if __name__ == "__main__":
    unittest.main()
