"""Test configuration, large and shared fixtures."""

import argparse
import ast
import contextlib
import dataclasses
import os
import sys
from collections.abc import Callable, Generator, Iterator
from contextlib import AbstractContextManager
from datetime import timedelta
from io import StringIO
from operator import attrgetter
from pathlib import Path
from textwrap import dedent
from typing import Any, NamedTuple, TextIO
from unittest import mock

import coverage
import pytest

from mutatest2.run import TIMEOUT_RETURN_CODE, MutantReport, MutantTrialResult, ResultsSummary
from mutatest2.transformers import LocIndex


class FileAndTest(NamedTuple):
    """Container for paired file and test location in tmp_path_factory fixtures."""

    src_file: Path
    test_file: Path


####################################################################################################
# ENVIRONMENT
####################################################################################################


@pytest.fixture(autouse=True)
def same_environment() -> Iterator[None]:
    """Undo what a test changes in the environment. The command adds options for pytest to it."""
    with mock.patch.dict(os.environ):
        yield


####################################################################################################
# CACHE LOCATION
####################################################################################################


@pytest.fixture(scope="module")
def default_pycache() -> Iterator[None]:
    """Put cache files next to the source, as Python does by default.

    ``mutatest2 --parallel`` sets ``PYTHONPYCACHEPREFIX``, so without this the tests of the default
    location fail for every mutant when mutatest2 is run on itself. Don't use this for tests that
    start mutatest2 as a command: the command would not see the mutant.
    """
    prefix: str | None = sys.pycache_prefix
    sys.pycache_prefix = None
    yield
    sys.pycache_prefix = prefix


####################################################################################################
# GENERIC FIXTURES FOR MUTANTS
####################################################################################################


@pytest.fixture(scope="session")
def stdoutIO() -> Callable[..., AbstractContextManager[StringIO]]:
    """Stdout redirection as a context manager to evaluating code mutations."""

    @contextlib.contextmanager
    def stdoutIO(stdout: StringIO | None = None) -> Generator[StringIO]:
        old: TextIO = sys.stdout
        if stdout is None:
            stdout = StringIO()
        sys.stdout = stdout
        yield stdout
        sys.stdout = old

    return stdoutIO


@pytest.fixture(scope="session")
def mock_Mutant() -> MutantReport:
    """Mock mutant definition."""
    return MutantReport(
        src_file=Path("src.py"),
        src_idx=LocIndex(ast_class="BinOp", lineno=1, col_offset=2, op_type=ast.Add),
        mutation=ast.Mult,
    )


@pytest.fixture(scope="session")
def mock_trial_results(mock_Mutant: MutantReport) -> list[MutantTrialResult]:
    """Mock mutant trial results for each status code."""
    return [
        MutantTrialResult(mock_Mutant, return_code=0),  # SURVIVED
        MutantTrialResult(mock_Mutant, return_code=1),  # DETECTED
        MutantTrialResult(mock_Mutant, return_code=4),  # ERROR
        MutantTrialResult(mock_Mutant, return_code=TIMEOUT_RETURN_CODE),  # TIMEOUT
        MutantTrialResult(mock_Mutant, return_code=3),  # UNKNOWN
    ]


@pytest.fixture(scope="session")
def mock_results_summary(mock_trial_results: list[MutantTrialResult]) -> ResultsSummary:
    """Mock results summary from multiple trials."""
    return ResultsSummary(
        results=mock_trial_results,
        n_locs_identified=4,
        n_locs_mutated=4,
        total_runtime=timedelta(days=0, seconds=6, microseconds=0),
    )


def write_cov_file(line_data: dict[str, list[int]], fname: str) -> None:
    """Write a coverage file supporting both Coverage v4 and v5.

    Args:
        line_data: Dictionary of line data for the coverage file.
        fname: string filename for output location (absolute path)

    Returns:
        None
    """
    if coverage.version_info[0] == 4:
        covdata: coverage.CoverageData = coverage.CoverageData()
        covdata.add_lines(line_data)
        covdata.write_file(fname)

    else:
        # assume coverage v 5
        covdata = coverage.CoverageData(basename=fname)
        covdata.add_lines(line_data)
        covdata.write()


