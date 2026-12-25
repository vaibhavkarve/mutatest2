"""Tests for the script that finds variables without a type annotation."""

import ast
import functools
import runpy
from collections.abc import Callable
from pathlib import Path
from typing import Any, Final

import pytest
from hypothesis import given

from mutatest2.tests.strategies import MODULES

SCRIPT: Final[Path] = Path(__file__).parents[2] / "scripts" / "check_annotations.py"

pytestmark: pytest.MarkDecorator = pytest.mark.skipif(
    not SCRIPT.exists(), reason="The scripts are not in the package."
)


@functools.cache
def script() -> dict[str, Any]:
    """What the script defines."""
    return runpy.run_path(str(SCRIPT))


def missing_names(source: str) -> list[str]:
    """The names that the script reports for some source code."""
    return [variable.name for variable in script()["missing_annotations"](source)]


@pytest.mark.parametrize(
    "source, expected",
    [
        ("x = 1", ["x"]),
        ("x = y = 1", ["x", "y"]),
        ("a, (b, *c) = d", ["a", "b", "c"]),
        ("for x in y: pass", ["x"]),
        ("with a as b, c as d: pass", ["b", "d"]),
        ("if (x := 1): pass", ["x"]),
        ("[y := x for x in z]", ["y"]),
        ("match a:\n case [b, *c]: pass\n case 1 as d: pass", ["b", "c", "d"]),
        ("match a:\n case {**b}: pass", ["b"]),
        ("def f(a):\n  a = 1\n  b = 1", ["b"]),
        ("async def f():\n  async for x in y: pass", ["x"]),
        ("x: int = 1\ndef f():\n  x = 1", ["x"]),
        ("def f():\n  global x\n  x = 1", ["x"]),
        ("x = 1\nx: int = 2", ["x"]),
        ("class A:\n  x = 1\n  def f(self):\n    self.y = 1", ["x", "self.y"]),
        ("class A:\n  def f(self):\n    def g():\n      self.y = 1", ["self.y"]),
    ],
)
def test_variables_without_an_annotation_are_found(source: str, expected: list[str]) -> None:
    """Every way to give a variable a value counts, in every scope."""
    assert missing_names(source) == expected


@pytest.mark.parametrize(
    "source",
    [
        "x: int = 1\nx = 2\nx += 1",
        "x: int\nfor x in y: pass",
        "def f():\n  global x\n  x = 1\nx: int = 2",
        "def f():\n  x: int = 1\n  def g():\n    nonlocal x\n    x = 2",
        "class A:\n  x: int\n  def f(self):\n    self.x = 1",
        "class A:\n  def f(self):\n    self.x = 1\n  def g(self):\n    self.x: int = 1",
        "class A:\n  @property\n  def x(self): pass\n  def f(self):\n    self.x = 1",
        "a.b = 1\na[0] = 1",
        "[x for x in y]\nlambda x: x\ntry: pass\nexcept E as e: pass",
    ],
)
def test_annotated_variables_are_accepted(source: str) -> None:
    """One annotation is enough, and what Python can't annotate is left out."""
    assert missing_names(source) == []


@given(MODULES)
def test_annotations_at_the_top_are_enough(source: str) -> None:
    """Property:
    1. Exactly the names that get a value are reported.
    2. None is reported once they are declared first.
    """
    names: set[str] = {
        node.id
        for node in ast.walk(ast.parse(source))
        if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store)
    }
    assert set(missing_names(source)) == names
    declarations: str = "".join(f"{name}: object\n" for name in names)
    assert missing_names(declarations + source) == []


def test_exit_code_and_message(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The script fails and names the place if an annotation is missing."""
    main: Callable[[], int] = script()["main"]
    (tmp_path / ".venv").mkdir()
    (tmp_path / ".venv" / "skipped.py").write_text("x = 1\n")
    file: Path = tmp_path / "module.py"
    monkeypatch.setattr("sys.argv", ["check_annotations.py", str(tmp_path)])
    file.write_text("a: int = 1\nb = 2\n")
    assert main() == 1
    assert f"{file}:2:1: `b` has no type annotation" in capsys.readouterr().out
    file.write_text("a: int = 1\n")
    assert main() == 0
