"""Tests for the transformers module.

These tests rely heavily on fixtures defined in conftest.py.
"""

import ast
import logging
import sys
from copy import deepcopy
from pathlib import Path
from typing import Any, Final

import pytest
from coverage import CoverageData

from mutatest2.api import Genome
from mutatest2.transformers import (
    FEWER_COMPARISONS,
    LocIndex,
    MutateAST,
    as_code,
    get_mutations_for_target,
    likely_equivalent,
    mutated_line,
)

NEEDS_312: pytest.MarkDecorator = pytest.mark.skipif(
    sys.version_info < (3, 12), reason="New syntax in Python 3.12."
)
TEST_BINOPS: Final[set[type]] = {
    ast.Add,
    ast.Sub,
    ast.Div,
    ast.Mult,
    ast.Pow,
    ast.Mod,
    ast.FloorDiv,
}


@pytest.mark.parametrize("test_op", TEST_BINOPS)
def test_get_mutations_for_target(test_op: type) -> None:
    """Ensure the expected set is returned for binops"""
    mock_loc_idx: LocIndex = LocIndex(ast_class="BinOp", lineno=10, col_offset=11, op_type=test_op)

    expected: set[type] = TEST_BINOPS.copy()
    expected.remove(test_op)

    result: set[Any] = get_mutations_for_target(mock_loc_idx)
    assert result == expected


@pytest.mark.parametrize("value, mutation", [(True, False), (False, True), (None, True)])
def test_constants_get_the_opposite_truth_value(value: bool | None, mutation: bool) -> None:
    mast: MutateAST = MutateAST(readonly=True)
    mast.visit(ast.parse(f"a = {value}"))
    target: LocIndex
    [target] = mast.locs
    assert get_mutations_for_target(target) == {mutation}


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
        ("x[2]", {"Index_NumPos"}),
    ],
)
def test_only_slices_with_one_bound_are_targets(source: str, expected: set[str]) -> None:
    """There is nothing to swap if both bounds are set, or neither is. An index is not a slice."""
    mast: MutateAST = MutateAST(readonly=True)
    mast.visit(ast.parse(source))
    assert {loc.op_type for loc in mast.locs} == expected


@pytest.mark.parametrize(
    "index, op_type, mutants",
    [
        ("0", "Index_NumZero", {"1", "-1"}),
        ("1", "Index_NumPos", {"0", "-1"}),
        ("7", "Index_NumPos", {"0", "-1"}),
        ("-1", "Index_NumNeg", {"0", "1"}),
        ("-7", "Index_NumNeg", {"0", "1"}),
    ],
)
def test_index_is_mutated(index: str, op_type: str, mutants: set[str]) -> None:
    """Only the index changes, wherever the subscript is."""
    source: str = "a[i][{}] = b"
    mast: MutateAST = MutateAST(readonly=True)
    mast.visit(ast.parse(source.format(index)))
    target: LocIndex
    [target] = mast.locs
    assert target == LocIndex("Index", 1, 5, op_type, 1, 5 + len(index))

    results: set[str] = {
        ast.unparse(
            MutateAST(target_idx=target, mutation=mutation).visit(ast.parse(source.format(index)))
        )
        for mutation in get_mutations_for_target(target)
    }
    assert results == {source.format(mutant) for mutant in mutants}


@pytest.mark.parametrize("index", ["i", "'a'", "1.5", "-i", "-1.5", "-0", "+1", "~1", "1, 2"])
def test_other_subscripts_are_not_index_targets(index: str) -> None:
    mast: MutateAST = MutateAST(readonly=True)
    mast.visit(ast.parse(f"a[{index}]"))
    assert mast.locs == set()


@pytest.mark.parametrize(
    "code",
    [
        "logging.info('%s', a + b)",
        "LOGGER.debug(a + b)",
        "log.warning('a', exc_info=True)",
        "self._logger.log(a + b, 'c')",
        "app_log.error(a and b)",
        "logging.getLogger(__name__).info(a + b)",
        "get_logger().info(a + b)",
        "logger.opt(lazy=True).trace(a + b)",
        "if a > b:\n    logger.info(c)",
        "if a > b:\n    logger.info(c)\nelif b:\n    logger.info(d)\nelse:\n    logger.info(e)",
        "if len(a) > 1 and log.isEnabledFor(10):\n    log.info(c)",
    ],
)
def test_logging_is_not_mutated(code: str) -> None:
    mast: MutateAST = MutateAST(readonly=True)
    mast.visit(ast.parse(code))
    assert mast.locs == set()


