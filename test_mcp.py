"""The MCP server exposes the CLI to agents over stdio JSON-RPC, adding no rules of its own."""
import json
from pathlib import Path
import subprocess
import sys
import unittest

import test_relay

SERVER = Path(__file__).with_name("src") / "patchferry" / "mcp_server.py"


class Server:
    def __init__(self, cwd):
        self.proc = subprocess.Popen([sys.executable, "-B", str(SERVER)], cwd=cwd, text=True,
                                     stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                     stderr=subprocess.PIPE)
        self.next_id = 0

    def send(self, line):
        self.proc.stdin.write(line + "\n")
        self.proc.stdin.flush()
        return json.loads(self.proc.stdout.readline())

    def request(self, method, params=None):
        self.next_id += 1
        message = {"jsonrpc": "2.0", "id": self.next_id, "method": method}
        if params is not None:
            message["params"] = params
        reply = self.send(json.dumps(message))
        assert reply["id"] == self.next_id, reply
        return reply

    def notify(self, method):
        self.proc.stdin.write(json.dumps({"jsonrpc": "2.0", "method": method}) + "\n")
        self.proc.stdin.flush()

    def tool(self, name, **arguments):
        return self.request("tools/call", {"name": name, "arguments": arguments})["result"]

    def close(self):
        self.proc.stdin.close()
        self.proc.wait(timeout=10)
        self.proc.stdout.close()
        self.proc.stderr.close()


class Mcp(unittest.TestCase):
    setUp_fixture = test_relay.Fixture.setUp

    def setUp(self):
        self.setUp_fixture()
        self.server = Server(self.root)
        self.addCleanup(self.server.close)
        init = self.server.request("initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                                  "clientInfo": {"name": "test", "version": "0"}})
        self.assertEqual(init["result"]["protocolVersion"], "2025-06-18")
        self.assertIn("tools", init["result"]["capabilities"])
        self.server.notify("notifications/initialized")
        self.common = {"repo": str(self.repo)}

    def test_lists_every_command_with_schemas(self):
        tools = {t["name"]: t for t in self.server.request("tools/list")["result"]["tools"]}
        self.assertEqual(set(tools), {f"patchferry_{op}" for op in (
            "validate", "draft", "inspect", "init", "claim", "interrupt", "resume", "save", "finish")})
        for tool in tools.values():
            self.assertEqual(tool["inputSchema"]["type"], "object")
            self.assertIn("description", tool)
        self.assertTrue(tools["patchferry_validate"]["annotations"]["readOnlyHint"])
        self.assertFalse(tools["patchferry_claim"]["annotations"]["readOnlyHint"])

    def test_full_handoff_through_tools(self):
        drafted = self.server.tool("patchferry_draft", **self.common, task="sample-task", owner="a",
                                   base=self.payload["base"], done=["unit"], results={"unit": "pass"},
                                   pending=["regression"], next_edit="app/core.py")
        self.assertFalse(drafted["isError"], drafted)
        cp = drafted["structuredContent"]
        self.assertEqual(cp, self.payload)
        self.assertEqual(json.loads(drafted["content"][0]["text"]), cp)
        ok = self.server.tool("patchferry_validate", **self.common, checkpoint=cp)
        self.assertFalse(ok["isError"], ok)
        db = str(self.db)
        init = self.server.tool("patchferry_init", **self.common, db=db, checkpoint=cp,
                                allow=["a", "b"], require=["unit", "regression"])
        self.assertEqual(init["structuredContent"]["generation"], 1)
        self.server.tool("patchferry_interrupt", db=db, task="sample-task", actor="a", generation=1)
        state = self.server.tool("patchferry_inspect", db=db, task="sample-task")["structuredContent"]
        self.assertEqual((state["status"], state["generation"]), ("interrupted", 2))
        claim = self.server.tool("patchferry_claim", **self.common, db=db, task="sample-task",
                                 actor="b", generation=2)
        self.assertEqual(claim["structuredContent"]["generation"], 3)
        brief = self.server.tool("patchferry_resume", **self.common, db=db, task="sample-task",
                                 actor="b", generation=3)["structuredContent"]
        self.assertEqual(brief["pending"], ["regression"])

    def test_refusals_are_tool_errors_with_details(self):
        db = str(self.db)
        self.server.tool("patchferry_init", **self.common, db=db, checkpoint=self.payload,
                         allow=["a", "b"], require=["unit", "regression"])
        stale = self.server.tool("patchferry_interrupt", db=db, task="sample-task", actor="a",
                                 generation=9)
        self.assertTrue(stale["isError"])
        self.assertEqual(stale["structuredContent"], {
            "error": "stale lease generation", "details": {"current": 1, "given": 9}, "exit_code": 2})

    def test_checkpoint_may_be_a_path(self):
        self.json.write_text(json.dumps(self.payload))
        ok = self.server.tool("patchferry_validate", **self.common, checkpoint=str(self.json))
        self.assertFalse(ok["isError"], ok)

    def test_option_like_values_never_reach_the_cli(self):
        for args in ({"checkpoint": "--db=/tmp/x"}, {"checkpoint": self.payload, "repo": "-x"}):
            with self.subTest(args=args):
                reply = self.server.request("tools/call", {"name": "patchferry_validate",
                                                           "arguments": dict(self.common, **args)})
                self.assertEqual(reply["error"]["code"], -32602, reply)

    def test_missing_and_mistyped_arguments_are_invalid_params(self):
        for args in ({"task": "sample-task"}, {"db": str(self.db), "task": "t", "actor": "a",
                                                "generation": "1"}):
            with self.subTest(args=args):
                reply = self.server.request("tools/call", {"name": "patchferry_claim",
                                                           "arguments": args})
                self.assertEqual(reply["error"]["code"], -32602, reply)

    def test_protocol_errors(self):
        self.assertEqual(self.server.request("no/such")["error"]["code"], -32601)
        self.assertEqual(self.server.request("tools/call", {"name": "rm", "arguments": {}})
                         ["error"]["code"], -32602)
        reply = self.server.send("{not json")
        self.assertEqual((reply["id"], reply["error"]["code"]), (None, -32700))
        self.assertEqual(self.server.request("ping")["result"], {})


if __name__ == "__main__":
    unittest.main()
