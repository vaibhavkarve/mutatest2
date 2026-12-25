# Agent instructions

How to work on `mutatest2`. These rules apply to every change, whoever or whatever makes it.

## Workflow

- One pull request per change.
- After every change, run these three in this order, and fix each before moving on:

  ```shell
  just lint       # ruff check, ruff format --check, and annotations of variables
  just typecheck  # ty
  just test       # pytest on Python 3.11 and 3.14, fails below 100% coverage
  ```

  If `just` is missing, install it with `uv tool install rust-just`. `just fmt` applies ruff's
  fixes and formatting.
- Test only the oldest and newest supported Python versions (3.11 and 3.14), locally and in CI.
- To run a subset of tests, pass `--no-cov`, for example
  `uv run pytest mutatest2/tests/test_run.py --no-cov`. Skip the slow ones with `-m "not slow"`.
- For a change that may affect speed, run `just bench-compare` and put its table in the pull
  request. If something got faster, also add a row to the *Speedups* table in `docs/benchmarks.md`.
- Every merge to `main` publishes a new patch version to PyPI by itself, and that can't be undone.
- A breaking change must not go out as a patch. Run `just bump major` and make the change on the
  branch it creates, so that the merge releases that version as is. Changes that break users include
  removing or renaming an option, a function or a setting, and dropping a Python version.
- The release workflow writes the `CHANGELOG.md` section of each patch version from the commit titles
  on `main` (git-cliff, `cliff.toml`). Write pull request titles as changelog lines, squash-merge, and
  don't edit the changelog by hand, except to describe a version made with `just bump`.

## Attribution

- Evan Kepner is the original author. Keep the credit in `README.md`, `AUTHORS.md`, `LICENSE`,
  `pyproject.toml`, `mutatest2/__init__.py` and the docs.
- This project is always called `mutatest2`: the package on PyPI, the import, the command, the
  settings, the docs and the logo. Write `mutatest` only for Evan Kepner's original library.

## Code

- Every public module, class and function outside `mutatest2/tests/` has a Google-style docstring and
  full type annotations. ruff and ty enforce this.
- Every variable has a type annotation too, everywhere in the repository, including tests and
  benchmarks. Declare the variables of loops, `with ... as` and unpacking on a line of their own
  before the statement: `path: Path`. `scripts/check_annotations.py` enforces this. Only the variables
  of comprehensions, lambdas and `except ... as` are exempt, because Python can't annotate them.
- Keep runtime dependencies to `coverage` and `tqdm`. A runtime import of anything else must be
  declared in `pyproject.toml`. CI starts the built wheel in a clean environment to check this.
- Don't read files from outside the `mutatest2` folder at run time. They aren't in the wheel.
- Never write to a user's source files. Mutants go to the `__pycache__` or to `.mutatest2_cache`.

## Tests

- 100% line and branch coverage is enforced on every run. No new `# pragma: no cover`.
- Consider a [Hypothesis](https://hypothesis.readthedocs.io/) property first for every new test.
  `mutatest2/tests/strategies.py` generates small Python modules.
- Tests that run trials in this process must change to a temporary folder first. Otherwise they read
  the `.coverage` file of this repository.

## Testing mutatest2 with itself

`just mutate` runs mutatest2 on its own code, on a random sample of locations. Use it after you add
or change logic, with `--src` set to the file you changed. For each mutant that survives, either add
a test or be able to say why the change makes no difference.

- Never measure coverage in the trials with a threshold set. A mutant that only lowers the coverage
  then fails the run and looks detected. `just mutate` passes `--no-cov` for this reason.
- `--parallel` sets `PYTHONPYCACHEPREFIX`. A test that assumes that cache files are next to the source
  fails for every mutant. Use the `default_pycache` fixture in such a test.
- Don't unset `PYTHONPYCACHEPREFIX` in a test that starts `mutatest2` as a command. The command would
  then run the original code, not the mutant.

## Docs

- `README.md` is the single source for the docs home page. `docs/index.md` includes all of it except
  the banner.
- CI builds the docs with `mkdocs build --strict`, which fails on broken links.
- A new module needs a page in `docs/api/` and a line in the `nav` of `mkdocs.yml`.

## Contributions

Outside contributions come as issues only. See [CONTRIBUTING.md](CONTRIBUTING.md).
