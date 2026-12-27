"""Tests for report formatting."""

import ast
import json
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from textwrap import dedent
from typing import Any, TextIO

import pytest
from freezegun import freeze_time

from mutatest2 import run
from mutatest2.report import (
    DisplayResults,
    ReportedMutants,
    analyze_mutant_trials,
    build_report_section,
    count_detections,
    get_reported_results,
    get_status_summary,
    json_report,
    original_code,
    write_report,
)
from mutatest2.run import (
    TIMEOUT_RETURN_CODE,
    MutantReport,
    MutantTrialResult,
    ResultsSummary,
    colorize_output,
)
from mutatest2.transformers import (
    SYMBOLS,
    LocIndex,
    MutateAST,
    MutationOpSet,
    as_code,
    get_compatible_operation_sets,
    get_mutations_for_target,
)


@pytest.mark.parametrize("status", ["SURVIVED", "DETECTED", "ERROR", "TIMEOUT", "UNKNOWN"])
def test_get_reported_results(status: str, mock_trial_results: list[MutantTrialResult]) -> None:
    """Ensure status reporting per type returns appropriate lists."""
    reported: ReportedMutants = get_reported_results(mock_trial_results, status)

    assert reported.status == status
    assert len(reported.mutants) == 1


@freeze_time("2019-01-01")
def test_get_status_summary(mock_trial_results: list[MutantTrialResult]) -> None:
    """Test the status summary based on the trial results."""
    expected: dict[str, str | int] = {
        "SURVIVED": 1,
        "DETECTED": 1,
        "ERROR": 1,
        "UNKNOWN": 1,
        "TIMEOUT": 1,
        "TOTAL RUNS": 5,
        "RUN DATETIME": str(datetime(2019, 1, 1, tzinfo=UTC)),
    }

    result: dict[str, str | int] = get_status_summary(mock_trial_results)
    print(expected)

    assert result == expected


def test_build_report_section(mock_Mutant: MutantReport) -> None:
    """Simplified report section formatting for the report."""

    title: str = "Title"
    mutants: list[MutantReport] = [mock_Mutant]

    report: str = build_report_section(title, mutants)

    expected: str = dedent(
        """

    Title
    -----
     - src.py: (l: 1, c: 2) - mutation from + to *"""
    )

    assert report == expected


@freeze_time("2019-01-01")
def test_analyze_mutant_trials(mock_trial_results: list[MutantTrialResult]) -> None:
    """Test for the main report summary using the first two entries of mock_trial_results."""
    expected: str = dedent(
        """\
    Overall mutation trial summary
    ==============================
     - SURVIVED: 1
     - DETECTED: 1
     - TOTAL RUNS: 2
     - RUN DATETIME: 2019-01-01 00:00:00+00:00


    Mutations by result status
    ==========================


    SURVIVED
    --------
     - src.py: line 1
       - (c: 2) mutation from + to *


    DETECTED
    --------
     - src.py: (l: 1, c: 2) - mutation from + to *"""
    )

    report: str
    _: DisplayResults
    report, _ = analyze_mutant_trials(mock_trial_results[:2])
    assert report == expected


def test_report_counts_the_reasons_of_detections(mock_Mutant: MutantReport) -> None:
    """A failed test needs no reason."""
    trials: list[MutantTrialResult] = [
        MutantTrialResult(mock_Mutant, return_code=code) for code in [1, -11, 2, 2, 0]
    ]
    report: str
    _: DisplayResults
    report, _ = analyze_mutant_trials(trials)
    assert (
        " - DETECTED: 4\n   - broken import: 2\n   - crash: 1\n - SURVIVED: 1\n - TOTAL RUNS"
        in report
    )


def test_json_report(mock_results_summary: ResultsSummary) -> None:
    text: str = json_report(mock_results_summary, {"source": Path("src"), "seed": None})

    report: dict[str, Any] = json.loads(text)
    assert text.endswith("}\n")
    assert report["source"] == "src"
    assert report["seed"] is None
    assert report["locations"] == {"mutated": 4, "identified": 4, "skipped": 0}
    assert report["summary"] == {
        "SURVIVED": 1,
        "DETECTED": 1,
        "ERROR": 1,
        "TIMEOUT": 1,
        "UNKNOWN": 1,
    }
    assert [result["status"] for result in report["results"]] == [
        "SURVIVED",
        "DETECTED",
        "ERROR",
        "TIMEOUT",
        "UNKNOWN",
    ]
    assert report["results"][0] == {
        "file": "src.py",
        "line": 1,
        "column": 2,
        "end_line": None,
        "end_column": None,
        "category": "bn",
        "original": "+",
        "mutation": "*",
        "source": "",
        "status": "SURVIVED",
        "reason": "",
        "failed_tests": [],
    }
    assert "tests" not in report


