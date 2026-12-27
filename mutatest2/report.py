"""Functions used to aggregate and produce the final RST reports seen on the CLI."""

import contextlib
import itertools
import json
import linecache
import logging
from collections import Counter
from collections.abc import Iterator, Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, NamedTuple, TextIO

from mutatest2 import run
from mutatest2.run import MutantReport, MutantTrialResult, ResultsSummary
from mutatest2.transformers import CATEGORIES, LocIndex, as_code, mutated_line, original_code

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
    memory: str = ""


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
            confirmed: int = sum(t.by_confirm and t.status == "DETECTED" for t in trial_results)
            if confirmed:
                report_sections.append(f"   - only by --confirm-cmd: {confirmed}")

    # prepare display of summary results, no color applied
    display_summary: str = "\n".join(report_sections)
    display_tests: str = ""
    detected_by: dict[MutantReport, str] = {
        t.mutant: t.failed_tests[0]
        for t in trial_results
        if t.status in {"DETECTED", "FLAKY"} and t.failed_tests
    }

    # build the breakout sections for each type
    section_header: str = "Mutations by result status"
    report_sections.append("\n".join(["\n", section_header, "=" * len(section_header)]))
    colored: dict[str, str] = {}
    name: str
    style: run.StatusStyle
    for name, style in run.STATUSES.items():
        results: ReportedMutants = get_reported_results(trial_results, name)
        if results.mutants:
            section: str = build_report_section(
                name,
                results.mutants,
                show_source=name == "SURVIVED",
                detected_by=detected_by if name in {"DETECTED", "FLAKY"} else None,
            )
            report_sections.append(section)
            colored[name] = run.colorize_output(section, style.color)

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
            detected=colored.get("DETECTED", ""),
            timedout=colored.get("TIMEOUT", ""),
            survived=colored.get("SURVIVED", ""),
            tests=display_tests,
            flaky=colored.get("FLAKY", ""),
            memory=colored.get("MEMORY", ""),
        ),
    )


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

    With ``show_source``, each line of the source is listed once, with its mutants below it:

    .. code-block::

        Title
        -----
        source_file.py: line 3
              if a >= b:
          - (c: 7-13) mutation from >= to >: if a > b:

    Args:
        title: title for the section.
        mutants: list of mutants for the formatted lines.
        show_source: whether to group the mutants by line and show the code
        detected_by: the first test that failed for each mutant, to show below it

    Returns:
        The report section as a formatted string.
    """

    # in place sort by source file, then location line then column
    def mutant_sort_keys(m: MutantReport) -> tuple[str, str, int, int]:
        return (
            m.src_file.stem,
            str(m.src_file),
            m.src_idx.lineno,
            m.src_idx.col_offset,
        )

    mutants.sort(key=mutant_sort_keys)

    fmt_list: list[str] = []
    mutant: MutantReport
    if show_source:
        fmt_list = lines_by_source_line(mutants)
    else:
        for mutant in mutants:
            fmt_list.append(
                f" - {mutant.src_file}: (l: {mutant.src_idx.lineno}, "
                f"c: {mutant.src_idx.col_offset}) - mutation from "
                f"{original_code(mutant.src_idx)} to {as_code(mutant.mutation)}"
            )
            if detected_by and mutant in detected_by:
                fmt_list.append(f"       detected by {detected_by[mutant]}")

    return "\n".join(["\n", title, "-" * len(title), *fmt_list])


def lines_by_source_line(mutants: list[MutantReport]) -> list[str]:
    """List each source line once, with the mutants of the line below it.

    Args:
        mutants: the mutants, sorted by file and line

    Returns:
        The lines of the report. Code is left out if the file can't be read.
    """
    result: list[str] = []
    key: tuple[Path, int]
    group: Iterator[MutantReport]
    for key, group in itertools.groupby(mutants, key=lambda m: (m.src_file, m.src_idx.lineno)):
        path: Path
        lineno: int
        path, lineno = key
        result.append(f" - {path}: line {lineno}")
        line: str = linecache.getline(str(path.resolve()), lineno).strip()
        if line:
            result.append(f"       {line}")

        mutant: MutantReport
        for mutant in group:
            location: LocIndex = mutant.src_idx
            end: str = ""
            if location.end_lineno == lineno and location.end_col_offset is not None:
                end = f"-{location.end_col_offset}"
            entry: str = (
                f"   - (c: {location.col_offset}{end}) mutation from "
                f"{original_code(location)} to {as_code(mutant.mutation)}"
            )
            code: str | None = None
            with contextlib.suppress(OSError, SyntaxError, ValueError):
                code = mutated_line(path.read_bytes(), location, mutant.mutation)
            result.append(f"{entry}: {code}" if code else entry)
    return result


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
        ``--skip`` take, the ``source`` line, the ``status``, and the ``failed_tests`` if their
        names are known.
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
                "source": linecache.getline(
                    str(trial.mutant.src_file.resolve()), location.lineno
                ).rstrip(),
                "status": trial.status,
                "reason": trial.reason,
                "failed_tests": list(trial.failed_tests),
            }
        )
        if trial.by_confirm:
            results[-1]["only_by_confirm_cmd"] = True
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
