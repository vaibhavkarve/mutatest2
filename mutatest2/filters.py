"""Filters for the sets of location indices that ``Genomes`` return.

The filters are functions on the ``LocIndex`` objects that a ``Genome`` finds:

1. ``filter_by_coverage`` keeps the locations on lines that ran. It gives the ``covered_targets``.
2. ``filter_by_codes`` keeps the locations of some categories, such as only ``BinOp``.

``Genome`` and ``GenomeGroup`` use them to filter by category code or covered lines.
"""

import ast
import itertools
import logging
from collections.abc import Iterable
from pathlib import Path
from types import CodeType
from typing import Any

from coverage.data import CoverageData

from mutatest2 import transformers
from mutatest2.transformers import CATEGORIES, LocIndex

LOGGER: logging.Logger = logging.getLogger(__name__)


def lines_with_code(code: CodeType) -> set[int]:
    """Find the lines that Python can report as run.

    Args:
        code: the compiled source

    Returns:
        The numbers of the lines, also of the functions and classes inside.
    """
    lines: set[int] = {line for _, _, line in code.co_lines() if line}
    constant: object
    for constant in code.co_consts:
        if isinstance(constant, CodeType):
            lines |= lines_with_code(constant)
    return lines


def lines_that_stand_for_others(source: bytes) -> dict[int, set[int]]:
    """Find the lines that Python never reports as run, although their code runs.

    Python may turn constants on several lines into one, such as those of a tuple. Then it only
    reports a line of the expression or the statement around them.

    Args:
        source: the source code

    Returns:
        For each of these lines, the lines to look at instead: those of the smallest expression
        around it, or else of the statement, that has any. A line with code of its own is left out,
        because it's not covered if Python doesn't report it.
    """
    tree: ast.Module = ast.parse(source)
    with_code: set[int] = lines_with_code(compile(tree, "<source>", "exec"))
    found: dict[int, set[int]] = {}

    def visit(node: ast.AST, around: set[int]) -> None:
        if isinstance(node, ast.expr | ast.stmt):
            last: int = node.end_lineno or node.lineno
            own: set[int] = with_code.intersection(range(node.lineno, last + 1))
            # A statement doesn't run just because the one around it does.
            around = own if own or not isinstance(node, ast.expr) else around
            if node.lineno not in with_code and around:
                found[node.lineno] = around
        child: ast.AST
        for child in ast.iter_child_nodes(node):
            visit(child, around)

    visit(tree, set())
    return found


def read_coverage(coverage_file: str | Path = Path(".coverage")) -> CoverageData:
    """Read a coverage file.

    Args:
        coverage_file: the file that coverage wrote

    Returns:
        What it says about the lines and arcs that ran

    Raises:
        FileNotFoundError: if coverage_file does not exist.
    """
    path: Path = Path(coverage_file)
    if not path.exists():
        raise FileNotFoundError(f"{path.resolve()} does not exist.")

    data: CoverageData = CoverageData(basename=str(path.resolve()))
    data.read()
    return data


def filter_by_coverage(
    loc_idxs: set[LocIndex], source_file: str | Path, coverage_data: CoverageData
) -> set[LocIndex]:
    """Keep the locations on lines of a file that ran.

    Args:
        loc_idxs: location index set of targets
        source_file: the file that the locations are in
        coverage_data: what ``read_coverage`` returns

    Returns:
        The covered locations
    """
    measured_file: str = str(Path(source_file).resolve())
    covered_lines: set[int] = set(coverage_data.lines(measured_file) or [])
    if covered_lines and Path(source_file).is_file():
        line: int
        others: set[int]
        for line, others in lines_that_stand_for_others(Path(source_file).read_bytes()).items():
            if others & covered_lines:
                covered_lines.add(line)

    return {loc for loc in loc_idxs if loc.lineno in covered_lines}


def mutations_for_codes(codes: Iterable[str]) -> set[Any]:
    """Find the mutations of some categories.

    Args:
        codes: two-letter category codes. Others are ignored.

    Returns:
        The mutations, whose types vary
    """
    wanted: set[str] = set(codes)
    return set(
        itertools.chain.from_iterable(
            op.operations
            for op in transformers.get_compatible_operation_sets()
            if op.category in wanted
        )
    )


def filter_by_codes(loc_idxs: set[LocIndex], codes: Iterable[str]) -> set[LocIndex]:
    """Keep the locations of some categories.

    Args:
        loc_idxs: the set of location indices to filter
        codes: two-letter category codes. Others are ignored.

    Returns:
        The locations of those categories, or all of them if there is no valid code
    """
    wanted: set[str] = set(codes) & set(CATEGORIES.values())
    if not wanted:
        return loc_idxs

    # Building the set is slow, so do it once and not for every location.
    mutations: set[Any] = mutations_for_codes(wanted)
    return {loc for loc in loc_idxs if loc.op_type in mutations}
