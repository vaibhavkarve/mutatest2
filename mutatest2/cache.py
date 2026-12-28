"""Functions that write compiled mutants to cache files, which Python runs in place of the source.

The folder of each trial is set up in ``run.create_mutation_run_trial()``.
"""

import glob
import importlib.util
import logging
import marshal
import os
from pathlib import Path
from py_compile import PycInvalidationMode
from types import CodeType

LOGGER: logging.Logger = logging.getLogger(__name__)


def check_cache_invalidation_mode() -> PycInvalidationMode:
    """Check the invalidation mode for cache files.

    Reference: https://github.com/python/cpython/blob/master/Lib/py_compile.py#L72
    The above reference does both time and hash invalidation.
    This method only supports time invalidation.

    Hash invalidation is a future TODO.

    Returns:
        None

    Raises:
        EnvironmentError: if the SOURCE_DATE_EPOCH environment variable is set.
    """
    if os.environ.get("SOURCE_DATE_EPOCH"):
        raise OSError(
            "SOURCE_DATE_EPOCH set, but only TIMESTAMP cache invalidation is supported. "
            "Clear this environment variable so that timestamp invalidation of the Python "
            "cache can be used to trigger mutations for the testing suite."
        )

    return PycInvalidationMode.TIMESTAMP


def get_cache_file_loc(src_file: str | Path) -> Path:
    """Use importlib to determine the cache file location for the source file.

    Reference: https://github.com/python/cpython/blob/master/Lib/py_compile.py#L130

    Args:
        src_file: source file to determine cache file

    Returns:
        Path to the cache file

    Raises:
        FileExistsError: if the cache-file path is symlink or irregular file
    """
    if not src_file:
        raise ValueError("src_file cannot be an empty string.")

    cache_file: str = importlib.util.cache_from_source(str(src_file))

    if os.path.islink(cache_file):
        msg: str = (
            "{} is a symlink and will be changed into a regular file if "
            "import writes a byte-compiled file to it"
        )
        raise FileExistsError(msg.format(cache_file))

    elif os.path.exists(cache_file) and not os.path.isfile(cache_file):
        msg = (
            "{} is a non-regular file and will be changed into a regular "
            "one if import writes a byte-compiled file to it"
        )
        raise FileExistsError(msg.format(cache_file))

    return Path(cache_file)


def create_cache_dirs(cache_file: Path) -> None:
    """Create the ``__pycache__`` directories if needed for the ``cache_file``.

    Args:
        cache_file: Path to the cache_file

    Returns:
        None, creates the cache directory on disk if needed.
    """
    if not cache_file.parent.exists():
        # exists_ok shouldn't be needed with exists() check, suppressing FileExistsErrors
        Path.mkdir(cache_file.parent, parents=True, exist_ok=True)


def write_cache_file(cache_file: Path, code: CodeType, mtime: float, size: int, mode: int) -> None:
    """Write compiled code to a cache file that Python uses in place of the source.

    The format is a header of 16 bytes and then the code. The header holds the magic number of this
    Python version, flags that are zero if the cache is checked by timestamp, and the time and size
    of the source file. Reference: https://peps.python.org/pep-0552/

    Args:
        cache_file: the cache file to write, whose folder must exist
        code: the compiled code
        mtime: the time when the source file was last changed
        size: the size of the source file in bytes
        mode: the permissions of the cache file

    Returns:
        None, creates the cache file on disk.
    """
    numbers: tuple[int, int, int] = (0, int(mtime), size)
    header: bytes = importlib.util.MAGIC_NUMBER + b"".join(
        (number & 0xFFFFFFFF).to_bytes(4, "little") for number in numbers
    )

    replace_cache_file(cache_file, header + marshal.dumps(code), mode)


def replace_cache_file(cache_file: Path, data: bytes, mode: int) -> None:
    """Put a cache file in place in one step, so that it is never there half written.

    A file that was there before is replaced and not changed, so a hard link to it keeps its
    content.

    Args:
        cache_file: the cache file to write, whose folder must exist
        data: the header and the code
        mode: the permissions of the cache file

    Returns:
        None, creates the cache file on disk.
    """
    temporary: Path = cache_file.with_name(f"{cache_file.name}.{os.getpid()}")
    try:
        temporary.write_bytes(data)
        temporary.chmod(mode & 0o666)
        temporary.replace(cache_file)
    finally:
        temporary.unlink(missing_ok=True)


def write_rewritten_cache_files(
    originals: Path, folder: Path, name: str, code: CodeType, mode: int
) -> None:
    """Put code in the cache files that pytest has of its own for a source file, if it has any.

    For the modules whose ``assert`` statements it rewrites, such as plugins and ``conftest.py``,
    pytest doesn't use the cache file of Python. It has one next to it, with its version in the
    name.

    Args:
        originals: the cache folder where pytest wrote its files for the unchanged source
        folder: the cache folder to write to, which must exist
        name: the name of the cache file of Python for the source file
        code: the compiled code
        mode: the permissions of the cache files

    Returns:
        None, creates the cache files on disk.
    """
    pattern: str = f"{glob.escape(name.removesuffix('.pyc'))}-pytest-*.py[co]"
    original: Path
    for original in originals.glob(pattern):
        # The 16 bytes of the header say which source the code belongs to, in a way that depends on
        # the version of pytest. The source is the same, so keep them.
        header: bytes = original.read_bytes()[:16]
        replace_cache_file(folder / original.name, header + marshal.dumps(code), mode)


def remove_existing_cache_files(src_loc: Path) -> None:
    """Remove cache files by name or by directory.

    In the directory instance, all cache files are removed but the directory is not.

    Args:
        src_loc: the file or directory that is a target for removal

    Returns:
        None, deletes cache files from disk.
    """

    def remove_cfile(srcfile: Path) -> None:
        """Remove the cache-file.

        Args:
            srcfile: the source file to determine the cache file

        Returns:
            None
        """
        cfile: Path = get_cache_file_loc(srcfile.resolve())
        if cfile.exists():
            LOGGER.debug("Removing cache file: %s", cfile)
            os.remove(str(cfile))

    if src_loc.is_dir():
        srcfile: Path
        for srcfile in Path(src_loc).rglob("*.py"):
            remove_cfile(srcfile)

    elif src_loc.suffix == ".py":
        remove_cfile(src_loc)
