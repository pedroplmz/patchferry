"""PatchFerry as an MCP server: each CLI command is a tool, over stdio JSON-RPC.

Run `patchferry-mcp` (installed) or `python src/patchferry/mcp_server.py` (checkout).
The server adds no rules of its own. It builds an argument list, runs relay.py with
`--errors json` and no shell, and returns the command's JSON. Refusals come back as tool
errors carrying the same message and details as the CLI. Dependency-free, Python 3.12+.
"""
import json
from pathlib import Path
import subprocess
import sys
import tempfile

PROTOCOLS = ("2025-06-18", "2025-03-26", "2024-11-05")
TIMEOUT = 60

STR, INT, LIST, MAP, CHECKPOINT = "string", "integer", "list", "map", "checkpoint"
SCHEMA = {
    STR: {"type": "string"},
    INT: {"type": "integer"},
    LIST: {"type": "array", "items": {"type": "string"}},
    MAP: {"type": "object", "additionalProperties": {"enum": ["pass", "fail", "not_run"]}},
    CHECKPOINT: {"type": ["object", "string"],
                 "description": "the checkpoint object, or a path to its JSON file"},
}
DOC = {
    "repo": "checkout root (default: the server's working directory)",
    "db": "path to the SQLite queue, outside the checkout",
    "task": "task ID", "actor": "your actor ID", "generation": "current lease generation",
    "allow": "actor IDs allowed to hold the task", "require": "criteria that must pass to finish",
    "owner": "your actor ID", "base": "commit before the first change (default: merge base with main)",
    "scope": "directory every change is in (default: inferred)",
    "done": "completed criteria", "pending": "pending criteria", "blockers": "blocker IDs",
    "results": "observed result per criterion; completed ones need one",
    "next_edit": "file to edit next", "next_test": "Python test file to run next",
}
LEASE = {"db": (STR, True), "task": (STR, True), "actor": (STR, True),
         "generation": (INT, True), "repo": (STR, False)}
TOOLS = {
    "validate": ("Check that a checkpoint matches the checkout: branch, exact head, clean tree, "
                 "scope and criteria. Read-only.", True,
                 {"repo": (STR, False), "checkpoint": (CHECKPOINT, True)}),
    "draft": ("Build a checkpoint from Git (branch, head, base, scope) plus your criteria and next "
              "step. Prints only what validate accepts; never invents a passing result. Read-only.",
              True, {"repo": (STR, False), "task": (STR, True), "owner": (STR, True),
                     "base": (STR, False), "scope": (STR, False), "done": (LIST, False),
                     "pending": (LIST, False), "results": (MAP, False), "blockers": (LIST, False),
                     "next_edit": (STR, False), "next_test": (STR, False)}),
    "inspect": ("Show a task's owner, status and current generation. Read-only.", True,
                {"db": (STR, True), "task": (STR, True)}),
    "init": ("Register a new task in the queue from a validated checkpoint.", False,
             {"repo": (STR, False), "db": (STR, True), "checkpoint": (CHECKPOINT, True),
              "allow": (LIST, True), "require": (LIST, True)}),
    "claim": ("Take an interrupted task; checks this checkout first.", False, LEASE),
    "interrupt": ("Release a task you hold so another actor can claim it.", False, LEASE),
    "resume": ("Re-check the checkout and return the brief: head, pending criteria, results and "
               "the suggested next command. Read-only.", True, LEASE),
    "save": ("Record progress on a task you hold with an updated checkpoint.", False,
             dict(LEASE, checkpoint=(CHECKPOINT, True))),
    "finish": ("Close a task you hold once every criterion passes.", False,
               dict(LEASE, checkpoint=(CHECKPOINT, True))),
}

class InvalidParams(Exception):
    pass


def relay_command():
    here = Path(__file__).resolve().parent
    for candidate in (here / "relay.py", here.parent.parent / "relay.py"):
        if candidate.is_file():
            return [sys.executable, "-B", str(candidate)]
    raise SystemExit("patchferry-mcp: relay.py not found next to the server or in the checkout")


def tool_list():
    tools = []
    for op, (description, read_only, fields) in TOOLS.items():
        properties = {name: dict(SCHEMA[kind], description=DOC[name]) if kind != CHECKPOINT
                      else dict(SCHEMA[kind]) for name, (kind, _) in fields.items()}
        tools.append({
            "name": f"patchferry_{op}", "description": description,
            "inputSchema": {"type": "object", "properties": properties,
                            "required": [n for n, (_, req) in fields.items() if req],
                            "additionalProperties": False},
            "annotations": {"readOnlyHint": read_only, "destructiveHint": False,
                            "idempotentHint": read_only, "openWorldHint": False},
        })
    return tools


