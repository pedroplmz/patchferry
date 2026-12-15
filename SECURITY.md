# Threat model

Run PatchFerry with trusted Git executables, local checkouts, and a SQLite queue on a local filesystem. Actor IDs are labels for cooperative clients. Anyone with write access to the queue or checkout can change that state. Use filesystem permissions appropriate to your machine and avoid shared network filesystems.

PatchFerry bounds the size of checkpoint JSON, rejects duplicate keys, validates the schema and scoped paths, and treats the suggested action as data. It disables Git's configured filesystem monitor and rejects local external clean/process filters, sparse or hidden index entries, and submodules. It checks Git status and rejects committed symlinks in scope and symlinks or junctions along the action path. Unrelated ignored files may remain on disk. Paths use a portable ASCII subset.

The ownership check applies to SQLite writes. It does not lock worktrees, guarantee that Git state stays unchanged after validation, verify that a test ran, or isolate untrusted Git configurations or code. Use distinct worktrees or clones for receivers. Review revision contents before running tests. Keep checkout and configuration quiescent during validation. Keep the queue private if its checkpoints carry sensitive task details.

For security reports, use GitHub private vulnerability reporting when enabled. Keep real checkpoints, databases, credentials, and customer code out of public issue reports.
