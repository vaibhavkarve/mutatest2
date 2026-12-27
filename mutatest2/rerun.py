"""Run again only the mutants that survived, as a JSON report of an earlier run lists them.

The code may have changed since. A mutant is found again if the operation is still at the same place
with the same line, or else if exactly one line of the file is the same and has it at the same place
in the line. Otherwise it is reported as not found.
"""

import functools
import importlib.util
import json
import logging
from collections.abc import Sequence
from pathlib import Path
from typing import Any, NamedTuple

from mutatest2.api import GenomeGroup, GenomeGroupTarget
from mutatest2.report import original_code
from mutatest2.transformers import LocIndex, as_code, get_mutations_for_target

LOGGER: logging.Logger = logging.getLogger(__name__)


class SavedMutant(NamedTuple):
    """A mutant as a JSON report describes it."""

    file: str
    line: int
    column: int
    end_line: int | None
    end_column: int | None
    original: str
    mutation: str
    source: str | None  # The line, which reports of older versions don't have.

    def describe(self) -> str:
        """Write the mutant as the text report does."""
        return (
            f"{self.file}: (l: {self.line}, c: {self.column}) - mutation from "
            f"{self.original} to {self.mutation}"
        )


class Report(NamedTuple):
    """What a run takes from an earlier report."""

    source: str | None  # The source location of the earlier run.
    survivors: list[SavedMutant]


def read_report(path: Path) -> Report:
    """Read the survivors of a JSON report.

    Nothing else is taken from the file. In particular, the test command is not.

    Args:
        path: the report

    Returns:
        The source location and the survivors

    Raises:
        ValueError: if the file is not a JSON report of mutatest2.
        OSError: if the file can't be read.
    """
    try:
        data: dict[str, Any] = dict(json.loads(path.read_text(encoding="utf-8")))
        survivors: list[SavedMutant] = [
            SavedMutant(
                file=str(result["file"]),
                line=int(result["line"]),
                column=int(result["column"]),
                end_line=result["end_line"],
                end_column=result["end_column"],
                original=str(result["original"]),
                mutation=str(result["mutation"]),
                source=result.get("source"),
            )
            for result in data["results"]
            if result["status"] == "SURVIVED"
        ]
    except (KeyError, TypeError, ValueError) as error:
        raise ValueError(f"{path} is not a JSON report of mutatest2.") from error
    return Report(data.get("source"), survivors)


def indented_column(line: str, column: int) -> int:
    """Count the column of a place from the end of the indentation of its line."""
    return column - (len(line) - len(line.lstrip()))


def matching_location(
    saved: SavedMutant, candidates: Sequence[LocIndex], lines: Sequence[str]
) -> LocIndex | None:
    """Find where a saved mutant is now.

    Args:
        saved: the mutant
        candidates: the locations of its file with the same operation
        lines: the lines of the file

    Returns:
        The location, or None if it is not certain where it is
    """

    def text(location: LocIndex) -> str:
        """Get the line of a location."""
        return lines[location.lineno - 1].rstrip() if location.lineno <= len(lines) else ""

    place: tuple[int, int, int | None, int | None] = (
        saved.line,
        saved.column,
        saved.end_line,
        saved.end_column,
    )
    location: LocIndex
    for location in candidates:
        found: tuple[int, int, int | None, int | None] = (
            location.lineno,
            location.col_offset,
            location.end_lineno,
            location.end_col_offset,
        )
        if found == place and (saved.source is None or text(location) == saved.source):
            return location

    if saved.source is None:
        return None
    moved: list[LocIndex] = [
        location
        for location in candidates
        if text(location).strip() == saved.source.strip()
        and indented_column(text(location), location.col_offset)
        == indented_column(saved.source, saved.column)
    ]
    return moved[0] if len(moved) == 1 else None


def find_mutants(
    survivors: Sequence[SavedMutant], not_found: list[str], genomes: GenomeGroup
) -> dict[GenomeGroupTarget, set[Any]]:
    """Find the saved mutants in the code as it is now.

    Args:
        survivors: the mutants to find
        not_found: a list that gets a description of each mutant that is not found
        genomes: the source files

    Returns:
        The mutations to try, by location
    """
    paths: dict[Path, Path] = {path.resolve(): path for path in genomes}

    @functools.cache
    def targets(path: Path) -> list[LocIndex]:
        """Get the locations of a file."""
        return sorted(genomes[path].targets, key=str)

    chosen: dict[GenomeGroupTarget, set[Any]] = {}
    saved: SavedMutant
    for saved in survivors:
        path: Path | None = paths.get(Path(saved.file).resolve())
        location: LocIndex | None = None
        mutations: dict[LocIndex, Any] = {}
        if path is not None:
            candidate: LocIndex
            mutation: Any
            for candidate in targets(path):
                if original_code(candidate) != saved.original:
                    continue
                for mutation in get_mutations_for_target(candidate):
                    if as_code(mutation) == saved.mutation:
                        mutations[candidate] = mutation
            lines: list[str] = importlib.util.decode_source(path.read_bytes()).split("\n")
            location = matching_location(saved, list(mutations), lines)
        if path is None or location is None:
            not_found.append(saved.describe())
            LOGGER.warning("Not found, so not run again: %s", saved.describe())
            continue
        chosen.setdefault(GenomeGroupTarget(path, location), set()).add(mutations[location])
    return chosen
