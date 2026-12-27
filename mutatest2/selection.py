"""Choose the tests that reach a mutated line, so that a trial can leave out the others.

Coverage can record which test ran which line, in what it calls contexts. ``pytest --cov
--cov-context=test`` does this. ``find_tests`` reads them and ``run_selected_tests`` passes them on
to pytest, through the plugin in ``mutatest2.pytest_plugin``.

A test that is left out by mistake would make a mutant look like a survivor. So whenever it is not
certain which tests reach a line, all of them run.
"""

import ast
import contextlib
import importlib.util
import json
import logging
import os
import shlex
import tempfile
from collections.abc import Callable, Generator, Mapping, MutableMapping
from contextvars import ContextVar, Token
from pathlib import Path
from typing import Any, Final, NamedTuple

from coverage.data import CoverageData
from coverage.exceptions import CoverageException

from mutatest2 import pytest_plugin
from mutatest2.api import Genome, GenomeGroupTarget
from mutatest2.transformers import LocIndex

LOGGER: logging.Logger = logging.getLogger(__name__)

# pytest-cov names a context after the test and the phase, such as "tests/test_a.py::test_b|run".
RUN_PHASE: Final[str] = "|run"

# Seconds that a trial with few tests gets at least, because a machine can be slow for a moment.
MINIMUM_TIMEOUT: Final[float] = 10

# A variable that names the file in which the plugin notes the tests that run and fail.
RECORD_VARIABLE: Final[str] = "MUTATEST2_TESTS"

# Environment variables for the test command of the current trial. Each thread has its own value, so
# trials that run at the same time don't get each other's tests.
EXTRA_VARIABLES: ContextVar[Mapping[str, str] | None] = ContextVar("EXTRA_VARIABLES", default=None)


def trial_environment() -> dict[str, str]:
    """Get the environment variables for the test command of a trial.

    Returns:
        The variables of this process, and those that ``only_run`` adds
    """
    return {**os.environ, **(EXTRA_VARIABLES.get() or {})}


class RecordedTests(NamedTuple):
    """The names of the tests that a test command ran and that failed, each once."""

    ran: list[str]
    failed: list[str]


@contextlib.contextmanager
def record_tests(environment: MutableMapping[str, str]) -> Generator[RecordedTests, None, None]:
    """Collect the names of the tests in the test commands of this block.

    This needs the plugin in ``mutatest2._plugin`` to be loaded. Without it, or with another test
    command than pytest, there are no names.

    Args:
        environment: the environment variables of the test commands, which get one more for the time
            of the block

    Yields:
        Empty lists, which hold the names after the block, in the order in which the tests ran
    """
    tests: RecordedTests = RecordedTests([], [])
    folder: str
    with tempfile.TemporaryDirectory(prefix="mutatest2-") as folder:
        file: Path = Path(folder) / "tests.jsonl"
        environment[RECORD_VARIABLE] = str(file)
        try:
            yield tests
        finally:
            del environment[RECORD_VARIABLE]
            if file.exists():
                read_tests(file, tests)


def read_tests(file: Path, tests: RecordedTests) -> None:
    """Read the names of the tests from the file that the plugin writes.

    Args:
        file: the file
        tests: the lists to add the names to

    Returns:
        None
    """
    # A trial that runs out of time can leave half a line behind.
    lines: list[str] = file.read_text(encoding="utf-8").split("\n")[:-1]
    records: list[list[Any]] = [json.loads(line) for line in lines]
    tests.ran.extend(dict.fromkeys(name for _, name in records))
    tests.failed.extend(dict.fromkeys(name for failed, name in records if failed))


def can_record_coverage() -> bool:
    """Whether pytest-cov is installed next to mutatest2, so that the tests can likely use it too.

    Returns:
        True if it is
    """
    return importlib.util.find_spec("pytest_cov") is not None


