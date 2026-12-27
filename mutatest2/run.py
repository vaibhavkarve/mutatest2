"""Functions that run mutation trials from the CLI.

These can be used directly
for other customized running requirements. The ``Config`` data-class defines the running
parameters for the full trial suite. Sampling functions are defined here as well.
"""

import contextlib
import dataclasses
import functools
import itertools
import logging
import math
import multiprocessing
import os
import random
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from collections.abc import Callable, Collection, Generator, Mapping
from contextvars import ContextVar
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from multiprocessing.pool import IMapIterator, ThreadPool
from operator import attrgetter
from pathlib import Path
from types import CodeType, FrameType
from typing import IO, Any, Final, NamedTuple, TypeAlias

from mutatest2 import cache, selection
from mutatest2.api import Genome, GenomeGroup, GenomeGroupTarget, Mutant
from mutatest2.progress import ProgressBar, progress_bar
from mutatest2.transformers import FEWER_COMPARISONS, LocIndex, get_mutations_for_target

LOGGER: logging.Logger = logging.getLogger(__name__)

# Whether colors are allowed at all. The command line turns them off with --no-color.
COLOR: ContextVar[bool] = ContextVar("COLOR", default=True)

# Where Linux keeps the processor time that a container gets.
CPU_MAX_FILE: Final[Path] = Path("/sys/fs/cgroup/cpu.max")

# Additional seconds to add to max_timeout in the multi-processing subprocess
MULTI_PROC_TIMEOUT_BUFFER: Final[int] = 10  # seconds

# Return code of a trial that ran out of time. No command can exit with this number: exit codes are
# not negative, and a command stopped by a signal gives minus the number of the signal.
TIMEOUT_RETURN_CODE: Final[int] = -1000
# Return code of a trial that was stopped because it used too much memory. Likewise not a real one.
MEMORY_RETURN_CODE: Final[int] = -1001

# Where Linux lists the processes, and how often the memory of a trial is added up.
PROC: Final[Path] = Path("/proc")
MEMORY_CHECK_SECONDS: Final[float] = 0.05

# location of the cache folders of the trials
PARALLEL_PYCACHE_DIR: Final[Path] = Path(".mutatest2_cache")


@dataclass
class Config:
    """Run configuration used for mutation trials."""

    n_locations: int = 0
    # Whether to take the sample from every file in turn.
    spread: bool = False
    # Finds the mutations to try, by location. Without it, a random sample is taken.
    select_mutants: Callable[[GenomeGroup], Mapping[GenomeGroupTarget, Collection[Any]]] | None = (
        None
    )
    # The mutations to try at each location. run_mutation_trials sets this from select_mutants.
    only_mutations: Mapping[GenomeGroupTarget, Collection[Any]] | None = None
    # Whether a comparison gets all of its replacements, and not only two.
    all_replacements: bool = False
    # Whether to leave out mutations that tests can rarely detect.
    skip_likely_equivalent: bool = False
    # The percentage of all locations to mutate, which replaces n_locations.
    percentage: float | None = None
    exclude_files: list[Path] = field(default_factory=list)
    filter_codes: list[str] = field(default_factory=list)
    random_seed: int | None = None
    break_on_survival: bool = False
    break_on_detected: bool = False
    break_on_error: bool = False
    break_on_unknown: bool = False
    break_on_timeout: bool = False
    ignore_coverage: bool = False
    max_runtime: float = 10
    # Stop a trial whose processes use more memory than this, in MiB. Only on Linux.
    max_memory: int | None = None
    # A second test command, which each survivor of the first has to pass too.
    confirm_cmds: list[str] | None = None
    # The timeout of confirm_cmds is this many times what the unchanged code takes with them.
    confirm_timeout_factor: float = 5
    # The cache that every trial starts with. If None, run the unchanged tests to fill one.
    warm_cache: Path | None = None
    # How many trials run at the same time. If None, one for each available processor.
    workers: int | None = 1
    show_progress: bool = False
    select_tests: bool = False
    # Whether to run the failed test of a detected mutant again without the mutant.
    recheck: bool = False
    # Wraps the trial runner, to save the results and take saved ones.
    reuse_trials: Callable[[Callable[..., Any]], Callable[..., Any]] | None = None
    # Seconds that all tests took, and each of them by its name. They shorten the timeout of trials
    # with selected tests.
    clean_runtime: float = 0
    test_times: Mapping[str, float] = field(default_factory=dict)
    show_output: bool = True


class MutantReport(NamedTuple):
    """Pickleable reporting mutant object for multiprocessing collection."""

    src_file: Path
    src_idx: LocIndex
    mutation: Any


class StatusStyle(NamedTuple):
    """How to treat the trials with one status."""

    color: str
    break_setting: str = ""  # the setting of Config that leaves a location after this status


# Every status that a trial can have, in the order of the report.
STATUSES: Final[dict[str, StatusStyle]] = {
    "SURVIVED": StatusStyle("red", "break_on_survival"),
    "TIMEOUT": StatusStyle("yellow", "break_on_timeout"),
    "MEMORY": StatusStyle("yellow", "break_on_timeout"),
    "DETECTED": StatusStyle("green", "break_on_detected"),
    "FLAKY": StatusStyle("yellow"),
    "ERROR": StatusStyle("yellow", "break_on_error"),
    "UNKNOWN": StatusStyle("yellow", "break_on_unknown"),
}


class MutantTrialResult(NamedTuple):
    """Mutant trial result to encode return_code status with mutation information."""

    mutant: MutantReport
    return_code: int
    failed_tests: tuple[str, ...] = ()  # In the order in which they failed, if they are known.
    ran_tests: tuple[str, ...] = ()
    flaky: bool = False  # The tests that failed also fail without the mutant.
    by_confirm: bool = False  # Only the second test command noticed the mutant.

    @property
    def status(self) -> str:
        """The status that the return code stands for, based on pytest return codes."""
        if self.flaky:
            return "FLAKY"
        if self.reason:
            return "DETECTED"
        trial_status: dict[int, str] = {
            0: "SURVIVED",
            1: "DETECTED",
            4: "ERROR",
            5: "ERROR",
            TIMEOUT_RETURN_CODE: "TIMEOUT",
            MEMORY_RETURN_CODE: "MEMORY",
        }
        return trial_status.get(self.return_code, "UNKNOWN")

    @property
    def reason(self) -> str:
        """How the tests detected the mutant if no test failed, or else an empty string."""
        if self.return_code == 2:
            return "broken import"
        # A signal that ends a process gives a negative number, and on Windows a large one.
        if TIMEOUT_RETURN_CODE < self.return_code < 0 or self.return_code >= 0xC0000000:
            return "crash"
        return ""


