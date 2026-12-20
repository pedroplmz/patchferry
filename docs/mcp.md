# MCP server

`patchferry-mcp` makes every PatchFerry command a tool that a coding agent can call over the [Model Context Protocol](https://modelcontextprotocol.io/) (stdio). It adds no rules of its own: each call runs the same CLI with `--errors json`, without a shell, and returns the command's JSON.

## Set up

After `python -m pip install patchferry`:

```console
claude mcp add patchferry -- patchferry-mcp
```

For Codex, add this to `~/.codex/config.toml`:

```toml
[mcp_servers.patchferry]
command = "patchferry-mcp"
```

From a source checkout, use `python /path/to/patchferry/src/patchferry/mcp_server.py` as the command.

The server runs in the directory the client starts it in. Pass `repo` to point a tool at another checkout, and keep `db` outside every checkout.

## Tools

| Tool | Changes state? | Arguments (required in bold) |
|---|---|---|
| `patchferry_draft` | no | **task**, **owner**, repo, base, scope, done, pending, results, blockers, next_edit, next_test |
| `patchferry_validate` | no | **checkpoint**, repo |
| `patchferry_inspect` | no | **db**, **task** |
| `patchferry_resume` | no | **db**, **task**, **actor**, **generation**, repo |
| `patchferry_init` | queue | **db**, **checkpoint**, **allow**, **require**, repo |
| `patchferry_claim`, `patchferry_interrupt` | queue | **db**, **task**, **actor**, **generation**, repo |
| `patchferry_save`, `patchferry_finish` | queue | **db**, **task**, **actor**, **generation**, **checkpoint**, repo |

`checkpoint` is either the checkpoint object or a path to its JSON file. An object is written to a private temporary directory for the call and removed afterwards. `results` maps criterion IDs to `pass`, `fail` or `not_run`, as in `draft --result`.

On success the tool returns the command's JSON as text and as `structuredContent`. On a refusal it returns `isError: true` with the same object `--errors json` prints, for example:

```json
{"error": "stale lease generation", "details": {"current": 2, "given": 7}, "exit_code": 2}
```

Read [errors an agent can parse](agent-quickstart.md#errors-an-agent-can-parse) for the details each refusal carries.

Missing arguments, wrong types, unknown arguments and any string that starts with `-` are rejected as invalid parameters (JSON-RPC `-32602`) before the CLI runs, so a value can never be read as an option.

## Limits

The server is a local stdio process with the same trust model as the CLI ([SECURITY.md](../SECURITY.md)): it runs Git with the documented controls and never runs your tests or checkpoint text. Tool annotations mark the read-only tools, but your client decides what to ask you before a call. Tested with the protocol test suite (`test_mcp.py`) and a connection check from Claude Code (`claude mcp list`). Codex and other clients are not tested yet.
