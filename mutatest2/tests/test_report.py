"""Tests for report formatting."""

from datetime import UTC, datetime
from textwrap import dedent

import pytest
from freezegun import freeze_time

from mutatest2.report import (
    analyze_mutant_trials,
    build_report_section,
    get_reported_results,
    get_status_summary,
    write_report,
)
from mutatest2.run import TIMEOUT_RETURN_CODE, MutantTrialResult, colorize_output


@pytest.mark.parametrize("status", ["SURVIVED", "DETECTED", "ERROR", "TIMEOUT", "UNKNOWN"])
def test_get_reported_results(status, mock_trial_results):
    """Ensure status reporting per type returns appropriate lists."""
    reported = get_reported_results(mock_trial_results, status)

    assert reported.status == status
    assert len(reported.mutants) == 1


@freeze_time("2019-01-01")
def test_get_status_summary(mock_trial_results):
    """Test the status summary based on the trial results."""
    expected = {
        "SURVIVED": 1,
        "DETECTED": 1,
        "ERROR": 1,
        "UNKNOWN": 1,
        "TIMEOUT": 1,
        "TOTAL RUNS": 5,
        "RUN DATETIME": str(datetime(2019, 1, 1, tzinfo=UTC)),
    }

    result = get_status_summary(mock_trial_results)
    print(expected)

    assert result == expected


def test_build_report_section(mock_Mutant):
    """Simplified report section formatting for the report."""

    title = "Title"
    mutants = [mock_Mutant]

    report = build_report_section(title, mutants)

    expected = dedent(
        """

    Title
    -----
     - src.py: (l: 1, c: 2) - mutation from <class 'ast.Add'> to <class 'ast.Mult'>"""
    )

    assert report == expected


@freeze_time("2019-01-01")
def test_analyze_mutant_trials(mock_trial_results):
    """Test for the main report summary using the first two entries of mock_trial_results."""
    expected = dedent(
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

    report, _ = analyze_mutant_trials(mock_trial_results[:2])
    assert report == expected


def test_write_report(tmp_path):
    """Ensure the writing and recursive folder creation works."""
    rpt_content = "test"
    rpt_location = tmp_path / "f1" / "f2" / "f3" / "rpt.rst"
    write_report(rpt_content, rpt_location)

    with open(rpt_location) as f:
        assert f.read() == rpt_content


def test_display_colors_match_the_status(mock_Mutant):
    """Each status has its own colored section, and a status without mutants has none."""
    codes = {"SURVIVED": 0, "DETECTED": 1, "ERROR": 2, "TIMEOUT": TIMEOUT_RETURN_CODE, "UNKNOWN": 4}
    fields = {"SURVIVED": "survived", "DETECTED": "detected", "TIMEOUT": "timedout"}
    colors = {"SURVIVED": "red", "DETECTED": "green", "TIMEOUT": "yellow"}

    for status, code in codes.items():
        _, display = analyze_mutant_trials([MutantTrialResult(mock_Mutant, return_code=code)])
        section = build_report_section(status, [mock_Mutant])

        for other, field in fields.items():
            expected = colorize_output(section, colors[other]) if other == status else ""
            assert getattr(display, field) == expected
