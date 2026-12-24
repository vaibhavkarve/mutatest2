"""Tests for the transformers module.

These tests rely heavily on fixtures defined in conftest.py.
"""

import ast
import logging
from copy import deepcopy
from pathlib import Path
from typing import Any, Final

import pytest

from mutatest.api import Genome
from mutatest.transformers import LocIndex, MutateAST, get_mutations_for_target

TEST_BINOPS: set[type] = {ast.Add, ast.Sub, ast.Div, ast.Mult, ast.Pow, ast.Mod, ast.FloorDiv}


@pytest.mark.parametrize("test_op", TEST_BINOPS)
def test_get_mutations_for_target(test_op: type) -> None:
    """Ensure the expected set is returned for binops"""
    mock_loc_idx: LocIndex = LocIndex(ast_class="BinOp", lineno=10, col_offset=11, op_type=test_op)

    expected: set[type] = TEST_BINOPS.copy()
    expected.remove(test_op)

    result: set[Any] = get_mutations_for_target(mock_loc_idx)
    assert result == expected


def test_get_mutations_for_unknown_target() -> None:
    """There is nothing to change an unknown operation to."""
    target: LocIndex = LocIndex(ast_class="BinOp", lineno=1, col_offset=1, op_type="unknown")
    assert get_mutations_for_target(target) == set()


def test_only_the_first_of_chained_comparisons_is_mutated() -> None:
    """``a < b < c`` has one target, for the first operator."""
    tree: ast.Module = ast.parse("a < b < c <= d")
    mast: MutateAST = MutateAST(readonly=True)
    mast.visit(tree)
    target: LocIndex
    [target] = mast.locs

    mutant: Any = MutateAST(target_idx=target, mutation=ast.GtE).visit(tree)

    assert ast.dump(mutant) == ast.dump(ast.parse("a >= b < c <= d"))


def test_MutateAST_visit_read_only(binop_file: Path) -> None:
    """Read only test to ensure locations are aggregated."""
    tree: ast.Module = Genome(binop_file).ast
    mast: MutateAST = MutateAST(readonly=True)
    testing_tree: ast.Module = deepcopy(tree)
    mast.visit(testing_tree)

    # four locations from the binary operations in binop_file
    assert len(mast.locs) == 4

    # tree should be unmodified
    assert ast.dump(tree) == ast.dump(testing_tree)


####################################################################################################
# GENERIC TRANSFORMER NODE TESTS
# These represent the basic pattern for visiting a node in the MutateAST class and applying a
# mutation without running the full test suite against the cached files.
####################################################################################################


def test_MutateAST_visit_augassign(
    augassign_file: Path, augassign_expected_locs: list[LocIndex]
) -> None:
    """Test mutation for AugAssign: +=, -=, /=, *=."""
    tree: ast.Module = Genome(augassign_file).ast
    test_mutation: str = "AugAssign_Div"

    testing_tree: ast.Module = deepcopy(tree)
    mutated_tree: Any = MutateAST(
        target_idx=augassign_expected_locs[0], mutation=test_mutation
    ).visit(testing_tree)

    mast: MutateAST = MutateAST(readonly=True)
    mast.visit(mutated_tree)

    assert len(mast.locs) == 4

    loc: LocIndex
    for loc in mast.locs:
        # spot check on mutation from Add tp Div
        if loc.lineno == 1 and loc.col_offset == 4:
            assert loc.op_type == test_mutation

        # spot check on not-mutated location still being Mult
        if loc.lineno == 5 and loc.col_offset == 4:
            assert loc.op_type == "AugAssign_Mult"


