"""Tests for the cli module."""

import argparse
import contextlib
import importlib.metadata
import itertools
import json
import logging
import os
import sys
import tempfile
from collections.abc import Callable
from datetime import timedelta
from pathlib import Path
from textwrap import dedent
from typing import Any, Final, NamedTuple, TextIO
from unittest import mock

import hypothesis.strategies as st
import pytest
from freezegun import freeze_time
from hypothesis import given

import mutatest2.cli
from mutatest2 import cli, report, rerun, run, selection
from mutatest2.cli import RunMode, SurvivingMutantException, TrialTimes
from mutatest2.run import (
    BaselineTestException,
    Config,
    MutantReport,
    MutantTrialResult,
    ResultsSummary,
)
from mutatest2.tests.conftest import MockArgs
from mutatest2.transformers import CATEGORIES


@pytest.fixture(scope="module")
def mock_TrialTimes() -> TrialTimes:
    """Mock Trial Time fixture for the CLI."""
    return TrialTimes(
        clean_trial_1=timedelta(days=0, seconds=6, microseconds=0),
        clean_trial_2=timedelta(days=0, seconds=6, microseconds=0),
        mutation_trials=timedelta(days=0, seconds=6, microseconds=0),
    )


@pytest.mark.parametrize(
    "mode, bos, boe, bou",
    [
        ("f", False, True, True),
        ("s", True, True, True),
        ("x", False, True, True),  # invalid entry defaults to same as 'f'
    ],
)
def test_RunMode(mode: str, bos: bool, boe: bool, bou: bool) -> None:
    """Various run mode configurations based onv v0.1.0 settings."""
    result: RunMode = RunMode(mode)

    assert result.break_on_survival == bos
    assert result.break_on_error == boe
    assert result.break_on_unknown == bou


def test_get_src_location_pkg(monkeypatch: pytest.MonkeyPatch) -> None:
    """Mock a multiple package scenario, only the first one is used."""

    def mock_find_packages(*args: object, **kwargs: object) -> list[str]:
        return ["srcdir", "secondsrcdir"]

    # because I use: from setuptools import find_packages
    # therefore the mock of the imported instance
    monkeypatch.setattr(mutatest2.cli, "find_packages", mock_find_packages)

    result: Path = cli.get_src_location()
    assert result.name == "srcdir"


def test_get_src_location_error(monkeypatch: pytest.MonkeyPatch) -> None:
    """Mock a missing package scenario, FileNotFoundError is raised."""

    def mock_find_packages(*args: object, **kwargs: object) -> list[str]:
        return []

    # because I use: from setuptools import find_packages
    # therefore the mock of the imported instance
    monkeypatch.setattr(mutatest2.cli, "find_packages", mock_find_packages)

    with pytest.raises(FileNotFoundError):
        _: Path = cli.get_src_location()


def test_get_src_location_missing_file(monkeypatch: pytest.MonkeyPatch) -> None:
    """If a missing file is passed an exception is raised."""

    with pytest.raises(FileNotFoundError):
        _: Path = cli.get_src_location(Path("/tmp/filethatdoesnotexist/sdf/asdf/23rjsdfu.py"))


def test_get_src_location_file(monkeypatch: pytest.MonkeyPatch, binop_file: Path) -> None:
    """If an existing file is passed it is returned without modification."""
    result: Path = cli.get_src_location(binop_file)
    assert result.resolve() == binop_file.resolve()


class MockOpSet(NamedTuple):
    category: str


EXPECTED_CATEGORIES: Final[list[str]] = ["a", "b", "c", "d", "e"]


@pytest.fixture
def mock_get_compatible_sets(monkeypatch: pytest.MonkeyPatch) -> None:
    """Mock for compatible operations to return basic list of single letter values."""

    def mock_comp_sets(*args: object, **kwargs: object) -> list[MockOpSet]:
        categories: list[str] = EXPECTED_CATEGORIES
        return [MockOpSet(c) for c in categories]

    monkeypatch.setattr(mutatest2.cli.transformers, "get_compatible_operation_sets", mock_comp_sets)


def test_selected_categories_empty_lists(mock_get_compatible_sets: None) -> None:
    """Empty lists should be the full set."""
    result: list[str] = cli.selected_categories([], [])
    assert sorted(result) == sorted(EXPECTED_CATEGORIES)


def test_selected_categories_wlist(mock_get_compatible_sets: None) -> None:
    """Only categories are only selections."""
    only: list[str] = ["a", "b"]
    result: list[str] = cli.selected_categories(only, [])
    assert sorted(result) == sorted(only)


def test_selected_categories_blist(mock_get_compatible_sets: None) -> None:
    """Skipped categories are the inverse selection."""
    skipped: list[str] = ["a", "b", "c"]
    result: list[str] = cli.selected_categories([], skipped)
    assert sorted(result) == sorted(["d", "e"])


def test_selected_categories_wblist(mock_get_compatible_sets: None) -> None:
    """Mixing skip/only list results in the differentiated set."""
    only: list[str] = ["a", "b"]
    skip: list[str] = ["a"]
    result: list[str] = cli.selected_categories(only, skip)
    assert result == ["b"]


def test_selected_categories_wblist_long(mock_get_compatible_sets: None) -> None:
    """Mixing skip/only list results in the differentiated set if blist is longer."""
    only: list[str] = ["a", "b"]
    skip: list[str] = ["a", "d", "e"]
    result: list[str] = cli.selected_categories(only, skip)
    assert result == ["b"]


def test_exception_raised(mock_trial_results: list[MutantTrialResult]) -> None:
    """Mock trials results should have 1 survivor"""
    with pytest.raises(SurvivingMutantException):
        cli.exception_processing(1, mock_trial_results)


def test_exception_not_raised(mock_trial_results: list[MutantTrialResult]) -> None:
    """Mock trials results should have 1 survivor"""
    cli.exception_processing(5, mock_trial_results)


@freeze_time("2019-01-01")
def test_main(
    monkeypatch: pytest.MonkeyPatch,
    mock_args: MockArgs,
    mock_results_summary: ResultsSummary,
    tmp_path: Path,
) -> None:
    """As of v0.1.0, if the report structure changes this will need to be updated."""
    monkeypatch.chdir(tmp_path)  # Or it rewrites the .coverage file of this repository.
    expected_final_report: str = dedent(
        """\
        mutatest2 diagnostic summary
        ============================
         - Source location: {src_loc}
         - Test commands: ['pytest']
         - Mode: s
         - Excluded files: ['__init__.py']
         - N locations input: 10
         - Random seed: 314

        Random sample details
        ---------------------
         - Total locations mutated: 4
         - Total locations identified: 4
         - Locations skipped because of a comment: 0


        Running time details
        --------------------
         - Clean trial run time: 0:00:01.000002
         - Mutation trials total run time: 0:00:06

        Overall mutation trial summary
        ==============================
         - SURVIVED: 1
         - DETECTED: 1
         - ERROR: 1
         - TIMEOUT: 1
         - UNKNOWN: 1
         - TOTAL RUNS: 5
         - RUN DATETIME: 2019-01-01 00:00:00+00:00


        Mutations by result status
        ==========================


        SURVIVED
        --------
         - src.py: line 1
           - (c: 2) mutation from + to *


        TIMEOUT
        -------
         - src.py: (l: 1, c: 2) - mutation from + to *


        DETECTED
        --------
         - src.py: (l: 1, c: 2) - mutation from + to *


        ERROR
        -----
         - src.py: (l: 1, c: 2) - mutation from + to *


        UNKNOWN
        -------
         - src.py: (l: 1, c: 2) - mutation from + to *"""
    ).format_map({"src_loc": mock_args.src.resolve()})

    def mock_clean_trial(*args: object, **kwargs: object) -> timedelta:
        return timedelta(days=0, seconds=1, microseconds=2)

    def mock_run_mutation_trials(*args: object, **kwargs: object) -> ResultsSummary:
        return mock_results_summary

    def mock_cli_args(*args: object, **kwargs: object) -> MockArgs:
        return mock_args

    monkeypatch.setattr(mutatest2.cli.run, "first_test_run", mock_clean_trial)
    monkeypatch.setattr(mutatest2.cli.run, "run_mutation_trials", mock_run_mutation_trials)
    monkeypatch.setattr(mutatest2.cli.run, "check_mutants_are_loaded", lambda **kwargs: None)

    monkeypatch.delenv("SOURCE_DATE_EPOCH", raising=False)
    monkeypatch.setattr(mutatest2.cli, "cli_args", mock_cli_args)

    cli.cli_main()

    f: TextIO
    with open(mock_args.output) as f:
        results: str = f.read()
        assert results == expected_final_report