def test_detections_by_each_test(mock_Mutant: MutantReport) -> None:
    other: MutantReport = mock_Mutant._replace(src_file=Path("other.py"))
    trials: list[MutantTrialResult] = [
        MutantTrialResult(mock_Mutant, 1, ("t::b",), ("t::a", "t::b", "t::idle")),
        MutantTrialResult(other, 1, ("t::b", "t::a"), ("t::a", "t::b", "t::idle")),
        # A test that fails in a trial that runs out of time doesn't count.
        MutantTrialResult(mock_Mutant, TIMEOUT_RETURN_CODE, ("t::idle",), ("t::idle",)),
        MutantTrialResult(mock_Mutant, 0, (), ("t::a", "t::late")),
    ]
    expected: dict[str, int] = {"t::b": 2, "t::a": 1, "t::idle": 0, "t::late": 0}
    assert list(count_detections(trials).items()) == list(expected.items())

    report: str
    display: DisplayResults
    report, display = analyze_mutant_trials(trials, count_tests=True)
    assert display.tests == (
        "Mutants that each test detects\n==============================\n"
        " - 2: t::b\n - 1: t::a\n - 0: t::idle\n - 0: t::late"
    )
    assert report.endswith(f"\n\n{display.tests}")
    # The first test that failed is named below its mutant, and only below a detected one.
    assert report.count("detected by t::b") == 2
    assert report.split("DETECTED\n--------")[1].count("detected by t::b") == 2
    assert "detected by t::a" not in report
    assert "detected by t::idle" not in report

    plain: str
    plain, display = analyze_mutant_trials(trials)
    assert display.tests == ""
    assert "Mutants that each test detects" not in plain

    summary: ResultsSummary = ResultsSummary(trials, 2, 2, timedelta(seconds=1))
    data: dict[str, Any] = json.loads(json_report(summary, {}, count_tests=True))
    assert data["tests"] == expected
    assert data["results"][1]["failed_tests"] == ["t::b", "t::a"]


def test_no_counts_without_names(mock_Mutant: MutantReport) -> None:
    display: DisplayResults
    _: str
    _, display = analyze_mutant_trials([MutantTrialResult(mock_Mutant, 1)], count_tests=True)
    assert display.tests == ""


def test_source_line_is_shown_for_survivors(tmp_path: Path) -> None:
    source: Path = tmp_path / "source.py"
    source.write_text("a = 1\nif a:\n    b = a >= 2  # é\n", encoding="utf-8")
    location: LocIndex = LocIndex("Compare", 3, 8, ast.GtE, 3, 14)
    mutants: list[MutantReport] = [MutantReport(source, location, ast.Gt)]
    line: str = f" - {source}: (l: 3, c: 8) - mutation from >= to >"

    report: str
    _: DisplayResults
    report, _ = analyze_mutant_trials([MutantTrialResult(mutants[0], code) for code in [0, 1]])
    grouped: str = (
        f" - {source}: line 3\n       b = a >= 2  # é\n"
        "   - (c: 8-14) mutation from >= to >: b = a > 2  # é\n"
    )
    assert f"SURVIVED\n--------\n{grouped}" in report
    assert report.endswith(f"DETECTED\n--------\n{line}")

    # No other status shows the line.
    report, _ = analyze_mutant_trials(
        [MutantTrialResult(mutants[0], code) for code in [3, 4, run.TIMEOUT_RETURN_CODE]]
    )
    assert "b = a >= 2" not in report


@pytest.mark.parametrize(
    "source, expected",
    [
        ("a + b", {("+", "-"), ("+", "*"), ("+", "/"), ("+", "//"), ("+", "%"), ("+", "**")}),
        ("a += b", {("+=", "-="), ("+=", "*="), ("+=", "/=")}),
        ("a is b", {("is", "is not")}),
        ("if a: b", {("if x", "if True"), ("if x", "if False")}),
        ("None", {("None", "True")}),
        ("a[2]", {("a positive index", "[0]"), ("a positive index", "[-1]")}),
        ("a[-2]", {("a negative index", "[0]"), ("a negative index", "[1]")}),
        ("a[0]", {("[0]", "[1]"), ("[0]", "[-1]")}),
        ("a[2:]", {("[i:]", "[:i]"), ("[i:]", "[:]")}),
    ],
)
def test_mutations_look_like_code(source: str, expected: set[tuple[str, str]]) -> None:
    mast: MutateAST = MutateAST(readonly=True)
    mast.visit(ast.parse(source))
    location: LocIndex
    [location] = mast.locs
    mutations: set[Any] = get_mutations_for_target(location)
    assert {(original_code(location), as_code(mutation)) for mutation in mutations} == expected


