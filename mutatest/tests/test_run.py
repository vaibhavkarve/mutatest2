"""Tests for run."""

import ast
import importlib.util
import subprocess
import sys
from collections.abc import Callable
from contextlib import AbstractContextManager
from datetime import timedelta
from io import StringIO
from pathlib import Path
from subprocess import CompletedProcess
from typing import Final, TextIO

import hypothesis.strategies as st
import pytest
from hypothesis import assume, given

from mutatest import run
from mutatest.api import Genome, GenomeGroup, GenomeGroupTarget, Mutant
from mutatest.run import (
    BaselineTestException,
    Config,
    MutantReport,
    MutantTrialResult,
    ResultsSummary,
)
from mutatest.tests.conftest import FileAndTest
from mutatest.transformers import LocIndex

RETURN_CODE_MAPPINGS: Final[list[tuple[int, str]]] = [
    (0, "SURVIVED"),
    (1, "DETECTED"),
    (2, "ERROR"),
    (3, "TIMEOUT"),
    (4, "UNKNOWN"),
]


@pytest.fixture
def binop_Add_LocIdx() -> LocIndex:
    """Binop Add LocIdx as a target for mutations."""
    end_lineno: int = 10
    end_col_offset: int = 16
    return LocIndex(
        ast_class="BinOp",
        lineno=10,
        col_offset=11,
        op_type=ast.Add,
        end_lineno=end_lineno,
        end_col_offset=end_col_offset,
    )


@pytest.fixture
def add_five_to_mult_mutant(
    binop_file: Path,
    stdoutIO: Callable[..., AbstractContextManager[StringIO]],
    binop_Add_LocIdx: LocIndex,
) -> Mutant:
    """Mutant that takes add_five op ADD to MULT. Fails if mutation code does not work."""
    genome: Genome = Genome(source_file=binop_file)

    mutation_op: type[ast.operator] = ast.Mult
    mutant: Mutant = genome.mutate(binop_Add_LocIdx, mutation_op, write_cache=True)

    # uses the redirection for stdout to capture the value from the final output of binop_file
    s: StringIO
    with stdoutIO() as s:
        exec(mutant.mutant_code)  # noqa: S102  # Okay to use in a test on known code.
        assert int(s.getvalue()) == 25

    return mutant


def test_capture_output() -> None:
    """Quick utility test on capturing output for DEBUG log level 10."""
    assert run.capture_output(0) is True
    assert run.capture_output(10) is False
    assert run.capture_output(20) is True
    assert run.capture_output(30) is True


@pytest.mark.parametrize("returncode, expected_status", RETURN_CODE_MAPPINGS)
def test_MutantTrialResult(
    returncode: int, expected_status: str, add_five_to_mult_mutant: Mutant
) -> None:
    """Test that the status property translates as expected from return-codes."""
    mutant: Mutant = add_five_to_mult_mutant
    trial: MutantTrialResult = MutantTrialResult(
        MutantReport(mutant.src_file, mutant.src_idx, mutant.mutation), returncode
    )
    assert trial.status == expected_status


@pytest.mark.parametrize("returncode, expected_status", RETURN_CODE_MAPPINGS)
def test_parallel_trial_uses_its_own_cache(
    returncode: int,
    expected_status: str,
    monkeypatch: pytest.MonkeyPatch,
    binop_file: Path,
    binop_Add_LocIdx: LocIndex,
    change_to_tmp: None,
) -> None:
    """The mutant is only in a cache folder that belongs to the trial, and is removed after it."""
    calls: list[tuple[list[str], float, Path, list[Path]]] = []

    def mock_subprocess_run(
        cmds: list[str], *, env: dict[str, str], timeout: float, **kwargs: object
    ) -> CompletedProcess[str]:
        cache_folder: Path = Path(env["PYTHONPYCACHEPREFIX"])
        calls.append((cmds, timeout, cache_folder, list(cache_folder.rglob("*.pyc"))))
        if returncode == 3:
            raise subprocess.TimeoutExpired(cmds, timeout)
        return CompletedProcess(args=cmds, returncode=returncode)

    monkeypatch.setattr(subprocess, "run", mock_subprocess_run)

    trial: MutantTrialResult = run.create_mutation_run_parallelcache_trial(
        genome=Genome(source_file=binop_file),
        target_idx=binop_Add_LocIdx,
        mutation_op=ast.Mult,
        test_cmds=["pytest"],
        max_runtime=10,
    )

    cmds: list[str]
    timeout: float
    cache_folder: Path
    mutants: list[Path]
    [(cmds, timeout, cache_folder, mutants)] = calls
    assert trial.status == expected_status
    assert cmds == ["pytest"]
    assert timeout == 10 + run.MULTI_PROC_TIMEOUT_BUFFER
    assert [m.name for m in mutants] == [f"binops.{sys.implementation.cache_tag}.pyc"]
    assert not cache_folder.exists()


