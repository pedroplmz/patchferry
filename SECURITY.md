# Threat model

Run PatchFerry with trusted Git executables, local checkouts, and a SQLite queue on a local filesystem. Actor IDs are labels for cooperative clients. Anyone with write access to the queue or checkout can change that state. Use filesystem permissions appropriate to your machine and avoid shared network filesystems.

PatchFerry bounds the size of checkpoint JSON, rejects duplicate keys, validates the schema and scoped paths, and treats the suggested action as data. It disables Git's configured filesystem monitor and rejects local external clean/process filters, sparse or hidden index entries, and submodules. It checks Git status and rejects committed symlinks in scope and symlinks or junctions along the action path. Unrelated ignored files may remain on disk. Paths use a portable ASCII subset.

The ownership check applies to SQLite writes. It does not lock worktrees, guarantee that Git state stays unchanged after validation, verify that a test ran, or isolate untrusted Git configurations or code. Use distinct worktrees or clones for receivers. Review revision contents before running tests. Keep checkout and configuration quiescent during validation. Keep the queue private if its checkpoints carry sensitive task details.

## Git invocation controls

Every Git call runs with inherited `GIT_*` variables removed, system and global configuration ignored (`GIT_CONFIG_NOSYSTEM=1`, `GIT_CONFIG_GLOBAL` set to the null device), no pager, no optional locks, no replace objects, no lazy fetch, and these overrides: `core.fsmonitor=false`, `core.ignoreStat=false`, `core.filemode=true`, `log.showSignature=false`. Repository-local configuration still applies, so validation inspects it first.

| Call | Purpose | Program-spawning settings and how they are handled |
|---|---|---|
| `cat-file -t`, `rev-parse`, `symbolic-ref`, `merge-base --is-ancestor`, `rev-list --merges` | Revision and branch checks | None reached |
| `config --null --name-only --list` | Detect clean/process filters | Read only; any `filter.*.clean` or `filter.*.process` (any case, subsection, include or worktree config) is rejected before `status` runs |
| `ls-files -v --stage -z` | Index flags and entries | Read only; assume-unchanged, skip-worktree, sparse and submodule entries are rejected before `status` runs |
| `status --porcelain=v1 --untracked-files=all` | Clean checkout | Filters rejected above; `core.fsmonitor` forced off; submodules rejected above |
| `log --no-show-signature --format= --name-only -z --no-renames --no-ext-diff` | Paths changed in scope | `--no-ext-diff` blocks external diff; `--no-show-signature` plus `log.showSignature=false` stop signature verification (see 0.1.1) |
| `ls-tree`, `check-ignore -q` | File modes and ignore status | None reached |

This table covers the program-spawning settings found in review and tested with sentinel scripts. It is not a sandbox, and it does not make an untrusted checkout safe to validate.

## Fixed issues

- **0.1.1, PF-SA-001 (low):** in 0.1.0, a checkout whose own `.git/config` set `log.showSignature=true` and a signing program (such as `gpg.program`) made `validate` run that program when history contained a signed commit. `git clone` does not copy `.git/config`, so exposure needed a checkout or archive prepared by someone else. 0.1.1 forces `log.showSignature=false` on every Git call and passes `--no-show-signature` to the history call. Regression tests prove a configured signing program never runs on signed or unsigned history, and that validation leaves repository configuration unchanged.

For security reports, use GitHub private vulnerability reporting when enabled. Keep real checkpoints, databases, credentials, and customer code out of public issue reports.
