# ADR 0001: Verification receipts

- **Status:** Proposed, 2026-12-17. Accepted when merged to `main`.
- **Owner:** Claude Code (CTO). Implementation by Codex under tickets `PF-R1` to `PF-R10`. Claude Code reviews and verifies; it does not implement them.
- **Applies from:** PatchFerry 0.2.0. Builds on 0.1.1 (`6090dbd312341c6ef96612d94d2cc35e97721b3d`).

## 1. Context

An agent that says "done, tests pass" is making a claim. Today PatchFerry records that claim (`tests: {"id": "pass"}` in a checkpoint) and states plainly that it never runs tests ([SECURITY.md](../../SECURITY.md)). Nobody downstream can tell a re-checked claim from an unchecked one.

A **receipt** is the missing record: a small, versioned JSON document saying that a named verifier re-ran a named command at an exact commit, in a stated sandbox, and what happened. It is evidence that anyone can re-create by running the same command again, not a signature.

The design has to keep what makes PatchFerry usable today: no dependencies, no server, works on a developer laptop and in CI, and the Git hardening from PF-SA-001 and PF-SA-002.

## 2. Decision summary

1. New commands: `patchferry verify` produces a receipt; `patchferry receipt show|check` reads and validates them.
2. Receipt schema `patchferry.receipt/v1`, canonical JSON, at most 8 KiB, identified by its SHA-256.
3. Receipts are stored as JSON Lines in Git notes under `refs/notes/patchferry`, and summarized in a GitHub Actions job summary (the check). No server.
4. The command runs in a sandbox behind one interface with three backends: `worktree` (default), `container`, and `none` (refused unless `--unsafe`).
5. The security model extends SECURITY.md: repo-local Git config and hooks are never honored, network is denied by default and the receipt says how strongly, and every run has a timeout and output cap.
6. Supported platforms: Python 3.10+, Git 2.39+, Linux, macOS and Windows.
7. Budget: verify overhead under 10% of the command's own run time; receipts under 8 KiB.

## 3. Receipt schema v1

### 3.1 Example

```json
{
  "schema": "patchferry.receipt/v1",
  "claim": {"type": "tests-pass", "claimant": "codex", "checkpoint": {"task": "calculator", "generation": 4}},
  "subject": {"repo": "github.com/pedroplmz/patchferry", "commit": "6090dbd312341c6ef96612d94d2cc35e97721b3d", "tree": "<40 hex>"},
  "command": {"argv": ["python", "-B", "-m", "unittest"], "cwd": ".", "timeout_s": 600, "env_passed": []},
  "environment": {
    "fingerprint": "sha256:<64 hex>",
    "os": "linux", "os_release": "6.8.0", "arch": "x86_64",
    "python": "cpython-3.13.1", "git": "2.43.0", "patchferry": "0.2.0",
    "runtime": null
  },
  "sandbox": {"kind": "worktree", "network": "best-effort", "unsafe": false},
  "result": {"exit_code": 0, "timed_out": false, "duration_ms": 6176, "verdict": "confirmed"},
  "tests": {"parser": "unittest-text/1", "ran": 31, "passed": 30, "failed": 0, "errors": 0, "skipped": 1},
  "assertions": {"result": "present", "method": "python-ast/1", "tests_scanned": 31, "tests_without_assertions": 0},
  "mutation": null,
  "output": {"digest": "sha256:<64 hex>", "bytes": 4812, "truncated": false},
  "timestamps": {"started": "2026-12-17T09:51:01Z", "finished": "2026-12-17T09:51:07Z"},
  "verifier": {"id": "claude-code", "independent": true, "ci": null},
  "id": "sha256:<64 hex>"
}
```

With real-length values this receipt is 1,326 bytes in canonical form. Filling every optional field (CI provenance, a container image, a mutation sample) and a 1,024-byte argv gives 2,869 bytes (measured 2026-12-17).

### 3.2 Fields

