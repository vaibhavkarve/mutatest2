"""Tests for the filters."""

import subprocess
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from coverage import CoverageData

from mutatest2.api import Genome
from mutatest2.filters import CategoryCodeFilter, CoverageFilter
from mutatest2.tests.conftest import SourceAndTargets
from mutatest2.transformers import CATEGORIES, LocIndex

####################################################################################################
# COVERAGE FILTER TESTS
####################################################################################################


@pytest.fixture(scope="module")
def mock_CoverageFilter(mock_coverage_file: Path) -> CoverageFilter:
    """Mock CoverageFilter on the mock_coverage_file defined in conftest."""
    print(mock_coverage_file)
    return CoverageFilter(coverage_file=mock_coverage_file)


def test_coverage_file_property(
    mock_CoverageFilter: CoverageFilter, mock_coverage_file: Path
) -> None:
    """Coverage file property should be set from initialization in the mock."""
    covfn: Path = mock_CoverageFilter.coverage_file
    assert covfn == mock_coverage_file


@pytest.mark.parametrize("fn", ["doesntexist", Path("doesntexist")], ids=["str", "path"])
def test_unset_coverage_file(fn: str | Path) -> None:
    """Accessing coverage data on an unset file raises FileNotFoundError"""
    ccf: CoverageFilter = CoverageFilter(coverage_file=fn)
    with pytest.raises(FileNotFoundError):
        _: CoverageData = ccf.coverage_data


@pytest.mark.coverage
def test_setting_the_coverage_file_reads_the_new_one(
    mock_coverage_file: Path, mock_binop_coverage_file: Path
) -> None:
    """Data of the old coverage file is not kept."""
    ccf: CoverageFilter = CoverageFilter(coverage_file=mock_coverage_file)
    before: set[str] = ccf.coverage_data.measured_files()

    ccf.coverage_file = mock_binop_coverage_file

    assert ccf.coverage_file == mock_binop_coverage_file
    assert ccf.coverage_data.measured_files() != before


@pytest.mark.coverage
@pytest.mark.parametrize(
    "invert, expected",
    [(False, [1, 2, 4]), (True, [3, 5])],
    ids=["not_inverted_filter", "inverted_filter"],
)
def test_filter(
    mock_CoverageFilter: CoverageFilter,
    mock_source_and_targets: SourceAndTargets,
    invert: bool,
    expected: list[int],
) -> None:
    """Coverage filter inverted and not inverted set filtering."""
    # use resolve_source=False for the mocks of relative file names.
    results: set[LocIndex] = mock_CoverageFilter.filter(
        mock_source_and_targets.targets,
        mock_source_and_targets.source_file,
        invert=invert,
        resolve_source=False,
    )
    result_ln: list[int] = sorted([r.lineno for r in results])
    assert result_ln == expected

    # With an invalid file it will be "all or none" results
    results = mock_CoverageFilter.filter(
        mock_source_and_targets.targets, "invalidfile", invert=invert
    )

    result_ln = sorted([r.lineno for r in results])
    if invert:
        assert result_ln == [1, 2, 3, 4, 5]
    else:
        assert result_ln == []


####################################################################################################
# CATEGORY CODES FILTER TESTS
####################################################################################################


def test_CategoryCodeFilter_properties() -> None:
    """Properties of the category codes filter"""
    test_codes: list[str] = ["if", "bn"]
    ccf: CategoryCodeFilter = CategoryCodeFilter(codes=test_codes)

    assert ccf.codes == set(test_codes)
    assert ccf.codes.issubset(ccf.valid_codes)

    ccf.add_code("ix")
    assert ccf.codes == set(test_codes + ["ix"])

    # "if" and "ix" combindation
    ccf.discard_code("bn")
    assert ccf.codes == {"if", "ix"}
    assert ccf.valid_mutations == {
        "If_True",
        "If_False",
        "If_Statement",
        "Index_NumPos",
        "Index_NumNeg",
        "Index_NumZero",
    }

    assert ccf.valid_categories == CATEGORIES