####################################################################################################
# CLI: MOCK ARGS
####################################################################################################


@dataclasses.dataclass
class MockArgs(argparse.Namespace):
    """Container for mocks of the cli arguments."""

    skip: list[str] | None
    exclude: list[str] | None
    mode: str | None
    nlocations: int | None
    spread: bool
    no_color: bool
    jobs: int | None
    output: Path
    rseed: int | None
    src: Path
    testcmds: list[str] | None
    only: list[str] | None
    exception: int | None
    debug: bool | None
    quiet: bool | None
    nocov: bool | None
    parallel: bool | None
    select: bool | None
    recheck: bool | None
    resume: bool | None
    all_failures: bool | None
    timeout_factor: int
    set_in_file: dict[str, Path]
    cleanenv: bool
    keepenv: list[str]

    def _replace(self, **changes: Any) -> "MockArgs":
        """A copy with some of the arguments changed, like the method of a named tuple."""
        return dataclasses.replace(self, **changes)


@pytest.fixture(scope="session")
def mock_args(tmp_path_factory: pytest.TempPathFactory, binop_file: Path) -> MockArgs:
    """Basic fixture with default settings using existing binop_file fixture."""

    folder: Path = tmp_path_factory.mktemp("output")

    return MockArgs(
        skip=[],
        exclude=["__init__.py"],
        mode="s",
        nlocations=10,
        spread=False,
        no_color=False,
        jobs=None,
        output=folder / "mock_mutation_report.rst",
        rseed=314,
        src=binop_file,
        testcmds=["pytest"],
        only=[],
        exception=None,
        debug=False,
        quiet=False,
        nocov=True,
        parallel=False,
        select=False,
        recheck=False,
        resume=False,
        all_failures=False,
        timeout_factor=2,
        set_in_file={},
        cleanenv=False,
        keepenv=[],
    )


####################################################################################################
# FILTERS: MOCK COVERAGE FILE FIXTURES
####################################################################################################


@pytest.fixture(scope="session")
def mock_coverage_file(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Path]:
    """Mock .coverage file to read into the CoverageOptimizer."""

    folder: Path = tmp_path_factory.mktemp("cov")

    # aligned to fixture mock_source_and_targets for file3.py used in positive filter.
    mock_contents: dict[str, list[int]] = {
        "file1.py": [1],
        "file2.py": [1, 3, 4],
        "file3.py": [1, 2, 4],
    }

    mock_cov_file: Path = folder / ".coverage"
    str_cov_file: str = str(mock_cov_file.resolve())
    write_cov_file(mock_contents, str_cov_file)

    yield mock_cov_file

    mock_cov_file.unlink()


class SourceAndTargets(NamedTuple):
    """Container for use with Coverage Filter mock sets."""

    source_file: Path
    targets: set[LocIndex]


@pytest.fixture(scope="session")
def mock_source_and_targets() -> SourceAndTargets:
    """Mock source file with uncovered/covered targets to use with mock_coverage_file.

    Covered lines include: 1, 2, 4
    """
    # see mock_coverage_file fixture
    source_file: Path = Path("file3.py")
    targets: set[LocIndex] = {
        LocIndex(ast_class="AugAssign", lineno=1, col_offset=1, op_type="o"),
        LocIndex(ast_class="AugAssign", lineno=2, col_offset=1, op_type="o"),
        LocIndex(ast_class="AugAssign", lineno=3, col_offset=1, op_type="o"),
        LocIndex(ast_class="BinOp", lineno=4, col_offset=1, op_type="o"),
        LocIndex(ast_class="BinOp", lineno=5, col_offset=1, op_type="o"),
    }
    return SourceAndTargets(source_file, targets)