| Field | Type and bounds | Meaning |
|---|---|---|
| `schema` | exactly `patchferry.receipt/v1` | Readers reject unknown majors. Adding an optional field is a minor change and keeps `v1`. Renaming, removing or changing the meaning of a field needs `v2` and a new ADR. |
| `claim.type` | `tests-pass`, `command-succeeds`, `tests-fail` | What was claimed. `tests-fail` confirms a reported failure (a reproduction, as in the handoff demo). |
| `claim.claimant` | token (the checkpoint `TOKEN` rule, at most 64 characters) | Who made the claim. A label, not an authenticated identity. |
| `claim.checkpoint` | `null` or `{task, generation}` | Links the receipt to a PatchFerry checkpoint when there is one. |
| `subject.repo` | at most 200 ASCII characters, no credentials, or `null` | Canonical remote (`host/owner/name`) when known. |
| `subject.commit` | 40 or 64 lowercase hex | The exact commit. Never a branch name or short SHA. |
| `subject.tree` | 40 or 64 lowercase hex | Tree of that commit, re-checked after the sandbox is built (§5.2). |
| `command.argv` | list of 1 to 32 strings, at most 1,024 bytes in total | Run without a shell. `cwd` is a `safe_path` inside the tree, or `.`. |
| `command.timeout_s` | integer, 1 to 3,600, default 600 | Wall-clock limit. |
| `command.env_passed` | list of variable **names** | Variables passed through with `--env`. Values are never recorded. |
| `environment.*` | short strings; `runtime` is `null` or `{engine, image}` with the image pinned by digest | Inputs to `fingerprint` = SHA-256 of their canonical JSON. Two receipts with the same fingerprint ran on comparable machines. |
| `sandbox.kind` | `worktree`, `container`, `none` | Backend used (§5). |
| `sandbox.network` | `denied`, `best-effort`, `allowed` | How strongly network denial was enforced. It is never rounded up. |
| `sandbox.unsafe` | boolean | True only for `none`. |
| `result.exit_code` | integer, or `null` on timeout | Exit status of the command's process. |
| `result.verdict` | `confirmed`, `refuted`, `inconclusive` | Rules in §3.3. |
| `tests` | `null` or non-negative integers plus `parser` id | Counts read from the command's output or a JUnit XML file (§6). `null` when no parser matched. |
| `assertions.result` | `present`, `partial`, `absent`, `unknown` | Whether the tests that ran contain assertions (§6.2). |
| `mutation` | `null` or `{seed, operators, sampled, killed, survived}`, `operators` at most 16 names | Optional mutation sample (§6.3). |
| `output.digest` | SHA-256 of the full combined stdout and stderr stream | The text itself is never stored in the receipt (§7.5). |
| `output.truncated` | boolean | True when the kept tail hit the cap. The digest still covers the whole stream. |
| `timestamps.*` | UTC, `YYYY-MM-DDTHH:MM:SSZ` | Start and end of the command. |
| `verifier.id` | token | Who ran `verify` (`--verifier` or `PATCHFERRY_VERIFIER`). |
| `verifier.independent` | boolean | `verifier.id != claim.claimant`. This is a label check, not proof. |
| `verifier.ci` | `null` or `{provider, run_url, run_attempt, workflow_ref}` | Set from the CI environment by the GitHub Action (§4.2). |
| `id` | `sha256:` plus 64 hex | Digest of the canonical form of every other field. |

**Canonical form.** UTF-8 JSON with sorted keys, separators `,` and `:`, `ensure_ascii=True`, and no floating-point numbers anywhere: durations are integer milliseconds. This makes `id` reproducible in any language without a JCS library. The serializer refuses a receipt whose canonical form exceeds 8,192 bytes.

### 3.3 Verdict rules

| Claim | `confirmed` when | `refuted` when | otherwise |
|---|---|---|---|
| `tests-pass` | exit 0, `tests.ran > 0`, `failed + errors == 0`, `assertions.result != "absent"` | non-zero exit, or `failed + errors > 0`, or `ran == 0`, or assertions `absent` | `inconclusive` (timeout, no parser matched, sandbox error) |
| `command-succeeds` | exit 0 | non-zero exit | `inconclusive` on timeout or sandbox error |
| `tests-fail` | non-zero exit and `failed + errors > 0` | exit 0 | `inconclusive` |

`ran == 0` refutes a `tests-pass` claim on purpose: "0 tests, OK" is the most common false "done". CLI exit status is 0 for `confirmed`, 1 for `refuted`, and 2 for `inconclusive` or a usage error. A receipt from `sandbox.kind = none` can never count as `confirmed` under `receipt check`'s default policy, whatever its verdict field says.

## 4. Storage

### 4.1 Git notes

