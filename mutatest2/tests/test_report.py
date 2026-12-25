"""Tests for report formatting."""

from datetime import UTC, datetime
from pathlib import Path
from textwrap import dedent
from typing import TextIO

import pytest
from freezegun import freeze_time

from mutatest2.report import (
    DisplayResults,
    ReportedMutants,
    analyze_mutant_trials,
    build_report_section,
    get_reported_results,
    get_status_summary,
    write_report,
)
from mutatest2.run import TIMEOUT_RETURN_CODE, MutantReport, MutantTrialResult, colorize_output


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
     - src.py: (l: 1, c: 2) - mutation from <class 'ast.Add'> to <class 'ast.Mult'>"""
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
     - src.py: (l: 1, c: 2) - mutation from <class 'ast.Add'> to <class 'ast.Mult'>


    DETECTED
    --------
     - src.py: (l: 1, c: 2) - mutation from <class 'ast.Add'> to <class 'ast.Mult'>"""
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


def test_write_report(tmp_path: Path) -> None:
    """Ensure the writing and recursive folder creation works."""
    rpt_content: str = "test"
    rpt_location: Path = tmp_path / "f1" / "f2" / "f3" / "rpt.rst"
    write_report(rpt_content, rpt_location)

    f: TextIO
    with open(rpt_location) as f:
        assert f.read() == rpt_content


def test_display_colors_match_the_status(mock_Mutant: MutantReport) -> None:
    """Each status has its own colored section, and a status without mutants has none."""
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
        section: str = build_report_section(status, [mock_Mutant])

        other: str
        field: str
        for other, field in fields.items():
            expected: str = colorize_output(section, colors[other]) if other == status else ""
            assert getattr(display, field) == expected