####################################################################################################
# TRANSFORMERS: AUGASSIGN FIXTURES
####################################################################################################


@pytest.fixture(scope="session")
def augassign_file(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Path]:
    """A simple python file with the AugAssign attributes."""
    contents: str = dedent(
        """\
    def my_func(a, b):
        a += 6
        b -= 4
        b /= 2
        b *= 3

        return a, b
    """
    )

    fn: Path = tmp_path_factory.mktemp("augassign") / "augassign.py"

    output_fn: TextIO
    with open(fn, "w") as output_fn:
        output_fn.write(contents)

    yield fn

    fn.unlink()


@pytest.fixture(scope="session")
def augassign_expected_locs() -> list[LocIndex]:
    """The AugAssign expected location based on the fixture"""
    return [
        LocIndex(ast_class="AugAssign", lineno=2, col_offset=4, op_type="AugAssign_Add"),
        LocIndex(ast_class="AugAssign", lineno=3, col_offset=4, op_type="AugAssign_Sub"),
        LocIndex(ast_class="AugAssign", lineno=4, col_offset=4, op_type="AugAssign_Div"),
        LocIndex(ast_class="AugAssign", lineno=5, col_offset=4, op_type="AugAssign_Mult"),
    ]


####################################################################################################
# TRANSFORMERS: BINOP FIXTURES
# Used as a baseline fixture in many running tests
####################################################################################################


@pytest.fixture(scope="session")
def binop_file(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Path]:
    """A simple python file with binary operations."""
    contents: str = dedent(
        """\
    def myfunc(a):
        print("hello", a)


    def add_ten(b):
        return b + 11 - 1


    def add_five(b):
        return b + 5


    def add_five_divide_3(b):
        x = add_five(b)
        return x / 3

    print(add_five(5))
    """
    )

    fn: Path = tmp_path_factory.mktemp("binops") / "binops.py"

    output_fn: TextIO
    with open(fn, "w") as output_fn:
        output_fn.write(contents)

    yield fn

    fn.unlink()


@pytest.fixture(scope="session")
def mock_binop_coverage_file(
    binop_file: Path, tmp_path_factory: pytest.TempPathFactory
) -> Iterator[Path]:
    """Mock .coverage file based on the binop_file fixture."""
    fname: str = str(binop_file.resolve())
    mock_contents: dict[str, list[int]] = {fname: [6, 10]}

    folder: Path = tmp_path_factory.mktemp("binop_cov")
    mock_cov_file: Path = folder / ".coverage"
    str_cov_file: str = str(mock_cov_file.resolve())
    write_cov_file(mock_contents, str_cov_file)

    yield mock_cov_file

    mock_cov_file.unlink()


@pytest.fixture(scope="session")
def binop_expected_locs() -> set[LocIndex]:
    """Expected target locations for the binop_file fixture in Python 3.7."""
    # Python 3.7

    # Python 3.8
    return {
        LocIndex(
            ast_class="BinOp",
            lineno=15,
            col_offset=11,
            op_type=ast.Div,
            end_lineno=15,
            end_col_offset=16,
        ),
        LocIndex(
            ast_class="BinOp",
            lineno=6,
            col_offset=11,
            op_type=ast.Add,
            end_lineno=6,
            end_col_offset=17,
        ),
        LocIndex(
            ast_class="BinOp",
            lineno=10,
            col_offset=11,
            op_type=ast.Add,
            end_lineno=10,
            end_col_offset=16,
        ),
        LocIndex(
            ast_class="BinOp",
            lineno=6,
            col_offset=11,
            op_type=ast.Sub,
            end_lineno=6,
            end_col_offset=21,
        ),
    }


@pytest.fixture(scope="session")
def sorted_binop_expected_locs(binop_expected_locs: set[LocIndex]) -> list[LocIndex]:
    """Sorted expected locs when used in tests for sample generation."""
    sort_by: attrgetter[Any] = attrgetter("lineno", "col_offset", "end_lineno", "end_col_offset")
    return sorted(binop_expected_locs, key=sort_by)


