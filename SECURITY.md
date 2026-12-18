# Threat model

Run PatchFerry with trusted Git executables, local checkouts, and a SQLite queue on a local filesystem. Actor IDs are labels for cooperative clients. Anyone with write access to the queue or checkout can change that state. Use filesystem permissions appropriate to your machine and avoid shared network filesystems.

PatchFerry bounds the size of checkpoint JSON, rejects duplicate keys, validates the schema and scoped paths, and treats the suggested action as data. It disables Git's configured filesystem monitor and rejects local external clean/process filters, sparse or hidden index entries, and submodules. It checks Git status and rejects committed symlinks in scope and symlinks or junctions along the action path. Unrelated ignored files may remain on disk. Paths use a portable ASCII subset.

The ownership check applies to SQLite writes. It does not lock worktrees, guarantee that Git state stays unchanged after validation, verify that a test ran, or isolate untrusted Git configurations or code. Use distinct worktrees or clones for receivers. Review revision contents before running tests. Keep checkout and configuration quiescent during validation. Keep the queue private if its checkpoints carry sensitive task details.

## Git invocation controls

PatchFerry runs Git by absolute path. Before every call it resolves Git from `PATH`, skipping empty and relative entries, any entry or executable that after following links lies inside the checkout, and the current directory itself. Subdirectories of the current directory outside the checkout stay eligible, so Git installed under it (for example `~/.local/bin` when run from `~`) still works, including when run from the filesystem root. On Windows only `git.exe` and `git.com` count. This assumes the remaining `PATH` entries and the Git installation are trusted: PatchFerry can't protect against a `PATH` that already points at an attacker-controlled directory elsewhere. Every Git call runs with inherited `GIT_*` variables removed, system and global configuration ignored (`GIT_CONFIG_NOSYSTEM=1`, `GIT_CONFIG_GLOBAL` set to the null device), no pager, no optional locks, no replace objects, no lazy fetch, and these overrides: `core.fsmonitor=false`, `core.ignoreStat=false`, `core.filemode=true`, `log.showSignature=false`. Repository-local configuration still applies, so validation inspects it first.

| Call | Purpose | Program-spawning settings and how they are handled |
|---|---|---|
| `cat-file -t`, `rev-parse`, `symbolic-ref`, `merge-base --is-ancestor`, `rev-list --merges` | Revision and branch checks | None reached |
| `config --null --name-only --list` | Detect clean/process filters | Read only; any `filter.*.clean` or `filter.*.process` (any case, subsection, include or worktree config) is rejected before `status` runs |
| `ls-files -v --stage -z` | Index flags and entries | Read only; assume-unchanged, skip-worktree, sparse and submodule entries are rejected before `status` runs |
| `status --porcelain=v1 --untracked-files=all` | Clean checkout | Filters rejected above; `core.fsmonitor` forced off; submodules rejected above |
| `log --no-show-signature --format= --name-only -z --no-renames --no-ext-diff` | Paths changed in scope | `--no-ext-diff` blocks external diff; `--no-show-signature` plus `log.showSignature=false` stop signature verification (see 0.1.1) |
| `ls-tree`, `check-ignore -q` | File modes and ignore status | None reached |

This table covers the program-spawning settings found in review and tested with sentinel scripts. It is not a sandbox, and it does not make an untrusted checkout safe to validate.

## Check execution

`check` without `--run` only reads Git. `check --run` executes code, so it is opt-in twice: the repository must commit `.patchferry/checks.json`, and the receiver must pass `--run` after reading the plan.

- **Where commands come from.** Only `.patchferry/checks.json` at the task's base revision, read with `git show`. The checkpoint can name criterion IDs, but it can't add or change a command. Paths in a task's scope can't start with a dot, so the sender's commits can't touch `.patchferry/` either. Reading at base is defense in depth on top of that.
- **What a command can be.** A Python module and string arguments, run as `python -B -m <module> <args>` with the interpreter that runs PatchFerry, without a shell and without resolving any program from `PATH`. Module names must be dotted identifiers. Up to 100 checks and 50 arguments each.
- **How it runs.** It runs in the receiving checkout, after `validate` passes. The environment keeps only `PATH`, temp and locale variables, plus `PYTHONDONTWRITEBYTECODE=1`, `PYTHONNOUSERSITE=1` and a fixed hash seed. Standard input is closed, each check has a timeout (default 120 s, at most 600 s), and its output is captured with a SHA-256 digest. A timeout counts as a failure, never as a pass. The report says whether the checkout was still clean afterwards.
- **What it doesn't protect against.** The module imports the sender's code at the checkpoint head, so `--run` executes that code with your user's permissions. That is the same as running the tests yourself. Run it only in a checkout you would run tests in, and use a container or VM for senders you don't trust.

## Fixed issues

- **0.1.1, PF-SA-001 (low):** in 0.1.0, a checkout whose own `.git/config` set `log.showSignature=true` and a signing program (such as `gpg.program`) made `validate` run that program when history contained a signed commit. `git clone` does not copy `.git/config`, so exposure needed a checkout or archive prepared by someone else. 0.1.1 forces `log.showSignature=false` on every Git call and passes `--no-show-signature` to the history call. Regression tests prove a configured signing program never runs on signed or unsigned history, and that validation leaves repository configuration unchanged.
- **0.1.1, PF-SA-002 (moderate):** in 0.1.0, PatchFerry started Git by its bare name. On Windows, process creation searches the current directory first, so running `relay.py` from inside a cloned repository that contains a committed `git.exe` ran that file before any validation. On POSIX the same happened only with an empty or relative `PATH` entry. Unlike PF-SA-001, an ordinary `git clone` is enough to deliver the file. 0.1.1 resolves Git as described above and runs it by absolute path. Regression tests cover empty, `.`, relative and absolute entries pointing into the checkout or current directory (including through a link), and check that `validate` still succeeds with the expected result while a plain `PATH` lookup in the same setup runs the planted file. Further tests check that Git installed beneath the current directory but outside the checkout is still found, and that `validate` works when run from the filesystem root. The demo, benchmark and test helpers use the same resolver.

For security reports, use GitHub private vulnerability reporting when enabled. Keep real checkpoints, databases, credentials, and customer code out of public issue reports.
