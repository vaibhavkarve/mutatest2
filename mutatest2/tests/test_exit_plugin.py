"""Tests for the plugin that ends pytest after a failure."""

import os
import subprocess
import sys
import threading
import types
from pathlib import Path
from unittest import mock

import pytest

from mutatest2 import cli, selection
from mutatest2._plugin import mutatest2_exit_plugin as plugin


@pytest.mark.parametrize(
    "status, threads, worker, inside, ends",
    [
        (1, True, False, False, True),
        (2, True, False, False, True),
        (0, True, False, False, False),
        (5, True, False, False, False),
        (1, False, False, False, False),
        (1, True, True, False, False),
        (1, True, False, True, False),
    ],
    ids=["failed", "interrupted", "passed", "no tests", "no threads", "xdist worker", "inner run"],
)
def test_the_process_ends_only_if_python_would_wait_after_a_failure(
    status: int,
    threads: bool,
    worker: bool,
    inside: bool,
    ends: bool,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    config: types.SimpleNamespace = types.SimpleNamespace()
    if worker:
        config.workerinput = {}
    outer: list[object] = [object()] if inside else []
    monkeypatch.setattr(plugin, "RUNS", outer)
    left: list[mock.Mock | threading.Thread] = [mock.Mock(daemon=True), threading.main_thread()]
    if threads:
        left.append(mock.Mock(daemon=False))
    monkeypatch.setattr(threading, "enumerate", lambda: left)
    exit_now: mock.Mock = mock.Mock()
    monkeypatch.setattr(os, "_exit", exit_now)

    plugin.pytest_configure(config)
    plugin.pytest_sessionfinish(types.SimpleNamespace(config=config), pytest.ExitCode(status))
    plugin.pytest_unconfigure(config)

    assert exit_now.call_args_list == ([mock.call(status)] if ends else [])


def test_unconfigure_without_a_session() -> None:
    """pytest unconfigures a run whose options are wrong, which never had a session."""
    exit_now: mock.MagicMock
    with mock.patch.object(plugin, "RUNS", []), mock.patch.object(os, "_exit") as exit_now:
        plugin.pytest_unconfigure(types.SimpleNamespace())
    exit_now.assert_not_called()


@pytest.mark.slow
def test_a_thread_left_by_a_failed_test_does_not_delay_the_end(tmp_path: Path) -> None:
    (tmp_path / "test_server.py").write_text(
        "import threading, time\n\n\n"
        "def test_server():\n"
        "    threading.Thread(target=time.sleep, args=(600,)).start()\n"
        "    assert False\n"
    )
    environment: dict[str, str] = os.environ | {
        "PYTHONPATH": str(cli.PLUGIN_FOLDER),
        "PYTEST_ADDOPTS": f"-p {cli.EXIT_PLUGIN}",
    }

    # Without the plugin, this would take 600 seconds.
    finished: subprocess.CompletedProcess[str] = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider"],
        cwd=tmp_path,
        env=environment,
        capture_output=True,
        text=True,
        timeout=60,
    )

    assert finished.returncode == 1
    assert "1 failed" in finished.stdout


def report(name: str, when: str, failed: bool) -> types.SimpleNamespace:
    return types.SimpleNamespace(nodeid=name, when=when, failed=failed)


@pytest.mark.parametrize("inside", [False, True], ids=["run", "inner run"])
def test_tests_are_noted(inside: bool, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    record: Path = tmp_path / "tests.jsonl"
    monkeypatch.setenv(plugin.RECORD, str(record))
    monkeypatch.setattr(plugin, "RUNS", [])
    plugin.pytest_configure(types.SimpleNamespace())
    # pytest inside a test must not write to the file, in the same process or in another.
    assert plugin.RECORD not in os.environ
    if inside:
        plugin.pytest_configure(types.SimpleNamespace())

    plugin.pytest_collectreport(report("test_a.py", "collect", failed=False))
    plugin.pytest_collectreport(report("test_b.py", "collect", failed=True))
    plugin.pytest_runtest_logreport(report("test_a.py::test_1", "setup", failed=False))
    plugin.pytest_runtest_logreport(report("test_a.py::test_1", "call", failed=False))
    plugin.pytest_runtest_logreport(report("test_a.py::test_2", "setup", failed=True))
    plugin.pytest_runtest_logreport(report("test_a.py::test_3", "call", failed=True))
    plugin.pytest_runtest_logreport(report("test_a.py::test_3", "teardown", failed=True))

    if inside:
        assert not record.exists()
    else:
        failed: list[str] = selection.read_failures(record)
        assert failed == ["test_b.py", "test_a.py::test_2", "test_a.py::test_3"]


def test_nothing_is_noted_without_a_file(
    monkeypatch: pytest.MonkeyPatch, capfd: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.delenv(plugin.RECORD, raising=False)
    monkeypatch.setattr(plugin, "RUNS", [])
    plugin.note("before any run")
    plugin.pytest_configure(types.SimpleNamespace())
    plugin.note("test_a.py::test_a")

    assert capfd.readouterr().out == ""


def test_plugin_and_mutatest2_use_the_same_variable() -> None:
    assert plugin.RECORD == selection.RECORD_VARIABLE


def test_only_the_outer_run_takes_the_name_of_the_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A run inside a test leaves the variable alone, and notes nothing."""
    monkeypatch.setattr(plugin, "RUNS", [])
    monkeypatch.delenv(plugin.RECORD, raising=False)
    plugin.pytest_configure(types.SimpleNamespace())
    monkeypatch.setenv(plugin.RECORD, str(tmp_path / "inner"))
    inner: types.SimpleNamespace = types.SimpleNamespace()
    plugin.pytest_configure(inner)

    assert os.environ[plugin.RECORD] == str(tmp_path / "inner")
    assert not hasattr(inner, "mutatest2_record")


def test_a_run_without_a_record_writes_no_file(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(plugin, "RUNS", [types.SimpleNamespace()])

    plugin.note("test_a.py::test_a")

    assert not list(tmp_path.iterdir())


def test_a_run_inside_a_test_takes_no_name_at_any_depth(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(plugin, "RUNS", [])
    monkeypatch.setenv(plugin.RECORD, str(tmp_path / "record"))
    inner: types.SimpleNamespace = types.SimpleNamespace()

    plugin.pytest_configure(types.SimpleNamespace())
    plugin.pytest_configure(inner)

    assert not hasattr(inner, "mutatest2_record")