def test_expected_arg_attrs() -> None:
    """With an empty list we should always get args with the specified attributes."""
    args: argparse.Namespace = cli.cli_args([])
    expected_args: list[str] = [
        "exclude",
        "mode",
        "nlocations",
        "output",
        "rseed",
        "src",
        "testcmds",
        "debug",
        "nocov",
    ]
    e: str
    for e in expected_args:
        assert hasattr(args, e)


####################################################################################################
# PROPERTY TESTS
####################################################################################################


# no arguments, so no given assumption
def test_cli_epilog_invariant() -> None:
    """Property:
    1. cli-epilog always returns a string value for screen printing
    """
    result: str = cli.cli_epilog()
    assert isinstance(result, str)
    assert len(result) > 1


@given(st.integers(), st.integers())
def test_cli_summary_report_invariant(
    mock_args: MockArgs, mock_TrialTimes: TrialTimes, lm: int, li: int
) -> None:
    """Property:
    1. cli_summary report returns a valid string without errors given any set of integers for
    locs_mutated and locs_identified.
    """

    results: str = cli.cli_summary_report(
        src_loc=Path("file.py"),
        args=mock_args,
        locs_mutated=lm,
        locs_identified=li,
        runtimes=mock_TrialTimes,
    )

    assert isinstance(results, str)
    assert len(results) > 1


@pytest.mark.parametrize("n", ["--nlocations", "-n", "-rseed", "-r"])
@given(st.integers(max_value=-1))
def test_syserror_negative_n_and_rseed(n: str, i: int) -> None:
    """Property:
    1. Given a negative n-value a SystemExit is raised.
    """
    with pytest.raises(SystemExit):
        _: argparse.Namespace = cli.cli_args([n, f"{i}"])


def test_find_packages(tmp_path: Path) -> None:
    """Packages are sorted by name, and folders of tests come last."""
    name: str
    for name in ["zebra", "tests", "apple", "not-a-package"]:
        (tmp_path / name).mkdir()
        (tmp_path / name / "__init__.py").touch()
    (tmp_path / "docs").mkdir()

    assert cli.find_packages(tmp_path) == ["apple", "zebra", "tests"]


def test_help_names_version_license_and_authors() -> None:
    """The help text credits the original author and the maintainer."""
    text: str = cli.cli_parser().format_help()

    assert f"Version: {importlib.metadata.version('mutatest2')}" in text
    assert "License: MIT" in text
    assert "Evan Kepner" in text
    assert "Vaibhav Karve" in text


@pytest.mark.parametrize(
    "arguments, message",
    [
        (["--exception", "0"], "must be a non-zero positive integer"),
        (["--nlocations", "0"], "must be a non-zero positive integer"),
        (["--nlocations=-5"], "must be a non-zero positive integer"),
        (["--nlocations=-5%"], "a percentage such as 25%, or all"),
        (["--nlocations", "0%"], "a percentage such as 25%, or all"),
        (["--nlocations", "100.1%"], "a percentage such as 25%, or all"),
        (["--nlocations", "nan%"], "a percentage such as 25%, or all"),
        (["--nlocations", "some"], "a percentage such as 25%, or all"),
        (["--timeout_factor", "0.5"], "must be a number no smaller than 1"),
        (["--timeout_factor", "nan"], "must be a number no smaller than 1"),
        (["--timeout_factor", "some"], "must be a number no smaller than 1"),
        (["--jobs", "some"], "must be a non-zero positive integer or auto"),
        (["--jobs", "0"], "must be a non-zero positive integer or auto"),
        (["--only", "zz"], "invalid choice: 'zz'"),
        (["--skip", "bn", "zz"], "invalid choice: 'zz'"),
    ],
)
def test_invalid_arguments_stop_with_a_message(
    arguments: list[str], message: str, capsys: pytest.CaptureFixture[str]
) -> None:
    """Invalid values are reported by the parser."""
    with pytest.raises(SystemExit):
        cli.cli_args(arguments, search_config_files=False)
    assert message in capsys.readouterr().err


def test_main_passes_categories_and_checks_survivors(
    monkeypatch: pytest.MonkeyPatch,
    mock_args: MockArgs,
    mock_results_summary: ResultsSummary,
    tmp_path: Path,
) -> None:
    """The categories reach the trials, no report is written, and survivors raise."""
    monkeypatch.chdir(tmp_path)  # Or it rewrites the .coverage file of this repository.
    configs: list[Config] = []

    def mock_run_mutation_trials(
        src_loc: Path, test_cmds: list[str], config: Config
    ) -> ResultsSummary:
        configs.append(config)
        return mock_results_summary

    monkeypatch.setattr(mutatest2.cli.run, "first_test_run", lambda **kwargs: timedelta(seconds=3))
    monkeypatch.setattr(mutatest2.cli.run, "run_mutation_trials", mock_run_mutation_trials)
    monkeypatch.setattr(mutatest2.cli.run, "check_mutants_are_loaded", lambda **kwargs: None)
    args: MockArgs = mock_args._replace(only=["bn", "cp"], skip=["cp"], output=None, exception=1)

    with pytest.raises(SurvivingMutantException):
        cli.main(args)

    config: Config
    [config] = configs
    assert config.filter_codes == ["bn"]
    assert config.max_runtime == mock_args.timeout_factor * 3


def test_valid_arguments_are_stored() -> None:
    """Values that pass the checks are kept. Naming no category is the same as the default."""
    args: argparse.Namespace = cli.cli_args(
        ["--nlocations", "7", "--only", "--skip", "bn"], search_config_files=False
    )

    assert args.nlocations == 7
    assert args.only == []
    assert args.skip == ["bn"]


@pytest.mark.parametrize(
    "only, skip, expected",
    [([], [], []), (["bn"], [], ["bn"]), ([], sorted(set(CATEGORIES.values()) - {"cp"}), ["cp"])],
    ids=["neither", "only", "skip"],
)
def test_main_filters_categories_only_if_asked(
    monkeypatch: pytest.MonkeyPatch,
    mock_args: MockArgs,
    mock_results_summary: ResultsSummary,
    only: list[str],
    skip: list[str],
    expected: list[str],
    tmp_path: Path,
) -> None:
    """Without a choice of categories there is no filter."""
    monkeypatch.chdir(tmp_path)  # Or it rewrites the .coverage file of this repository.
    configs: list[Config] = []

    def mock_run_mutation_trials(
        src_loc: Path, test_cmds: list[str], config: Config
    ) -> ResultsSummary:
        configs.append(config)
        return mock_results_summary

    monkeypatch.setattr(mutatest2.cli.run, "first_test_run", lambda **kwargs: timedelta(seconds=3))
    monkeypatch.setattr(mutatest2.cli.run, "run_mutation_trials", mock_run_mutation_trials)
    monkeypatch.setattr(mutatest2.cli.run, "check_mutants_are_loaded", lambda **kwargs: None)

    cli.main(mock_args._replace(only=only, skip=skip, output=None))

    assert configs[0].filter_codes == expected