class ResultsSummary(NamedTuple):
    """Results summary container."""

    results: list[MutantTrialResult]
    n_locs_mutated: int
    n_locs_identified: int
    total_runtime: timedelta
    n_locs_marked: int = 0  # Locations that are skipped because of a comment.


class BaselineTestException(Exception):
    """Used as an exception for the clean trial runs."""


# Used to define signature of trial runners for dispatcher
TRIAL_RUNNER_TYPE: TypeAlias = Callable[
    [Genome, LocIndex, Any, list[str], int | float], MutantTrialResult
]

####################################################################################################
# UTILITY FUNCTIONS
####################################################################################################


def colorize_output(output: str, color: str) -> str:
    """Color output for the terminal display as either red or green.

    There are no color codes if stdout is not a terminal, if the environment variable ``NO_COLOR``
    is set, or after ``--no-color``. Codes make a log in a file hard to read and to search.

    Args:
        output: string to colorize
        color: choice of terminal color, "red" vs. "green"

    Returns:
        colorized string, or original string for bad color choice.
    """
    colors: dict[str, str] = {
        "red": f"\033[91m{output}\033[0m",  # Red text
        "green": f"\033[92m{output}\033[0m",  # Green text
        "yellow": f"\033[93m{output}\033[0m",  # Yellow text
        "blue": f"\033[94m{output}\033[0m",  # Blue text
    }

    wanted: bool = bool(COLOR.get() and not os.environ.get("NO_COLOR") and sys.stdout.isatty())
    return colors.get(color, output) if wanted else output


def capture_output(log_level: int) -> bool:
    """Utility function used in subprocess for captured output.

    Available log levels are: https://docs.python.org/3/library/logging.html#levels
    10 is the value for Debug, so if it's not "DEBUG", return true and capture output.

    Args:
        log_level: the logging level

    Returns:
        Bool indicator on capturing output
    """
    return log_level != 10


####################################################################################################
# CLEAN TRIAL RUNNING FUNCTIONS
####################################################################################################


def memory_used(group: int, proc: Path = PROC) -> int:
    """Add up the memory that the processes of a process group hold.

    Args:
        group: the number of the process group
        proc: the folder where Linux lists the processes

    Returns:
        The bytes that are in memory. Memory that processes share counts for each of them.
    """
    pages: int = 0
    stat: Path
    for stat in proc.glob("[0-9]*/stat"):
        # A process can end at any time.
        with contextlib.suppress(OSError):
            # The fields after the name, which is in brackets and may hold spaces.
            fields: list[bytes] = stat.read_bytes().rpartition(b")")[2].split()
            if int(fields[2]) == group:
                pages += int(fields[21])
    return pages * os.sysconf("SC_PAGE_SIZE")


def wait_within_memory(
    process: subprocess.Popen[bytes], timeout: float, max_memory: int
) -> int | None:
    """Wait for a command, as long as its processes don't use too much memory.

    Args:
        process: the command, which leads a process group of its own
        timeout: seconds to wait
        max_memory: the limit for all processes of the group together, in MiB

    Returns:
        The return code, None if the command took too long, or ``MEMORY_RETURN_CODE``. The command
        still runs in the last two cases.
    """
    end: float = time.monotonic() + timeout
    while time.monotonic() < end:
        with contextlib.suppress(subprocess.TimeoutExpired):
            return process.wait(MEMORY_CHECK_SECONDS)
        if memory_used(process.pid) > max_memory * 1024 * 1024:
            return MEMORY_RETURN_CODE
    return None


def run_with_timeout(
    cmds: list[str],
    timeout: float,
    env: Mapping[str, str] | None = None,
    max_memory: int | None = None,
) -> int | None:
    """Run a command, and if it takes too long stop it and everything that it started.

    The command gets a process group of its own, to tell its processes from ours. That is also why
    Ctrl+C in the terminal doesn't reach it, so the group is stopped here for that as well.

    Args:
        cmds: the command
        timeout: seconds to wait for the command
        env: environment variables for the command, or None for those of this process
        max_memory: stop the command if it and what it started use more MiB than this

    Returns:
        The return code, None if the command took too long, or ``MEMORY_RETURN_CODE``.
    """
    output: int | None = subprocess.DEVNULL if capture_output(LOGGER.getEffectiveLevel()) else None
    process: subprocess.Popen[bytes] = subprocess.Popen(
        cmds, env=env, stdout=output, stderr=output, start_new_session=True
    )
    try:
        STOPPING.add_command(process)
        if max_memory is None:
            return process.wait(timeout)
        return wait_within_memory(process, timeout, max_memory)
    except subprocess.TimeoutExpired:
        return None
    finally:
        if process.returncode is None:
            stop_process_group(process)
            process.wait()
        STOPPING.remove_command(process)


def stop_process_group(process: subprocess.Popen[bytes]) -> None:
    """Stop a process that leads a process group, and everything that it started.

    Args:
        process: the process, started with ``start_new_session=True``

    Returns:
        None, without waiting for the process to end.
    """
    if sys.platform == "win32":
        # Windows has no process groups in this sense. This command finds the child processes.
        subprocess.run(["taskkill", "/F", "/T", "/PID", str(process.pid)], capture_output=True)
    else:
        # The group may end by itself just before this. macOS then gives a permission error.
        with contextlib.suppress(ProcessLookupError, PermissionError):
            os.killpg(process.pid, signal.SIGKILL)


class Stopping:
    """Decides what happens when this process is told to stop, so that no mutant is left behind.

    An exception at an arbitrary moment could interrupt the cleaning up itself. So a request to stop
    ends the test commands that are running, and their trials then end as usual, with their cleaning
    up. If the main thread is running a trial itself, it only stops after that.
    """

    def __init__(self) -> None:
        """Start without a request and without trials."""
        # A signal handler can interrupt the thread that holds the lock, so it must be reentrant.
        self._lock: contextlib.AbstractContextManager[bool] = threading.RLock()
        self._commands: set[subprocess.Popen[bytes]] = set()
        self._main_in_trial: bool = False
        self._leave: Callable[[], None] | None = None

    @property
    def requested(self) -> bool:
        """Whether this process has been told to stop, so that no more trials should start."""
        return self._leave is not None

    def reset(self) -> None:
        """Forget an earlier request, before new trials.

        Returns:
            None
        """
        self._leave = None

    @contextlib.contextmanager
    def after_trial(self) -> Generator[None, None, None]:
        """Put off stopping until the end of this block, which holds one trial or prints something.

        Signals only interrupt the main thread. In other threads this does nothing.

        Yields:
            None
        """
        in_main_thread: bool = threading.current_thread() is threading.main_thread()
        if in_main_thread:
            self._main_in_trial = True
        try:
            yield
        finally:
            if in_main_thread:
                self._main_in_trial = False
                if self._leave:
                    self._leave()

    def add_command(self, command: subprocess.Popen[bytes]) -> None:
        """Add a test command that is running. Stop it if the request came while it was starting.

        Args:
            command: the test command

        Returns:
            None
        """
        with self._lock:
            self._commands.add(command)
            if self._leave:
                stop_process_group(command)

    def remove_command(self, command: subprocess.Popen[bytes]) -> None:
        """Remove a test command that has ended.

        Args:
            command: the test command

        Returns:
            None
        """
        with self._lock:
            self._commands.discard(command)

    def request(self, leave: Callable[[], None]) -> None:
        """Stop all test commands, and end this process when it is safe. Only the first call counts.

        Args:
            leave: called in the main thread to end this process, now or at the end of its trial

        Returns:
            None
        """
        with self._lock:
            if self._leave:
                return
            self._leave = leave
            command: subprocess.Popen[bytes]
            for command in self._commands:
                stop_process_group(command)

        if not self._main_in_trial:
            leave()


