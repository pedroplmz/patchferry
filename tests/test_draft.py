"""`patchferry draft` fills a checkpoint from Git so only intent is written by hand."""
import json
import subprocess
import unittest

import test_handoff
from test_handoff import commit, git


class Draft(unittest.TestCase):
    setUp = test_handoff.Fixture.setUp
    call = test_handoff.Fixture.call
    argv = test_handoff.Fixture.argv
    interrupted = test_handoff.Fixture.interrupted
    setup_queue = test_handoff.Fixture.setup_queue

    INTENT = ("--task", "sample-task", "--owner", "a", "--done", "unit", "--result", "unit=pass",
              "--pending", "regression", "--next-edit", "app/core.py")

    def draft(self, *args, ok=True):
        return self.call("draft", *args, ok=ok)

    def test_fills_branch_head_base_and_scope_from_git(self):
        git(self.repo, "branch", "main", self.payload["base"])
        self.assertEqual(self.draft(*self.INTENT), self.payload)

    def test_output_passes_validate_and_init(self):
        cp = self.draft("--base", self.payload["base"], *self.INTENT)
        self.assertEqual(self.call("validate", checkpoint=cp), cp)
        self.assertEqual(self.call("init", "--allow", "a", "--require", "unit",
                                   "--require", "regression", checkpoint=cp)["generation"], 1)

    def test_explicit_scope_and_test_action(self):
        commit(self.repo, "app/test_core.py", "pass\n")
        cp = self.draft("--base", self.payload["base"], "--scope", "app", "--task", "t", "--owner",
                        "a", "--pending", "regression", "--result", "regression=fail",
                        "--next-test", "app/test_core.py")
        self.assertEqual((cp["scope"], cp["next"], cp["tests"], cp["completed"]),
                         ("app", {"kind": "test", "path": "app/test_core.py"},
                          {"regression": "fail"}, []))

    def test_nothing_pending_means_no_next_action(self):
        cp = self.draft("--base", self.payload["base"], "--task", "t", "--owner", "a",
                        "--done", "unit", "--result", "unit=pass")
        self.assertEqual((cp["pending"], cp["next"]), ([], None))

    def test_never_invents_a_passing_result(self):
        err = self.draft("--base", self.payload["base"], "--task", "t", "--owner", "a",
                         "--done", "unit", "--pending", "regression", "--next-edit", "app/core.py",
                         ok=False)
        self.assertIn("completed criteria need a result", err)

    def test_pending_work_needs_a_next_action(self):
        err = self.draft("--base", self.payload["base"], "--task", "t", "--owner", "a",
                         "--pending", "regression", ok=False)
        self.assertIn("pending criteria need --next-edit or --next-test", err)

    def test_result_must_name_a_criterion(self):
        err = self.draft("--base", self.payload["base"], *self.INTENT, "--result", "other=pass",
                         ok=False)
        self.assertIn("result for an unknown criterion", err)
        err = self.draft("--base", self.payload["base"], *self.INTENT[:-2], "--result",
                         "regression=maybe", "--next-edit", "app/core.py", ok=False)
        self.assertIn("invalid result", err)

    def test_no_default_branch_means_pass_base(self):
        self.assertIn("no base found; pass --base", self.draft(*self.INTENT, ok=False))

    def test_option_like_or_unknown_base_is_rejected(self):
        for base in ("--output=/tmp/x", "no-such-revision"):
            with self.subTest(base=base):
                self.assertIn("invalid base revision",
                              self.draft(f"--base={base}", *self.INTENT, ok=False))

    def test_changes_across_top_level_directories_give_root_scope(self):
        commit(self.repo, "README.md", "x\n")
        self.assertEqual(self.draft("--base", self.payload["base"], *self.INTENT)["scope"], ".")

    def test_root_scope_names_what_forced_it(self):
        commit(self.repo, "README.md", "x\n")
        result = subprocess.run(self.argv("draft", "--base", self.payload["base"], *self.INTENT),
                                capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr, 'patchferry: scope "." because commits touch README.md, '
                                        "app/; pass --scope to narrow\n")
        result = subprocess.run([*self.argv("draft", "--base", self.payload["base"], *self.INTENT)[:2],
                                 "--errors", "json", *self.argv("draft", "--base", self.payload["base"],
                                 *self.INTENT)[2:]], capture_output=True, text=True)
        self.assertIn("README.md", json.loads(result.stderr)["notice"])

    def test_no_notice_for_a_narrow_scope(self):
        result = subprocess.run(self.argv("draft", "--base", self.payload["base"], *self.INTENT),
                                capture_output=True, text=True)
        self.assertEqual((result.returncode, result.stderr), (0, ""))

    def test_receiver_clone_without_queue_skips_its_own_branch_as_base(self):
        # `git clone --branch relay-demo` makes origin/HEAD name relay-demo itself.
        git(self.repo, "branch", "main", self.payload["base"])
        clone = self.root / "clone"
        git(self.root, "clone", "-q", "--no-local", "-c", "core.autocrlf=false",
            "--branch", "relay-demo", str(self.repo), str(clone))
        git(clone, "config", "user.name", "Synthetic")
        git(clone, "config", "user.email", "synthetic@example.invalid")
        commit(clone, "app/core.py", "x = 2\n")
        self.repo = clone
        self.assertEqual(self.draft(*self.INTENT)["base"], self.payload["base"])

    def test_scope_cannot_be_inferred_without_commits(self):
        self.assertIn("cannot infer scope; pass --scope",
                      self.draft("--base", self.payload["head"], *self.INTENT, ok=False))

    def test_dirty_checkout_is_refused_like_validate(self):
        (self.repo / "app/core.py").write_text("dirty\n")
        self.assertIn("dirty checkout",
                      self.draft("--base", self.payload["base"], *self.INTENT, ok=False))

    def test_receiver_takes_base_and_scope_from_the_queue(self):
        # A receiver's clone can point origin/HEAD at the feature branch, so the merge base
        # with the default branch is the sender's head. The queue knows the task's base.
        self.interrupted()
        self.call("claim", "sample-task", "b", 2)
        git(self.repo, "branch", "main", self.payload["head"])
        commit(self.repo, "app/core.py", "x = 2\n")
        cp = self.draft("--task", "sample-task", "--owner", "b", "--done", "unit",
                        "--done", "regression", "--result", "unit=pass",
                        "--result", "regression=pass")
        self.assertEqual((cp["base"], cp["scope"]), (self.payload["base"], "app"))
        self.assertEqual(self.call("finish", "sample-task", "b", 3, checkpoint=cp)["status"],
                         "done")

    def test_needs_no_queue(self):
        cp = self.draft("--base", self.payload["base"], *self.INTENT)
        self.assertFalse(self.db.exists())
        self.assertEqual(json.loads(json.dumps(cp))["task"], "sample-task")


if __name__ == "__main__":
    unittest.main()
