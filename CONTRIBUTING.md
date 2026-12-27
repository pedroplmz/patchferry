# Contributing

Bug reports, small fixes and docs are welcome. For a new feature, open an issue first: PatchFerry is meant to stay small.

```console
git clone https://github.com/pedroplmz/patchferry
cd patchferry
python -m pip install -e .
python -m unittest discover -s tests
```

You need Python 3.12+ and Git 2.43+.

A few things that help a change get merged:

- Add a test that fails without it.
- Keep `src/patchferry/cli.py` free of dependencies.
- Keep error messages short and stable, because scripts match on them.
- If you touch how Git is called, update the [security model](docs/security-model.md).

You can use AI tools. You are still the author: read the diff, run the tests and be ready to answer questions about it.

On your first pull request, GitHub waits for a maintainer to approve the test run.
