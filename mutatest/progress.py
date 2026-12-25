"""Progress bar for the mutation trials."""

import contextlib
import logging
import threading
from collections.abc import Generator
from typing import TYPE_CHECKING, Any, ClassVar, TypeAlias

from tqdm import tqdm
from tqdm.contrib.logging import logging_redirect_tqdm

# The real class can't take a type argument, only its type stub can.
if TYPE_CHECKING:
    BaseBar: TypeAlias = tqdm[Any]
else:
    BaseBar: TypeAlias = tqdm


class ProgressBar(BaseBar):
    """A progress bar that can't make a run hang when the run is stopped.

    By default tqdm starts a thread that refreshes the bar, and shares a lock with other processes.
    A signal at the wrong moment could leave that lock taken. The bar changes once per location, so
    it needs neither.
    """

    monitor_interval: ClassVar[int] = 0
    _lock: ClassVar[Any] = threading.RLock()


@contextlib.contextmanager
def progress_bar(total: int, show: bool) -> Generator[ProgressBar, None, None]:
    """Show a progress bar below the log messages, until the end of the block.

    The bar goes to stderr, so it isn't part of a log that is saved from stdout. There is none if
    stderr is not a terminal, as in continuous integration.

    Args:
        total: the number of locations
        show: whether to show the bar at all

    Yields:
        The bar. Call its ``update`` method for each location that is finished.
    """
    bar: ProgressBar
    with ProgressBar(
        total=total,
        desc="Mutating",
        unit="location",
        dynamic_ncols=True,
        disable=None if show else True,
    ) as bar:
        # Otherwise a log message would end up in the middle of the bar.
        with (
            contextlib.nullcontext()
            if bar.disable
            else logging_redirect_tqdm([logging.root], tqdm_class=ProgressBar)
        ):
            yield bar
