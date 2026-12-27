"""Write the README badges of the mutation metrics from a JSON report of mutatest2.

Each badge is a file in the format of the endpoint badges of shields.io::

    python scripts/mutation_badges.py report.json badges/

The report must be one of a full run, because a badge can't say that its number is an estimate.
"""

import argparse
import json
import math
from pathlib import Path
from typing import Any


def color(share: float) -> str:
    """Choose the color of a badge.

    Args:
        share: the percentage on the badge

    Returns:
        A color that shields.io knows
    """
    if share >= 90:
        return "brightgreen"
    if share >= 75:
        return "green"
    if share >= 60:
        return "yellow"
    return "orange"


def badges(metrics: dict[str, Any], version: str) -> dict[str, dict[str, Any]]:
    """Make the badges of the mutation metrics.

    Args:
        metrics: the ``metrics`` of a JSON report
        version: the version of mutatest2 that was measured

    Returns:
        The content of each badge, by the name of its file

    Raises:
        ValueError: if the figures are not those of a full run.
    """
    if metrics["estimate"] or metrics["mutation_coverage"] is None:
        raise ValueError("The badges need the report of a full run, with -n all.")

    figures: dict[str, tuple[str, float]] = {
        "mutation-coverage.json": ("mutation coverage", metrics["mutation_coverage"]),
        "locations-checked.json": ("locations checked", metrics["locations_checked"]),
    }
    return {
        name: {
            "schemaVersion": 1,
            "label": label,
            # Rounded down, as in the reports of mutatest2.
            "message": f"{math.floor(round(share, 6))}% at {version}",
            "color": color(share),
        }
        for name, (label, share) in figures.items()
    }


def main(arguments: list[str] | None = None) -> None:
    """Write the badge files.

    Args:
        arguments: the command line arguments, or None for those of this process

    Returns:
        None
    """
    parser: argparse.ArgumentParser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("report", type=Path, help="a JSON report of mutatest2")
    parser.add_argument("folder", type=Path, help="where to write the badges")
    args: argparse.Namespace = parser.parse_args(arguments)

    # mutatest2 measures itself here, so the version that ran is the version that was measured.
    report: dict[str, Any] = json.loads(args.report.read_text(encoding="utf-8"))
    args.folder.mkdir(parents=True, exist_ok=True)
    name: str
    badge: dict[str, Any]
    for name, badge in badges(report["metrics"], report["version"]).items():
        (args.folder / name).write_text(json.dumps(badge) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
