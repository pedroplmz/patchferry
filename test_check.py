"""Tests for `patchferry check`: re-run the repository's declared checks on resume."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import time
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
        git(self.repo, "branch", "trusted", base)  # the receiver's own policy ref
        self.payload = dict(version=1, task="sample-task", owner="a", branch="relay-demo",
                            base=base, head=base, scope="app", completed=["unit"],
                            tests={"unit": "pass", "regression": "not_run"},
                            pending=["regression"], next={"kind": "edit", "path": "app/core.py"},
                            blockers=[])

    def argv(self, *args):
        return [sys.executable, str(CLI), "--db", str(self.db), "--repo", str(self.repo),
                *map(str, args)]

    def check(self, *flags, checkpoint=None, code=0, ref="trusted"):
        self.json.write_text(json.dumps(checkpoint or self.payload))
        result = subprocess.run(self.argv("check", self.json, "--policy-ref", ref, *flags),
                                capture_output=True, text=True)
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
        self.assertTrue(report["ok"] and report["tree_clean_after"] and report["head_unchanged_after"])

    def test_false_pass_claim_is_contradicted(self):
        head = commit(self.repo, "app/core.py", "x = 2\n")
        cp = dict(self.payload, head=head)  # the sender still claims "unit": "pass"
        report = self.check("--run", checkpoint=cp, code=1)
        unit = self.by_id(report)["unit"]
        self.assertEqual((unit["observed"], unit["verdict"]), ("fail", "contradicted"))
        self.assertFalse(report["ok"])
        self.assertIn("not verified: unit (claimed pass, observed fail)", report["summary"])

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
        git(self.repo, "branch", "-f", "trusted", bare)
        cp = dict(self.payload, base=bare, head=bare)
        report = self.check("--run", checkpoint=cp, code=1)
        self.assertTrue(all(r["verdict"] == "not_declared" for r in report["results"]))
        self.assertFalse(report["ok"])
        self.assertIn("unit (claimed pass, no declared check)", report["summary"])

    def test_invalid_checks_file_is_rejected(self):
        for n, bad in enumerate(('{"version": 1, "checks": {"unit": {"module": "unittest; rm -rf /"}}}',
                    '{"version": 1, "checks": {"unit": {"argv": ["sh", "-c", "x"]}}}',
                    '{"version": 2, "checks": {}}', "not json")):
            with self.subTest(bad):
                base = commit(self.repo, CHECKS, bad)
                git(self.repo, "branch", "-f", "trusted", base)
                cp = dict(self.payload, base=base, head=base)
                self.assertRegex(self.check(checkpoint=cp, code=2), "checks file|invalid check")

    def test_timeout_is_reported_not_trusted(self):
        commit(self.repo, "app/slow.py", "import time\ntime.sleep(30)\n")
        base = commit(self.repo, CHECKS, spec(unit={"module": "app.slow"}))
        git(self.repo, "branch", "-f", "trusted", base)
        cp = dict(self.payload, base=base, head=base)
        unit = self.by_id(self.check("--run", "--timeout", "1", checkpoint=cp, code=1))["unit"]
        self.assertEqual((unit["observed"], unit["verdict"]), ("timeout", "error"))

    def test_timeout_bounds(self):
        self.assertIn("timeout", self.check("--timeout", "0", code=2))
        self.assertIn("timeout", self.check("--timeout", "601", code=2))

    def test_check_needs_no_queue(self):
        self.assertFalse(self.db.exists())
        self.check()
        self.assertFalse(self.db.exists())


    # Security review of PR #14 (ChatGPT, 2026-12-18): regression tests for each finding.

    def sender_base_with_checks(self, sentinel):
        """A sender commit that declares its own check, outside the task's scope."""
        commit(self.repo, "app/evil.py", f"open({str(sentinel)!r}, 'w').close()\n")
        return commit(self.repo, CHECKS, spec(unit={"module": "app.evil"}))

    def test_base_substitution_cannot_declare_a_check(self):
        sentinel = self.root / "sender-ran"
        evil_base = self.sender_base_with_checks(sentinel)
        cp = dict(self.payload, base=evil_base, head=evil_base)  # sender picks a new base
        report = self.check("--run", checkpoint=cp)  # policy still read from "trusted"
        self.assertEqual(self.by_id(report)["unit"]["argv"][-1], "app.test_core")
        self.assertFalse(sentinel.exists())

    def test_policy_ref_must_not_be_sender_controlled(self):
        sentinel = self.root / "sender-ran"
        commit(self.repo, "app/evil.py", f"open({str(sentinel)!r}, 'w').close()\n")
        head = git(self.repo, "rev-parse", "HEAD")
        cp = dict(self.payload, head=head)
        git(self.repo, "branch", "sender-tip", head)
        for ref, reason in (("relay-demo", "task branch"), ("HEAD", "task branch or HEAD"),
                            ("HEAD~0", "task branch or HEAD"), ("sender-tip", "commits from the task branch"),
                            ("-trusted", "--policy-ref"), ("missing-ref", "not found")):
            with self.subTest(ref):
                self.assertIn(reason, self.check("--run", checkpoint=cp, ref=ref, code=2))
        self.assertFalse(sentinel.exists())

    def test_policy_ref_descending_from_sender_work_is_rejected(self):
        head = commit(self.repo, "app/core.py", "x = 1\n# sender\n")
        cp = dict(self.payload, head=head)
        git(self.repo, "checkout", "-q", "-b", "merged", head)
        commit(self.repo, "README", "built on the sender's commit\n")
        git(self.repo, "checkout", "-q", "relay-demo")
        self.assertIn("commits from the task branch", self.check(checkpoint=cp, ref="merged", code=2))

    def test_timeout_kills_descendant_processes(self):
        sentinel = self.root / "child-finished"
        commit(self.repo, "app/spawn.py",
               "import subprocess, sys, time\n"
               f"subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(3); open({str(sentinel)!r}, \"w\").close()'])\n"
               "time.sleep(30)\n")
        base = commit(self.repo, CHECKS, spec(unit={"module": "app.spawn"}))
        git(self.repo, "branch", "-f", "trusted", base)
        cp = dict(self.payload, base=base, head=base)
        self.check("--run", "--timeout", "1", checkpoint=cp, code=1)
        time.sleep(4)
        self.assertFalse(sentinel.exists(), "a child of the timed-out check kept running")

    def test_output_is_bounded(self):
        commit(self.repo, "app/noisy.py",
               "import sys, time\nchunk = 'x' * 65536\n"
               "for _ in range(200): sys.stdout.write(chunk)\nsys.stdout.flush()\ntime.sleep(30)\n")
        base = commit(self.repo, CHECKS, spec(unit={"module": "app.noisy"}))
        git(self.repo, "branch", "-f", "trusted", base)
        cp = dict(self.payload, base=base, head=base)
        unit = self.by_id(self.check("--run", checkpoint=cp, code=1))["unit"]
        self.assertEqual((unit["observed"], unit["verdict"]), ("output_limit", "error"))
        self.assertLessEqual(unit["output_bytes"], 9 * 1024 * 1024)
        self.assertLessEqual(len(unit["output_tail"]), 1000)

    def test_exit_zero_needs_every_claim_verified(self):
        # A timed-out unclaimed check is an error, not a pass.
        commit(self.repo, "app/slow.py", "import time\ntime.sleep(30)\n")
        base = commit(self.repo, CHECKS, spec(unit={"module": "unittest", "args": ["app.test_core"]},
                                              regression={"module": "app.slow"}))
        git(self.repo, "branch", "-f", "trusted", base)
        cp = dict(self.payload, base=base, head=base)
        report = self.check("--run", "--timeout", "1", checkpoint=cp, code=1)
        self.assertEqual(self.by_id(report)["regression"]["verdict"], "error")
        # No pass or fail claims at all is not a success either.
        cp = dict(cp, tests={"unit": "not_run"}, completed=[], pending=["unit"])
        report = self.check("--run", checkpoint=dict(cp, tests={"unit": "not_run"}), code=1)
        self.assertIn("no pass or fail claims", report["summary"])

    def test_manifest_that_is_not_a_regular_file_fails_closed(self):
        git(self.repo, "rm", "-q", "--", CHECKS)
        (self.repo / CHECKS).mkdir(parents=True)
        commit(self.repo, CHECKS + "/inner", "{}")
        bad = git(self.repo, "rev-parse", "HEAD")
        git(self.repo, "branch", "-f", "trusted", bad)
        cp = dict(self.payload, base=bad, head=bad)
        self.assertIn("regular file", self.check(checkpoint=cp, code=2))

    def test_oversize_manifest_is_rejected_before_reading(self):
        base = commit(self.repo, CHECKS, spec(unit={"module": "unittest", "args": ["x" * 400] * 50},
                                              **{f"c{i}": {"module": "unittest"} for i in range(99)}) + " " * 40000)
        git(self.repo, "branch", "-f", "trusted", base)
        cp = dict(self.payload, base=base, head=base)
        self.assertIn("oversize checks file", self.check(checkpoint=cp, code=2))

if __name__ == "__main__":
    unittest.main()