- Ref: `refs/notes/patchferry`. The note is attached to `subject.commit`.
- Note body: JSON Lines, one canonical receipt per line, so a commit can carry receipts from several verifiers and claims.
- Merging: `git notes merge -s cat_sort_uniq` concatenates the two sides, sorts them and removes duplicates. Receipts are self-contained lines, so concurrent verifiers never conflict. (Checked on Git 2.43.0, 2026-12-17.)
- Writing uses plumbing only: `hash-object -w --no-filters --stdin`, `mktree`, `commit-tree --no-gpg-sign`, then `update-ref refs/notes/patchferry <new> <old>`. The compare-and-swap on the old value turns a lost race into a retry (at most 3), never a silent overwrite. All of these run under the hardened environment of §7.1. `git notes add` is not used, because it reads more configuration than we need.
- Author and committer of the notes commit are set explicitly (`patchferry <patchferry@invalid>`) through the controlled environment, since global configuration is ignored.
- Sharing is the user's choice: `git push origin refs/notes/patchferry` and `git fetch origin refs/notes/patchferry:refs/notes/patchferry-remote`, then merge. PatchFerry never pushes by itself, except in the GitHub Action when the workflow author opts in.

### 4.2 GitHub check

A composite action (`action.yml` at the repo root) runs `patchferry verify` in the workflow job. The job **is** the check: its conclusion follows the verdict (success only for `confirmed`). The receipt is rendered as a short table in `$GITHUB_STEP_SUMMARY`, with the full JSON in a collapsed block. The action fills `verifier.ci` from `GITHUB_SERVER_URL`, `GITHUB_REPOSITORY`, `GITHUB_RUN_ID`, `GITHUB_RUN_ATTEMPT` and `GITHUB_WORKFLOW_REF`. Pushing the note is off by default (`push-note: false`). Turning it on needs `contents: write`, which the workflow author grants knowingly. The action calls no GitHub API itself. Nothing runs on a server Venture operates.

### 4.3 What a receipt does not prove

Anyone who can push `refs/notes/patchferry` can write a receipt. In v1, trust comes from two things. First, re-runnability: `patchferry verify` at the same commit with the same command should give the same verdict and tests, and a different verdict is itself a finding. Second, CI provenance: `verifier.ci.run_url` points at a GitHub-run job whose log can be inspected. Signed receipts (Sigstore or SSH-signed notes commits) are deferred to a later ADR, so that v1 stays dependency-free.

## 5. Sandbox interface

### 5.1 Interface

```python
class Sandbox(Protocol):
    kind: str                         # "worktree" | "container" | "none"
    def prepare(self, source: Path, commit: str) -> Prepared: ...    # materialize the exact tree
    def run(self, prepared: Prepared, argv: list[str], cwd: str,
            env: dict[str, str], timeout_s: int, output_cap: int) -> RunResult: ...
    def network_level(self) -> str:   # "denied" | "best-effort" | "allowed"
    def cleanup(self, prepared: Prepared) -> None: ...                # always called, including after errors
```

`RunResult` carries the exit code, the timeout flag, duration, the output digest and byte count, the kept output tail (in memory only, used by the parsers), and the truncation flag. Backends never see claim text. The command comes only from the verifier's own `--` arguments (§7.4).

### 5.2 `worktree` (default)

Built so that nothing from the source repository's configuration, hooks or working state reaches the run:

1. Resolve the source's object directory with the hardened `git rev-parse --git-common-dir`.
2. Create a temporary bare scratch repository whose `objects/info/alternates` points at that object directory. Its configuration is written by PatchFerry: no filter drivers, `core.hooksPath` pointing at an empty directory, `core.symlinks` set to the platform default, and `core.autocrlf=false`.
3. `git --git-dir=<scratch> --work-tree=<wt> read-tree <commit>`, then `checkout-index -a -f`.
4. Re-check: `write-tree` in the scratch repository must equal `subject.tree`. Refuse otherwise.
5. Refuse trees with gitlinks (submodules). LFS pointers stay as pointers, because the smudge filter is deliberately not configured. Both limits are documented.
6. Run the command in `<wt>/<cwd>` with the environment of §7.3. Delete the scratch repository and worktree afterwards.

