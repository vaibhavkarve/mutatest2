"""Tests for the API."""

import ast
import sys
from collections.abc import Callable
from contextlib import AbstractContextManager
from io import StringIO
from pathlib import Path
from typing import Any, TextIO

import pytest
from coverage import CoverageData

from mutatest2.api import Genome, GenomeGroup, GenomeGroupTarget, Mutant, MutationException
from mutatest2.tests.conftest import write_cov_file
from mutatest2.transformers import LocIndex

####################################################################################################
# GENOME AND MUTANT
####################################################################################################


def test_genome_ast(binop_file: Path, binop_expected_locs: set[LocIndex]) -> None:
    """Test that the AST builds expected targets."""
    genome: Genome = Genome(source_file=binop_file)
    assert len(genome.targets) == 4
    assert genome.targets == binop_expected_locs


@pytest.mark.usefixtures("default_pycache")
def test_create_mutant_with_cache(
    binop_file: Path, stdoutIO: Callable[..., AbstractContextManager[StringIO]]
) -> None:
    """Change ast.Add to ast.Mult in a mutation including pycache changes."""
    genome: Genome = Genome(source_file=binop_file)

    # this target is the add_five() function, changing add to mult
    end_lineno: int = 10
    end_col_offset: int = 16

    target_idx: LocIndex = LocIndex(
        ast_class="BinOp",
        lineno=10,
        col_offset=11,
        op_type=ast.Add,
        end_lineno=end_lineno,
        end_col_offset=end_col_offset,
    )
    mutation_op: type[ast.operator] = ast.Mult

    mutant: Mutant = genome.mutate(target_idx, mutation_op)

    # uses the redirection for stdout to capture the value from the final output of binop_file
    s: StringIO
    with stdoutIO() as s:
        exec(mutant.mutant_code)  # noqa: S102  # Okay to use in a test on known code.
        assert int(s.getvalue()) == 25

    tag: str = sys.implementation.cache_tag
    expected_cfile: Path = binop_file.parent / "__pycache__" / f"{binop_file.stem}.{tag}.pyc"

    assert mutant.src_file == binop_file
    assert mutant.cfile == expected_cfile
    assert mutant.src_idx == target_idx


def test_filter_codes_ValueError() -> None:
    """Setting invalid filter codes on the Genome raises a ValueError."""
    with pytest.raises(ValueError):
        genome: Genome = Genome()
        genome.filter_codes = ("asdf",)


def test_targets_TypeError() -> None:
    """Targets with a NoneType source_file raises a TypeError."""
    with pytest.raises(TypeError):
        genome: Genome = Genome()
        _: set[LocIndex] = genome.targets


def test_covered_targets_source_file_TypeError() -> None:
    """Targets with a NoneType source_file raises a TypeError."""
    with pytest.raises(TypeError):
        genome: Genome = Genome()
        _: set[LocIndex] = genome.covered_targets


def test_covered_targets_coverage_file_TypeError(binop_file: Path) -> None:
    """Targets with a NoneType coverage_file but valid source_file raises a TypeError."""
    with pytest.raises(TypeError):
        genome: Genome = Genome(binop_file)
        genome.coverage_file = None
        _: set[LocIndex] = genome.covered_targets


def test_mutate_MutationException(binop_file: Path, mock_LocIdx: LocIndex) -> None:
    """Mutate with an invalid operation raises a mutation exception."""
    genome: Genome = Genome(binop_file)
    with pytest.raises(MutationException):
        _: Mutant = genome.mutate(target_idx=mock_LocIdx, mutation_op="badoperation")


def test_mutate_TypeError_source_file(mock_LocIdx: LocIndex) -> None:
    """Mutate with a NoneType source_file property raises a TypeError."""
    genome: Genome = Genome()
    with pytest.raises(TypeError):
        _: Mutant = genome.mutate(target_idx=mock_LocIdx, mutation_op=ast.Div)


