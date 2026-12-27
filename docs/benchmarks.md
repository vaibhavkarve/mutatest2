# Benchmarks

This page shows where the time goes when you run mutatest2, and which options save the most.

**In short:** almost all of the time is spent running your tests. Finding and creating mutants takes
milliseconds for ordinary files. `--parallel` helps even with a very fast test suite, and more with a
slow one.

## How these were measured

- mutatest2 4.0.2 (for parallel trials, the version after it) on Python 3.11 and a 4-core Intel Xeon cloud machine, on 24 December 2026.
- The source files are generated. Each function in them has 9 lines and 11 places to mutate.
- Each time is the fastest of several rounds, in milliseconds. This machine is shared, and times
  varied by up to a factor of 2 between runs. Use them as a guide to scale.

You can run the same benchmarks with `just bench`.

## Whole trials

Here the tests are a small file with 8 tests, and there are 8 trials at 8 locations.

| | Time in ms |
| --- | ---: |
| The tests alone, once | 244 |
| The tests alone, once, with an empty cache | 832 |
| 8 trials, one by one | 2,310 |
| 8 trials with `--parallel` | 1,370 |
| 8 trials of a command that does nothing, one by one | 83 |

- **A trial costs about as much as running your tests.** Without tests to run, mutatest2 needs about
  10 ms for each trial, and most of that is starting a process.
- **Parallel runs start with one extra run of the tests**, with an [empty
  cache](theory.md#running-trials-side-by-side). That run took about 850 ms of the time above. The more
  trials there are, the less it matters.
- **Before this, each trial had an empty cache.** Python compiled pytest and everything else again for
  every mutant, and the 8 trials took 1,920 ms on the same machine, as long as one by one.

## Finding what to mutate

| Time in ms | 99 lines | 999 lines | 4,995 lines |
| --- | ---: | ---: | ---: |
| Parse a file and find its locations | 1.6 | 16.9 | 102 |
| The same, and keep only covered lines | 2.4 | 23 | 208 |
| Filter known locations by category | 1.0 | 10.8 | 55 |

A folder of 50 files with 99 lines each takes 113 ms.

## Creating a mutant

| Time in ms | 99 lines | 999 lines | 4,995 lines |
| --- | ---: | ---: | ---: |
| Mutate one location and compile the file | 4.0 | 47 | 296 |

This grows with the length of the file, because mutatest2 copies and compiles the whole file for each
mutant. It only matters for files of several thousand lines with very fast tests.

## Speedups

Each row is a change that made mutatest2 faster. The two times in a row come from the same machine, one
right after the other. Other rows may come from other machines, so only compare within a row.

| Change | What was timed | Before, ms | After, ms | Times as fast |
| --- | --- | ---: | ---: | ---: |
| [#24](https://github.com/vaibhavkarve/mutatest2/pull/24) | Filter known locations by category, 4,995 lines | 44.8 | 0.336 | 133 |
| [#25](https://github.com/vaibhavkarve/mutatest2/pull/25) | Mutate one location and compile the file, 4,995 lines | 223 | 90.9 | 2.5 |
| [#26](https://github.com/vaibhavkarve/mutatest2/pull/26) | Find the covered locations in 50 files with 99 lines each | 124 | 98.0 | 1.3 |
| [#36](https://github.com/vaibhavkarve/mutatest2/pull/36) and [#37](https://github.com/vaibhavkarve/mutatest2/pull/37) | 8 trials with `--parallel` | 1,920 | 1,370 | 1.4 |
| [#39](https://github.com/vaibhavkarve/mutatest2/pull/39) | 17 trials with our own tests, with the new option `--select` | 33,800 | 15,700 | 2.2 |
| [#106](https://github.com/vaibhavkarve/mutatest2/pull/106) | 8 trials with `--parallel`, 40 tests that take 0.1 s each | 23,500 | 15,000 | 1.6 |
| [#107](https://github.com/vaibhavkarve/mutatest2/pull/107) | 8 trials one by one, 40 tests that take 0.1 s each | 43,700 | 26,200 | 1.7 |
| [#111](https://github.com/vaibhavkarve/mutatest2/pull/111) | 6 trials with `--select`, one of them an endless loop, 41 tests that take 12 s | 75,800 | 24,400 | 3.1 |
| [#121](https://github.com/vaibhavkarve/mutatest2/pull/121) | 1 trial whose failed test leaves a thread behind, tests that take 2 s | 11,200 | 2,230 | 5.0 |
| [#128](https://github.com/vaibhavkarve/mutatest2/pull/128) | All trials of a file with 10 comparisons, 50 before and 20 after | 13,300 | 5,310 | 2.5 |
| [#161](https://github.com/vaibhavkarve/mutatest2/pull/161) | A default run with 48 trials, 40 tests that take 0.1 s each, now that `--select` is on by default | 110,000 | 30,900 | 3.6 |

The first three save milliseconds in a run that takes seconds or minutes. The time that you wait for
depends mostly on [whole trials](#whole-trials).

## For developers

To see whether a change makes mutatest2 faster or slower, run:

```shell
just bench-compare           # your working tree against origin/main
just bench-compare HEAD~3    # against another commit
```

It runs the same benchmarks on both versions and prints a table. The *Benchmarks* workflow does this
for every pull request that changes the code. It only reports, because the machines are too noisy to
fail a pull request on.

If your change makes something faster, add a row to [Speedups](#speedups).