# There is one for the whole process, because signals are for a process as a whole.
STOPPING: Stopping = Stopping()


def set_signal_handlers(handler: Callable[[int, FrameType | None], None]) -> dict[int, Any]:
    """Call a function when this process gets a signal to stop.

    Args:
        handler: the function to call, with the number of the signal and the current frame

    Returns:
        The handlers that were there before, by the number of the signal
    """
    # Windows has no SIGHUP, which is sent when a terminal is closed.
    names: list[str] = [name for name in ["SIGINT", "SIGTERM", "SIGHUP"] if hasattr(signal, name)]
    numbers: list[int] = [getattr(signal, name) for name in names]
    return {number: signal.signal(number, handler) for number in numbers}


def exit_on_signals() -> dict[int, Any]:
    """Exit in an orderly way when the command line tool is told to stop.

    Returns:
        The handlers that were there before, by the number of the signal
    """

    def stop(signal_number: int, _: FrameType | None) -> None:
        # 128 plus the number of the signal is what a shell reports for a stopped command.
        STOPPING.request(lambda: sys.exit(128 + signal_number))

    return set_signal_handlers(stop)


def available_processors(cpu_max: Path = CPU_MAX_FILE) -> int:
    """Count the processors that this process may use.

    A container can have fewer than the machine: some of them, or a part of the time of all.

    Args:
        cpu_max: the file with the time that a container gets, on Linux with cgroups version 2

    Returns:
        The number of processors, at least 1
    """
    processors: int = os.cpu_count() or 1
    if hasattr(os, "sched_getaffinity"):  # Not on macOS and Windows.
        processors = min(processors, len(os.sched_getaffinity(0)))
    # The file holds two numbers, such as "150000 100000" for one and a half processors. The first
    # one is "max" if there is no limit.
    with contextlib.suppress(OSError, ValueError):
        quota: str
        period: str
        quota, period = cpu_max.read_text().split()
        processors = min(processors, math.ceil(int(quota) / int(period)))
    return max(1, processors)


def copies_at_the_same_time(n_locations: int, workers: int | None = None) -> int:
    """Count the trials that run at the same time.

    Args:
        n_locations: the number of locations to mutate
        workers: the number that the user chose, or None for one for each available processor

    Returns:
        The number of workers, or of locations if there are fewer.
    """
    return max(1, min(workers or available_processors(), n_locations))


def first_test_run(
    src_loc: Path,
    test_cmds: list[str],
    show_output: bool,
    n_locations: int,
    warm_cache: Path,
    workers: int | None = 1,
) -> timedelta:
    """Run the unchanged tests once, under the conditions of the trials.

    Args:
        src_loc: the source location, whose old cache files are removed
        test_cmds: the test command
        show_output: whether to show what the tests print
        n_locations: the number of locations that will be mutated at most
        warm_cache: the folder to fill with the cache files that every trial starts with
        workers: how many trials run at the same time, or None for one for each available processor

    Returns:
        The time that the tests took

    Raises:
        BaselineTestException: if the tests don't pass.
    """
    # A mutant may be left from a run of an older version that was killed.
    cache.remove_existing_cache_files(src_loc)
    create_parallel_cache_folder()
    return clean_trial(
        warm_cache, test_cmds, show_output, copies_at_the_same_time(n_locations, workers)
    )


def clean_trial(
    cache_folder: Path, test_cmds: list[str], show_output: bool = True, copies: int = 1
) -> timedelta:
    """Run the test suite without a mutant, but under the conditions of the trials.

    Some tests depend on where the cache is. Others share something, such as a port or a file, and
    disturb each other when they run at the same time. They fail in trials, and then mutants look
    detected. If the tests fail, they run once more as usual, to tell whether that is the reason.

    Args:
        cache_folder: the folder to use for the cache, which is created if needed. Afterward it
            holds the cache files of all code that the tests import.
        test_cmds: test running commands for subprocess.run()
        show_output: whether to show what the tests print
        copies: how many times to run the test suite at the same time. The others use cache folders
            next to ``cache_folder``, which are removed.

    Returns:
        The time until all copies ended

    Raises:
        BaselineTestException: if the tests do not pass.
    """
    together: str = f" and {copies} at the same time" if copies > 1 else ""
    LOGGER.info(
        "Running clean trial with the cache in another folder%s, as in the trials", together
    )

    folders: list[Path] = [cache_folder.resolve()] + [
        cache_folder.resolve().with_name(uuid.uuid4().hex) for _ in range(copies - 1)
    ]
    start: datetime = datetime.now(tz=UTC)
    try:
        failed: tuple[int, bytes] | None = run_at_the_same_time(test_cmds, folders, show_output)
        if failed is None:
            return datetime.now(tz=UTC) - start

        # One copy alone shows whether the tests fail because of the others.
        disturbed: bool = (
            copies > 1 and run_at_the_same_time(test_cmds, folders[:1], show_output=False) is None
        )
    finally:
        folder: Path
        for folder in folders[1:]:
            shutil.rmtree(folder, ignore_errors=True)

    return_code: int
    output: bytes
    return_code, output = failed
    if show_output:
        LOGGER.info("Output of the tests that failed:\n%s", output.decode(errors="replace"))

    # If the tests fail in any case, say that instead of blaming the trials.
    usual: subprocess.CompletedProcess[bytes] = subprocess.run(
        test_cmds, capture_output=not show_output, check=False
    )
    if usual.returncode != 0:
        details: str = (
            f"The command was: {shlex.join(test_cmds)}"
            if show_output
            else "Run again without --quiet to see the command and its output."
        )
        raise BaselineTestException(
            f"The tests fail without any mutation (exit code {usual.returncode}), so trials "
            f"with mutants would be meaningless.\n{details}"
        )

    if disturbed:
        raise BaselineTestException(
            f"The tests pass alone, but not when {copies} copies of them run at the same time "
            f"(exit code {return_code}), so mutants would look detected.\n"
            f"Tests may share something, such as a port, a file or a database, or one of them may "
            f"be flaky. Fix or leave out these tests, or run with --jobs 1."
        )
    raise BaselineTestException(
        f"The tests pass, but not under the conditions of a trial (exit code {return_code}), so "
        f"every mutant would look detected.\n"
        f"Trials set PYTHONPYCACHEPREFIX to keep their cache files apart. Fix the tests that "
        f"depend on where the cache is, or leave them out."
    )


