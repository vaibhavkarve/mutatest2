"""Filters for the sets of location indices that ``Genomes`` return.

Filters operate on the ``LocIndex`` objects returned by ``Genomes`` using ``targets`` or
``covered_targets``. There are two main filters:

1. ``CoverageFilter``
2. ``CategoryCodeFilter``

The ``CoverageFilter`` is used to create the ``covered_targets`` returned by the ``Genome``.
The ``CategoryCodeFilter`` is used to restrict the returned sets of ``LocIndex`` objects to
specific types of mutations e.g., only ``BinOp``, only ``Compare``, or a combination of multiple
mutation categories.

Both of these filters are implemented in ``Genome`` and ``GenomeGroup`` for basic usage in
filtering by category code or covered lines.
"""

import ast
import itertools
import logging
from abc import ABC, abstractmethod
from collections.abc import Iterable, ValuesView
from pathlib import Path
from types import CodeType
from typing import Any

from coverage.data import CoverageData

from mutatest2 import transformers
from mutatest2.transformers import CATEGORIES, LocIndex

LOGGER: logging.Logger = logging.getLogger(__name__)

####################################################################################################
# ABSTRACT BASE CLASS
####################################################################################################


class Filter(ABC):
    """Abstract Base Class for filters, interface should include a filter method."""

    @abstractmethod
    def filter(self, loc_idxs: set[LocIndex], invert: bool = False) -> set[LocIndex]:
        """General filter method that should return a location index set.

        A filter should take a set of location indices (``loc_idxs``) and return
        the filtered set of location indices. The invert kwarg is set as a reversible filter e.g.,
        to specify NOT for the filtering effect.

        Other args or kwargs may be required so this is not a hard-enforced signature.
        """
        raise NotImplementedError


####################################################################################################
# FILTER IMPLEMENTATIONS
####################################################################################################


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


class CoverageFilter(Filter):
    """Filter for covered lines to be applied to mutation targets in Genome."""

    def __init__(self, coverage_file: str | Path = Path(".coverage")) -> None:
        """Initialize the filter.

        Args:
            coverage_file: an optional coverage file, a default ".coverage" is used.
        """
        self._coverage_file: Path = Path(coverage_file)
        self._coverage_data: CoverageData | None = None

    @property
    def coverage_file(self) -> Path:
        """Property accessor for ``_coverage_file`` set at initialization.

        Returns:
            The coverage file path.
        """
        return self._coverage_file

    @coverage_file.setter
    def coverage_file(self, value: str | Path) -> None:
        """Setter for the coverage file, clears local cache of CoverageData.

        Args:
             value: The path to the coverage file

        Returns:
            None
        """
        self._coverage_file = Path(value)
        self._coverage_data = None

    @property
    def coverage_data(self) -> CoverageData:
        """Read the coverage file for lines and arcs data.

        This is cached locally and updated if the coverage_file is changed.

        Returns:
             A CoverageData object based on the ``coverage_file``.

        Raises:
            FileNotFoundError: if coverage_file does not exist.
        """
        if not self.coverage_file.exists():
            raise FileNotFoundError(
                f"{self.coverage_file.resolve()} does not exist. "
                "Set the coverage_file property to a valid file."
            )

        if self._coverage_data is None:
            self._coverage_data = CoverageData(basename=str(self.coverage_file.resolve()))
            self._coverage_data.read()

        return self._coverage_data

    def filter(  # type: ignore
        self,
        loc_idxs: set[LocIndex],
        source_file: str | Path,
        invert: bool = False,
        resolve_source: bool = True,
    ) -> set[LocIndex]:
        """Filter based on coverage measured file.

        This adds the source_file argument to the filter abstract method because the coverage
        file holds multiple measured-files, and the ``LocIndex`` object does not have a source
        file attribute. The choice is that the coverage file can be set and read once for the
        class instance, and any valid measured file can be used in the filter.

        Args:
            loc_idxs: location index set of targets
            source_file: source file that is measured by the coverage file
            invert: flag for inverted filter using NOT
            resolve_source: flag for using resolved source_file vs. direct str, default True.
                This exists mostly for testing purposes to access mocked entries in the
                fake coverage files.

        Returns:
            Filtered set of location index set
        """
        measured_file: str = (
            str(Path(source_file).resolve()) if resolve_source else str(source_file)
        )

        covered_lines: set[int] = set(self.coverage_data.lines(measured_file) or [])
        if covered_lines and Path(source_file).is_file():
            line: int
            others: set[int]
            for line, others in lines_that_stand_for_others(Path(source_file).read_bytes()).items():
                if others & covered_lines:
                    covered_lines.add(line)

        if invert:
            return {loc for loc in loc_idxs if loc.lineno not in covered_lines}
        return {loc for loc in loc_idxs if loc.lineno in covered_lines}