@pytest.mark.parametrize(
    "code, categories",
    [
        ("math.log(a + b)", {"BinOp"}),
        ("catalog.info(a + b)", {"BinOp"}),
        ("log(a + b)", {"BinOp"}),
        ("logger.append(a + b)", {"BinOp"}),
        ("get()(a + b)", {"BinOp"}),
        ("a.get().info(a + b)", {"BinOp"}),
        ("a[b].info(a + b)", {"BinOp"}),
        ("if a > b:\n    logger.info(c)\n    d()", {"If", "Compare"}),
        ("if a > b:\n    d = 1", {"If", "Compare"}),
        ("if a > b:\n    logger.info(c)\nelse:\n    d()", {"If", "Compare"}),
        ("if a:\n    logger.info(c)\nelif b:\n    d()", {"If"}),
        ("if save(a + b):\n    logger.info(c)", {"If", "BinOp"}),
        ("if a.save():\n    logger.info(c)", {"If"}),
        ("if (a := b):\n    logger.info(c)", {"If"}),
        ("if abs(a) > 1:\n    logger.info(c)", {"If", "Compare"}),
        ("if len(save()) > 1:\n    logger.info(c)", {"If", "Compare"}),
    ],
)
def test_other_code_near_logging_is_mutated(code: str, categories: set[str]) -> None:
    mast: MutateAST = MutateAST(readonly=True)
    mast.visit(ast.parse(code))
    assert {loc.ast_class for loc in mast.locs} == categories


@pytest.mark.parametrize(
    "condition, body_runs",
    [
        ("TYPE_CHECKING", False),
        ("typing.TYPE_CHECKING", False),
        ("not TYPE_CHECKING", True),
        ("__name__ == '__main__'", True),
        ("'__main__' == __name__", True),
        ("__name__ != '__main__'", True),
    ],
)
def test_guards_are_not_mutated(condition: str, body_runs: bool) -> None:
    source: str = f"if {condition}:\n    a = 1 + 2\nelse:\n    b = 1 + 2"
    tree: ast.Module = ast.parse(source)
    mast: MutateAST = MutateAST(readonly=True)
    mast.visit(tree)
    assert {(loc.ast_class, loc.lineno) for loc in mast.locs} == (
        {("BinOp", 2), ("BinOp", 4)} if body_runs else {("BinOp", 4)}
    )
    assert ast.unparse(tree) == source

    target: LocIndex
    for target in mast.locs:
        mutant: ast.AST = MutateAST(target_idx=target, mutation=ast.Sub).visit(ast.parse(source))
        lines: list[str] = source.split("\n")
        lines[target.lineno - 1] = lines[target.lineno - 1].replace("+", "-")
        assert ast.unparse(mutant) == "\n".join(lines)


@pytest.mark.parametrize(
    "condition",
    [
        "CHECKING",
        "typing.CHECKING",
        "typing.X_CHECKING",
        "not a",
        "a == '__main__'",
        "__name__ == 'a'",
        "__name__ == __main__ == a",
        "__name__ < '__main__'",
        "-TYPE_CHECKING",
        "TYPE_CHECKING or a",
    ],
)
def test_similar_conditions_are_mutated(condition: str) -> None:
    mast: MutateAST = MutateAST(readonly=True)
    mast.visit(ast.parse(f"if {condition}:\n    a = 1 + 2"))
    assert {"If", "BinOp"} <= {loc.ast_class for loc in mast.locs}


def test_true_as_an_index_is_a_constant() -> None:
    """``True`` is a whole number in Python, but it has a category of its own."""
    mast: MutateAST = MutateAST(readonly=True)
    mast.visit(ast.parse("a[True]"))
    assert {loc.ast_class for loc in mast.locs} == {"Constant"}


