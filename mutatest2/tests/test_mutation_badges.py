"""Tests for the script that writes the badges of the mutation metrics."""

import json
import runpy
from pathlib import Path
from typing import Any, Final

import pytest

SCRIPT: Final[Path] = Path(__file__).parents[2] / "scripts" / "mutation_badges.py"

pytestmark: pytest.MarkDecorator = pytest.mark.skipif(
    not SCRIPT.exists(), reason="The scripts are not in the package."
)


@pytest.mark.parametrize(
    "share, message, color",
    [
        (100, "100%", "brightgreen"),
        (89.9, "89%", "green"),
        (60, "60%", "yellow"),
        (12.5, "12%", "orange"),
    ],
)
def test_badges_of_a_full_run(share: float, message: str, color: str, tmp_path: Path) -> None:
    """Each figure gets a badge, rounded down."""
    report: Path = tmp_path / "report.json"
    metrics: dict[str, Any] = {
        "estimate": False,
        "mutation_coverage": share,
        "locations_checked": 100,
    }
    report.write_text(json.dumps({"metrics": metrics, "version": "7.1.0"}))

    runpy.run_path(str(SCRIPT))["main"]([str(report), str(tmp_path / "badges")])

    badge: dict[str, Any] = json.loads((tmp_path / "badges/mutation-coverage.json").read_text())
    assert (badge["label"], badge["message"], badge["color"]) == (
        "mutation coverage",
        f"{message} at 7.1.0",
        color,
    )
    assert (tmp_path / "badges/locations-checked.json").exists()


@pytest.mark.parametrize("estimate, share", [(True, 50.0), (False, None)])
def test_no_badge_for_an_estimate(estimate: bool, share: float | None) -> None:
    """A badge can't say how sure its number is."""
    metrics: dict[str, Any] = {"estimate": estimate, "mutation_coverage": share}

    with pytest.raises(ValueError, match="full run"):
        runpy.run_path(str(SCRIPT))["badges"](metrics, "7.1.0")
