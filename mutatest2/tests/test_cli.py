"""Tests for the cli module."""

import argparse
import configparser
import contextlib
import importlib.metadata
import json
import logging
import os
import sys
import tempfile
from collections.abc import Callable
from contextvars import ContextVar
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
from mutatest2 import cli, selection
from mutatest2.cli import ParserActionMap, RunMode, SurvivingMutantException, TrialTimes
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
    "mode, bod, bos, boe, bou",
    [
        ("f", False, False, True, True),
        ("s", False, True, True, True),
        ("d", True, False, True, True),
        ("sd", True, True, True, True),
        ("x", False, False, True, True),  # invalid entry defaults to same as 'f'
    ],
)
def test_RunMode(mode: str, bod: bool, bos: bool, boe: bool, bou: bool) -> None:
    """Various run mode configurations based onv v0.1.0 settings."""
    result: RunMode = RunMode(mode)

    assert result.break_on_detection == bod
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
    monkeypatch: pytest.MonkeyPatch, mock_args: MockArgs, mock_results_summary: ResultsSummary
) -> None:
    """As of v0.1.0, if the report structure changes this will need to be updated."""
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
         - Location sample coverage: 100.00 %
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
         - src.py: (l: 1, c: 2) - mutation from + to *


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

    monkeypatch.setattr(mutatest2.cli.run, "clean_trial", mock_clean_trial)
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


@pytest.fixture
def mock_parser() -> argparse.ArgumentParser:
    """Mock parser."""
    parser: argparse.ArgumentParser = argparse.ArgumentParser(
        prog="mock_parser", description=("Mock parser")
    )
    parser.add_argument("-e", "--exclude", action="append", default=[], help="Append")
    parser.add_argument("-k", "--skip", nargs="*", default=[], help="Nargs")
    parser.add_argument("--debug", action="store_true", help="Store True.")

    return parser


def test_get_parser_actions(mock_parser: argparse.ArgumentParser) -> None:
    """Parser action types based on basic inputs."""
    expected_actions: dict[str, str] = {
        "-h": "--help",
        "-e": "--exclude",
        "-k": "--skip",
        "--debug": "--debug",
    }
    expected_types: dict[type[argparse.Action], list[str]] = {
        argparse._HelpAction: ["help"],
        argparse._AppendAction: ["exclude"],
        argparse._StoreAction: ["skip"],
        argparse._StoreTrueAction: ["debug"],
    }

    parser_actions: ParserActionMap = cli.get_parser_actions(mock_parser)
    assert parser_actions.actions == expected_actions
    assert parser_actions.action_types == expected_types


class MockINI(NamedTuple):
    """Container for the Mock ini config."""

    ini_file: Path
    args: list[str]


@pytest.fixture
def mock_ini_file(tmp_path: Path) -> MockINI:
    """Basic ini file with mutatest2 configuration."""
    ini_contents: str = dedent(
        """\
    [mutatest2]
    skip = ct su ix
    exclude =
        mutatest2/__init__.py
        mutatest2/_devtools.py
    mode = sd
    rseed = 567
    testcmds = pytest -m 'not slow'
    debug = no
    nocov = no
    """
    )

    ini_file: Path = tmp_path / "testing.ini"
    fstream: TextIO
    with open(ini_file, "w") as fstream:
        fstream.write(ini_contents)

    default_args: list[str] = [
        "--skip",
        "ct",
        "su",
        "ix",
        "--exclude",
        "mutatest2/__init__.py",
        "--exclude",
        "mutatest2/_devtools.py",
        "--mode",
        "sd",
        "--rseed",
        "567",
        "--testcmds",
        "pytest -m 'not slow'",
    ]

    return MockINI(ini_file, default_args)


def test_read_config_key_error(mock_ini_file: MockINI) -> None:
    """Ensure KeyError is raised if missing section from config file."""
    with pytest.raises(KeyError):
        _: configparser.SectionProxy = cli.read_ini_config(
            mock_ini_file.ini_file, sections=["missing"]
        )


