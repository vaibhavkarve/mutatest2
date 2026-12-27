"""The examples in the usage guide work, and give the output that it shows."""

import ast
import doctest
import os
import re
import shutil
import sys
from pathlib import Path
from textwrap import dedent
from typing import Final

import pytest

from mutatest2 import cli

USAGE: Final[Path] = Path(__file__).parents[2] / "docs" / "usage.md"

pytestmark: pytest.MarkDecorator = pytest.mark.skipif(
    not USAGE.exists(), reason="The docs are not in the package."
)


def code_of_tab(text: str, title: str) -> str:
    """The code in a tab of the guide."""
    code: str
    [code] = re.findall(
        rf'=== "{re.escape(title)}"\n\n    ```python\n(.*?)    ```', text, re.DOTALL
    )
    return dedent(code)


@pytest.fixture
def shop(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """The example project of the guide, as the current folder."""
    text: str = USAGE.read_text(encoding="utf-8")
    name: str
    for name in ["shop/prices.py", "tests/test_prices.py"]:
        file: Path = tmp_path / name
        file.parent.mkdir()
        file.write_text(code_of_tab(text, name))
    (tmp_path / "shop" / "__init__.py").touch()
    monkeypatch.chdir(tmp_path)
    # The guide runs `python`, which must be the one that runs these tests.
    monkeypatch.setenv("PATH", str(Path(sys.executable).parent), prepend=os.pathsep)
    assert shutil.which("python")
    return tmp_path


@pytest.mark.slow
def test_examples_of_the_api(shop: Path) -> None:
    parser: doctest.DocTestParser = doctest.DocTestParser()
    text: str = "\n".join(re.findall(r"```pycon\n(.*?)```", USAGE.read_text("utf-8"), re.DOTALL))
    example: doctest.DocTest = parser.get_doctest(text, {"ast": ast}, "usage.md", str(USAGE), 0)
    result: doctest.TestResults = doctest.DocTestRunner().run(example)
    assert result.attempted > 5
    assert result.failed == 0


@pytest.mark.slow
def test_example_of_a_first_run(shop: Path) -> None:
    """The mutant that the guide discusses is the only one that survives."""
    survivor: list[str] = (
        USAGE.read_text("utf-8").split("SURVIVED\n--------\n")[1].split("\n```")[0].splitlines()
    )
    report: Path = Path("report.rst")
    cli.main(
        cli.cli_args(["-s", "shop", "-m", "f", "-t", "python -m pytest -q", "-o", str(report)])
    )
    text: str = report.read_text()
    assert (
        " - DETECTED: 12\n - SURVIVED: 1\n" in text or " - SURVIVED: 1\n - DETECTED: 12\n" in text
    )
    shown: list[str] = text.split("SURVIVED\n--------\n")[1].splitlines()[: len(survivor)]
    assert shown == survivor
