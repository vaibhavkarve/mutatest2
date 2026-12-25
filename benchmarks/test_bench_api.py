"""Benchmarks of the steps that happen before any test runs: find the targets and mutate one."""

import ast
from pathlib import Path
from typing import Final

import pytest
from conftest import TARGETS_PER_BLOCK, write_module
from coverage import CoverageData
from pytest_benchmark.fixture import BenchmarkFixture

from mutatest2.api import Genome, GenomeGroup, GenomeGroupTarget
from mutatest2.transformers import LocIndex

# Lines of source: about 100, 1,000 and 5,000.
SIZES: Final[list[int]] = [11, 111, 555]


def first_addition(genome: Genome) -> LocIndex:
    return min((t for t in genome.targets if t.op_type is ast.Add), key=lambda t: t.lineno)


@pytest.mark.benchmark(group="find targets")
@pytest.mark.parametrize("blocks", SIZES)
def test_find_targets(benchmark: BenchmarkFixture, tmp_path: Path, blocks: int) -> None:
    path: Path = write_module(tmp_path, blocks)
    targets: set[LocIndex] = benchmark(lambda: Genome(path).targets)
    assert len(targets) == TARGETS_PER_BLOCK * blocks


@pytest.mark.benchmark(group="find covered targets")
@pytest.mark.parametrize("blocks", SIZES)
def test_find_covered_targets(benchmark: BenchmarkFixture, tmp_path: Path, blocks: int) -> None:
    path: Path = write_module(tmp_path, blocks)
    coverage_file: Path = tmp_path / ".coverage"
    data: CoverageData = CoverageData(basename=str(coverage_file))
    data.add_lines({str(path.resolve()): range(1, len(path.read_text().splitlines()) + 1)})
    data.write()
    targets: set[LocIndex] = benchmark(
        lambda: Genome(path, coverage_file=coverage_file).covered_targets
    )
    assert len(targets) == TARGETS_PER_BLOCK * blocks


@pytest.mark.benchmark(group="filter by category")
@pytest.mark.parametrize("blocks", SIZES)
def test_filter_by_category(benchmark: BenchmarkFixture, tmp_path: Path, blocks: int) -> None:
    genome: Genome = Genome(write_module(tmp_path, blocks), filter_codes=["bn"])
    assert genome.targets  # The targets are found once and kept, so only the filter is timed.
    targets: set[LocIndex] = benchmark(lambda: genome.targets)
    assert len(targets) == blocks


@pytest.mark.benchmark(group="create one mutant")
@pytest.mark.parametrize("blocks", SIZES)
def test_create_mutant(benchmark: BenchmarkFixture, tmp_path: Path, blocks: int) -> None:
    genome: Genome = Genome(write_module(tmp_path, blocks))
    target: LocIndex = first_addition(genome)
    benchmark(genome.mutate, target, ast.Sub)


@pytest.mark.benchmark(group="group of 50 files")
def test_group_targets(benchmark: BenchmarkFixture, tmp_path: Path) -> None:
    i: int
    for i in range(50):
        write_module(tmp_path, 11, name=f"module_{i}.py")
    targets: set[GenomeGroupTarget] = benchmark(lambda: GenomeGroup(tmp_path).targets)
    assert len(targets) == 50 * TARGETS_PER_BLOCK * 11


@pytest.mark.benchmark(group="group of 50 files")
def test_group_covered_targets(benchmark: BenchmarkFixture, tmp_path: Path) -> None:
    paths: list[Path] = [write_module(tmp_path, 11, name=f"module_{i}.py") for i in range(50)]
    coverage_file: Path = tmp_path / ".coverage"
    lines: range = range(1, len(paths[0].read_text().splitlines()) + 1)
    data: CoverageData = CoverageData(basename=str(coverage_file))
    data.add_lines({str(path.resolve()): lines for path in paths})
    data.write()

    def find() -> set[GenomeGroupTarget]:
        group: GenomeGroup = GenomeGroup(tmp_path)
        group.set_coverage(coverage_file)
        return group.covered_targets

    targets: set[GenomeGroupTarget] = benchmark(find)
    assert len(targets) == 50 * TARGETS_PER_BLOCK * 11
