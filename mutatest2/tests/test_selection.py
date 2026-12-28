"""Tests for the selection of tests and the pytest plugin."""

import ast
import importlib.util
import json
import logging
import os
import shlex
import subprocess
import sys
from collections.abc import Callable, Mapping
from multiprocessing.pool import ThreadPool
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Final
from unittest import mock

import pytest
from coverage import CoverageData

from mutatest2 import cli, pytest_plugin, run, selection
from mutatest2.api import Genome, GenomeGroup, GenomeGroupTarget
from mutatest2.run import Config, ResultsSummary, run_mutation_trials
from mutatest2.transformers import LocIndex

SOURCE: Final[str] = """\
LIMIT = 1 + 1


def add(a, b):
    return a + b


def sub(a, b=1 - 1):
    return a - b


def fixed():
    return 1 + 1


def one_line(a): return a + 1
"""

TESTS: Final[str] = """\
import pytest
import source


@pytest.fixture
def two():
    return source.fixed()


def test_add():
    assert source.add(1, 2) == 3


def test_sub():
    assert source.sub(1, 2) == -1


def test_fixed(two):
    assert two == source.LIMIT


def test_one_line():
    assert source.one_line(1) == 2


def test_log():
    with open("log.txt", "a") as log:
        log.write("all\\n")
"""