def run_at_the_same_time(
    test_cmds: list[str], cache_folders: list[Path], show_output: bool
) -> tuple[int, bytes] | None:
    """Run the test suite once for each cache folder, all at the same time.

    If the tests measure coverage, only the first copy writes to the usual coverage file.

    Args:
        test_cmds: the test command
        cache_folders: the cache folder of each copy
        show_output: whether to show what the first copy prints

    Returns:
        None if all copies pass, or else the exit code and the output of the first that failed. The
        output is empty if it was already shown.
    """
    processes: list[subprocess.Popen[bytes]] = []
    stack: contextlib.ExitStack[bool | None]
    with contextlib.ExitStack() as stack:
        # Files, because a pipe that nobody reads can fill up and block the tests.
        outputs: list[IO[bytes]] = [
            stack.enter_context(tempfile.TemporaryFile()) for _ in cache_folders
        ]
        try:
            folder: Path
            output: IO[bytes]
            for folder, output in zip(cache_folders, outputs, strict=True):
                target: IO[bytes] | None = None if show_output and not processes else output
                env: dict[str, str] = os.environ | {"PYTHONPYCACHEPREFIX": str(folder)}
                # Trials copy the first folder, also if the tests write no cache files.
                folder.mkdir(parents=True, exist_ok=True)
                if processes:
                    env["COVERAGE_FILE"] = str(folder / ".coverage")
                processes.append(
                    subprocess.Popen(
                        test_cmds,
                        env=env,
                        stdout=target,
                        stderr=target,
                        start_new_session=True,
                    )
                )
            return_codes: list[int] = [process.wait() for process in processes]
        finally:
            process: subprocess.Popen[bytes]
            for process in processes:
                if process.returncode is None:
                    stop_process_group(process)
                    process.wait()

        return_code: int
        for return_code, output in zip(return_codes, outputs, strict=True):
            if return_code != 0:
                output.seek(0)
                return return_code, output.read()
    return None


@contextlib.contextmanager
def keep_coverage_file() -> Generator[None, None, None]:
    """Put the ``.coverage`` file back as it was, or remove it if there was none.

    If the tests measure coverage, a run with a mutant or with broken code deletes the file or
    spoils its content. The trials and later runs need the coverage of the unchanged code.

    Yields:
        None
    """
    coverage_file: Path = Path(".coverage")
    content: bytes | None = coverage_file.read_bytes() if coverage_file.is_file() else None
    try:
        yield
    finally:
        if content is None:
            coverage_file.unlink(missing_ok=True)
        else:
            coverage_file.write_bytes(content)


def check_mutants_are_loaded(src_loc: Path, test_cmds: list[str], config: Config) -> None:
    """Check that the tests run the code in the cache, where the mutants go.

    If they don't, no test can detect a mutant, and all of them would survive. This puts code that
    only raises an error in the cache of every source file. The tests must then fail.

    Args:
        src_loc: the source location path for mutation
        test_cmds: the test commands to execute
        config: the running config object

    Returns:
        None

    Raises:
        BaselineTestException: if the tests pass.
    """
    LOGGER.info("Checking that the tests load the mutants")

    ggrp: GenomeGroup = GenomeGroup()
    if src_loc.is_file():
        ggrp.add_file(src_loc)
    else:
        ggrp.add_folder(src_loc, exclude_files=config.exclude_files)
    if not ggrp:
        return

    code: CodeType = compile(
        "raise RuntimeError('mutatest2 checks that the tests load the mutants')",
        "mutatest2",
        "exec",
    )
    parallel_cache: Path = Path.cwd() / PARALLEL_PYCACHE_DIR / uuid.uuid4().hex
    env: dict[str, str] = os.environ | {"PYTHONPYCACHEPREFIX": str(parallel_cache)}
    create_parallel_cache_folder()

    with STOPPING.after_trial(), keep_coverage_file():
        try:
            source: Path
            for source in ggrp:
                name: str = cache.get_cache_file_loc(source.resolve()).name
                cache_file: Path = parallel_cache.joinpath(*source.resolve().parent.parts[1:], name)
                stats: os.stat_result = source.stat()
                cache.create_cache_dirs(cache_file)
                cache.write_cache_file(
                    cache_file, code, stats.st_mtime, stats.st_size, stats.st_mode | 0o200
                )
            return_code: int | None = run_with_timeout(
                test_cmds, config.max_runtime + MULTI_PROC_TIMEOUT_BUFFER, env
            )
        finally:
            shutil.rmtree(parallel_cache, ignore_errors=True)
            remove_parallel_cache_folder()

    if return_code == 0:
        raise BaselineTestException(
            f"The tests still pass when all code in {src_loc} is broken on purpose, so they can't "
            "detect any mutant.\nCheck that the tests import the code from there, and not an "
            "installed copy. Python must also read its usual cache files, so don't run the tests "
            "with options such as -O, -E or -I."
        )


def check_memory_limit(test_cmds: list[str], config: Config) -> None:
    """Check that the unchanged tests stay within the memory limit of the trials.

    Args:
        test_cmds: the test commands to execute
        config: the running config object

    Returns:
        None

    Raises:
        BaselineTestException: if they use more, which would make every mutant look the same.
    """
    if config.max_memory is None:
        return
    with STOPPING.after_trial(), keep_coverage_file():
        return_code: int | None = run_with_timeout(
            test_cmds,
            config.max_runtime + MULTI_PROC_TIMEOUT_BUFFER,
            max_memory=config.max_memory,
        )
    if return_code == MEMORY_RETURN_CODE:
        raise BaselineTestException(
            f"The unchanged tests use more than {config.max_memory} MiB of memory, so every trial "
            "would go over the limit. Raise --max-memory."
        )


####################################################################################################
# MUTATION SAMPLE GENERATION
####################################################################################################


