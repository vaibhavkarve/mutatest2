"""Save each result as soon as it is known, so that a run that was stopped can go on.

The results go to the file ``RESULTS_FILE``, which is removed at the end of a run. Each line is one
JSON value: first a description of the run, then one trial each. ``--resume`` takes the results from
the file instead of running their trials again. They are only valid for the same code and options,
so the file starts with a fingerprint of these.
"""

import functools
import hashlib
import json
import logging
import os
import random
import threading
from collections.abc import Callable, Generator, Mapping
from pathlib import Path
from typing import Any, Final, TextIO

from mutatest2.api import Genome
from mutatest2.run import STOPPING, MutantReport, MutantTrialResult
from mutatest2.transformers import LocIndex

LOGGER: logging.Logger = logging.getLogger(__name__)

RESULTS_FILE: Final[Path] = Path(".mutatest2_results.jsonl")

# Besides Python files, these can change how the tests run.
SETTINGS: Final[frozenset[str]] = frozenset(
    {"pyproject.toml", "setup.cfg", "tox.ini", "pytest.ini"}
)


def project_files(folder: Path) -> Generator[Path, None, None]:
    """Find the files whose content the results depend on.

    Hidden folders, virtual environments and ``node_modules`` are left out.

    Args:
        folder: the folder to search, or a single file

    Yields:
        The Python files and the files with settings, in a fixed order
    """
    if folder.is_file():
        yield folder
        return
    root: str
    folders: list[str]
    files: list[str]
    for root, folders, files in os.walk(folder):
        folders[:] = sorted(
            name
            for name in folders
            if not name.startswith(".")
            and name not in {"__pycache__", "node_modules"}
            and not Path(root, name, "pyvenv.cfg").exists()
        )
        name: str
        for name in sorted(files):
            if name.endswith(".py") or name in SETTINGS:
                yield Path(root, name)


def fingerprint(folders: list[Path], options: Mapping[str, object]) -> str:
    """Summarize the code and the options of a run in a short text.

    Args:
        folders: the folders or files of the code and the tests
        options: everything else that the result of a trial depends on

    Returns:
        A text that changes if a file or an option changes
    """
    digest: Any = hashlib.sha256(json.dumps(options, sort_keys=True, default=str).encode())
    file: Path
    for file in dict.fromkeys(f.resolve() for folder in folders for f in project_files(folder)):
        content: str = hashlib.sha256(file.read_bytes()).hexdigest()
        digest.update(f"{file}\0{content}\0".encode())
    return str(digest.hexdigest())


def trial_key(source: Path, location: LocIndex, mutation: Any) -> str:
    """Name a trial, the same way in every run.

    Args:
        source: the source file
        location: the location in the file
        mutation: the mutation

    Returns:
        The name
    """
    return json.dumps([str(source), *map(repr, location), repr(mutation)])


class SavedResults:
    """The results of one run, in memory and in a file."""

    def __init__(
        self, mark: str, seed: int | None, resume: bool, file: Path = RESULTS_FILE
    ) -> None:
        """Read the results that an earlier run has left, if they are still valid.

        Args:
            mark: the fingerprint of this run
            seed: the random seed that the user gave, if any
            resume: whether to take the earlier results instead of running their trials
            file: where the results are
        """
        self.file: Path = file
        self.results: dict[str, dict[str, Any]] = {}
        self._lock: threading.Lock = threading.Lock()
        # Whether the file has the results of the same code and options, so that we add to it.
        self._add: bool = False

        lines: list[str] = []
        if file.exists():
            # A run that was killed can leave half a line at the end.
            lines = file.read_text(encoding="utf-8").split("\n")[:-1]
        header: dict[str, Any] = json.loads(lines[0]) if lines else {}
        self._add = header.get("fingerprint") == mark

        if resume and self._add:
            records: list[dict[str, Any]] = [json.loads(line) for line in lines[1:]]
            self.results = {record["trial"]: record for record in records}
            seed = int(header["seed"]) if seed is None else seed
            LOGGER.info("Resuming with %s results from %s.", len(self.results), file)
        elif resume:
            LOGGER.warning(
                "There are no results to resume: %s",
                "the code, the tests or the options have changed."
                if lines
                else f"there is no file {file}.",
            )
        elif self._add:
            LOGGER.warning(
                "%s has results of a run that was stopped. --resume would take them over.", file
            )

        # Without a seed, another run couldn't draw the same sample.
        self.seed: int = random.randrange(2**32) if seed is None else seed
        self._header: str = json.dumps({"fingerprint": mark, "seed": self.seed})
        if self._add:
            # Cut off the half line, so that the next one starts on its own.
            file.write_text("".join(f"{line}\n" for line in lines), encoding="utf-8")

    def keep(
        self, trial_runner: Callable[..., MutantTrialResult]
    ) -> Callable[..., MutantTrialResult]:
        """Make a trial runner that saves the results, and takes those that are saved.

        Args:
            trial_runner: the function that runs one trial

        Returns:
            A function that is called like the trial runner
        """
        return functools.partial(self._trial, trial_runner)

    def _trial(
        self,
        trial_runner: Callable[..., MutantTrialResult],
        genome: Genome,
        target_idx: LocIndex,
        mutation_op: Any,
        *args: Any,
    ) -> MutantTrialResult:
        """Run a trial, unless its result is saved."""
        source: Path = Path(str(genome.source_file))
        key: str = trial_key(source, target_idx, mutation_op)
        saved: dict[str, Any] | None = self.results.get(key)
        if saved is not None:
            return MutantTrialResult(
                MutantReport(source, target_idx, mutation_op),
                saved["return_code"],
                tuple(saved["failed_tests"]),
                tuple(saved["ran_tests"]),
                saved["flaky"],
            )

        result: MutantTrialResult = trial_runner(genome, target_idx, mutation_op, *args)
        # A request to stop ends the test command, which then looks like a crash.
        if not STOPPING.requested:
            self.save(key, result)
        return result

    def save(self, key: str, result: MutantTrialResult) -> None:
        """Add a result to the file.

        Args:
            key: the name of the trial
            result: its result

        Returns:
            None
        """
        record: str = json.dumps(
            {
                "trial": key,
                "return_code": result.return_code,
                "failed_tests": result.failed_tests,
                "ran_tests": result.ran_tests,
                "flaky": result.flaky,
            }
        )
        lines: TextIO
        with self._lock:
            with open(self.file, "a" if self._add else "w", encoding="utf-8") as lines:
                if not self._add:
                    lines.write(f"{self._header}\n")
                    self._add = True
                lines.write(f"{record}\n")

    def remove(self) -> None:
        """Remove the file, at the end of a run.

        Returns:
            None
        """
        self.file.unlink(missing_ok=True)