def test_mutate_ValueError_target(binop_file: Path, mock_LocIdx: LocIndex) -> None:
    """Mutate with a target_idx not in the targets raises a ValueError."""
    genome: Genome = Genome(binop_file)
    with pytest.raises(ValueError):
        _: Mutant = genome.mutate(target_idx=mock_LocIdx, mutation_op=ast.Div)


@pytest.mark.coverage
@pytest.mark.parametrize("filter_codes", [set(), ("bn",)], ids=["Filter Empty Set", "Filter BinOp"])
def test_covered_targets(
    filter_codes: set[str] | tuple[str, ...], binop_file: Path, mock_binop_coverage_file: Path
) -> None:
    """Mock coverage file sets lines 6 and 10 (not 15) to be covered."""
    genome: Genome = Genome(binop_file, coverage_file=mock_binop_coverage_file)
    genome.filter_codes = filter_codes

    assert len(genome.targets) == 4
    assert len(genome.covered_targets) == 3

    ct: LocIndex
    for ct in genome.covered_targets:
        assert ct.lineno in [6, 10]

    diff: list[LocIndex] = list(genome.targets - genome.covered_targets)
    assert diff[0].lineno == 15


####################################################################################################
# GENOME GROUP
# These tests will naturally cover some Genome functionality
####################################################################################################


def test_init_GenomeGroup_from_flat_folder(tmp_path: Path) -> None:
    """Test the only .py files are grabbed with GenomeGroup default initialization.
    This tests Genome as well.
    """
    test_files: list[str] = [
        "first.py",
        "second.py",
        "third.py",
        "test_first.py",
        "test_second.py",
        "third_test.py",
        "fourth_test.py",
        "first.pyc",
        "first.pyo",
        "first.pyi",
    ]

    expected: list[str] = ["first.py", "second.py", "third.py"]

    tf: str
    for tf in test_files:
        temp_py: TextIO
        with open(tmp_path / tf, "w") as temp_py:
            temp_py.write("import this")

    ggrp: GenomeGroup = GenomeGroup(tmp_path)
    assert sorted([g.name for g in ggrp]) == sorted(expected)

    v: Genome
    for v in ggrp.values():
        assert v.source_file is not None
        assert v.source_file.name in expected


def test_init_GenomeGroup_from_recursive_folder(tmp_path: Path) -> None:
    """Ensure recursive glob search works for finding py files. This tests Genome as well."""
    f: Path = tmp_path / "folder"
    f.mkdir()

    test_files: list[Path] = [
        tmp_path / "first.py",
        tmp_path / "second.py",
        tmp_path / "test_first.py",
        tmp_path / "test_second.py",
        tmp_path / "third_test.py",
        f / "third.py",
        f / "test_third.py",
    ]

    expected: list[str] = ["first.py", "second.py", "third.py"]

    tf: Path
    for tf in test_files:
        temp_py: TextIO
        with open(tf, "w") as temp_py:
            temp_py.write("import this")

    ggrp: GenomeGroup = GenomeGroup(tmp_path)
    assert sorted([g.name for g in ggrp]) == sorted(expected)

    v: Genome
    for v in ggrp.values():
        assert v.source_file is not None
        assert v.source_file.name in expected


def test_init_GenomeGroup_from_single_file(binop_file: Path) -> None:
    """Initialize the GenomgGroup from a single file. This tests Genome as well."""
    ggrp: GenomeGroup = GenomeGroup(binop_file)
    assert len(ggrp.keys()) == 1
    assert next(iter(ggrp.keys())).resolve() == binop_file.resolve()


def test_init_GenomeGroup_raise_TypeError() -> None:
    """Initialization with an non-file non-dir raises a TypeError."""
    with pytest.raises(TypeError):
        _: GenomeGroup = GenomeGroup("somethingrandom")


def test_GenomeGroup_folder_exception() -> None:
    """Invalid folders raise a type error."""
    with pytest.raises(TypeError):
        ggrp: GenomeGroup = GenomeGroup()
        ggrp.add_folder("somethingrandom")


