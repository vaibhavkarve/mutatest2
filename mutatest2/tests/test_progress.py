"""Tests for the progress bar."""

import io
import logging
import sys
from pathlib import Path

import pytest

from mutatest2.progress import ProgressBar, progress_bar
from mutatest2.run import Config, run_mutation_trials


class Terminal(io.StringIO):
    """Looks like a terminal, and keeps what is written to it."""

    def isatty(self) -> bool:
        return True


def open_terminal(monkeypatch: pytest.MonkeyPatch) -> Terminal:
    """Make stderr a terminal. In a fixture this has no effect, pytest replaces stderr after it."""
    stderr: Terminal = Terminal()
    monkeypatch.setattr(sys, "stderr", stderr)
    return stderr


@pytest.fixture
def in_tmp(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)


@pytest.mark.usefixtures("in_tmp")
@pytest.mark.parametrize("parallel", [False, True])
def test_bar_counts_locations(parallel: bool, monkeypatch: pytest.MonkeyPatch) -> None:
    terminal: Terminal = open_terminal(monkeypatch)
    Path("source.py").write_text("a = 1 + 1\nb = 1 + 1\nc = 1 + 1\n")
    command: list[str] = [sys.executable, "-c", ""]
    config: Config = Config(
        n_locations=9, break_on_survival=True, workers=None if parallel else 1, show_progress=True
    )
    run_mutation_trials(Path("source.py"), command, config)
    shown: str = terminal.getvalue()
    assert "Mutating:   0%" in shown
    assert "Mutating: 100%" in shown
    assert "3/3" in shown


@pytest.mark.usefixtures("in_tmp")
def test_no_bar_by_default(monkeypatch: pytest.MonkeyPatch) -> None:
    """Programs that use the API decide for themselves what to print."""
    terminal: Terminal = open_terminal(monkeypatch)
    Path("source.py").write_text("a = 1 + 1")
    run_mutation_trials(Path("source.py"), [sys.executable, "-c", ""], Config(n_locations=1))
    assert terminal.getvalue() == ""


def test_no_bar_without_a_terminal(monkeypatch: pytest.MonkeyPatch) -> None:
    """Such as in continuous integration, where each update would become a line in the log."""
    stderr: io.StringIO = io.StringIO()
    monkeypatch.setattr(sys, "stderr", stderr)
    bar: ProgressBar
    with progress_bar(2, show=True) as bar:
        bar.update()
    assert stderr.getvalue() == ""


def test_log_messages_stay_on_stdout(monkeypatch: pytest.MonkeyPatch) -> None:
    terminal: Terminal = open_terminal(monkeypatch)
    stdout: Terminal = Terminal()
    monkeypatch.setattr(sys, "stdout", stdout)
    monkeypatch.setattr(logging.root, "handlers", [logging.StreamHandler(stdout)])
    bar: ProgressBar
    with progress_bar(2, show=True) as bar:
        logging.getLogger("mutatest2").warning("a message")
        bar.update()
    assert "a message\n" in stdout.getvalue()
    assert "Mutating" in terminal.getvalue()
    assert "a message" not in terminal.getvalue()


def test_bar_follows_the_width_of_the_terminal(monkeypatch: pytest.MonkeyPatch) -> None:
    open_terminal(monkeypatch)
    bar: ProgressBar
    with progress_bar(1, show=True) as bar:
        assert bar.dynamic_ncols