def test_log_messages_are_only_built_when_printed(caplog: pytest.LogCaptureFixture) -> None:
    """The name of the source file is in every message, and formatting it takes time."""

    class SourceName(str):
        formatted: int = 0

        def __str__(self) -> str:
            self.formatted += 1
            return "source.py"

    tree: ast.Module = ast.parse("a += 1\nb = a + 1\nif a == 1 or a is None:\n    b = c[1:]\n")

    caplog.set_level(logging.INFO, logger="mutatest2.transformers")
    quiet: SourceName = SourceName()
    MutateAST(readonly=True, src_file=quiet).visit(tree)
    assert quiet.formatted == 0
    assert not caplog.messages

    caplog.set_level(logging.DEBUG, logger="mutatest2.transformers")
    MutateAST(readonly=True, src_file=SourceName()).visit(tree)
    assert "visit_BinOp: source.py: (2, 4): no mutations applied." in caplog.messages


@pytest.mark.parametrize(
    "source",
    [
        "def f(a: int | None, *args: int | None, b: x[1:] = 0, **kwargs: int | None): pass",
        "def f() -> int | None: pass",
        "async def f(a: int | None) -> None: pass",
        "x: int | None",
        "class A:\n    x: int | None = 1",
        pytest.param("type A = int | None", marks=NEEDS_312),
        pytest.param("def f[T: int | None](): pass", marks=NEEDS_312),
    ],
)
def test_type_hints_are_not_mutated(source: str) -> None:
    mast: MutateAST = MutateAST(readonly=True)
    mast.visit(ast.parse(source))
    assert mast.locs == set()


@pytest.mark.parametrize("prefix", ["", "async "])
def test_code_next_to_type_hints_is_mutated(prefix: str) -> None:
    """Defaults, decorators, bodies and assigned values are ordinary code."""
    source: str = f"""
@decorator(1 + 1)
{prefix}def f(a: int | None = 1 + 1) -> int | None:
    b: int | None = 1 + 1
    c[1 + 1]: int | None = 1
"""
    tree: ast.Module = ast.parse(source)
    mast: MutateAST = MutateAST(readonly=True)
    mast.visit(tree)
    assert sorted((loc.lineno, loc.op_type) for loc in mast.locs) == [
        (line, ast.Add) for line in [2, 3, 4, 5]
    ]
    assert ast.dump(tree) == ast.dump(ast.parse(source))


@pytest.mark.parametrize("name", ["TypeAlias", "TypeVar"])
def test_nodes_of_newer_syntax_are_returned_unchanged(name: str) -> None:
    """These nodes only exist from Python 3.12, so older versions can't parse an example."""
    node: ast.Module = ast.parse("int | None")
    mast: MutateAST = MutateAST(readonly=True)
    assert getattr(mast, f"visit_{name}")(node) is node
    assert mast.locs == set()


@pytest.mark.parametrize(
    "code, categories",
    [
        ('assert a, f"{b + c}"', []),
        ('assert a < b, f"{b + c}"', ["Compare"]),
        ("assert a or b", ["BoolOp"]),
        ('raise ValueError(f"{a + b}", key=c or d)', []),
        ("raise errors[a + b](c or d)", ["BinOp"]),
        ("raise errors[0]", ["Index"]),
        ("raise error from (a or b)", ["BoolOp"]),
        ("raise", []),
    ],
)
def test_the_text_of_errors_is_not_mutated(code: str, categories: list[str]) -> None:
    mast: MutateAST = MutateAST(readonly=True)
    mast.visit(ast.parse(code))
    assert sorted(loc.ast_class for loc in mast.locs) == categories


@pytest.mark.parametrize(
    "code, mutated",
    [
        ("def f(a: int | None = None): pass", 0),
        ("def f(a: Optional[Path] = None, /): pass", 0),
        ("def f(*, a: 'int | None' = None): pass", 0),
        ("a: str | None = None", 0),
        ("def f(a=None): pass", 1),
        ("def f(a: bool | None = None): pass", 1),
        ("def f(a: typing.Any = None): pass", 1),
        ("def f(a: object = None): pass", 1),
        ("def f(a: Literal[True] | None = None): pass", 1),
        ("def f(a: Optional['bool'] = None): pass", 1),
        ("def f(a: Optional['int'] = None): pass", 0),
        ("def f(a: 'not a type(' = None): pass", 1),
        ("a: Final = None", 1),
        ("a: int | None = True", 1),
        ("a: int", 0),
        ("def f(a: int = 1, b: int | None = None, c: bool = True, *, d, e: int = 2): pass", 1),
        ("def f(a: int | None = None, b=None, *, c: int | None = None, d=False): pass", 2),
        ("lambda a, b=None: a", 1),
    ],
)
def test_none_is_mutated_only_if_the_type_hint_has_room_for_bool(code: str, mutated: int) -> None:
    mast: MutateAST = MutateAST(readonly=True)
    mast.visit(ast.parse(code))
    assert len(mast.locs) == mutated


