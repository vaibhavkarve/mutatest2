"""Compare two pytest-benchmark JSON files and print the result as a Markdown table.

``just bench-compare`` times both sides and calls this script. It compares the fastest round of
each benchmark, which other work on the machine affects the least.
"""

import argparse
import json
from pathlib import Path
from typing import Final

# A smaller change than this is treated as noise.
THRESHOLD: Final[float] = 0.2


def fastest_rounds(path: Path) -> dict[str, float]:
    """Read the fastest time of each benchmark, in seconds.

    Args:
        path: a file written by ``pytest --benchmark-json``

    Returns:
        The time for the name of each benchmark, or nothing if the file does not exist
    """
    if not path.exists():
        return {}
    return {b["name"]: b["stats"]["min"] for b in json.loads(path.read_text())["benchmarks"]}


def row(name: str, base: float | None, head: float | None) -> str:
    """Write one line of the table.

    Args:
        name: the name of the benchmark
        base: its time before the change, or None if it is new
        head: its time after the change, or None if it is gone

    Returns:
        A line of a Markdown table, with times in milliseconds
    """
    before: str = "new" if base is None else f"{base * 1000:.3g}"
    after: str = "removed" if head is None else f"{head * 1000:.3g}"
    ratio: str = ""
    verdict: str = ""
    if base is not None and head is not None:
        ratio = f"{head / base:.2f}x"
        if head > base * (1 + THRESHOLD):
            verdict = "slower"
        elif base > head * (1 + THRESHOLD):
            verdict = "faster"
    return f"| `{name}` | {before} | {after} | {ratio} | {verdict} |"


def main() -> None:
    """Read both files and print the table."""
    parser: argparse.ArgumentParser = argparse.ArgumentParser(
        description="Compare two pytest-benchmark JSON files."
    )
    parser.add_argument("base", type=Path, help="times before the change")
    parser.add_argument("head", type=Path, help="times after the change")
    args: argparse.Namespace = parser.parse_args()

    base: dict[str, float] = fastest_rounds(args.base)
    head: dict[str, float] = fastest_rounds(args.head)
    print("| Benchmark | Before, ms | After, ms | After / before | |")
    print("| --- | ---: | ---: | ---: | --- |")
    name: str
    for name in dict.fromkeys([*base, *head]):
        print(row(name, base.get(name), head.get(name)))


if __name__ == "__main__":
    main()
