"""A pytest plugin that ends pytest if a test has failed and threads are left over.

Python waits for every thread that isn't a daemon before it exits. A failed test often leaves such
a thread behind, for example a server that the test didn't get to stop. The trial would then end at
its time limit, and count as a timeout although the mutant was detected.

mutatest2 adds the folder of this file to ``PYTHONPATH`` and loads the plugin with ``-p``. The
folder has no other modules, and the plugin needs only the standard library, so it also loads where
mutatest2 isn't installed, as in a test command with its own environment.
"""

import os
import sys
import threading
from typing import Any, Final

# The exit statuses of pytest for a failed test, and for an interrupted run such as a failed import.
FAILED: Final[tuple[int, ...]] = (1, 2)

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