def test_MutateAST_visit_binop_37(binop_file: Path) -> None:
    """Read only test to ensure locations are aggregated."""
    tree: ast.Module = Genome(binop_file).ast

    end_lineno: int = 6
    end_col_offset: int = 17

    test_idx: LocIndex = LocIndex(
        ast_class="BinOp",
        lineno=6,
        col_offset=11,
        op_type=ast.Add,
        end_lineno=end_lineno,
        end_col_offset=end_col_offset,
    )
    test_mutation: type[ast.operator] = ast.Pow

    # apply the mutation to the original tree copy
    testing_tree: ast.Module = deepcopy(tree)
    mutated_tree: Any = MutateAST(target_idx=test_idx, mutation=test_mutation).visit(testing_tree)

    # revisit in read-only mode to gather the locations of the new nodes
    mast: MutateAST = MutateAST(readonly=True)
    mast.visit(mutated_tree)

    # four locations from the binary operations in binop_file
    assert len(mast.locs) == 4

    # locs is an unordered set, cycle through to thd target and check the mutation
    loc: LocIndex
    for loc in mast.locs:
        if (
            loc.lineno == 6
            and loc.col_offset == 11
            and loc.end_lineno == end_lineno
            and loc.end_col_offset == end_col_offset
        ):
            assert loc.op_type == test_mutation


def test_MutateAST_visit_boolop(boolop_file: Path, boolop_expected_loc: LocIndex) -> None:
    """Test mutation of AND to OR in the boolop."""
    tree: ast.Module = Genome(boolop_file).ast
    test_mutation: type[ast.boolop] = ast.Or

    # apply the mutation to the original tree copy
    testing_tree: ast.Module = deepcopy(tree)
    mutated_tree: Any = MutateAST(target_idx=boolop_expected_loc, mutation=test_mutation).visit(
        testing_tree
    )

    # revisit in read-only mode to gather the locations of the new nodes
    mast: MutateAST = MutateAST(readonly=True)
    mast.visit(mutated_tree)

    # four locations from the binary operations in binop_file
    assert len(mast.locs) == 1

    # there will only be one loc, but this still works
    # basedon the col and line offset in the fixture for compare_expected_loc
    loc: LocIndex
    for loc in mast.locs:
        if loc.lineno == 2 and loc.col_offset == 11:
            assert loc.op_type == test_mutation


@pytest.mark.parametrize(  # based on the fixture definitions for compare_file and expected_locs
    "idx, mut_op, lineno",
    [(0, ast.NotEq, 2), (1, ast.IsNot, 5), (2, ast.NotIn, 8)],
    ids=["Compare", "CompareIs", "CompareIn"],
)
def test_MutateAST_visit_compare(
    idx: int, mut_op: type, lineno: int, compare_file: Path, compare_expected_locs: list[LocIndex]
) -> None:
    """Test mutation of the == to != in the compare op."""
    tree: ast.Module = Genome(compare_file).ast

    # apply the mutation to the original tree copy
    testing_tree: ast.Module = deepcopy(tree)
    mutated_tree: Any = MutateAST(target_idx=compare_expected_locs[idx], mutation=mut_op).visit(
        testing_tree
    )

    # revisit in read-only mode to gather the locations of the new nodes
    mast: MutateAST = MutateAST(readonly=True)
    mast.visit(mutated_tree)

    assert len(mast.locs) == 3

    # check that the lineno marked for mutation is changed, otherwise original ops should
    # still be present without modification
    loc: LocIndex
    for loc in mast.locs:
        if loc.lineno == lineno and loc.col_offset == 11:
            assert loc.op_type == mut_op
        else:
            assert loc.op_type in {ast.Eq, ast.Is, ast.In}  # based on compare_file fixture


def test_MutateAST_visit_if(if_file: Path, if_expected_locs: list[LocIndex]) -> None:
    """Test mutation for const: True, False, None."""
    tree: ast.Module = Genome(if_file).ast
    test_mutation: str = "If_True"

    testing_tree: ast.Module = deepcopy(tree)
    # change from If_Statement to If_True
    mutated_tree: Any = MutateAST(target_idx=if_expected_locs[0], mutation=test_mutation).visit(
        testing_tree
    )

    mast: MutateAST = MutateAST(readonly=True)
    mast.visit(mutated_tree)

    # constants will also be picked up, filter just to if_ operations
    if_locs: list[LocIndex] = [loc for loc in mast.locs if loc.ast_class == "If"]
    assert len(if_locs) == 4

    loc: LocIndex
    for loc in if_locs:
        # spot check on mutation from True to False
        if loc.lineno == 2 and loc.col_offset == 4:
            assert loc.op_type == test_mutation

        # spot check on not-mutated location still being None
        if loc.lineno == 13 and loc.col_offset == 4:
            assert loc.op_type == "If_False"