@pytest.mark.parametrize(
    "code, mutated",
    [
        ('"a" + b', 0),
        ("b + b'a'", 0),
        ('a % f"{b}"', 0),
        ("[a] * 3", 0),
        ("a + [b for b in c]", 0),
        ('a += "b"', 0),
        ("a += [b]", 0),
        ("a + 1", 1),
        ("a += 1", 1),
        ("a * (b, c)", 1),
        ('("a" + b) == c', 1),
    ],
)
def test_arithmetic_on_text_and_lists_is_not_mutated(code: str, mutated: int) -> None:
    mast: MutateAST = MutateAST(readonly=True)
    mast.visit(ast.parse(code))
    assert len(mast.locs) == mutated


@pytest.mark.parametrize("original", [ast.Lt, ast.LtE, ast.Gt, ast.GtE, ast.Eq, ast.NotEq])
def test_fewer_comparisons_are_two_of_all(original: type) -> None:
    target: LocIndex = LocIndex("Compare", 1, 0, original)
    fewer: frozenset[type] = FEWER_COMPARISONS[original]
    assert len(fewer) == 2
    assert fewer < get_mutations_for_target(target)


@pytest.mark.parametrize(
    "source, mutation, expected",
    [
        ("x = a + b  # sum", ast.Sub, "x = a - b  # sum"),
        ("y = c - a * b", ast.Add, "y = c - (a + b)"),
        ("é = (a * b) * c", ast.Add, None),
        ("if a:  # why\n    pass", "If_True", "if True:  # why"),
        ("if (a\n        + 0):\n    pass", "If_False", "if False:"),
        ("x = items[2]", "Index_NumZero", "x = items[0]"),
        ("x = items[2:]", "Slice_UnboundLower", "x = items[:2]"),
        ("x += 1", "AugAssign_Sub", "x -= 1"),
        ("x = True", False, "x = False"),
        ("x = (a +\n     b)", ast.Sub, "a - b"),
        ('x = f"{a + b}"', ast.Sub, None),
    ],
)
def test_mutated_line(source: str, mutation: Any, expected: str | None) -> None:
    mast: MutateAST = MutateAST(readonly=True)
    mast.visit(ast.parse(source))
    location: LocIndex = max(
        (loc for loc in mast.locs if mutation in get_mutations_for_target(loc)),
        key=lambda loc: loc.col_offset,
    )

    line: str | None = mutated_line(source.encode(), location, mutation)

    if expected is not None:
        assert line == expected
    else:
        # Whatever it looks like, it must be a mutation of the sum or the product.
        assert line is not None
        assert "+" in line or "-" in line


def test_mutated_line_of_a_location_that_is_gone() -> None:
    assert mutated_line(b"x = 1", LocIndex("BinOp", 1, 4, ast.Add, 1, 9), ast.Sub) is None


def test_mutated_line_that_can_not_be_rewritten_in_place() -> None:
    """An f-string such as ``f"{a + b = }"`` also holds the text of the expression."""
    source: bytes = b'x = f"{a + b = }"'
    mast: MutateAST = MutateAST(readonly=True)
    mast.visit(ast.parse(source))
    location: LocIndex
    [location] = mast.locs

    assert mutated_line(source, location, ast.Sub) == "a - b"


