"""A pytest plugin that runs only the tests that are named in a file.

``mutatest2 --select`` loads this in the test command. It must not import anything outside of the
standard library, because it is loaded in every trial.
"""

import json
import os
from pathlib import Path
from typing import Any, Final

# The environment variable with the path of the file.
FILE: Final[str] = "MUTATEST2_TESTS_FILE"


def pytest_collection_modifyitems(config: Any, items: list[Any]) -> None:
    """Leave out all other tests. If none of the named tests is there, leave out nothing.

    Args:
        config: the configuration of pytest
        items: the tests that pytest found, which are changed in place

    Returns:
        None
    """
    path: str | None = os.environ.get(FILE)
    if not path:
        return

    names: set[str] = set(json.loads(Path(path).read_text(encoding="utf-8")))
    selected: list[Any] = [item for item in items if item.nodeid in names]
    if selected:
        config.hook.pytest_deselected(items=[item for item in items if item.nodeid not in names])
        items[:] = selected
