# Contributing

Thanks for helping. PatchFerry is small on purpose: one dependency-free Python file, a strict checkpoint format, and tests for every rule. Changes that keep it that way are the easiest to merge.

## Find something to work on

- Issues labelled [`good first issue`](https://github.com/pedroplmz/patchferry/labels/good%20first%20issue) are scoped to an afternoon and avoid the Git-safety and queue code.
- Comment on the issue before you start so two people don't do the same work. If you have not opened a PR within a week, someone else may take it.
- For a new feature, open an issue first and describe the hand-off problem it solves. A short example of the checkpoint or command you have in mind helps.

## Set up

You need Python 3.12+ and Git 2.43+. There is nothing to install.

```console
git clone https://github.com/pedroplmz/patchferry
cd patchferry
python -B -m unittest -v
python -B demo.py
python -B benchmark.py
```

To try the packaged command, `python -m pip install -e .` gives you `patchferry` on your PATH.

## Make a change

- Keep `relay.py` dependency-free and compatible with Python 3.12.
- Add a test for each behavior change, run through the normal CLI entry point. For validation or queue changes, show the new test fails without your fix.
- Keep error messages short, lowercase and stable; tools and agents match on them.
- Changes to Git invocation, path checks or the queue need a note in the PR on how they affect the [threat model](SECURITY.md). Security problems go through private reporting, never a public issue.
- Docs and examples are welcome. Run every command you document.

CI runs the tests, demo and benchmark on Linux, Windows and macOS, Python 3.12 to 3.14, plus Git 2.43.0. A PR merges only with CI green.

- On your first PR, GitHub holds CI until a maintainer approves the run. That is a GitHub default for new contributors, not a judgment of your change.
- A job that ends "cancelled" without running any steps never got a hosted runner. That's on our side: say so in the PR and a maintainer will re-run it. You don't need to push again.
- If two tests in `test_hardening.py` fail locally, update your branch from `main`. They used to assume your Git runs repository-configured filter and signing programs; they now skip when it doesn't.

## Review

A human maintainer reviews every pull request before it merges, and aims to respond to new issues and PRs within a few days.

Coding-agent help is fine, but you are the author: you have read the diff, run the tests, and can answer review questions. Bulk or unsolicited agent-generated PRs (formatting sweeps, speculative refactors, many near-identical PRs) are closed without review.

Maintainers update `CHANGELOG.md` when a change ships; you don't need to.

## License

Contributions are accepted under the [MIT license](LICENSE).
