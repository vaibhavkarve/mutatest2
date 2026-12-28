"""Tests for saving results and taking them over."""

import ast
import json
from pathlib import Path
from typing import TextIO
from unittest import mock

import pytest

from mutatest2 import resume
from mutatest2.run import STOPPING, MutantReport, MutantTrialResult
from mutatest2.transformers import LocIndex

LOCATION: LocIndex = LocIndex("BinOp", 1, 4, ast.Add, 1, 9)


def result(mutation: type = ast.Sub, code: int = 1) -> MutantTrialResult:
    return MutantTrialResult(MutantReport(Path("source.py"), LOCATION, mutation), code, ("t::a",))


def run(
    saved: resume.SavedResults, trial: mock.Mock, mutation: type = ast.Sub
) -> MutantTrialResult:
    genome: mock.Mock = mock.Mock(source_file=Path("source.py"))
    return saved.keep(trial)(genome, LOCATION, mutation, ["test"], 3.0)


def test_results_are_taken_over_only_with_resume(tmp_path: Path) -> None:
    file: Path = tmp_path / "results.jsonl"
    first: resume.SavedResults = resume.SavedResults("mark", 7, resume=False, file=file)
    assert not file.exists()
    trial: mock.Mock = mock.Mock(return_value=result())
    assert run(first, trial) == result()
    trial.assert_called_once_with(mock.ANY, LOCATION, ast.Sub, ["test"], 3.0)
    assert json.loads(file.read_text().splitlines()[0]) == {"fingerprint": "mark", "seed": 7}

    # A run that was killed while writing.
    lines: TextIO
    with file.open("a") as lines:
        lines.write('{"trial": ')

    again: resume.SavedResults = resume.SavedResults("mark", None, resume=True, file=file)
    assert again.seed == 7
    unused: mock.Mock = mock.Mock()
    assert run(again, unused) == result()
    unused.assert_not_called()
    other: mock.Mock = mock.Mock(return_value=result(ast.Mult, 0))
    assert run(again, other, ast.Mult) == result(ast.Mult, 0)
    other.assert_called_once()
    assert len(file.read_text().splitlines()) == 3

    # Without --resume, the trials run again, and the saved results stay.
    plain: resume.SavedResults = resume.SavedResults("mark", None, resume=False, file=file)
    repeated: mock.Mock = mock.Mock(return_value=result(code=0))
    assert run(plain, repeated).return_code == 0
    repeated.assert_called_once()
    assert len(file.read_text().splitlines()) == 4
    # The newest result of a trial counts.
    last: resume.SavedResults = resume.SavedResults("mark", 8, resume=True, file=file)
    assert last.seed == 8
    assert run(last, mock.Mock()).return_code == 0

    last.remove()
    last.remove()
    assert not file.exists()


@pytest.mark.parametrize("resume_run", [True, False])
def test_results_of_other_code_are_replaced(
    resume_run: bool, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    file: Path = tmp_path / "results.jsonl"
    run(resume.SavedResults("old", 7, resume=False, file=file), mock.Mock(return_value=result()))

    saved: resume.SavedResults = resume.SavedResults("new", None, resume=resume_run, file=file)
    assert saved.results == {}
    assert saved.seed != 7
    assert ("have changed" in caplog.text) == resume_run
    run(saved, mock.Mock(return_value=result()))
    lines: list[str] = file.read_text().splitlines()
    assert json.loads(lines[0]) == {"fingerprint": "new", "seed": saved.seed}
    assert len(lines) == 2


@pytest.mark.parametrize(
    "resume_run, message",
    [(True, "there is no file"), (False, "")],
)
def test_nothing_saved_yet(
    resume_run: bool, message: str, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    saved: resume.SavedResults = resume.SavedResults(
        "mark", 0, resume=resume_run, file=tmp_path / "results.jsonl"
    )
    assert saved.seed == 0
    assert message in caplog.text
    assert bool(caplog.text) == resume_run


def test_a_stopped_trial_is_not_saved(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    saved: resume.SavedResults = resume.SavedResults(
        "mark", 0, resume=False, file=tmp_path / "results.jsonl"
    )
    monkeypatch.setattr(STOPPING, "_leave", lambda: None)
    run(saved, mock.Mock(return_value=result(code=-9)))
    assert not saved.file.exists()


def test_fingerprint_changes_with_code_and_options(tmp_path: Path) -> None:
    (tmp_path / "source.py").write_text("a = 1\n")
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "test_a.py").write_text("")
    name: str
    for name in [".venv", "venv", "__pycache__", "node_modules"]:
        (tmp_path / name).mkdir()
        (tmp_path / name / "other.py").write_text("")
    (tmp_path / "venv" / "pyvenv.cfg").write_text("")
    (tmp_path / "notes.txt").write_text("")
    assert [f.relative_to(tmp_path).as_posix() for f in resume.project_files(tmp_path)] == [
        "source.py",
        "tests/test_a.py",
    ]
    assert list(resume.project_files(tmp_path / "source.py")) == [tmp_path / "source.py"]

    def mark(options: str = "pytest") -> str:
        return resume.fingerprint([tmp_path, tmp_path / "source.py"], {"testcmds": options})

    first: str = mark()
    (tmp_path / "notes.txt").write_text("changed")
    assert mark() == first
    assert mark("pytest -x") != first
    (tmp_path / "tests" / "test_a.py").write_text("assert True\n")
    assert mark() != first
    changed: str = mark()
    (tmp_path / "pytest.ini").write_text("[pytest]\n")
    assert mark() != changed


def test_every_result_of_a_run_is_kept(tmp_path: Path) -> None:
    file: Path = tmp_path / "results.jsonl"
    first: resume.SavedResults = resume.SavedResults("mark", None, False, file)
    first.save("a", result())
    first.save("b", result())

    again: resume.SavedResults = resume.SavedResults("mark", None, True, file)

    assert isinstance(first.seed, int)
    assert again.seed == first.seed
    assert set(again.results) == {"a", "b"}


def test_fingerprint_does_not_depend_on_the_order_of_the_options(tmp_path: Path) -> None:
    assert resume.fingerprint([], {"a": 1, "b": 2}) == resume.fingerprint([], {"b": 2, "a": 1})
