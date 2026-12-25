"""The examples in the usage guide work, and give the output that it shows."""

import ast
import doctest
import os
import re
import shutil
import sys
from pathlib import Path
from textwrap import dedent

import pytest

from mutatest2 import cli

USAGE = Path(__file__).parents[2] / "docs" / "usage.md"

pytestmark = pytest.mark.skipif(not USAGE.exists(), reason="The docs are not in the package.")


def code_of_tab(text: str, title: str) -> str:
    """The code in a tab of the guide."""
    [code] = re.findall(
        rf'=== "{re.escape(title)}"\n\n    ```python\n(.*?)    ```', text, re.DOTALL
    )
    return dedent(code)


@pytest.fixture
def shop(tmp_path, monkeypatch):
    """The example project of the guide, as the current folder."""
    text = USAGE.read_text(encoding="utf-8")
    for name in ["shop/prices.py", "tests/test_prices.py"]:
        file = tmp_path / name
        file.parent.mkdir()
        file.write_text(code_of_tab(text, name))
    (tmp_path / "shop" / "__init__.py").touch()
    monkeypatch.chdir(tmp_path)
    # The guide runs `python`, which must be the one that runs these tests.
    monkeypatch.setenv("PATH", str(Path(sys.executable).parent), prepend=os.pathsep)
    assert shutil.which("python")
    return tmp_path


@pytest.mark.slow
def test_examples_of_the_api(shop):
    parser = doctest.DocTestParser()
    text = "\n".join(re.findall(r"```pycon\n(.*?)```", USAGE.read_text("utf-8"), re.DOTALL))
    example = parser.get_doctest(text, {"ast": ast}, "usage.md", str(USAGE), 0)
    result = doctest.DocTestRunner().run(example)
    assert result.attempted > 5
    assert result.failed == 0


@pytest.mark.slow
def test_example_of_a_first_run(shop):
    """The mutant that the guide discusses is the only one that survives."""
    [survivor] = [
        line for line in USAGE.read_text("utf-8").splitlines() if "shop/prices.py: (l:" in line
    ]
    report = Path("report.rst")
    cli.main(
        cli.cli_args(["-s", "shop", "-m", "f", "-t", "python -m pytest -q", "-o", str(report)])
    )
    text = report.read_text()
    assert (
        " - DETECTED: 12\n - SURVIVED: 1\n" in text or " - SURVIVED: 1\n - DETECTED: 12\n" in text
    )
    assert text.split("SURVIVED\n--------\n")[1].splitlines()[0] == survivor
