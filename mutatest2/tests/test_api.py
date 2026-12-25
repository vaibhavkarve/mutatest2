"""Tests for the API."""

import ast
import sys

import pytest
from coverage import CoverageData

from mutatest2.api import Genome, GenomeGroup, MutationException
from mutatest2.tests.conftest import write_cov_file
from mutatest2.transformers import LocIndex

####################################################################################################
# GENOME AND MUTANT
####################################################################################################


def test_genome_ast(binop_file, binop_expected_locs):
    """Test that the AST builds expected targets."""
    genome = Genome(source_file=binop_file)
    assert len(genome.targets) == 4
    assert genome.targets == binop_expected_locs


@pytest.mark.usefixtures("default_pycache")
def test_create_mutant_with_cache(binop_file, stdoutIO):
    """Change ast.Add to ast.Mult in a mutation including pycache changes."""
    genome = Genome(source_file=binop_file)

    # this target is the add_five() function, changing add to mult
    end_lineno = 10
    end_col_offset = 16

    target_idx = LocIndex(
        ast_class="BinOp",
        lineno=10,
        col_offset=11,
        op_type=ast.Add,
        end_lineno=end_lineno,
        end_col_offset=end_col_offset,
    )
    mutation_op = ast.Mult

    mutant = genome.mutate(target_idx, mutation_op, write_cache=True)

    # uses the redirection for stdout to capture the value from the final output of binop_file
    with stdoutIO() as s:
        exec(mutant.mutant_code)  # noqa: S102  # Okay to use in a test on known code.
        assert int(s.getvalue()) == 25

    tag = sys.implementation.cache_tag
    expected_cfile = binop_file.parent / "__pycache__" / f"{binop_file.stem}.{tag}.pyc"

    assert mutant.src_file == binop_file
    assert mutant.cfile == expected_cfile
    assert mutant.src_idx == target_idx


def test_filter_codes_ValueError():
    """Setting invalid filter codes on the Genome raises a ValueError."""
    with pytest.raises(ValueError):
        genome = Genome()
        genome.filter_codes = ("asdf",)


def test_targets_TypeError():
    """Targets with a NoneType source_file raises a TypeError."""
    with pytest.raises(TypeError):
        genome = Genome()
        _ = genome.targets


def test_covered_targets_source_file_TypeError():
    """Targets with a NoneType source_file raises a TypeError."""
    with pytest.raises(TypeError):
        genome = Genome()
        _ = genome.covered_targets


def test_covered_targets_coverage_file_TypeError(binop_file):
    """Targets with a NoneType coverage_file but valid source_file raises a TypeError."""
    with pytest.raises(TypeError):
        genome = Genome(binop_file)
        genome.coverage_file = None
        _ = genome.covered_targets


def test_mutate_MutationException(binop_file, mock_LocIdx):
    """Mutate with an invalid operation raises a mutation exception."""
    genome = Genome(binop_file)
    with pytest.raises(MutationException):
        _ = genome.mutate(target_idx=mock_LocIdx, mutation_op="badoperation", write_cache=False)


def test_mutate_TypeError_source_file(mock_LocIdx):
    """Mutate with a NoneType source_file property raises a TypeError."""
    genome = Genome()
    with pytest.raises(TypeError):
        _ = genome.mutate(target_idx=mock_LocIdx, mutation_op=ast.Div, write_cache=False)


def test_mutate_ValueError_target(binop_file, mock_LocIdx):
    """Mutate with a target_idx not in the targets raises a ValueError."""
    genome = Genome(binop_file)
    with pytest.raises(ValueError):
        _ = genome.mutate(target_idx=mock_LocIdx, mutation_op=ast.Div, write_cache=False)


@pytest.mark.coverage
@pytest.mark.parametrize("filter_codes", [set(), ("bn",)], ids=["Filter Empty Set", "Filter BinOp"])
def test_covered_targets(filter_codes, binop_file, mock_binop_coverage_file):
    """Mock coverage file sets lines 6 and 10 (not 15) to be covered."""
    genome = Genome(binop_file, coverage_file=mock_binop_coverage_file)
    genome.filter_codes = filter_codes

    assert len(genome.targets) == 4
    assert len(genome.covered_targets) == 3

    for ct in genome.covered_targets:
        assert ct.lineno in [6, 10]

    diff = list(genome.targets - genome.covered_targets)
    assert diff[0].lineno == 15


####################################################################################################
# GENOME GROUP
# These tests will naturally cover some Genome functionality
####################################################################################################