def get_sample(ggrp: GenomeGroup, ignore_coverage: bool) -> list[GenomeGroupTarget]:
    """Get the sample space for the mutation trials.

    This will attempt to use covered-targets as the default unless ``ignore_coverage`` is set
    to True. If the set .coverage file is not found then the total targets are returned instead.

    Args:
        ggrp: the Genome Group to generate the sample space of targets
        ignore_coverage: flag to ignore coverage if present

    Returns:
        Sorted list of Path-LocIndex pairs as complete sample space from the ``GenomeGroup``.
    """
    if ignore_coverage:
        LOGGER.info("Ignoring coverage file for sample space creation.")

    try:
        sample: set[GenomeGroupTarget] = ggrp.targets if ignore_coverage else ggrp.covered_targets

    except FileNotFoundError:
        LOGGER.info("Coverage file does not exist, proceeding to sample from all targets.")
        sample = ggrp.targets

    # sorted list used for repeat trials using random seed instead of set
    sort_by_keys: attrgetter[Any] = attrgetter(
        "source_path",
        "loc_idx.lineno",
        "loc_idx.col_offset",
        "loc_idx.end_lineno",
        "loc_idx.end_col_offset",
    )
    return sorted(sample, key=sort_by_keys)


def locations_to_draw(available: int, config: Config) -> int:
    """Get the number of locations to mutate.

    Args:
        available: the number of locations in the sample space
        config: the running config object

    Returns:
        The number of locations from the config. A percentage is rounded up, and at least 1.
    """
    if config.percentage is None:
        return config.n_locations
    # Without the inner rounding, 7 percent of 100 would be a little more than 7.
    return max(1, math.ceil(round(available * config.percentage / 100, 6)))


def spread_sample(
    sample_space: list[GenomeGroupTarget], n_locations: int
) -> list[GenomeGroupTarget]:
    """Draw a random sample that takes one location from each file in turn.

    A small file then gets as many locations as a large one, until it has none left.

    Args:
        sample_space: the locations to choose from
        n_locations: how many to choose

    Returns:
        The locations
    """
    by_file: dict[Path, list[GenomeGroupTarget]] = {}
    target: GenomeGroupTarget
    for target in sample_space:
        by_file.setdefault(target.source_path, []).append(target)

    queues: list[list[GenomeGroupTarget]] = [
        random.sample(targets, k=len(targets)) for targets in by_file.values()
    ]
    random.shuffle(queues)  # Otherwise the first files would always get the rest.
    turns: list[GenomeGroupTarget] = [
        found for turn in itertools.zip_longest(*queues) for found in turn if found is not None
    ]
    return turns[:n_locations]


def get_mutation_sample_locations(
    sample_space: list[GenomeGroupTarget], n_locations: int, spread: bool = False
) -> list[GenomeGroupTarget]:
    """Create the mutation sample space and set n_locations to a correct value for reporting.

    ``n_locations`` will change if it is larger than the total sample_space.

    Args:
        sample_space: sample space to draw random locations from
        n_locations: number of locations to draw
        spread: whether to take the locations from every file in turn, see ``spread_sample``

    Returns:
        mutation sample
    """
    # set the mutation sample to the full sample space
    # then if max_trials is set and less than the size of the sample space
    # take a random sample without replacement
    mutation_sample: list[GenomeGroupTarget] = sample_space

    # natural Falsey evaluation of n_locations=0 requires exact None check
    if n_locations <= 0:
        raise ValueError("n_locations must be greater or equal to zero.")

    if n_locations <= len(sample_space):
        LOGGER.info(
            "%s",
            colorize_output(
                f"Selecting {n_locations} locations from {len(sample_space)} potentials.", "green"
            ),
        )
        mutation_sample = (
            spread_sample(sample_space, n_locations)
            if spread
            else random.sample(sample_space, k=n_locations)
        )

    else:
        # set here for final reporting, though not used in rest of trial controls
        LOGGER.info(
            "%s",
            colorize_output(
                f"{n_locations} exceeds sample space, using full sample: {len(sample_space)}.",
                "yellow",
            ),
        )

    return mutation_sample


def get_genome_group(src_loc: Path, config: Config) -> GenomeGroup:
    """Get the ``GenomeGroup`` based on ``src_loc`` and ``config``.

    ``Config`` is used to set global filter codes and exclude files on group creation.

    Args:
        src_loc: Path, can be directory or file
        config: the running config object

    Returns:
        ``GenomeGroup`` based on ``src_loc`` and config.
    """
    ggrp: GenomeGroup = GenomeGroup()

    # check if src_loc is a single file, otherwise assume it's a directory
    if src_loc.is_file():
        ggrp.add_file(source_file=src_loc)

    else:
        ggrp.add_folder(
            source_folder=src_loc, exclude_files=config.exclude_files, ignore_test_files=True
        )

    if config.filter_codes:
        LOGGER.info("Category restriction, chosen categories: %s", sorted(config.filter_codes))
        ggrp.set_filter(filter_codes=config.filter_codes)

    genome: Genome
    for genome in ggrp.values():
        genome.skip_likely_equivalent = config.skip_likely_equivalent
        LOGGER.info(
            "%s",
            colorize_output(
                f"{len(genome.targets)} mutation targets found in {genome.source_file} AST.",
                "green" if len(genome.targets) > 0 else "yellow",
            ),
        )

    e: Path
    for e in config.exclude_files:
        LOGGER.info("%s", colorize_output(f"{e.resolve()} excluded.", "yellow"))

    return ggrp


####################################################################################################
# TRIAL RUNNERS
####################################################################################################


def trial_output_check_break(
    trial_results: MutantTrialResult, config: Config, sample_src: Path, sample_idx: LocIndex
) -> bool:
    """Flagging function to break the mutation operations loop and output logging.

    This is called within the ``run_mutation_trials`` as a utility function to determine the
    break-on behavior for progression e.g., break-on-survival.

    Args:
        trial_results: mutation trial results
        config: running configuration object
        sample_src: the sample source location
        sample_idx: the sample index where the mutation occurred

    Returns:
        Bool flag for whether or not to break the outer operations loop.
    """
    status: str = trial_results.status
    style: StatusStyle = STATUSES[status]
    reason: str = f" ({trial_results.reason})" if trial_results.reason else ""
    LOGGER.info(
        "%s",
        colorize_output(
            f"Result: {status.capitalize()}{reason} at "
            f"{sample_src}: ({sample_idx.lineno}, {sample_idx.col_offset})",
            style.color,
        ),
    )
    if not getattr(config, style.break_setting, False):
        return False

    setting: str = style.break_setting.replace("_", " ").capitalize()
    LOGGER.info(
        "%s", colorize_output(f"{setting}: stopping further mutations at location.", style.color)
    )
    return True


def link_or_copy(source: str, destination: str) -> None:
    """Make a file appear in a second place, without copying its content if possible.

    Args:
        source: the path of the file
        destination: the new path

    Returns:
        None
    """
    try:
        os.link(source, destination)
    except OSError:  # Not every file system has hard links.
        shutil.copy2(source, destination)


