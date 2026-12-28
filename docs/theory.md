# Theory

This page explains what mutation testing measures, why small changes are enough, how mutatest2 makes
them without touching your files, and how far you can trust a sample.

## What coverage can't tell you

Line coverage says which lines your tests *run*. It says nothing about whether they *check* the
result. This test covers all of `shipping` and can never fail:

```python
def test_shipping():
    shipping(10)
    shipping(100)
```

Mutation testing asks a stronger question: **if this code were wrong, would a test fail?** To find
out, it makes the code wrong on purpose.

A changed copy of the program is a **mutant**. If a test fails on it, the mutant is **detected** (many
papers say *killed*). If all tests pass, it **survives**. So the roles are reversed: your code tests
your tests.

## What it takes to detect a mutant

Take the function from the [Usage](usage.md#a-first-run) page, and the mutant that has `>` instead of
`>=`:

=== "Original"

    ```python
    def shipping(total):
        if total >= 50:
            return 0
        return 5
    ```

=== "Mutant"

    ```python
    def shipping(total):
        if total > 50:
            return 0
        return 5
    ```

A test detects a mutant only if three things happen:

1. **Reach.** The test runs the changed code.
2. **Infect.** The change makes some value different.
3. **Propagate.** The difference gets as far as something that the test checks.

| Test | Reach | Infect | Propagate | Result |
| --- | --- | --- | --- | --- |
| No call to `shipping` | no | | | survives |
| `assert shipping(100) == 0` | yes | no: `100 >= 50` and `100 > 50` are both true | | survives |
| `shipping(50)` with no `assert` | yes | yes | no | survives |
| `assert shipping(50) == 0` | yes | yes | yes | detected |

Coverage is the first condition alone. This is why mutatest2 can skip lines that aren't covered: a
mutant there always survives, and coverage has already told you so.

## Why small changes are enough

Real bugs are often bigger than one wrong operator. Two ideas, both from a 1978 paper by
[DeMillo, Lipton and Sayward](https://doi.org/10.1109/C-M.1978.218136), explain why single small
changes are still useful:

- The **competent programmer hypothesis**: programmers write code that is close to correct. The bugs
  that are left tend to be small slips.
- The **coupling effect**: tests that detect all the simple mistakes are sensitive enough to detect
  most complex ones too.

These are observations, not theorems. A
[study of 357 real bugs](https://doi.org/10.1145/2635868.2635929) in five open-source Java programs
tested them. It found that test suites that detect more mutants also detect more real bugs, even
between suites with the same coverage.

## The mutation score

The **mutation score** of a test suite is the share of mutants that it detects:

$$\text{score} = \frac{\text{detected}}{\text{all mutants} - \text{equivalent mutants}}$$

mutatest2 reports the counts and leaves the score to you. The list of survivors is worth more than the
number, because each survivor names a place and a change that you can write a test for.

### Equivalent mutants

Some mutants behave exactly like the original. No test can detect them:

```python
if x > y:  # if this becomes >=, the function
    return x  # still returns the larger value,
return y  # because x and y are then equal
```

Whether two programs behave the same is
[undecidable](https://doi.org/10.1007/BF00625279) in general, so no tool can remove all equivalent
mutants. This is why a person has to look at the survivors, and why a score of 100% isn't a sensible
goal.

## How mutatest2 makes a mutant

```mermaid
flowchart TB
    A[Run the tests once, unchanged] --> L[Check that the tests load code from the cache]
    L --> B[Parse the source files into syntax trees]
    B --> C[List the locations that can change]
    C --> D[Take a random sample]
    D --> E[Change one operation in a new copy of the tree]
    E --> F[Compile it and write it to the cache]
    F --> G[Run the tests that reach the change]
    G --> H[Record the exit code and delete the cache file]
    H -->|next mutation| E
    H -->|done| I[Report]
```

### Mutating the tree, not the text

Python turns source code into an [abstract syntax tree](https://docs.python.org/3/library/ast.html)
(AST). The expression `total >= 50` is a `Compare` node with the operator `GtE`:

```text
Compare(left=Name(id='total'), ops=[GtE()], comparators=[Constant(value=50)])
```

mutatest2 walks over this tree. When it meets a node that it knows how to change, it notes the kind of
operation, the line and the column. To make a mutant it parses the file again, which gives a new tree,
and replaces one node, here `GtE()` with `Gt()`.

Working on the tree has two advantages over editing text. Every mutant is valid syntax, and an operator
inside a string or a comment is never changed by mistake.

### Hiding the mutant in the cache

When Python imports a module, it saves the compiled code in the `__pycache__` folder. The next import
uses that file instead of the source, if it is still up to date. To check, Python stores two facts
about the source in the cached file: its size, and the time it was last changed.

```mermaid
flowchart LR
    I[import shop.prices] --> Q{Do the size and time in the cached file match the source?}
    Q -->|yes| M[Run the cached code]
    Q -->|no| S[Compile the source]
```

mutatest2 compiles the mutant and writes such a file, with the size and time of your *unchanged*
source. Python sees a match and runs the mutant. The file goes into a cache folder of its own, never
into your `__pycache__`, and mutatest2 points Python at that folder with
[`PYTHONPYCACHEPREFIX`](https://docs.python.org/3/using/cmdline.html#envvar-PYTHONPYCACHEPREFIX).
After the trial, the folder is deleted.

pytest compiles some modules itself, to show more detail when an `assert` fails: test files,
`conftest.py`, plugins, and the modules of installed packages that register a plugin. It keeps its
own file for each of them in the same folder, with its version in the name. The first test run shows
which modules those are, and mutatest2 puts the mutant in both files.

Your source is never written to, so a mutant can't end up in a commit. If a run is killed, the worst
that is left is a folder in `.mutatest2_cache`, which Python doesn't read by itself.

### Running trials side by side

Two mutants of the same file can't share one cache, so each trial has its own, and with `--jobs`
several trials run at the same time. An empty folder would make Python compile everything that the tests import again for each mutant. So
mutatest2 first runs the tests once without a mutant to fill one cache. Each trial's folder starts with
hard links to those files, which take almost no time to make, and a mutant in place of one of them. The
[benchmarks](benchmarks.md#whole-trials) show what this saves.

## What a sample tells you

With $m$ mutants and a test suite that takes $t$ seconds, a full run takes about $m \cdot t$ seconds.
A package with 1,000 mutants and a one-minute test suite would need most of a day. So mutatest2 runs a
random sample of the locations. The formula below doesn't hold for a sample from
`--spread`, which takes as much from a small file as from a large one.

Suppose that you test $n$ mutants chosen at random, and a share $\hat{p}$ of them is detected. The
true share is then, with 95% confidence, about

$$\hat{p} \pm 1.96 \sqrt{\frac{\hat{p}(1 - \hat{p})}{n}}$$

The margin is widest when half are detected:

| Mutants in the sample | 10 | 40 | 100 | 400 | 1,000 |
| --- | ---: | ---: | ---: | ---: | ---: |
| Margin, at most | ±31% | ±15% | ±10% | ±5% | ±3% |

Two things follow from this:

- **The margin depends on the size of the sample, and hardly on the size of the program.** 400 mutants
  say as much about a large package as about a small one. Studies of real programs
  [agree](https://doi.org/10.1109/ISSRE.2015.7381815).
- **The default of 10 locations is for finding weak places, not for measuring.** A single survivor is
  useful whatever the size of the sample.

Treat the formula as a rough guide. mutatest2 samples *locations*, and the mutations at one location
tend to be detected or to survive together. So a sample of 100 mutants at 20 locations tells you less
than 100 mutants at 100 locations. The default mode `s` also stops early at some locations, which
biases the share. Use `--mode f` when you want to estimate a score.

## Further reading

- R. A. DeMillo, R. J. Lipton and F. G. Sayward,
  [Hints on Test Data Selection: Help for the Practicing Programmer](https://doi.org/10.1109/C-M.1978.218136),
  *Computer*, 1978.
- T. A. Budd and D. Angluin,
  [Two notions of correctness and their relation to testing](https://doi.org/10.1007/BF00625279),
  *Acta Informatica*, 1982.
- R. Just and others,
  [Are mutants a valid substitute for real faults in software testing?](https://doi.org/10.1145/2635868.2635929),
  *FSE*, 2014.
- R. Gopinath and others,
  [How hard does mutation analysis have to be, anyway?](https://doi.org/10.1109/ISSRE.2015.7381815),
  *ISSRE*, 2015.
- The [documentation of the original mutatest](https://mutatest.readthedocs.io/), by Evan Kepner,
  whose design this page describes.