@contextlib.contextmanager
def record_coverage(src_loc: Path) -> Generator[None, None, None]:
    """Make pytest record which test runs which line, in a test run of this block.

    This writes the usual coverage file. A test command with ``--no-cov`` records nothing.

    Args:
        src_loc: the source location, a folder or a file

    Yields:
        None, while the environment of this process includes the settings
    """
    folder: Path = src_loc.resolve()
    source: str = shlex.quote((folder.parent if folder.is_file() else folder).as_posix())
    before: str | None = os.environ.get("PYTEST_ADDOPTS")
    # A threshold in the settings of the tests is not meant for this run.
    options: str = f"--cov={source} --cov-context=test --cov-report= --cov-fail-under=0"
    os.environ["PYTEST_ADDOPTS"] = f"{before or ''} {options}".strip()
    try:
        yield
    finally:
        if before is None:
            del os.environ["PYTEST_ADDOPTS"]
        else:
            os.environ["PYTEST_ADDOPTS"] = before


def lines_in_functions(tree: ast.Module) -> set[int]:
    """Find the lines that only run when a function is called.

    Any other line runs once, when its module is imported. Coverage then only knows the first test
    that imports the module, although all later ones depend on that line too.

    Args:
        tree: the syntax tree of a source file

    Returns:
        The line numbers in the bodies of functions
    """
    lines: set[int] = set()
    node: ast.AST
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
            first: ast.stmt
            last: ast.stmt
            first, last = node.body[0], node.body[-1]
            # A body on the same line as the `def` shares it with code that runs on import.
            start: int = max(first.lineno, node.lineno + 1)
            lines.update(range(start, (last.end_lineno or last.lineno) + 1))
    return lines


def tests_of_contexts(contexts: list[str]) -> frozenset[str] | None:
    """Get the names of the tests from the contexts of a line.

    Args:
        contexts: the contexts in which the line ran

    Returns:
        The names of the tests in the form that pytest uses, or None if all tests must run. That is
        the case if the line also ran outside of a test, such as in a fixture. pytest-cov only
        records the first of the tests that share a fixture.
    """
    if not contexts or not all(context.endswith(RUN_PHASE) for context in contexts):
        return None
    return frozenset(context.removesuffix(RUN_PHASE) for context in contexts)


def find_tests(
    targets: list[GenomeGroupTarget], genomes: Mapping[Path, Genome]
) -> dict[tuple[Path, LocIndex], frozenset[str]]:
    """Find the tests that reach each of the targets.

    Args:
        targets: the locations to mutate
        genomes: the Genomes of the source files, whose coverage files hold the contexts

    Returns:
        The names of the tests for each target. Targets for which all tests must run are left out.
    """
    tests: dict[tuple[Path, LocIndex], frozenset[str]] = {}
    readers: dict[Path, CoverageData] = {}

    path: Path
    for path in {target.source_path for target in targets}:
        genome: Genome = genomes[path]
        if not genome.coverage_file or not genome.coverage_file.exists():
            continue

        try:
            if genome.coverage_file not in readers:
                reader: CoverageData = CoverageData(basename=str(genome.coverage_file.resolve()))
                reader.read()
                readers[genome.coverage_file] = reader

            contexts: dict[int, list[str]] = readers[genome.coverage_file].contexts_by_lineno(
                str(path.resolve())
            )
        except CoverageException as error:
            # Selection is on by default, so a file that can't be read must not stop the run.
            LOGGER.info("All tests run, because the coverage file can't be read: %s", error)
            return {}
        in_functions: set[int] = lines_in_functions(genome.ast)

        target: GenomeGroupTarget
        for target in targets:
            line: int = target.loc_idx.lineno
            if target.source_path == path and line in in_functions:
                found: frozenset[str] | None = tests_of_contexts(contexts.get(line, []))
                if found is not None:
                    tests[path, target.loc_idx] = found

    return tests


@contextlib.contextmanager
def record_times(times: dict[str, float]) -> Generator[None, None, None]:
    """Find out how long each test takes, if pytest runs in this block with the plugin.

    Args:
        times: gets the seconds that each test took, by its name. It stays as it is if nothing was
            recorded, for example because the test command doesn't use pytest.

    Yields:
        None, while the environment of this process includes the setting
    """
    folder: str
    with tempfile.TemporaryDirectory(prefix="mutatest2-") as folder:
        file: Path = Path(folder) / "times.json"
        os.environ[pytest_plugin.TIMES_FILE] = str(file)
        try:
            yield
        finally:
            del os.environ[pytest_plugin.TIMES_FILE]
        if file.exists():
            times.update(json.loads(file.read_text(encoding="utf-8")))