@pytest.fixture(scope="session")
def mock_LocIdx() -> LocIndex:
    """Mock Single Location Index, not a valid target member of file."""
    return LocIndex(ast_class="BinOp", lineno=1, col_offset=2, op_type=ast.Add)


####################################################################################################
# TRANSFORMERS: BOOLOP FIXTURES
# This is a special case which has a tmp file with tests as a Python package to run the full pytest
# suite. These tests are marked with the 'slow' marker for easy filtering.
####################################################################################################


@pytest.fixture(scope="session")
def boolop_file(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Path]:
    """A simple python file with bool op operations."""
    contents: str = dedent(
        """\
    def equal_test(a, b):
        return a and b

    print(equal_test(1,1))
    """
    )

    fn: Path = tmp_path_factory.mktemp("boolop") / "boolop.py"

    output_fn: TextIO
    with open(fn, "w") as output_fn:
        output_fn.write(contents)

    yield fn

    fn.unlink()


@pytest.fixture(scope="session")
def boolop_expected_loc() -> LocIndex:
    """Expected location index of the boolop fixture"""
    end_lineno: int = 2
    end_col_offset: int = 18
    return LocIndex(
        ast_class="BoolOp",
        lineno=2,
        col_offset=11,
        op_type=ast.And,
        end_lineno=end_lineno,
        end_col_offset=end_col_offset,
    )


@pytest.fixture(scope="session")
def single_binop_file_with_good_test(
    tmp_path_factory: pytest.TempPathFactory,
) -> Iterator[FileAndTest]:
    """Single binop file and test file where mutants will be detected."""
    contents: str = dedent(
        """\
    def add_five(b):
        return b + 5

    print(add_five(5))
    """
    )

    test_good: str = dedent(
        """\
    from single import add_five

    def test_add_five():
        assert add_five(5) == 10
    """
    )

    folder: Path = tmp_path_factory.mktemp("single_binops_good")
    fn: Path = folder / "single.py"
    good_test_fn: Path = folder / "test_good_single.py"

    f: Path
    c: str
    for f, c in [(fn, contents), (good_test_fn, test_good)]:
        output_fn: TextIO
        with open(f, "w") as output_fn:
            output_fn.write(c)

    yield FileAndTest(fn, good_test_fn)

    fn.unlink()
    good_test_fn.unlink()


@pytest.fixture(scope="session")
def single_binop_file_with_bad_test(
    tmp_path_factory: pytest.TempPathFactory,
) -> Iterator[FileAndTest]:
    """Single binop file and test file where mutants will survive."""
    contents: str = dedent(
        """\
    def add_five(b):
        return b + 5

    print(add_five(5))
    """
    )

    test_bad: str = dedent(
        """\
    from single import add_five

    def test_add_five():
        assert True
    """
    )

    folder: Path = tmp_path_factory.mktemp("single_binops_bad")
    fn: Path = folder / "single.py"
    bad_test_fn: Path = folder / "test_single_bad.py"

    f: Path
    c: str
    for f, c in [(fn, contents), (bad_test_fn, test_bad)]:
        output_fn: TextIO
        with open(f, "w") as output_fn:
            output_fn.write(c)

    yield FileAndTest(fn, bad_test_fn)

    fn.unlink()
    bad_test_fn.unlink()


@pytest.fixture(scope="session")
def sleep_timeout(tmp_path_factory: pytest.TempPathFactory) -> Iterator[FileAndTest]:
    """A block of code with sleep timeout."""
    contents: str = dedent(
        """\
    import time
    def odd_loop(x):
        a = True
        b = False
        if a:
            time.sleep(3)
        return a

    print(odd_loop(5))
    """
    )

    test_timeout: str = dedent(
        """\
    from timeout import odd_loop

    def test_odd_loop():
        assert True
    """
    )

    folder: Path = tmp_path_factory.mktemp("timeout_while")
    fn: Path = folder / "timeout.py"
    bad_test_fn: Path = folder / "test_timeout.py"

    f: Path
    c: str
    for f, c in [(fn, contents), (bad_test_fn, test_timeout)]:
        output_fn: TextIO
        with open(f, "w") as output_fn:
            output_fn.write(c)

    yield FileAndTest(fn, bad_test_fn)

    # fn.unlink()
    # bad_test_fn.unlink()