def create_mutation_run_trial(
    genome: Genome,
    target_idx: LocIndex,
    mutation_op: Any,
    test_cmds: list[str],
    max_runtime: float,
    warm_cache: Path | None = None,
    buffer: float = 0,
    max_memory: int | None = None,
) -> MutantTrialResult:
    """Run a single mutation trial.

    The mutant goes into a cache folder that only this trial uses, never next to the source. The
    folder is removed afterward.

    Args:
        genome: the genome to mutate
        target_idx: the mutation location
        mutation_op: the mutation operation
        test_cmds: the test commands to execute with the mutated code
        max_runtime: timeout for the subprocess trial
        warm_cache: a folder with cache files of unchanged code, so that Python doesn't have to
            compile it again for this trial. Nothing in the folder is changed.
        buffer: more seconds for the timeout, for trials that run at the same time as others
        max_memory: the limit for the memory of the trial, in MiB

    Returns:
        MutantTrialResult
    """
    # Note in coverage reports this shows as untested code due to the subprocess dispatching
    # the 'slow' tests in `test_run.py` cover this.
    cache.check_cache_invalidation_mode()

    # create the mutant
    mutant: Mutant = genome.mutate(target_idx, mutation_op)

    # set up parallel cache structure
    parallel_cache: Path = Path.cwd() / PARALLEL_PYCACHE_DIR / uuid.uuid4().hex
    resolved_source_parts: tuple[str, ...] = genome.source_file.resolve().parent.parts[1:]  # type: ignore
    parallel_cfile: Path = parallel_cache.joinpath(*resolved_source_parts) / mutant.cfile.name

    copy_env: dict[str, str] = selection.trial_environment()
    copy_env["PYTHONPYCACHEPREFIX"] = str(parallel_cache)
    create_parallel_cache_folder()

    tests: selection.RecordedTests
    with STOPPING.after_trial(), selection.record_tests(copy_env) as tests:
        try:
            if warm_cache:
                # Links are safe because Python, pytest and the function below never write into a
                # cache file. They write a new file and rename it, so the warm cache never changes.
                shutil.copytree(warm_cache, parallel_cache, copy_function=link_or_copy)

            LOGGER.debug("Writing parallel mutant cache file: %s", parallel_cfile)
            cache.create_cache_dirs(parallel_cfile)
            cache.write_cache_file(
                parallel_cfile,
                mutant.mutant_code,
                mtime=mutant.source_stats["mtime"],
                size=mutant.source_stats["size"],
                mode=mutant.mode,
            )
            return_code: int | None = run_with_timeout(
                test_cmds, timeout=max_runtime + buffer, env=copy_env, max_memory=max_memory
            )
        finally:
            LOGGER.debug("Removing parallel cache file: %s", parallel_cache.parts[-1])
            shutil.rmtree(parallel_cache, ignore_errors=True)

    if return_code is None:
        return_code = TIMEOUT_RETURN_CODE

    return MutantTrialResult(
        mutant=MutantReport(
            src_file=mutant.src_file, src_idx=mutant.src_idx, mutation=mutant.mutation
        ),
        return_code=return_code,
        failed_tests=tuple(tests.failed),
        ran_tests=tuple(tests.ran),
    )


####################################################################################################
# DISPATCH AND TRIAL CONTROLS
####################################################################################################


def order_of_mutations(
    mutations: Collection[Any], ggrp_target: GenomeGroupTarget, random_seed: int | None
) -> list[Any]:
    """Put the mutations of a location in a random order that depends only on the seed.

    The order must not depend on the other locations, because parallel workers share them out
    differently in each run.

    Args:
        mutations: the mutations to try at the location
        ggrp_target: the location
        random_seed: the seed of the run, or None for an order that differs between runs

    Returns:
        The mutations in the order to try them
    """
    # The order of a set of types depends on their addresses in memory.
    in_fixed_order: list[Any] = sorted(mutations, key=str)
    seed: str | None = None if random_seed is None else f"{random_seed} {ggrp_target}"
    return random.Random(seed).sample(in_fixed_order, k=len(in_fixed_order))


def mutation_sample_dispatch(
    ggrp_target: GenomeGroupTarget,
    ggrp: GenomeGroup,
    test_cmds: list[str],
    config: Config,
    trial_runner: TRIAL_RUNNER_TYPE,
) -> list[MutantTrialResult]:
    """Dispatch for the mutant trial.

    This is fed either from a loop across GenomeGroupTargets, or through a multi-processing pool
    using the starmap_async.

    Args:
        ggrp_target: The target index and source object
        ggrp: the GenomeGroup
        test_cmds: test commands to execute
        config: running config object
        trial_runner: function callable either for single or multi-processing execution

    Returns:
        MutantTrialResult
    """
    # Select the valid mutations for the ggrp_target.loc_idx (sample)
    # Then apply the selected mutations in a random order running the test commands
    # until all mutations are tested or the appropriate break-on action occurs
    results: list[MutantTrialResult] = []

    LOGGER.info(
        "Current target location: %s, %s", ggrp_target.source_path.name, ggrp_target.loc_idx
    )

    mutant_operations: set[Any] = get_mutations_for_target(ggrp_target.loc_idx)
    if not config.all_replacements and ggrp_target.loc_idx.ast_class == "Compare":
        mutant_operations &= FEWER_COMPARISONS[ggrp_target.loc_idx.op_type]
    genome: Genome = ggrp[ggrp_target.source_path]
    mutant_operations -= genome.ignored_mutations.get(ggrp_target.loc_idx, set())
    if config.only_mutations is not None:
        mutant_operations &= set(config.only_mutations.get(ggrp_target, ()))

    LOGGER.debug("MUTATION OPS: %s", mutant_operations)
    LOGGER.debug("MUTATION: %s", ggrp_target.loc_idx)

    current_mutation: Any
    for current_mutation in order_of_mutations(mutant_operations, ggrp_target, config.random_seed):
        if STOPPING.requested:
            break

        trial_results: MutantTrialResult = trial_runner(
            genome,
            ggrp_target.loc_idx,
            current_mutation,
            test_cmds,
            config.max_runtime,
        )

        results.append(trial_results)

        # will log output results to console, and flag to break while loop of operations
        if trial_output_check_break(
            trial_results, config, ggrp_target.source_path, ggrp_target.loc_idx
        ):
            break

    return results


def recheck_detection(
    trial_runner: Callable[..., MutantTrialResult],
    fails_unchanged: Callable[[frozenset[str], float], bool],
    genome: Genome,
    target_idx: LocIndex,
    mutation_op: Any,
    test_cmds: list[str],
    max_runtime: float,
) -> MutantTrialResult:
    """Run a trial, and check that the test that detected the mutant passes without it.

    With the first two arguments set, this takes the place of the trial runner. It can only check if
    the names of the failed tests are known, which needs pytest.

    Args:
        trial_runner: the function that runs the trial
        fails_unchanged: tells whether all of some tests fail without a mutant
        genome: the genome to mutate
        target_idx: the mutation location
        mutation_op: the mutation operation
        test_cmds: the test command
        max_runtime: the timeout

    Returns:
        The result of the trial, marked as flaky if the tests fail without the mutant too
    """
    result: MutantTrialResult = trial_runner(
        genome, target_idx, mutation_op, test_cmds, max_runtime
    )
    # A crash or a broken import has a reason of its own.
    if result.status != "DETECTED" or result.reason or not result.failed_tests:
        return result
    if not fails_unchanged(frozenset(result.failed_tests), max_runtime):
        return result
    LOGGER.warning(
        "These tests fail without a mutant too, so they may be flaky: %s",
        ", ".join(result.failed_tests),
    )
    return result._replace(flaky=True)