PYTEST: Final[list[str]] = [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider"]


@pytest.fixture
def project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A module and its tests, one of which writes a line to a file each time it runs."""
    monkeypatch.chdir(tmp_path)
    # These tests may run with coverage or under mutatest2. The project has its own settings.
    name: str
    for name in ["PYTEST_ADDOPTS", pytest_plugin.FILE]:
        monkeypatch.delenv(name, raising=False)
    Path("source.py").write_text(SOURCE)
    Path("test_source.py").write_text(TESTS)
    return tmp_path


def record_contexts() -> None:
    environment: dict[str, str] = {k: v for k, v in os.environ.items() if not k.startswith("COV")}
    options: list[str] = ["--cov=source", "--cov-context=test"]
    subprocess.run([*PYTEST, *options], env=environment, check=True)
    Path("log.txt").unlink()


@pytest.mark.slow
def test_find_tests_only_when_they_are_certain(project: Path) -> None:
    """All tests run for lines that run on import, and for lines that a fixture runs."""
    record_contexts()
    genomes: GenomeGroup = GenomeGroup(Path("source.py"))
    tests: dict[tuple[Path, LocIndex], frozenset[str]] = selection.find_tests(
        sorted(genomes.targets, key=str), genomes
    )
    assert {idx.lineno: names for (_, idx), names in tests.items()} == {
        5: {"test_source.py::test_add"},
        9: {"test_source.py::test_sub"},
    }


@pytest.mark.slow
@pytest.mark.parametrize("parallel", [False, True])
def test_trials_run_the_selected_tests(project: Path, parallel: bool) -> None:
    """The results are the same with fewer tests."""
    record_contexts()

    def results(select: bool) -> tuple[dict[tuple[LocIndex, Any], str], int]:
        config: Config = Config(
            n_locations=99,
            random_seed=1,
            filter_codes=["bn"],
            workers=None if parallel else 1,
            select_tests=select,
        )
        summary: ResultsSummary = run_mutation_trials(Path("source.py"), PYTEST, config)
        runs: int = Path("log.txt").read_text().count("all")
        Path("log.txt").unlink()
        statuses: dict[tuple[LocIndex, Any], str] = {
            (t.mutant.src_idx, t.mutant.mutation): t.status for t in summary.results
        }
        return statuses, runs

    all_statuses: dict[tuple[LocIndex, Any], str]
    all_runs: int
    all_statuses, all_runs = results(select=False)
    statuses: dict[tuple[LocIndex, Any], str]
    runs: int
    statuses, runs = results(select=True)

    assert statuses == all_statuses
    assert len(statuses) == 36
    # A run starts with runs of all tests without a mutant, one for each trial at the same time.
    copies: int = min(run.available_processors(), 6) if parallel else 1
    assert all_runs == 36 + copies
    # The mutants in add and sub leave out the test that writes the file. The other 4 locations
    # have 6 mutants each, and run it.
    assert runs == 24 + copies


def test_find_tests_without_a_coverage_file(project: Path) -> None:
    genomes: GenomeGroup = GenomeGroup(Path("source.py"))
    assert selection.find_tests(list(genomes.targets), genomes) == {}


@pytest.mark.parametrize(
    "contexts, expected",
    [
        ([], None),
        ([""], None),
        (["t.py::a|run"], {"t.py::a"}),
        (["t.py::a[x|y]|run", "t.py::b|run"], {"t.py::a[x|y]", "t.py::b"}),
        (["t.py::a|run", ""], None),
        (["t.py::a|run", "t.py::a|setup"], None),
        (["t.a"], None),
    ],
)
def test_tests_of_contexts(contexts: list[str], expected: set[str] | None) -> None:
    """One context that isn't a test means that any test may depend on the line."""
    assert selection.tests_of_contexts(contexts) == expected


def test_lines_in_functions() -> None:
    source: str = """\
@decorator
def f(
    a=1,
):
    a = 1
    return a

def g(): return 1
class A:
    b = 1
    async def h(self):
        return 1
"""
    assert selection.lines_in_functions(ast.parse(source)) == {5, 6, 12}


@pytest.mark.parametrize("before", [None, "-v"])
def test_only_run_is_for_the_trials_in_the_block(
    before: str | None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Trials in other threads run other tests, and nothing is left afterward."""
    monkeypatch.delenv("PYTEST_ADDOPTS", raising=False)
    if before:
        monkeypatch.setenv("PYTEST_ADDOPTS", before)
    original: dict[str, str] = os.environ.copy()

    with selection.only_run(frozenset({"b", "a"})):
        environment: dict[str, str] = selection.trial_environment()
        options: list[str] = environment.pop("PYTEST_ADDOPTS").split()
        assert options == ["-v"] * bool(before) + ["-x", "-p", "mutatest2.pytest_plugin"]
        file: Path = Path(environment.pop(pytest_plugin.FILE))
        assert file.read_text() == '["a", "b"]'
        assert environment == {k: v for k, v in original.items() if k != "PYTEST_ADDOPTS"}

        pool: ThreadPool
        with ThreadPool(1) as pool:
            assert pool.apply(selection.trial_environment) == original

    assert selection.trial_environment() == original
    assert not file.exists()


@pytest.mark.parametrize(
    "names, expected",
    [(None, ["a", "b", "c"]), ('["c", "a", "z"]', ["a", "c"]), ('["z"]', ["a", "b", "c"])],
    ids=["no file", "some names", "no known names"],
)
def test_plugin_keeps_the_named_tests(
    names: str | None, expected: list[str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """If none of the names is known, the coverage file is out of date and all tests run."""
    monkeypatch.delenv(pytest_plugin.FILE, raising=False)
    if names:
        file: Path = tmp_path / "names.json"
        file.write_text(names)
        monkeypatch.setenv(pytest_plugin.FILE, str(file))
    items: list[SimpleNamespace] = [SimpleNamespace(nodeid=name) for name in "abc"]
    config: mock.Mock = mock.Mock()

    pytest_plugin.pytest_collection_modifyitems(config, items)

    assert [item.nodeid for item in items] == expected
    assert config.hook.pytest_deselected.called == (len(expected) < 3)


def test_find_tests_in_several_files(project: Path) -> None:
    """Files can share a coverage file, and lines without a context are left out."""
    paths: list[Path] = [Path("one.py"), Path("two.py")]
    data: CoverageData = CoverageData(basename=str(project / ".coverage"))
    path: Path
    for path in paths:
        path.write_text("def f():\n    a = 1 + 1\n    return 1 + 1\n")
        data.set_context(f"tests.py::test_{path.stem}|run")
        data.add_lines({str(path.resolve()): [2]})
    data.write()

    genomes: GenomeGroup = GenomeGroup()
    for path in paths:
        genomes.add_file(path)
    tests: dict[tuple[Path, LocIndex], frozenset[str]] = selection.find_tests(
        sorted(genomes.targets, key=str), genomes
    )

    assert {(path, idx.lineno): names for (path, idx), names in tests.items()} == {
        (path, 2): {f"tests.py::test_{path.stem}"} for path in paths
    }


@pytest.mark.slow
@pytest.mark.parametrize("workers", [[], ["-n", "2"]], ids=["one process", "xdist"])
def test_coverage_threshold_does_not_detect_mutants(project: Path, workers: list[str]) -> None:
    """The selected tests cover too few lines, but only a test that fails may detect a mutant."""
    source: str = "def add(a, b):\n    return a + b\n\n\ndef other():\n    return 'a'\n"
    Path("source.py").write_text(source)
    Path("test_source.py").write_text(
        "import source\n\n\ndef test_add():\n    source.add(1, 2)\n\n\n"
        "def test_other():\n    source.other()\n    open('log.txt', 'a').close()\n"
    )
    record_contexts()
    Path("pytest.ini").write_text(
        "[pytest]\naddopts = --cov=source --cov-context=test --cov-fail-under=100\n"
    )
    environment: dict[str, str] = {k: v for k, v in os.environ.items() if not k.startswith("COV")}
    config: Config = Config(n_locations=1, select_tests=True)
    with mock.patch.dict(os.environ, environment, clear=True):
        summary: ResultsSummary = run_mutation_trials(
            Path("source.py"), [*PYTEST, *workers], config
        )

    assert [trial.status for trial in summary.results] == ["SURVIVED"] * 6


@pytest.mark.parametrize("file, installed", [(None, True), ("tests.json", False)])
def test_plugin_leaves_other_runs_alone(
    file: str | None, installed: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Coverage stays on when no tests are left out, and pytest-cov may not be there."""
    monkeypatch.delenv(pytest_plugin.FILE, raising=False)
    if file:
        monkeypatch.setenv(pytest_plugin.FILE, file)
    coverage: SimpleNamespace = SimpleNamespace(options=SimpleNamespace(no_cov=False))
    config: mock.Mock = mock.Mock()
    config.pluginmanager.get_plugin.return_value = coverage if installed else None
    pytest_plugin.pytest_configure(config)
    assert not coverage.options.no_cov


def test_plugin_turns_off_coverage(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(pytest_plugin.FILE, "tests.json")
    coverage: SimpleNamespace = SimpleNamespace(options=SimpleNamespace(no_cov=False))
    config: mock.Mock = mock.Mock()
    config.pluginmanager.get_plugin.return_value = coverage
    pytest_plugin.pytest_configure(config)
    assert coverage.options.no_cov


@pytest.mark.parametrize("worker", [False, True])
@pytest.mark.parametrize("wanted", [False, True])
def test_plugin_writes_the_times_of_the_tests(
    worker: bool, wanted: bool, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Only the main process writes them, and only the time of the test itself counts."""
    monkeypatch.setattr(pytest_plugin, "TIMES", {})
    file: Path = tmp_path / "times.json"
    if wanted:
        monkeypatch.setenv(pytest_plugin.TIMES_FILE, str(file))
    else:
        monkeypatch.delenv(pytest_plugin.TIMES_FILE, raising=False)

    phase: str
    for phase in ["setup", "call", "teardown"]:
        pytest_plugin.pytest_runtest_logreport(
            SimpleNamespace(nodeid="a", when=phase, duration=2.5 if phase == "call" else 7)
        )
    config: SimpleNamespace = SimpleNamespace(workerinput={}) if worker else SimpleNamespace()
    pytest_plugin.pytest_sessionfinish(SimpleNamespace(config=config))

    if wanted and not worker:
        assert json.loads(file.read_text()) == {"a": 2.5}
    assert len(list(tmp_path.iterdir())) == (wanted and not worker)


@pytest.mark.parametrize(
    "tests, times, limit, expected",
    [
        # All tests take 20 seconds, of which 2 are not in a test.
        ({"a"}, {"a": 6, "b": 12}, 100, 40),
        ({"a", "b"}, {"a": 6, "b": 12}, 100, 100),
        ({"new"}, {"a": 6, "b": 12}, 100, 10),
        ({"a"}, {"a": 6, "b": 12}, 20, 10),
        ({"a"}, {"a": 6, "b": 12}, 7, 7),
        ({"a"}, {"a": 8, "b": 12}, 100, 40),
        ({"a"}, {"a": 9, "b": 12}, 100, 100),
        ({"a"}, {}, 100, 100),
    ],
    ids=["part", "all", "new test", "minimum", "short", "no rest", "at the same time", "unknown"],
)
def test_timeout_leaves_out_the_time_of_other_tests(
    tests: set[str], times: dict[str, float], limit: float, expected: float
) -> None:
    result: float = selection.time_limit(frozenset(tests), times, 20, limit)
    assert result == pytest.approx(expected)


@pytest.mark.slow
@pytest.mark.parametrize("plugin", [True, False], ids=["plugin works", "plugin is missing"])
@pytest.mark.parametrize("parallel", [False, True])
def test_trials_with_few_tests_get_a_shorter_timeout(
    project: Path, parallel: bool, plugin: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Without the plugin, there are no times, and all trials get the usual timeout."""
    Path("source.py").write_text("def add(a, b):\n    return a + b\n")
    Path("test_source.py").write_text(
        "import source, time\n"
        "def test_slow():\n    time.sleep(1)\n    open('log.txt', 'a').close()\n"
        "def test_add():\n    assert source.add(1, 2) == 3\n"
    )
    record_contexts()
    if not plugin:
        monkeypatch.setattr(pytest_plugin, "__name__", "no_such_plugin")
    monkeypatch.setattr(selection, "MINIMUM_TIMEOUT", 0)
    monkeypatch.setattr(run, "MULTI_PROC_TIMEOUT_BUFFER", 0)
    monkeypatch.setattr(run, "available_processors", lambda: 1)
    timeouts: list[float] = []
    run_with_timeout: Callable[..., int | None] = run.run_with_timeout

    def spy(
        cmds: list[str],
        timeout: float,
        env: Mapping[str, str] | None = None,
        max_memory: int | None = None,
    ) -> int | None:
        timeouts.append(timeout)
        assert pytest_plugin.TIMES_FILE not in os.environ
        return run_with_timeout(cmds, timeout, env)

    monkeypatch.setattr(run, "run_with_timeout", spy)
    options: list[str] = ["-s", "source.py", "-n", "1", "--select"]
    if parallel:
        options.append("--jobs=auto")
    cli.main(cli.cli_args([*options, "-t", shlex.join(PYTEST)], search_config_files=False))

    check: float
    others: list[float]
    check, *others = timeouts  # The check that mutants are loaded runs all tests.
    limit: float
    for limit in others:
        assert limit < check - 4 if plugin else limit == check
    assert others


@pytest.mark.parametrize(
    "code, unchanged, trials, checks",
    [(0, True, 1, 0), (1, True, 1, 1), (1, False, 2, 1), (1, None, 1, 0)],
    ids=["survived", "detected", "tests fail anyway", "no check"],
)
def test_failing_selection_is_checked_on_the_unchanged_code(
    code: int, unchanged: bool | None, trials: int, checks: int
) -> None:
    """If the tests fail without a mutant too, the trial runs again with all tests."""
    environments: list[bool] = []

    def trial_runner(*args: object) -> SimpleNamespace:
        environments.append(selection.EXTRA_VARIABLES.get() is not None)
        return SimpleNamespace(return_code=code)

    passes: mock.Mock | None = None if unchanged is None else mock.Mock(return_value=unchanged)
    genome: Genome = Genome("source.py")
    target: LocIndex = LocIndex("BinOp", 1, 0, ast.Add)
    names: frozenset[str] = frozenset({"a"})
    selection.run_selected_tests(
        trial_runner, {(Path("source.py"), target): names}, genome, target, passes_unchanged=passes
    )

    assert environments == [True, False][:trials]
    if passes:
        assert passes.mock_calls == [mock.call(names)] * checks


@pytest.mark.slow
@pytest.mark.parametrize("parallel", [False, True])
def test_tests_that_depend_on_each_other_give_the_right_result(
    project: Path, parallel: bool
) -> None:
    """The second test fails without the first, which doesn't reach the mutant."""
    Path("source.py").write_text("def add(a, b):\n    return a + b\n")
    Path("test_source.py").write_text(
        "import source\nSTATE = {}\n"
        "def test_first():\n    STATE['a'] = 1\n    open('log.txt', 'a').close()\n"
        "def test_second():\n    assert source.add(STATE['a'], 2) is not None\n"
    )
    record_contexts()
    config: Config = Config(n_locations=1, workers=None if parallel else 1, select_tests=True)
    summary: ResultsSummary = run_mutation_trials(Path("source.py"), PYTEST, config)
    assert [trial.status for trial in summary.results] == ["SURVIVED"] * 6


@pytest.mark.slow
def test_other_tests_do_not_run_for_a_mutant_that_is_detected(project: Path) -> None:
    """The selected test passes on the unchanged code, so its result counts."""
    Path("source.py").write_text("def add(a, b):\n    return a + b\n")
    Path("test_source.py").write_text(
        "import source\n"
        "def test_other():\n    print('other', file=open('log.txt', 'a'))\n"
        "def test_add():\n    assert source.add(1, 2) == 3\n"
    )
    record_contexts()
    config: Config = Config(n_locations=1, select_tests=True)
    summary: ResultsSummary = run_mutation_trials(Path("source.py"), PYTEST, config)
    assert [trial.status for trial in summary.results] == ["DETECTED"] * 6
    # Only the run without a mutant, before the trials, ran the other test.
    assert Path("log.txt").read_text().splitlines() == ["other"]


def test_half_a_line_of_a_stopped_trial_is_ignored(tmp_path: Path) -> None:
    file: Path = tmp_path / "tests.jsonl"
    file.write_text('"a"\n"b"\n"a"\n"tr', encoding="utf-8")
    assert selection.read_failures(file) == ["a", "b"]


def test_only_run_stops_at_a_failure(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PYTEST_ADDOPTS", "-q")
    with selection.only_run(frozenset({"t::a"})):
        options: list[str] = selection.trial_environment()["PYTEST_ADDOPTS"].split()
    assert options == ["-q", "-x", "-p", "mutatest2.pytest_plugin"]


@pytest.mark.parametrize("before", [None, "-q"])
def test_record_coverage_adds_options_for_one_block(
    before: str | None, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    folder: Path = tmp_path / "my code"
    folder.mkdir()
    (folder / "source.py").touch()
    monkeypatch.setenv("PYTEST_ADDOPTS", before or "")
    if before is None:
        monkeypatch.delenv("PYTEST_ADDOPTS")

    source: Path
    for source in [folder, folder / "source.py"]:
        with selection.record_coverage(source):
            options: list[str] = shlex.split(os.environ["PYTEST_ADDOPTS"])
        assert options == [
            *([before] if before else []),
            f"--cov={folder.resolve().as_posix()}",
            "--cov-context=test",
            "--cov-report=",
            "--cov-fail-under=0",
        ]
        assert os.environ.get("PYTEST_ADDOPTS") == before


@pytest.mark.parametrize("installed", [True, False])
def test_can_record_coverage(installed: bool, monkeypatch: pytest.MonkeyPatch) -> None:
    find: mock.Mock = mock.Mock(return_value=object() if installed else None)
    monkeypatch.setattr(importlib.util, "find_spec", find)
    assert selection.can_record_coverage() == installed
    find.assert_called_once_with("pytest_cov")


def test_unreadable_coverage_file_runs_all_tests(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    source: Path = tmp_path / "source.py"
    source.write_text("def add(a, b):\n    return a + b\n")
    coverage_file: Path = tmp_path / ".coverage"
    coverage_file.write_text("not a database")
    genome: Genome = Genome(source, coverage_file=None)
    genome.coverage_file = coverage_file
    location: LocIndex
    [location] = genome.targets
    caplog.set_level(logging.INFO)

    found: dict[tuple[Path, LocIndex], frozenset[str]] = selection.find_tests(
        [GenomeGroupTarget(source, location)], {source: genome}
    )

    assert found == {}
    assert "All tests run" in caplog.text


def test_lines_of_a_statement_over_several_lines_are_in_the_function() -> None:
    source: str = "def f():\n    return (\n        1,\n    )\n"
    assert selection.lines_in_functions(ast.parse(source)) == {2, 3, 4}


def test_find_tests_without_a_coverage_file_for_the_genome(tmp_path: Path) -> None:
    path: Path = tmp_path / "source.py"
    path.write_text("def f():\n    return 1 + 1\n")
    genome: Genome = Genome(path, coverage_file=tmp_path / "gone")
    genome.coverage_file = None
    targets: list[GenomeGroupTarget] = [GenomeGroupTarget(path, t) for t in genome.targets]

    assert selection.find_tests(targets, {path: genome}) == {}


def test_each_location_gets_the_tests_of_its_own_file(project: Path) -> None:
    """The same line number in another file says nothing."""
    data: CoverageData = CoverageData(basename=str(project / ".coverage"))
    paths: list[Path] = [Path("one.py"), Path("two.py"), Path("three.py")]
    column: int
    path: Path
    for column, path in enumerate(paths):
        path.write_text(f"def f(a):\n    return {'-' * column}a + 1\n")
        data.set_context(f"tests.py::test_{path.stem}|run")
        data.add_lines({str(path.resolve()): [2]})
    data.write()
    genomes: GenomeGroup = GenomeGroup()
    for path in paths:
        genomes.add_file(path)

    tests: dict[tuple[Path, LocIndex], frozenset[str]] = selection.find_tests(
        sorted(genomes.targets, key=str), genomes
    )

    assert set(tests) == {(t.source_path, t.loc_idx) for t in genomes.targets}


def test_times_that_the_tests_write_are_kept() -> None:
    times: dict[str, float] = {}
    with selection.record_times(times):
        Path(os.environ[pytest_plugin.TIMES_FILE]).write_text('{"a": 1.5}')

    assert times == {"a": 1.5}


def test_time_limit_keeps_fractions_of_a_second() -> None:
    times: dict[str, float] = {"a": 1.0, "b": 2.0}
    assert selection.time_limit(frozenset({"b"}), times, total=3.0, limit=100) == pytest.approx(
        100 * 2 / 3
    )


@pytest.mark.parametrize("return_code", [1, -9])
@pytest.mark.parametrize("checked", [False, True], ids=["trusted", "checked"])
def test_failing_selection_is_trusted_without_a_check(return_code: int, checked: bool) -> None:
    """The timeout is for the selected tests. A crash is a failure too."""
    path: Path = Path("source.py")
    location: LocIndex = LocIndex("BinOp", 1, 0, ast.Add)
    genome: mock.Mock = mock.Mock(source_file=path)
    runner: mock.Mock = mock.Mock(return_value=mock.Mock(return_code=return_code))
    check: mock.Mock = mock.Mock(return_value=True)

    selection.run_selected_tests(
        runner,
        {(path, location): frozenset({"a"})},
        genome,
        location,
        ast.Sub,
        ["test"],
        10,
        passes_unchanged=check if checked else None,
        limit_for=lambda names: 3,
    )

    runner.assert_called_once_with(genome, location, ast.Sub, ["test"], 3)
    assert check.called == checked


@pytest.mark.parametrize("path", [None, ""])
def test_plugin_writes_no_times_without_a_file(
    path: str | None, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv(pytest_plugin.TIMES_FILE, raising=False)
    if path is not None:
        monkeypatch.setenv(pytest_plugin.TIMES_FILE, path)

    pytest_plugin.pytest_sessionfinish(SimpleNamespace(config=SimpleNamespace()))

    assert not list(tmp_path.iterdir())
