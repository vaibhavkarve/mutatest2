"""High level objects for interacting with ``mutatest2``.

The primary objects include:

1. The ``Genome``
2. The ``GenomeGroup``
3. The ``Mutant``

``Genomes`` are representations of a Python source code file. This includes a representation of
the Abstract Syntax Tree (AST) and the locations within the AST that could be mutated. The
locations are accessed by the ``targets`` and ``covered_targets`` properties of the ``Genome``,
the latter being available if a coverage file is set for the ``Genome``.
Locations are represented as ``LocIndex`` objects from ``mutatest2.transformers`` which may be
referenced as specific points of mutation.

``Mutants`` are created from ``Genome.mutate()`` for a specific ``LocIndex`` in the ``Genome``
targets. A ``mutant`` is an immutable named-tuple with all of the attributes necessary to mutate
the appropriate ``__pycache__`` file with the ``write_cache()`` method.

Collections of ``Genomes`` can be managed through a ``GenomeGroup``. The ``GenomeGroup`` provides
methods for setting global filters, coverage files, and producing targets of ``LocIndex`` objects
across the collection of ``Genomes``. This is a useful representation when dealing with a folder
of multiple source files.
"""

import ast
import importlib.machinery
import itertools
import logging
from collections.abc import (
    ItemsView,
    Iterable,
    Iterator,
    KeysView,
    Mapping,
    MutableMapping,
    ValuesView,
)
from pathlib import Path
from typing import (
    Any,
    NamedTuple,
)

from mutatest2 import cache, pragmas
from mutatest2.filters import CategoryCodeFilter, CoverageFilter
from mutatest2.transformers import CATEGORIES, LocIndex, MutateAST

LOGGER: logging.Logger = logging.getLogger(__name__)


class MutationException(Exception):
    """Mutation Exception type specifically for mismatches in mutation operations."""


class Mutant(NamedTuple):
    """Mutant definition.

    Mutants are created through the Genome at specific targets using the mutate method.
    Mutants are immutable and can be written to disk in the ``__pycache__``.

    You can create ``Mutants`` using ``Genome.mutate``, and then ``write_cache`` to apply to
    the ``__pycache__``.
    """

    mutant_code: Any
    src_file: Path
    cfile: Path
    loader: Any
    source_stats: Mapping[str, Any]
    mode: int
    src_idx: LocIndex
    mutation: Any

    def write_cache(self) -> None:
        """Create the cache file for the mutant on disk in ``__pycache__``.

        Existing target cache files are removed to ensure clean overwrites.

        Reference: https://github.com/python/cpython/blob/master/Lib/py_compile.py#L157

        Returns:
            None, creates the cache file on disk.
        """
        cache.check_cache_invalidation_mode()

        cache.remove_existing_cache_files(self.src_file)

        cache.create_cache_dirs(self.cfile)

        LOGGER.debug("Writing mutant cache file: %s", self.cfile)
        cache.write_cache_file(
            self.cfile,
            self.mutant_code,
            mtime=self.source_stats["mtime"],
            size=self.source_stats["size"],
            mode=self.mode,
        )