Measured on Git 2.43.0 (2026-12-17) with a source repository that had a logging smudge filter, a `post-checkout` hook and a `reference-transaction` hook: this sequence ran none of them and produced a byte-identical tree. `git worktree add` on the same repository ran all three. That is why `git worktree add` is never used.

What `worktree` does **not** do: contain the code under test. The tests are code from the commit and run with the user's privileges. `worktree` guarantees a clean, exact tree and a scrubbed environment; it is for cooperative agents on a trusted machine, the same trust model PatchFerry has today. Use `container` for commits you do not trust.

Network: on Linux, when an unprivileged `unshare --user --net` (util-linux, resolved like Git) works, the command runs in an empty network namespace and the receipt says `denied`. Otherwise the proxy variables are pointed at a closed local port (`http://127.0.0.1:9`), `NO_PROXY` is cleared, and the receipt says `best-effort`. `--require-isolation` refuses to run unless the level is `denied`.

### 5.3 `container`

- Engine: `podman` (preferred) or `docker`, resolved from trusted `PATH` entries exactly like Git (§7.1).
- Image: required, and pinned by digest (`--image name@sha256:...`). A tag alone is refused. The digest goes into `environment.runtime.image`.
- Flags: `run --rm --network none --cap-drop ALL --security-opt no-new-privileges --pids-limit 1024 --memory 4g --user <uid>:<gid> -v <wt>:/work -w /work/<cwd>`. Nothing else from the host is mounted. The worktree is prepared on the host by §5.2 steps 1 to 5 and bind-mounted. The engine's own configuration and credentials are trusted inputs.
- Network level: `denied`.

### 5.4 `none`

Runs the command directly in the given checkout, dirty state included. It is refused unless `--unsafe` is passed. The receipt records `kind: none, unsafe: true`. It exists for debugging and for measuring sandbox overhead. Policies reject it.

## 6. Results the receipt reports

### 6.1 Test counts

Parsers are pure functions over the kept output tail (or a file), each with a versioned id:

- `unittest-text/1`: `Ran N tests` and the final `OK` or `FAILED (failures=a, errors=b, skipped=c)` line.
- `pytest-text/1`: the final `= N passed, M failed, K skipped ... =` summary line.
- `junit-xml/1`: `--junit <path inside the worktree>`, at most 1 MiB, DOCTYPE refused, read with the standard library. It works for any language whose runner writes JUnit XML.

The first parser that matches exactly one summary wins. Ambiguous or missing summaries give `tests: null`.

### 6.2 Assertion presence