@pytest.mark.parametrize("key", [1, "a", 2.2, True], ids=["int", "str", "float", "bool"])
def test_GenomeGroup_key_TypeError(key: Any, binop_file: Path) -> None:
    """Values that are not Path type keys raise a type error."""
    with pytest.raises(TypeError):
        ggrp: GenomeGroup = GenomeGroup()
        ggrp[key] = Genome(binop_file)


@pytest.mark.parametrize("value", [1, "a", 2.2, True], ids=["int", "str", "float", "bool"])
def test_GenomeGroup_value_TypeError(value: Any, binop_file: Path) -> None:
    """Non-Genome values raise a type error."""
    with pytest.raises(TypeError):
        ggrp: GenomeGroup = GenomeGroup()
        ggrp[binop_file] = value


def test_GenomeGroup_add_folder_with_exclusions(tmp_path: Path) -> None:
    """Ensure excluded files are not used in the GenomeGroup add folder method."""
    f: Path = tmp_path / "folder"
    f.mkdir()

    test_files: list[Path] = [
        tmp_path / "first.py",
        tmp_path / "second.py",
        tmp_path / "test_first.py",
        tmp_path / "test_second.py",
        tmp_path / "third_test.py",
        f / "third.py",
        f / "test_third.py",
    ]

    exclude: list[Path] = [(tmp_path / "second.py").resolve(), (f / "third.py").resolve()]
    expected: str = "first.py"

    # need at least on valid location operation to return a value for trees/targets
    tf: Path
    for tf in test_files:
        temp_py: TextIO
        with open(tf, "w") as temp_py:
            temp_py.write("x: int = 1 + 2")

    ggrp: GenomeGroup = GenomeGroup()
    ggrp.add_folder(tmp_path, exclude_files=exclude)

    assert len(ggrp) == 1
    assert next(iter(ggrp.keys())).name == expected


def test_test_code_and_excluded_folders_are_skipped(tmp_path: Path) -> None:
    """A folder named tests only counts inside the source folder, which may be in one itself."""
    source: Path = tmp_path / "tests" / "package"
    names: list[str] = [
        "a.py",
        "conftest.py",
        "contest.py",
        "tests.py",
        "tests/helpers.py",
        "sub/test/helpers.py",
        "sub/latest/b.py",
        "legacy/c.py",
        "legacy/deep/d.py",
        "legacy_2/e.py",
    ]
    name: str
    for name in names:
        (source / name).parent.mkdir(parents=True, exist_ok=True)
        (source / name).write_text("x = 1 + 2\n")

    def found(**options: Any) -> set[str]:
        group: GenomeGroup = GenomeGroup()
        group.add_folder(source, **options)
        return {path.relative_to(source).as_posix() for path in group}

    code: set[str] = {"a.py", "contest.py", "tests.py", "sub/latest/b.py", "legacy_2/e.py"}
    assert found() == code | {"legacy/c.py", "legacy/deep/d.py"}
    assert found(exclude_files=[source / "legacy"]) == code
    assert found(ignore_test_files=False) == set(names)


@pytest.mark.coverage
@pytest.mark.parametrize("filter_codes", [set(), ("bn",)], ids=["Filter Empty Set", "Filter BinOp"])
def test_GenomeGroup_covered_targets(
    filter_codes: set[str] | tuple[str, ...], binop_file: Path, mock_binop_coverage_file: Path
) -> None:
    """Mock coverage file sets lines 6 and 10 (not 15) to be covered."""
    ggrp: GenomeGroup = GenomeGroup(binop_file)
    ggrp.set_coverage(mock_binop_coverage_file)
    ggrp.set_filter(filter_codes)

    assert len(ggrp.targets) == 4
    assert len(ggrp.covered_targets) == 3

    ct: GenomeGroupTarget
    for ct in ggrp.covered_targets:
        assert ct.source_path == binop_file
        assert ct.loc_idx.lineno in [6, 10]

    diff: list[GenomeGroupTarget] = list(ggrp.targets - ggrp.covered_targets)
    assert diff[0].loc_idx.lineno == 15


