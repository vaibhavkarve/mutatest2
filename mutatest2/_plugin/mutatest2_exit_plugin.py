"""A pytest plugin that notes which tests fail, and ends pytest if their threads are left over.

Python waits for every thread that isn't a daemon before it exits. A failed test often leaves such
a thread behind, for example a server that the test didn't get to stop. The trial would then end at
its time limit, and count as a timeout although the mutant was detected.

mutatest2 adds the folder of this file to ``PYTHONPATH`` and loads the plugin with ``-p``. The
folder has no other modules, and the plugin needs only the standard library, so it also loads where
mutatest2 isn't installed, as in a test command with its own environment.
"""

import json
import os
import sys
import threading
from typing import Any, Final

# The exit statuses of pytest for a failed test, and for an interrupted run such as a failed import.
FAILED: Final[tuple[int, ...]] = (1, 2)

# A variable that names the file in which to note the tests that run and fail.
RECORD: Final[str] = "MUTATEST2_TESTS"

# The runs of pytest in this process. Tests of a pytest plugin can start pytest inside pytest.
RUNS: Final[list[Any]] = []


def pytest_configure(config: Any) -> None:
    """Note that a run of pytest starts.

    Args:
        config: the settings of the run

    Returns:
        None
    """
    RUNS.append(config)
    if len(RUNS) == 1:
        # Taken out of the environment, so that pytest inside a test doesn't write to the file too.
        config.mutatest2_record = os.environ.pop(RECORD, None)


def note(failed: bool, name: str) -> None:
    """Add a test to the file for them, if there is one.

    Args:
        failed: whether the test failed
        name: the name of the test, as pytest takes it

    Returns:
        None
    """
    file: Any = getattr(RUNS[0], "mutatest2_record", None) if len(RUNS) == 1 else None
    if file:
        lines: Any
        with open(file, "a", encoding="utf-8") as lines:
            lines.write(json.dumps([failed, name]) + "\n")


def pytest_runtest_logreport(report: Any) -> None:
    """Note a test that ran, or whose setup or teardown failed.

    Args:
        report: the result of one phase of a test

    Returns:
        None
    """
    if report.failed or report.when == "call":
        note(report.failed, report.nodeid)


def pytest_collectreport(report: Any) -> None:
    """Note a test file that pytest can't load.

    Args:
        report: the result of collecting the tests of one file or class

    Returns:
        None
    """
    if report.failed:
        note(True, report.nodeid)


def pytest_sessionfinish(session: Any, exitstatus: int) -> None:
    """Keep the exit status, which the last hook doesn't get.

    Args:
        session: the test session
        exitstatus: what pytest is going to exit with

    Returns:
        None
    """
    session.config.mutatest2_status = int(exitstatus)


def pytest_unconfigure(config: Any) -> None:
    """End the process if a test failed and Python would wait for other threads.

    This comes after the reports and the clean-up of pytest. A run inside another run, and a worker
    of pytest-xdist, are left alone.

    Args:
        config: the settings of the run

    Returns:
        None. If the process ends, it does so with the exit status of pytest, and without the
        functions that ``atexit`` knows.
    """
    if config in RUNS:
        RUNS.remove(config)
    status: Any = getattr(config, "mutatest2_status", 0)
    if RUNS or hasattr(config, "workerinput") or status not in FAILED:
        return
    waited_for: bool = any(
        not thread.daemon and thread is not threading.main_thread()
        for thread in threading.enumerate()
    )
    if waited_for:
        sys.stdout.flush()
        sys.stderr.flush()
        os._exit(status)