def time_limit(
    tests: frozenset[str], times: Mapping[str, float], total: float, limit: float
) -> float:
    """Get the timeout for a trial that leaves out some tests.

    The time of the tests that are left out is saved. All other time still counts, such as that of
    fixtures, because the first test that needs a fixture may be another one now.

    Args:
        tests: the tests that run
        times: the seconds that each test took, from ``record_times``
        total: the seconds that all tests took, with everything around them
        limit: the timeout for all tests

    Returns:
        The timeout in seconds, which is never more than ``limit``
    """
    if not times or sum(times.values()) > total:
        # Nothing is known, or tests ran at the same time, so their times don't add up.
        return limit
    saved: float = sum(seconds for name, seconds in times.items() if name not in tests)
    return min(limit, max(MINIMUM_TIMEOUT, limit * (total - saved) / total))


@contextlib.contextmanager
def only_run(tests: frozenset[str], stop: bool = True) -> Generator[None, None, None]:
    """Make the test command of a trial in this block run only some tests, and stop at a failure.

    Args:
        tests: the names of the tests in the form that pytest uses
        stop: whether to stop at the first failure

    Yields:
        None, while ``trial_environment`` includes the settings
    """
    folder: str
    with tempfile.TemporaryDirectory(prefix="mutatest2-") as folder:
        file: Path = Path(folder) / "tests.json"
        file.write_text(json.dumps(sorted(tests)), encoding="utf-8")

        first_failure: str = " -x" if stop else ""
        options: str = (
            f"{os.environ.get('PYTEST_ADDOPTS', '')}{first_failure} -p {pytest_plugin.__name__}"
        )
        token: Token[Mapping[str, str] | None] = EXTRA_VARIABLES.set(
            {"PYTEST_ADDOPTS": options.strip(), pytest_plugin.FILE: str(file)}
        )
        try:
            yield
        finally:
            EXTRA_VARIABLES.reset(token)


def run_selected_tests(
    trial_runner: Callable[..., Any],
    tests: Mapping[tuple[Path, LocIndex], frozenset[str]],
    genome: Genome,
    target_idx: LocIndex,
    *args: Any,
    passes_unchanged: Callable[[frozenset[str]], bool] | None = None,
    limit_for: Callable[[frozenset[str]], float] | None = None,
) -> Any:
    """Run a trial with only the tests that reach its location, if they are known.

    With the first two arguments set, this takes the place of the trial runner.

    A test may need another test that runs before it. Without that one it fails, whether there is a
    mutant or not. So if the tests don't pass, this can check them on the unchanged code. If they
    fail there too, the trial runs again with all tests.

    Args:
        trial_runner: the function that runs the trial
        tests: the result of ``find_tests``
        genome: the genome to mutate
        target_idx: the mutation location
        args: the other arguments of the trial runner, of which the timeout is the last
        passes_unchanged: tells whether some tests pass on the unchanged code, called in a block of
            ``only_run`` for these tests. None to trust the result.
        limit_for: gives the timeout for some tests. None to use the same one as for all tests.

    Returns:
        The result of the trial runner
    """
    selected: frozenset[str] | None = (
        tests.get((genome.source_file, target_idx)) if genome.source_file else None
    )
    if selected is None:
        return trial_runner(genome, target_idx, *args)

    LOGGER.debug("Running %s tests for %s", len(selected), target_idx)
    selected_args: tuple[Any, ...] = (*args[:-1], limit_for(selected)) if limit_for else args
    with only_run(selected):
        result: Any = trial_runner(genome, target_idx, *selected_args)
        if result.return_code == 0 or passes_unchanged is None or passes_unchanged(selected):
            return result

    LOGGER.info("The selected tests fail without a mutant too. Running all tests for this trial.")
    return trial_runner(genome, target_idx, *args)