@pytest.mark.parametrize(
    "pattern",
    ["1 + 2j", "-1 - 2j", "{1 + 2j: _}", "[1 + 2j, *_]", "Point(x=1 + 2j)", "1 + 2j | 3"],
)
def test_complex_numbers_in_patterns_are_not_mutated(pattern: str) -> None:
    source: str = f"match value:\n    case {pattern}:\n        x = a + b\n"
    mast: MutateAST = MutateAST(readonly=True)

    mast.visit(ast.parse(source))

    # Only the code of the case is.
    assert [location.lineno for location in mast.locs] == [3]


def test_patterns_within_a_mapping_are_visited() -> None:
    """The keys are left alone, but the guard and the code below are not."""
    source: str = "match value:\n    case {1 + 2j: [_, *_]} if a and b:\n        pass\n"
    mast: MutateAST = MutateAST(readonly=True)

    mast.visit(ast.parse(source))

    assert [location.ast_class for location in mast.locs] == ["BoolOp"]


@pytest.mark.parametrize(
    "source, left_out",
    [
        ("zip(a, b, strict=True)", {"False"}),
        ("@dataclasses.dataclass(slots=False, frozen=True)\nclass A: pass", {"True"}),
        ("zip(a, b, strict=flag)", set()),
        ("other(strict=True)", set()),
        ("len(a) == len(b)", {">="}),
        ("n == len(b)", {">="}),
        ("len(a) == 0", {"<="}),
        ("0 == len(a)", {">="}),
        ("len(a) != 0", {">"}),
        ("len(a) > 0", {"!="}),
        ("len(a) <= 0", {"=="}),
        ("len(a) >= 0", set()),
        ("len(a) < b", set()),
        ("a == 0", set()),
        ("len(a) == 1", {">="}),
        ("0 < len(a)", {"!="}),
        ("max(a) == 0", set()),
        ("abs(a) == b", set()),
        ("zip(a, b, xyz=True)", set()),
        ("len(a) == b == 0", {">="}),
        ("len(a) > b == c", set()),
    ],
)
def test_likely_equivalent(source: str, left_out: set[str]) -> None:
    found: dict[Any, set[Any]] = likely_equivalent(ast.parse(source))

    assert {as_code(mutation) for mutations in found.values() for mutation in mutations} == left_out


def test_genome_without_likely_equivalent_mutants(tmp_path: Path) -> None:
    source: Path = tmp_path / "source.py"
    source.write_text(
        "a = zip(b, c, strict=True)\n"
        "d = len(e) == 0\n"
        "f = len(g) == 0  # pragma: no mutate[== -> !=, == -> <, == -> >, == -> >=]\n"
        "h = i < j\n"
    )
    genome: Genome = Genome(source, coverage_file=None)
    assert {target.lineno for target in genome.targets} == {1, 2, 3, 4}
    assert not genome.skip_likely_equivalent
    genome.coverage_file = tmp_path / ".coverage"
    data: CoverageData = CoverageData(str(genome.coverage_file))
    data.add_lines({str(source.resolve()): [1, 2, 3, 4]})
    data.write()
    assert len(genome.covered_targets) == len(genome.targets)

    genome.skip_likely_equivalent = True
    assert genome.covered_targets == genome.targets

    targets: dict[int, LocIndex] = {target.lineno: target for target in genome.targets}
    assert set(targets) == {2, 4}
    assert genome.ignored_mutations == {targets[2]: {ast.LtE}}


def test_nothing_changes_without_a_mutation() -> None:
    tree: ast.Module = ast.parse("a = 1 + 2\n")
    reader: MutateAST = MutateAST(readonly=True)
    reader.visit(tree)
    target: LocIndex
    [target] = reader.locs

    changer: MutateAST = MutateAST(target_idx=target)
    changer.visit(tree)

    assert changer.replaced is None


def test_first_operator_of_a_chain_is_the_location() -> None:
    reader: MutateAST = MutateAST(readonly=True)
    reader.visit(ast.parse("a < b == c\n"))
    assert [target.op_type for target in reader.locs] == [ast.Lt]


def test_the_rest_of_a_line_with_a_subscript_stays_as_it_is() -> None:
    source: bytes = b"y = (x)[1:]  # why\n"
    reader: MutateAST = MutateAST(readonly=True)
    reader.visit(ast.parse(source))
    target: LocIndex
    [target] = reader.locs

    assert mutated_line(source, target, "Slice_Unbounded") == "y = (x)[:]  # why"
