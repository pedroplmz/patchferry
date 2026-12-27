"""Errors that agents can parse (--errors json) and that are always safe to print."""
import json
import subprocess
import sys
import unittest

import test_handoff
from test_handoff import CLI, commit, git
from patchferry import cli


class Errors(unittest.TestCase):
    setUp = test_handoff.Fixture.setUp
    call = test_handoff.Fixture.call
    argv = test_handoff.Fixture.argv
    setup_queue = test_handoff.Fixture.setup_queue
    interrupted = test_handoff.Fixture.interrupted

    def fail_json(self, *args, checkpoint=None):
        """Run with --errors json, expect exit 2, and return the parsed stderr object."""
        if checkpoint is not None:
            self.json.write_text(json.dumps(checkpoint))
            args = (*args, self.json)
        result = subprocess.run([sys.executable, str(CLI), "--errors", "json", "--db", str(self.db),
                                 "--repo", str(self.repo), *map(str, args)],
                                capture_output=True, text=True)
        self.assertEqual((result.returncode, result.stdout), (2, ""), result.stderr)
        lines = result.stderr.splitlines()
        self.assertEqual(len(lines), 1, result.stderr)
        error = json.loads(lines[0])
        self.assertEqual(error["exit_code"], 2)
        return error

    def test_text_errors_are_unchanged_by_default(self):
        self.interrupted()
        self.assertEqual(self.call("claim", "sample-task", "b", 7, ok=False),
                         "patchferry: stale lease generation\n")

    def test_stale_generation_names_the_current_one(self):
        self.interrupted()
        error = self.fail_json("claim", "sample-task", "b", 7)
        self.assertEqual(error["error"], "stale lease generation")
        self.assertEqual(error["details"], {"current": 2, "given": 7})

    def test_wrong_branch_and_stale_head_name_expected_and_actual(self):
        git(self.repo, "checkout", "-q", "-b", "other")
        error = self.fail_json("validate", checkpoint=self.payload)
        self.assertEqual(error["error"], "wrong checked-out branch")
        self.assertEqual(error["details"], {"expected": "relay-demo", "actual": "other"})
        git(self.repo, "checkout", "-q", "relay-demo")
        newer = commit(self.repo, "app/core.py", "x = 2\n")
        error = self.fail_json("validate", checkpoint=self.payload)
        self.assertEqual(error["error"], "stale checkpoint revision")
        self.assertEqual(error["details"], {"expected": self.payload["head"], "actual": newer})

    def test_dirty_checkout_lists_paths(self):
        (self.repo / "app/core.py").write_text("dirty\n")
        (self.repo / "notes.txt").write_text("new\n")
        error = self.fail_json("validate", checkpoint=self.payload)
        self.assertEqual(error["error"], "dirty checkout")
        self.assertEqual(error["details"], {"paths": ["app/core.py", "notes.txt"]})

    def test_out_of_scope_changes_are_listed(self):
        head = commit(self.repo, "docs/readme.md", "x\n")
        error = self.fail_json("validate", checkpoint=dict(self.payload, head=head))
        self.assertEqual(error["error"], "revision changes outside scope")
        self.assertEqual(error["details"], {"scope": "app", "paths": ["docs/readme.md"]})

    def test_missing_required_result_is_named(self):
        cp = dict(self.payload, tests={"unit": "pass"}, pending=["regression"])
        error = self.fail_json("init", "--allow", "a", "--require", "unit", "--require",
                               "regression", checkpoint=cp)
        self.assertEqual(error["error"], "missing required test result")
        self.assertEqual(error["details"], {"missing": ["regression"]})

    def test_errors_without_details_have_none(self):
        self.json.write_text("{")
        error = self.fail_json("validate", self.json)
        self.assertEqual(error, {"error": "malformed checkpoint JSON", "exit_code": 2})

    def test_usage_errors_are_json_too(self):
        result = subprocess.run([sys.executable, str(CLI), "--errors=json", "claim", "only-task"],
                                capture_output=True, text=True)
        self.assertEqual((result.returncode, result.stdout), (2, ""))
        error = json.loads(result.stderr)
        self.assertTrue(error["error"].startswith("usage: "), error)
        self.assertEqual(error["exit_code"], 2)

    def test_printable_escapes_control_and_format_characters(self):
        hostile = "ok\x1b[2J\x1b]0;title\x07\u202eevil\r\nnext\x00"
        shown = cli.printable(hostile)
        self.assertEqual(shown, "ok\\x1b[2J\\x1b]0;title\\x07\\u202eevil\\r\\nnext\\x00")
        self.assertTrue(shown.isprintable())
        self.assertEqual(cli.printable("caf\u00e9 \u2713"), "caf\u00e9 \u2713")

    def test_printable_caps_length(self):
        shown = cli.printable("k" * 5000)
        self.assertLessEqual(len(shown), cli.MESSAGE_LIMIT + 40)
        self.assertTrue(shown.endswith("(3000 more characters)"), shown[-40:])

    def test_detail_lists_are_capped(self):
        many = [f"p{i:03}" for i in range(50)]
        self.assertEqual(cli.capped(many), many[:20] + ["and 30 more"])
        self.assertEqual(cli.capped(many[:3]), many[:3])


if __name__ == "__main__":
    unittest.main()