@pytest.mark.parametrize("condition, mutation", [("True", "If_False"), ("0", "If_True")])
def test_constant_condition_is_only_swapped(
    condition: str, mutation: str, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """``if True`` can only become ``if False``. There is no original condition to go back to."""
    monkeypatch.setattr(
        subprocess, "run", lambda *args, **kwargs: CompletedProcess(args="pytest", returncode=0)
    )
    monkeypatch.chdir(tmp_path)
    source: Path = tmp_path / "constant.py"
    source.write_text(f"if {condition}:\n    a = 1\n")

    summary: ResultsSummary = run.run_mutation_trials(
        source, ["pytest"], Config(n_locations=9, filter_codes=["if"])
    )

    assert [trial.mutant.mutation for trial in summary.results] == [mutation]


@pytest.mark.parametrize("stop, trials", [(True, 1), (False, 6)])
def test_location_is_left_after_a_survivor_if_asked(
    stop: bool, trials: int, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """An addition has 6 mutations. The first survivor ends them only if the config says so."""
    monkeypatch.setattr(
        subprocess, "run", lambda *args, **kwargs: CompletedProcess(args="pytest", returncode=0)
    )
    monkeypatch.chdir(tmp_path)
    source: Path = tmp_path / "source.py"
    source.write_text("a = 1 + 2\n")

    config: Config = Config(n_locations=1, break_on_survival=stop)
    summary: ResultsSummary = run.run_mutation_trials(source, ["pytest"], config)

    assert len(summary.results) == trials


def test_parallel_cache_folder_with_other_files_is_kept(
    binop_file: Path, monkeypatch: pytest.MonkeyPatch, change_to_tmp: None
) -> None:
    """Only an empty cache folder is removed after the trials."""
    monkeypatch.setattr(
        subprocess, "run", lambda *args, **kwargs: CompletedProcess(args="pytest", returncode=0)
    )
    other: Path = run.PARALLEL_PYCACHE_DIR / "other.txt"
    other.parent.mkdir()
    other.touch()

    run.run_mutation_trials(binop_file, ["pytest"], Config(n_locations=1))

    assert other.exists()


@pytest.mark.parametrize("returncode, expected_status", RETURN_CODE_MAPPINGS)
def test_create_mutation_and_run_trial(
    returncode: int,
    expected_status: str,
    monkeypatch: pytest.MonkeyPatch,
    binop_file: Path,
    binop_Add_LocIdx: LocIndex,
) -> None:
    """Mocked trial to ensure mutated cache files are removed after running."""
    genome: Genome = Genome(source_file=binop_file)

    mutation_op: type[ast.operator] = ast.Mult

    expected_cfile: Path = Path(importlib.util.cache_from_source(str(binop_file)))

    def mock_subprocess_run(*args: object, **kwargs: object) -> CompletedProcess[str]:
        return CompletedProcess(args="pytest", returncode=returncode)

    monkeypatch.setattr(subprocess, "run", mock_subprocess_run)

    trial: MutantTrialResult = run.create_mutation_run_trial(
        genome=genome,
        target_idx=binop_Add_LocIdx,
        mutation_op=mutation_op,
        test_cmds=["pytest"],
        max_runtime=10,
    )

    # mutated cache files should be removed after trial run
    assert not expected_cfile.exists()
    assert trial.status == expected_status


@pytest.mark.parametrize("returncode", [1, -9])
def test_clean_trial_exception(
    binop_file: Path, monkeypatch: pytest.MonkeyPatch, returncode: int
) -> None:
    """Ensure clean trial raises a BaselineTestException on non-zero returncode"""

    def mock_subprocess_run(*args: object, **kwargs: object) -> CompletedProcess[str]:
        return CompletedProcess(args="pytest", returncode=returncode)

    monkeypatch.setattr(subprocess, "run", mock_subprocess_run)

    with pytest.raises(BaselineTestException):
        run.clean_trial(binop_file.parent, ["pytest"])


def test_clean_trial_timedelta(binop_file: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Clean trial results in a timedelta object."""

    def mock_subprocess_run(*args: object, **kwargs: object) -> CompletedProcess[str]:
        return CompletedProcess(args="pytest", returncode=0)

    monkeypatch.setattr(subprocess, "run", mock_subprocess_run)

    result: timedelta = run.clean_trial(binop_file.parent, ["pytest"])
    assert isinstance(result, timedelta)


def test_generate_sample(binop_file: Path, sorted_binop_expected_locs: list[LocIndex]) -> None:
    """Sample generation from targets results in a sorted list."""
    ggrp: GenomeGroup = GenomeGroup(binop_file)
    sample: list[GenomeGroupTarget] = run.get_sample(ggrp, ignore_coverage=True)

    gt: GenomeGroupTarget
    for gt in sample:
        assert gt.source_path == binop_file

    assert [gt.loc_idx for gt in sample] == sorted_binop_expected_locs


def test_generate_sample_FileNotFoundError(
    binop_file: Path, sorted_binop_expected_locs: list[LocIndex]
) -> None:
    """If coverage file is not found, return the targets without coverage."""
    ggrp: GenomeGroup = GenomeGroup(binop_file)
    ggrp.set_coverage(coverage_file="somethingbad")

    sample: list[GenomeGroupTarget] = run.get_sample(ggrp, ignore_coverage=False)
    assert [gt.loc_idx for gt in sample] == sorted_binop_expected_locs


@pytest.mark.parametrize("popsize, nlocs, nexp", [(3, 1, 1), (3, 2, 2), (3, 5, 3)])
def test_get_mutation_sample_locations(
    popsize: int, nlocs: int, nexp: int, mock_LocIdx: LocIndex
) -> None:
    """Test sample size draws for the mutation sample."""
    mock_src_file: Path = Path("source.py")
    mock_sample: list[GenomeGroupTarget] = [
        GenomeGroupTarget(*i) for i in [(mock_src_file, mock_LocIdx)] * popsize
    ]

    result: list[GenomeGroupTarget] = run.get_mutation_sample_locations(mock_sample, nlocs)
    assert len(result) == nexp


@pytest.mark.parametrize("nloc", [0, -1], ids=["zero", "negative integer"])
def test_get_mutation_sample_locations_ValueError(nloc: int, mock_LocIdx: LocIndex) -> None:
    """Zero and negative integer sample sizes raise a value error."""
    ggt: list[GenomeGroupTarget] = [GenomeGroupTarget(Path("src.py"), mock_LocIdx)]

    with pytest.raises(ValueError, match="n_locations"):
        _: list[GenomeGroupTarget] = run.get_mutation_sample_locations(ggt, nloc)


def test_get_genome_group_folder_and_file(tmp_path: Path) -> None:
    """Genome Group initialization from run using exclusions and folder/file configs."""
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

    tf: Path
    for tf in test_files:
        temp_py: TextIO
        with open(tf, "w") as temp_py:
            temp_py.write("import this")

    config: Config = Config(exclude_files=[tmp_path / "first.py"], filter_codes=["bn", "ix"])

    expected_keys: list[Path] = sorted([tmp_path / "second.py", f / "third.py"])

    # test using a folder including exclusions
    ggrp: GenomeGroup = run.get_genome_group(src_loc=tmp_path, config=config)

    assert sorted(ggrp.keys()) == expected_keys
    g: Genome
    for g in ggrp.values():
        assert g.filter_codes == {"bn", "ix"}

    # test using only a file and empty config
    ggrp2: GenomeGroup = run.get_genome_group(src_loc=tmp_path / "first.py", config=Config())
    assert sorted(ggrp2.keys()) == [tmp_path / "first.py"]
    for g in ggrp2.values():
        assert g.filter_codes == set()


@pytest.mark.parametrize(
    "return_code, config",
    [
        (0, Config(break_on_survival=True)),
        (1, Config(break_on_detected=True)),
        (2, Config(break_on_error=True)),
        (3, Config(break_on_timeout=True)),
        (4, Config(break_on_unknown=True)),
    ],
    ids=["survival", "detected", "err", "timeout", "unknown"],  # err, not error, for pytest output
)
def test_break_on_check(
    return_code: int, config: Config, mock_Mutant: MutantReport, mock_LocIdx: LocIndex
) -> None:
    # positive case
    mtr: MutantTrialResult = MutantTrialResult(mock_Mutant, return_code)
    result: bool = run.trial_output_check_break(mtr, config, Path("file.py"), mock_LocIdx)
    assert result

    # negative case
    # using the default Config has no break-on settings
    result = run.trial_output_check_break(mtr, Config(), Path("file.py"), mock_LocIdx)
    assert not result


@pytest.mark.parametrize("return_code", range(5))
def test_break_only_on_the_status_of_the_trial(
    return_code: int, mock_Mutant: MutantReport, mock_LocIdx: LocIndex
) -> None:
    """The settings for the other statuses make no difference."""
    settings: list[str] = ["survival", "detected", "error", "timeout", "unknown"]
    config: Config = Config()
    i: int
    name: str
    for i, name in enumerate(settings):
        setattr(config, f"break_on_{name}", i != return_code)

    trial: MutantTrialResult = MutantTrialResult(mock_Mutant, return_code)
    assert not run.trial_output_check_break(trial, config, Path("a.py"), mock_LocIdx)


####################################################################################################
# PROPERTY TESTS
####################################################################################################


TEXT_STRATEGY: Final[st.SearchStrategy[str]] = st.text(
    alphabet=st.characters(blacklist_categories=("Cs", "Cc", "Po")), min_size=1
)
VALID_COLORS: Final[list[str]] = ["red", "green", "yellow", "blue"]


@given(TEXT_STRATEGY, TEXT_STRATEGY)
def test_colorize_output_invariant_return(o: str, c: str) -> None:
    """Property:
    1. Colorized output always returns the unmodified string for invalid entries.
    """
    assume(c not in VALID_COLORS)

    result: str = run.colorize_output(o, c)
    assert result == o


@pytest.mark.parametrize("color", VALID_COLORS)
@given(TEXT_STRATEGY)
def test_colorize_output_invariant_valid(color: str, o: str) -> None:
    """Property:
    1. Valid colorized output start and end with assumed terminal markers.
    """
    result: str = run.colorize_output(o, color)
    assert result.startswith("\x1b[")
    assert result.endswith("\x1b[0m")


####################################################################################################
# SLOW TESTS: RUN THE FULL TRIAL FUNCTION ACROSS TMP_PATH_FACTORY FILES
####################################################################################################


@pytest.fixture
def change_to_tmp(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Change to temp directory for writing parallel cache files if needed."""
    monkeypatch.chdir(tmp_path)


@pytest.mark.slow
@pytest.mark.parametrize(
    "bos, bod, exp_trials", [(False, False, 6), (True, True, 1), (False, True, 1)]
)
@pytest.mark.parametrize("parallel", [False, True])
def test_run_mutation_trials_good_binop(
    bos: bool,
    bod: bool,
    exp_trials: int,
    parallel: bool,
    single_binop_file_with_good_test: FileAndTest,
    change_to_tmp: None,
) -> None:
    """Slow test to run detection trials on a simple mutation on a binop.

    Based on fixture, there is one Add operation, with 6 substitutions e.g.
    sub, div, mult, pow, mod, floordiv, therefore, 6 total trials are expected for a full run
    and 1 trial is expected when break on detected is used.

    Args:
        bos: break on survival
        bod: break on detection
        exp_trials: number of expected trials
        single_binop_file_with_good_test: fixture for single op with a good test
    """
    test_cmds: list[str] = f"pytest {single_binop_file_with_good_test.test_file.resolve()}".split()

    config: Config = Config(
        n_locations=100, break_on_survival=bos, break_on_detected=bod, multi_processing=parallel
    )

    results_summary: ResultsSummary = run.run_mutation_trials(
        single_binop_file_with_good_test.src_file.resolve(), test_cmds=test_cmds, config=config
    )

    assert len(results_summary.results) == exp_trials
    assert not run.PARALLEL_PYCACHE_DIR.exists()

    # in all trials the status should be detected
    mutant_trial: MutantTrialResult
    for mutant_trial in results_summary.results:
        assert mutant_trial.return_code == 1
        assert mutant_trial.status == "DETECTED"


@pytest.mark.slow
@pytest.mark.parametrize(
    "bos, bod, exp_trials", [(False, False, 6), (True, True, 1), (True, False, 1)]
)
@pytest.mark.parametrize("parallel", [False, True])
def test_run_mutation_trials_bad_binop(
    bos: bool,
    bod: bool,
    exp_trials: int,
    parallel: bool,
    single_binop_file_with_bad_test: FileAndTest,
    change_to_tmp: None,
) -> None:
    """Slow test to run detection trials on a simple mutation on a binop.

    Based on fixture, there is one Add operation, with 6 substitutions e.g.
    sub, div, mult, pow, mod, floordiv, therefore, 6 total trials are expected for a full run
    and 1 trial is expected when break on detected is used.

    Args:
        bos: break on survival
        bod: break on detection
        exp_trials: number of expected trials
        single_binop_file_with_good_test: fixture for single op with a good test
    """
    test_cmds: list[str] = f"pytest {single_binop_file_with_bad_test.test_file.resolve()}".split()

    config: Config = Config(
        n_locations=100, break_on_survival=bos, break_on_detected=bod, multi_processing=parallel
    )

    results_summary: ResultsSummary = run.run_mutation_trials(
        single_binop_file_with_bad_test.src_file.resolve(), test_cmds=test_cmds, config=config
    )

    assert len(results_summary.results) == exp_trials

    # in all trials the status should be survivors
    mutant_trial: MutantTrialResult
    for mutant_trial in results_summary.results:
        assert mutant_trial.return_code == 0
        assert mutant_trial.status == "SURVIVED"


@pytest.mark.slow
@pytest.mark.parametrize("bot, exp_timeout_trials", [(False, 3), (True, 2)])
def test_run_mutation_trials_timeout(
    bot: bool, exp_timeout_trials: int, sleep_timeout: FileAndTest, change_to_tmp: None
) -> None:
    """Slow test to run detection trials on a simple mutation on a binop.

    Based on fixture, there are 2 substitutions e.g. and one if statement:
    one of these changes will cause the sleep function to be executed
    resulting in a Timeout. In total there are 6 total mutations, 3 of which will timeout.

    Args:
        bot: break on timeout
        exp_trials: number of expected trials
        sleep_timeout: fixture for single op with a timeout test
    """

    test_cmds: list[str] = f"pytest {sleep_timeout.test_file.resolve()}".split()
    max_runtime: int = 1  # manually set to keep the timeout time reasonable

    config: Config = Config(
        n_locations=100,
        break_on_survival=False,
        break_on_detected=False,
        break_on_timeout=bot,
        max_runtime=max_runtime,
    )

    results_summary: ResultsSummary = run.run_mutation_trials(
        sleep_timeout.src_file.resolve(), test_cmds=test_cmds, config=config
    )

    # in all trials the status should be survivors or timeouts
    mutant_trial: MutantTrialResult
    for mutant_trial in results_summary.results:
        assert mutant_trial.return_code in {0, 3}
        if mutant_trial.return_code == 0:
            assert mutant_trial.status == "SURVIVED"
        else:
            assert mutant_trial.status == "TIMEOUT"

    timeout_results: list[MutantTrialResult] = [
        mutant_trial for mutant_trial in results_summary.results if mutant_trial.status == "TIMEOUT"
    ]

    # It's possible the timeout will exceed in CI, rare but seen on Windows
    # Assumed to be an IO thing or shared fixture problem in multiple environments
    # Generally, these are expected to be equal
    assert len(timeout_results) >= exp_timeout_trials
