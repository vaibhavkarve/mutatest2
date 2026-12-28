import ast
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
        # Every candidate comes before the saved place.
        (SOURCE + SOURCE.replace("add", "also"), saved(line=20, end_line=20), None),
        (SOURCE.replace("a + b", "a + a"), saved(), None),
        ("import os\n" + SOURCE.replace("a + b", "a + a"), saved(), None),
        (SOURCE.replace("a + b", "a * b"), saved(source=None), None),
        (SOURCE.replace("a + b", "a - b"), saved(source=None), None),
        # The last line of a file, without a newline at its end.
        (
            SOURCE.rstrip("\n"),
            saved(line=6, end_line=6, original="*", mutation="+", source="    return a * 2"),
            6,
        ),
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
        "all before",
        "changed in place",
        "changed and moved",
        "old report, now a product",
        "old report, now a difference",
        "last line",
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
    (folder / "source.py").write_text(f"{SOURCE}\n\ndef positive(a):\n    return a > 0\n")
    options: list[str] = ["-t", "python check.py", "-n", "all", "-m", "f", "-o", "report.json"]
    cli.main(cli.cli_args(["-s", "source.py", *options]))
    first: dict[str, Any] = json.loads((folder / "report.json").read_text())
    survivors: list[str] = [r["mutation"] for r in first["results"] if r["status"] == "SURVIVED"]
    assert "-" in survivors

    (folder / "check.py").write_text("from source import add\n\nassert add(3, 2) == 5\n")
    # Whatever the mode says, every listed mutant runs.
    cli.main(cli.cli_args(["--rerun", "report.json", *options, "-m", "s"]))

    second: dict[str, Any] = json.loads((folder / "report.json").read_text())
    assert sorted(r["mutation"] for r in second["results"]) == sorted(survivors)
    assert second["not_found"] == []
    statuses: dict[str, str] = {
        r["mutation"]: r["status"] for r in second["results"] if r["line"] == 2
    }
    assert statuses["-"] == "DETECTED"
    # A comparison has more replacements than a run without --mode f tries.
    assert len([r for r in second["results"] if r["original"] == ">"]) == 5

    # A survivor whose line has changed is listed.
    text: str = (folder / "source.py").read_text()
    (folder / "source.py").write_text(text.replace("a * 2", "2 * a"))
    last: list[str] = ["--rerun", "report.json", "-s", "source.py", "-t", "python check.py"]
    cli.main(cli.cli_args([*last, "-o", "last.rst"]))

    assert (
        "were not found and did not run:\n - source.py: (l: 6" in (folder / "last.rst").read_text()
    )


@pytest.mark.parametrize("column", [12, 22], ids=["first", "second"])
def test_find_one_of_two_operations_of_a_moved_line(folder: Path, column: int) -> None:
    line: str = "    return (a + b) * (c + d)"
    (folder / "source.py").write_text(f"import os\n\ndef f(a, b, c, d):\n{line}\n")
    mutant: rerun.SavedMutant = saved(column=column, end_column=column + 5, source=line)

    chosen: dict[GenomeGroupTarget, set[Any]] = rerun.find_mutants(
        [mutant], [], GenomeGroup(Path("source.py"))
    )

    assert [(t.loc_idx.lineno, t.loc_idx.col_offset) for t in chosen] == [(4, column)]
    assert list(chosen.values()) == [{ast.Sub}]


def test_only_survivors_are_read(tmp_path: Path) -> None:
    result: dict[str, Any] = saved()._asdict()
    statuses: list[str] = ["DETECTED", "SURVIVED", "TIMEOUT", "UNKNOWN", "ERROR"]
    results: list[dict[str, Any]] = [result | {"status": s, "file": s} for s in statuses]
    (tmp_path / "report.json").write_text(json.dumps({"results": results}))

    found: rerun.Report = rerun.read_report(tmp_path / "report.json")

    assert [mutant.file for mutant in found.survivors] == ["SURVIVED"]


def test_mutant_of_another_operation_is_not_found(folder: Path) -> None:
    """The mutation fits the place, but the code there is not what it was."""
    (folder / "source.py").write_text(SOURCE.replace("a + b", "a - b"))
    not_found: list[str] = []

    mutant: rerun.SavedMutant = saved(mutation="*", source=None)

    assert rerun.find_mutants([mutant], not_found, GenomeGroup(Path("source.py"))) == {}
    assert len(not_found) == 1


@pytest.mark.parametrize(
    "line, column, expected", [("    a + b", 8, 4), ("  abc", 4, 2), ("a", 0, 0)]
)
def test_column_from_the_end_of_the_indentation(line: str, column: int, expected: int) -> None:
    assert rerun.indented_column(line, column) == expected