@pytest.mark.parametrize("survivors, tolerance, stops", [(1, 2, False), (2, 2, True), (3, 2, True)])
def test_survivor_tolerance(
    survivors: int, tolerance: int, stops: bool, mock_Mutant: MutantReport
) -> None:
    """The run fails from the given number of survivors on."""
    results: list[MutantTrialResult] = [MutantTrialResult(mock_Mutant, return_code=0)] * survivors

    with pytest.raises(SurvivingMutantException) if stops else contextlib.nullcontext():
        cli.exception_processing(tolerance, results)


def test_timeout_factor_limits() -> None:
    """The limits themselves are allowed."""
    assert cli.cli_args(["--timeout_factor", "1"], search_config_files=False).timeout_factor == 1


def test_config_files_can_be_ignored(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The config file is not read if it is turned off."""
    (tmp_path / "pyproject.toml").write_text("[tool.mutatest2]\nspread = true\n")
    monkeypatch.chdir(tmp_path)

    assert cli.cli_args([]).spread
    assert not cli.cli_args([], search_config_files=False).spread


@pytest.mark.parametrize(
    "options, expected",
    [
        ([], {"SECRET", "NEEDED", "LC_ALL", "PATH"}),
        (["--cleanenv"], {"LC_ALL", "PATH"}),
        (["--cleanenv", "--keepenv", "NEEDED"], {"NEEDED", "LC_ALL", "PATH"}),
    ],
)
def test_clean_environment_hides_variables_from_the_tests(
    options: list[str], expected: set[str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Both the runs without a mutant and the trials see only the variables that are kept."""
    monkeypatch.chdir(tmp_path)
    Path("source.py").write_text("a = 1 < 2\n")
    Path("command.py").write_text(
        "import os, source\nwith open('names.txt', 'a') as f:\n    print(*os.environ, file=f)\n"
    )
    environment: dict[str, str] = {
        "SECRET": "1",
        "NEEDED": "1",
        "LC_ALL": "C",
        "PATH": os.environ["PATH"],
    }
    command: str = f'"{Path(sys.executable).as_posix()}" command.py'
    with mock.patch.dict(os.environ, environment):  # Restores all variables afterward.
        cli.main(cli.cli_args(["-s", "source.py", "-t", command, "-n", "1", *options]))

    runs: list[set[str]] = [
        set(line.split()) for line in Path("names.txt").read_text().splitlines()
    ]
    assert len(runs) == 2
    names: set[str]
    for names in runs:
        assert names & set(environment) == expected


def test_variables_to_keep_can_be_set_in_a_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    Path("pyproject.toml").write_text(
        "[tool.mutatest2]\ncleanenv = true\nkeepenv = ['ONE', 'TWO']\n"
    )
    args: argparse.Namespace = cli.cli_args([])
    assert args.cleanenv
    assert args.keepenv == ["ONE", "TWO"]


@pytest.mark.parametrize("option", ["rseed", "exception"])
def test_positive_numbers_are_accepted(option: str) -> None:
    args: argparse.Namespace = cli.cli_args([f"--{option}", "1"], search_config_files=False)
    assert getattr(args, option) == 1


@pytest.mark.usefixtures("default_pycache")
@pytest.mark.parametrize(
    "value, shown, locations",
    [("2", "2", 2), ("50%", "50%", 2), ("1%", "1%", 1), ("100%", "100%", 4), ("ALL", "all", 4)],
)
@pytest.mark.parametrize("parallel", [False, True])
def test_number_of_locations(
    value: str,
    shown: str,
    locations: int,
    parallel: bool,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(cli.run, "available_processors", lambda: 2)
    Path("source.py").write_text("a = 1 + 2\nb = 1 + 2\nc = 1 + 2\nd = 1 + 2\n")
    Path("pyproject.toml").write_text(f"[tool.mutatest2]\nnlocations = '{value}'\n")
    command: str = f'"{Path(sys.executable).as_posix()}" -c "import source; source.a // 3 or 1 / 0"'
    options: list[str] = ["-s", "source.py", "-t", command, "--nocov", "-o", "r.rst"]

    cli.main(cli.cli_args([*options, "--jobs=auto"] if parallel else options))

    text: str = Path("r.rst").read_text()
    assert f" - N locations input: {shown}\n" in text
    assert f" - Total locations mutated: {locations}\n" in text


@pytest.mark.parametrize("name", ["report.json", "REPORT.JSON", "report.rst", "report"])
def test_report_format_follows_the_name_of_the_file(
    name: str, tmp_path: Path, mock_args: MockArgs, mock_results_summary: ResultsSummary
) -> None:
    args: argparse.Namespace = argparse.Namespace(**vars(mock_args))
    args.output = str(tmp_path / name)

    cli.report_results(
        tmp_path,
        args,
        mock_results_summary,
        cli.TrialTimes(timedelta(seconds=1), None, timedelta(seconds=2)),
    )

    text: str = (tmp_path / name).read_text(encoding="utf-8")
    if name.lower().endswith(".json"):
        report: dict[str, Any] = json.loads(text)
        assert report["source"] == str(tmp_path.resolve())
        assert report["excluded"] == ["__init__.py"]
        assert report["seed"] == 314
        assert report["version"] == importlib.metadata.version("mutatest2")
        assert len(report["results"]) == 5
    else:
        assert text.startswith("mutatest2 diagnostic summary")


@pytest.mark.parametrize("options, spread", [([], False), (["--spread"], True)])
def test_spread_option(
    options: list[str], spread: bool, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    Path("source.py").write_text("a = 1 + 2\n")
    trials: mock.Mock = mock.Mock(side_effect=BaselineTestException)
    monkeypatch.setattr(cli.run, "first_test_run", mock.Mock(return_value=timedelta(seconds=1)))
    monkeypatch.setattr(cli.run, "check_mutants_are_loaded", mock.Mock())
    monkeypatch.setattr(cli.run, "run_mutation_trials", trials)

    with pytest.raises(BaselineTestException):
        cli.main(cli.cli_args(["-s", "source.py", *options], search_config_files=False))

    assert trials.call_args.kwargs["config"].spread is spread


def write_record(*names: str) -> None:
    """Do what the plugin does in a test run."""
    record: Path = Path(os.environ[selection.RECORD_VARIABLE])
    record.write_text("".join(json.dumps(name) + "\n" for name in names), encoding="utf-8")


@pytest.mark.parametrize(
    "names, expected",
    [
        (["test_a.py::test_b[x y]"], "--deselect 'test_a.py::test_b[x y]'"),
        ([], "so one of them may be flaky"),
    ],
    ids=["named", "no plugin"],
)
def test_a_flaky_test_is_named_and_the_run_goes_on(
    names: list[str],
    expected: str,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    monkeypatch.setenv("PYTEST_ADDOPTS", "")
    monkeypatch.setenv("PYTHONPATH", "")
    calls: list[str] = []

    def fail_once() -> timedelta:
        calls.append(os.environ["PYTEST_ADDOPTS"])
        if len(calls) == 1:
            write_record(*names * 2)
            raise BaselineTestException
        return timedelta(seconds=len(calls))

    assert cli.stop_at_first_failure(fail_once) == timedelta(seconds=2)

    assert calls[0] == calls[1]
    assert selection.RECORD_VARIABLE not in os.environ
    assert expected in caplog.text


@pytest.mark.parametrize("names", [["test_a.py::test_b"], []], ids=["named", "no plugin"])
def test_tests_that_always_fail_are_named(
    names: list[str], monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setenv("PYTEST_ADDOPTS", "")
    monkeypatch.setenv("PYTHONPATH", "")
    calls: list[bool] = []

    def always_fail() -> timedelta:
        if not calls:
            write_record(*names)
        calls.append(True)
        raise BaselineTestException

    # As with --quiet.
    caplog.set_level(logging.WARNING)
    with pytest.raises(BaselineTestException):
        cli.stop_at_first_failure(always_fail)

    assert len(calls) == 4
    assert ("Failed in the first run:\ntest_a.py::test_b" in caplog.text) == bool(names)


@pytest.mark.slow
def test_a_real_flaky_test_is_named_with_quiet(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("PYTEST_ADDOPTS", "")
    Path("source.py").write_text("def add(a, b):\n    return a + b\n")
    Path("test_source.py").write_text(
        "from pathlib import Path\n\nimport source\n\n\n"
        "def test_add():\n    assert source.add(1, 2) == 3\n\n\n"
        "def test_flaky():\n"
        "    seen = Path('seen')\n"
        "    first = not seen.exists()\n"
        "    seen.touch()\n"
        "    assert not first\n"
    )
    command: str = f'"{Path(sys.executable).as_posix()}" -m pytest -q'
    options: list[str] = ["-s", "source.py", "-t", command, "-m", "f", "--nocov", "--quiet"]

    cli.main(cli.cli_args(options, search_config_files=False))

    assert "--deselect test_source.py::test_flaky" in caplog.text


def test_failing_tests_stop_the_run_with_a_message(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capfd: pytest.CaptureFixture[str]
) -> None:
    """The user sees why the run stopped, without a traceback."""
    monkeypatch.chdir(tmp_path)
    Path("source.py").touch()
    command: str = f'"{Path(sys.executable).as_posix()}" -c "exit(7)"'
    monkeypatch.setattr(sys, "argv", ["mutatest2", "-s", "source.py", "-t", command])

    stop: pytest.ExceptionInfo[SystemExit]
    with pytest.raises(SystemExit) as stop:
        cli.cli_main()

    message: str = str(stop.value)
    assert "tests fail without any mutation (exit code 7)" in message
    assert message.endswith("-c 'exit(7)'")


@pytest.mark.parametrize("options", [[], ["--testcmds", "pytest"]])
def test_settings_that_come_from_a_file_are_shown(
    options: list[str],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Somebody else may have written the file, so show which command it is about to run."""
    monkeypatch.chdir(tmp_path)
    Path("pyproject.toml").write_text(
        "[tool.mutatest2]\ntestcmds = \"rm -r 'my files'\"\noutput = 'notes.txt'\n"
    )
    caplog.set_level("INFO", logger="mutatest2.cli")

    cli.log_commands_and_output(cli.cli_args(options))

    source: str = f" (set in {tmp_path.resolve() / 'pyproject.toml'})"
    assert caplog.messages == [
        "Test command: pytest" if options else f"Test command: rm -r 'my files'{source}",
        f"Report file: {Path('notes.txt').resolve()}{source}",
    ]


def test_settings_are_shown_before_the_first_test_run(
    mock_args: MockArgs, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    def stop(**kwargs: object) -> None:
        raise KeyboardInterrupt

    monkeypatch.setattr(mutatest2.cli.run, "first_test_run", stop)
    caplog.set_level("INFO", logger="mutatest2.cli")
    with pytest.raises(KeyboardInterrupt):
        cli.main(mock_args)
    assert "Test command: pytest" in caplog.messages


@pytest.mark.parametrize("parallel", [False, True])
def test_run_stops_if_the_tests_do_not_load_the_mutants(
    parallel: bool, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """With -O, Python uses other cache files. Without the check, all mutants would survive."""
    monkeypatch.chdir(tmp_path)
    Path("source.py").write_text("a = 1 + 2\n")
    trials: mock.Mock = mock.Mock()
    monkeypatch.setattr(mutatest2.cli.run, "run_mutation_trials", trials)
    command: str = f'"{Path(sys.executable).as_posix()}" -O -c "import source"'
    options: list[str] = ["-s", "source.py", "-t", command, "--nocov"] + ["--jobs=auto"] * parallel

    with pytest.raises(BaselineTestException, match="broken on purpose"):
        cli.main(cli.cli_args(options, search_config_files=False))

    trials.assert_not_called()


@pytest.mark.slow
@pytest.mark.usefixtures("default_pycache")
def test_pytest_stops_at_the_first_failure(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Both tests detect every mutant, and only the first one runs. Other options still count."""
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("PYTEST_ADDOPTS", "--strict-markers")
    Path("source.py").write_text("def add(a, b):\n    return a + b\n")
    Path("test_source.py").write_text(
        "import source\n\n\ndef count(name):\n    print(name, file=open('log.txt', 'a'))\n\n\n"
        "def test_1(pytestconfig):\n    count(pytestconfig.option.strict_markers)\n"
        "    assert source.add(1, 2) == 3\n\n\n"
        "def test_2():\n    count(2)\n    assert source.add(1, 2) == 3\n"
    )
    command: str = f'"{Path(sys.executable).as_posix()}" -m pytest -q'
    options: list[str] = ["-s", "source.py", "-t", command, "-m", "f", "--nocov"]
    # Selection would leave tests out, and add its own options.
    options += ["--no-select"]

    cli.main(cli.cli_args(options, search_config_files=False))

    # The unchanged tests run before the 6 trials.
    assert Path("log.txt").read_text().split() == ["True", "2"] + ["True"] * 6
    assert not Path(".pytest_cache").exists()


@pytest.mark.usefixtures("default_pycache")
@pytest.mark.parametrize("before", ["", "--strict-markers"])
def test_tests_that_fail_with_the_options_run_without_them(
    before: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("PYTEST_ADDOPTS", before)
    Path("source.py").write_text("a = 1 + 2\n")
    Path("command.py").write_text(
        "import os, source, sys\n"
        "options = os.environ['PYTEST_ADDOPTS']\n"
        "print(options, file=open('log.txt', 'a'))\n"
        "sys.exit('-x' in options)\n"
    )
    command: str = f'"{Path(sys.executable).as_posix()}" command.py'

    # Recording coverage would add an option that this is not about.
    options: list[str] = ["-s", "source.py", "-t", command, "--nocov", "--no-select"]
    cli.main(cli.cli_args(options, search_config_files=False))

    runs: list[str] = Path("log.txt").read_text().splitlines()
    # Each step may run the tests more than once, so only the order of the options counts.
    assert [options for options, _ in itertools.groupby(runs)] == [
        f"{before} -x -p no:cacheprovider -p mutatest2_exit_plugin".strip(),
        f"{before} -x -p no:cacheprovider".strip(),
        before,
    ]


@pytest.mark.parametrize("path", [None, "", "library"], ids=["unset", "empty", "set"])
def test_plugin_folder_is_on_the_path_only_while_the_tests_pass_with_it(
    path: str | None, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("PYTEST_ADDOPTS", "")
    monkeypatch.setenv("PYTHONPATH", path or "")
    if path is None:
        monkeypatch.delenv("PYTHONPATH")
    paths: list[str | None] = []

    def run_tests() -> timedelta:
        paths.append(os.environ.get("PYTHONPATH"))
        return timedelta(seconds=1)

    cli.stop_at_first_failure(run_tests)
    folder: str = str(cli.PLUGIN_FOLDER)
    assert paths == [os.pathsep.join([path, folder]) if path else folder]

    def fail_with_the_plugin() -> timedelta:
        if cli.EXIT_PLUGIN in os.environ["PYTEST_ADDOPTS"]:
            raise BaselineTestException
        return run_tests()

    monkeypatch.setenv("PYTEST_ADDOPTS", "")
    monkeypatch.setenv("PYTHONPATH", path or "")
    if path is None:
        monkeypatch.delenv("PYTHONPATH")
    cli.stop_at_first_failure(fail_with_the_plugin)
    assert paths[-1] == path


@pytest.mark.slow
def test_only_covered_locations_are_mutated(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The first test run records the coverage, and nothing may change it before the trials."""
    monkeypatch.chdir(tmp_path)
    name: str
    for name in [name for name in os.environ if name.startswith(("COV", "PYTEST"))]:
        monkeypatch.delenv(name)
    Path("source.py").write_text(
        "def add(a, b):\n    return a + b\n\n\ndef unused(a, b):\n    return a - b\n"
    )
    Path("test_source.py").write_text(
        "import source\n\n\ndef test_add():\n    assert source.add(1, 2) == 3\n"
    )
    command: str = f'"{Path(sys.executable).as_posix()}" -m pytest -q --cov=source'
    options: list[str] = ["-s", "source.py", "-t", command, "-m", "f", "-o", "report.rst"]

    cli.main(cli.cli_args(options, search_config_files=False))

    report: str = Path("report.rst").read_text()
    assert " - DETECTED: 6\n - TOTAL RUNS: 6\n" in report
    assert " - Mutation coverage: 50% (1 of 2 locations)\n" in report
    assert " - Locations checked: 100% (2 of 2)\n" in report


@pytest.mark.parametrize("name", ["report.rst", "report.json"])
def test_reports_have_the_mutation_metrics(
    name: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Both kinds of report say how much of the code the tests protect."""
    monkeypatch.chdir(tmp_path)
    Path("source.py").write_text("a = 1 + 2\n")
    command: str = f'"{Path(sys.executable).as_posix()}" -c "import source; assert source.a == 3"'
    options: list[str] = ["-s", "source.py", "-t", command, "--nocov", "--only", "bn", "-o", name]

    cli.main(cli.cli_args(options, search_config_files=False))

    text: str = Path(name).read_text()
    if name.endswith(".json"):
        metrics: dict[str, Any] = json.loads(text)["metrics"]
        assert (metrics["total"], metrics["locations_checked"]) == (1, 100)
        assert metrics["categories"] == ["bn"]
    else:
        assert " - Locations checked: 100% (1 of 1)\n - Only counts the categories: bn\n" in text


def test_nothing_comes_from_a_file_without_a_file() -> None:
    assert cli.cli_args(["-n", "3"], search_config_files=False).set_in_file == {}


@pytest.mark.parametrize("exit_code", [0, 7])
@pytest.mark.parametrize("parallel", [False, True])
def test_quiet_run_prints_neither_the_command_nor_its_output(
    exit_code: int,
    parallel: bool,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capfd: pytest.CaptureFixture[str],
) -> None:
    """Both can contain secrets, which would end up in the logs of a CI service."""
    monkeypatch.chdir(tmp_path)
    Path("source.py").write_text("a = 1 + 2\n")
    code: str = (
        "import sys, source; print('printed'); print('printed', file=sys.stderr); "
        f"sys.exit({exit_code})"
    )
    command: str = f'"{Path(sys.executable).as_posix()}" -c "{code}" password'
    options: list[str] = ["-s", "source.py", "-t", command, "-n", "1", "--nocov"] + [
        "--jobs=auto"
    ] * parallel

    # Without this, pytest's own handler stays in place and nothing sets the level.
    monkeypatch.setattr(logging.root, "handlers", [])
    monkeypatch.setattr(logging.root, "level", logging.WARNING)
    # A terminal would get a progress bar.
    monkeypatch.setattr(sys.stderr, "isatty", lambda: True)
    monkeypatch.setattr(sys, "argv", ["mutatest2", "--quiet", *options])
    if exit_code:
        stop: pytest.ExceptionInfo[SystemExit]
        with pytest.raises(SystemExit) as stop:
            cli.cli_main()
        assert "exit code 7" in str(stop.value)
        assert "without --quiet" in str(stop.value)
        assert "password" not in str(stop.value)
    else:
        cli.cli_main()

    assert capfd.readouterr() == ("", "")


def test_quiet_and_debug_exclude_each_other(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit):
        cli.cli_args(["--quiet", "--debug"], search_config_files=False)
    assert "not allowed with" in capsys.readouterr().err


####################################################################################################
# SETTINGS IN PYPROJECT.TOML
####################################################################################################

WORDS: Final[st.SearchStrategy[str]] = st.text("abc-./ =", min_size=1).filter(str.strip)
CODES: Final[st.SearchStrategy[list[str]]] = st.lists(st.sampled_from(sorted(CATEGORIES.values())))
SETTINGS: Final[st.SearchStrategy[dict[str, Any]]] = st.fixed_dictionaries(
    {},
    optional={
        "skip": CODES,
        "only": CODES,
        "exclude": st.lists(WORDS),
        "keepenv": st.lists(WORDS),
        "mode": st.sampled_from(["f", "s"]),
        "nlocations": st.integers(1, 1000),
        "timeout_factor": st.floats(1, 100),
        "output": WORDS,
        "testcmds": WORDS,
        "spread": st.booleans(),
        "select": st.booleans(),
    },
)


def options_for(settings: dict[str, Any]) -> list[str]:
    """Write settings as a user would on the command line."""
    options: list[str] = []
    name: str
    value: Any
    for name, value in settings.items():
        if name in {"skip", "only"}:
            options += [f"--{name}", *value]
        elif isinstance(value, list):
            options += [f"--{name}={item}" for item in value]
        elif value is True:
            options.append(f"--{name}")
        elif value is False and name == "select":
            options.append("--no-select")
        elif value is not False:
            options.append(f"--{name}={value}")
    return options


def write_pyproject(settings: dict[str, Any]) -> None:
    """Write settings to the current folder. JSON values of these types are valid TOML."""
    lines: list[str] = [f"{name} = {json.dumps(value)}" for name, value in settings.items()]
    Path("pyproject.toml").write_text("\n".join(["[tool.mutatest2]", *lines]))


def without_source(args: argparse.Namespace) -> dict[str, Any]:
    return {name: value for name, value in vars(args).items() if name != "set_in_file"}


@given(settings=SETTINGS)
def test_settings_in_pyproject_mean_the_same_as_options(settings: dict[str, Any]) -> None:
    folder: str
    with tempfile.TemporaryDirectory() as folder, contextlib.chdir(folder):
        expected: argparse.Namespace = cli.cli_args(options_for(settings))
        write_pyproject(settings)
        assert without_source(cli.cli_args([])) == without_source(expected)


@given(in_file=SETTINGS, in_command=SETTINGS)
def test_options_replace_settings_in_pyproject(
    in_file: dict[str, Any], in_command: dict[str, Any]
) -> None:
    """Lists are replaced as a whole. An empty list or a false flag can't be given as an option."""
    options: list[str] = options_for(in_command)
    given_names: set[str] = {
        name for name, value in in_command.items() if value or name in {"skip", "only"}
    }
    folder: str
    with tempfile.TemporaryDirectory() as folder, contextlib.chdir(folder):
        expected: argparse.Namespace = cli.cli_args(
            options_for({k: v for k, v in in_file.items() if k not in given_names}) + options
        )
        write_pyproject(in_file)
        result: argparse.Namespace = cli.cli_args(options)
        assert without_source(result) == without_source(expected)
        assert not given_names & result.set_in_file.keys()


@pytest.mark.parametrize("options", [["-n", "1"], ["-n1"], ["--nlocations=1"], ["--nloc", "1"]])
def test_every_spelling_of_an_option_replaces_the_setting(
    options: list[str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    Path("pyproject.toml").write_text("[tool.mutatest2]\nnlocations = 7\nmode = 'f'\n")
    args: argparse.Namespace = cli.cli_args(options)
    assert (args.nlocations, args.mode) == (1, "f")
    assert args.set_in_file == {"mode": tmp_path.resolve() / "pyproject.toml"}


@pytest.mark.parametrize(
    "text, message",
    [
        ("nlocatoins = 7", "there is no setting called nlocatoins"),
        ("set_in_file = 7", "there is no setting called set_in_file"),
        ("spread = 'yes'", "spread must be true or false"),
        ("exclude = 'a.py'", "exclude must be a list of strings"),
        ("exclude = [1]", "exclude must be a list of strings"),
        ("nlocations = true", "nlocations must be a string or a number"),
        ("testcmds = ['pytest', '-x']", "testcmds must be a string or a number"),
        ("mode = 'zzz'", "invalid choice: 'zzz'"),
        ("nlocations = 0", "must be a non-zero positive integer"),
        ("skip = ['zz']", "invalid choice: 'zz'"),
        ("debug = true\nquiet = true", "not allowed with"),
        ("mode = ", "Invalid value"),
    ],
)
def test_wrong_settings_in_pyproject_are_explained(
    text: str,
    message: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.chdir(tmp_path)
    Path("pyproject.toml").write_text(f"[tool.mutatest2]\n{text}\n")
    with pytest.raises(SystemExit):
        cli.cli_args([])
    error: str = capsys.readouterr().err
    assert "pyproject.toml: error: " in error
    assert message in error


def test_quiet_replaces_debug_in_pyproject(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """They exclude each other, so one in the file must not block the other."""
    monkeypatch.chdir(tmp_path)
    write_pyproject({"debug": True})
    assert cli.cli_args([]).debug
    args: argparse.Namespace = cli.cli_args(["--quiet"])
    assert args.quiet
    assert not args.debug

    write_pyproject({"quiet": True})
    args = cli.cli_args(["--debug"])
    assert args.debug
    assert not args.quiet


@pytest.mark.usefixtures("default_pycache")
@pytest.mark.parametrize(
    "options, runs",
    [
        ([], 1),
        (["--jobs", "auto"], 3),
        (["-n", "2"], 1),
        (["-j", "2"], 2),
        (["--jobs", "4"], 4),
        (["--jobs", "1"], 1),
    ],
)
def test_unchanged_tests_run_once(
    options: list[str], runs: int, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Parallel runs use as many copies at the same time as there are trials."""
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(cli.run, "available_processors", lambda: 3)
    Path("source.py").write_text("a = 1 + 2\nb = 1 + 2\nc = 1 + 2\nd = 1 + 2\n")
    Path("command.py").write_text(
        "import os, source\n"
        "values = [source.a, source.b, source.c, source.d]\n"
        "print(values == [3] * 4, file=open(f'{os.getpid()}.txt', 'w'))\n"
        "print(os.environ.get('COVERAGE_FILE'), file=open('.coverage', 'a'))\n"
    )
    command: str = f'"{Path(sys.executable).as_posix()}" command.py'
    arguments: list[str] = ["-s", "source.py", "-t", command, "--nocov", "-o", "report.rst"]

    cli.main(cli.cli_args([*arguments, *options], search_config_files=False))

    texts: list[str] = [file.read_text() for file in tmp_path.glob("*.txt")]
    assert texts.count("True\n") == runs
    assert len(texts) > runs
    report: str = Path("report.rst").read_text()
    assert " - Clean trial run time: 0:00:0" in report
    # Nothing is left of the trials.
    assert len(Path(".coverage").read_text().splitlines()) == runs
    assert not cli.run.PARALLEL_PYCACHE_DIR.exists()


@pytest.mark.parametrize(
    "options, workers",
    [
        ([], 1),
        (["--jobs", "auto"], None),
        (["-jAUTO"], None),
        (["-j", "1"], 1),
        (["--jobs", "2"], 2),
    ],
)
def test_number_of_jobs_decides_how_many_trials_run_at_the_same_time(
    options: list[str],
    workers: int | None,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.chdir(tmp_path)
    Path("source.py").touch()
    first_test_run: mock.Mock = mock.Mock(side_effect=BaselineTestException)
    monkeypatch.setattr(cli.run, "first_test_run", first_test_run)

    with pytest.raises(BaselineTestException):
        cli.main(cli.cli_args(["-s", "source.py", *options], search_config_files=False))

    assert first_test_run.call_args.kwargs["workers"] == workers


@pytest.mark.usefixtures("default_pycache")
def test_copies_do_not_write_to_the_same_coverage_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Only the first copy uses the file of the settings. The folder for the others exists."""
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("COVERAGE_FILE", raising=False)
    code: str = """
import os, pathlib
file = pathlib.Path(os.environ.get("COVERAGE_FILE", "usual"))
file.write_text("coverage")
pathlib.Path(f"{os.getpid()}.txt").write_text(file.name)
"""
    cli.run.clean_trial(Path("cache/first"), [sys.executable, "-c", code], False, 3)
    names: list[str] = sorted(file.read_text() for file in Path.cwd().glob("*.txt"))
    assert names == [".coverage", ".coverage", "usual"]


@pytest.mark.usefixtures("default_pycache")
@pytest.mark.parametrize("condition", ["True", "'PYTHONPYCACHEPREFIX' in os.environ"])
def test_message_tells_whether_the_cache_folder_is_the_problem(
    condition: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    # A trial of mutatest2 on itself sets this, and the test needs the usual conditions.
    monkeypatch.delenv("PYTHONPYCACHEPREFIX", raising=False)
    Path("source.py").write_text("a = 1 + 2\n")
    code: str = f"import os, sys; sys.exit({condition})"
    command: str = f'"{Path(sys.executable).as_posix()}" -c "{code}"'
    options: list[str] = ["-s", "source.py", "-t", command]
    message: str = "without any mutation" if condition == "True" else "conditions of a trial"

    with pytest.raises(BaselineTestException, match=message):
        cli.main(cli.cli_args(options, search_config_files=False))

    assert not cli.run.PARALLEL_PYCACHE_DIR.exists()


@pytest.mark.parametrize(
    "options, expected",
    [([], True), (["--select"], True), (["--no-select"], False)],
    ids=["default", "on", "off"],
)
def test_select_is_on_by_default(options: list[str], expected: bool) -> None:
    assert cli.cli_args(options, search_config_files=False).select == expected


@pytest.mark.parametrize(
    "setting, options, expected",
    [
        ("select = false", [], False),
        ("select = true", [], True),
        ("select = false", ["--select"], True),
        ("select = true", ["--no-select"], False),
    ],
)
def test_select_in_the_settings(
    setting: str,
    options: list[str],
    expected: bool,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.chdir(tmp_path)
    Path("pyproject.toml").write_text(f"[tool.mutatest2]\n{setting}\n")

    assert cli.cli_args(options).select == expected


def test_no_select_is_not_a_setting(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.chdir(tmp_path)
    Path("pyproject.toml").write_text("[tool.mutatest2]\nno-select = true\n")

    with pytest.raises(SystemExit):
        cli.cli_args([])

    assert "there is no setting called no-select" in capsys.readouterr().err


@pytest.mark.slow
def test_tests_are_named_in_the_report(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("PYTEST_ADDOPTS", "")
    Path("source.py").write_text("def add(a, b):\n    return a + b\n")
    Path("test_source.py").write_text(
        "import source\n\n\n"
        "def test_add():\n    assert source.add(2, 3) == 5\n\n\n"
        "def test_sum():\n    assert source.add(2, 3) == 5\n\n\n"
        "def test_nothing():\n    pass\n"
    )
    command: str = f'"{Path(sys.executable).as_posix()}" -m pytest -q'
    arguments: list[str] = ["-s", "source.py", "-t", command, "-m", "f", "--nocov"]
    caplog.set_level(logging.INFO)

    cli.main(cli.cli_args([*arguments, "-o", "report.json"], search_config_files=False))

    report: dict[str, Any] = json.loads(Path("report.json").read_text(encoding="utf-8"))
    assert report["results"]
    result: dict[str, Any]
    for result in report["results"]:
        assert result["failed_tests"] == ["test_source.py::test_add"]


@pytest.mark.slow
def test_a_stopped_run_goes_on_where_it_was(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("PYTEST_ADDOPTS", "")
    Path("source.py").write_text("def add(a, b):\n    return a + b\n")
    Path("test_source.py").write_text(
        "import source\n\n\ndef test_add():\n    assert source.add(2, 3) == 5\n"
    )
    command: str = f'"{Path(sys.executable).as_posix()}" -m pytest -q'
    options: list[str] = ["-s", "source.py", "-t", command, "-m", "f", "--nocov", "-o", "r.json"]
    caplog.set_level(logging.INFO)

    # A run that is stopped before its report leaves the results.
    context: pytest.MonkeyPatch
    with monkeypatch.context() as context:
        context.setattr(cli, "report_results", mock.Mock(side_effect=KeyboardInterrupt))
        with pytest.raises(KeyboardInterrupt):
            cli.main(cli.cli_args(options, search_config_files=False))
    saved: list[str] = Path(".mutatest2_results.jsonl").read_text().splitlines()
    assert len(saved) == 7

    monkeypatch.setenv("PYTEST_ADDOPTS", "")
    trials: mock.Mock = mock.Mock(side_effect=AssertionError("no trial should run"))
    monkeypatch.setattr(cli.run, "create_mutation_run_trial", trials)
    cli.main(cli.cli_args([*options, "--resume"], search_config_files=False))

    report: dict[str, Any] = json.loads(Path("r.json").read_text(encoding="utf-8"))
    assert report["summary"] == {"DETECTED": 6}
    assert report["seed"] == json.loads(saved[0])["seed"]
    assert not Path(".mutatest2_results.jsonl").exists()


def test_results_are_removed_if_survivors_end_the_run(
    tmp_path: Path, mock_args: MockArgs, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    Path("source.py").write_text("a = 1 + 2\n")
    Path(".mutatest2_results.jsonl").write_text("{}\n")
    monkeypatch.setattr(cli.run, "first_test_run", mock.Mock(return_value=timedelta(seconds=1)))
    monkeypatch.setattr(cli.run, "check_mutants_are_loaded", mock.Mock())
    monkeypatch.setattr(cli.run, "run_mutation_trials", mock.Mock())
    monkeypatch.setattr(
        cli, "report_results", mock.Mock(side_effect=SurvivingMutantException("survivors"))
    )

    with pytest.raises(SurvivingMutantException):
        cli.main(cli.cli_args(["-s", "source.py"], search_config_files=False))

    assert not Path(".mutatest2_results.jsonl").exists()


@pytest.mark.parametrize(
    "select, installed, fails, recorded",
    [
        (False, True, False, [False]),
        (True, True, False, [True]),
        (True, False, False, [False]),
        # The tests run where pytest-cov is missing.
        (True, True, True, [True, False]),
    ],
    ids=["no --select", "recorded", "no pytest-cov", "tests without pytest-cov"],
)
def test_first_test_runs_record_coverage_for_select(
    select: bool,
    installed: bool,
    fails: bool,
    recorded: list[bool],
    tmp_path: Path,
    mock_args: MockArgs,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    args: argparse.Namespace = argparse.Namespace(**vars(mock_args))
    args.select = select
    monkeypatch.setenv("PYTEST_ADDOPTS", "")
    monkeypatch.setattr(cli.selection, "can_record_coverage", lambda: installed)
    calls: list[bool] = []

    def stop_at_first_failure(run_tests: Callable[[], timedelta], more_options: str) -> timedelta:
        assert ("mutatest2.pytest_plugin" in more_options) == select
        return run_tests()

    def run_tests() -> timedelta:
        calls.append("--cov-context=test" in os.environ["PYTEST_ADDOPTS"])
        if fails and calls[-1]:
            raise BaselineTestException
        return timedelta(seconds=1)

    monkeypatch.setattr(cli, "stop_at_first_failure", stop_at_first_failure)
    assert cli.first_test_runs(args, tmp_path, run_tests) == timedelta(seconds=1)
    assert calls == recorded


@pytest.mark.slow
def test_select_records_the_coverage_itself(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.chdir(tmp_path)
    name: str
    for name in [name for name in os.environ if name.startswith(("COV", "PYTEST"))]:
        monkeypatch.delenv(name)
    monkeypatch.setenv("PYTEST_ADDOPTS", "")
    Path("source.py").write_text(
        "def add(a, b):\n    return a + b\n\n\ndef sub(a, b):\n    return a - b\n"
    )
    Path("test_source.py").write_text(
        "import source\n\n\n"
        "def test_add():\n    assert source.add(2, 3) == 5\n\n\n"
        "def test_sub():\n    assert source.sub(2, 3) == -1\n"
    )
    command: str = f'"{Path(sys.executable).as_posix()}" -m pytest -q'
    options: list[str] = ["-s", "source.py", "-t", command, "-n", "all", "--select"]
    caplog.set_level(logging.INFO)

    cli.main(cli.cli_args([*options, "-m", "f"], search_config_files=False))

    assert "Tests are selected for 2 of 2 locations" in caplog.text
    assert "can't record" not in caplog.text


@pytest.mark.parametrize("file", ["mutatest2.ini", "setup.cfg"])
def test_older_settings_files_are_not_read(
    file: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    Path(file).write_text("[mutatest2]\nmode = f\n")
    assert cli.cli_args([]).mode == "s"


def test_settings_with_dashes(tmp_path: Path) -> None:
    """The name of a setting is the long name of its option, also if that has dashes."""
    pyproject: Path = tmp_path / "pyproject.toml"
    pyproject.write_text("[tool.mutatest2]\nskip-likely-equivalent = true\nmax-memory = 5\n")

    assert cli.read_pyproject(pyproject) == {"skip_likely_equivalent": True, "max_memory": 5}


def test_max_memory_needs_linux(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(run, "PROC", tmp_path / "proc")

    with pytest.raises(SystemExit, match="needs Linux"):
        cli.main(cli.cli_args(["--max-memory", "100"]))


@pytest.mark.slow
def test_runaway_mutant_is_stopped(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A mutant that allocates without end gets a status of its own."""
    monkeypatch.chdir(tmp_path)
    (tmp_path / "source.py").write_text(
        "def build(grow):\n"
        "    if grow:\n"
        "        return []\n"
        "    data = []\n"
        "    while True:\n"
        "        data.append(bytearray(10_000_000))\n"
    )
    (tmp_path / "check.py").write_text("from source import build\n\nassert build(True) == []\n")

    cli.main(
        cli.cli_args(
            ["-s", "source.py", "-t", "python check.py", "-n", "all", "-m", "f"]
            + ["--max-memory", "300", "--timeout_factor", "100", "-o", "report.rst"]
        )
    )

    assert " - MEMORY: 1\n" in (tmp_path / "report.rst").read_text()


@pytest.mark.slow
def test_survivors_are_tried_with_a_second_command(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Only what both commands miss is reported as survived."""
    monkeypatch.chdir(tmp_path)
    (tmp_path / "source.py").write_text("def add(a, b):\n    return a + b\n")
    (tmp_path / "test_fast.py").write_text(
        "from source import add\n\ndef test_fast():\n    assert add(1, 0) == 1\n"
    )
    (tmp_path / "test_full.py").write_text(
        "from source import add\n\ndef test_full():\n    assert add(3, 2) == 5\n"
    )
    options: list[str] = ["-s", "source.py", "-n", "all", "-m", "f", "-o", "report.json"]

    cli.main(
        cli.cli_args(
            [*options, "-t", "pytest -q test_fast.py"]
            + ["--confirm-cmd", "pytest -q test_fast.py test_full.py"]
        )
    )

    results: list[dict[str, Any]] = json.loads((tmp_path / "report.json").read_text())["results"]
    statuses: dict[str, str] = {r["mutation"]: r["status"] for r in results}
    assert statuses["-"] == "DETECTED"
    assert [r for r in results if r["mutation"] == "-"][0]["only_by_confirm_cmd"]
    assert "SURVIVED" not in statuses.values()


def test_report_counts_the_confirmed_detections(mock_results_summary: ResultsSummary) -> None:
    result: MutantTrialResult = mock_results_summary.results[0]._replace(
        return_code=1, by_confirm=True
    )

    text: str
    _: object
    text, _ = report.analyze_mutant_trials([result])

    assert " - DETECTED: 1\n   - only by --confirm-cmd: 1\n" in text


@pytest.mark.slow
def test_second_command_must_pass(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    (tmp_path / "source.py").write_text("a = 1 + 1\n")
    (tmp_path / "check.py").write_text("import source\n")

    with pytest.raises(BaselineTestException, match="fail without any mutation"):
        cli.main(
            cli.cli_args(
                ["-s", "source.py", "-t", "python check.py", "--confirm-cmd", "python gone.py"]
            )
        )


@pytest.mark.slow
def test_second_command_keeps_to_the_memory_limit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    (tmp_path / "source.py").write_text("a = 1 + 1\n")
    (tmp_path / "check.py").write_text("import source\n")
    (tmp_path / "large.py").write_text(
        "import time\nimport source\nb = b'x' * 300_000_000\ntime.sleep(1)\n"
    )

    with pytest.raises(BaselineTestException, match="use more than 200 MiB"):
        cli.main(
            cli.cli_args(
                ["-s", "source.py", "-t", "python check.py", "--confirm-cmd", "python large.py"]
                + ["--max-memory", "200"]
            )
        )


def test_cli_run_mode_leaves_a_location_after_a_timeout() -> None:
    mode: RunMode = RunMode("s")
    assert mode.break_on_timeout
    assert mode.break_on_unknown


def test_confirm_command_is_shown(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level("INFO", logger="mutatest2.cli")
    cli.log_commands_and_output(
        cli.cli_args(["--confirm-cmd", "pytest -x"], search_config_files=False)
    )
    assert "Confirm command: pytest -x" in caplog.text


class MainRun(NamedTuple):
    """What a run of ``main`` passed on."""

    first: list[dict[str, Any]]
    configs: list[Config]


@pytest.fixture
def main_run(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, mock_results_summary: ResultsSummary
) -> MainRun:
    """``main`` in an empty folder, without any test runs or trials."""
    monkeypatch.chdir(tmp_path)
    Path("source.py").write_text("a = 1 + 2\n")
    passed: MainRun = MainRun([], [])

    def first_test_run(**kwargs: Any) -> timedelta:
        passed.first.append(kwargs)
        return timedelta(seconds=3)

    def trials(src_loc: Path, test_cmds: list[str], config: Config) -> ResultsSummary:
        passed.configs.append(config)
        return mock_results_summary._replace(n_locs_total=mock_results_summary.n_locs_identified)

    monkeypatch.setattr(run, "first_test_run", first_test_run)
    monkeypatch.setattr(run, "run_mutation_trials", trials)
    monkeypatch.setattr(run, "check_mutants_are_loaded", lambda **kwargs: None)
    return passed


def test_memory_limit_is_only_needed_if_asked_for(
    main_run: MainRun, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Without --max-memory, the run doesn't need Linux."""
    monkeypatch.setattr(run, "PROC", tmp_path / "proc")

    cli.main(cli.cli_args(["-s", "source.py", "--nocov"], search_config_files=False))

    assert len(main_run.configs) == 1


@pytest.mark.parametrize("nlocations, drawn", [("7", 7), ("50%", sys.maxsize)])
def test_first_test_run_knows_the_number_of_locations(
    nlocations: str, drawn: int, main_run: MainRun
) -> None:
    arguments: list[str] = ["-s", "source.py", "--nocov", "-n", nlocations]

    cli.main(cli.cli_args(arguments, search_config_files=False))

    assert [kwargs["n_locations"] for kwargs in main_run.first] == [drawn]


@pytest.mark.parametrize("rerun", [False, True], ids=["plain", "rerun"])
def test_rerun_runs_every_listed_mutant_and_names_the_missing_ones(
    rerun: bool, main_run: MainRun, caplog: pytest.LogCaptureFixture
) -> None:
    """No result of a rerun leaves a location, and what is not found is in the report."""
    survivor: dict[str, Any] = {
        "file": "source.py",
        "line": 1,
        "column": 4,
        "end_line": 1,
        "end_column": 9,
        "original": "+",
        "mutation": "-",
        "status": "SURVIVED",
    }
    Path("earlier.json").write_text(json.dumps({"results": [survivor]}))
    options: list[str] = ["-s", "source.py", "--nocov", "-o", "report.json"]
    options += ["--rerun", "earlier.json"] if rerun else []

    cli.main(cli.cli_args(options, search_config_files=False))

    config: Config
    [config] = main_run.configs
    assert (config.break_on_error, config.break_on_unknown, config.break_on_timeout) == (
        (not rerun,) * 3
    )
    report_data: dict[str, Any] = json.loads(Path("report.json").read_text())
    assert report_data.get("not_found") == ([] if rerun else None)
    assert report_data["metrics"]["categories"] is None


@pytest.mark.parametrize("name", ["report.rst", "report.json"])
def test_mutants_that_are_not_found_are_listed(
    name: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    mock_results_summary: ResultsSummary,
    mock_TrialTimes: TrialTimes,
    caplog: pytest.LogCaptureFixture,
) -> None:
    monkeypatch.chdir(tmp_path)
    caplog.set_level("INFO", logger="mutatest2.cli")
    args: argparse.Namespace = cli.cli_args(
        ["--rerun", "earlier.json", "-o", name], search_config_files=False
    )

    cli.report_results(
        Path("source.py"), args, mock_results_summary, mock_TrialTimes, ["gone.py: + to -"], []
    )

    text: str = Path(name).read_text()
    assert "gone.py: + to -" in text
    assert "were not found and did not run:\n - gone.py" in caplog.text


@pytest.mark.parametrize(
    "found, message",
    [(rerun.Report(None, []), "has no survivors"), (rerun.Report(None, [mock.Mock()]), None)],
    ids=["none", "some"],
)
def test_rerun_needs_survivors(
    found: rerun.Report, message: str | None, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(rerun, "read_report", lambda path: found)
    args: argparse.Namespace = cli.cli_args(["--rerun", "r.json"], search_config_files=False)

    if message:
        with pytest.raises(SystemExit, match=message):
            cli.rerun_report(args)
    else:
        assert cli.rerun_report(args) is found


@pytest.mark.parametrize("src", [None, "other.py"])
def test_rerun_takes_the_source_of_the_report_unless_one_is_given(
    src: str | None, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    Path("source.py").touch()
    source: str = str(Path("source.py").resolve())
    found: rerun.Report = rerun.Report(source, [mock.Mock()])
    monkeypatch.setattr(rerun, "read_report", lambda path: found)
    arguments: list[str] = ["--rerun", "r.json", *(["-s", src] if src else [])]
    args: argparse.Namespace = cli.cli_args(arguments, search_config_files=False)

    cli.rerun_report(args)

    assert args.src == Path(src or "source.py")
