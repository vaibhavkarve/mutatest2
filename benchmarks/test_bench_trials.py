"""Benchmarks of whole mutation trials, each of which runs a test command in a new process."""

import os
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import Final

import pytest
from pytest_benchmark.fixture import BenchmarkFixture

from mutatest2.run import Config, ResultsSummary, run_mutation_trials

PYTEST: Final[list[str]] = [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider"]
# A command that does nothing, so that what is left is the time that mutatest2 itself needs.
NOTHING: Final[list[str]] = [sys.executable, "-S", "-c", "pass"]


@pytest.mark.benchmark(group="tests without mutatest2")
def test_plain_pytest(benchmark: BenchmarkFixture, small_project: Path) -> None:
    benchmark.pedantic(
        subprocess.run,
        args=(PYTEST,),
        kwargs={"capture_output": True, "check": True},
        rounds=5,
        warmup_rounds=1,
    )


@pytest.mark.benchmark(group="tests without mutatest2")
def test_plain_pytest_with_empty_cache(benchmark: BenchmarkFixture, small_project: Path) -> None:
    """Every parallel trial starts like this: Python compiles all that the tests import."""
    folders: Iterator[int] = iter(range(100))

    def run() -> None:
        env: dict[str, str] = os.environ | {
            "PYTHONPYCACHEPREFIX": str(small_project / f"cache{next(folders)}")
        }
        subprocess.run(PYTEST, env=env, capture_output=True, check=True)

    benchmark.pedantic(run, rounds=5)


@pytest.mark.benchmark(group="8 trials at 8 locations")
@pytest.mark.parametrize("command", [NOTHING, PYTEST], ids=["nothing", "pytest"])
@pytest.mark.parametrize("mode", ["serial", "parallel"])
def test_trials(
    benchmark: BenchmarkFixture, small_project: Path, command: list[str], mode: str
) -> None:
    # One trial per location, whatever the result, because locations are what runs in parallel.
    config: Config = Config(
        n_locations=8,
        ignore_coverage=True,
        break_on_detected=True,
        break_on_survival=True,
        workers=None if mode == "parallel" else 1,
    )
    summary: ResultsSummary = benchmark.pedantic(
        run_mutation_trials, args=(small_project / "add.py", command, config), rounds=3
    )
    assert len(summary.results) == 8
