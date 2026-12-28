"""Tests for run."""

import ast
import contextlib
import importlib.util
import logging
import os
import random
import signal
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import AbstractContextManager
from datetime import timedelta
from io import StringIO
from pathlib import Path
from typing import Any, Final, TextIO
from unittest import mock

import hypothesis.strategies as st
import pytest
from hypothesis import assume, given

from mutatest2 import run
from mutatest2.api import Genome, GenomeGroup, GenomeGroupTarget, Mutant
from mutatest2.run import (
    BaselineTestException,
    Config,
    MutantReport,
    MutantTrialResult,
    ResultsSummary,
)
from mutatest2.tests.conftest import FileAndTest
from mutatest2.transformers import LocIndex

RETURN_CODE_MAPPINGS: Final[list[tuple[int, str]]] = [
    (0, "SURVIVED"),
    (1, "DETECTED"),
    (2, "DETECTED"),
    (3, "UNKNOWN"),
    (4, "ERROR"),
    (5, "ERROR"),
    (6, "UNKNOWN"),
    (-1, "DETECTED"),
    (-11, "DETECTED"),
    (0xC0000005, "DETECTED"),
    (0xC0000000, "DETECTED"),
    (run.TIMEOUT_RETURN_CODE, "TIMEOUT"),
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
    mutant: Mutant = genome.mutate(binop_Add_LocIdx, mutation_op)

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


def skip_clean_trial(monkeypatch: pytest.MonkeyPatch) -> None:
    """Don't run the unchanged tests before the trials, but leave their cache folder."""

    def make_folder(cache_folder: Path, *args: object) -> None:
        cache_folder.mkdir(parents=True)

    monkeypatch.setattr(run, "clean_trial", make_folder)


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

    def mock_run_with_timeout(
        cmds: list[str], timeout: float, env: dict[str, str], max_memory: int | None = None
    ) -> int | None:
        cache_folder: Path = Path(env["PYTHONPYCACHEPREFIX"])
        calls.append((cmds, timeout, cache_folder, list(cache_folder.rglob("*.pyc"))))
        return None if returncode == run.TIMEOUT_RETURN_CODE else returncode

    monkeypatch.setattr(run, "run_with_timeout", mock_run_with_timeout)

    trial: MutantTrialResult = run.create_mutation_run_trial(
        genome=Genome(source_file=binop_file),
        target_idx=binop_Add_LocIdx,
        mutation_op=ast.Mult,
        test_cmds=["pytest"],
        max_runtime=10,
        buffer=2.5,
    )

    cmds: list[str]
    timeout: float
    cache_folder: Path
    mutants: list[Path]
    [(cmds, timeout, cache_folder, mutants)] = calls
    assert trial.status == expected_status
    assert cmds == ["pytest"]
    assert timeout == 12.5
    assert [m.name for m in mutants] == [f"binops.{sys.implementation.cache_tag}.pyc"]
    assert not cache_folder.exists()


@pytest.mark.parametrize("condition, mutation", [("True", "If_False"), ("0", "If_True")])
def test_constant_condition_is_only_swapped(
    condition: str, mutation: str, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """``if True`` can only become ``if False``. There is no original condition to go back to."""
    monkeypatch.setattr(run, "run_with_timeout", lambda *args, **kwargs: 0)
    skip_clean_trial(monkeypatch)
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
    monkeypatch.setattr(run, "run_with_timeout", lambda *args, **kwargs: 0)
    skip_clean_trial(monkeypatch)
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
    monkeypatch.setattr(run, "run_with_timeout", lambda *args, **kwargs: 0)
    skip_clean_trial(monkeypatch)
    other: Path = run.PARALLEL_PYCACHE_DIR / "other.txt"
    other.parent.mkdir()
    other.touch()

    run.run_mutation_trials(binop_file, ["pytest"], Config(n_locations=1))

    assert other.exists()


def test_git_ignores_the_parallel_cache_folder(change_to_tmp: None) -> None:
    """Also if the folder stays, because the run was killed or another one still uses it."""
    subprocess.run(["git", "init", "-q"], check=True)
    Path(".gitignore").write_text("*.txt\n")
    Path("source.py").write_text("a = 1 + 2\n")
    subprocess.run(["git", "add", "."], check=True)
    Path("command.py").write_text(
        "import os, source, subprocess\n"
        "if 'PYTHONPYCACHEPREFIX' in os.environ:\n"
        "    command = ['git', 'status', '--porcelain', '-uall']\n"
        "    output = subprocess.check_output(command, text=True)\n"
        "    open(f'{os.getpid()}.txt', 'w').write(output)\n"
    )
    command: list[str] = [sys.executable, "command.py"]
    config: Config = Config(n_locations=1, break_on_survival=True, workers=None)

    run.check_mutants_are_loaded(Path("source.py"), command, config)
    assert not run.PARALLEL_PYCACHE_DIR.exists()
    run.run_mutation_trials(Path("source.py"), command, config)
    assert not run.PARALLEL_PYCACHE_DIR.exists()

    lines: set[str] = {
        line for file in Path.cwd().glob("*.txt") for line in file.read_text().splitlines()
    }
    assert "?? command.py" in lines
    assert not [line for line in lines if str(run.PARALLEL_PYCACHE_DIR) in line]


def test_parallel_cache_folder_of_another_run_stays_ignored(change_to_tmp: None) -> None:
    run.create_parallel_cache_folder()
    (run.PARALLEL_PYCACHE_DIR / "other").mkdir()
    run.remove_parallel_cache_folder()
    assert (run.PARALLEL_PYCACHE_DIR / ".gitignore").read_text().endswith("\n*\n")


def order_of_trials(
    source: Path, seed: int | None, parallel: bool = False
) -> list[tuple[int, str]]:
    """The mutations that a run tries at each location, in order."""
    config: Config = Config(n_locations=9, random_seed=seed, workers=None if parallel else 1)
    summary: ResultsSummary = run.run_mutation_trials(source, [sys.executable, "-c", ""], config)
    return [(trial.mutant.src_idx.lineno, str(trial.mutant.mutation)) for trial in summary.results]


def test_same_seed_gives_the_same_order_of_mutations(change_to_tmp: None) -> None:
    """Also in parallel, where each worker has a random state of its own."""
    source: Path = Path("source.py")
    source.write_text("a = 1 + 2\nb = 1 + 2\nc = a < b\n")

    first: list[tuple[int, str]] = order_of_trials(source, seed=1)
    assert order_of_trials(source, seed=1) == first
    assert sorted(order_of_trials(source, seed=1, parallel=True)) == sorted(first)
    assert order_of_trials(source, seed=1, parallel=True) == first
    assert order_of_trials(source, seed=2) != first


def test_order_of_mutations_does_not_depend_on_the_order_of_the_set(mock_LocIdx: LocIndex) -> None:
    """The order of a set of types differs between processes. A dict keeps the order it is given."""
    target: GenomeGroupTarget = GenomeGroupTarget(Path("source.py"), mock_LocIdx)
    one: dict[Any, None] = dict.fromkeys([ast.Sub, ast.Mult, ast.Div])
    other: dict[Any, None] = dict.fromkeys([ast.Div, ast.Sub, ast.Mult])

    assert run.order_of_mutations(one, target, 3) == run.order_of_mutations(other, target, 3)


def test_order_of_mutations_varies_without_a_seed(mock_LocIdx: LocIndex) -> None:
    target: GenomeGroupTarget = GenomeGroupTarget(Path("source.py"), mock_LocIdx)
    orders: set[tuple[Any, ...]] = {
        tuple(run.order_of_mutations(set(range(9)), target, None)) for _ in range(20)
    }
    assert len(orders) > 1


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

    monkeypatch.setattr(run, "run_with_timeout", lambda *args, **kwargs: returncode)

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


@pytest.mark.parametrize("show_output", [False, True])
def test_clean_trial_exception(show_output: bool, change_to_tmp: None) -> None:
    """Tests that fail in any case are not blamed on the trials."""
    command: list[str] = [sys.executable, "-c", "raise SystemExit(3)"]
    detail: str = "The command was" if show_output else "without --quiet"

    error: pytest.ExceptionInfo[BaselineTestException]
    with pytest.raises(BaselineTestException, match=r"any mutation \(exit code 3\)") as error:
        run.clean_trial(Path("first"), command, show_output, copies=2)

    assert detail in str(error.value)


def test_clean_trial_timedelta(change_to_tmp: None) -> None:
    """Clean trial results in a timedelta object."""
    result: timedelta = run.clean_trial(Path("first"), [sys.executable, "-c", ""])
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


@pytest.mark.parametrize(
    "machine, allowed, limit, expected",
    [
        (8, 8, "max 100000", 8),
        (8, 3, "max 100000", 3),
        (8, None, None, 8),
        (None, None, None, 1),
        (8, 8, "200000 100000", 2),
        (8, 8, "150000 100000", 2),
        (8, 8, "10000 100000", 1),
        (2, 2, "400000 100000", 2),
        (8, 8, "", 8),
    ],
)
def test_available_processors(
    machine: int | None,
    allowed: int | None,
    limit: str | None,
    expected: int,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The machine may have more processors than this process may use."""
    monkeypatch.setattr(os, "cpu_count", lambda: machine)
    if allowed is None:
        monkeypatch.delattr(os, "sched_getaffinity", raising=False)
    else:
        monkeypatch.setattr(os, "sched_getaffinity", lambda _: set(range(allowed)), raising=False)
    file: Path = tmp_path / "cpu.max"
    if limit is not None:
        file.write_text(f"{limit}\n")
    assert run.available_processors(file) == expected


@pytest.mark.usefixtures("default_pycache")
@pytest.mark.parametrize("workers", [1, 3])
def test_number_of_trials_at_the_same_time(
    workers: int, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    Path("source.py").write_text("a = 1 + 2\nb = 1 + 2\nc = 1 + 2\n")
    together: threading.Barrier = threading.Barrier(workers)
    running: set[int] = set()
    counts: list[int] = []

    def trial(genome: Genome, target: LocIndex, mutation: Any, *_: object) -> MutantTrialResult:
        running.add(threading.get_ident())
        together.wait(timeout=10)
        counts.append(len(running))
        time.sleep(0.1)  # Others would start now, if there were more workers.
        running.discard(threading.get_ident())
        return MutantTrialResult(MutantReport(Path("source.py"), target, mutation), 0)

    genomes: GenomeGroup = GenomeGroup(Path("source.py"))
    config: Config = Config(break_on_survival=True, workers=workers)
    results: list[MutantTrialResult] = run.run_trials(
        genomes, sorted(genomes.targets, key=str), [], config, trial
    )
    assert (len(results), max(counts)) == (3, workers)


@given(available=st.integers(1, 10_000), percentage=st.integers(1, 100))
def test_percentage_of_locations_is_rounded_up(available: int, percentage: int) -> None:
    drawn: int = run.locations_to_draw(available, Config(n_locations=3, percentage=percentage))
    assert (drawn - 1) * 100 < available * percentage <= drawn * 100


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


@given(
    sizes=st.lists(st.integers(1, 6), min_size=1, max_size=5),
    data=st.data(),
    seed=st.integers(0, 5),
)
def test_spread_sample_takes_from_every_file_in_turn(
    sizes: list[int], data: st.DataObject, seed: int
) -> None:
    space: list[GenomeGroupTarget] = [
        GenomeGroupTarget(Path(f"{file}.py"), LocIndex("BinOp", line, 0, ast.Add))
        for file, size in enumerate(sizes)
        for line in range(size)
    ]
    n: int = data.draw(st.integers(1, len(space)))

    random.seed(seed)
    drawn: list[GenomeGroupTarget] = run.get_mutation_sample_locations(space, n, spread=True)
    random.seed(seed)
    assert run.get_mutation_sample_locations(space, n, spread=True) == drawn

    assert len(set(drawn)) == n
    assert set(drawn) <= set(space)
    counts: list[int] = [
        sum(t.source_path.stem == str(i) for t in drawn) for i in range(len(sizes))
    ]
    # A file only has fewer than another by more than one if it has no location left.
    count: int
    size: int
    for count, size in zip(counts, sizes, strict=True):
        assert count == size or count >= max(counts) - 1


def test_spread_sample_reaches_small_files() -> None:
    """A random sample would nearly always miss the file with one location."""
    large: list[GenomeGroupTarget] = [
        GenomeGroupTarget(Path("large.py"), LocIndex("BinOp", line, 0, ast.Add))
        for line in range(1000)
    ]
    small: GenomeGroupTarget = GenomeGroupTarget(Path("small.py"), LocIndex("BinOp", 1, 0, ast.Add))
    assert small in run.get_mutation_sample_locations([*large, small], 2, spread=True)


def test_the_sample_is_a_plain_random_one_unless_asked() -> None:
    space: list[GenomeGroupTarget] = [
        GenomeGroupTarget(Path("source.py"), LocIndex("BinOp", line, 0, ast.Add))
        for line in range(50)
    ]
    random.seed(0)
    expected: list[GenomeGroupTarget] = random.sample(space, 5)

    random.seed(0)
    assert run.get_mutation_sample_locations(space, 5) == expected
    assert not Config().spread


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
        (4, Config(break_on_error=True)),
        (run.TIMEOUT_RETURN_CODE, Config(break_on_timeout=True)),
        (3, Config(break_on_unknown=True)),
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


@pytest.mark.parametrize("return_code", [0, 1, 4, run.TIMEOUT_RETURN_CODE, 3])
def test_break_only_on_the_status_of_the_trial(
    return_code: int, mock_Mutant: MutantReport, mock_LocIdx: LocIndex
) -> None:
    """The settings for the other statuses make no difference."""
    settings: list[str] = ["survival", "detected", "error", "timeout", "unknown"]
    codes: list[int] = [0, 1, 4, run.TIMEOUT_RETURN_CODE, 3]
    config: Config = Config()
    i: int
    name: str
    for i, name in enumerate(settings):
        setattr(config, f"break_on_{name}", codes[i] != return_code)

    trial: MutantTrialResult = MutantTrialResult(mock_Mutant, return_code)
    assert not run.trial_output_check_break(trial, config, Path("a.py"), mock_LocIdx)


@pytest.mark.parametrize(
    "code, text",
    [(1, "Detected at"), (2, "Detected (broken import) at"), (-11, "Detected (crash) at")],
)
def test_reason_of_a_detection_is_logged(
    code: int,
    text: str,
    mock_Mutant: MutantReport,
    mock_LocIdx: LocIndex,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level("INFO", logger="mutatest2.run")
    trial: MutantTrialResult = MutantTrialResult(mock_Mutant, code)
    run.trial_output_check_break(trial, Config(), Path("a.py"), mock_LocIdx)
    assert f"Result: {text} a.py" in caplog.text


@pytest.mark.usefixtures("default_pycache")
@pytest.mark.parametrize("trial_runner", [run.create_mutation_run_trial])
def test_interrupted_trial_leaves_no_mutant(
    trial_runner: Callable[..., MutantTrialResult],
    monkeypatch: pytest.MonkeyPatch,
    change_to_tmp: None,
) -> None:
    """Python would run a mutant that is left in the cache as if it were the real code."""
    mutants: list[Path] = []

    def interrupted(*args: object, **kwargs: object) -> None:
        mutants.extend(Path.cwd().rglob("*.pyc"))
        raise KeyboardInterrupt

    monkeypatch.setattr(run, "run_with_timeout", interrupted)
    Path("source.py").write_text("a = 1 + 2\n")
    genome: Genome = Genome("source.py")
    target: LocIndex
    [target] = genome.targets

    with pytest.raises(KeyboardInterrupt):
        trial_runner(genome, target, ast.Mult, ["pytest"], 10)

    assert len(mutants) == 1
    assert not list(Path.cwd().rglob("*.pyc"))


@pytest.fixture
def stopping(monkeypatch: pytest.MonkeyPatch) -> Iterator[run.Stopping]:
    """A new state for the test, and the signal handlers that were there before it."""
    monkeypatch.setattr(run, "STOPPING", run.Stopping())
    previous: dict[int, Any] = {
        number: signal.getsignal(number) for number in [signal.SIGINT, signal.SIGTERM]
    }
    if hasattr(signal, "SIGHUP"):
        previous[signal.SIGHUP] = signal.getsignal(signal.SIGHUP)
    yield run.STOPPING
    number: int
    handler: Any
    for number, handler in previous.items():
        signal.signal(number, handler)


SLEEP: Final[list[str]] = [sys.executable, "-c", "import time; time.sleep(60)"]


@pytest.mark.parametrize("name", ["SIGINT", "SIGTERM"])
def test_signal_outside_of_a_trial_ends_the_process(name: str, stopping: run.Stopping) -> None:
    number: int = getattr(signal, name)
    run.exit_on_signals()
    stop: pytest.ExceptionInfo[SystemExit]
    with pytest.raises(SystemExit) as stop:
        signal.raise_signal(number)
    assert stop.value.code == 128 + number


def test_signal_in_a_trial_waits_for_the_cleaning_up(stopping: run.Stopping) -> None:
    """The test command ends at once, and nothing interrupts what comes after it."""
    run.exit_on_signals()
    threading.Timer(0.5, signal.raise_signal, [signal.SIGTERM]).start()
    cleaned_up: bool = False

    stop: pytest.ExceptionInfo[SystemExit]
    with pytest.raises(SystemExit) as stop, stopping.after_trial():
        assert run.run_with_timeout(SLEEP, timeout=50) not in {0, None}
        signal.raise_signal(signal.SIGINT)
        cleaned_up = True

    assert cleaned_up
    assert stop.value.code == 128 + signal.SIGTERM


def test_command_that_starts_after_the_signal_is_stopped(stopping: run.Stopping) -> None:
    """The signal can come when the trial has begun, but its command is not running yet."""
    left: list[bool] = []
    with stopping.after_trial():
        stopping.request(lambda: left.append(True))
        assert run.run_with_timeout(SLEEP, timeout=50) not in {0, None}
        assert not left
    assert left == [True]


# Without a mutant this ends at once. With a mutant it reports that it runs, and waits.
WAITS_WITH_A_MUTANT: Final[str] = """
import os, pathlib, time, source
if (source.a, source.b) != (3, 3):
    pathlib.Path(f"{os.getpid()}.started").touch()
    time.sleep(60)
"""


@pytest.mark.usefixtures("change_to_tmp")
def test_parallel_trials_clean_up_after_an_interruption(stopping: run.Stopping) -> None:
    """Without the handlers of the command line tool, Ctrl+C is an exception in the main thread."""
    Path("source.py").write_text("a = 1 + 2\nb = 1 + 2\n")

    def interrupt_when_running() -> None:
        while not list(Path().glob("*.started")):
            time.sleep(0.01)
        signal.raise_signal(signal.SIGINT)

    signal.signal(signal.SIGINT, signal.default_int_handler)
    threading.Thread(target=interrupt_when_running).start()
    start: float = time.monotonic()
    with pytest.raises(KeyboardInterrupt):
        run.run_mutation_trials(
            Path("source.py"),
            [sys.executable, "-c", WAITS_WITH_A_MUTANT],
            Config(n_locations=2, workers=None, max_runtime=50),
        )

    assert time.monotonic() - start < 20
    assert not run.PARALLEL_PYCACHE_DIR.exists()

    # The next run starts afresh.
    config: Config = Config(n_locations=1, break_on_survival=True)
    summary: ResultsSummary = run.run_mutation_trials(
        Path("source.py"), [sys.executable, "-c", ""], config
    )
    assert [trial.status for trial in summary.results] == ["SURVIVED"]


def test_no_more_trials_after_a_request_to_stop(
    stopping: run.Stopping, binop_file: Path, mock_LocIdx: LocIndex
) -> None:
    stopping.request(lambda: None)
    target: GenomeGroupTarget = GenomeGroupTarget(binop_file, mock_LocIdx)
    ggrp: GenomeGroup = GenomeGroup(binop_file)
    runner: mock.Mock = mock.Mock()
    assert run.mutation_sample_dispatch(target, ggrp, ["pytest"], Config(), runner) == []
    runner.assert_not_called()


@pytest.mark.slow
@pytest.mark.skipif(sys.platform == "win32", reason="Windows can't send these signals.")
@pytest.mark.parametrize("options", [[], ["--jobs=auto"]], ids=["serial", "parallel"])
@pytest.mark.parametrize(
    "name, whole_group", [("SIGINT", True), ("SIGTERM", True), ("SIGTERM", False)]
)
def test_stopped_command_cleans_up(
    name: str,
    whole_group: bool,
    options: list[str],
    change_to_tmp: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Ctrl+C goes to every process of the command, `kill` to the first, `timeout` to all."""
    monkeypatch.delenv("PYTHONPYCACHEPREFIX", raising=False)
    Path("source.py").write_text("a = 1 + 2\nb = 1 + 2\n")
    Path("command.py").write_text(WAITS_WITH_A_MUTANT)
    command: list[str] = [sys.executable, "-c", "from mutatest2.cli import cli_main; cli_main()"]
    command += ["-s", "source.py", "-m", "f", "-t", f"'{sys.executable}' command.py", *options]
    process: subprocess.Popen[bytes] = subprocess.Popen(command, start_new_session=True)
    try:
        deadline: float = time.monotonic() + 30
        while not list(Path.cwd().glob("*.started")):
            assert time.monotonic() < deadline
            time.sleep(0.05)

        number: int = getattr(signal, name)
        if whole_group:
            os.killpg(process.pid, number)
        else:
            process.send_signal(number)

        assert process.wait(timeout=20) == 128 + number
    finally:
        with contextlib.suppress(ProcessLookupError):
            os.killpg(process.pid, signal.SIGKILL)

    # The cache may still hold the real code, from the run without a mutant.
    show: list[str] = [sys.executable, "-c", "import source; print(source.a, source.b)"]
    assert subprocess.run(show, capture_output=True, check=True).stdout.split() == [b"3", b"3"]
    assert not run.PARALLEL_PYCACHE_DIR.exists()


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
    stdout: mock.MagicMock
    with mock.patch.object(sys, "stdout") as stdout, mock.patch.dict(os.environ, {"NO_COLOR": ""}):
        stdout.isatty.return_value = True
        result: str = run.colorize_output(o, color)
    assert result.startswith("\x1b[")
    assert result.endswith("\x1b[0m")


@pytest.mark.parametrize(
    "terminal, variable, colored",
    [(True, None, True), (True, "", True), (True, "1", False), (False, None, False)],
    ids=["terminal", "empty NO_COLOR", "NO_COLOR", "file"],
)
def test_colors_only_for_a_terminal(
    terminal: bool, variable: str | None, colored: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("NO_COLOR", raising=False)
    if variable is not None:
        monkeypatch.setenv("NO_COLOR", variable)
    monkeypatch.setattr(sys.stdout, "isatty", lambda: terminal)
    assert (run.colorize_output("a", "red") != "a") == colored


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
        n_locations=100,
        break_on_survival=bos,
        break_on_detected=bod,
        workers=None if parallel else 1,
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
        n_locations=100,
        break_on_survival=bos,
        break_on_detected=bod,
        workers=None if parallel else 1,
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
@pytest.mark.parametrize("bot, exp_timeout_trials", [(False, 2), (True, 2)])
def test_run_mutation_trials_timeout(
    bot: bool, exp_timeout_trials: int, sleep_timeout: FileAndTest, change_to_tmp: None
) -> None:
    """Slow test to run detection trials on a simple mutation on a binop.

    There are 4 mutations in the fixture: one for each of the two constants, and two for the if
    statement. The sleep function still runs in 2 of them, which gives a timeout.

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
        assert mutant_trial.return_code in {0, run.TIMEOUT_RETURN_CODE}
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


@pytest.mark.parametrize("parallel", [False, True])
def test_run_stops_if_the_tests_need_the_default_cache(parallel: bool, change_to_tmp: None) -> None:
    """Such tests fail in every trial, so without this all mutants would look detected."""
    Path("source.py").write_text("a = 1 + 2\n")
    code: str = "import sys; sys.exit(5 if sys.pycache_prefix else 0)"
    config: Config = Config(n_locations=1, break_on_survival=True, workers=None if parallel else 1)

    def trials() -> ResultsSummary:
        return run.run_mutation_trials(Path("source.py"), [sys.executable, "-c", code], config)

    # mutatest2 may be running itself in parallel, and then the variable is already set.
    with mock.patch.dict(os.environ):
        os.environ.pop("PYTHONPYCACHEPREFIX", None)
        with pytest.raises(BaselineTestException, match=r"of a trial \(exit code 5\)"):
            trials()

    assert not run.PARALLEL_PYCACHE_DIR.exists()


def has_ended(pid: int) -> bool:
    """Whether a process ends within a few seconds. The system needs a moment to stop it."""
    deadline: float = time.monotonic() + 5
    while time.monotonic() < deadline:
        try:
            # The state comes after the name, which is in brackets. Z is a process that has ended.
            if Path(f"/proc/{pid}/stat").read_text().rpartition(")")[2].split()[0] == "Z":
                return True
        except (FileNotFoundError, ProcessLookupError):
            return True
        time.sleep(0.01)
    return False


STARTS_ANOTHER_PROCESS: Final[str] = """
import subprocess, sys, time
child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
with open("pid.txt", "w") as file:
    file.write(str(child.pid))
time.sleep(60)
"""


@pytest.mark.skipif(sys.platform != "linux", reason="Looks up processes in /proc.")
def test_timeout_stops_everything_that_the_command_started(change_to_tmp: None) -> None:
    """Such as a server that the tests use."""
    assert run.run_with_timeout([sys.executable, "-c", STARTS_ANOTHER_PROCESS], timeout=2) is None
    assert has_ended(int(Path("pid.txt").read_text()))


@pytest.mark.skipif(sys.platform != "linux", reason="Looks up processes in /proc.")
def test_interrupt_stops_everything_that_the_command_started(
    change_to_tmp: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Ctrl+C in a terminal doesn't reach the command, because it has a process group of its own."""
    wait: Callable[[subprocess.Popen[bytes]], int] = subprocess.Popen.wait

    def interrupted_wait(self: subprocess.Popen[bytes], timeout: float | None = None) -> int:
        if timeout is not None:
            while not (Path("pid.txt").exists() and Path("pid.txt").read_text()):
                time.sleep(0.01)
            raise KeyboardInterrupt
        return wait(self)

    monkeypatch.setattr(subprocess.Popen, "wait", interrupted_wait)
    with pytest.raises(KeyboardInterrupt):
        run.run_with_timeout([sys.executable, "-c", STARTS_ANOTHER_PROCESS], timeout=60)
    assert has_ended(int(Path("pid.txt").read_text()))


def test_command_gets_the_environment_and_its_return_code_is_kept(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    code: str = "import os, sys; sys.exit(int(os.environ['CODE']))"
    assert run.run_with_timeout([sys.executable, "-c", code], 60, os.environ | {"CODE": "7"}) == 7


@pytest.mark.parametrize("level, shown", [(logging.INFO, ""), (logging.DEBUG, "output")])
def test_output_of_the_command_is_only_shown_for_debugging(
    level: int, shown: str, capfd: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(run.LOGGER, "level", level)
    run.run_with_timeout([sys.executable, "-c", "print('output')"], timeout=60)
    assert capfd.readouterr().out.strip() == shown


def test_windows_stops_the_tree_of_processes(monkeypatch: pytest.MonkeyPatch) -> None:
    """Windows has a command for this, because it has no process groups that can be stopped."""
    commands: list[list[str]] = []
    process: mock.Mock = mock.Mock(pid=123)
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(subprocess, "run", lambda cmds, **kwargs: commands.append(cmds))

    run.stop_process_group(process)

    assert commands == [["taskkill", "/F", "/T", "/PID", "123"]]


@pytest.mark.parametrize("trial_runner", [run.create_mutation_run_trial])
@pytest.mark.parametrize(
    "code, status", [("import sys; sys.exit(3)", "UNKNOWN"), ("while True: pass", "TIMEOUT")]
)
def test_exit_code_3_is_not_a_timeout(
    trial_runner: Callable[..., MutantTrialResult],
    code: str,
    status: str,
    binop_file: Path,
    binop_Add_LocIdx: LocIndex,
    change_to_tmp: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """pytest exits with 3 after an internal error, which says nothing about the time it took."""
    monkeypatch.setattr(run, "MULTI_PROC_TIMEOUT_BUFFER", 0)
    trial: MutantTrialResult = trial_runner(
        genome=Genome(source_file=binop_file),
        target_idx=binop_Add_LocIdx,
        mutation_op=ast.Mult,
        test_cmds=[sys.executable, "-c", code],
        max_runtime=5 if status == "UNKNOWN" else 0.2,
    )
    assert trial.status == status


@pytest.fixture(params=["links", "copies"])
def links_or_copies(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> None:
    """Some file systems have no hard links."""

    def no_links(source: str, destination: str) -> None:
        raise OSError("not supported")

    if request.param == "copies":
        monkeypatch.setattr(os, "link", no_links)


def test_parallel_trial_starts_with_the_warm_cache(
    links_or_copies: None, change_to_tmp: None
) -> None:
    """The trial sees the cached files and the mutant, and changes nothing in the warm cache."""
    source: Path = Path("source.py").resolve()
    source.write_text("a = 1 + 2\n")
    warm_cache: Path = Path("warm").resolve()
    folder: Path = warm_cache.joinpath(*source.parent.parts[1:])
    folder.mkdir(parents=True)
    cached_source: Path = folder / f"source.{sys.implementation.cache_tag}.pyc"
    cached_source.write_bytes(b"the original")
    (folder / "other.pyc").write_bytes(b"other")
    genome: Genome = Genome(source)
    target: LocIndex
    [target] = genome.targets

    code: str = """
import os, pathlib, sys, source
[other] = pathlib.Path(os.environ["PYTHONPYCACHEPREFIX"]).rglob("other.pyc")
sys.exit(10 + source.a if other.read_bytes() == b"other" else 1)
"""
    trial: MutantTrialResult = run.create_mutation_run_trial(
        genome, target, ast.Mult, [sys.executable, "-c", code], 60, warm_cache=warm_cache
    )

    assert trial.return_code == 12
    assert cached_source.read_bytes() == b"the original"
    assert [file.name for file in run.PARALLEL_PYCACHE_DIR.iterdir()] == [".gitignore"]


def test_parallel_trials_do_not_compile_unchanged_code_again(change_to_tmp: None) -> None:
    """Each trial reports the cache files that it starts with. The mutant's own is always there."""
    Path("source.py").write_text("a = 1 + 2\n")
    Path("other.py").write_text("b = 1\n")
    Path("command.py").write_text(
        """
import os, pathlib
files = pathlib.Path(os.environ.get("PYTHONPYCACHEPREFIX", "none")).rglob("other.*.pyc")
print(len(list(files)), file=open(f"{os.getpid()}.txt", "w"))
import other, source
"""
    )
    config: Config = Config(n_locations=1, workers=None)

    summary: ResultsSummary = run.run_mutation_trials(
        Path("source.py"), [sys.executable, "command.py"], config
    )

    assert len(summary.results) == 6
    found: list[str] = sorted(file.read_text().strip() for file in Path.cwd().glob("*.txt"))
    # The first run without a mutant fills the cache.
    assert found == ["0"] + ["1"] * 6
    assert not run.PARALLEL_PYCACHE_DIR.exists()


def test_parallel_results_are_in_the_order_of_the_sample(
    change_to_tmp: None, caplog: pytest.LogCaptureFixture
) -> None:
    """The first location takes longest, so it finishes last."""
    Path("source.py").write_text("a = 1 + 1\nb = 1 + 1\nc = 1 + 1\n")
    Path("command.py").write_text("import source, time\ntime.sleep(1 if source.a != 2 else 0)\n")
    caplog.set_level("INFO", logger="mutatest2.run")
    config: Config = Config(n_locations=9, break_on_survival=True, workers=None)

    summary: ResultsSummary = run.run_mutation_trials(
        Path("source.py"), [sys.executable, "command.py"], config
    )

    assert [trial.mutant.src_idx.lineno for trial in summary.results] == [1, 2, 3]
    progress: list[str] = [message for message in caplog.messages if message.startswith("Finished")]
    assert progress == [f"Finished {i} of 3 locations." for i in [1, 2, 3]]


# Fails if another copy runs at the same time, such as a test that uses a fixed port.
NEEDS_TO_BE_ALONE: Final[str] = """
import os, sys, time
try:
    os.mkdir("lock")
except FileExistsError:
    sys.exit("the lock is taken")
time.sleep(2)
os.rmdir("lock")
"""


@pytest.mark.parametrize("locations", [1, 2])
def test_parallel_run_stops_if_the_tests_disturb_each_other(
    locations: int,
    change_to_tmp: None,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Without this, mutants would look detected. One trial at a time disturbs nothing."""
    monkeypatch.setattr(run, "available_processors", lambda: 3)
    caplog.set_level("INFO", logger="mutatest2.run")
    Path("source.py").write_text("a = 1 + 2\nb = 1 + 2\n")
    config: Config = Config(n_locations=locations, break_on_survival=True, workers=None)
    command: list[str] = [sys.executable, "-c", NEEDS_TO_BE_ALONE]

    if locations == 1:
        summary: ResultsSummary = run.run_mutation_trials(Path("source.py"), command, config)
        assert [trial.status for trial in summary.results] == ["SURVIVED"]
    else:
        with pytest.raises(BaselineTestException, match=r"not when 2 copies .* \(exit code 1\)"):
            run.run_mutation_trials(Path("source.py"), command, config)
    assert not run.PARALLEL_PYCACHE_DIR.exists()


@pytest.mark.parametrize("show_output", [False, True])
def test_output_of_the_copy_that_failed_is_shown(
    show_output: bool,
    change_to_tmp: None,
    capfd: pytest.CaptureFixture[str],
    caplog: pytest.LogCaptureFixture,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The first copy prints as usual. The output of the others is only shown if they fail."""
    # A trial of mutatest2 on itself sets this, and the test needs the usual conditions.
    monkeypatch.delenv("PYTHONPYCACHEPREFIX", raising=False)
    caplog.set_level("INFO", logger="mutatest2.run")
    code: str = """
import os, sys
prefix = os.environ.get("PYTHONPYCACHEPREFIX")
if not prefix:
    sys.exit(0)  # The run as usual, after a failure.
first = prefix.endswith("first")
print("first" if first else "second")
sys.exit(0 if first else 3)
"""
    with pytest.raises(BaselineTestException, match="2 copies"):
        run.clean_trial(Path("first"), [sys.executable, "-c", code], show_output, 2)
    assert capfd.readouterr().out.split() == ["first"] * show_output
    assert ("second" in caplog.text) == show_output


def test_interrupted_copies_are_stopped(
    change_to_tmp: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """They have process groups of their own, so Ctrl+C in a terminal doesn't reach them."""
    started: list[subprocess.Popen[bytes]] = []
    wait: Callable[..., int] = subprocess.Popen.wait

    def interrupted_wait(self: subprocess.Popen[bytes], timeout: float | None = None) -> int:
        started.append(self)
        if len(started) == 1:
            raise KeyboardInterrupt
        return wait(self, timeout)

    monkeypatch.setattr(subprocess.Popen, "wait", interrupted_wait)
    with pytest.raises(KeyboardInterrupt):
        run.run_at_the_same_time(SLEEP, [Path("a"), Path("b")], show_output=False)
    assert len(set(started)) == 2
    assert all(process.returncode for process in started)


def test_message_when_several_copies_need_the_default_cache(
    change_to_tmp: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """One copy alone fails too, so the message doesn't say that the tests disturb each other."""
    # A trial of mutatest2 on itself sets this, and the test needs the usual conditions.
    monkeypatch.delenv("PYTHONPYCACHEPREFIX", raising=False)
    code: str = "import sys; sys.exit(5 if sys.pycache_prefix else 0)"
    with pytest.raises(BaselineTestException, match=r"of a trial \(exit code 5\)"):
        run.clean_trial(Path("first"), [sys.executable, "-c", code], False, 2)


@pytest.mark.usefixtures("default_pycache")
@pytest.mark.parametrize("parallel", [False, True])
@pytest.mark.parametrize("code, loaded", [("import package.b", True), ("", False)])
def test_check_that_the_tests_load_the_mutants(
    parallel: bool, code: str, loaded: bool, change_to_tmp: None
) -> None:
    """One file that the tests import is enough. Nothing is left in the cache, or else in it."""
    package: Path = Path("package")
    package.mkdir()
    name: str
    for name in ["a", "b", "excluded"]:
        (package / f"{name}.py").write_text("x = 1 + 2\n")
    config: Config = Config(
        workers=None if parallel else 1, exclude_files=[(package / "excluded.py").resolve()]
    )
    command: list[str] = [sys.executable, "-c", code]

    if loaded:
        run.check_mutants_are_loaded(package, command, config)
    else:
        error: pytest.ExceptionInfo[BaselineTestException]
        with pytest.raises(BaselineTestException) as error:
            run.check_mutants_are_loaded(package, command, config)
        assert "-E or -I" in str(error.value)

    assert not list(Path.cwd().rglob("*.pyc"))
    assert not run.PARALLEL_PYCACHE_DIR.exists()

    # Tests that only load an excluded file can't detect a mutant.
    with pytest.raises(BaselineTestException):
        run.check_mutants_are_loaded(
            package, [sys.executable, "-c", "import package.excluded"], config
        )


@pytest.mark.usefixtures("default_pycache")
@pytest.mark.parametrize("before", [None, b"coverage"])
@pytest.mark.parametrize("command", ["remove", "write"])
def test_check_keeps_the_coverage_file(
    before: bytes | None, command: str, change_to_tmp: None
) -> None:
    """The run with broken code must not change which locations are covered."""
    Path("source.py").write_text("a = 1 + 2\n")
    coverage_file: Path = Path(".coverage")
    if before:
        coverage_file.write_bytes(before)
    action: str = "unlink(missing_ok=True)" if command == "remove" else "write_bytes(b'broken')"
    code: str = f"import pathlib; pathlib.Path('.coverage').{action}; import source"

    run.check_mutants_are_loaded(Path("source.py"), [sys.executable, "-c", code], Config())

    assert (coverage_file.read_bytes() if coverage_file.exists() else None) == before


def test_no_check_without_source_files(change_to_tmp: None) -> None:
    Path("empty").mkdir()
    run.check_mutants_are_loaded(Path("empty"), [sys.executable, "-c", ""], Config())


@pytest.mark.parametrize(
    "mode_is_full, operator, expected",
    [
        (False, ast.GtE, {ast.Gt, ast.Eq}),
        (True, ast.GtE, {ast.Gt, ast.Eq, ast.NotEq, ast.Lt, ast.LtE}),
        (False, ast.Is, {ast.IsNot}),
    ],
    ids=["two", "all", "not a comparison of order"],
)
def test_comparisons_get_two_replacements_unless_all_are_asked_for(
    mode_is_full: bool, operator: type, expected: set[type]
) -> None:
    ast_class: str = "CompareIs" if operator is ast.Is else "Compare"
    target: GenomeGroupTarget = GenomeGroupTarget(
        Path("source.py"), LocIndex(ast_class, 1, 0, operator)
    )
    ggrp: mock.MagicMock = mock.MagicMock()
    ggrp.__getitem__.return_value.ignored_mutations = {}
    trial: mock.Mock = mock.Mock(
        return_value=MutantTrialResult(MutantReport(Path("source.py"), target.loc_idx, None), 1)
    )

    run.mutation_sample_dispatch(
        ggrp_target=target,
        ggrp=ggrp,
        test_cmds=["test"],
        config=Config(all_replacements=mode_is_full),
        trial_runner=trial,
    )

    assert {call.args[2] for call in trial.call_args_list} == expected


@pytest.mark.parametrize("workers, buffer", [(1, 0), (2, run.MULTI_PROC_TIMEOUT_BUFFER)])
def test_only_trials_that_run_together_get_more_time(
    workers: int, buffer: int, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    source: Path = tmp_path / "source.py"
    source.write_text("a = 1 + 2\n")
    timeouts: list[float] = []

    def mock_run_with_timeout(
        cmds: list[str], timeout: float, env: dict[str, str], max_memory: int | None = None
    ) -> int:
        timeouts.append(timeout)
        return 0

    monkeypatch.setattr(run, "run_with_timeout", mock_run_with_timeout)
    skip_clean_trial(monkeypatch)

    config: Config = Config(n_locations=1, workers=workers, max_runtime=7)
    run.run_mutation_trials(source, ["pytest"], config)

    assert set(timeouts) == {7 + buffer}


@pytest.mark.slow
def test_tests_that_write_no_cache_files(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("PYTHONDONTWRITEBYTECODE", "1")
    source: Path = tmp_path / "source.py"
    source.write_text("a = 1 + 2\n")
    command: list[str] = [sys.executable, "-c", "import source; assert source.a == 3"]

    summary: ResultsSummary = run.run_mutation_trials(
        source, command, Config(n_locations=1, ignore_coverage=True)
    )

    assert {trial.status for trial in summary.results} == {"DETECTED"}


def test_likely_equivalent_mutants_run_by_default() -> None:
    assert not Config().skip_likely_equivalent


def test_memory_used(tmp_path: Path) -> None:
    number: int
    group: int
    pages: int
    for number, group, pages in [(1, 7, 3), (2, 7, 4), (3, 8, 100)]:
        (tmp_path / str(number)).mkdir()
        fields: list[str] = ["S", "1", str(group), *["0"] * 18, str(pages), "0"]
        (tmp_path / str(number) / "stat").write_text(f"{number} (a ) b) {' '.join(fields)}\n")
    (tmp_path / "4" / "stat").mkdir(parents=True)  # A process that can't be read.

    assert run.memory_used(7, proc=tmp_path) == 7 * os.sysconf("SC_PAGE_SIZE")


@pytest.mark.skipif(not run.PROC.is_dir(), reason="Needs /proc.")
@pytest.mark.parametrize(
    "code, timeout, expected",
    [
        ("pass", 30, 0),
        ("import time; time.sleep(30)", 0.3, None),
        # The memory is held by a process that the command started.
        (
            "import subprocess, sys; subprocess.run([sys.executable, '-c', "
            "'import time; a = b\"x\" * 300_000_000; time.sleep(30)'])",
            30,
            run.MEMORY_RETURN_CODE,
        ),
    ],
    ids=["ends", "too slow", "too much memory"],
)
def test_run_with_memory_limit(code: str, timeout: float, expected: int | None) -> None:
    command: list[str] = [sys.executable, "-c", code]

    assert run.run_with_timeout(command, timeout, max_memory=200) == expected


@pytest.mark.parametrize("return_code", [0, run.MEMORY_RETURN_CODE])
def test_check_memory_limit(
    return_code: int, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.chdir(tmp_path)
    fake: mock.Mock = mock.Mock(return_value=return_code)
    monkeypatch.setattr(run, "run_with_timeout", fake)

    run.check_memory_limit(["test"], Config())
    fake.assert_not_called()

    config: Config = Config(max_memory=5)
    if return_code:
        with pytest.raises(BaselineTestException, match="more than 5 MiB"):
            run.check_memory_limit(["test"], config)
    else:
        run.check_memory_limit(["test"], config)


def test_memory_is_a_status_of_its_own(mock_Mutant: MutantReport) -> None:
    result: MutantTrialResult = MutantTrialResult(mock_Mutant, run.MEMORY_RETURN_CODE)

    assert result.status == "MEMORY"
    assert not result.reason


@pytest.mark.parametrize("stopping", [False, True], ids=["running", "told to stop"])
def test_confirm_survivors(stopping: bool, monkeypatch: pytest.MonkeyPatch) -> None:
    """A survivor keeps its result unless the second command notices it."""
    path: Path = Path("source.py")
    location: LocIndex = LocIndex("BinOp", 1, 0, ast.Add)

    def result(mutation: type, return_code: int) -> MutantTrialResult:
        return MutantTrialResult(MutantReport(path, location, mutation), return_code)

    results: list[MutantTrialResult] = [result(ast.Sub, 0), result(ast.Mult, 0), result(ast.Div, 1)]
    tried: list[type] = []

    def runner(
        genome: object, target: LocIndex, mutation: type, cmds: list[str], limit: float
    ) -> MutantTrialResult:
        tried.append(mutation)
        return result(mutation, 1 if mutation is ast.Mult else 0)

    if stopping:
        monkeypatch.setattr(run.Stopping, "requested", True)

    confirmed: list[MutantTrialResult] = run.confirm_survivors(
        mock.MagicMock(), results, ["test"], Config(), runner, 5
    )

    if stopping:
        assert confirmed == results
        assert not tried
    else:
        assert confirmed == [results[0], result(ast.Mult, 1)._replace(by_confirm=True), results[2]]
        assert sorted(tried, key=str) == sorted([ast.Sub, ast.Mult], key=str)


def test_config_defaults() -> None:
    """Without settings, nothing extra is mutated, selected or left out."""
    config: Config = Config()
    assert not config.all_replacements
    assert not config.ignore_coverage
    assert not config.select_tests
    assert config.show_output


@pytest.mark.parametrize("used, expected", [(1024, None), (1025, run.MEMORY_RETURN_CODE)])
def test_memory_limit_is_passed_only_above_it(
    used: int, expected: int | None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The limit is in MiB, and using exactly that much is fine. The wait ends after the timeout."""
    clock: Iterator[float] = iter([100.0, 100.0, 109.0, 111.0])
    monkeypatch.setattr(run.time, "monotonic", lambda: next(clock))
    monkeypatch.setattr(run, "memory_used", lambda group: used * 1024 * 1024)
    process: mock.Mock = mock.Mock()
    process.wait.side_effect = subprocess.TimeoutExpired("test", 1)

    assert run.wait_within_memory(process, timeout=10, max_memory=1024) == expected


def test_output_for_debugging_keeps_its_streams(
    capfd: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(run.LOGGER, "level", logging.DEBUG)
    code: str = "import sys; print('out'); print('err', file=sys.stderr)"
    run.run_with_timeout([sys.executable, "-c", code], timeout=60)
    out: str
    err: str
    out, err = capfd.readouterr()
    assert (out.strip(), err.strip()) == ("out", "err")


def test_a_command_that_ended_is_not_stopped(monkeypatch: pytest.MonkeyPatch) -> None:
    """Its process group number could belong to another process by now."""
    stop: mock.Mock = mock.Mock()
    monkeypatch.setattr(run, "stop_process_group", stop)

    assert run.run_with_timeout([sys.executable, "-c", ""], timeout=60) == 0
    assert run.run_at_the_same_time([sys.executable, "-c", ""], [Path("a")], False) is None
    stop.assert_not_called()


@pytest.fixture
def _in_tmp(change_to_tmp: None) -> None:
    """Run in an empty folder."""


@pytest.mark.usefixtures("_in_tmp")
def test_windows_command_keeps_its_output_to_itself(monkeypatch: pytest.MonkeyPatch) -> None:
    fake: mock.Mock = mock.Mock()
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(subprocess, "run", fake)

    run.stop_process_group(mock.Mock(pid=123))

    assert fake.call_args.kwargs == {"capture_output": True}


def test_only_the_main_thread_puts_off_stopping(stopping: run.Stopping) -> None:
    left: list[bool] = []

    def trial() -> None:
        with stopping.after_trial():
            pass

    stopping.request(lambda: left.append(True))
    left.clear()  # Outside of a trial, the request itself leaves at once.
    thread: threading.Thread = threading.Thread(target=trial)
    thread.start()
    thread.join()
    assert not left

    # Nor does a trial in a thread make the main thread wait.
    stopping.reset()
    thread = threading.Thread(target=trial)
    thread.start()
    thread.join()
    stopping.request(lambda: left.append(True))
    assert left == [True]


def test_signal_after_a_trial_ends_at_once(stopping: run.Stopping) -> None:
    left: list[bool] = []
    with stopping.after_trial():
        pass

    stopping.request(lambda: left.append(True))

    assert left == [True]


@pytest.mark.usefixtures("_in_tmp")
def test_clean_trial_shows_output_by_default(capfd: pytest.CaptureFixture[str]) -> None:
    run.clean_trial(Path("cache"), [sys.executable, "-c", "print('shown')"])
    assert capfd.readouterr().out.strip() == "shown"


@pytest.mark.usefixtures("_in_tmp")
@pytest.mark.parametrize("copies", [1, 2])
def test_clean_trial_says_how_many_copies_run(
    copies: int, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level("INFO", logger="mutatest2.run")
    run.clean_trial(Path("cache"), [sys.executable, "-c", ""], False, copies)
    assert ("at the same time," in caplog.text) == (copies > 1)


@pytest.mark.usefixtures("_in_tmp")
def test_error_of_a_copy_that_cannot_start_is_kept(monkeypatch: pytest.MonkeyPatch) -> None:
    """The folders of the other copies were never made, so there is nothing to remove."""
    monkeypatch.setattr(subprocess, "Popen", mock.Mock(side_effect=PermissionError("no")))

    with pytest.raises(PermissionError, match="no"):
        run.clean_trial(Path("cache"), ["test"], False, 2)


@pytest.mark.skipif(sys.platform == "win32", reason="Needs signals.")
@pytest.mark.usefixtures("_in_tmp")
def test_copy_that_a_signal_ends_has_failed() -> None:
    """The return code is negative then, both for the copy and for the run as usual."""
    code: str = "import os, signal; os.kill(os.getpid(), signal.SIGKILL)"
    command: list[str] = [sys.executable, "-c", code]

    assert run.run_at_the_same_time(command, [Path("a")], False) == (-signal.SIGKILL, b"")
    with pytest.raises(BaselineTestException, match="fail without any mutation"):
        run.clean_trial(Path("b"), command, False)


@pytest.mark.parametrize("return_code", [-9, 1])
def test_check_passes_if_the_tests_end_with_a_failure(
    return_code: int, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The broken code is writable, and each check has its timeout. A crash is a failure too."""
    monkeypatch.chdir(tmp_path)
    Path("source.py").write_text("a = 1 + 2\n")
    Path("source.py").chmod(0o644)
    seen: list[tuple[float, list[int]]] = []

    def fake(
        cmds: list[str], timeout: float, env: dict[str, str] | None = None, **kwargs: object
    ) -> int:
        folder: str = (env or {}).get("PYTHONPYCACHEPREFIX", "none")
        seen.append((timeout, [f.stat().st_mode & 0o200 for f in Path(folder).rglob("*.pyc")]))
        return return_code

    monkeypatch.setattr(run, "run_with_timeout", fake)
    config: Config = Config(max_runtime=7, max_memory=5)

    run.check_mutants_are_loaded(Path("source.py"), ["test"], config)
    run.check_memory_limit(["test"], config)

    timeout: float = 7 + run.MULTI_PROC_TIMEOUT_BUFFER
    assert seen == [(timeout, [0o200]), (timeout, [])]


def test_sample_is_not_spread_by_default(
    mock_LocIdx: LocIndex, monkeypatch: pytest.MonkeyPatch
) -> None:
    spread: mock.Mock = mock.Mock()
    monkeypatch.setattr(run, "spread_sample", spread)
    target: GenomeGroupTarget = GenomeGroupTarget(Path("a.py"), mock_LocIdx)

    assert run.get_mutation_sample_locations([target], 1) == [target]
    spread.assert_not_called()


def test_sample_of_all_locations_is_drawn_too(monkeypatch: pytest.MonkeyPatch) -> None:
    """As many locations as there are make a sample, with a random order."""
    draw: mock.Mock = mock.Mock(return_value=[])
    monkeypatch.setattr(random, "sample", draw)
    space: list[GenomeGroupTarget] = [mock.Mock(), mock.Mock()]

    run.get_mutation_sample_locations(space, 2)

    draw.assert_called_once_with(space, k=2)


@pytest.mark.parametrize("codes", [[], ["bn"]])
def test_category_restriction_is_only_logged_if_there_is_one(
    codes: list[str], binop_file: Path, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level("INFO", logger="mutatest2.run")
    run.get_genome_group(binop_file, Config(filter_codes=codes))
    assert ("Category restriction" in caplog.text) == bool(codes)


@pytest.mark.parametrize("chosen", [{ast.Mult}, None])
def test_only_the_chosen_mutations_run(chosen: set[type] | None) -> None:
    target: GenomeGroupTarget = GenomeGroupTarget(
        Path("source.py"), LocIndex("BinOp", 1, 0, ast.Add)
    )
    ggrp: mock.MagicMock = mock.MagicMock()
    ggrp.__getitem__.return_value.ignored_mutations = {}
    trial: mock.Mock = mock.Mock(
        return_value=MutantTrialResult(MutantReport(Path("source.py"), target.loc_idx, None), 1)
    )
    config: Config = Config(only_mutations={target: chosen} if chosen else None)

    run.mutation_sample_dispatch(target, ggrp, ["test"], config, trial)

    assert (len(trial.call_args_list) == 1) == bool(chosen)


@pytest.mark.usefixtures("_in_tmp")
def test_empty_cache_folder_without_gitignore_is_removed() -> None:
    run.PARALLEL_PYCACHE_DIR.mkdir()
    run.remove_parallel_cache_folder()
    assert not run.PARALLEL_PYCACHE_DIR.exists()


@pytest.mark.parametrize("code", [run.TIMEOUT_RETURN_CODE, 3, 4])
def test_only_survivors_are_confirmed(code: int) -> None:
    """Other results stay, and a survivor gets any other result of the second command."""
    location: LocIndex = LocIndex("BinOp", 1, 0, ast.Add)
    mutant: MutantReport = MutantReport(Path("source.py"), location, ast.Sub)
    other: MutantTrialResult = MutantTrialResult(mutant, code)
    survivor: MutantTrialResult = MutantTrialResult(mutant, 0)
    runner: mock.Mock = mock.Mock(return_value=other)

    confirmed: list[MutantTrialResult] = run.confirm_survivors(
        mock.MagicMock(), [other, survivor], ["test"], Config(), runner, 5
    )

    assert confirmed == [other, other._replace(by_confirm=True)]
    runner.assert_called_once()


@pytest.fixture
def trial_timeouts(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> list[float]:
    """The timeouts of the trials of a file with one location, where nothing detects a mutant."""
    monkeypatch.chdir(tmp_path)
    Path("source.py").write_text("a = 1 + 2\n")
    timeouts: list[float] = []

    def fake(cmds: list[str], timeout: float, **kwargs: object) -> int:
        timeouts.append(timeout)
        return 0

    monkeypatch.setattr(run, "run_with_timeout", fake)
    skip_clean_trial(monkeypatch)
    return timeouts


def test_plain_trials_select_and_reuse_nothing(
    trial_timeouts: list[float], monkeypatch: pytest.MonkeyPatch
) -> None:
    find: mock.Mock = mock.Mock()
    monkeypatch.setattr(run.selection, "find_tests", find)

    run.run_mutation_trials(Path("source.py"), ["test"], Config(n_locations=1))

    find.assert_not_called()


def test_saved_trials_are_reused(trial_timeouts: list[float]) -> None:
    mutant: MutantReport = MutantReport(Path("source.py"), LocIndex("BinOp", 1, 4, ast.Add), None)
    saved: mock.Mock = mock.Mock(return_value=MutantTrialResult(mutant, 1))
    config: Config = Config(n_locations=1, reuse_trials=lambda runner: saved)

    summary: ResultsSummary = run.run_mutation_trials(Path("source.py"), ["test"], config)

    assert {trial.status for trial in summary.results} == {"DETECTED"}
    assert not trial_timeouts
    assert summary.n_locs_total == 1


def test_chosen_mutants_run_and_have_no_total(trial_timeouts: list[float]) -> None:
    def choose(genomes: GenomeGroup) -> dict[GenomeGroupTarget, set[Any]]:
        target: GenomeGroupTarget
        [target] = genomes.targets
        return {target: {ast.Mult}}

    config: Config = Config(select_mutants=choose)

    summary: ResultsSummary = run.run_mutation_trials(Path("source.py"), ["test"], config)

    assert [trial.mutant.mutation for trial in summary.results] == [ast.Mult]
    assert summary.n_locs_total is None


@pytest.mark.parametrize("workers", [1, 2])
def test_survivors_are_confirmed_after_the_trials(
    workers: int, trial_timeouts: list[float], monkeypatch: pytest.MonkeyPatch
) -> None:
    """The second command gets more time only if its trials run together."""

    def prepare(src_loc: Path, cmds: list[str], cache_folder: Path, *args: object) -> float:
        cache_folder.mkdir(parents=True)
        return 2.0

    monkeypatch.setattr(run, "prepare_confirmation", prepare)
    config: Config = Config(
        n_locations=1,
        workers=workers,
        max_runtime=7,
        break_on_survival=True,
        confirm_cmds=["confirm"],
        confirm_timeout_factor=3,
    )

    run.run_mutation_trials(Path("source.py"), ["test"], config)

    buffer: float = run.MULTI_PROC_TIMEOUT_BUFFER if workers > 1 else 0
    assert trial_timeouts == [7 + buffer, 6 + buffer]


def test_chosen_mutants_are_not_limited_to_two_comparisons(trial_timeouts: list[float]) -> None:
    Path("source.py").write_text("a = 1 >= 2\n")

    def choose(genomes: GenomeGroup) -> dict[GenomeGroupTarget, set[Any]]:
        target: GenomeGroupTarget
        [target] = genomes.targets
        return {target: {ast.Gt, ast.Eq, ast.NotEq, ast.Lt, ast.LtE}}

    config: Config = Config(select_mutants=choose)
    summary: ResultsSummary = run.run_mutation_trials(Path("source.py"), ["test"], config)

    assert len(summary.results) == 5


def test_tests_are_looked_for_if_asked(
    trial_timeouts: list[float], monkeypatch: pytest.MonkeyPatch
) -> None:
    find: mock.Mock = mock.Mock(return_value={})
    monkeypatch.setattr(run.selection, "find_tests", find)

    config: Config = Config(n_locations=1, select_tests=True)
    run.run_mutation_trials(Path("source.py"), ["test"], config)

    find.assert_called_once()


@pytest.mark.parametrize("no_bytecode", [False, True], ids=["usual", "no bytecode"])
@pytest.mark.parametrize("options", [["-p", "plug"], []], ids=["plugin", "test file name"])
def test_mutants_of_modules_that_pytest_rewrites_run(
    options: list[str], no_bytecode: bool, change_to_tmp: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """pytest compiles these from their source, into cache files of its own."""
    monkeypatch.delenv("PYTEST_ADDOPTS", raising=False)
    # The name matches the pattern of test files in the second case, which pytest rewrites too.
    name: str = "plug" if options else "plug_test"
    Path(f"{name}.py").write_text("def add(a):\n    return a + 2\n")
    Path("pytest.ini").write_text("[pytest]\npython_files = test_*.py *_test.py\n")
    Path("test_add.py").write_text(
        f"from {name} import add\n\n\ndef test_add():\n    assert add(1) == 3\n"
    )
    monkeypatch.setenv("PYTHONPATH", str(Path.cwd()))
    monkeypatch.delenv("PYTHONDONTWRITEBYTECODE", raising=False)
    if no_bytecode:
        monkeypatch.setenv("PYTHONDONTWRITEBYTECODE", "1")
    command: list[str] = [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", *options]
    warm_cache: Path = Path("warm").resolve()
    config: Config = Config(n_locations=1, ignore_coverage=True, warm_cache=warm_cache)
    run.clean_trial(warm_cache, command, show_output=False)

    assert list(warm_cache.rglob(f"{name}.*-pytest-*.pyc"))

    run.check_mutants_are_loaded(Path(f"{name}.py"), command, config)
    summary: ResultsSummary = run.run_mutation_trials(Path(f"{name}.py"), command, config)

    assert {trial.status for trial in summary.results} == {"DETECTED"}
