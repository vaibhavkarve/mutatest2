# Usage

This page shows how to run mutatest2, read its results and fit it to your project. To learn why
mutation testing works, read [Theory](theory.md).

## Install

```shell
python3 -m pip install mutatest2
```

mutatest2 needs Python 3.11 or newer. Install it in the same environment as your tests, because it
runs them. The package, the command and the import are all called `mutatest2`.

!!! note "Coming from mutatest2 4 or the original mutatest?"
    Up to version 4, the command, the import and the settings still had the name of the original
    `mutatest`. Since 5.0.0:

    - Run `mutatest2` instead of `mutatest`, and import from `mutatest2`.
    - Move the settings in `mutatest.ini` or `setup.cfg` to the `[tool.mutatest2]` table of
      `pyproject.toml`. See [Save the settings](#save-the-settings).
    - The cache folder of trials that run at the same time is `.mutatest2_cache`. Update your `.gitignore`.

## A first run

Your project needs tests that pass. Suppose it looks like this:

```text
shop/
    __init__.py
    prices.py
tests/
    test_prices.py
```

=== "shop/prices.py"

    ```python
    """Prices for an online shop."""


    def shipping(total):
        """Orders of 50 or more ship for free."""
        if total >= 50:
            return 0
        return 5


    def final_price(total):
        """The price with shipping."""
        return total + shipping(total)
    ```

=== "tests/test_prices.py"

    ```python
    from shop.prices import final_price, shipping


    def test_shipping():
        assert shipping(10) == 5
        assert shipping(100) == 0


    def test_final_price():
        assert final_price(10) == 15
    ```

Run every mutation of the `shop` package:

```shell
mutatest2 --src shop --mode f --testcmds "python -m pytest -q"
```

mutatest2 first runs the tests without any mutation. Then it changes one operation at a time, and runs
the tests again after each change. At the end it prints a report. This is the part to read first:

```text
Overall mutation trial summary
==============================
 - DETECTED: 12
 - SURVIVED: 1
 - TOTAL RUNS: 13

SURVIVED
--------
 - shop/prices.py: line 6
       if total >= 50:
   - (c: 7-18) mutation from >= to >: if total > 50:
```

After that come two figures for the whole run:

```text
Mutation metrics
================
 - Mutation coverage: 87% (7 of 8 locations)
 - Locations checked: 100% (8 of 8)
```

The survivor is on line 6 of `prices.py`. When `total >= 50` becomes `total > 50`, all
tests still pass, although an order of exactly 50 now pays for shipping. The fix is a test for that
order:

```python
assert shipping(50) == 0
```

## Read the results

Each trial gets a status from the exit code of the test command. The codes are those of pytest.

| Status | Exit code | What it means |
| --- | --- | --- |
| `SURVIVED` | 0 | The tests passed, so they didn't notice the change. **Look at these.** |
| `DETECTED` | 1, 2 or a crash | A test failed, as it should. With 2, the mutant broke an import of the tests. |
| `ERROR` | 4 or 5 | pytest couldn't start or found no tests, for example because the mutant breaks an import in `conftest.py`. |
| `TIMEOUT` | none | The tests took too long, for example because the mutant loops forever. |
| `MEMORY` | none | The tests used more memory than `--max-memory` allows. |
| `UNKNOWN` | any other | For example, 3 when pytest itself has an internal error. |

The report also says how many mutants were detected by a broken import or a crash of Python.

The report lists each line with survivors once, and below it what the line looks like with each
mutation:

```text
 - mypackage/math.py: line 7
       return a + b * c
   - (c: 11-20) mutation from + to -: return a - b * c
   - (c: 15-20) mutation from * to /: return a + b / c
```

Only survivors need your attention. For each one, ask what input would give a different result with
the change:

- If there is such an input, add a test for it.
- If there isn't, the mutant is [equivalent](theory.md#equivalent-mutants) to your code, and no test
  can detect it. Leave it, or see whether the code can be simpler.

## Mutation coverage

Two figures sum up a run. Both count [locations](#choose-how-much-to-run), the places in the code that
can change.

- **Mutation coverage** is the share of locations where every mutant was detected. It is to mutation
  testing what the total of coverage is to tests: 100% means that each change that mutatest2 tried
  made a test fail. A location on a line that your tests don't run counts as not detected.
- **Locations checked** is the share of locations whose result is known, because a mutant ran there or
  no test runs the line. Below 100%, the mutation coverage is an estimate from a sample, and the report
  says so. See [What a sample tells you](theory.md#what-a-sample-tells-you).

For the figures of the whole project, run every location with `-n all`.

A mutant that times out or uses too much memory counts as detected. A location where a trial only ends
in an `ERROR` or `UNKNOWN` is left out, because it says nothing about your tests. Locations are counted
and not mutants, because `--mode s` and `--mode f` run different numbers of mutants. `--only`,
`--skip`, `--exclude` and comments that skip lines all change which locations count.

With `--spread`, a sample gives no estimate, because it takes too much from small files. `--rerun` shows
neither figure. The JSON output has both in `metrics`.

## Run it safely

!!! danger "Mutants run with your permissions"

    A mutant is your own code, broken on purpose. It can do whatever your tests can do: change your files,
    use your network, and read the passwords and tokens in your environment variables. If a mutant
    turns `if dry_run:` into `if False:`, a function that was only supposed to print may delete real
    data.

If your code deletes files, sends requests or uses a database, run mutatest2 where it can't do harm. A
container without a network is the safest. This one sees a copy of your project and nothing else:

```shell
git archive --prefix=project/ --output=/tmp/project.tar HEAD
docker build --tag my-mutants - <<'END'
FROM python:3.14-slim
RUN pip install mutatest2 pytest
END
docker run --rm --interactive --network none my-mutants \
    sh -c "tar -xf - && cd project && mutatest2 --src shop" < /tmp/project.tar
```

Add the packages that your tests need to the `pip install` line.

If you only want to hide your secrets, use `--cleanenv`. The tests then see basic variables such as `PATH`
and `HOME`, and no others. Name each other variable that they need with `--keepenv`:

```shell
mutatest2 --cleanenv --keepenv DATABASE_URL --keepenv DJANGO_SETTINGS_MODULE
```

`--cleanenv` doesn't protect files, so tokens that are stored in your home folder can still be read.

A mutant can also loop while it allocates memory, which the timeout may not stop before the machine
runs out. With `--max-memory 2000`, a trial is stopped when its processes hold more than 2000 MiB
together, and gets the status `MEMORY`. This needs Linux. The memory is added up every 0.05 seconds,
so a trial can briefly go over the limit, and memory that processes share counts for each of them.

## Choose what to mutate

By default, mutatest2 looks for packages in the current folder and takes the first in alphabetical
order. It skips test code: files whose names start with `test_` or end with `_test`, `conftest.py`, and
folders named `test` or `tests`. If such a folder holds code that you want to mutate, give it as `--src`.

```shell
mutatest2 --src shop/prices.py                  # one file
mutatest2 --src shop --exclude shop/legacy.py   # leave out a file or a folder; repeat for more
mutatest2 --only cp bl                          # only comparisons and and/or
mutatest2 --skip ct                             # everything except constants
```

The two-letter codes are:

| Code | Category | Example | Can become |
| --- | --- | --- | --- |
| `aa` | Augmented assignment | `x += y` | `-=`, `*=`, `/=` |
| `bn` | Arithmetic | `x + y` | `-`, `*`, `/`, `//`, `%`, `**` |
| `bc` | Bitwise | `x & y` | <code>&#124;</code>, `^` |
| `bs` | Bit shift | `x << y` | `>>` |
| `bl` | Boolean | `x and y` | `or` |
| `cp` | Comparison | `x >= y` | `==`, `!=`, `<`, `<=`, `>` |
| `cn` | Membership | `x in y` | `not in` |
| `cs` | Identity | `x is y` | `is not` |
| `if` | If statement | `if x:` | `if True:`, `if False:` |
| `ct` | Constant | `True` | `False` |
| `su` | Slice | `x[2:]` | `x[:2]`, `x[:]` |
| `ix` | Index | `x[0]` | `x[1]`, `x[-1]` |

!!! note "Some limits"

    - The index category `ix` only changes whole numbers that are written out, such as `x[0]`,
      `x[2]` and `x[-1]`. This includes the keys of a dictionary, such as `prices[2]`.
    - `False` and `None` usually act the same, so mutatest2 doesn't replace one with the other. Both
      become `True`.
    - Calls that write a log message, such as `logger.info(...)`, are not mutated, because few tests should
      check them. An `if` that only decides whether to log is skipped too. mutatest2 knows loggers by
      their names, such as `log`, `logger` and `logging`.
    - The arguments of the exception in `raise`, and the message of an `assert`, are not mutated,
      because tests rarely check the words of an error.
    - A `None` that is the default of a parameter, or the value of an annotated variable, is left alone
      if the type hint has no `bool`, `Any` or `object`. In `path: Path | None = None`, a type checker
      rejects `True` and `False`.
    - The conditions `TYPE_CHECKING` and `__name__ == "__main__"` are not mutated, because they are the
      same in every test run. The code below `if TYPE_CHECKING:` never runs, so it is skipped too.
    - In a chain such as `a < b < c`, only the first operator is mutated.
    - Type hints are not mutated. A changed hint either breaks the import or changes nothing, and
      neither tells you anything about your tests. Types outside of hints, such as
      `Number = int | float`, look like any other code and are mutated.

### Skip lines with a comment

Some mutants can't matter, in a way that mutatest2 can't see. Mark their line, and it is not mutated again:

```python
timeout = max(timeout, 0)
if timeout <= 0:  # pragma: no mutate
    timeout = 0
```

| Comment | Skips |
| --- | --- |
| `# pragma: no mutate` or `# mutatest2: ignore` | its line |
| `# pragma: no cover` | its statement, and the block below if there is one, as in coverage |

For an expression on several lines, put the comment on the line that the report shows. The report counts
the locations that were skipped this way.

To accept one mutant and keep testing the rest of the line, name it in brackets, with the words of the
report after "mutation from":

```python
if count == 0:  # pragma: no mutate[== -> <=]
    return
```

Separate several with commas, such as `[== -> <=, and -> or]`. A warning says if the line has no such
mutation. Text in brackets that isn't a list of mutants is ignored, and the comment then skips the
whole line, as versions before this one do with any brackets.

### Skip mutants that are likely equivalent

With `--skip-likely-equivalent`, mutatest2 also leaves out these mutants, which tests can rarely
detect:

- a change of the `strict=` argument of `zip`, or of the `slots=` argument of `dataclass`
- `==` to `>=` between a length and something other than 0, as in `len(a) == len(b)`
- a comparison of a length with 0 that is replaced by one that means the same, such as
  `len(a) > 0` by `len(a) != 0`

A test can detect some of these, for example `strict=True` with inputs of unequal length, so this is
off unless you ask for it.

## Choose how much to run

Each trial runs your tests once. The time is about the number of trials times the time of your test
suite, so start small.

```shell
mutatest2 --nlocations 40    # 40 random locations; the default is 10
mutatest2 --nlocations 25%   # a quarter of all locations
mutatest2 --nlocations all   # every location
mutatest2 --spread           # take locations from every file in turn
mutatest2 --rseed 7          # choose the same locations again
mutatest2 --mode f           # every mutation at each location, the most thorough
mutatest2 --jobs auto        # one trial for each processor
mutatest2 --jobs 2           # run 2 trials at the same time
```

A random sample can miss small files. With `--spread`, mutatest2 takes one location from each file in turn,
so that every file gets its share. A large file then has fewer of its locations tested than a small one, so the
share of detected mutants no longer estimates that of the whole project.

A comparison gets two replacements, which [research](https://homes.cs.washington.edu/~rjust/publ/non_redundant_mutants_jstvr_2014.pdf)
finds to stand for the others: `>=` becomes `>` and `==`. `--mode f` uses all five, for an exact score.
Arithmetic on a literal string or list, such as `"a" + b`, is not mutated, because every test that runs it
would detect the mutant.

A *location* is one place in the code. It can have several mutations: `+` has six. The mode says when
to move on to the next location:

| Mode | Moves on after | Use it to |
| --- | --- | --- |
| `s` (default) | the first mutation that survives | find weak places |
| `f` | all mutations | get a full result |

All modes also move on after an error, a timeout or an unknown result.

`--rseed` fixes the locations and the order of the mutations at each location, so two runs with the same
seed do the same trials. This also holds with `--jobs`.

A trial stops as a `TIMEOUT` when it takes 5 times as long as your tests normally do. Change this
with `--timeout_factor`. When several trials run at the same time, each gets 10 more seconds. With
[selected tests](#run-only-the-tests-that-matter), the time of the tests that are left out doesn't count, but
each trial gets at least 10 seconds.

Each trial keeps its cache files in a folder of its own, also when the trials run one by one. The run
of your tests without a mutant fills a cache that all trials start with. With more than one job, it runs as many
copies at the same time as there will be trials, to check that they don't disturb each other. See
[Benchmarks](benchmarks.md#whole-trials).

`--jobs auto` counts only the processors that mutatest2 may use, which can be fewer than the machine has, such as in
a container. If the trials need a lot of memory or slow each other down, choose a smaller number with
`--jobs`. `--jobs 1`, the default, runs them one by one.

There are color codes only in a terminal, so a log in a file stays readable. The variable
[`NO_COLOR`](https://no-color.org) turns them off in a terminal too.

A progress bar shows how many locations are finished and about how long the rest will take. It goes to
stderr, and only if that is a terminal, so there is no bar in the logs of continuous integration.

## Use a faster test command

A shorter test run makes every trial shorter. `--testcmds` takes any command:

```shell
mutatest2 --testcmds "pytest -q -m 'not slow'"
mutatest2 --src shop/prices.py --testcmds "pytest -q tests/test_prices.py"
```

pytest stops at the first test that fails, which is all that mutatest2 needs to know. For this, mutatest2
adds `-x` to the environment variable `PYTEST_ADDOPTS`. It also adds `-p no:cacheprovider`, so that the
trials don't write to your `.pytest_cache`. A failed test can leave a thread behind, such as a server that
it didn't get to stop, and Python would wait for it until the trial times out. So mutatest2 also adds a
[small plugin](api/exit_plugin.md) that ends pytest in this case. If your tests don't pass with these options,
mutatest2 runs them without. To let pytest go on after a failure, use `--maxfail=1000` in `--testcmds`.

A faster command finds fewer mutants. With `--confirm-cmd`, each survivor is tried again with a
second command, and is reported as survived only if that passes too. So slow tests can be left out of
`--testcmds`:

```shell
mutatest2 --testcmds "pytest -m 'not slow'" --confirm-cmd "pytest"
```

The second command must pass without a mutant, which is checked before the trials start. The report
counts the mutants that only it detected. Its results are not saved for `--resume`, so it tries the
survivors again.

### Flaky tests

If the tests fail without a mutant, mutatest2 runs them once more. If they then pass, it names the tests
that failed the first time, goes on, and tells you how to leave them out with `--deselect`. A flaky test
can make a mutant look detected, so fix it or leave it out. If the tests keep failing, mutatest2 stops and
names the tests of the first run, also with `--quiet`. It can name tests only with pytest, and only the first
one that failed, because pytest stops there.

### Which tests detect the mutants

With pytest, the report names below each detected mutant the test that failed, and the JSON output has it in
`failed_tests`. pytest stops there, so other tests may detect the same mutant.

### Go on after a stop

mutatest2 writes each result to `.mutatest2_results.jsonl` as soon as it is known, and removes the file at the
end of a run. If a run is stopped, `--resume` takes the results from the file and runs only the other trials:

```shell
mutatest2 -n all            # stopped after an hour
mutatest2 -n all --resume
```

It starts again if the code, the tests or the options have changed. It sees Python files and the settings of
pytest and Python projects, but not other files, such as test data. Without `--rseed`, mutatest2 picks a seed
and prints it in the report, so that `--resume` draws the same sample.

### Check the survivors again

After you add tests, run only the mutants that survived, from a report that was written with
`--output`:

```shell
mutatest2 --output report.json
# Add tests, then:
mutatest2 --rerun report.json --output report.json
```

Every listed mutant runs, whatever `--mode` and `--nlocations` say. The source location comes from
the report unless `--src` is set. The test command does not, so give it again, or save it in
[`pyproject.toml`](#save-the-settings).

The code may have changed since the report. A mutant is found again if it is still in the same place,
or if exactly one line of the file is still the same and has it. The others are listed as not found.

### Run only the tests that matter

Most tests never reach the mutated line, so they can't detect the mutant. By default, mutatest2 leaves
them out. To run all tests for every mutant, use `--no-select`, or set `select = false` in the
[settings](#save-the-settings):

```shell
mutatest2 --src shop --no-select
```

To leave tests out, it needs to know which test runs which line. In the first test run it lets
[pytest-cov](https://pytest-cov.readthedocs.io/) record that in `.coverage`, replacing what was there.
This needs pytest-cov where mutatest2 is installed and where the tests run. Don't put `--no-cov` in
`--testcmds`, or record the file yourself first with `pytest --cov=shop --cov-context=test`. A threshold
such as `--cov-fail-under` doesn't count in trials that leave out tests, but it does when all tests run.
Without pytest-cov, or with a test command other than pytest, all tests run for every mutant.

Because the first test run records coverage, mutatest2 then
[skips the code that isn't tested](#skip-code-that-isnt-tested).

This works with pytest and [pytest-cov](https://pytest-cov.readthedocs.io/), and saves the most when you
have many tests. All tests still run for code outside of functions and code that a fixture runs,
because many tests can depend on it.

Some tests only pass when another test runs before them. If the selected tests detect a mutant, mutatest2
runs them once on your unchanged code. If they fail there too, it runs all tests for that mutant.

Record again when your code or your tests have changed. Some tests can be missed: those that run your
code in another process, or that use a value which an earlier test left in a cache. If a survivor
surprises you, run it again with `--no-select`.

## Skip code that isn't tested

If there is a `.coverage` file after the first test run, mutatest2 only mutates lines that it marks as
covered. A mutant on any other line would survive for certain. With pytest and pytest-cov, the first
test run [records that file](#run-only-the-tests-that-matter) itself, so this happens by default.
With another test command, or with `--no-select`, record coverage in your test command. Python reports no line of their own for
some constants, such as those of a tuple on several lines. They count as covered if the expression or
statement around them ran.

```shell
mutatest2 --no-select --testcmds "pytest --cov=shop"   # record coverage and run all tests
mutatest2 --nocov                                      # mutate untested code too
```

!!! warning "Turn off coverage thresholds"

    If your pytest settings have `--cov-fail-under`, a mutant that only lowers the coverage makes
    pytest exit with code 1. mutatest2 then reports it as detected, although no test failed. Record
    the coverage once, and turn it off for the trials:

    ```shell
    pytest --cov=shop
    mutatest2 --testcmds "pytest -q --no-cov"
    ```

    This is faster too. In trials that
    [leave out tests](#run-only-the-tests-that-matter), mutatest2 turns coverage off by itself.

An old `.coverage` file is used as well, if the test runs don't record a new one. Delete it if your
code has changed since.

## Save the settings

Put your options in a `[tool.mutatest2]` table in `pyproject.toml`, in the folder where you run
`mutatest2`. Use the long names of the options. Options on the command line win.

```toml
[tool.mutatest2]
src = "shop"
skip = ["ct", "bc"]
exclude = ["shop/__init__.py", "shop/legacy.py"]
mode = "f"
nlocations = 40
testcmds = "pytest -q -m 'not slow'"
jobs = "auto"
```

Options that you can repeat, such as `exclude`, and the category options `skip` and `only` take a list.
On the command line, they replace the whole list in the file. Options without a value, such as `spread`,
are `true` or `false`. mutatest2 stops with an error if a name or a value is wrong.

!!! note "Coming from `mutatest2.ini` or `setup.cfg`?"
    mutatest2 6 no longer reads them. Move your settings to the `[tool.mutatest2]` table of
    `pyproject.toml`, and write lists, texts and `true` as above.

`testcmds` is a command that mutatest2 runs, and `output` is a file that it overwrites. Read these files
before you run `mutatest2` in a project that you don't trust, as you would with its tests. mutatest2
shows both settings at the start, and the file that they come from:

```text
Test command: pytest -q -m 'not slow' (set in /home/me/project/pyproject.toml)
```

## Use it in continuous integration

`--exception` makes the command fail when there are too many survivors. The number is the count that
fails, so this fails at the first one:

```shell
mutatest2 --src shop/prices.py --nlocations 20 --rseed 7 --exception 1
```

Mutation testing the whole package on every commit is usually too slow. Test your most important
file on each pull request, or a random sample each week. This GitHub Actions workflow does the
second:

```yaml
on:
  schedule:
    - cron: "17 5 * * 1"
jobs:
  mutatest2:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v7
      - uses: astral-sh/setup-uv@v7
      - run: uv sync
      - run: uv run --with mutatest2 mutatest2 --jobs auto --nlocations 60 --output report.rst
      - run: cat report.rst >> "$GITHUB_STEP_SUMMARY"
```

`--output` writes the report to a file, in the reStructuredText format.

For another program to read the results, give the file a name that ends in `.json`, such as
`--output report.json`. The file has the settings of the run, the number of locations and of mutants by
status, and one entry for each mutant:

```json
{
  "file": "/work/project/shop.py",
  "line": 12,
  "column": 11,
  "end_line": 12,
  "end_column": 23,
  "category": "cp",
  "original": ">=",
  "mutation": ">",
  "source": "    if total >= 50:",
  "status": "SURVIVED",
  "reason": "",
  "failed_tests": []
}
```

Lines are counted from 1 and columns from 0. `category` is what `--only` and `--skip` take. `source` is
the line before the mutation, and `failed_tests` names the [tests that detected the
mutant](#which-tests-detect-the-mutants), if they are known. `reason` says how a mutant was detected if
no test failed: `broken import` or `crash`. With `--confirm-cmd`, a mutant that only the second
command detected also has `"only_by_confirm_cmd": true`. To list
the survivors with [jq](https://jqlang.org):

```bash
jq -r '.results[] | select(.status == "SURVIVED") | "\(.file):\(.line) \(.original) -> \(.mutation)"' report.json
```

## Keep secrets out of the logs

mutatest2 prints the test command and what your tests print. In continuous integration, everyone who can
read the logs can read both.

- **Pass secrets as environment variables**, and never as part of `--testcmds`. mutatest2 doesn't print
  environment variables, but your tests might.
- **Use `--quiet`** to print only warnings and errors. This hides the command, the output of the tests, the
  progress bar and the results. To see the results, write them to a file with `--output`. That file
  contains the test command.

Don't use `--debug` where others can read the logs. It also prints what the tests print for every mutant.

## If something goes wrong

- **The first test run fails.** Your tests must pass before there is anything to measure. Run the same
  command by hand.
- **A run was killed.** mutatest2 cleans up when you stop it with Ctrl+C or `kill`. It can't do that
  after `kill -9` or a power cut. Mutants are only in `.mutatest2_cache`, which Python doesn't look at
  by itself and git ignores. Delete that folder.
- **`SOURCE_DATE_EPOCH set`.** Unset this environment variable. With it, Python checks cached files in
  a way that mutatest2 doesn't support.
- **The tests pass, but not under the conditions of a trial.** Each trial keeps its cache
  files in a folder of its own. A test that expects them next to the source fails there, with or
  without a mutant. mutatest2 checks this first and stops. To find the test, run:

    ```shell
    PYTHONPYCACHEPREFIX=$(mktemp -d) pytest
    ```

- **The tests pass alone, but not when several copies run at the same time.** The tests share something,
  such as a port, a fixed file name or a database, so trials side by side would fail with or without a
  mutant. Let each run use its own, for example with pytest's `tmp_path` or port 0. You can also leave
  these tests out in `--testcmds`, or run with `--jobs 1`.
- **Every mutant of a pytest plugin or of `conftest.py` survives.** pytest compiles these files from
  their source, to show more detail when an `assert` fails, so their mutants never run. This also
  covers the modules of an installed package that registers a pytest plugin. Add `--assert=plain` to
  `--testcmds`.
- **The tests still pass when all code is broken on purpose.** Before the trials, mutatest2 replaces all
  your code in the cache with code that only raises an error. If the tests still pass, they can't
  detect any mutant, so mutatest2 stops. Check that your tests import the code from the folder you gave
  as `--src`, and not an installed copy. Also leave out options that make Python use other cache files,
  such as `python -O`.

## The Python API

The command is built from parts that you can use yourself. These examples continue the first run
above.

A [`Genome`](api/api.md#mutatest2.api.Genome) is one source file. Its `targets` are the places that can
change:

```pycon
>>> from mutatest2.api import Genome
>>> genome = Genome("shop/prices.py")
>>> for target in sorted(genome.targets, key=lambda t: (t.lineno, t.col_offset)):
...     print(target.ast_class, target.lineno, target.op_type)
If 6 If_Statement
Compare 6 <class 'ast.GtE'>
BinOp 13 <class 'ast.Add'>

```

`filter_codes` limits them to some categories, and `mutate` creates a mutant without running
anything:

```pycon
>>> import ast
>>> genome.filter_codes = ["cp"]
>>> [target] = genome.targets
>>> mutant = genome.mutate(target, ast.Gt)
>>> namespace = {}
>>> exec(mutant.mutant_code, namespace)
>>> namespace["shipping"](50)
5

```

`run.create_mutation_run_trial` does one whole trial:

```pycon
>>> from mutatest2 import run
>>> result = run.create_mutation_run_trial(
...     genome, target, ast.Gt, test_cmds=["python", "-m", "pytest", "-q"], max_runtime=30
... )
>>> result.status
'SURVIVED'

```

- A [`GenomeGroup`](api/api.md#mutatest2.api.GenomeGroup) holds all the files of a folder.
- [`run_mutation_trials`](api/run.md#mutatest2.run.run_mutation_trials) runs trials on a sample, as the
  command does. A [`Config`](api/run.md#mutatest2.run.Config) holds its settings.
- [`transformers`](api/transformers.md) defines the mutations.
