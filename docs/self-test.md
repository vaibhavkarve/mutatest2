# mutatest2 on itself

A mutation testing tool should pass its own test. This page shows what happened when mutatest2 ran on
its own code, and what we learned from it. The same steps work for any project.

**In short:** the tests covered every line and branch, and still missed 87 of 512 mutants. New tests
now detect 61 of those. The other 26 make no difference that a test should check.

## The run

This run was on 24 December 2026, with every mutation at every location of the seven modules that do
the work. It left out the categories `ct` and `bc`, because on this code they are mostly
[type hints](usage.md#choose-what-to-mutate).

| | Mutants | Detected | Survived | Score |
| --- | ---: | ---: | ---: | ---: |
| With 100% line and branch coverage | 512 | 425 | 87 | 83% |
| After adding tests for the gaps | 512 | 486 | 26 | 95% |

The first row is one run of 9.6 minutes on 4 processors, without the tests that are marked as slow. For
the second row, only the survivors ran again, a few of them with the slow tests too.

## What the survivors showed

Most survivors came from a few habits that are common in any test suite:

- **Nothing checked the output.** The report colors survivors red and detected mutants green. The tests
  ran that code and never looked at the colors, so 21 mutants survived on three lines.
- **Two options were only tested together.** `--only` and `--skip` each had a test with both of them
  set. A mutant that ignored one of them passed.
- **An error was right for the wrong reason.** Tests checked that a `TypeError` was raised, but not
  which one. Without the check at the top of a function, a later line raised its own `TypeError`.
- **Two mistakes canceled out.** A test counted the slices in a file. The mutant missed one slice and
  wrongly counted another, so the total was the same.
- **The limit itself wasn't tested.** This is the `>=` and `>` example from the [Usage](usage.md#a-first-run)
  page.

## What still survives, and why

| Mutants | Why no test is needed |
| ---: | --- |
| 14 | The mutant is [equivalent](theory.md#equivalent-mutants). For example, `len(x) > 0` and `len(x) != 0` are the same. |
| 9 | Only a log message or its color changes. |
| 3 | The result is the same, and only the time or the order of the trials changes. For example, trials run one by one and not in parallel. |

## Two bugs and a trap

Getting this to work found problems that no test had shown:

- **A crash on constant conditions.** Any source file with `if True:` stopped the whole run with a
  `KeyError`. A property test over generated programs led to this one. It is fixed.
- **A broken install.** The command only worked inside this repository. It read its version from a file
  that isn't in the package, and used setuptools without declaring it. It is fixed, and CI now starts
  the built package in an empty environment.
- **A run where every mutant was detected.** The first run looked perfect, because some tests failed for
  *every* mutant. They assumed that cache files are next to the source, and trials move them.
  A score that is too good deserves the same suspicion as a bad one. To check for this, run your tests
  without a mutant [in the same conditions](usage.md#if-something-goes-wrong). `just mutate` does this
  first.

## Run it yourself

```shell
git clone https://github.com/vaibhavkarve/mutatest2
cd mutatest2
just mutate          # 40 random locations
just mutate 1000 --mode f --skip bc ct   # the run on this page
```

## The badges

The two mutation badges in the README show the [mutation coverage](usage.md#mutation-coverage) of the
code and the share of locations that were checked. A GitHub Actions workflow runs every location
when someone starts it by hand, so they name the version that was measured, as in `80% at 7.1.0`. It lists the survivors in its summary.

The figures are for the run of `just mutate all`: the whole package without `__init__.py`, the default
mode, and only the tests that are not marked as slow. So a mutant that only a slow test would detect
counts as survived.