`python-ast/1` parses the test modules that the run collected (the `unittest` or `pytest` discovery rules, applied to the files in the tree, never imported). A test function counts as asserting if its body contains an `assert` statement, a `self.assert*` or `self.fail` call, or a `pytest.raises` or `pytest.fail` call, directly or through a helper defined in the same module. Result: `present` (all do), `partial` (some do), `absent` (none do), `unknown` (not Python, or it can't tell). The check is static and cheap. It catches empty and assertion-free tests, which are a common fake "done". It doesn't judge test quality; that is what the mutation sample is for.

### 6.3 Mutation sample (optional)

`--mutate N` applies N single-site mutations to the Python files changed between `--base` and the commit. Operators: comparison flip, `and`/`or` swap, boolean constant flip, return-`None`, statement deletion. The site choice is seeded with the commit id, so the same inputs pick the same sites. Each mutant runs in its own prepared sandbox. A mutant is `killed` if the command fails. In v1 this is reported, not used to decide the verdict. `receipt check --min-kill R` can enforce a ratio. It is excluded from the overhead budget, because it costs N extra runs by design.

## 7. Security model (extends SECURITY.md)

PatchFerry still assumes a trusted machine, trusted `PATH` entries outside the checkout, and a trusted Git installation. Receipts add one large new capability, running a command. These rules keep it bounded.

### 7.1 Git and program resolution

- Every external program (Git, `unshare`, `podman` or `docker`, `taskkill` on Windows, and `argv[0]` of the command itself) is resolved to an absolute path with the PF-SA-002 resolver, generalized from `find_git` to `find_program(name)`. Entries inside the source checkout, the sandbox worktree or the scratch repository, and the current directory itself, are skipped. Resolving `argv[0]` matters most on Windows: process creation searches the current directory first, and here the current directory is the worktree, which holds code from the commit under test. That is the PF-SA-002 attack in a new place.
- Every Git call keeps the 0.1.1 controls (inherited `GIT_*` removed, no system or global config, `core.fsmonitor=false`, `log.showSignature=false`, and so on) and adds `core.hooksPath=<empty directory owned by PatchFerry>` and `commit.gpgSign=false`. The empty hooks path also stops the `reference-transaction` hook, which `update-ref` otherwise runs (observed on Git 2.43.0).

### 7.2 Repo-local configuration and hooks are never honored

PF-SA-001 showed that a repository's own `.git/config` can make an ordinary read command start a program (`gpg.program` through `log.showSignature`). The receipts path doesn't try to list every dangerous key. It avoids reading the source configuration wherever it can:

- The tree is materialized in a scratch repository whose configuration PatchFerry writes (§5.2), so the source's filters, hooks, `core.*` settings and attributes-to-driver mappings never apply.
- Only three kinds of call touch the source repository: `rev-parse --git-common-dir`, `cat-file -e <commit>^{commit}`, and the plumbing notes write of §4.1. Each is in SECURITY.md's call table with the settings it can reach, and each runs with hooks disabled.
- `verify` never runs `git status`, `git log`, `git worktree add`, `git checkout`, `git notes add` or porcelain commands on the source.

### 7.3 Environment of the command

The command starts with an allowlist, not a copy: `PATH` (trusted entries only), `LANG` and `LC_ALL`, `TZ=UTC`, `SOURCE_DATE_EPOCH` set to the commit time, `HOME`, `TMPDIR`, `TEMP` and `TMP` pointing into the scratch area, and on Windows `SYSTEMROOT`, `COMSPEC` and `PATHEXT`. Every `GIT_*` variable is removed, and so are tokens such as `GITHUB_TOKEN`, cloud credentials, and anything else not on the list. `--env NAME` passes one variable through; its name, never its value, goes in `command.env_passed`.

### 7.4 Where the command comes from

Only from the verifier's own invocation: `patchferry verify --claim tests-pass -- python -B -m unittest`. A claim file or checkpoint may *propose* a command. `verify --from-claim file.json` shows it and runs it only when the verifier also passes `--accept-claimed-command`, and the receipt records that the command came from the claimant. This keeps the 0.1 rule that checkpoint text is data.

### 7.5 Timeouts, output caps and process cleanup

- Wall-clock timeout per run (`timeout_s`, default 600 s). On expiry the whole process tree is killed: a new session and `killpg` on POSIX; a new process group and `taskkill /T /F` (resolved by absolute path) on Windows. `result.timed_out` is set and the verdict is `inconclusive`.
- Output is streamed: every byte goes into the SHA-256 digest, at most the last 1 MiB is kept in memory for the parsers, and nothing is written to disk unless `--keep-output <path outside the worktree>` is given. Test output can contain secrets, and notes are often pushed, so receipts never contain output text.
- Scratch directories are created with mode 0700 under the system temporary directory and removed in a `finally` block. A leftover directory after a crash is reported by the next `verify` run.

### 7.6 Disclosure

New findings in this path follow SECURITY.md: private report, fix, then a note in the CHANGELOG and release notes in the same release. PF-SA-001 and PF-SA-002 are the precedents.

## 8. Compatibility

| Area | Decision | How it is checked |
|---|---|---|
| Python | 3.10 and later. Replace `Path.is_junction()` (3.12+) with a helper: on Windows, `os.lstat` with `st_file_attributes & FILE_ATTRIBUTE_REPARSE_POINT` and `st_reparse_tag == IO_REPARSE_TAG_MOUNT_POINT`; elsewhere, `False`. Don't use 3.11+ features such as `tomllib`, `ExceptionGroup` or `datetime.UTC`, or 3.12+ ones such as `os.unshare`. | Measured 2026-12-17 at `6090dbd` on Python 3.11.18: all 18 test failures, and the demo and benchmark failures, come from that one call. CI runs 3.10 to 3.14. |
| Git | 2.39 and later (Debian 12). Uses `notes`, `read-tree`, `checkout-index`, `write-tree`, `mktree`, `commit-tree --no-gpg-sign`, `update-ref` with an old value, alternates and `core.hooksPath`. All of these predate 2.39. | CI container jobs: `debian:12` (Git 2.39.x) and `ubuntu:24.04` (Git 2.43.0). |
| OS | Linux, macOS and Windows for `worktree` and `none`. `container` needs a Linux engine (Docker Desktop or Podman machine on macOS and Windows). Windows paths are handled through `pathlib`, process trees through `taskkill`, and symlinks in trees follow `core.symlinks`. | CI on `ubuntu-latest`, `macos-latest` and `windows-latest`. |
| Packaging | New code lives in `src/patchferry/` (`receipt.py`, `sandbox.py`, `verify.py`, `notes.py`, `parsers.py`, `mutate.py`), next to the `relay.py` mapping from the PyPI packaging. The standard library only. | The wheel smoke test runs `patchferry verify` from a clean venv. |

## 9. Performance budget

- **Overhead:** `verify` wall time minus the command's own wall time must be under 10% of the command's wall time. Commands that run under 5 s get an absolute allowance of 500 ms instead, because process start-up alone takes a few hundred milliseconds. The tree is materialized with `checkout-index`, which writes each file once, and parsers and the assertion scan read data already in memory or a few test files.
- **Receipt:** at most 8,192 bytes in canonical form, enforced by the serializer. A typical receipt is about 1.3 KiB, and the largest measured with every field filled is 2.9 KiB.
- **Measurement:** `benchmark.py` gains a `verify` section with two cases, PatchFerry's own suite and a synthetic repository of 10,000 files and 1,000 trivial tests. It reports overhead in milliseconds and percent, and the canonical receipt size. CI fails when either budget is exceeded on Linux; macOS and Windows values are recorded, not enforced, until we have two weeks of baseline.

## 10. Alternatives considered

| Option | Why not |
|---|---|
| `git worktree add` for the clean tree | Runs the source's smudge filters and `post-checkout` and `reference-transaction` hooks (measured above). |
| `git archive` piped to extraction | Honors `export-ignore` and `export-subst` from the commit's own attributes, so the tested tree can differ from the commit. |
| A receipt server or database | Adds an operator, credentials and an availability dependency. Git notes travel with the repository, and CI provides the hosted view. |
| Storing output text in receipts | Size, and secret leakage when notes are pushed. A digest gives integrity without the text. |
| in-toto/SLSA attestations now | Good long-term interoperability, but it adds dependencies and signing infrastructure. A later ADR can map `patchferry.receipt/v1` into an in-toto predicate without changing v1. |
| Using `none` as the default | Fastest, but it would certify dirty working state, which is exactly the false "done" receipts exist to catch. |

## 11. Consequences

- PatchFerry gains a second, larger capability. The README's "it never runs your tests" stays true for `validate`, `claim`, `resume`, `save` and `finish`, and becomes "except `verify`, which runs only the command you give it, in a sandbox".
- SECURITY.md gets a new section for `verify` and three new rows in the Git call table (§7.2). The `worktree` limits (no containment of hostile code) are stated where users will read them.
- Checkpoints can later require a confirmed receipt for each `pass` result before `finish`. That's a separate decision, after v1 has real use.
- Venture OS uses `verify` in its own gate (dogfood). Those receipts are labeled internal and never counted as adoption.

## 12. Implementation tickets

Recorded in the Venture OS ledger as `ops/assignments/PF-R1.json` to `PF-R10.json`, owner Codex, each with files in scope, acceptance tests written first, and a stop condition.

| Ticket | Scope | Depends on |
|---|---|---|
| PF-R1 | Python 3.10 compatibility (`is_junction` helper) | — |
| PF-R2 | Receipt schema, canonical JSON, id, 8 KiB cap, validator, JSON Schema file | — |
| PF-R3 | `find_program` resolver and Git hooks/signing controls | PF-R1 |
| PF-R4 | Sandbox interface, `worktree` and `none` backends, environment, timeout, output cap | PF-R3 |
| PF-R5 | Test-count parsers and Python assertion-presence scan | PF-R2 |
| PF-R6 | `verify` command, verdicts, environment fingerprint, overhead benchmark | PF-R2, PF-R4, PF-R5 |
| PF-R7 | Git notes storage and `receipt show|check` | PF-R2, PF-R3 |
| PF-R8 | `container` backend | PF-R4 |
| PF-R9 | GitHub Action and job-summary check | PF-R6, PF-R7 |
| PF-R10 | Optional mutation sample | PF-R6 |
