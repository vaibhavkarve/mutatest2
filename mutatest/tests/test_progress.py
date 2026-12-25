"""Tests for the progress bar."""

import io
import logging
import sys
from pathlib import Path

import pytest

from mutatest.progress import progress_bar
from mutatest.run import Config, run_mutation_trials


class Terminal(io.StringIO):
    """Looks like a terminal, and keeps what is written to it."""

    def isatty(self):
        return True


def open_terminal(monkeypatch):
    """Make stderr a terminal. In a fixture this has no effect, pytest replaces stderr after it."""
    stderr = Terminal()
    monkeypatch.setattr(sys, "stderr", stderr)
    return stderr


@pytest.fixture
def in_tmp(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)


@pytest.mark.usefixtures("in_tmp")
@pytest.mark.parametrize("parallel", [False, True])
def test_bar_counts_locations(parallel, monkeypatch):
    terminal = open_terminal(monkeypatch)
    Path("source.py").write_text("a = 1 + 1\nb = 1 + 1\nc = 1 + 1\n")
    command = [sys.executable, "-c", ""]
    config = Config(
        n_locations=9, break_on_survival=True, multi_processing=parallel, show_progress=True
    )
    run_mutation_trials(Path("source.py"), command, config)
    shown = terminal.getvalue()
    assert "Mutating:   0%" in shown
    assert "Mutating: 100%" in shown
    assert "3/3" in shown


@pytest.mark.usefixtures("in_tmp")
def test_no_bar_by_default(monkeypatch):
    """Programs that use the API decide for themselves what to print."""
    terminal = open_terminal(monkeypatch)
    Path("source.py").write_text("a = 1 + 1")
    run_mutation_trials(Path("source.py"), [sys.executable, "-c", ""], Config(n_locations=1))
    assert terminal.getvalue() == ""


def test_no_bar_without_a_terminal(monkeypatch):
    """Such as in continuous integration, where each update would become a line in the log."""
    stderr = io.StringIO()
    monkeypatch.setattr(sys, "stderr", stderr)
    with progress_bar(2, show=True) as bar:
        bar.update()
    assert stderr.getvalue() == ""


def test_log_messages_stay_on_stdout(monkeypatch):
    terminal = open_terminal(monkeypatch)
    stdout = Terminal()
    monkeypatch.setattr(sys, "stdout", stdout)
    monkeypatch.setattr(logging.root, "handlers", [logging.StreamHandler(stdout)])
    with progress_bar(2, show=True) as bar:
        logging.getLogger("mutatest").warning("a message")
        bar.update()
    assert "a message\n" in stdout.getvalue()
    assert "Mutating" in terminal.getvalue()
    assert "a message" not in terminal.getvalue()