def test_every_operation_has_a_symbol() -> None:
    operations: MutationOpSet
    operation: Any
    for operations in get_compatible_operation_sets():
        for operation in operations.operations:
            assert operation in {True, False, None} or operation in SYMBOLS


def test_write_report(tmp_path: Path) -> None:
    """Ensure the writing and recursive folder creation works."""
    rpt_content: str = "test"
    rpt_location: Path = tmp_path / "f1" / "f2" / "f3" / "rpt.rst"
    write_report(rpt_content, rpt_location)

    f: TextIO
    with open(rpt_location) as f:
        assert f.read() == rpt_content


def test_display_colors_match_the_status(
    mock_Mutant: MutantReport, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Each status has its own colored section, and a status without mutants has none."""
    monkeypatch.delenv("NO_COLOR", raising=False)
    monkeypatch.setattr(sys.stdout, "isatty", lambda: True)
    codes: dict[str, int] = {
        "SURVIVED": 0,
        "DETECTED": 1,
        "ERROR": 4,
        "TIMEOUT": TIMEOUT_RETURN_CODE,
        "UNKNOWN": 3,
    }
    fields: dict[str, str] = {"SURVIVED": "survived", "DETECTED": "detected", "TIMEOUT": "timedout"}
    colors: dict[str, str] = {"SURVIVED": "red", "DETECTED": "green", "TIMEOUT": "yellow"}

    status: str
    code: int
    for status, code in codes.items():
        _: str
        display: DisplayResults
        _, display = analyze_mutant_trials([MutantTrialResult(mock_Mutant, return_code=code)])
        section: str = build_report_section(status, [mock_Mutant], show_source=status == "SURVIVED")

        other: str
        field: str
        for other, field in fields.items():
            expected: str = colorize_output(section, colors[other]) if other == status else ""
            assert getattr(display, field) == expected


def test_flaky_detections_have_their_own_section(mock_Mutant: MutantReport) -> None:
    trials: list[MutantTrialResult] = [
        MutantTrialResult(mock_Mutant, 1, ("t::a",), flaky=True),
        MutantTrialResult(mock_Mutant._replace(src_file=Path("other.py")), 0),
    ]
    report: str
    display: DisplayResults
    report, display = analyze_mutant_trials(trials)
    assert " - FLAKY: 1" in report
    assert "DETECTED" not in report
    assert "SURVIVED" not in display.flaky
    assert "FLAKY\n-----" in display.flaky
    assert "detected by t::a" in display.flaky


def test_survivors_of_a_line_are_grouped(tmp_path: Path) -> None:
    source: Path = tmp_path / "source.py"
    source.write_text("x = a + b\ny = 1\n", encoding="utf-8")
    location: LocIndex = LocIndex("BinOp", 1, 4, ast.Add, 1, 9)
    mutants: list[MutantReport] = [
        MutantReport(source, location, operation) for operation in [ast.Sub, ast.Mult]
    ]

    report: str = build_report_section("SURVIVED", mutants, show_source=True)

    assert report.endswith(
        f" - {source}: line 1\n       x = a + b\n"
        "   - (c: 4-9) mutation from + to -: x = a - b\n"
        "   - (c: 4-9) mutation from + to *: x = a * b"
    )


def test_survivors_without_source(tmp_path: Path) -> None:
    source: Path = tmp_path / "gone.py"
    mutant: MutantReport = MutantReport(source, LocIndex("BinOp", 1, 4, ast.Add, 1, 9), ast.Sub)

    report: str = build_report_section("SURVIVED", [mutant], show_source=True)

    assert report.endswith(f" - {source}: line 1\n   - (c: 4-9) mutation from + to -")


def test_end_column_is_left_out_for_an_operation_on_several_lines(tmp_path: Path) -> None:
    source: Path = tmp_path / "source.py"
    source.write_text("x = (a +\n     b)\n", encoding="utf-8")
    mutant: MutantReport = MutantReport(source, LocIndex("BinOp", 1, 5, ast.Add, 2, 6), ast.Sub)

    report: str = build_report_section("SURVIVED", [mutant], show_source=True)

    assert report.endswith("   - (c: 5) mutation from + to -: a - b")
