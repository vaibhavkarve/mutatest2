"""Find the lines that the user marked with a comment to keep them from being mutated.

``# pragma: no mutate`` and ``# mutatest2: ignore`` mark one line. With mutants in brackets, such as
``# pragma: no mutate[== -> >=]``, they leave out only those, written as in the report.
``# pragma: no cover`` is the comment that coverage uses, and marks the same code as it does there:
the statement and, if it ends with a colon, the block below it.
"""

import io
import re
import tokenize
from typing import Final, NamedTuple

from mutatest2.transformers import NAMES_IN_CODE

NO_MUTATE: Final[re.Pattern[str]] = re.compile(
    r"#\s*(?:pragma[:\s]\s*no\s*mutate|mutatest2[:\s]\s*ignore)\b", re.IGNORECASE
)
NO_COVER: Final[re.Pattern[str]] = re.compile(r"#\s*pragma[:\s]\s*no\s*cover\b", re.IGNORECASE)

# Most files have no such comment. Looking for these words is much faster than reading the tokens.
WORDS: Final[re.Pattern[bytes]] = re.compile(rb"pragma|mutatest2", re.IGNORECASE)

# Tokens that are not part of a statement.
BETWEEN_STATEMENTS: Final[frozenset[int]] = frozenset(
    {tokenize.COMMENT, tokenize.NL, tokenize.ENCODING}
)


# What follows a comment that names mutants. An index has brackets of its own.
BRACKETS: Final[re.Pattern[str]] = re.compile(r"\s*\[(.*)\]")


class Marks(NamedTuple):
    """What the comments of a file say to leave out."""

    lines: set[int]  # Nothing on these lines is mutated.
    # On these lines, only these mutants are left out, as pairs of the old and the new code.
    mutants: dict[int, set[tuple[str, str]]]


def named_mutants(text: str) -> set[tuple[str, str]]:
    """Read the mutants in the brackets of a comment, such as ``[== -> >=, and -> or]``.

    Args:
        text: what follows ``no mutate`` or ``ignore`` in the comment

    Returns:
        The pairs of old and new code. It is empty if there are no brackets, or if any of the
        entries is not a mutant. The comment then stands for its whole line.
    """
    brackets: re.Match[str] | None = BRACKETS.match(text)
    if not brackets:
        return set()
    mutants: set[tuple[str, str]] = set()
    entry: str
    for entry in str(brackets.group(1)).split(","):
        old: str
        new: str
        separator: str
        old, separator, new = entry.partition("->")
        old, new = old.strip(), new.strip()
        if not separator or old not in NAMES_IN_CODE or new not in NAMES_IN_CODE:
            return set()
        mutants.add((old, new))
    return mutants


def marked_lines(source: bytes) -> set[int]:
    """Find the lines that must not be mutated.

    Args:
        source: the content of a Python file without syntax errors

    Returns:
        The numbers of the lines
    """
    return read_marks(source).lines


def read_marks(source: bytes) -> Marks:
    """Find the lines and the mutants that the comments of a file leave out.

    Args:
        source: the content of a Python file without syntax errors

    Returns:
        The marks
    """
    lines: set[int] = set()
    mutants: dict[int, set[tuple[str, str]]] = {}
    if not WORDS.search(source):
        return Marks(lines, mutants)

    depth: int = 0  # How many blocks the current line is in.
    block_depth: int | None = None  # The depth outside of the marked block, while in one.
    first_line: int = 0  # Of the current statement, or of the decorators above it.
    in_statement: bool = False
    decorator: bool = False  # Whether the current statement is one.
    marked: bool = False  # Whether the current statement has a "no cover" comment.

    token: tokenize.TokenInfo
    for token in tokenize.tokenize(io.BytesIO(source).readline):
        line: int = token.start[0]
        if token.type == tokenize.COMMENT:
            found: re.Match[str] | None = NO_MUTATE.search(token.string)
            if found:
                named: set[tuple[str, str]] = named_mutants(token.string[found.end() :])
                if named:
                    mutants[line] = named
                else:
                    lines.add(line)
            if NO_COVER.search(token.string):
                lines.add(line)
                marked = marked or in_statement

        if token.type == tokenize.INDENT:
            depth += 1
            if marked and block_depth is None:
                block_depth = depth - 1
            marked = False
        elif token.type == tokenize.DEDENT:
            depth -= 1
            if depth == block_depth:
                block_depth = None
        elif token.type == tokenize.NEWLINE:
            if marked or block_depth is not None:
                lines.update(range(first_line, line + 1))
            in_statement = False
        elif token.type not in BETWEEN_STATEMENTS and not in_statement:
            in_statement = True
            if not decorator:  # What marks a decorator also marks the function below it.
                first_line, marked = line, False
            decorator = token.string == "@"

    return Marks(lines, mutants)
