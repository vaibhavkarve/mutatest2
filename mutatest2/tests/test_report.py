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
from hypothesis import given
from hypothesis import strategies as st

from mutatest2 import run
from mutatest2.report import (
    DisplayResults,
    MutationMetrics,
    ReportedMutants,
    analyze_mutant_trials,
    build_report_section,
    get_reported_results,
    get_status_summary,
    json_report,
    metrics_section,
    mutation_metrics,
    original_code,
    whole_percent,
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


def summary_of(statuses: list[list[int]], identified: int, total: int | None) -> ResultsSummary:
    """Make the results of one trial per return code, at one location per list."""
    location: LocIndex = LocIndex("BinOp", 1, 0, ast.Add, 1, 5)
    results: list[MutantTrialResult] = [
        MutantTrialResult(
            MutantReport(Path("a.py"), location._replace(lineno=line), ast.Sub), return_code=code
        )
        for line, codes in enumerate(statuses, start=1)
        for code in codes
    ]
    return ResultsSummary(results, len(statuses), identified, timedelta(), n_locs_total=total)


def test_metrics_of_a_full_run() -> None:
    """Uncovered locations are not detected, timeouts are, and errors are left out."""
    metrics: MutationMetrics | None = mutation_metrics(
        summary_of([[1, 1], [1, 0], [TIMEOUT_RETURN_CODE], [4]], identified=4, total=6)
    )

    assert metrics is not None
    assert (metrics.detected, metrics.survived, metrics.errors, metrics.uncovered) == (2, 1, 1, 2)
    assert metrics.mutation_coverage == pytest.approx(40)
    assert metrics.locations_checked == 100
    assert not metrics.estimate
    assert metrics_section(metrics, ["cp", "bn"]).splitlines()[2:] == [
        " - Mutation coverage: 40% (2 of 5 locations)",
        " - Locations checked: 100% (6 of 6)",
        " - Locations on lines that the tests don't run: 2",
        " - Only counts the categories: bn, cp",
    ]


@pytest.mark.parametrize(
    "spread, line",
    [
        (False, "about 25% (estimate from a sample of 2 locations)"),
        (True, "no estimate from a sample with --spread"),
    ],
)
def test_metrics_of_a_sample(spread: bool, line: str) -> None:
    """The rate of the sample stands for the covered locations."""
    metrics: MutationMetrics | None = mutation_metrics(
        summary_of([[1], [0]], identified=5, total=10), spread
    )

    assert metrics is not None
    assert metrics.locations_checked == 70
    assert f" - Mutation coverage: {line}\n" in metrics_section(metrics)


@pytest.mark.parametrize(
    "statuses, identified, coverage",
    [([], 0, 0), ([[4]], 1, None), ([], 2, None)],
    ids=["nothing is covered", "only errors", "nothing ran"],
)
def test_metrics_without_a_judged_location(
    statuses: list[list[int]], identified: int, coverage: float | None
) -> None:
    """Nothing is guessed."""
    metrics: MutationMetrics | None = mutation_metrics(summary_of(statuses, identified, total=2))

    assert metrics is not None
    assert metrics.mutation_coverage == coverage


@pytest.mark.parametrize("total", [None, 0])
def test_no_metrics_without_a_total(total: int | None) -> None:
    """There are none for chosen mutants, or without locations."""
    assert mutation_metrics(summary_of([], 0, total)) is None


@given(
    statuses=st.lists(st.lists(st.sampled_from([0, 1, 4]), min_size=1, max_size=3), max_size=8),
    uncovered=st.integers(0, 8),
)
def test_metrics_of_a_full_run_count_locations(statuses: list[list[int]], uncovered: int) -> None:
    """After a full run, the figure is the share of detected locations, and never more than 100."""
    total: int = len(statuses) + uncovered
    metrics: MutationMetrics | None = mutation_metrics(summary_of(statuses, len(statuses), total))
    detected: int = sum(set(codes) == {1} for codes in statuses)
    errors: int = sum(0 not in codes and 4 in codes for codes in statuses)

    if metrics is None:
        assert total == 0
    elif len(statuses) > errors:
        assert metrics.mutation_coverage == pytest.approx(100 * detected / (total - errors))


def test_whole_percent_only_says_100_if_nothing_is_missing() -> None:
    """A percentage is rounded down."""
    assert whole_percent(99.99) == "99%"
    assert whole_percent(100 * 7 / 100) == "7%"


def test_metrics_of_a_sample_without_spread_by_default() -> None:
    metrics: MutationMetrics | None = mutation_metrics(summary_of([[1]], identified=3, total=4))

    assert metrics is not None
    assert metrics.mutation_coverage == pytest.approx(75)
    assert metrics.locations_checked == 50


def test_metrics_keep_fractions() -> None:
    metrics: MutationMetrics | None = mutation_metrics(
        summary_of([[1], [4], [0]], identified=4, total=7)
    )

    assert metrics is not None
    assert metrics.mutation_coverage == pytest.approx(100 * 0.5 * (8 / 3) / (3 + 8 / 3))
    assert metrics.locations_checked == pytest.approx(600 / 7)


def test_location_with_every_kind_of_detection_is_detected() -> None:
    codes: list[int] = [1, TIMEOUT_RETURN_CODE, run.MEMORY_RETURN_CODE]

    metrics: MutationMetrics | None = mutation_metrics(summary_of([codes], 1, total=1))

    assert metrics is not None
    assert metrics.detected == 1
    assert "categories" not in metrics_section(metrics)


def test_report_names_the_test_that_detected_a_mutant(mock_Mutant: MutantReport) -> None:
    other: MutantReport = mock_Mutant._replace(mutation=ast.Pow)

    section: str = build_report_section(
        "DETECTED", [mock_Mutant, other], detected_by={mock_Mutant: "test_a"}
    )

    lines: list[str] = section.splitlines()
    assert lines.count("       detected by test_a") == 1
    assert lines.index("       detected by test_a") == len(lines) - 2


def test_end_column_is_left_out_if_unknown(mock_Mutant: MutantReport) -> None:
    location: LocIndex = mock_Mutant.src_idx._replace(end_col_offset=None)
    mutant: MutantReport = mock_Mutant._replace(src_idx=location)._replace(src_file=Path("gone.py"))
    assert "None" not in build_report_section("SURVIVED", [mutant], show_source=True)


def test_json_report_marks_detections_by_the_second_command(mock_Mutant: MutantReport) -> None:
    result: MutantTrialResult = MutantTrialResult(mock_Mutant, 1)
    confirmed: MutantTrialResult = result._replace(by_confirm=True)
    summary: ResultsSummary = ResultsSummary([result, result, confirmed], 1, 1, timedelta())

    results: list[dict[str, Any]] = json.loads(json_report(summary, {}))["results"]

    assert [r.get("only_by_confirm_cmd") for r in results] == [None, None, True]
