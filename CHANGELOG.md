# Unreleased

- New `check` command: re-runs the checks a repository declares in `.patchferry/checks.json`, read from a policy ref the receiver names (`--policy-ref main`), and marks each test claim in a checkpoint as verified or contradicted. Dry run by default; `--run` executes. Each check runs in its own process group with a timeout and an output cap, and all checks share a total time budget. Exit code 0 only when every claim was reproduced. See [check execution](SECURITY.md#check-execution).
- Hand-off on a typical project layout: scope `.` covers changes that span top-level directories (for example `src/` and `tests/`), and `draft` infers it. Hidden paths, such as `.github/`, are still outside every scope.
- Paths may contain segments that start with `_`, such as `__init__.py` and `__tests__/`. A change to a Python package's `__init__.py` was refused as outside the scope.
- `resume` suggests `python -B -m unittest discover -s <dir> -p <file>`. Tests in `tests/` can import the package from the checkout root, tests that import a neighbouring module still work, a test file without a `__main__` block no longer exits 0 having run nothing, and no `__pycache__` files are left to make the next `save` or `finish` fail as a dirty checkout.
- `draft` prints one stderr line naming what forced scope `.` (a JSON `notice` with `--errors json`).
- `draft` without `--db` skips a default branch that is the current branch, so after `git clone --branch <feature>` it no longer takes the sender's head as the base.
- `draft --db` takes the base and scope of a task already in the queue, so a receiver's draft no longer depends on the clone's default branch.
- `--errors json` names the changed fields when a checkpoint's policy changes.

# 0.1.1

- Security (PF-SA-002, moderate): never run a `git` executable from the checkout or current directory. PatchFerry now resolves Git only from absolute `PATH` entries outside the checkout and other than the current directory, and runs it by absolute path. The demo and benchmark use the same resolver. Upgrade if you run PatchFerry on Windows from inside a cloned repository. See [SECURITY.md](SECURITY.md#fixed-issues).
- Security (PF-SA-001, low): stop a repository-configured signing program from running during `validate`. Every Git call now sets `log.showSignature=false`, and the history call also passes `--no-show-signature`. See [SECURITY.md](SECURITY.md#fixed-issues).
- Tests: cover more filter variants (mixed case, subsections, multiple values, `include.path`, worktree config) and prove with sentinel scripts that no filter or signing program runs.
- CI: run on Linux, Windows and macOS with Python 3.12, 3.13 and 3.14, plus Ubuntu 24.04's packaged Git 2.43.0, the minimum supported version.
- Docs: list every Git call and its controls in SECURITY.md.

# 0.1.0

- Validate commit, branch, clean worktree, path scope, and acceptance-criteria evidence.
- Transfer a local task through interrupt, claim, resume, save, and finish operations.
- Recover the current generation with `inspect` when an operation response is lost.
- Exercise a complete handoff with the self-contained demo and compare three handoff formats with the synthetic benchmark.
