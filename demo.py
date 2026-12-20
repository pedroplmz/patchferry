"""Run an isolated, two-checkout engineering recovery demo."""
import json
from pathlib import Path
import subprocess
import tempfile
import unittest

from test_relay import Fixture, commit, git

class Demo(Fixture):
    def runTest(self):
        a, b = self.repo, self.root / "receiver"
        unit = commit(a,"app/test_calc.py", """import unittest
from core import total
class Checks(unittest.TestCase):
    def test_positive(self):
        self.assertEqual(total(5, 2), 7)
    def test_negative(self):
        with self.assertRaises(ValueError):
            total(5, -2)
if __name__ == '__main__':
    unittest.main()
""")
        head = commit(a,"app/core.py","def total(a, b):\n    return a + b\n")
        import sys, os
        env = dict(os.environ,PYTHONDONTWRITEBYTECODE="1")
        command=[sys.executable,"-B","-m","unittest","discover","-s","app","-p","test_calc.py"]
        partial = subprocess.run(command,cwd=a,capture_output=True,text=True,env=env)
        assert partial.returncode == 1 and "test_negative" in partial.stderr
        cp = dict(self.payload,task="calculator-demo",base=unit,head=head,completed=["positive"],pending=["negative"],
                  tests={"positive":"pass","negative":"fail"},
                  next={"kind":"test","path":"app/test_calc.py"})
        self.call("init","--allow","a","--allow","b","--require","positive","--require","negative",
                  checkpoint=cp)
        self.call("interrupt","calculator-demo","a",1)
        git(self.root,"clone","-q","--no-local","-c","core.autocrlf=false",str(a),str(b))
        git(b, "config", "user.name", "Synthetic")
        git(b, "config", "user.email", "synthetic@example.invalid")
        self.repo=b
        self.call("claim","calculator-demo","b",2)
        brief=self.call("resume","calculator-demo","b",3)
        assert brief["head"]==git(b,"rev-parse","HEAD")
        assert brief["next_argv"]==command
        assert brief["pending"]==["negative"] and brief["tests"]["negative"]=="fail"
        replay=subprocess.run(command,cwd=b,capture_output=True,text=True,env=env)
        assert replay.returncode==1 and "test_negative" in replay.stderr
        final=commit(b,"app/core.py","def total(a, b):\n    if min(a,b) < 0:\n        raise ValueError('negative input')\n    return a + b\n")
        verified=subprocess.run(command,cwd=b,capture_output=True,text=True,env=env,check=True)
        assert "Ran 2 tests" in verified.stderr
        done=self.call("finish","calculator-demo","b",3,checkpoint=dict(cp,owner="b",head=final,
           completed=["positive","negative"],pending=[],next=None,tests={"positive":"pass","negative":"pass"}))
        assert done["status"]=="done"
        print(json.dumps({"task": "calculator-demo", "recovered_exact_head": True,
                          "reproduced_failing_test": "negative", "final_tests_passed": 2,
                          "status": done["status"], "generation": done["generation"]}))


if __name__=="__main__":
    result=unittest.TextTestRunner().run(unittest.TestSuite([Demo()]))
    raise SystemExit(not result.wasSuccessful())