class CategoryCodeFilter(Filter):
    """Filter by mutation category code."""

    def __init__(self, codes: Iterable[str] | None = None) -> None:
        """Initialize the filter.

        Args:
            codes: An optional iterable of two-letter category codes for filtering.
                Optional to set at initialization of the class, can be set through properties.
                The codes property must be set prior to filtering.
                Only codes that are valid categories are added, others are discarded.
                Make sure you set appropriately as an iterable for single string values e.g.,
                ``codes=("bn",)``; otherwise, the codes property will set as empty.
        """
        # managed by class properties, no direct setters
        self._valid_categories: dict[str, str] = CATEGORIES  # defined in transformers.py
        self._codes: set[str] = set()

        # initialize through properties
        self.codes = set(codes) if codes else set()

    @property
    def valid_categories(self) -> dict[str, str]:
        """All valid categories with descriptive name and 2 letter code.

        Returns:
            The categories defined in transformers.
        """
        return self._valid_categories

    @property
    def valid_codes(self) -> ValuesView[str]:
        """All valid 2 letter codes.

        Returns:
            View of the values of ``valid_categories``.
        """
        return self._valid_categories.values()

    @property
    def codes(self) -> set[str]:
        """Getter for the codes set for filtering purposes.

        Returns:
            Set of 2 letter codes used in filtering.
        """
        return self._codes

    @codes.setter
    def codes(self, value: Iterable[str]) -> None:
        """Set the codes to a new value (full replacement of the set).

        Only codes that are valid categories are added, all others are discarded.

        Args:
            value: the set of 2-letter codes.

        Returns:
            None
        """
        self._codes = {v for v in value if v in self.valid_codes}

    @property
    def valid_mutations(self) -> set[Any]:
        """Valid mutations for the set of category codes.

        Returns:
            Set of valid mutations for the codes, types will vary
        """
        # unpack iterable of sets of compatible operations defined in transformers
        return set(
            itertools.chain.from_iterable(
                op.operations
                for op in transformers.get_compatible_operation_sets()
                if op.category in self.codes
            )
        )

    def add_code(self, code: str) -> None:
        """Add a single 2-letter code to the codes set for the class.

        Args:
            code: a valid 2 letter code

        Returns:
            None

        Raises:
            ValueError: if an invalid code is passed.
        """
        if code not in self.valid_codes:
            raise ValueError(f"{code} is not an allowed code.")
        self._codes.add(code)

    def discard_code(self, code: str) -> None:
        """Discard a 2-letter code from the codes set.

        This uses the built-in ``set.discard()`` so that a KeyError is not raised if the code
        does not exist in the set already.

        Args:
            code: the 2-letter code to discard

        Returns:
            None
        """
        self._codes.discard(code)

    def filter(self, loc_idxs: set[LocIndex], invert: bool = False) -> set[LocIndex]:
        """Filter a set of location indices based on the set codes.

        If the codes property is an empty set, the ``loc_idxs`` is returned unmodified.

        Args:
            loc_idxs: the set of location indices to filter.
            invert: flag for inverted filtering using NOT

        Returns:
            Set of location indices with the filter applied.
        """
        if not self.codes:
            return loc_idxs

        # The property builds a new set each time, so read it once and not for every location.
        valid_mutations: set[Any] = self.valid_mutations

        if invert:
            return {loc for loc in loc_idxs if loc.op_type not in valid_mutations}

        return {loc for loc in loc_idxs if loc.op_type in valid_mutations}
