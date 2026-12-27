import copy
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest

CLI = Path(__file__).resolve().parents[1] / "src" / "patchferry" / "cli.py"
sys.path.insert(0, str(CLI.parents[1]))
from patchferry.cli import find_git

def git(repo, *args):
    env = {key: value for key, value in os.environ.items() if not key.upper().startswith("GIT_")}
    env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull,
               GIT_TEMPLATE_DIR="", GIT_TERMINAL_PROMPT="0")
    return subprocess.check_output([find_git(repo, os.getcwd()), "-c", f"core.hooksPath={os.devnull}",
                                    "-C", str(repo), *args], text=True, env=env,
                                   stderr=subprocess.PIPE).strip()

def commit(repo, path, content):
    name = repo / path
    name.parent.mkdir(parents=True, exist_ok=True)
    name.write_bytes(content.encode("utf-8"))
    git(repo, "add", "--", path)
    git(repo, "commit", "-qm", path)
    return git(repo, "rev-parse", "HEAD")

class Fixture(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.repo = self.root / "repo"
        self.repo.mkdir()
        git(self.repo, "init", "-q", "-b", "relay-demo")
        git(self.repo, "config", "user.name", "Synthetic")
        git(self.repo, "config", "user.email", "synthetic@example.invalid")
        git(self.repo, "config", "core.autocrlf", "false")
        base = commit(self.repo, "app/core.py", "x = 0\n")
        head = commit(self.repo, "app/core.py", "x = 1\n")
        self.payload = dict(version=1, task="sample-task", owner="a", branch="relay-demo",
                            base=base, head=head, scope="app", completed=["unit"],
                            tests={"unit":"pass", "regression":"not_run"},
                            pending=["regression"], next={"kind":"edit", "path":"app/core.py"},
                            blockers=[])
        self.db = self.root / "relay.sqlite"
        self.json = self.root / "checkpoint.json"

    def call(self, *args, ok=True, checkpoint=None):
        if checkpoint is not None:
            self.json.write_text(json.dumps(checkpoint))
            args = (*args, str(self.json))
        result = subprocess.run(self.argv(*args), capture_output=True, text=True)
        if not ok:
            self.assertNotEqual(result.returncode, 0, result.stdout)
            return result.stderr
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout)

    def argv(self, *args):
        return [sys.executable, str(CLI), "--db", str(self.db), "--repo", str(self.repo),
                *map(str, args)]

    def setup_queue(self):
        self.call("init", "--allow", "a", "--allow", "b", "--require", "unit",
                  "--require", "regression", checkpoint=self.payload)

    def interrupted(self):
        self.setup_queue()
        self.call("interrupt", "sample-task", "a", 1)

    def test_resume_and_fence_old_owner(self):
        self.interrupted()
        self.assertIn("unavailable", self.call("claim", "sample-task", "a", 2, ok=False))
        self.assertIn("authorized", self.call("claim", "sample-task", "c", 2, ok=False))
        self.assertEqual(self.call("claim", "sample-task", "b", 2)["generation"], 3)
        brief = self.call("resume", "sample-task", "b", 3)
        for key in ("head", "next", "pending"):
            self.assertEqual(brief[key], self.payload[key])
        self.assertIn("lease", self.call("save", "sample-task", "a", 1, ok=False,
                                         checkpoint=self.payload))

    def test_concurrent_claim_one_wins(self):
        self.interrupted()
        processes = [subprocess.Popen(self.argv("claim", "sample-task", "b", 2),
                                      stdout=subprocess.PIPE, stderr=subprocess.PIPE)
                     for _ in range(4)]
        for p in processes:
            p.communicate(timeout=10)
        self.assertEqual(sum(p.returncode == 0 for p in processes), 1)

    def test_crash_before_commit_rolls_back(self):
        self.interrupted()
        code = ("import sqlite3,sys,os; c=sqlite3.connect(sys.argv[1]); "
                "c.execute('BEGIN IMMEDIATE'); c.execute("
                "\"UPDATE tasks SET generation=99 WHERE task='sample-task'\"); os._exit(37)")
        self.assertEqual(subprocess.run([sys.executable,"-c",code,str(self.db)]).returncode,37)
        self.assertEqual(self.call("claim", "sample-task", "b", 2)["generation"],3)

    def test_bad_input_and_missing_test(self):
        self.json.write_text("{")
        self.assertIn("JSON",self.call("validate", self.json, ok=False))
        cp = copy.deepcopy(self.payload)
        del cp["tests"]["regression"]
        self.assertIn("required",self.call("init","--allow","a","--require","regression",
                                            checkpoint=cp,ok=False))

    def run_validate(self, checkpoint):
        self.json.write_text(json.dumps(checkpoint))
        result = subprocess.run(self.argv("validate", self.json), capture_output=True, text=True)
        self.assertEqual((result.returncode, result.stdout), (2, ""))
        return result.stderr

    def test_missing_checkpoint_key_is_named(self):
        cp = copy.deepcopy(self.payload)
        del cp["next"]
        self.assertIn("invalid checkpoint fields: missing next", self.run_validate(cp))

    def test_unexpected_checkpoint_key_is_named(self):
        cp = dict(self.payload, notes="x")
        self.assertIn("invalid checkpoint fields: unexpected notes", self.run_validate(cp))

    def test_missing_and_unexpected_checkpoint_keys_are_named(self):
        cp = dict(self.payload, notes="x", extra=1)
        del cp["next"], cp["owner"]
        self.assertIn("invalid checkpoint fields: missing next, owner; unexpected extra, notes",
                      self.run_validate(cp))
        # A wrong version keeps the existing wording.
        self.assertIn("invalid checkpoint fields or version",
                      self.run_validate(dict(self.payload, version=2)))

    def test_stale_missing_and_dirty(self):
        cp=dict(self.payload, head="0"*40)
        self.assertIn("missing",self.call("validate",checkpoint=cp,ok=False))
        (self.repo/"app/core.py").write_text("dirty\n")
        self.assertIn("dirty",self.call("validate",checkpoint=self.payload,ok=False))
        commit(self.repo,"app/core.py","x = 2\n")
        self.assertIn("stale",self.call("validate",checkpoint=self.payload,ok=False))

    def test_reject_outside_scope_and_no_shell(self):
        for action in ({"kind":"shell","path":"app/core.py"},{"kind":"edit","path":"app/../outside"},
                       {"kind":"test","path":"app/item;echo"}):
            self.assertIn("action", self.call("validate",ok=False,
                          checkpoint=dict(self.payload,next=action)))
        other = commit(self.repo,"outside.txt","not in scope\n")
        self.assertIn("scope",self.call("validate",ok=False,checkpoint=dict(self.payload,head=other)))

    def test_root_scope_accepts_top_level_paths_but_not_hidden_ones(self):
        top = commit(self.repo,"tests/__init__.py","")
        cp = dict(self.payload,head=top,scope=".",next={"kind":"edit","path":"README.md"})
        self.assertEqual(self.call("validate",checkpoint=cp)["scope"],".")
        hidden = commit(self.repo,".github/ci.yml","x: 1\n")
        self.assertIn("outside scope",self.call("validate",ok=False,checkpoint=dict(cp,head=hidden)))
        for scope in ("./app", "app/.", "", "/", "_x/../app"):
            with self.subTest(scope=scope):
                self.assertIn("invalid scope",
                              self.call("validate",ok=False,checkpoint=dict(cp,head=top,scope=scope)))
        for path in (".env", "-x.py", "app/__init__/../x"):
            with self.subTest(path=path):
                self.assertIn("action",self.call("validate",ok=False,
                              checkpoint=dict(cp,head=top,next={"kind":"edit","path":path})))

    def test_cannot_finish_with_pending_test(self):
        self.interrupted()
        self.call("claim","sample-task","b",2)
        cp=dict(self.payload,owner="b",completed=["unit","regression"],pending=[],next=None)
        self.assertIn("pass",self.call("finish","sample-task","b",3,ok=False,checkpoint=cp))
        cp["tests"]={"unit":"pass","regression":"pass"}
        self.assertEqual(self.call("finish","sample-task","b",3,checkpoint=cp)["status"],"done")

    def test_scope_policy_cannot_be_widened_and_criteria_cannot_be_dropped(self):
        self.interrupted()
        self.call("claim","sample-task","b",2)
        cp=dict(self.payload,owner="b")
        widened=dict(cp,scope=".")
        self.assertIn("policy changed",self.call("save","sample-task","b",3,ok=False,checkpoint=widened))
        dropped=dict(cp,completed=["unit"],pending=[],next=None)
        self.assertIn("criteria",self.call("finish","sample-task","b",3,ok=False,checkpoint=dropped))
        self.assertEqual(self.call("resume","sample-task","b",3)["head"],cp["head"])

    def test_stale_claim_leaves_checkpoint_available(self):
        self.interrupted()
        git(self.repo,"switch","-qc","wrong-branch")
        self.assertIn("branch",self.call("claim","sample-task","b",2,ok=False))
        git(self.repo,"switch","-q","relay-demo")
        self.assertEqual(self.call("claim","sample-task","b",2)["generation"],3)

    def test_resume_suggests_current_interpreter(self):
        cp = dict(self.payload, next={"kind": "test", "path": "app/core.py"})
        self.call("init", "--allow", "a", "--require", "unit", checkpoint=cp)
        brief = self.call("resume", "sample-task", "a", 1)
        self.assertEqual(brief["next_argv"], [sys.executable, "-B", "-m", "unittest", "discover", "-s", "app", "-p", "core.py"])

    def test_test_action_requires_tracked_python_file(self):
        cp=dict(self.payload,next={"kind":"test","path":"app/missing.py"})
        self.assertIn("tracked",self.call("validate",ok=False,checkpoint=cp))
        cp["next"]["path"]="app/core.py"
        self.assertEqual(self.call("validate",checkpoint=cp)["next"],cp["next"])

if __name__ == "__main__":
    unittest.main()
