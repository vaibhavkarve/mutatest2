import json
from pathlib import Path
from typing import Any

import pytest

from mutatest2 import cli, rerun
from mutatest2.api import GenomeGroup, GenomeGroupTarget

SOURCE: str = """\
def add(a, b):
    return a + b


def twice(a):
    return a * 2
"""


def saved(**changes: Any) -> rerun.SavedMutant:
    """The mutant of the sum in SOURCE."""
    values: dict[str, Any] = {
        "file": "source.py",
        "line": 2,
        "column": 11,
        "end_line": 2,
        "end_column": 16,
        "original": "+",
        "mutation": "-",
        "source": "    return a + b",
    }
    return rerun.SavedMutant(**values | changes)


@pytest.fixture
def folder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A folder with a source file, as the current folder."""
    (tmp_path / "source.py").write_text(SOURCE)
    monkeypatch.chdir(tmp_path)
    return tmp_path


@pytest.mark.parametrize(
    "code, mutant, line",
    [
        (SOURCE, saved(), 2),
        (SOURCE, saved(source=None), 2),
        ("import os\n" + SOURCE, saved(), 3),
        # Indented more.
        (SOURCE.replace("    return a + b", "    if a:\n        return a + b"), saved(), 3),
        ("import os\n" + SOURCE, saved(source=None), None),
        # The same line twice, and neither is where it was.
        ("\n" * 9 + SOURCE + SOURCE.replace("add", "also"), saved(), None),
        (SOURCE.replace("a + b", "b + a"), saved(), None),
        (SOURCE.replace("a + b", "a - b"), saved(), None),
        (SOURCE, saved(file="gone.py"), None),
        (SOURCE, saved(mutation="??"), None),
    ],
    ids=[
        "unchanged",
        "old report",
        "moved down",
        "indented",
        "old report and moved",
        "two candidates",
        "other line",
        "other operation",
        "other file",
        "unknown mutation",
    ],
)
def test_find_mutants(folder: Path, code: str, mutant: rerun.SavedMutant, line: int | None) -> None:
    (folder / "source.py").write_text(code)
    not_found: list[str] = []

    chosen: dict[GenomeGroupTarget, set[Any]] = rerun.find_mutants(
        [mutant], not_found, GenomeGroup(Path("source.py"))
    )

    assert [target.loc_idx.lineno for target in chosen] == ([line] if line else [])
    assert not_found == ([] if line else [mutant.describe()])


@pytest.mark.parametrize("content", ["nonsense", "[1]", '{"results": [{}]}', "{}"])
def test_read_report_rejects_other_files(tmp_path: Path, content: str) -> None:
    (tmp_path / "report.json").write_text(content)

    with pytest.raises(ValueError, match="is not a JSON report"):
        rerun.read_report(tmp_path / "report.json")


@pytest.mark.parametrize(
    "content, message",
    [(None, "No such file"), ("x", "is not a JSON report"), ('{"results": []}', "no survivors")],
)
def test_rerun_without_anything_to_run(folder: Path, content: str | None, message: str) -> None:
    if content is not None:
        (folder / "report.json").write_text(content)

    with pytest.raises(SystemExit, match=message):
        cli.main(cli.cli_args(["--rerun", "report.json"]))


@pytest.mark.slow
def test_rerun_after_adding_a_test(folder: Path) -> None:
    """Only the survivors run again, also with --src taken from the report."""
    (folder / "check.py").write_text("from source import add\n\nassert add(1, 0) == 1\n")
    options: list[str] = ["-t", "python check.py", "-n", "all", "-m", "f", "-o", "report.json"]
    cli.main(cli.cli_args(["-s", "source.py", *options]))
    first: dict[str, Any] = json.loads((folder / "report.json").read_text())
    survivors: list[str] = [r["mutation"] for r in first["results"] if r["status"] == "SURVIVED"]
    assert "-" in survivors

    (folder / "check.py").write_text("from source import add\n\nassert add(3, 2) == 5\n")
    cli.main(cli.cli_args(["--rerun", "report.json", *options]))

    second: dict[str, Any] = json.loads((folder / "report.json").read_text())
    assert sorted(r["mutation"] for r in second["results"]) == sorted(survivors)
    assert second["not_found"] == []
    statuses: dict[str, str] = {
        r["mutation"]: r["status"] for r in second["results"] if r["line"] == 2
    }
    assert statuses["-"] == "DETECTED"

    # A survivor whose line has changed is listed.
    (folder / "source.py").write_text(SOURCE.replace("a * 2", "2 * a"))
    last: list[str] = ["--rerun", "report.json", "-s", "source.py", "-t", "python check.py"]
    cli.main(cli.cli_args([*last, "-o", "last.rst"]))

    assert (
        "were not found and did not run:\n - source.py: (l: 6" in (folder / "last.rst").read_text()
    )
