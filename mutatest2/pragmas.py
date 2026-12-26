"""Find the lines that the user marked with a comment to keep them from being mutated.

``# pragma: no mutate`` and ``# mutatest2: ignore`` mark one line. ``# pragma: no cover`` is the
comment that coverage uses, and marks the same code as it does there: the statement and, if it ends
with a colon, the block below it.
"""

import io
import re
import tokenize
from typing import Final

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


def marked_lines(source: bytes) -> set[int]:
    """Find the lines that must not be mutated.

    Args:
        source: the content of a Python file without syntax errors

    Returns:
        The numbers of the lines
    """
    lines: set[int] = set()
    if not WORDS.search(source):
        return lines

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
            if NO_MUTATE.search(token.string):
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

    return lines
