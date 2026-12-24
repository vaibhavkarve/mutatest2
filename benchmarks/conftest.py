"""Pytest configuration for the benchmarks, and the inputs that they share."""

from pathlib import Path

import pytest

import mutatest

# One copy of this block has mutation targets in 9 of the 12 categories.
TARGETS_PER_BLOCK = 11
BLOCK = '''
def function_{i}(a, b, items=None):
    """An ordinary function."""
    total = a + b
    if total > {i} and a is not None:
        total += 1
    if a in items:
        return items[1:]
    return total
'''


def pytest_report_header() -> str:
    """Show which copy of the library is timed."""
    return f"benchmarking mutatest from {mutatest.__path__[0]}"


def write_module(folder: Path, blocks: int, name: str = "module.py") -> Path:
    """Write a Python module with a known number of mutation targets.

    Args:
        folder: the folder to write to
        blocks: how many functions the module has
        name: the name of the file

    Returns:
        The path of the module
    """
    path = folder / name
    path.write_text("".join(BLOCK.format(i=i) for i in range(blocks)))
    return path


@pytest.fixture
def small_project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A module with one operation and a test that detects its mutants, in the current folder."""
    (tmp_path / "add.py").write_text("def add(a, b):\n    return a + b\n")
    (tmp_path / "test_add.py").write_text(
        "from add import add\n\n\ndef test_add():\n    assert add(2, 3) == 5\n"
    )
    monkeypatch.chdir(tmp_path)
    return tmp_path
