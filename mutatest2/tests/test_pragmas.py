"""Tests for the comments that keep lines from being mutated."""

import argparse
import sys
from pathlib import Path

import pytest
from coverage.parser import PythonParser

from mutatest2 import cli, pragmas
from mutatest2.api import Genome

SAMPLES: list[str] = [
    "a = 1{}\nb = 2\n",
    "{}\na = 1\n",
    "(a)\nb = 1{}\nc = 2\n",
    "if a:{}\n    b = 1\n\n    c = 2\nelse:\n    d = 3\ne = 4\n",
    "if a:\n    b = 1\nelse:{}\n    c = 2\nd = 3\n",
    "if a: b = 1{}\nc = 2\n",
    "def f():{}\n    if a:\n        b = 1\n    c = 2\n\n\nd = 3\n",
    "def f():\n    if a:{}\n        b = 1\n    c = 2\n",
    "def f():\n    if a:\n        b = 1{}\n    c = 2\n",
    "@a{}\ndef f():\n    b = 1\n\n\n@a\ndef g():\n    b = 1\n",
    "@a{}\n@b\ndef f():\n    b = 1\n\n\nc = 1\n",
    "@a\n@b{}\ndef f():\n    b = 1\n\n\nc = 1\n",
    "a = [\n    1,\n    2,{}\n]\nb = 1\n",
    "if (\n    a{}\n    and b\n):\n    c = 1\nd = 1\n",
    "if a:{}\n    # A comment\n    if b:{}\n        c = 1\n    d = 1\ne = 1\n",
    "a = '''{}'''\nb = 1\n",
]


@pytest.mark.parametrize("sample", SAMPLES)
def test_no_cover_marks_the_same_code_as_in_coverage(sample: str) -> None:
    comment: str = "  # pragma: no cover"
    source: str = sample.replace("{}", comment)
    parser: PythonParser = PythonParser(text=source, exclude=pragmas.NO_COVER.pattern)
    parser.parse_source()
    # Coverage looks for the comment in strings too, and doesn't mark every line of a statement.
    marked: set[int] = pragmas.marked_lines(source.encode())
    expected: set[int] = set() if "'''" in source else parser.excluded
    assert marked & (parser.statements | parser.excluded) == expected


@pytest.mark.parametrize("sample", SAMPLES)
@pytest.mark.parametrize(
    "comment",
    ["# pragma: no mutate", "#pragma:no mutate because", "# noqa # MUTATEST2: ignore"],
)
def test_other_comments_mark_their_line(sample: str, comment: str) -> None:
    lines: list[str] = sample.split("\n")
    expected: set[int] = {
        number for number, line in enumerate(lines, 1) if "{}" in line and "'''" not in line
    }
    assert pragmas.marked_lines(sample.replace("{}", f"  {comment}").encode()) == expected


@pytest.mark.parametrize("comment", ["# no mutate", "# pragma: once", "# mutatest2 ignores this"])
def test_similar_comments_mark_nothing(comment: str) -> None:
    assert pragmas.marked_lines(f"a = 1  {comment}\n".encode()) == set()


def test_marked_targets_are_not_targets(tmp_path: Path) -> None:
    source: Path = tmp_path / "source.py"
    source.write_text("a = 1 + 2  # pragma: no mutate\nb = 1 + 2\nc = True  # mutatest2: ignore\n")
    genome: Genome = Genome(source)
    assert {target.lineno for target in genome.marked_targets} == {1, 3}
    assert {target.lineno for target in genome.targets} == {2}

    genome.filter_codes = {"ct"}
    assert {target.lineno for target in genome.marked_targets} == {3}

    source.write_text("a = 1 + 2\n")
    genome.source_file = source
    assert genome.marked_targets == set()


@pytest.mark.usefixtures("default_pycache")
def test_report_counts_the_skipped_locations(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    Path("source.py").write_text("a = 1 + 2  # pragma: no mutate\nb = 1 + 2\nb // 3 or c\n")
    command: str = f'"{Path(sys.executable).as_posix()}" -c "import source"'
    options: list[str] = ["-s", "source.py", "-t", command, "--nocov", "-o", "report.rst"]
    args: argparse.Namespace = cli.cli_args(options, search_config_files=False)

    cli.main(args)

    text: str = Path("report.rst").read_text()
    assert " - Total locations identified: 3\n" in text
    assert " - Locations skipped because of a comment: 1\n" in text