@pytest.mark.parametrize("section", ["mutatest2", "tool:mutatest2"])
def test_read_setup_cfg_missing_mutatest2_ini(
    tmp_path: Path, section: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Setup.cfg will support both [mutatest2] and [tool:mutatest2] sections."""
    ini_contents: str = dedent(
        f"""\
    [{section}]
    only = ct su ix"""
    )

    expected: list[str] = ["ct", "su", "ix"]

    fstream: TextIO
    with open(tmp_path / "setup.cfg", "w") as fstream:
        fstream.write(ini_contents)

    monkeypatch.chdir(tmp_path)
    result: argparse.Namespace = cli.cli_args([])
    print(result.__dict__)

    assert len(result.only) == 3
    r: str
    e: str
    for r, e in zip(result.only, expected, strict=True):
        assert r == e


@pytest.mark.parametrize("section", ["mutatest2", "tool:mutatest2"])
def test_search_file_order_bad_key_mutatest2_ini(
    tmp_path: Path, section: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Ensuring the search hierarchy works, if the mutatest2.ini is configured without the
    required [mutatest2] key, the setup.cfg is searched next for each key type.
    """
    f1: str = "[mypy]\nmval=123"
    f2: str = f"[isort]\nival=456\n\n[{section}]\nmode=sd"

    write_order: list[str] = ["mutatest2.ini", "setup.cfg"]

    fp: str
    contents: str
    for fp, contents in zip(write_order, [f1, f2], strict=True):
        fstream: TextIO
        with open(tmp_path / fp, "w") as fstream:
            fstream.write(contents)

    monkeypatch.chdir(tmp_path)
    result: argparse.Namespace = cli.cli_args([])

    assert result.mode == "sd"


def test_read_ini_config_keys(mock_ini_file: MockINI) -> None:
    """Ensure the keys align to the mock from reading the file."""
    section: configparser.SectionProxy = cli.read_ini_config(mock_ini_file.ini_file)
    expected_keys: list[str] = ["skip", "exclude", "mode", "rseed", "testcmds", "debug", "nocov"]
    result: list[str] = [k for k in section]
    assert result == expected_keys


def test_parse_ini_config_with_cli_empty(mock_ini_file: MockINI) -> None:
    """With default empty args the ini file should be the only values"""
    config: configparser.SectionProxy = cli.read_ini_config(mock_ini_file.ini_file)
    parser: argparse.ArgumentParser = cli.cli_parser()
    result: list[str] = cli.parse_ini_config_with_cli(parser, config, [])
    assert result == mock_ini_file.args


def test_parse_ini_config_with_cli_overrides(mock_ini_file: MockINI) -> None:
    """Input from the CLI will override the values from the ini file."""
    override: list[str] = ["--skip", "aa", "-m", "s", "-r", "314", "--debug"]
    expected: list[str] = [
        "--skip",
        "aa",
        "--mode",
        "s",
        "--rseed",
        "314",
        "--debug",
        "--exclude",
        "mutatest2/__init__.py",
        "--exclude",
        "mutatest2/_devtools.py",
        "--testcmds",
        "pytest -m 'not slow'",
    ]
    config: configparser.SectionProxy = cli.read_ini_config(mock_ini_file.ini_file)
    parser: argparse.ArgumentParser = cli.cli_parser()
    result: list[str] = cli.parse_ini_config_with_cli(parser, config, override)
    assert result == expected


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
        (["--timeout_factor", "0.5"], "must be no smaller than 1"),
        (["--only", "zz"], "must only hold valid categories"),
        (["--skip", "bn", "zz"], "must only hold valid categories"),
    ],
)
def test_invalid_arguments_stop_with_a_message(
    arguments: list[str], message: str, capsys: pytest.CaptureFixture[str]
) -> None:
    """Invalid values are reported by the parser."""
    with pytest.raises(SystemExit):
        cli.cli_args(arguments, search_config_files=False)
    assert message in capsys.readouterr().err


