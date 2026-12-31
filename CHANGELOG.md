# Changelog

Releases from 4.0.0 on are of `mutatest2`, the fork that Vaibhav Karve maintains. Earlier
releases are of the original [`mutatest`](https://github.com/EvanKepner/mutatest) by Evan Kepner.

## Fork releases

### 7.1.4 (2026-12-31)

- test: let the slow coverage test pass when COVERAGE_FILE is set ([#182](https://github.com/vaibhavkarve/mutatest2/pull/182)).

### 7.1.3 (2026-12-28)

- fix: run the mutants of modules that pytest compiles itself ([#181](https://github.com/vaibhavkarve/mutatest2/pull/181)).

### 7.1.2 (2026-12-28)

- test: catch more of what survives when mutatest2 runs on itself ([#180](https://github.com/vaibhavkarve/mutatest2/pull/180)).

### 7.1.1 (2026-12-27)

- ci: run the mutation badges by hand only, and name the measured version ([#177](https://github.com/vaibhavkarve/mutatest2/pull/177)).

### 7.1.0 (2026-12-27)

The reports end with two figures that sum up a run, and the JSON report has them in `metrics`.

- **Mutation coverage**: the share of locations where every mutant was detected. Code that the tests
  don't run counts as not detected. From a sample, it is an estimate.
- **Locations checked**: the share of locations whose result is known.

They replace the line "Location sample coverage", which left untested code out of its total.

### 7.0.1 (2026-12-27)

- docs: make the docs and help texts match what mutatest2 does.

### 7.0.0 (2026-12-27)

Five options that were redundant or rarely used are gone. Settings in `pyproject.toml` with these
names are now errors.

- `--parallel`: use `--jobs auto`, or `jobs = "auto"`, which is new.
- `--no-color`: set the `NO_COLOR` variable.
- `--mode d` and `--mode sd`: use `s`, the default, or `f`.
- `--recheck`, and the `FLAKY` status: run a suspect test on its own.
- `--all-failures`, and `tests` in the JSON report: there is no replacement.

The API loses `Config.recheck`, `MutantTrialResult.flaky` and `MutantTrialResult.ran_tests`.

### 6.2.0 (2026-12-27)

Test selection is now on by default: for each mutant, only the tests that reach the mutated line run.
Use `--no-select`, or set `select = false`, to run all tests as before.

- With pytest and pytest-cov, the first test run records coverage in `.coverage`, replacing what was
  there, and code that no test runs is no longer mutated. `--nocov` mutates it as before.
- `--all-failures` still runs all tests, and no longer rejects `--select`.

### 6.1.1 (2026-12-27)

- fix: leave complex numbers in patterns alone.

### 6.1.0 (2026-12-27)

The text report changes in this version: survivors are listed by line.

- List each line with survivors once, and show what it looks like with each mutation.
- Let a comment such as `# pragma: no mutate[== -> >=]` leave out one mutant instead of its whole
  line. A comment with such a list skipped the whole line before.
- Add `--skip-likely-equivalent` to leave out mutants that tests can rarely detect.
- Add `--rerun` to run only the survivors of an earlier JSON report.
- Add `--max-memory` to stop trials that use too much memory, on Linux.
- Add `--confirm-cmd` to check survivors with a second test command.
- Let settings in `pyproject.toml` use option names with dashes, such as `all-failures`.

### 6.0.1 (2026-12-27)

- Use American spelling in comments and docstrings.

### 6.0.0 (2026-12-27)

This version has breaking changes.

For the command line:

- Read settings from `pyproject.toml` only. `mutatest2.ini` and `setup.cfg` are no longer read, so
  move your settings to `[tool.mutatest2]`.
- Reject bad arguments with the standard messages of `argparse`, and reject `--timeout_factor nan`.
- Run every trial with a cache folder of its own, so a mutant is never written to the `__pycache__`
  of your project, and tests run with `PYTHONPYCACHEPREFIX` set.
- Fix a crash of parallel runs when `PYTHONDONTWRITEBYTECODE` is set.

For the Python API:

- Remove `Config.multi_processing`, `Mutant.write_cache`, the `write_cache` argument of
  `Genome.mutate` and `run.run_parallel_trials`.
- Remove `run.parallel_clean_trial`. `run.clean_trial` takes the cache folder.
- Replace the `Filter` classes with the functions `filter_by_coverage`, `filter_by_codes`,
  `mutations_for_codes` and `read_coverage`.
- Remove `MutateBase`, `ConstantMixin`, `MutateAST.Constant`, `NodeSpan` and `LocIndexNode`.
- Remove the custom `argparse` actions of the command line.

### 5.6.2 (2026-12-26)

- Use one table for the statuses of trials, and log flaky results during the run.
- Test that only survivors show their source line.

### 5.6.1 (2026-12-26)

- Delete the unused module _devtools.py.

### 5.6.0 (2026-12-26)

Results and reports change in this version, even with the same `--rseed`:

- Give each comparison two replacements unless `--mode f` is used, and leave arithmetic on literal
  text, bytes and lists alone.
- Add `--recheck`, which reports a detection by tests that also fail without a mutant as `FLAKY`.
- Save results during a run, and go on from a stopped run with `--resume`.
- With `--select`, record which test runs which line in the first test run. This overwrites
  `.coverage`, and needs pytest-cov.

### 5.5.0 (2026-12-26)

Results and reports change in this version, even with the same `--rseed`:

- Skip the arguments of the exception in `raise`, and the message of an `assert`.
- Leave a `None` alone, as a default or in an annotated assignment, if its type hint has no `bool`,
  `Any` or `object`.
- With pytest, name below each detected mutant the test that failed, and list it in the JSON output.
- Add `--all-failures`, which runs all tests for every mutant and counts the mutants that each test
  detects.

### 5.4.1 (2026-12-26)

- Name the flaky test when the unchanged tests fail.
- Check what the plugin notes more closely.

### 5.4.0 (2026-12-26)

Results change in this version:

- A mutant whose failed test leaves a thread behind counts as `DETECTED`. It used to end at the time
  limit and count as `TIMEOUT`. For this, mutatest2 adds a small pytest plugin to the trials, which
  ends Python in this case. Exit hooks then don't run for that trial.

### 5.3.3 (2026-12-26)

- Add --spread to sample locations from every file in turn.
- Test that the sample is random unless --spread is given.

### 5.3.2 (2026-12-26)

- Write the report as JSON if the output file ends in .json.
- Test a report file without a suffix.

### 5.3.1 (2026-12-26)

- Leave out colors when the output is not a terminal.

### 5.3.0 (2026-12-26)

Results and reports change in this version, even with the same `--rseed`:

- Print mutations as code, such as `from >= to >`, and show the source line below each survivor.
  **Scripts that read the report have to change.** `mutatest2 --help` lists operations in the same way.
- Skip the conditions `TYPE_CHECKING` and `__name__ == "__main__"`, and the code below
  `if TYPE_CHECKING:`.
- Skip logging calls, such as `logger.info(...)`, and an `if` that only logs. mutatest2 knows a logger by
  its name, such as `log`, `logger` or `logging`.

### 5.2.1 (2026-12-26)

- Let users set the number of parallel workers.

### 5.2.0 (2026-12-26)

This version has the same code as 5.1.17. It gets a new minor version because two changes since 5.1.13
can give you other results than before, even with the same `--rseed`:

- Constants get fewer mutations, since 5.1.14. `True` only becomes `False`, and `False` and `None` only
  become `True`. The locations stay the same.
- Code with one of these comments is no longer mutated, since 5.1.15. The report shows how many
  locations were skipped.
    - `# pragma: no mutate` or `# mutatest2: ignore` skips its line.
    - `# pragma: no cover` skips its statement, and the block below if there is one. Your code may
      already have this comment, because coverage uses it too.

### 5.1.17 (2026-12-26)

- Base the timeout on the tests that run.

### 5.1.16 (2026-12-26)

- Accept a percentage or all for --nlocations.

### 5.1.15 (2026-12-26)

- Skip lines marked with a pragma comment.

### 5.1.14 (2026-12-26)

- Only replace a constant with one of the opposite truth value.

### 5.1.13 (2026-12-25)

- Run the unchanged tests once instead of two or three times.

### 5.1.12 (2026-12-25)

- Stop each trial at the first failing test.

### 5.1.11 (2026-12-25)

- Mutate constants that ran but have no line of their own in the coverage.

### 5.1.10 (2026-12-25)

- Update the covered locations of a Genome when its filter or source file changes.

### 5.1.9 (2026-12-25)

- Count broken imports and crashes as detected.

### 5.1.8 (2026-12-25)

- Skip conftest.py and test folders, and let --exclude take folders.

### 5.1.7 (2026-12-25)

- Make git ignore .mutatest2_cache.

### 5.1.6 (2026-12-25)

- Keep the recorded coverage when checking that the tests load the mutants.

### 5.1.5 (2026-12-25)

- Label the project AI:X and warn users to use it at their own risk.

### 5.1.4 (2026-12-25)

- Check that the tests can run side by side before parallel trials.

### 5.1.3 (2026-12-25)

- Ignore coverage thresholds in trials with selected tests.

### 5.1.2 (2026-12-25)

- Check that the tests really load the mutants.
- Check selected tests on the unchanged code.
- Fix a test that ran the whole test suite again.

### 5.1.1 (2026-12-25)

- Keep the report when the last test run fails.

### 5.1.0

- Read settings from a `[tool.mutatest2]` table in `pyproject.toml`. A name or a value that is wrong
  there is an error.
- **Deprecated:** settings in `mutatest2.ini` and `setup.cfg`. They still work if `pyproject.toml` has
  no `[tool.mutatest2]` table, but version 6 will no longer read them.
- Fix options such as `--nlocations=1` and `-n1`, which lost to the setting in a file.

### 5.0.0

- **Breaking:** use the name `mutatest2` everywhere, so that `mutatest` only means the original
  library by Evan Kepner. To upgrade:
    - Run the `mutatest2` command instead of `mutatest`.
    - Import from `mutatest2` instead of `mutatest`.
    - Rename `mutatest.ini` to `mutatest2.ini`, and its `[mutatest]` section to `[mutatest2]`. In
      `setup.cfg`, use `[mutatest2]` or `[tool:mutatest2]`. The old names are ignored.
    - The cache folder of `--parallel` is now `.mutatest2_cache`. Update your `.gitignore`.
- The logo of the docs site spells out the name.

### 4.1.13 (2026-12-25)

- Annotate every variable and check it in CI.
- Annotate the variables of the new benchmark.

### 4.1.12 (2026-12-25)

- Add --quiet to keep the test command and output out of the logs.
- Hide the output of the extra run for --parallel as well.
- Wrap a line in the docs.

### 4.1.11 (2026-12-25)

- Show measured speedups on the Benchmarks page.
- Compare the parallel speedup with the version before both changes.
- Leave out a speedup that doesn't show in every run.

### 4.1.10 (2026-12-25)

- Offer a cleaned environment and warn that mutants run with your permissions.

### 4.1.9 (2026-12-25)

- Show commands and output paths that come from a settings file.

### 4.1.8 (2026-12-25)

- Run only the tests that reach the mutated line.

### 4.1.7 (2026-12-25)

- Run parallel trials from threads that share the parsed source.
- Show a progress bar for the mutation trials.

### 4.1.6 (2026-12-25)

- Share a warm bytecode cache between parallel trials.

### 4.1.5 (2026-12-24)

- Check that the tests pass under parallel conditions before parallel trials.

### 4.1.4 (2026-12-24)

- Remove mutants from the cache when a run is stopped.

### 4.1.3 (2026-12-24)

- Stop everything that a timed-out trial started.

### 4.1.2 (2026-12-24)

- Write cache files without private importlib functions.

### 4.1.1 (2026-12-24)

- Make runs with the same seed try the same mutations.

### 4.1.0 (2026-12-24)

- Skip type hints when looking for mutations. Defaults, decorators and assigned values next to a hint
  are still mutated. There are fewer locations than before, so the same `--rseed` picks other ones and
  scores can change.

### 4.0.9 (2026-12-24)

- Explain a failing first test run instead of showing a traceback.

### 4.0.8 (2026-12-24)

- Don't report an internal pytest error as a timeout.

### 4.0.7 (2026-12-24)

- Make the index category find targets again.

### 4.0.6 (2026-12-24)

- Build log messages only when they are printed.

### 4.0.5 (2026-12-24)

- Read the coverage file once for a group of source files.

### 4.0.4 (2026-12-24)

- Don't deep-copy the syntax tree for every mutant.

### 4.0.3 (2026-12-24)

- Build the set of valid mutations once per filter call.

### 4.0.2

- Fix the installed `mutatest` command, which stopped with an import error. It needed setuptools
  without declaring it, and read its version from a `pyproject.toml` that isn't in the package.
- Fix a crash (`KeyError: 'If_Statement'`) on source code with a constant condition, such as
  `if True:`.
- `mutatest.__author__` names Evan Kepner, the original author, again. Vaibhav Karve is in
  `mutatest.__maintainer__`, and `mutatest.__copyright__` names both.
- Auto-detection of the source folder picks packages in alphabetical order, and picks `tests` or
  `test` only if there is nothing else.
- Remove advice about Python 3.7 and 3.8 from the `--help` text.
- Add type information for users of the API (`py.typed`).
- New documentation site, with a usage guide and an explanation of the theory.
- Move development to uv, ruff, ty and GitHub Actions, and add benchmarks.

### 4.0.0 and 4.0.1

- Fork of `mutatest` 3.1.0 as `mutatest2`, for Python 3.11 and newer.

## Stable releases of the original project

### 3.1.0

- Maintenance patches and API changes to skip/only category selection.

### 3.0.2

- [Maintenance patch #27](https://github.com/EvanKepner/mutatest/pull/27) updating source
  code conditional logic in the CLI argument parsing.
- Minor fixes for the most updated CI checks.

### 3.0.1

- [Bug fix #24](https://github.com/EvanKepner/mutatest/issues/24) where the bit-shift
  operators where not being applied during mutation trials and raised `KeyError`.
- A new `test_all_op_types.py` ensures all mutation substitutions work as intended.

### 3.0.0

- `Mutatest` has reached a level of maturity to warrant a stable release. With the addition
  of the multiprocessing capabilities, support for `coverage` versions 4.x and 5.x, support
  for Python 3.7 and 3.8, being installable through `pip` or `conda`, and with Azure
  Pipelines CI for platform tests, the tool and API are unlikely to change in a major way
  without moving to `4.0.0`.

New in this release:

- Multiprocessing support on Python 3.8!
  - The new `--parallel` command argument will instruct `mutatest` to use multiprocessing for
    mutation trials. See the documentation for complete details.

- Bug fix in `mutatest.cache.create_cache_dirs()` where the cache directory did not include
  "parents" in case of packages with nested directories without existing pycache.

- Removal of the `sr` subcategory of slice mutations (`Slice_RC` for range changes). These
  were rare, and supporting both Python 3.7 and 3.8 required excessive complexity. The `su`
  category remains valid as the primary slice mutation set.

## Beta releases of the original project

### 2.2.0

- Added support for specifying settings in `setup.cfg` using either `[mutatest]` or
  `[tool:mutatest]` sections in addition to the `mutatest.ini` file.

### 2.1.3

- Addressing test issues on Windows platform in the coverage tests by adding a
  `resolve_source` flag to the `CoverageFilter.filter` method.

### 2.1.2

- Moved the `tests` directory to be within the package of `mutatest`. This enabled the
  installation to be tested with `pytest --pyargs mutatest` as well as `pytest` from local
  source files. Test dependencies are still installed with `pip install .[tests]`.

### 2.1.1

- Includes specific test environments for `coverage` versions 4 and 5 with appropriate mocked
  `.coverage` data outputs (JSON or SQL based on version).
- A new `tox` test environment called `cov4` is added, with a new `pytest` marker
  `pytest.mark.coverage` for test selection.

### 2.1.0

- `Coverage` version 5.0 has moved to a SQLite database instead of a flat file. To support
  both 4x and 5x versions of `Coverage` the `filters` source code has been updated. The test
  suite includes mocked coverage data parsing tests of 4x only for now.

### 2.0.1

- Explicit including of `typing-extensions` in `setup.py` requirements to fix breaking
  documentation builds on Python version 3.7 vs. 3.8.

### 2.0.0

- Python 3.8 support! There are breaking changes with the `LocIndex` and other components of
  the `transformers` from prior versions of `mutatest`. Python 3.8 introduces a new AST
  structure - including additional node attributes `end_lineno` and `end_col_offset` that
  have to be accounted for. `transformers.MutateAST` is now build from a base class and a
  mixin class depending on the Python version (3.7 vs. 3.8) for the appropriate AST
  treatment. There are no changes in the CLI usage.

### 1.2.1

- Bugfix to ensure `exclude` path processing in `GenomeGroup.add_folder` always uses full
  resolved paths for files.

### 1.2.0

- [Feature #18](https://github.com/EvanKepner/mutatest/pull/18): Allow mutation trials to
  time out. There are cases where a mutation could cause an infinite loop, such as changing
  the comparator in a `while` statement e.g., `while x < 5` becomes `while x >= 5`. A new
  `--timeout_factor` argument is added to set a cap on the maximum trial time as a multiplier
  of the clean-trial run.
- Bugfix on using `exclude` where files were logged but still becoming part of the sample.

### 1.1.1

- [Bug Fix #15](https://github.com/EvanKepner/mutatest/pull/15): Fix `LocIndex.ast_class`
  setting for `Index` node mutations.

### 1.1.0

- Add support for a `mutatest.ini` configuration file for command line arguments.

### 1.0.1

- Documentation updates, including the API tutorial.
- Fix on latest `mypy` errors related to `strict` processing of `run` and `cache`.

### 1.0.0

- Moving from the alpha to the beta version with an API design. The alpha releases were
  focused on defining the functionality of the CLI. In the beta version, the CLI remains
  unchanged; however, a full internal design has been applied to create a coherent API. The
  `controller`, `optimizers`, and `maker` modules have been fully replaced by `run`, `api`,
  and `filters`. See the new full API documentation for details on using these modules
  outside of the CLI.
- Additionally, `pytest` was removed from the installation requirements since it is assumed
  for the default running modes but not required for the API or installation.

## Alpha Releases

### 0.9.2

- Added `--exception` and `-x` as a survivor tolerance to raise an exception after the trial
  completes if the count of surviving mutants is greater than or equal to the specified
  value.

### 0.9.1

- Added `--only` and `--skip` with category codes for mutation families.
- Provides CLI selection of mutation types to be used during the trials.

### 0.9.0

- Added new `If` mutation:
  1.  Original statements are represented by `If_Statement` and mutated to be either
      `If_True` where the statement always passes, or `If_False` where the statement is never
      passed.

### 0.8.0

- Breaking changes to the CLI arguments and new defaults:
  1.  Output files are now optional, the default behavior has changed from always writing an
      RST file using the `-o` option on the command line.
  2.  Exclusions are still marked as `-e`; however, now multiple `-e` arguments are supported
      and arguments must point to a Python file. The argument used to be:
      `mutatest -e "__init__.py _devtools.py"` and now it is
      `mutatest -e src/__init__.py -e src/_devtools.py`. There are no longer default
      exclusions applied.

- Improved CLI reporting, including selected test counts and line/col locations for trial
  results while processing.

### 0.7.1

- Internal changes to `Slice` mutations for clearer categorization and report output.
- Includes clearing names to `Slice_Swap` and `Slice_RangeChange` for categories.
- Updates operation names to `Slice_Unbounded...` with "lower" or "upper".

### 0.7.0

- Added new slice mutations:
  1.  `Slice_SwapNoneUL` and `Slice_SwapNoneLU` for swapping the upper and lower bound values
      when only one is specified e.g. `x[1:]` to `x[:1]`.
  2.  `Slice_UPosToZero` and `Slice_UNegToZero` for moving the upper bound of a slice by 1
      unit e.g. `x[1:5]` becomes `x[1:4]`.

### 0.6.1

- Added explicit tests for `argparse` cli options.
- Added mechanism to sort reporting mutations by source file, then line number, then column
  number.

### 0.6.0

- Including `pytest` in the installation requirements. Technically, any test runner can be
  used but with all base package assumptions being built around `pytest` this feels like the
  right assumption to call out as an install dependency. It is the default behavior.
- Updated `controller` for test file exclusion to explicitly match prefix or suffix cases for
  `"test_"` and `"_test"` per `pytest` conventions.
- Changed error and unknown status results to console color as yellow instead of red.
- Added multiple invariant property tests, primarily to `controller` and `cache`.
- Added `hypothesis` to the test components of `extras_require`.
- Moved to `@property` decorators for internal class properties that should only be set at
  initialization, may add custom `setters` at a later time.
- Fixed a zero-division bug in the `cli` when reporting coverage percentage.

### 0.5.0

- Addition of `optimizers`, including the new class `CoverageOptimizer`.
- This optimizer restricts the full sample space only to source locations that are marked as
  covered in the `.coverage` file. If you have a `pytest.ini` that includes the `--cov=`
  command it will automatically generate during the clean-trial run.

### 0.4.2

- More behind the scenes maintenance: updated debug level logging to include source file
  names and line numbers for all visit operations and separated colorized output to a new
  function.

### 0.4.1

- Updated the reporting functions to return colorized display results to CLI.

### 0.4.0

- Added new mutation support for:
  1.  `AugAssign` in AST e.g. `+= -= *= /=`.
  2.  `Index` substitution in lists e.g. take a positive number like `i[1]` and mutate to
      zero and a negative number e.g. `i[-1] i[0]`.

- Added a `desc` attribute to `transformers.MutationOpSet` that is used in the cli help
  display.

- Updated the cli help display to show the description and valid members.

### 0.3.0

- Added new mutation support for `NameConstant` in AST.
- This includes substitutions for singleton assignments such as: `True`, `False`, and `None`.
- This is the first non-type mutation and required adding a `readonly` parameter to the
  `transformers.MutateAST` class. Additionally, the type-hints for the `LocIndex` and
  `MutationOpSet` were updated to `Any` to support the mixed types. This was more flexible
  than a series of `overload` signatures.

### 0.2.0

- Added new compare mutation support for:
  1.  `Compare Is` mutations e.g. `is, is not`.
  2.  `Compare In` mutations e.g. `in, not in`.

### 0.1.0

- Initial release!

- Requires Python 3.7 due to the `importlib` internal references for manipulating cache.

- Run mutation tests using the `mutatest` command line interface.

- Supported operations:

  > 1.  `BinOp` mutations e.g. `+ - / *` including bit-operations.
  > 2.  `Compare` mutations e.g. `== >= < <= !=`.
  > 3.  `BoolOp` mutations e.g. `and or`.