def create_parallel_cache_folder() -> None:
    """Create the folder that holds the caches of trials, and make git ignore it."""
    PARALLEL_PYCACHE_DIR.mkdir(exist_ok=True)
    (PARALLEL_PYCACHE_DIR / ".gitignore").write_text("# Created by mutatest2\n*\n")


def remove_parallel_cache_folder() -> None:
    """Remove the folder that holds the caches of trials, if it is there and empty."""
    if PARALLEL_PYCACHE_DIR.exists():
        # The subfolders should be deleted as trials proceed making this directory empty
        LOGGER.info("Cleaning up parallel cache dir %s.", str(PARALLEL_PYCACHE_DIR))
        # Another run may still use the folder, so git must ignore it until it's empty.
        ignore_file: Path = PARALLEL_PYCACHE_DIR / ".gitignore"
        if list(PARALLEL_PYCACHE_DIR.iterdir()) == [ignore_file]:
            ignore_file.unlink()
        try:
            PARALLEL_PYCACHE_DIR.rmdir()
        except OSError:
            LOGGER.info("%s is not empty and cannot be removed.", str(PARALLEL_PYCACHE_DIR))


def run_in_threads(
    function: Callable[[int], None], count: int, config: Config, message: str
) -> None:
    """Call a function that runs tests with each number, ``config.workers`` at the same time.

    Args:
        function: the function, which keeps what it finds
        count: how many times to call it, with the numbers from 0
        config: the running config object
        message: what to log after each call, with places for the number done and the total

    Returns:
        None
    """
    workers: int = config.workers or available_processors()
    done: int = 0

    # Threads are enough, because the tests run in processes of their own, and they share the parsed
    # source. Worker processes would get signals too, and one that ends at the wrong moment makes
    # the whole run hang.
    bar: ProgressBar
    with progress_bar(count, config.show_progress) as bar:
        pool: ThreadPool = ThreadPool(workers)
        try:
            # Threads take one number at a time, so none of them waits while others have a queue.
            finished: IMapIterator[None] = pool.imap_unordered(function, range(count))
            while done < count:
                # Without a time limit, a signal just before the wait can go unnoticed.
                with contextlib.suppress(multiprocessing.TimeoutError):
                    finished.next(timeout=1)
                    done += 1
                    # The other threads need the same locks to print. Don't stop while holding one.
                    with STOPPING.after_trial():
                        bar.update()
                        LOGGER.info(message, done, count)
        except BaseException:
            STOPPING.request(lambda: None)
            raise
        finally:
            # Wait for trials that are still cleaning up. After a request, no new ones start.
            pool.close()
            pool.join()


def run_trials(
    ggrp: GenomeGroup,
    mutation_sample: list[GenomeGroupTarget],
    test_cmds: list[str],
    config: Config,
    trial_runner: TRIAL_RUNNER_TYPE,
) -> list[MutantTrialResult]:
    """Run the trials of the locations, ``config.workers`` of them at the same time.

    Args:
        ggrp: the GenomeGroup
        mutation_sample: the locations to mutate
        test_cmds: the test commands to execute
        config: the running config object
        trial_runner: function that runs one trial

    Returns:
        The results of all trials, in the order of the sample
    """
    LOGGER.info("Running trials. Workers: %s", config.workers or available_processors())
    # The order in which locations finish differs between runs. Report them in a fixed order.
    by_location: list[list[MutantTrialResult]] = [[] for _ in mutation_sample]

    def run_location(number: int) -> None:
        """Run the trials of one location."""
        by_location[number] = mutation_sample_dispatch(
            mutation_sample[number], ggrp, test_cmds, config, trial_runner
        )

    run_in_threads(run_location, len(mutation_sample), config, "Finished %s of %s locations.")
    return [result for results in by_location for result in results]


def confirm_survivors(
    ggrp: GenomeGroup,
    results: list[MutantTrialResult],
    test_cmds: list[str],
    config: Config,
    trial_runner: TRIAL_RUNNER_TYPE,
    max_runtime: float,
) -> list[MutantTrialResult]:
    """Try each survivor again with the second test command.

    Args:
        ggrp: the GenomeGroup
        results: the results of the first test command
        test_cmds: the second test command
        config: the running config object
        trial_runner: function that runs one trial
        max_runtime: the timeout of the second test command

    Returns:
        The results, where a survivor that the second command notices has the result of that
    """
    survivors: list[int] = [i for i, result in enumerate(results) if result.status == "SURVIVED"]
    LOGGER.info("Checking %s survivors with %s", len(survivors), shlex.join(test_cmds))
    confirmed: list[MutantTrialResult] = list(results)

    def confirm(number: int) -> None:
        """Run the second test command with the mutant of a survivor."""
        if STOPPING.requested:
            return
        index: int = survivors[number]
        mutant: MutantReport = results[index].mutant
        result: MutantTrialResult = trial_runner(
            ggrp[mutant.src_file], mutant.src_idx, mutant.mutation, test_cmds, max_runtime
        )
        if result.status != "SURVIVED":
            trial_output_check_break(result, config, mutant.src_file, mutant.src_idx)
            confirmed[index] = result._replace(by_confirm=True)

    run_in_threads(confirm, len(survivors), config, "Checked %s of %s survivors.")
    return confirmed


def prepare_confirmation(
    src_loc: Path,
    test_cmds: list[str],
    cache_folder: Path,
    config: Config,
    n_locations: int,
) -> float:
    """Check that the second test command passes, and that it runs the mutants.

    Args:
        src_loc: the source location
        test_cmds: the second test command
        cache_folder: the folder to fill with the cache files that its trials start with
        config: the running config object
        n_locations: the number of locations that are mutated

    Returns:
        The seconds that the command takes without a mutant

    Raises:
        BaselineTestException: if the tests don't pass, or pass with all code broken.
    """
    create_parallel_cache_folder()
    copies: int = copies_at_the_same_time(n_locations, config.workers)
    with keep_coverage_file():
        seconds: float = clean_trial(
            cache_folder, test_cmds, config.show_output, copies
        ).total_seconds()
    confirm_config: Config = dataclasses.replace(
        config, max_runtime=config.confirm_timeout_factor * seconds
    )
    check_memory_limit(test_cmds, confirm_config)
    check_mutants_are_loaded(src_loc, test_cmds, confirm_config)
    return seconds