def test_init_GenomeGroup_from_flat_folder(tmp_path):
    """Test the only .py files are grabbed with GenomeGroup default initialization.
    This tests Genome as well.
    """
    test_files = [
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

    expected = ["first.py", "second.py", "third.py"]

    for tf in test_files:
        with open(tmp_path / tf, "w") as temp_py:
            temp_py.write("import this")

    ggrp = GenomeGroup(tmp_path)
    assert sorted([g.name for g in ggrp]) == sorted(expected)

    for v in ggrp.values():
        assert v.source_file is not None
        assert v.source_file.name in expected


def test_init_GenomeGroup_from_recursive_folder(tmp_path):
    """Ensure recursive glob search works for finding py files. This tests Genome as well."""
    f = tmp_path / "folder"
    f.mkdir()

    test_files = [
        tmp_path / "first.py",
        tmp_path / "second.py",
        tmp_path / "test_first.py",
        tmp_path / "test_second.py",
        tmp_path / "third_test.py",
        f / "third.py",
        f / "test_third.py",
    ]

    expected = ["first.py", "second.py", "third.py"]

    for tf in test_files:
        with open(tf, "w") as temp_py:
            temp_py.write("import this")

    ggrp = GenomeGroup(tmp_path)
    assert sorted([g.name for g in ggrp]) == sorted(expected)

    for v in ggrp.values():
        assert v.source_file is not None
        assert v.source_file.name in expected


def test_init_GenomeGroup_from_single_file(binop_file):
    """Initialize the GenomgGroup from a single file. This tests Genome as well."""
    ggrp = GenomeGroup(binop_file)
    assert len(ggrp.keys()) == 1
    assert next(iter(ggrp.keys())).resolve() == binop_file.resolve()


def test_init_GenomeGroup_raise_TypeError():
    """Initialization with an non-file non-dir raises a TypeError."""
    with pytest.raises(TypeError):
        _ = GenomeGroup("somethingrandom")


def test_GenomeGroup_folder_exception():
    """Invalid folders raise a type error."""
    with pytest.raises(TypeError):
        ggrp = GenomeGroup()
        ggrp.add_folder("somethingrandom")


@pytest.mark.parametrize("key", [1, "a", 2.2, True], ids=["int", "str", "float", "bool"])
def test_GenomeGroup_key_TypeError(key, binop_file):
    """Values that are not Path type keys raise a type error."""
    with pytest.raises(TypeError):
        ggrp = GenomeGroup()
        ggrp[key] = Genome(binop_file)


@pytest.mark.parametrize("value", [1, "a", 2.2, True], ids=["int", "str", "float", "bool"])
def test_GenomeGroup_value_TypeError(value, binop_file):
    """Non-Genome values raise a type error."""
    with pytest.raises(TypeError):
        ggrp = GenomeGroup()
        ggrp[binop_file] = value


def test_GenomeGroup_add_folder_with_exclusions(tmp_path):
    """Ensure excluded files are not used in the GenomeGroup add folder method."""
    f = tmp_path / "folder"
    f.mkdir()

    test_files = [
        tmp_path / "first.py",
        tmp_path / "second.py",
        tmp_path / "test_first.py",
        tmp_path / "test_second.py",
        tmp_path / "third_test.py",
        f / "third.py",
        f / "test_third.py",
    ]

    exclude = [(tmp_path / "second.py").resolve(), (f / "third.py").resolve()]
    expected = "first.py"

    # need at least on valid location operation to return a value for trees/targets
    for tf in test_files:
        with open(tf, "w") as temp_py:
            temp_py.write("x: int = 1 + 2")

    ggrp = GenomeGroup()
    ggrp.add_folder(tmp_path, exclude_files=exclude)

    assert len(ggrp) == 1
    assert next(iter(ggrp.keys())).name == expected


@pytest.mark.coverage
@pytest.mark.parametrize("filter_codes", [set(), ("bn",)], ids=["Filter Empty Set", "Filter BinOp"])
def test_GenomeGroup_covered_targets(filter_codes, binop_file, mock_binop_coverage_file):
    """Mock coverage file sets lines 6 and 10 (not 15) to be covered."""
    ggrp = GenomeGroup(binop_file)
    ggrp.set_coverage(mock_binop_coverage_file)
    ggrp.set_filter(filter_codes)

    assert len(ggrp.targets) == 4
    assert len(ggrp.covered_targets) == 3

    for ct in ggrp.covered_targets:
        assert ct.source_path == binop_file
        assert ct.loc_idx.lineno in [6, 10]

    diff = list(ggrp.targets - ggrp.covered_targets)
    assert diff[0].loc_idx.lineno == 15


def test_GenomeGroup_TypeError_source_file():
    """GenomeGroup raises a TypeError adding a Genome without a set source_file."""
    ggrp = GenomeGroup()
    with pytest.raises(TypeError):
        ggrp.add_genome(Genome())


def test_GenomeGroup_basic_properties(binop_file, boolop_file, compare_file):
    """Basic class property tests and dictionary manipulation."""
    ggrp = GenomeGroup(binop_file)
    ggrp.add_file(boolop_file)
    ggrp.add_file(compare_file)

    # test ValuesView is iterable view.
    for v in ggrp.values():
        assert isinstance(v, Genome)

    # test basic __iter__ property
    keys = [k for k in ggrp]
    assert len(keys) == 3

    # __repr__ is a string representation of the store
    assert isinstance(ggrp.__repr__(), str)

    # test basic .items() method, uses .pop() to activate __del__
    key_values = [(k, v) for k, v in ggrp.items()]
    for k, v in key_values:
        v2 = ggrp.pop(k)
        assert v2 == v


def test_results_are_kept_until_the_file_changes(binop_file, mock_binop_coverage_file):
    """The tree and the targets are computed once."""
    genome = Genome(binop_file, coverage_file=mock_binop_coverage_file)

    assert genome.ast is genome.ast
    assert genome.targets is genome.targets
    assert genome.covered_targets is genome.covered_targets

    tree = genome.ast
    genome.source_file = binop_file
    assert genome.ast is not tree


def test_missing_files_are_named_in_the_error(binop_file, mock_LocIdx):
    """The message says which property is not set."""
    with pytest.raises(TypeError, match="Source_file property"):
        _ = Genome().ast
    with pytest.raises(TypeError, match="Source_file property"):
        _ = Genome().covered_targets
    with pytest.raises(TypeError, match="Coverage_file property"):
        _ = Genome(binop_file, coverage_file=None).covered_targets
    with pytest.raises(TypeError, match="Source_file is set"):
        Genome().mutate(mock_LocIdx, ast.Div)
    with pytest.raises(TypeError, match="Genome source_file"):
        GenomeGroup().add_genome(Genome())


def test_write_cache_is_a_choice(tmp_path):
    """The mutant is written to disk only if asked."""
    source = tmp_path / "source.py"
    source.write_text("a = 1 + 2\n")
    genome = Genome(source)
    [target] = genome.targets

    mutant = genome.mutate(target, ast.Sub)
    assert not mutant.cfile.exists()

    mutant = genome.mutate(target, ast.Sub, write_cache=True)
    assert mutant.cfile.exists()


def test_mutants_match_the_targets_if_the_file_changes(tmp_path):
    """The source is read once. A later change to the file can't move the mutation elsewhere."""
    file = tmp_path / "source.py"
    file.write_text("a = 1 + 2\n")
    genome = Genome(file)
    [target] = genome.targets

    file.write_text("# A new first line.\na = 1 + 2\n")

    namespace = {}
    exec(genome.mutate(target, ast.Mult).mutant_code, namespace)
    assert namespace["a"] == 2


def test_new_source_file_replaces_the_old_source(tmp_path):
    first, second = tmp_path / "first.py", tmp_path / "second.py"
    first.write_text("a = 1 + 2\n")
    second.write_text("a = 1 - 2\n")
    genome = Genome(first)
    assert [t.op_type for t in genome.targets] == [ast.Add]
    genome.source_file = second
    assert [t.op_type for t in genome.targets] == [ast.Sub]


@pytest.mark.coverage
def test_GenomeGroup_reads_the_coverage_file_once(tmp_path, monkeypatch):
    """The file is a database, which takes longer to open than to search."""
    reads = []
    original = CoverageData.read

    def counted(self):
        reads.append(self)
        original(self)

    files = [tmp_path / f"file{i}.py" for i in range(3)]
    for file in files:
        file.write_text("a = 1 + 1\nb = 1 + 1\n")
    coverage_file = tmp_path / ".coverage"
    write_cov_file({str(file.resolve()): [1] for file in files}, str(coverage_file))

    ggrp = GenomeGroup(tmp_path)
    ggrp.set_coverage(coverage_file)
    monkeypatch.setattr(CoverageData, "read", counted)

    assert {(t.source_path, t.loc_idx.lineno) for t in ggrp.covered_targets} == {
        (file, 1) for file in files
    }
    assert len(reads) == 1


def test_GenomeGroup_covered_targets_needs_a_coverage_file(binop_file):
    ggrp = GenomeGroup(binop_file)
    ggrp[binop_file].coverage_file = None
    with pytest.raises(TypeError, match="Coverage_file"):
        _ = ggrp.covered_targets
