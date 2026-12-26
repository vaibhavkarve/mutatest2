"""Functions used to aggregate and produce the final RST reports seen on the CLI."""

import json
import linecache
import logging
from collections import Counter
from collections.abc import Mapping
from datetime import UTC, datetime
from operator import attrgetter
from pathlib import Path
from typing import Any, NamedTuple, TextIO

from mutatest2 import run
from mutatest2.run import MutantReport, MutantTrialResult, ResultsSummary
from mutatest2.transformers import CATEGORIES, LocIndex, as_code

LOGGER: logging.Logger = logging.getLogger(__name__)


class ReportedMutants(NamedTuple):
    """Container for reported mutants to pair status with the list of mutants."""

    status: str
    mutants: list[MutantReport]


class DisplayResults(NamedTuple):
    """Results to display on the CLI with coloring."""

    summary: str
    survived: str
    timedout: str
    detected: str
    tests: str = ""
    flaky: str = ""


def get_reported_results(trial_results: list[MutantTrialResult], status: str) -> ReportedMutants:
    """Utility function to create filtered lists of mutants based on status.

    Args:
        trial_results: list of mutant trial results
        status: the status to filter by

    Returns:
        The reported mutants as a ``ReportedMutants`` container.
    """
    mutants: list[MutantReport] = [t.mutant for t in trial_results if t.status == status]
    return ReportedMutants(status, mutants)


def get_status_summary(trial_results: list[MutantTrialResult]) -> dict[str, str | int]:
    """Create a status summary dictionary for later formatting.

    Args:
        trial_results: list of mutant trials

    Returns:
        Dictionary with keys for formatting in the report
    """
    status: dict[str, str | int] = dict(Counter([t.status for t in trial_results]))
    status["TOTAL RUNS"] = len(trial_results)
    status["RUN DATETIME"] = str(datetime.now(tz=UTC))

    return status


def count_detections(trial_results: list[MutantTrialResult]) -> dict[str, int]:
    """Count the mutants that each test detects.

    Args:
        trial_results: list of mutant trials, each of which ran all tests

    Returns:
        The number for each test that ran, also for those that detect none. The tests that detect
        the most mutants come first.
    """
    counts: Counter[str] = Counter(
        name for trial in trial_results if trial.status == "DETECTED" for name in trial.failed_tests
    )
    names: set[str] = {name for trial in trial_results for name in trial.ran_tests}
    return {name: counts[name] for name in sorted(names, key=lambda n: (-counts[n], n))}


def analyze_mutant_trials(
    trial_results: list[MutantTrialResult], count_tests: bool = False
) -> tuple[str, DisplayResults]:
    """Create the analysis text report string for the trials.

    Additionally, return a DisplayResults NamedTuple that includes terminal coloring for the
    output on the terminal.

    It will look like:

    .. code-block::

        Overall mutation trial summary:
        ===============================
        DETECTED: x
        TIMEOUT: w
        SURVIVED: y
        ...

        Breakdown by section:
        =====================

        Section title
        -------------
        source_file.py: (l: 1, c: 10) - mutation from + to -
        source_file.py: (l: 3, c: 10) - mutation from >= to >

    Args:
        trial_results: list of ``MutantTrial`` results
        count_tests: whether to add the number of mutants that each test detects

    Returns:
        Tuple: (text report, ``DisplayResults``)
    """
    status: dict[str, str | int] = get_status_summary(trial_results)

    detected: ReportedMutants = get_reported_results(trial_results, "DETECTED")
    timeouts: ReportedMutants = get_reported_results(trial_results, "TIMEOUT")
    survived: ReportedMutants = get_reported_results(trial_results, "SURVIVED")
    errors: ReportedMutants = get_reported_results(trial_results, "ERROR")
    unknowns: ReportedMutants = get_reported_results(trial_results, "UNKNOWN")
    flaky: ReportedMutants = get_reported_results(trial_results, "FLAKY")

    report_sections: list[str] = []

    # build the summary section
    summary_header: str = "Overall mutation trial summary"
    report_sections.append("\n".join([summary_header, "=" * len(summary_header)]))
    s: str
    n: str | int
    for s, n in status.items():
        report_sections.append(f" - {s}: {n}")
        if s == "DETECTED":
            reasons: Counter[str] = Counter(t.reason for t in trial_results if t.reason)
            report_sections.extend(f"   - {reason}: {k}" for reason, k in sorted(reasons.items()))

    # prepare display of summary results, no color applied
    display_summary: str = "\n".join(report_sections)
    display_survived: str = ""
    display_timedout: str = ""
    display_detected: str = ""
    display_tests: str = ""
    display_flaky: str = ""
    detected_by: dict[MutantReport, str] = {
        t.mutant: t.failed_tests[0]
        for t in trial_results
        if t.status in {"DETECTED", "FLAKY"} and t.failed_tests
    }

    # build the breakout sections for each type
    section_header: str = "Mutations by result status"
    report_sections.append("\n".join(["\n", section_header, "=" * len(section_header)]))
    rpt_results: ReportedMutants
    for rpt_results in [survived, timeouts, detected, flaky, errors, unknowns]:
        if rpt_results.mutants:
            section: str = build_report_section(
                rpt_results.status,
                rpt_results.mutants,
                show_source=rpt_results is survived,
                detected_by=detected_by if rpt_results in [detected, flaky] else None,
            )
            report_sections.append(section)

            if rpt_results.status == "SURVIVED":
                display_survived = run.colorize_output(section, "red")

            if rpt_results.status == "TIMEOUT":
                display_timedout = run.colorize_output(section, "yellow")

            if rpt_results.status == "DETECTED":
                display_detected = run.colorize_output(section, "green")

            if rpt_results.status == "FLAKY":
                display_flaky = run.colorize_output(section, "yellow")

    counts: dict[str, int] = count_detections(trial_results) if count_tests else {}
    if counts:
        title: str = "Mutants that each test detects"
        lines: list[str] = [title, "=" * len(title)]
        lines.extend(f" - {count}: {name}" for name, count in counts.items())
        display_tests = "\n".join(lines)
        report_sections.append(f"\n\n{display_tests}")

    return (
        "\n".join(report_sections),
        DisplayResults(
            summary=display_summary,
            detected=display_detected,
            timedout=display_timedout,
            survived=display_survived,
            tests=display_tests,
            flaky=display_flaky,
        ),
    )


