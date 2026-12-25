"""Properties that hold for the mutants of any module, not only the examples in the other tests."""

import ast
import tempfile
import warnings
from pathlib import Path
from typing import Any

import hypothesis.strategies as st
from hypothesis import given, settings

from mutatest2.api import Genome
from mutatest2.filters import CategoryCodeFilter
from mutatest2.tests.strategies import MODULES
from mutatest2.transformers import CATEGORIES, LocIndex, MutateAST, get_mutations_for_target

# Each example mutates every target of a module, so run fewer of them than usual.
fewer_examples: settings = settings(
    max_examples=max(10, settings().max_examples // 2), deadline=None
)


def targets_of(tree: ast.AST) -> set[LocIndex]:
    """The mutation targets of a tree."""
    visitor: MutateAST = MutateAST(readonly=True)
    visitor.visit(tree)
    return visitor.locs


def mutate(source: str, target: LocIndex, mutation: object) -> ast.Module:
    """Apply one mutation to a fresh tree of the source."""
    mutant: Any = MutateAST(target_idx=target, mutation=mutation).visit(ast.parse(source))
    assert isinstance(mutant, ast.Module)
    return mutant


@given(MODULES)
def test_reading_targets_does_not_change_the_tree(source: str) -> None:
    tree: ast.Module = ast.parse(source)
    before: str = ast.dump(tree, include_attributes=True)
    targets_of(tree)
    assert ast.dump(tree, include_attributes=True) == before


@given(MODULES)
@fewer_examples
def test_every_mutant_is_valid_and_different(source: str) -> None:
    """Property:
    1. Every mutation of every target gives code that compiles.
    2. The mutant is not the same program as the original.
    """
    original: str = ast.dump(ast.parse(source))

    target: LocIndex
    for target in targets_of(ast.parse(source)):
        mutations: set[Any] = get_mutations_for_target(target)
        assert mutations
        assert target.op_type not in mutations

        mutation: Any
        for mutation in mutations:
            mutant: ast.Module = mutate(source, target, mutation)
            with warnings.catch_warnings():
                # Python warns about code such as `1[a]`, which is valid all the same.
                warnings.simplefilter("ignore", SyntaxWarning)
                compile(mutant, "mutant.py", "exec")
            assert ast.dump(mutant) != original


@given(MODULES)
def test_genome_mutate_leaves_the_source_and_the_genome_alone(source: str) -> None:
    folder: str
    with tempfile.TemporaryDirectory() as folder:
        file: Path = Path(folder) / "module.py"
        file.write_text(source)
        genome: Genome = Genome(source_file=file, coverage_file=None)
        tree: str = ast.dump(genome.ast)

        target: LocIndex
        for target in sorted(genome.targets, key=str)[:3]:
            mutation: Any
            for mutation in get_mutations_for_target(target):
                genome.mutate(target, mutation)

        assert file.read_text() == source
        assert ast.dump(genome.ast) == tree
        assert list(Path(folder).iterdir()) == [file]


@given(MODULES, st.sets(st.sampled_from(sorted(CATEGORIES.values())), min_size=1))
def test_category_filter_splits_the_targets_in_two(source: str, codes: set[str]) -> None:
    """Property:
    1. The filter keeps exactly the targets whose category is in the codes.
    2. Inverting it gives the others.
    """
    targets: set[LocIndex] = targets_of(ast.parse(source))
    category_filter: CategoryCodeFilter = CategoryCodeFilter(codes=codes)

    kept: set[LocIndex] = category_filter.filter(targets)
    dropped: set[LocIndex] = category_filter.filter(targets, invert=True)

    assert kept == {t for t in targets if CATEGORIES[t.ast_class] in codes}
    assert dropped == targets - kept