def run_mutation_trials(src_loc: Path, test_cmds: list[str], config: Config) -> ResultsSummary:
    """This is the main function for running the mutation trials.

    It will cycle through creation of the GenomeGroups from the source location, selecting the
    mutation sample based on the config settings, and executing the mutation trials using the
    test commands. This function does not include a clean-trial, it only runs the
    mutation trials. The exception is that without ``config.warm_cache``, it first checks that the
    tests pass without a mutant when the cache is in another folder.

    Args:
        src_loc: the source location path for mutation
        test_cmds: the test commands to execute
        config: the running config object

    Returns:
        ``ResultsSummary`` object of the mutation trials.

    Raises:
        BaselineTestException: if the tests do not pass under the conditions of the trials.
    """
    start: datetime = datetime.now(tz=UTC)
    STOPPING.reset()

    # Create a GenomeGroup from the source-location with config flags
    ggrp: GenomeGroup = get_genome_group(src_loc, config)

    # Sample setup
    LOGGER.info("Setting random.seed to: %s", config.random_seed)
    random.seed(a=config.random_seed)
    sample_space: list[GenomeGroupTarget]
    mutation_sample: list[GenomeGroupTarget]
    if config.select_mutants:
        # These run whether the coverage file has them or not, which may be older than the tests.
        chosen: Mapping[GenomeGroupTarget, Collection[Any]] = config.select_mutants(ggrp)
        config = dataclasses.replace(config, only_mutations=chosen, all_replacements=True)
        sample_space = mutation_sample = sorted(
            chosen,
            key=lambda t: (t.source_path, t.loc_idx.lineno, t.loc_idx.col_offset, str(t)),
        )
        LOGGER.info("Running the chosen mutants of %s locations.", len(mutation_sample))
    else:
        sample_space = get_sample(ggrp, config.ignore_coverage)
        LOGGER.info("Total sample space size: %s", len(sample_space))
        mutation_sample = get_mutation_sample_locations(
            sample_space, locations_to_draw(len(sample_space), config), config.spread
        )

    clean_cache: Path = config.warm_cache or PARALLEL_PYCACHE_DIR / uuid.uuid4().hex
    confirm_cache: Path = PARALLEL_PYCACHE_DIR / uuid.uuid4().hex
    workers: int = config.workers or available_processors()
    trial_runner: TRIAL_RUNNER_TYPE = functools.partial(
        create_mutation_run_trial,
        warm_cache=clean_cache,
        max_memory=config.max_memory,
        # Trials that share the processors can take longer than one alone.
        buffer=MULTI_PROC_TIMEOUT_BUFFER if workers > 1 else 0,
    )
    if config.select_tests:
        # Read the coverage file now, because a trial may write to it.
        tests: dict[tuple[Path, LocIndex], frozenset[str]] = selection.find_tests(
            mutation_sample, ggrp
        )
        LOGGER.info(
            "%s",
            colorize_output(
                f"Tests are selected for {len(tests)} of {len(mutation_sample)} locations. "
                "All tests run for the others.",
                "green" if tests else "yellow",
            ),
        )

        def limit_for(names: frozenset[str]) -> float:
            """Get the timeout for some of the tests."""
            return selection.time_limit(
                names, config.test_times, config.clean_runtime, config.max_runtime
            )

        @functools.cache
        def passes_unchanged(names: frozenset[str]) -> bool:
            """Run the selected tests without a mutant. Each set of tests runs only once."""
            # Trials have their own caches, so the usual cache never holds a mutant.
            LOGGER.debug("Running %s tests without a mutant", len(names))
            timeout: float = limit_for(names) + MULTI_PROC_TIMEOUT_BUFFER
            return run_with_timeout(test_cmds, timeout, selection.trial_environment()) == 0

        trial_runner = functools.partial(
            selection.run_selected_tests,
            trial_runner,
            tests,
            passes_unchanged=passes_unchanged,
            limit_for=limit_for,
        )

    # Without the tests that the selection picks, which only the first command runs with.
    confirm_runner: TRIAL_RUNNER_TYPE = functools.partial(
        create_mutation_run_trial,
        warm_cache=confirm_cache,
        max_memory=config.max_memory,
        buffer=MULTI_PROC_TIMEOUT_BUFFER if workers > 1 else 0,
    )
    if config.recheck:

        def fails_unchanged(cmds: list[str], names: frozenset[str], timeout: float) -> bool:
            """Run some tests without a mutant, and tell whether all of them fail."""
            environment: dict[str, str]
            tests: selection.RecordedTests
            with selection.only_run(names, stop=False):
                environment = selection.trial_environment()
                with selection.record_tests(environment) as tests:
                    run_with_timeout(cmds, timeout + MULTI_PROC_TIMEOUT_BUFFER, environment)
            return names <= set(tests.failed)

        trial_runner = functools.partial(
            recheck_detection, trial_runner, functools.partial(fails_unchanged, test_cmds)
        )
        if config.confirm_cmds:
            confirm_runner = functools.partial(
                recheck_detection,
                confirm_runner,
                functools.partial(fails_unchanged, config.confirm_cmds),
            )

    if config.reuse_trials:
        trial_runner = config.reuse_trials(trial_runner)

    # Run trials through mutations
    LOGGER.info("Starting individual mutation trials!")
    results: list[MutantTrialResult]

    try:
        if config.warm_cache is None:
            # This also fills the cache that every trial starts with.
            create_parallel_cache_folder()
            copies: int = copies_at_the_same_time(len(mutation_sample), config.workers)
            clean_trial(clean_cache, test_cmds, config.show_output, copies)
        confirm_runtime: float = 0
        if config.confirm_cmds:
            # Before the trials, so that a command that doesn't work doesn't waste them.
            confirm_runtime = config.confirm_timeout_factor * prepare_confirmation(
                src_loc, config.confirm_cmds, confirm_cache, config, len(mutation_sample)
            )
        results = run_trials(ggrp, mutation_sample, test_cmds, config, trial_runner)
        if config.confirm_cmds:
            results = confirm_survivors(
                ggrp, results, config.confirm_cmds, config, confirm_runner, confirm_runtime
            )
    finally:
        shutil.rmtree(confirm_cache, ignore_errors=True)
        shutil.rmtree(clean_cache, ignore_errors=True)
        remove_parallel_cache_folder()

    end: datetime = datetime.now(tz=UTC)

    return ResultsSummary(
        results=results,
        n_locs_mutated=len(mutation_sample),
        n_locs_identified=len(sample_space),
        total_runtime=end - start,
        n_locs_marked=sum(len(genome.marked_targets) for genome in ggrp.values()),
    )