def test_GenomeGroup_TypeError_source_file() -> None:
    """GenomeGroup raises a TypeError adding a Genome without a set source_file."""
    ggrp: GenomeGroup = GenomeGroup()
    with pytest.raises(TypeError):
        ggrp.add_genome(Genome())


def test_GenomeGroup_basic_properties(
    binop_file: Path, boolop_file: Path, compare_file: Path
) -> None:
    """Basic class property tests and dictionary manipulation."""
    ggrp: GenomeGroup = GenomeGroup(binop_file)
    ggrp.add_file(boolop_file)
    ggrp.add_file(compare_file)

    # test ValuesView is iterable view.
    v: Genome
    for v in ggrp.values():
        assert isinstance(v, Genome)

    # test basic __iter__ property
    keys: list[Path] = [k for k in ggrp]
    assert len(keys) == 3

    # __repr__ is a string representation of the store
    assert isinstance(ggrp.__repr__(), str)

    # test basic .items() method, uses .pop() to activate __del__
    key_values: list[tuple[Path, Genome]] = [(k, v) for k, v in ggrp.items()]
    k: Path
    for k, v in key_values:
        v2: Genome = ggrp.pop(k)
        assert v2 == v


def test_results_are_kept_until_the_file_changes(
    binop_file: Path, mock_binop_coverage_file: Path
) -> None:
    """The tree and the targets are computed once."""
    genome: Genome = Genome(binop_file, coverage_file=mock_binop_coverage_file)

    assert genome.ast is genome.ast
    assert genome.targets is genome.targets
    assert genome.covered_targets is genome.covered_targets

    tree: ast.Module = genome.ast
    genome.source_file = binop_file
    assert genome.ast is not tree


def test_missing_files_are_named_in_the_error(binop_file: Path, mock_LocIdx: LocIndex) -> None:
    """The message says which property is not set."""
    with pytest.raises(TypeError, match="Source_file property"):
        _: object = Genome().ast
    with pytest.raises(TypeError, match="Source_file property"):
        _ = Genome().covered_targets
    with pytest.raises(TypeError, match="Coverage_file property"):
        _ = Genome(binop_file, coverage_file=None).covered_targets
    with pytest.raises(TypeError, match="Source_file is set"):
        Genome().mutate(mock_LocIdx, ast.Div)
    with pytest.raises(TypeError, match="Genome source_file"):
        GenomeGroup().add_genome(Genome())


def test_mutate_writes_nothing(tmp_path: Path) -> None:
    """A mutant is only written by a trial, into a folder of its own."""
    source: Path = tmp_path / "source.py"
    source.write_text("a = 1 + 2\n")
    genome: Genome = Genome(source)
    target: LocIndex
    [target] = genome.targets

    mutant: Mutant = genome.mutate(target, ast.Sub)
    assert not mutant.cfile.exists()


def test_mutants_match_the_targets_if_the_file_changes(tmp_path: Path) -> None:
    """The source is read once. A later change to the file can't move the mutation elsewhere."""
    file: Path = tmp_path / "source.py"
    file.write_text("a = 1 + 2\n")
    genome: Genome = Genome(file)
    target: LocIndex
    [target] = genome.targets

    file.write_text("# A new first line.\na = 1 + 2\n")

    namespace: dict[str, Any] = {}
    exec(genome.mutate(target, ast.Mult).mutant_code, namespace)
    assert namespace["a"] == 2


def test_new_source_file_replaces_the_old_source(tmp_path: Path) -> None:
    first: Path
    second: Path
    first, second = tmp_path / "first.py", tmp_path / "second.py"
    first.write_text("a = 1 + 2\n")
    second.write_text("a = 1 - 2\n")
    genome: Genome = Genome(first)
    assert [t.op_type for t in genome.targets] == [ast.Add]
    genome.source_file = second
    assert [t.op_type for t in genome.targets] == [ast.Sub]