def original_code(location: LocIndex) -> str:
    """Write the operation at a location as it looks in code, before the mutation.

    Args:
        location: the location

    Returns:
        The operation. For an index, only its sign is known.
    """
    signs: dict[Any, str] = {
        "Index_NumPos": "a positive index",
        "Index_NumNeg": "a negative index",
    }
    return signs.get(location.op_type) or as_code(location.op_type)


def build_report_section(
    title: str,
    mutants: list[MutantReport],
    show_source: bool = False,
    detected_by: Mapping[MutantReport, str] | None = None,
) -> str:
    """Build a readable mutation report section from the list of mutants.

    It will look like:

    .. code-block::

        Title
        -----
        source_file.py: (l: 1, c: 10) - mutation from + to -
        source_file.py: (l: 3, c: 10) - mutation from >= to >


    Args:
        title: title for the section.
        mutants: list of mutants for the formatted lines.
        show_source: whether to show the line of the source below each mutant, if it can be read
        detected_by: the first test that failed for each mutant, to show below it

    Returns:
        The report section as a formatted string.
    """
    fmt_list: list[str] = []

    fmt_template: str = (
        " - {src_file}: (l: {lineno}, c: {col_offset}) - mutation from {op_type} to {mutation}"
    )

    # in place sort by source file, then location line then column
    mutant_sort_keys: attrgetter[Any] = attrgetter(
        "src_file.stem", "src_idx.lineno", "src_idx.col_offset"
    )
    mutants.sort(key=mutant_sort_keys)

    mutant: MutantReport
    for mutant in mutants:
        summary: dict[str, str] = {
            "src_file": str(mutant.src_file),
            "lineno": str(mutant.src_idx.lineno),
            "col_offset": str(mutant.src_idx.col_offset),
            "op_type": original_code(mutant.src_idx),
            "mutation": as_code(mutant.mutation),
        }

        fmt_list.append(fmt_template.format_map(summary))
        if show_source:
            line: str = linecache.getline(str(mutant.src_file.resolve()), mutant.src_idx.lineno)
            if line.strip():
                fmt_list.append(f"       {line.strip()}")
        if detected_by and mutant in detected_by:
            fmt_list.append(f"       detected by {detected_by[mutant]}")

    report: str = "\n".join(["\n", title, "-" * len(title)] + [s for s in fmt_list])

    return report


def json_report(
    results_summary: ResultsSummary, details: dict[str, Any], count_tests: bool = False
) -> str:
    """Write the results of the trials as JSON, for other programs to read.

    Args:
        results_summary: the results of the trials
        details: what else to say about the run, such as the source location and the random seed.
            Values that JSON has no type for are written as text.
        count_tests: whether to add ``tests``, with the number of mutants that each test detects

    Returns:
        The JSON text. ``results`` has one entry for each trial, with the file as the text report
        names it, lines counted from 1, columns from 0, the ``category`` that ``--only`` and
        ``--skip`` take, the ``status``, and the ``failed_tests`` if their names are known.
    """
    results: list[dict[str, str | int | list[str] | None]] = []
    trial: MutantTrialResult
    for trial in results_summary.results:
        location: LocIndex = trial.mutant.src_idx
        results.append(
            {
                "file": str(trial.mutant.src_file),
                "line": location.lineno,
                "column": location.col_offset,
                "end_line": location.end_lineno,
                "end_column": location.end_col_offset,
                "category": CATEGORIES.get(location.ast_class, location.ast_class),
                "original": original_code(location),
                "mutation": as_code(trial.mutant.mutation),
                "status": trial.status,
                "reason": trial.reason,
                "failed_tests": list(trial.failed_tests),
            }
        )
    report: dict[str, Any] = {
        **details,
        "locations": {
            "mutated": results_summary.n_locs_mutated,
            "identified": results_summary.n_locs_identified,
            "skipped": results_summary.n_locs_marked,
        },
        "summary": dict(Counter(trial.status for trial in results_summary.results)),
        "results": results,
    }
    if count_tests:
        report["tests"] = count_detections(results_summary.results)
    return json.dumps(report, indent=2, default=str) + "\n"


def write_report(report: str, location: Path) -> None:
    """Write the report to a file.

    If the location does not exist with folders they are created.

    Args:
        report: the string report to write
        location: path location to the file

    Returns:
        None, writes output to location
    """
    if not location.parent.exists():
        LOGGER.info("Creating directory tree for: %s", location.parent.resolve())
        location.parent.mkdir(parents=True, exist_ok=True)

    output_loc: TextIO
    with open(location, "w", encoding="utf-8") as output_loc:
        LOGGER.info("Writing output report to: %s", location.resolve())
        output_loc.write(report)