INDEX_SETS: Final[list[tuple[int, int, int, str]]] = [
    # idx order, lineno, col_offset, mutation to apply
    # change NumNeg to Pos and Zero
    (0, 2, 20, "Index_NumPos"),
    (0, 2, 20, "Index_NumZero"),
    # change NumZero to Neg and Pos
    (1, 3, 20, "Index_NumNeg"),
    (1, 3, 20, "Index_NumPos"),
    # chang NumPos to Neg and Zero
    (2, 4, 20, "Index_NumNeg"),
    (2, 4, 20, "Index_NumZero"),
]


def test_MutateAST_visit_const(const_file: Path, const_expected_locs: list[LocIndex]) -> None:
    """Test mutation for const: True, False, None."""
    tree: ast.Module = Genome(const_file).ast
    test_mutation: bool = False

    testing_tree: ast.Module = deepcopy(tree)
    mutated_tree: Any = MutateAST(target_idx=const_expected_locs[0], mutation=test_mutation).visit(
        testing_tree
    )

    mast: MutateAST = MutateAST(readonly=True)
    mast.visit(mutated_tree)

    # if statement is included with this file that will be picked up
    nc_locs: list[LocIndex] = [loc for loc in mast.locs if loc.ast_class == "Constant"]
    assert len(nc_locs) == 4

    loc: LocIndex
    for loc in nc_locs:
        # spot check on mutation from True to False
        if loc.lineno == 1 and loc.col_offset == 14:
            assert loc.op_type == test_mutation

        # spot check on not-mutated location still being None
        if loc.lineno == 7 and loc.col_offset == 22:
            assert loc.op_type is None


def test_MutateAST_visit_subscript(slice_file: Path, slice_expected_locs: list[LocIndex]) -> None:
    """Test Slice references within subscript."""
    tree: ast.Module = Genome(slice_file).ast
    mast: MutateAST = MutateAST(readonly=True)
    mast.visit(tree)
    assert len(mast.locs) == len(slice_expected_locs)

    test_mutation: str = "Slice_UNegToZero"

    mutated_tree: Any = MutateAST(target_idx=slice_expected_locs[2], mutation=test_mutation).visit(
        tree
    )

    mast.visit(mutated_tree)
    assert len(mast.locs) == len(slice_expected_locs)

    loc: LocIndex
    for loc in mast.locs:
        if loc.lineno == 5 and loc.col_offset == 15:
            assert loc.op_type == test_mutation

        # test one unmodified location
        if loc.lineno == 4 and loc.col_offset == 14:
            assert loc.op_type == "Slice_UnboundUpper"


@pytest.mark.parametrize(
    "source, expected",
    [
        ("x[:2]", {"Slice_UnboundLower"}),
        ("x[2:]", {"Slice_UnboundUpper"}),
        ("x[1:2]", set()),
        ("x[:]", set()),
        ("x[::2]", set()),
        ("x[2]", set()),
    ],
)
def test_only_slices_with_one_bound_are_targets(source: str, expected: set[str]) -> None:
    """There is nothing to swap if both bounds are set, or neither is."""
    mast: MutateAST = MutateAST(readonly=True)
    mast.visit(ast.parse(source))
    assert {loc.op_type for loc in mast.locs} == expected


def test_log_messages_are_only_built_when_printed(caplog: pytest.LogCaptureFixture) -> None:
    """The name of the source file is in every message, and formatting it takes time."""

    class SourceName(str):
        formatted: int = 0

        def __str__(self) -> str:
            self.formatted += 1
            return "source.py"

    tree: ast.Module = ast.parse("a += 1\nb = a + 1\nif a == 1 or a is None:\n    b = c[1:]\n")

    caplog.set_level(logging.INFO, logger="mutatest.transformers")
    quiet: SourceName = SourceName()
    MutateAST(readonly=True, src_file=quiet).visit(tree)
    assert quiet.formatted == 0
    assert not caplog.messages

    caplog.set_level(logging.DEBUG, logger="mutatest.transformers")
    MutateAST(readonly=True, src_file=SourceName()).visit(tree)
    assert "visit_BinOp: source.py: (2, 4): no mutations applied." in caplog.messages