####################################################################################################
# TRANSFORMERS: COMPARE FIXTURES
####################################################################################################


@pytest.fixture(scope="session")
def compare_file(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Path]:
    """A simple python file with the compare."""
    contents: str = dedent(
        """\
    def equal_test(a, b):
        return a == b

    def is_test(a, b):
        return a is b

    def in_test(a, b):
        return a in b
    print(equal_test(1,1))
    """
    )

    fn: Path = tmp_path_factory.mktemp("compare") / "compare.py"

    output_fn: TextIO
    with open(fn, "w") as output_fn:
        output_fn.write(contents)

    yield fn

    fn.unlink()


@pytest.fixture(scope="session")
def compare_expected_locs() -> list[LocIndex]:
    """The compare expected locations based on the fixture"""
    # Py 3.7
    # Py 3.8
    return [
        LocIndex(
            ast_class="Compare",
            lineno=2,
            col_offset=11,
            op_type=ast.Eq,
            end_lineno=2,
            end_col_offset=17,
        ),
        LocIndex(
            ast_class="CompareIs",
            lineno=5,
            col_offset=11,
            op_type=ast.Is,
            end_lineno=5,
            end_col_offset=17,
        ),
        LocIndex(
            ast_class="CompareIn",
            lineno=8,
            col_offset=11,
            op_type=ast.In,
            end_lineno=8,
            end_col_offset=17,
        ),
    ]


####################################################################################################
# TRANSFORMERS: IF FIXTURES
####################################################################################################


@pytest.fixture(scope="session")
def if_file(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Path]:
    """Simple file for if-statement mutations."""
    contents: str = dedent(
        """\
    def equal_test(a, b):
        if a == b:
            print("Equal")
        elif a < b:
            print("LT")
        else:
            print("Else!")

    def second():
        if True:
            print("true")

        if False:
            print("false")
    """
    )

    fn: Path = tmp_path_factory.mktemp("if_statement") / "if_statement.py"

    output_fn: TextIO
    with open(fn, "w") as output_fn:
        output_fn.write(contents)

    yield fn

    fn.unlink()


@pytest.fixture(scope="session")
def if_expected_locs() -> list[LocIndex]:
    """Expected locations in the if_statement."""
    # Py 3.7

    # Py 3.8
    return [
        LocIndex(
            ast_class="If",
            lineno=2,
            col_offset=4,
            op_type="If_Statement",
            end_lineno=7,
            end_col_offset=22,
        ),
        LocIndex(
            ast_class="If",
            lineno=4,
            col_offset=9,
            op_type="If_Statement",
            end_lineno=7,
            end_col_offset=22,
        ),
        LocIndex(
            ast_class="If",
            lineno=10,
            col_offset=4,
            op_type="If_True",
            end_lineno=11,
            end_col_offset=21,
        ),
        LocIndex(
            ast_class="If",
            lineno=13,
            col_offset=4,
            op_type="If_False",
            end_lineno=14,
            end_col_offset=22,
        ),
    ]


####################################################################################################
# TRANSFORMERS: INDEX FIXTURES
####################################################################################################


@pytest.fixture(scope="session")
def index_file(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Path]:
    """A simple python file with the index attributes for list slices."""
    contents: str = dedent(
        """\
    def my_func(x_list):
        a_list = x_list[-1]
        b_list = x_list[0]
        c_list = x_list[1][2]
    """
    )

    fn: Path = tmp_path_factory.mktemp("index") / "index.py"

    output_fn: TextIO
    with open(fn, "w") as output_fn:
        output_fn.write(contents)

    yield fn

    fn.unlink()