@pytest.mark.parametrize("invert", [True, False])
@pytest.mark.parametrize("ast_class", ["BinOp", "AugAssign"])
def test_CategoryCodeFilter_filter(
    ast_class: str,
    invert: bool,
    augassign_expected_locs: list[LocIndex],
    binop_expected_locs: set[LocIndex],
) -> None:

    all_locs: set[LocIndex] = set(list(augassign_expected_locs) + list(binop_expected_locs))

    ccf: CategoryCodeFilter = CategoryCodeFilter(codes=(CATEGORIES[ast_class],))
    result: set[LocIndex] = ccf.filter(all_locs, invert=invert)

    r: LocIndex
    for r in result:
        if invert:
            assert r.ast_class != ast_class
        else:
            assert r.ast_class == ast_class

    ccf.codes = set()
    result = ccf.filter(set(all_locs), invert=invert)
    assert result == all_locs


def test_invalid_code() -> None:
    """Invalid codes will raise a TypeError."""
    ccf: CategoryCodeFilter = CategoryCodeFilter()
    with pytest.raises(ValueError):
        ccf.add_code("asdf")


@pytest.mark.parametrize("invert", [False, True])
def test_valid_mutations_are_built_once(
    invert: bool, mock_LocIdx: LocIndex, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Building the set is slow, so it must not be done again for every location."""
    calls: list[CategoryCodeFilter] = []
    original: Callable[[CategoryCodeFilter], set[Any]] = CategoryCodeFilter.valid_mutations.fget

    def counted(self: CategoryCodeFilter) -> set[Any]:
        calls.append(self)
        return original(self)

    monkeypatch.setattr(CategoryCodeFilter, "valid_mutations", property(counted))
    locations: set[LocIndex] = {mock_LocIdx._replace(lineno=line) for line in range(5)}

    kept: set[LocIndex] = CategoryCodeFilter(codes=["bn"]).filter(locations, invert=invert)

    assert kept == (set() if invert else locations)
    assert len(calls) == 1


# The names say whether the constant must be covered. Only the first branch of each choice runs.
CONSTANTS_ON_LINES_OF_THEIR_OWN: str = """
def ran(choice):
    if choice:
        return (
            True,  # covered
            None,  # covered
        )
    return (
        True,  # not covered
        None,  # not covered
    )

def expression(choice):
    return (
        1 if choice
        else (
            True,  # not covered
            None,  # not covered
        )
    )

def default(
    first=True,  # covered
    second=None,  # covered
):
    if first == (
        True,  # covered
        None,  # covered
    ):
        return [
            True,  # not covered
            None,  # not covered
        ]

def parentheses(choice):
    if (  # covered
        choice
    ):
        choice = 1
    else:
        if (  # not covered
            choice
        ):
            choice = 2

def matched(choice):
    match (
        True,  # covered
        None,  # covered
    ):
        case (1, 2):
            return (
                True,  # not covered
                None,  # not covered
            )

def never():
    try:
        pass
    except ValueError:
        x = (
            True,  # not covered
            None,  # not covered
        )

ran(1)
expression(1)
default()
parentheses(1)
matched(1)
never()
"""


@pytest.mark.slow
def test_constants_without_a_line_of_their_own_are_covered(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Python reports no line for them, but it does for the expression or statement around them."""
    monkeypatch.chdir(tmp_path)
    source: Path = tmp_path / "source.py"
    source.write_text(CONSTANTS_ON_LINES_OF_THEIR_OWN)
    subprocess.run([sys.executable, "-m", "coverage", "run", str(source)], check=True)

    genome: Genome = Genome(source, filter_codes=["ct", "if"])
    lines: list[str] = CONSTANTS_ON_LINES_OF_THEIR_OWN.splitlines()
    expected: set[int] = {i for i, line in enumerate(lines, 1) if line.endswith("# covered")}
    others: set[int] = {i for i, line in enumerate(lines, 1) if line.endswith("# not covered")}
    assert {target.lineno for target in genome.targets} >= expected | others
    covered: set[int] = {target.lineno for target in genome.covered_targets}
    assert covered >= expected
    assert not covered & others
