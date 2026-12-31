"""Tests for the filters."""

import subprocess
import sys
from pathlib import Path
from unittest import mock

import pytest
from coverage import CoverageData

from mutatest2 import filters
from mutatest2.api import Genome
from mutatest2.filters import (
    filter_by_codes,
    filter_by_coverage,
    mutations_for_codes,
    read_coverage,
)
from mutatest2.tests.conftest import SourceAndTargets, write_cov_file
from mutatest2.transformers import CATEGORIES, LocIndex

####################################################################################################
# COVERAGE FILTER TESTS
####################################################################################################


@pytest.mark.parametrize("fn", ["doesntexist", Path("doesntexist")], ids=["str", "path"])
def test_missing_coverage_file(fn: str | Path) -> None:
    with pytest.raises(FileNotFoundError, match="doesntexist does not exist"):
        read_coverage(fn)


@pytest.mark.coverage
def test_filter_by_coverage(tmp_path: Path, mock_source_and_targets: SourceAndTargets) -> None:
    """Only the locations on the lines of this file that ran are kept."""
    source: Path = tmp_path / "file3.py"
    coverage_file: Path = tmp_path / ".coverage"
    write_cov_file({str(source.resolve()): [1, 2, 4]}, str(coverage_file))
    data: CoverageData = read_coverage(coverage_file)
    targets: set[LocIndex] = mock_source_and_targets.targets

    kept: set[LocIndex] = filter_by_coverage(targets, source, data)

    assert sorted(loc.lineno for loc in kept) == [1, 2, 4]
    assert filter_by_coverage(targets, "invalidfile", data) == set()


####################################################################################################
# CATEGORY CODES FILTER TESTS
####################################################################################################


def test_mutations_for_codes() -> None:
    assert mutations_for_codes(["if", "ix", "asdf"]) == {
        "If_True",
        "If_False",
        "If_Statement",
        "Index_NumPos",
        "Index_NumNeg",
        "Index_NumZero",
    }


@pytest.mark.parametrize("ast_class", ["BinOp", "AugAssign"])
def test_filter_by_codes(
    ast_class: str,
    augassign_expected_locs: list[LocIndex],
    binop_expected_locs: set[LocIndex],
) -> None:
    all_locs: set[LocIndex] = set(list(augassign_expected_locs) + list(binop_expected_locs))

    result: set[LocIndex] = filter_by_codes(all_locs, [CATEGORIES[ast_class]])

    assert result == {loc for loc in all_locs if loc.ast_class == ast_class}
    assert filter_by_codes(all_locs, []) == all_locs
    assert filter_by_codes(all_locs, ["asdf"]) == all_locs


def test_mutations_are_found_once(mock_LocIdx: LocIndex, monkeypatch: pytest.MonkeyPatch) -> None:
    """Building the set is slow, so it must not be done again for every location."""
    find: mock.Mock = mock.Mock(wraps=filters.mutations_for_codes)
    monkeypatch.setattr(filters, "mutations_for_codes", find)
    locations: set[LocIndex] = {mock_LocIdx._replace(lineno=line) for line in range(5)}

    assert filter_by_codes(locations, ["bn"]) == locations
    find.assert_called_once_with({"bn"})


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
    # mutatest2 sets it when it runs several copies of the tests at once. The data must go here.
    monkeypatch.delenv("COVERAGE_FILE", raising=False)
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


@pytest.mark.parametrize(
    "source, expected",
    [
        # A constant on a line of its own stands behind the statement around it.
        ("x = (\n    1,\n    2,\n)\n", {2: {1}, 3: {1}}),
        # A statement doesn't stand behind the one around it.
        ("if x:\n    pass\n", {}),
        ("def f():\n    return (\n        1,\n        2,\n    )\n", {3: {2}, 4: {2}}),
    ],
    ids=["tuple", "lines with code", "in a function"],
)
def test_lines_that_stand_for_others(source: str, expected: dict[int, set[int]]) -> None:
    assert filters.lines_that_stand_for_others(source.encode()) == expected


def test_lines_of_nested_functions_have_code() -> None:
    code: str = "def f():\n    def g():\n        return 1\n"
    assert {1, 2, 3} <= filters.lines_with_code(compile(code, "a", "exec"))


def test_constant_counts_as_covered_with_its_statement(tmp_path: Path) -> None:
    source: Path = tmp_path / "source.py"
    source.write_text("x = (\n    True,\n    None,\n)\n")
    location: LocIndex = LocIndex("NameConstant", 2, 4, True)
    data: mock.Mock = mock.Mock()
    data.lines.return_value = [1]

    assert filter_by_coverage({location}, source, data) == {location}


def test_constant_of_a_statement_that_did_not_run_is_not_covered(tmp_path: Path) -> None:
    source: Path = tmp_path / "source.py"
    source.write_text("a = 1\nx = (\n    True,\n    None,\n)\n")
    location: LocIndex = LocIndex("NameConstant", 3, 4, True)
    data: mock.Mock = mock.Mock()
    data.lines.return_value = [1]

    assert filter_by_coverage({location}, source, data) == set()
