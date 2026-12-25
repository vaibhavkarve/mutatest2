"""Tests for the cache module."""

import marshal
import os.path
import py_compile
import subprocess
import sys
from pathlib import Path
from py_compile import PycInvalidationMode
from types import CodeType
from typing import TextIO

import hypothesis.strategies as st
import pytest
from hypothesis import example, given

from mutatest2.cache import (
    check_cache_invalidation_mode,
    create_cache_dirs,
    get_cache_file_loc,
    remove_existing_cache_files,
    write_cache_file,
)

pytestmark: pytest.MarkDecorator = pytest.mark.usefixtures("default_pycache")

####################################################################################################
# UNIT TESTS
####################################################################################################


def test_check_cache_invalidation_mode_error(monkeypatch: pytest.MonkeyPatch) -> None:
    """Ensure OS error is raised when SOURCE_DATE_EPOCH is set."""
    monkeypatch.setenv("SOURCE_DATE_EPOCH", "testvalue")

    with pytest.raises(EnvironmentError):
        check_cache_invalidation_mode()


def test_check_cache_invalidation_mode_ok(monkeypatch: pytest.MonkeyPatch) -> None:
    """Returned value should always ben TIMESTAMP until hashlib support."""
    monkeypatch.delenv("SOURCE_DATE_EPOCH", raising=False)

    mode: PycInvalidationMode = check_cache_invalidation_mode()
    assert mode == PycInvalidationMode.TIMESTAMP


def test_get_cache_file_loc() -> None:
    """Expectation for the pycache results based on system tag."""
    test_file: str = "first.py"
    tag: str = sys.implementation.cache_tag
    expected: Path = Path("__pycache__") / f"{Path(test_file).stem}.{tag}.pyc"
    result: Path = get_cache_file_loc(test_file)

    assert result == expected


def test_get_cache_file_loc_invalid() -> None:
    """Empty string will raise a ValueError."""
    with pytest.raises(ValueError):
        _: Path = get_cache_file_loc(src_file="")


def test_get_cache_file_loc_link_exception(monkeypatch: pytest.MonkeyPatch) -> None:
    """Symlink existing cache files raise FileExistsError."""

    def mock_islink(x: object) -> bool:
        return True

    monkeypatch.setattr(os.path, "islink", mock_islink)

    with pytest.raises(FileExistsError):
        _: Path = get_cache_file_loc("symlink.py")


def test_get_cache_file_loc_not_file(monkeypatch: pytest.MonkeyPatch) -> None:
    """Irregular existing cache files will raise FileExistsError"""

    def mock_exists(x: object) -> bool:
        return True

    def mock_isfile(x: object) -> bool:
        return False

    monkeypatch.setattr(os.path, "exists", mock_exists)
    monkeypatch.setattr(os.path, "isfile", mock_isfile)

    with pytest.raises(FileExistsError):
        _: Path = get_cache_file_loc("nonregularfile.py")


def test_create_cache_dirs(tmp_path: Path) -> None:
    """The __pycache__ directory should only be created once."""
    cache_file: Path = tmp_path / "__pycache__" / "cfile.pyc"

    # first run creates the __pycache__ directory
    create_cache_dirs(cache_file)
    # second run should do nothing since it already exists
    create_cache_dirs(cache_file)

    dir: list[Path] = list(tmp_path.iterdir())
    # only one dirctory created, and should be __pycache__
    assert len(dir) == 1
    assert dir[0].parts[-1] == "__pycache__"


def test_remove_existing_cache_files(tmp_path: Path) -> None:
    """Removing a single existing cache file."""
    test_file: Path = tmp_path / "first.py"

    # structure matches expectation of get_cache_file_loc return
    tag: str = sys.implementation.cache_tag
    test_cache_path: Path = tmp_path / "__pycache__"
    test_cache_file: Path = test_cache_path / f"{Path(test_file).stem}.{tag}.pyc"

    # create the temp dir and tmp cache file
    test_cache_path.mkdir()
    test_cache_file.write_bytes(b"temporary bytes")

    assert test_cache_file.exists()

    remove_existing_cache_files(test_file)

    assert not test_cache_file.exists()


