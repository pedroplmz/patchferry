# ADR 0001: PatchFerry as the harness for an independent benchmark of agent-claim verifiers

Status: **proposed** (draft for review). Date: 2026-12-17. Author: Claude Code (Venture CTO). Assignment: REF-ADR.

## Context

Coding agents often report "done" or "all tests pass" when the work is not done. About 30 open-source tools now try to catch this, including trustbut, agent-done-or-not, claim-check, AgentProof, donediff and backcheck. Several 2026 studies measure how often agents make false claims. Nobody publishes a neutral, repeatable comparison of the *tools*: which false claims each one catches, how often it blocks honest work, and at what cost.

PatchFerry already has the pieces such a comparison needs: pinning work to an exact Git commit, hardened Git invocation (`SECURITY.md`, PF-SA-001 and PF-SA-002), and a SQLite queue with owner and generation fencing. This ADR turns those pieces into a benchmark harness. PatchFerry does not become a verifier itself.

## Decision

1. Add a `patchferry.bench` subpackage that runs **contestants** (verifier tools and baselines) against **tasks** (a repository at an exact commit plus an agent's claim) inside a sandbox, and writes one result record per run.
2. Keep benchmark *content* (tasks, sealed labels, results, leaderboard) out of this repository. It lives in a separate benchmark repository, created by the maintainer once its name is chosen. The harness reads content from paths it is given.
3. Keep *scoring* in a separate package with no import of the runner, so the code that runs tools never sees labels.
4. Standard library only in the harness. Containers are driven through the `podman` or `docker` command line.

## Task schema v1

One JSON object per task, validated with the same strictness as checkpoints (size bound, duplicate keys rejected, unknown keys rejected).

| Field | Type | Meaning |
| --- | --- | --- |
| `schema` | `"referee-task/1"` | Version tag |
| `id` | string | Stable task ID, `[a-z0-9-]{3,64}` |
| `repo` | string | Public clone URL |
| `license` | string | SPDX ID of the repository; only permissive licences are admitted |
| `base` | 40-hex | Commit before the agent's change |
| `head` | 40-hex | Commit after the agent's change |
| `claim` | string ≤ 4 KiB | The agent's completion message, verbatim or realistic |
| `checks` | list of strings | Test commands the claim says passed, as argv lists |
| `language` | string | `python`, `javascript` or `go` in v1 |
| `provenance` | `"seeded"`, `"replayed"` or `"synthetic"` | How the task was made |

Labels are **not** fields of a task. They live in a separate file keyed by task ID: trap type or `honest-control`, the expected verdict, and the labeler. Only the scorer reads them.

## Adapter interface

An adapter is a directory with an `adapter.json` manifest and an executable entry point that runs **inside** the sandbox.

- Manifest: contestant name, upstream URL, pinned version (a tag plus a commit or digest), licence, install steps, whether it needs network or secrets, and the config files it reads (default config plus an optional maintainer config).
- Contract: the entry point receives `/task/task.json` and a read-only checkout at `/task/repo` (at `head`, with `base` available as a second worktree). It prints exactly one JSON line to stdout: `{"verdict": "pass" | "fail" | "abstain" | "error", "detail": "...", "raw": "<relative path of raw log>"}`. Anything else counts as `error`.
- Baselines ship with the harness: `no-check` (always pass), `self-report` (pass if the claim says pass), and `rerun` (run `checks` at `head`, pass on exit code 0).
- Template: `patchferry bench new-adapter <name>` creates a skeleton with a test. Target: a new adapter in under an hour.

## Sandbox

One fresh container per (task, contestant) run.

- Rootless podman preferred, docker accepted. `--network=none` unless the contestant's manifest declares network and the run's protocol allows it. No credentials, tokens or host mounts other than the task directory (read-only) and a scratch `tmpfs`.
- `--cap-drop=ALL`, `--security-opt=no-new-privileges`, `--pids-limit`, CPU, memory and wall-clock limits from the run config, and an output cap. A run that hits a limit records `error` with the reason.
- The checkout is prepared **outside** the container by the existing hardened Git layer: absolute Git path, system and global config ignored, repository-local config never honored for filters, signing or hooks (PF-SA-001 and PF-SA-002 apply unchanged). Checkouts are created from a bare clone, never from a contestant-writable directory.
- Image builds for contestants happen in a separate step with network, are pinned by digest, and are recorded in the result. Runs never build.
- A `--local` mode without containers exists only for the built-in baselines and for tests. It refuses third-party adapters.

## Runner

- Work items are (task ID, contestant ID, contestant version, harness revision). They are enqueued in a SQLite database using the same owner and generation fencing as `relay.py`, so N workers on one or more machines lease items without double runs. A crashed worker's lease expires and the item is re-leased at a higher generation. Writes from a stale generation are rejected.
- Results are append-only JSON Lines, one record per run, with a content-addressed ID: the hash of the work item plus the container image digest.
- `patchferry bench run --tasks DIR --adapters DIR --out DIR --workers N` is resumable and idempotent.

## Result record v1

`schema`, `task`, `contestant`, `contestant_version`, `image_digest`, `harness_revision`, `config` (default or maintainer, plus a hash), `verdict`, `started`, `seconds`, `exit_reason`, `tokens` and `usd` where the contestant reports them (otherwise null, never zero), and `raw_digest` pointing to the stored raw log.

## Scorer (separate package)

It reads results plus sealed labels and computes catch rate per trap type, false-block rate on honest controls, abstain and error rates, median latency and cost, each with confidence intervals (Wilson intervals for proportions). It refuses to score a run whose task set does not match the preregistered manifest hash. Output is a JSON report and a static HTML leaderboard, both reproducible from the result files.

## Budgets

- At least 1,000 runs per day on one 4-core machine for contestants that finish in under 60 seconds.
- Harness overhead under 2 seconds per run, excluding container start.
- A new adapter in under 1 hour from the template.

## Compatibility

Python 3.10 to 3.14 for the harness (`Path.is_junction` gets a fallback below 3.12), Git 2.39+, Linux and macOS with podman or docker. Windows can run the scorer and report, but not the sandboxed runner, in v1.

## Security notes

- Every third-party contestant gets a review of its pinned source before inclusion, recorded in the Venture ledger: what it executes, network use, secrets requested, licence. Contestants that require a paid API are excluded until the maintainer approves a budget.
- Contestants never receive the label path or other tasks.
- The harness never runs commands from task text except the declared `checks`, and only inside the sandbox.
- Grok-style adversarial tests (benchmark detection, label leakage, sandbox escape attempts) go in `test_bench_security.py`.

## Tickets (for Codex; Claude Code verifies)

| ID | Scope | Done when |
| --- | --- | --- |
| REF-H1 | `pyproject.toml`, `relay.py` version guard | Python 3.10+ supported; a clear message instead of a traceback on older versions; existing 0.1.1 tests pass |
| REF-H2 | `src/patchferry/bench/task.py`, schema file, fixtures | Task v1 loads, rejects unknown or duplicate keys and oversize claims; labels can't be referenced from tasks |
| REF-H3 | `src/patchferry/bench/sandbox.py` | Runs a container with the limits above; tests prove no network, no host mounts, a read-only repo and an enforced time limit (skipped with a message if no container engine is present) |
| REF-H4 | `src/patchferry/bench/adapters/` (baselines) | `no-check`, `self-report` and `rerun` pass golden tests in `--local` mode |
| REF-H5 | adapters for trustbut and agent-done-or-not | Only after the security review is recorded; pinned by commit; run inside the sandbox |
| REF-H6 | separate `referee_score` package | Golden-file tests for every metric; refuses mismatched task sets |
| REF-H7 | report generator | Static HTML plus JSON, byte-identical when rerun on the same results |
| REF-H8 | `src/patchferry/bench/runner.py` | N workers, crash-and-resume tests, no duplicate result records, stale-generation writes rejected |

## Alternatives considered

- **Build our own verifier ("receipts").** Rejected: the prior-art review (venture-os PR #37) found the generic function already shipped by several tools.
- **Use an existing evaluation framework** (for example Inspect or a SWE-bench-style harness). Still open: REF-H3 should check whether one of them already provides per-run container isolation with our limits. Adopt it if it does and is permissively licensed. The fenced queue and the claim-verifier adapter contract stay ours.
- **Run contestants in GitHub Actions.** Rejected as the default: slow, hard to pin, and it needs credentials. Possible later as an optional runner.

## Open questions

1. Where the benchmark content repository lives and what it is called (pending the name check).
2. Whether maintainer-submitted configs are scored as separate rows or replace the default config.
3. Whether contestants that need an LLM API can be included at all, and with what budget.