@pytest.mark.coverage
def test_GenomeGroup_reads_the_coverage_file_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The file is a database, which takes longer to open than to search."""
    reads: list[CoverageData] = []
    original: Callable[[CoverageData], None] = CoverageData.read

    def counted(self: CoverageData) -> None:
        reads.append(self)
        original(self)

    files: list[Path] = [tmp_path / f"file{i}.py" for i in range(3)]
    file: Path
    for file in files:
        file.write_text("a = 1 + 1\nb = 1 + 1\n")
    coverage_file: Path = tmp_path / ".coverage"
    write_cov_file({str(file.resolve()): [1] for file in files}, str(coverage_file))

    ggrp: GenomeGroup = GenomeGroup(tmp_path)
    ggrp.set_coverage(coverage_file)
    monkeypatch.setattr(CoverageData, "read", counted)

    assert {(t.source_path, t.loc_idx.lineno) for t in ggrp.covered_targets} == {
        (file, 1) for file in files
    }
    assert len(reads) == 1


def test_GenomeGroup_covered_targets_needs_a_coverage_file(binop_file: Path) -> None:
    ggrp: GenomeGroup = GenomeGroup(binop_file)
    ggrp[binop_file].coverage_file = None
    with pytest.raises(TypeError, match="Coverage_file"):
        _: set[GenomeGroupTarget] = ggrp.covered_targets


def test_covered_targets_follow_the_filter_and_the_source_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Only the coverage is cached, so a change of the other properties always counts."""
    monkeypatch.chdir(tmp_path)
    first: Path = tmp_path / "first.py"
    second: Path = tmp_path / "second.py"
    first.write_text("a = 1 + 2\nb = 1 < 2\n")
    second.write_text("a = 1 - 2\n")
    data: CoverageData = CoverageData(basename=".coverage")
    data.add_lines({str(first.resolve()): [1, 2], str(second.resolve()): [1]})
    data.write()

    genome: Genome = Genome(first, filter_codes=["cp"])
    assert {target.ast_class for target in genome.covered_targets} == {"Compare"}
    genome.filter_codes = {"bn"}
    assert {target.ast_class for target in genome.covered_targets} == {"BinOp"}
    genome.filter_codes = set()
    assert genome.covered_targets == genome.targets

    genome.source_file = second
    assert {target.op_type for target in genome.covered_targets} == {ast.Sub}


def test_covered_targets_need_a_source_file() -> None:
    genome: Genome = Genome()
    with pytest.raises(TypeError, match="Source_file property"):
        genome.covered_targets  # noqa: B018


@pytest.mark.skipif(sys.platform == "win32", reason="Windows has other permissions.")
@pytest.mark.parametrize("mode", [0o644, 0o444])
def test_cache_of_a_mutant_has_the_permissions_of_the_source(mode: int, tmp_path: Path) -> None:
    """The owner can also write it."""
    source: Path = tmp_path / "source.py"
    source.write_text("a = 1 + 2\n")
    source.chmod(mode)
    genome: Genome = Genome(source)
    target: LocIndex
    [target] = genome.targets

    assert genome.mutate(target, ast.Mult).mode & 0o777 == 0o644


@pytest.mark.parametrize(
    "named, possible",
    [("==->>=", True), ("==->!=", True)],
    ids=["also likely equivalent", "another"],
)
def test_named_and_likely_equivalent_mutants_add_up(
    named: str, possible: bool, tmp_path: Path
) -> None:
    old: str
    new: str
    old, new = named.split("->")
    source: Path = tmp_path / "source.py"
    source.write_text(f"len(a) == b  # pragma: no mutate[{old} -> {new}]\n")
    genome: Genome = Genome(source)
    genome.skip_likely_equivalent = True
    target: LocIndex
    [target] = genome.targets

    assert {ast.GtE, ast.Eq if new == "!=" else ast.NotEq} - genome.ignored_mutations[target]
    assert ast.GtE in genome.ignored_mutations[target]