def test_remove_existing_cache_files_from_folder(tmp_path: Path) -> None:
    """Removing multiple cache files based on scanning a directory."""
    # structure matches expectation of get_cache_file_loc return
    tag: str = sys.implementation.cache_tag
    test_cache_path: Path = tmp_path / "__pycache__"
    test_cache_path.mkdir()

    # create multiple test files in the tmp folder
    test_files: list[str] = ["first.py", "second.py", "third.py"]
    test_cache_files: list[Path] = []

    tf: str
    for tf in test_files:
        temp_py: TextIO
        with open(tmp_path / tf, "w") as temp_py:
            temp_py.write("import this")

        test_cache_file: Path = test_cache_path / f"{Path(tf).stem}.{tag}.pyc"
        test_cache_file.write_bytes(b"temporary bytes")
        test_cache_files.append(test_cache_file)

    tcf: Path
    for tcf in test_cache_files:
        assert tcf.exists()

    remove_existing_cache_files(tmp_path)

    for tcf in test_cache_files:
        assert not tcf.exists()


@pytest.mark.parametrize("name", ["notes.txt", "notes.a", "notes.zip"])
def test_remove_existing_cache_files_ignores_other_files(tmp_path: Path, name: str) -> None:
    """Only Python source has a cache file to remove."""
    other: Path = tmp_path / name
    other.touch()
    cache_file: Path = get_cache_file_loc(other)
    create_cache_dirs(cache_file)
    cache_file.touch()

    remove_existing_cache_files(other)

    assert cache_file.exists()


####################################################################################################
# PROPERTY TESTS
####################################################################################################


@given(st.text(alphabet=st.characters(blacklist_categories=("Cs", "Cc", "Po"))))
@example("")
def test_get_cache_file_loc_invariant(s: str) -> None:
    """Property:
    1. Calling cache-file with an empty string raises a value-error.
    2. Returned cache files include __pycache__ as the terminal directory.
    3. Splitting the returned cache-file stem on the system tag yeids the original file stem.
    """
    if len(s) == 0:
        with pytest.raises(ValueError):
            _: Path = get_cache_file_loc(s)

    else:
        result: Path = get_cache_file_loc(s)
        tag: str = sys.implementation.cache_tag

        assert result.parent.parts[-1] == "__pycache__"
        assert result.stem.split(tag)[0] == s


def test_cache_file_has_the_format_of_this_python(tmp_path: Path) -> None:
    """The header is the same as in a file that Python writes, and so is the code."""
    source: Path = tmp_path / "source.py"
    source.write_text("def f(x):\n    return x + 1\n")
    expected: Path = tmp_path / "expected.pyc"
    py_compile.compile(
        str(source), cfile=str(expected), invalidation_mode=PycInvalidationMode.TIMESTAMP
    )

    stats: os.stat_result = source.stat()
    code: CodeType = compile(source.read_text(), str(source), "exec")
    result: Path = tmp_path / "result.pyc"
    write_cache_file(result, code, mtime=stats.st_mtime, size=stats.st_size, mode=0o640)

    assert result.read_bytes()[:16] == expected.read_bytes()[:16]
    assert marshal.loads(result.read_bytes()[16:]) == marshal.loads(expected.read_bytes()[16:])
    assert sorted(tmp_path.iterdir()) == [expected, result, source]
    if os.name == "posix":
        assert result.stat().st_mode & 0o777 == 0o640


def test_python_runs_the_code_in_the_cache_file(tmp_path: Path) -> None:
    """Python takes the cache for up to date, so it runs the code in it and not the source."""
    source: Path = tmp_path / "source.py"
    source.write_text("print('source')\n")
    stats: os.stat_result = source.stat()
    cache_file: Path = get_cache_file_loc(source)
    create_cache_dirs(cache_file)
    code: CodeType = compile("print('cache')", str(source), "exec")
    write_cache_file(cache_file, code, mtime=stats.st_mtime, size=stats.st_size, mode=0o644)

    environment: dict[str, str] = {
        k: v for k, v in os.environ.items() if k != "PYTHONPYCACHEPREFIX"
    }
    result: subprocess.CompletedProcess[bytes] = subprocess.run(
        [sys.executable, "-c", "import source"],
        cwd=tmp_path,
        env=environment,
        capture_output=True,
        check=True,
    )
    assert result.stdout.split() == [b"cache"]


def test_failed_write_leaves_nothing_behind(tmp_path: Path) -> None:
    """A folder is in the way, so the file can't get its final name."""
    cache_file: Path = tmp_path / "source.pyc"
    cache_file.mkdir()
    code: CodeType = compile("", "source.py", "exec")

    with pytest.raises(OSError):
        write_cache_file(cache_file, code, mtime=0, size=0, mode=0o644)

    assert list(tmp_path.iterdir()) == [cache_file]