@pytest.fixture(scope="session")
def index_expected_locs() -> list[LocIndex]:
    """The index expected location based on the fixture"""
    # Python 3.7

    # Python 3.8
    return [
        LocIndex(
            ast_class="Index",
            lineno=2,
            col_offset=20,
            op_type="Index_NumNeg",
            end_lineno=2,
            end_col_offset=22,
        ),
        LocIndex(
            ast_class="Index",
            lineno=3,
            col_offset=20,
            op_type="Index_NumZero",
            end_lineno=3,
            end_col_offset=21,
        ),
        LocIndex(
            ast_class="Index",
            lineno=4,
            col_offset=20,
            op_type="Index_NumPos",
            end_lineno=4,
            end_col_offset=21,
        ),
        LocIndex(
            ast_class="Index",
            lineno=4,
            col_offset=23,
            op_type="Index_NumPos",
            end_lineno=4,
            end_col_offset=24,
        ),
    ]


####################################################################################################
# TRANSFORMERS: CONST FIXTURES
####################################################################################################


@pytest.fixture(scope="session")
def const_file(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Path]:
    """A simple python file with the const attributes."""
    contents: str = dedent(
        """\
    MY_CONSTANT = True
    OTHER_CONST = {"a":1}

    def myfunc(value: bool = False):
        if bool:
            MY_CONSTANT = False
            OTHER_CONST = None
    """
    )

    fn: Path = tmp_path_factory.mktemp("const") / "const.py"

    output_fn: TextIO
    with open(fn, "w") as output_fn:
        output_fn.write(contents)

    yield fn

    fn.unlink()


@pytest.fixture(scope="session")
def const_expected_locs() -> list[LocIndex]:
    """The const expected location based on the fixture"""
    # Python 3.7

    # Python 3.8
    return [
        LocIndex(
            ast_class="Constant",
            lineno=1,
            col_offset=14,
            op_type=True,
            end_lineno=1,
            end_col_offset=18,
        ),
        LocIndex(
            ast_class="Constant",
            lineno=4,
            col_offset=25,
            op_type=False,
            end_lineno=4,
            end_col_offset=30,
        ),
        LocIndex(
            ast_class="Constant",
            lineno=6,
            col_offset=22,
            op_type=False,
            end_lineno=6,
            end_col_offset=27,
        ),
        LocIndex(
            ast_class="Constant",
            lineno=7,
            col_offset=22,
            op_type=None,
            end_lineno=7,
            end_col_offset=26,
        ),
    ]


####################################################################################################
# TRANSFORMERS: SLICE FIXTURES
####################################################################################################


@pytest.fixture(scope="session")
def slice_file(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Path]:
    """A simple python file with the slice attributes."""
    contents: str = dedent(
        """\
    def my_func(x_list):
        y_list = x_list[:-1]
        z_list = x_list[0:2:-4]
        zz_list = x_list[0::2]
        zzs_list = x_list[-8:-3:2]
        yz_list = y_list[0:]
        a_list = x_list[::]

        return yz_list
    """
    )

    fn: Path = tmp_path_factory.mktemp("slice") / "slice.py"

    output_fn: TextIO
    with open(fn, "w") as output_fn:
        output_fn.write(contents)

    yield fn

    fn.unlink()


@pytest.fixture(scope="session")
def slice_expected_locs() -> list[LocIndex]:
    """The slice expected locations based on the fixture."""
    return [
        LocIndex(ast_class="Slice_Swap", lineno=2, col_offset=13, op_type="Slice_UnboundLower"),
        LocIndex(ast_class="Slice_Swap", lineno=4, col_offset=14, op_type="Slice_UnboundUpper"),
        LocIndex(ast_class="Slice_Swap", lineno=6, col_offset=14, op_type="Slice_UnboundUpper"),
    ]