def checked(arguments, fields):
    if type(arguments) is not dict:
        raise InvalidParams("arguments must be an object")
    unknown = set(arguments) - set(fields)
    if unknown:
        raise InvalidParams(f"unknown arguments: {', '.join(sorted(unknown))}")
    for name, (kind, required) in fields.items():
        if name not in arguments:
            if required:
                raise InvalidParams(f"missing argument: {name}")
            continue
        value = arguments[name]
        strings = {STR: [value], LIST: value, MAP: list(value) if type(value) is dict else None,
                   CHECKPOINT: [value] if type(value) is str else []}.get(kind, [])
        ok = {STR: type(value) is str, INT: type(value) is int,
              LIST: type(value) is list and all(type(v) is str for v in value),
              MAP: type(value) is dict and all(type(v) is str for v in value.values()),
              CHECKPOINT: type(value) in (dict, str)}[kind]
        if not ok:
            raise InvalidParams(f"wrong type for {name}")
        # Every string becomes a CLI argument; one that looks like an option never gets there.
        if any(not s or s.startswith("-") or "\0" in s for s in strings):
            raise InvalidParams(f"invalid value for {name}")
    return arguments


def build_argv(op, args, scratch):
    argv = ["--errors=json"]
    if "repo" in args:
        argv.append(f"--repo={args['repo']}")
    if "db" in args:
        argv.append(f"--db={args['db']}")
    argv.append(op)
    if op == "draft":
        for flag in ("task", "owner", "base", "scope", "next_edit", "next_test"):
            if flag in args:
                argv.append(f"--{flag.replace('_', '-')}={args[flag]}")
        for flag, key in (("done", "done"), ("pending", "pending"), ("blocker", "blockers")):
            argv += [f"--{flag}={v}" for v in args.get(key, [])]
        argv += [f"--result={k}={v}" for k, v in args.get("results", {}).items()]
        return argv
    if op == "inspect":
        return argv + [args["task"]]
    if op in TOOLS and "actor" in TOOLS[op][2]:
        argv += [args["task"], args["actor"], str(args["generation"])]
    if "checkpoint" in args:
        checkpoint = args["checkpoint"]
        if type(checkpoint) is dict:
            path = Path(scratch) / "checkpoint.json"
            path.write_text(json.dumps(checkpoint), encoding="utf-8")
            checkpoint = str(path)
        argv.append(checkpoint)
    if op == "init":
        argv += [f"--allow={v}" for v in args["allow"]] + [f"--require={v}" for v in args["require"]]
    return argv


def call_tool(params):
    if type(params) is not dict or type(params.get("name")) is not str:
        raise InvalidParams("expected a tool name")
    op = params["name"].removeprefix("patchferry_")
    if not params["name"].startswith("patchferry_") or op not in TOOLS:
        raise InvalidParams(f"unknown tool: {params['name']}")
    args = checked(params.get("arguments", {}), TOOLS[op][2])
    with tempfile.TemporaryDirectory(prefix="patchferry-mcp-") as scratch:
        done = subprocess.run(relay_command() + build_argv(op, args, scratch), text=True,
                              capture_output=True, stdin=subprocess.DEVNULL, timeout=TIMEOUT)
    text = done.stdout.strip() if done.returncode == 0 else done.stderr.strip()
    try:
        structured = json.loads(text)
    except json.JSONDecodeError:
        structured = None
    result = {"content": [{"type": "text", "text": text or f"exit code {done.returncode}"}],
              "isError": done.returncode != 0}
    if type(structured) is dict:
        result["structuredContent"] = structured
    return result


def handle(message):
    if type(message) is not dict or message.get("jsonrpc") != "2.0" or "method" not in message:
        return {"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "invalid request"}}
    method, params, is_request = message["method"], message.get("params"), "id" in message
    if not is_request:
        return None  # notifications, such as notifications/initialized, need no reply
    reply = {"jsonrpc": "2.0", "id": message["id"]}
    try:
        if method == "initialize":
            asked = params.get("protocolVersion") if type(params) is dict else None
            reply["result"] = {
                "protocolVersion": asked if asked in PROTOCOLS else PROTOCOLS[0],
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "patchferry", "version": version()},
                "instructions": "Hand off unfinished coding work at a verified Git commit. "
                                "Start with patchferry_draft or patchferry_inspect.",
            }
        elif method == "ping":
            reply["result"] = {}
        elif method == "tools/list":
            reply["result"] = {"tools": tool_list()}
        elif method == "tools/call":
            reply["result"] = call_tool(params)
        else:
            reply["error"] = {"code": -32601, "message": f"method not found: {method}"}
    except InvalidParams as exc:
        reply["error"] = {"code": -32602, "message": str(exc)}
    except (OSError, subprocess.SubprocessError) as exc:
        reply["error"] = {"code": -32603, "message": f"patchferry failed to run: {type(exc).__name__}"}
    return reply


def version():
    try:
        from importlib.metadata import version as installed
        return installed("patchferry")
    except Exception:
        return "0+unknown"


def main():
    for line in sys.stdin:
        if not line.strip():
            continue
        try:
            message = json.loads(line)
        except json.JSONDecodeError:
            reply = {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "parse error"}}
        else:
            reply = handle(message)
        if reply is not None:
            sys.stdout.write(json.dumps(reply) + "\n")
            sys.stdout.flush()
    return 0


if __name__ == "__main__":
    sys.exit(main())