class Genome:
    """The Genome class describes the source file to be mutated.

    The class describes a single .py file and has properties for the abstract syntax tree (AST)
    and the viable mutation targets. You can initialize without any arguments. If the
    ``source_file`` is changed the ast and targets properties will be recalculated for that file.

    Locations in the Genome may be mutated and written to the ``__pycache__`` using the mutate
    method.
    """

    def __init__(
        self,
        source_file: str | Path | None = None,
        coverage_file: str | Path | None = Path(".coverage"),
        filter_codes: Iterable[str] | None = None,
    ) -> None:
        """Initialize the Genome.

        There are internal properties prefixed with an underscore used for the lazy evaluation
        of the AST and mutation targets.

        Args:
            source_file: an optional source file path
            coverage_file: coverage file for filtering covered lines,
                default value is set to ".coverage".
            filter_codes: 2-letter category codes to filter returned targets
        """
        # Properties with an underscore prefix are used for local caching and are not designed
        # to be modified directly.
        # Related to source files, AST, targets
        self._source_file: Path | None = None
        self._source: bytes | None = None
        self._ast: ast.Module | None = None
        self._targets: set[LocIndex] | None = None
        self._marked_targets: set[LocIndex] = set()

        # Related to coverage filtering
        self._coverage_file: Path | None = None
        self._covered_targets: set[LocIndex] | None = None

        # Related to category code filtering, not cached but uses a setter for valid value checks
        self._filter_codes: set[str] = set()

        # Initialize set values using properties
        # These may be set later and clear the cached values in the setters
        self.source_file = Path(source_file) if source_file else None
        self.coverage_file = Path(coverage_file) if coverage_file else None
        self.filter_codes: set[str] = set(filter_codes) if filter_codes else set()

    ################################################################################################
    # CATEGORY FILTER CODES PROPERTIES
    ################################################################################################

    @property
    def filter_codes(self) -> set[str]:
        """Filter codes applied to targets and covered targets."""
        return self._filter_codes

    @filter_codes.setter
    def filter_codes(self, value: Iterable[str]) -> None:
        """Setter for filter codes. These are always applied when set on the Genome.

        Set this to an empty set to remove all category code filters from returned targets.

        Args:
            value: a set of 2-letter codes, use a set of a single code if needed.

        Returns:
            None

        Raises:
            ValueError: if the 2-letter codes in value are not supported by the transformer.
        """
        valid_codes: set[str]
        value, valid_codes = set(value), set(CATEGORIES.values())
        if not value.issubset(valid_codes):
            raise ValueError(
                f"Invalid category codes: {value - valid_codes}.\nValid codes: {CATEGORIES}"
            )
        self._filter_codes = value

    ################################################################################################
    # SOURCE FILE PROPERTIES
    ################################################################################################

    @property
    def source_file(self) -> Path | None:
        """The source .py file represented by this Genome.

        Returns:
            The ``source_file`` path.
        """
        return self._source_file

    @source_file.setter
    def source_file(self, value: str | Path | None) -> None:
        """Setter for the source_file that clears the AST and targets for recalculation."""
        self._source_file = Path(value) if value else None
        self._source = None
        self._ast = None
        self._targets = None
        self._covered_targets = None

    def _parse(self) -> ast.Module:
        """Parse the source into a new tree, which the caller is free to change.

        The source is read only once, so every tree matches the targets even if the file changes.

        Returns:
            A new AST for the source file.

        Raises:
            TypeError: if ``source_file`` is not set.
        """
        if self._source is None:
            if not self.source_file:
                raise TypeError("Source_file property is set to NoneType.")
            self._source = self.source_file.read_bytes()
        return ast.parse(self._source)

    @property
    def ast(self) -> ast.Module:
        """Abstract Syntax Tree (AST) representation of the source_file.

        This is cached locally and updated if the source_file is changed.

        Returns:
            Parsed AST for the source file.

        Raises:
            TypeError: if ``source_file`` is not set.
        """
        if self._ast is None:
            self._ast = self._parse()
        return self._ast

    @property
    def targets(self) -> set[LocIndex]:
        """Viable mutation targets within the AST of the ``source_file``.

        This is cached locally and updated if the source_file is changed. Filtering is not
        cached and applies any time the ``filter_codes`` are changed.

        Returns:
             The set of the location index objects from the transformer that could be
             potential mutation targets.
        """
        return CategoryCodeFilter(codes=self.filter_codes).filter(self._all_targets())

    def _all_targets(self) -> set[LocIndex]:
        """Find the mutation targets of all categories, whatever the ``filter_codes`` are.

        Returns:
            The set that is cached, which must not be changed.
        """
        if self._targets is None:
            ro_mast: MutateAST = MutateAST(
                target_idx=None, mutation=None, readonly=True, src_file=self.source_file
            )
            ro_mast.visit(self.ast)
            lines: set[int] = pragmas.marked_lines(self._source or b"")
            self._marked_targets = {loc for loc in ro_mast.locs if loc.lineno in lines}
            self._targets = ro_mast.locs - self._marked_targets

        return self._targets

    @property
    def marked_targets(self) -> set[LocIndex]:
        """Locations that are left out of the targets, because a comment marks their lines.

        See ``mutatest2.pragmas`` for the comments. The ``filter_codes`` apply.

        Returns:
            The locations that would be targets without the comments.
        """
        self._all_targets()
        return CategoryCodeFilter(codes=self.filter_codes).filter(self._marked_targets)

    ################################################################################################
    # COVERAGE FILTER PROPERTIES
    ################################################################################################

    @property
    def coverage_file(self) -> Path | None:
        """The .coverage file to use for filtering targets."""
        return self._coverage_file

    @coverage_file.setter
    def coverage_file(self, value: str | Path | None) -> None:
        """Setter for ``coverage_file``, clears the cached ``covered_targets``."""
        self._coverage_file = Path(value) if value else None
        self._covered_targets = None

    @property
    def covered_targets(self) -> set[LocIndex]:
        """Targets that are marked as covered based on the ``coverage_file``.

        This is cached locally and updated if the source_file or the coverage_file is changed.
        Filtering is not cached and applies any time the filter_codes are changed.

        Returns:
            The targets that are covered.

        Raises:
            TypeError: if the ``source_file`` or ``coverage_file`` is not set for the Genome.
        """
        if not self.coverage_file:
            raise TypeError("Coverage_file property is set to NoneType.")

        return self._covered_targets_from(CoverageFilter(coverage_file=self.coverage_file))

    def _covered_targets_from(self, coverage_filter: CoverageFilter) -> set[LocIndex]:
        """Find the covered targets with a filter that other Genomes may use as well.

        A filter reads its coverage file only once, so sharing it saves reading the file again.

        Args:
            coverage_filter: a filter for the ``coverage_file`` of this Genome

        Returns:
            The targets that are covered.

        Raises:
            TypeError: if the ``source_file`` is not set for the Genome.
        """
        if not self.source_file:
            raise TypeError("Source_file property is set to NoneType.")

        if self._covered_targets is None:
            self._covered_targets = coverage_filter.filter(self._all_targets(), self.source_file)

        return CategoryCodeFilter(codes=self.filter_codes).filter(self._covered_targets)

    ################################################################################################
    # MUTATION METHODS
    ################################################################################################

    def mutate(self, target_idx: LocIndex, mutation_op: Any, write_cache: bool = False) -> Mutant:
        """Create a mutant from a single LocIndex that is in the Genome.

        Mutation_op must be a valid mutation for the target_idx operation code type.
        Optionally, use write_cache to write the mutant to ``__pycache__`` based on the detected
        location at the time of creation. The Genome AST is unmodified by mutate.

        Args:
            target_idx: the target location index (member of .targets)
            mutation_op: the mutation operation to use
            write_cache: optional flag to write to ``__pycache__``

        Returns:
            The mutant definition

        Raises:
            MutationException: if ``mutation_op`` is not a valid mutation for the location index.
            TypeError: if the source_file property is not set on the Genome.
            ValueError: if the target_idx is not a member of Genome targets.
        """
        op_code: str = CATEGORIES[target_idx.ast_class]
        valid_mutations: set[Any] = CategoryCodeFilter(codes=(op_code,)).valid_mutations

        if mutation_op not in valid_mutations:
            raise MutationException(
                f"{mutation_op} is not a member of mutation category {op_code}.\n"
                f"Valid mutations for {op_code}: {valid_mutations}."
            )

        if not self.source_file:
            raise TypeError("Source_file is set to NoneType")

        if target_idx not in self.targets:
            raise ValueError(f"{target_idx} is not in the Genome targets.")

        mutant_ast: Any = MutateAST(
            target_idx=target_idx, mutation=mutation_op, src_file=self.source_file, readonly=False
        ).visit(
            self._parse()  # a new tree, because the visit changes it; parsing beats copying
        )

        # generate cache file pyc machinery for writing the __pycache__ file
        loader: Any = importlib.machinery.SourceFileLoader("<py_compile>", str(self.source_file))

        # create the cache files with the mutated AST
        mutant: Mutant = Mutant(
            mutant_code=compile(mutant_ast, str(self.source_file), "exec"),
            src_file=Path(self.source_file),
            cfile=Path(cache.get_cache_file_loc(self.source_file)),
            loader=loader,
            source_stats=loader.path_stats(str(self.source_file)),
            # The same permissions as the source, as Python does, but always writable for the owner.
            mode=self.source_file.stat().st_mode | 0o200,
            src_idx=target_idx,
            mutation=mutation_op,
        )

        if write_cache:
            mutant.write_cache()

        return mutant