def test_constrained_float_action_maximum(capsys: pytest.CaptureFixture[str]) -> None:
    """The maximum is checked, and a value in range is stored."""
    parser: argparse.ArgumentParser = argparse.ArgumentParser()
    action: type[argparse.Action] = cli.get_constrained_float_action(max_val=2)
    parser.add_argument("--number", type=float, action=action)

    assert parser.parse_args(["--number", "2"]).number == 2
    with pytest.raises(SystemExit):
        parser.parse_args(["--number", "2.5"])
    assert "must be no greater than 2" in capsys.readouterr().err


def test_ini_flags_are_added_when_true(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A flag in the config file is on only if it is set to true."""
    (tmp_path / "mutatest2.ini").write_text("[mutatest2]\nparallel = yes\ndebug = no\n")
    monkeypatch.chdir(tmp_path)

    args: argparse.Namespace = cli.cli_args([])

    assert args.parallel
    assert not args.debug


def test_main_passes_categories_and_checks_survivors(
    monkeypatch: pytest.MonkeyPatch, mock_args: MockArgs, mock_results_summary: ResultsSummary
) -> None:
    """The categories reach the trials, no report is written, and survivors raise."""
    configs: list[Config] = []

    def mock_run_mutation_trials(
        src_loc: Path, test_cmds: list[str], config: Config
    ) -> ResultsSummary:
        configs.append(config)
        return mock_results_summary

    monkeypatch.setattr(mutatest2.cli.run, "clean_trial", lambda **kwargs: timedelta(seconds=3))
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
) -> None:
    """Without a choice of categories there is no filter."""
    configs: list[Config] = []

    def mock_run_mutation_trials(
        src_loc: Path, test_cmds: list[str], config: Config
    ) -> ResultsSummary:
        configs.append(config)
        return mock_results_summary

    monkeypatch.setattr(mutatest2.cli.run, "clean_trial", lambda **kwargs: timedelta(seconds=3))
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


def test_summary_shows_a_partial_sample(mock_args: MockArgs, mock_TrialTimes: TrialTimes) -> None:
    """The share of locations is a percentage with two decimals."""
    text: str = cli.cli_summary_report(Path("src"), mock_args, 1, 3, mock_TrialTimes)
    assert "Location sample coverage: 33.33 %" in text


def test_timeout_factor_limits() -> None:
    """The limits themselves are allowed."""
    assert cli.cli_args(["--timeout_factor", "1"], search_config_files=False).timeout_factor == 1

    parser: argparse.ArgumentParser = argparse.ArgumentParser()
    action: type[argparse.Action] = cli.get_constrained_float_action(min_val=1, max_val=3)
    parser.add_argument("--number", type=float, action=action)
    value: str
    for value in ["1", "2", "3"]:
        assert parser.parse_args(["--number", value]).number == float(value)


def test_config_files_can_be_ignored(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The config file is not read if it is turned off."""
    (tmp_path / "mutatest2.ini").write_text("[mutatest2]\nparallel = yes\n")
    monkeypatch.chdir(tmp_path)

    assert cli.cli_args([]).parallel
    assert not cli.cli_args([], search_config_files=False).parallel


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
    with mock.patch.dict(os.environ, environment):  # Restores all variables afterwards.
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
    Path("mutatest2.ini").write_text("[mutatest2]\ncleanenv = yes\nkeepenv =\n    ONE\n    TWO\n")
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
    options: list[str] = ["-s", "source.py", "-t", command, "--nocov", "-m", "sd", "-o", "r.rst"]

    cli.main(cli.cli_args([*options, "--parallel"] if parallel else options))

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


@pytest.mark.parametrize("options, allowed", [([], True), (["--no-color"], False)])
def test_no_color_option(
    options: list[str], allowed: bool, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    Path("source.py").touch()
    monkeypatch.setattr(cli.run, "first_test_run", mock.Mock(side_effect=BaselineTestException))
    monkeypatch.setattr(cli.run, "COLOR", ContextVar("COLOR", default=None))

    with pytest.raises(BaselineTestException):
        cli.main(cli.cli_args(["-s", "source.py", *options], search_config_files=False))

    assert cli.run.COLOR.get() is allowed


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


def write_record(*lines: tuple[bool, str]) -> None:
    """Do what the plugin does in a test run."""
    record: Path = Path(os.environ[selection.RECORD_VARIABLE])
    record.write_text("".join(json.dumps(line) + "\n" for line in lines), encoding="utf-8")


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
            write_record((False, "test_a.py::test_a"), *[(True, name) for name in names * 2])
            raise BaselineTestException
        return timedelta(seconds=len(calls))

    assert cli.stop_at_first_failure(fail_once) == timedelta(seconds=2)

    assert calls[0] == calls[1]
    assert selection.RECORD_VARIABLE not in os.environ
    assert expected in caplog.text
    assert "test_a.py::test_a" not in caplog.text


@pytest.mark.parametrize("names", [["test_a.py::test_b"], []], ids=["named", "no plugin"])
def test_tests_that_always_fail_are_named(
    names: list[str], monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setenv("PYTEST_ADDOPTS", "")
    monkeypatch.setenv("PYTHONPATH", "")
    calls: list[bool] = []

    def always_fail() -> timedelta:
        if not calls:
            write_record(*[(True, name) for name in names])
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
    Path("mutatest2.ini").write_text(
        "[mutatest2]\ntestcmds = rm -r 'my files'\noutput = notes.txt\n"
    )
    caplog.set_level("INFO", logger="mutatest2.cli")

    cli.log_commands_and_output(cli.cli_args(options))

    source: str = f" (set in {tmp_path.resolve() / 'mutatest2.ini'})"
    assert caplog.messages == [
        "Test command: pytest" if options else f"Test command: rm -r 'my files'{source}",
        f"Report file: {Path('notes.txt').resolve()}{source}",
        cli.run.colorize_output(
            f"Move the settings in {tmp_path.resolve() / 'mutatest2.ini'} to the [tool.mutatest2] "
            "table of pyproject.toml. mutatest2 6 will no longer read them. "
            "See https://vaibhavkarve.github.io/mutatest2/usage/#save-the-settings",
            "yellow",
        ),
    ]


def test_settings_are_shown_before_the_first_test_run(
    mock_args: MockArgs, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    def stop(**kwargs: object) -> None:
        raise KeyboardInterrupt

    monkeypatch.setattr(mutatest2.cli.run, "clean_trial", stop)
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
    options: list[str] = ["-s", "source.py", "-t", command, "--nocov"] + ["--parallel"] * parallel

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

    cli.main(cli.cli_args(["-s", "source.py", "-t", command, "--nocov"], search_config_files=False))

    first: str
    others: list[str]
    first, *others = Path("log.txt").read_text().splitlines()
    assert first == f"{before} -x -p no:cacheprovider -p mutatest2_exit_plugin".strip()
    assert others[0] == first
    assert others[1] == f"{before} -x -p no:cacheprovider".strip()
    assert set(others[2:]) == {before}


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
        "--parallel"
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
        "mode": st.sampled_from(["f", "s", "d", "sd"]),
        "nlocations": st.integers(1, 1000),
        "timeout_factor": st.floats(1, 100),
        "output": WORDS,
        "testcmds": WORDS,
        "parallel": st.booleans(),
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
@pytest.mark.parametrize(
    "file, text",
    [
        ("pyproject.toml", "[tool.mutatest2]\nnlocations = 7\nmode = 'f'\n"),
        ("mutatest2.ini", "[mutatest2]\nnlocations = 7\nmode = f\n"),
        ("setup.cfg", "[tool:mutatest2]\nnlocations = 7\nmode = f\n"),
    ],
)
def test_every_spelling_of_an_option_replaces_the_setting(
    options: list[str], file: str, text: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    Path(file).write_text(text)
    args: argparse.Namespace = cli.cli_args(options)
    assert (args.nlocations, args.mode) == (1, "f")
    assert args.set_in_file == {"mode": tmp_path.resolve() / file}


@pytest.mark.parametrize(
    "text, message",
    [
        ("nlocatoins = 7", "there is no setting called nlocatoins"),
        ("set_in_file = 7", "there is no setting called set_in_file"),
        ("parallel = 'yes'", "parallel must be true or false"),
        ("exclude = 'a.py'", "exclude must be a list of strings"),
        ("exclude = [1]", "exclude must be a list of strings"),
        ("nlocations = true", "nlocations must be a string or a number"),
        ("testcmds = ['pytest', '-x']", "testcmds must be a string or a number"),
        ("mode = 'zzz'", "invalid choice: 'zzz'"),
        ("nlocations = 0", "must be a non-zero positive integer"),
        ("skip = ['zz']", "must only hold valid categories"),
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


@pytest.mark.parametrize(
    "pyproject, mode",
    [("[tool.mutatest2]\nmode = 'd'", "d"), ("[tool.other]\nmode = 'd'", "f"), ("", "f")],
)
def test_older_files_are_only_used_without_settings_in_pyproject(
    pyproject: str,
    mode: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    monkeypatch.chdir(tmp_path)
    Path("pyproject.toml").write_text(pyproject)
    Path("mutatest2.ini").write_text("[mutatest2]\nmode = f\nnlocations = 3\n")
    caplog.set_level("INFO", logger="mutatest2.cli")

    args: argparse.Namespace = cli.cli_args([])
    cli.log_commands_and_output(args)

    assert args.mode == mode
    assert args.nlocations == (10 if mode == "d" else 3)
    assert ("Move the settings" in caplog.text) == (mode == "f")


@pytest.mark.usefixtures("default_pycache")
@pytest.mark.parametrize(
    "options, runs",
    [
        ([], 1),
        (["--parallel"], 3),
        (["-n", "2"], 1),
        (["-j", "2"], 2),
        (["--parallel", "--jobs", "4"], 4),
        (["--parallel", "--jobs", "1"], 1),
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
    "options, parallel, workers",
    [
        ([], False, None),
        (["--parallel"], True, None),
        (["-j", "1"], False, 1),
        (["--parallel", "-j1"], False, 1),
        (["--jobs", "2"], True, 2),
    ],
)
def test_number_of_jobs_decides_about_parallel_trials(
    options: list[str],
    parallel: bool,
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

    arguments: dict[str, Any] = dict(first_test_run.call_args.kwargs)
    assert (arguments["warm_cache"] is not None, arguments["workers"]) == (parallel, workers)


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
    cli.run.parallel_clean_trial(Path("cache/first"), [sys.executable, "-c", code], False, 3)
    names: list[str] = sorted(file.read_text() for file in Path.cwd().glob("*.txt"))
    assert names == [".coverage", ".coverage", "usual"]


@pytest.mark.usefixtures("default_pycache")
@pytest.mark.parametrize("condition", ["True", "'PYTHONPYCACHEPREFIX' in os.environ"])
def test_message_tells_whether_parallel_trials_are_the_problem(
    condition: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    Path("source.py").write_text("a = 1 + 2\n")
    code: str = f"import os, sys; sys.exit({condition})"
    command: str = f'"{Path(sys.executable).as_posix()}" -c "{code}"'
    options: list[str] = ["-s", "source.py", "-t", command, "--parallel"]
    message: str = "without any mutation" if condition == "True" else "conditions of --parallel"

    with pytest.raises(BaselineTestException, match=message):
        cli.main(cli.cli_args(options, search_config_files=False))

    assert not cli.run.PARALLEL_PYCACHE_DIR.exists()


def test_all_failures_does_not_go_with_select(tmp_path: Path, mock_args: MockArgs) -> None:
    options: list[str] = ["--all-failures", "--select"]
    with pytest.raises(SystemExit, match="can't be used with --select"):
        cli.main(cli.cli_args(options, search_config_files=False))


@pytest.mark.slow
@pytest.mark.parametrize("options", [[], ["--all-failures"]], ids=["first", "all"])
def test_tests_are_named_in_the_report(
    options: list[str],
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
    arguments: list[str] = ["-s", "source.py", "-t", command, "-m", "f", "--nocov", *options]
    caplog.set_level(logging.INFO)

    cli.main(cli.cli_args([*arguments, "-o", "report.json"], search_config_files=False))

    report: dict[str, Any] = json.loads(Path("report.json").read_text(encoding="utf-8"))
    names: list[str] = [f"test_source.py::test_{name}" for name in ["add", "sum"]]
    assert report["results"]
    result: dict[str, Any]
    for result in report["results"]:
        assert result["failed_tests"] == (names if options else names[:1])
    if options:
        total: int = len(report["results"])
        assert report["tests"] == {
            names[0]: total,
            names[1]: total,
            "test_source.py::test_nothing": 0,
        }
        assert f" - {total}: {names[0]}" in caplog.text
    else:
        assert "tests" not in report
    assert "names of the tests are not known" not in caplog.text


def test_missing_names_are_reported(
    tmp_path: Path,
    mock_args: MockArgs,
    mock_results_summary: ResultsSummary,
    caplog: pytest.LogCaptureFixture,
) -> None:
    args: argparse.Namespace = argparse.Namespace(**vars(mock_args))
    args.output = None
    args.all_failures = True

    cli.report_results(
        tmp_path,
        args,
        mock_results_summary,
        cli.TrialTimes(timedelta(seconds=1), None, timedelta(seconds=2)),
    )

    assert "names of the tests are not known" in caplog.text


def flaky_test(name: str) -> str:
    """A test that passes only the first time that it runs."""
    return (
        f"def test_{name}():\n"
        f"    source.add(1, 2)\n"
        f"    with Path('{name}').open('a') as runs:\n"
        f"        runs.write('x')\n"
        f"    assert len(Path('{name}').read_text()) < 2\n\n\n"
    )


SOUND_TEST: str = "def test_sound():\n    assert source.add(2, 3) == 5\n"


@pytest.mark.slow
@pytest.mark.parametrize(
    "tests, options, flaky",
    [
        (flaky_test("a"), ["--recheck"], True),
        # With all failures, the mutant is only flaky if every test that detects it is.
        (flaky_test("a") + flaky_test("b"), ["--recheck", "--all-failures"], True),
        (flaky_test("a") + SOUND_TEST, ["--recheck", "--all-failures"], False),
        (SOUND_TEST, ["--recheck"], False),
        (flaky_test("a"), [], False),
    ],
    ids=["flaky", "two flaky", "flaky and sound", "sound", "not asked"],
)
def test_a_test_that_fails_on_its_own_makes_a_detection_flaky(
    tests: str,
    options: list[str],
    flaky: bool,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("PYTEST_ADDOPTS", "")
    Path("source.py").write_text("def add(a, b):\n    return a + b\n")
    Path("test_source.py").write_text("from pathlib import Path\n\nimport source\n\n\n" + tests)
    command: str = f'"{Path(sys.executable).as_posix()}" -m pytest -q'
    arguments: list[str] = ["-s", "source.py", "-t", command, "-m", "d", "--nocov", *options]
    caplog.set_level(logging.INFO)

    cli.main(cli.cli_args([*arguments, "-o", "report.json"], search_config_files=False))

    summary: dict[str, int] = json.loads(Path("report.json").read_text(encoding="utf-8"))["summary"]
    assert ("FLAKY" in summary) == flaky
    assert ("DETECTED" in summary) != flaky
    assert ("fail without a mutant too" in caplog.text) == flaky
    assert ("Flaky detections:" in caplog.text) == flaky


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

    def stop_at_first_failure(
        run_tests: Callable[[], timedelta], more_options: str, stop: bool
    ) -> timedelta:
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
