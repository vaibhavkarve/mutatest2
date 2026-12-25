import shutil
import subprocess
from pathlib import Path
from typing import Final

import pytest

import mutatest2

HERE: Final[Path] = Path(mutatest2.__file__).parent / "tests"


def test_all_op_types(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Test all operation types.

    This test ensures KeyError does not occur when accessing mutations by type.
    The test command only imports the file, so all mutations will survive, but this is designed to
    ensure the cached mutations happen as intended, not for pytest assessment.
    """
    shutil.copy(HERE / "all_op_types.py", tmp_path)
    monkeypatch.chdir(tmp_path)

    cmds: list[str] = [
        "mutatest2",
        "-s",
        "all_op_types.py",
        "-t",
        "python -c 'import all_op_types'",
        "-n",
        "500",
        "-m",
        "f",
    ]
    subprocess.run(cmds, capture_output=False, check=True)