class GenomeGroupTarget(NamedTuple):
    """Container for targets returned from GenomeGroup to associated source path to LocIdx."""

    source_path: Path
    loc_idx: LocIndex


def is_test_code(path: Path) -> bool:
    """Tell from its name whether a file belongs to the tests.

    Args:
        path: the path of the file, relative to the folder with the source code

    Returns:
        True for ``conftest.py``, for names that start with ``test_`` or end with ``_test``, and for
        all files in a folder named ``test`` or ``tests``.
    """
    return (
        path.stem == "conftest"
        or path.stem.startswith("test_")
        or path.stem.endswith("_test")
        or not {"test", "tests"}.isdisjoint(path.parts[:-1])
    )


class GenomeGroup(MutableMapping[Path, Genome]):
    """The GenomeGroup: a MutableMapping of Genomes for operations on the group."""

    def __init__(self, source_location: str | Path | None = None) -> None:
        """Initialize the GenomeGroup.

        GenomeGroup is a MutableMapping collection of Genomes with defined ``source_file``
        locations. You can use it to apply standard filters or coverage files across the group and
        get all mutation targets for the group. Folders and files can be added through methods.

        Args:
            source_location: an optional folder for initialization using the default settings
                of no file exclusions except 'test' files. For more flexibility, initialize
                the class and then use the ``.add_folder()`` method directly.
        """
        # internal mapping for Genomes, not designed for direct modification, use class properties
        self._store: dict[Path, Genome] = {}

        if source_location is not None:
            source_location = Path(source_location)

            if source_location.is_dir():
                self.add_folder(source_location)

            elif source_location.is_file():
                self.add_file(source_location)

            else:
                raise TypeError(f"{source_location} is not a folder or file.")

    def __setitem__(self, key: Path, value: Genome) -> None:
        """Setter for GenomeGroup, enforces Path keys and Genome values.

        Args:
            key: key for the mapping, must be a path
            value: the genome

        Returns:
            None
        """
        if not isinstance(key, Path):
            raise TypeError("Only Path keys are supported.")

        if not isinstance(value, Genome):
            raise TypeError("Only Genome values are supported.")

        self._store[key] = value

    def __getitem__(self, key: Path) -> Genome:
        """Getter for keys from the mapping store."""
        return self._store[key]

    def __delitem__(self, key: Path) -> None:
        """Delete a key from the mapping store."""
        del self._store[key]

    def __iter__(self) -> Iterator[Path]:
        """Iterate over the mapping store keys."""
        return iter(self._store)

    def __len__(self) -> int:
        """Count of keys in the mapping store."""
        return len(self._store)

    def __repr__(self) -> str:
        """Base mapping store repr."""
        return self._store.__repr__()

    def items(self) -> ItemsView[Path, Genome]:
        """ItemsView for the mapping store."""
        return self._store.items()

    def keys(self) -> KeysView[Path]:
        """KeysView of the mapping store."""
        return self._store.keys()

    def values(self) -> ValuesView[Genome]:
        """ValuesView of the mapping store."""
        return self._store.values()

    def add_genome(self, genome: Genome) -> None:
        """Add a Genome to the GenomeGroup. Genomes must have a defined ``source_file``.

        Args:
            genome: the ``Genome`` to add

        Returns:
            None

        Raises:
            TypeError: if the ``Genome.source_file`` is not set.
        """
        if genome.source_file is None:
            raise TypeError("Genome source_file is set to NoneType.")
        self.__setitem__(genome.source_file, genome)

    def add_file(
        self,
        source_file: str | Path,
        coverage_file: str | Path | None = Path(".coverage"),
    ) -> None:
        """Add a ``.py`` source file to the group as a new Genome.

        The Genome is created automatically.

        Args:
            source_file: the source file to add with Genome creation
            coverage_file: an optional coverage file to set on the Genome, defaults to ".coverage".

        Returns:
            None
        """
        self.add_genome(Genome(source_file=source_file, coverage_file=coverage_file))

    def add_folder(
        self,
        source_folder: str | Path,
        exclude_files: Iterable[str | Path] | None = None,
        ignore_test_files: bool = True,
    ) -> None:
        """Add a folder (recursively) to the GenomeGroup for all ``.py`` files.

        Args:
            source_folder: the folder to recursively search
            exclude_files: optional iterable of files and folders in the source_folder to skip
            ignore_test_files: optional flag, default to true, to ignore test code, see
                ``is_test_code``.

        Returns:
            None, adds all files as Genomes to the group.

        Raises:
            TypeError: if ``source_folder`` is not a folder.
        """
        source_folder = Path(source_folder)
        excluded: set[Path] = {Path(e).resolve() for e in exclude_files or []}

        if not source_folder.is_dir():
            raise TypeError(f"{source_folder} is not a directory.")

        fn: Path
        for fn in source_folder.rglob("*.py"):
            if ignore_test_files and is_test_code(fn.relative_to(source_folder)):
                LOGGER.info("%s is skipped because it looks like test code.", fn)
            elif excluded.isdisjoint([fn.resolve(), *fn.resolve().parents]):
                self.add_file(fn)

    def set_filter(self, filter_codes: Iterable[str]) -> None:
        """Set the filter codes for all Genomes in the group.

        Args:
            filter_codes: iterable of 2-letter codes to set on all Genomes in the group.

        Returns:
            None
        """
        v: Genome
        for v in self.values():
            v.filter_codes = set(filter_codes)

    def set_coverage(self, coverage_file: str | Path) -> None:
        """Set a common coverage file for all Genomes in the group.

        Args:
            coverage_file: the coverage file to set.

        Returns:
            None
        """
        v: Genome
        for v in self.values():
            v.coverage_file = Path(coverage_file)

    @property
    def targets(self) -> set[GenomeGroupTarget]:
        """All mutation targets in the group.

        They are tuples of ``source_file`` and location indices in a single set.

        Returns:
            Set of tuples of ``source_file`` and location index for all targets in the group.
            These are ``GenomeGroupTargets`` to make attribute access easier.
        """
        targets: set[tuple[Path, LocIndex]] = set()
        k: Path
        v: Genome
        for k, v in self.items():
            targets.update(set(itertools.product([k], v.targets)))
        return {GenomeGroupTarget(*t) for t in targets}

    @property
    def covered_targets(self) -> set[GenomeGroupTarget]:
        """All mutation targets in the group that are covered.

        They are tuples of ``source_file`` and location indices in a single set.

        Returns:
            Set of tuples of ``source_file`` and location index for all covered targets in the
            group. These are ``GenomeGroupTargets`` to make attribute access easier.

        Raises:
            TypeError: if the ``coverage_file`` is not set for one of the Genomes.
        """
        # The Genomes usually have the same coverage file. Each filter reads its file only once.
        filters: dict[Path, CoverageFilter] = {}
        covered_targets: set[GenomeGroupTarget] = set()

        path: Path
        genome: Genome
        for path, genome in self.items():
            if not genome.coverage_file:
                raise TypeError("Coverage_file property is set to NoneType.")

            if genome.coverage_file not in filters:
                filters[genome.coverage_file] = CoverageFilter(genome.coverage_file)

            covered: set[LocIndex] = genome._covered_targets_from(filters[genome.coverage_file])
            covered_targets.update(GenomeGroupTarget(path, loc_idx) for loc_idx in covered)

        return covered_targets
