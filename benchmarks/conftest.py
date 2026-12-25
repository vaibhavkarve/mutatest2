"""Pytest configuration for the benchmarks, and the inputs that they share."""

from pathlib import Path
from typing import Final

import pytest

import mutatest2

# One copy of this block has mutation targets in 9 of the 12 categories.
TARGETS_PER_BLOCK: Final[int] = 11
BLOCK: Final[str] = '''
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
    return f"benchmarking mutatest2 from {mutatest2.__path__[0]}"


def write_module(folder: Path, blocks: int, name: str = "module.py") -> Path:
    """Write a Python module with a known number of mutation targets.

    Args:
        folder: the folder to write to
        blocks: how many functions the module has
        name: the name of the file

    Returns:
        The path of the module
    """
    path: Path = folder / name
    path.write_text("".join(BLOCK.format(i=i) for i in range(blocks)))
    return path


@pytest.fixture
def small_project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A module with 8 operations and tests that detect their mutants, in the current folder."""
    functions: list[str] = [f"def add_{i}(a, b):\n    return a + b\n" for i in range(8)]
    tests: list[str] = [
        f"def test_add_{i}():\n    assert add.add_{i}(2, 3) == 5\n" for i in range(len(functions))
    ]
    (tmp_path / "add.py").write_text("\n\n".join(functions))
    (tmp_path / "test_add.py").write_text("\n\n".join(["import add\n", *tests]))
    monkeypatch.chdir(tmp_path)
    return tmp_path
