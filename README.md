<h1 align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="https://github.com/vaibhavkarve/mutatest2/raw/main/docs/assets/brand/banner-dark.svg">
    <img src="https://github.com/vaibhavkarve/mutatest2/raw/main/docs/assets/brand/banner-light.svg" width="720" alt="mutatest2: Mutation testing for Python: test your tests">
  </picture>
</h1>

<!-- --8<-- [start:docs] -->
<p>
  <a href="https://pypi.org/project/mutatest2/"><img src="https://img.shields.io/pypi/v/mutatest2?color=2a9d8f" alt="PyPI version"></a>
  <a href="https://pypi.org/project/mutatest2/"><img src="https://img.shields.io/pypi/pyversions/mutatest2" alt="Supported Python versions"></a>
  <a href="https://github.com/vaibhavkarve/mutatest2/actions/workflows/ci.yml"><img src="https://github.com/vaibhavkarve/mutatest2/actions/workflows/ci.yml/badge.svg?branch=main" alt="CI status"></a>
  <a href="https://github.com/vaibhavkarve/mutatest2/actions/workflows/ci.yml"><img src="https://img.shields.io/badge/coverage-100%25-2a9d8f" alt="Test coverage: 100%"></a>
  <a href="https://vaibhavkarve.github.io/mutatest2/self-test/"><img src="https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/vaibhavkarve/mutatest2/badges/mutation-coverage.json" alt="Mutation coverage"></a>
  <a href="https://vaibhavkarve.github.io/mutatest2/self-test/"><img src="https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/vaibhavkarve/mutatest2/badges/locations-checked.json" alt="Locations checked by mutatest2"></a>
  <a href="https://vaibhavkarve.github.io/mutatest2/"><img src="https://img.shields.io/badge/docs-mkdocs-3a7bd5" alt="Documentation"></a>
  <a href="https://github.com/vaibhavkarve/mutatest2/blob/main/LICENSE"><img src="https://img.shields.io/badge/license-MIT-6c5ce7" alt="License: MIT"></a>
  <br>
  <a href="https://peps.python.org/pep-0561/"><img src="https://img.shields.io/badge/types-typed-2a9d8f" alt="Typed (PEP 561)"></a>
  <a href="https://github.com/astral-sh/ty"><img src="https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/astral-sh/ty/main/assets/badge/v0.json" alt="Checked with ty"></a>
  <a href="https://github.com/astral-sh/ruff"><img src="https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/astral-sh/ruff/main/assets/badge/v2.json" alt="Linted with Ruff"></a>
  <a href="https://github.com/astral-sh/uv"><img src="https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/astral-sh/uv/main/assets/badge/v0.json" alt="Managed with uv"></a>
  <a href="https://0rwx.com/"><img src="https://github.com/vaibhavkarve/mutatest2/raw/main/docs/assets/ai-x.png" width="20" height="20" alt="AI:X, AI made"></a>
</p>

<div align="center">
<table>
  <tr>
    <td align="center" width="96">
      <a href="https://0rwx.com/"><img src="https://github.com/vaibhavkarve/mutatest2/raw/main/docs/assets/ai-x.png" width="80" height="80" alt="AI:X, AI made"></a>
    </td>
    <td>
      <b>First written by a human, now made with AI.</b><br>
      The original library was written by hand, by Evan Kepner. In this fork, a person directs the AI and gives each pull request a quick read, but does not review every line.<br>
      For correctness, the fork relies on thorough testing: 100% line and branch coverage, property-based tests, and <a href="https://vaibhavkarve.github.io/mutatest2/self-test/">mutation testing with itself</a>.<br>
      <b>Use this package at your own risk.</b> Tests can miss bugs, and it comes <a href="https://github.com/vaibhavkarve/mutatest2/blob/main/LICENSE">without warranty</a>. It also runs altered copies of your code, so read <a href="https://vaibhavkarve.github.io/mutatest2/usage/#run-it-safely">how to run it safely</a> first.
    </td>
  </tr>
</table>
</div>

Are you confident in your tests? `mutatest2` makes small changes to your code, such as turning
`>=` into `>`, and runs your tests after each one. If the tests still pass, you have found a
change that they can't see.

This package is a fork of [`mutatest`](https://github.com/EvanKepner/mutatest), which was created
by **[Evan Kepner](https://github.com/EvanKepner)**. All of the good ideas here are from the
original. The fork adds support for Python 3.11 and newer, and is maintained by
[Vaibhav Karve](https://vaibhavkarve.github.io).

## Installation and usage

1. Install it next to your project's tests, for example with `python3 -m pip install mutatest2`.
2. In the folder of your project, run `mutatest2`. It finds your package and runs `pytest`.

For example, this function has a test for a small order and one for a large order:

```python
def shipping(total):
    """Orders of 50 or more ship for free."""
    if total >= 50:
        return 0
    return 5


def test_shipping():
    assert shipping(10) == 5
    assert shipping(100) == 0
```

The tests pass, and they cover every line. But `mutatest2` finds that they don't notice when `>=`
becomes `>`:

```text
SURVIVED
--------
 - shop/prices.py: line 6
       if total >= 50:
   - (c: 7-18) mutation from >= to >: if total > 50:
```

No test has an order of exactly 50. Add `assert shipping(50) == 0`, and this mutant is detected.

## Features

- Mutates the syntax tree of your code, so every mutant is valid Python.
- Never changes your source files. Mutants are only written to cache folders in `.mutatest2_cache`.
- With pytest and pytest-cov, runs only the tests that reach each mutant, and skips code that no
  test runs.
- Names the test that detected each mutant, and shows each survivor in its line of code.
- Takes a random sample of the possible mutations, so you choose how long it runs.
- Runs trials in parallel with `--jobs`.
- Goes on after a stop with `--resume`, and checks only the survivors again with `--rerun`.
- Works on a whole package or a single file, with any test command.
- Writes reports as text or JSON, and reads its settings from `pyproject.toml`.
- Has a typed Python API for your own experiments.

## Documentation

- [Usage](https://vaibhavkarve.github.io/mutatest2/usage/): every option, the kinds of mutations,
  config files, continuous integration and the Python API.
- [Theory](https://vaibhavkarve.github.io/mutatest2/theory/): why mutation testing works, how
  mutatest2 does it, and what a sample tells you.
- [mutatest2 on itself](https://vaibhavkarve.github.io/mutatest2/self-test/): what we found when
  we ran it on its own code.
- [Benchmarks](https://vaibhavkarve.github.io/mutatest2/benchmarks/): how long each step takes.
- [Changelog](https://vaibhavkarve.github.io/mutatest2/changelog/)

## Contributing

Bug reports and feature requests are welcome as
[issues](https://github.com/vaibhavkarve/mutatest2/issues/new/choose). Pull requests from outside
the project are not accepted. See
[CONTRIBUTING.md](https://github.com/vaibhavkarve/mutatest2/blob/main/CONTRIBUTING.md) for details.

## Credits and license

- **Evan Kepner** created and wrote [`mutatest`](https://github.com/EvanKepner/mutatest), with
  contributions from David Li-Bland and Alireza Aghamohammadi. Its
  [documentation](https://mutatest.readthedocs.io/) is still online.
- [**Vaibhav Karve**](https://vaibhavkarve.github.io) maintains this fork.

Copyright 2018-2020 Evan Kepner, and 2026-2027 Vaibhav Karve for the parts added or changed in the
fork. Both are available under the
[MIT license](https://github.com/vaibhavkarve/mutatest2/blob/main/LICENSE).
<!-- --8<-- [end:docs] -->
