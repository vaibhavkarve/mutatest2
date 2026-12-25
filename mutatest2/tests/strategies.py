"""Hypothesis strategies for the source code of small Python modules."""

from typing import Final

import hypothesis.strategies as st

NAMES: Final[st.SearchStrategy[str]] = st.sampled_from(["a", "b", "c"])
ATOMS: st.SearchStrategy[str] = NAMES | st.sampled_from(["True", "False", "None", "0", "1", "'s'"])
BINARY: Final[list[str]] = ["+", "-", "*", "/", "//", "%", "**", "&", "|", "^", "<<", ">>"]
COMPARE: Final[list[str]] = ["==", "!=", "<", "<=", ">", ">=", "is", "is not", "in", "not in"]


def _larger(inner: st.SearchStrategy[str]) -> st.SearchStrategy[str]:
    """Combine expressions into larger ones. Names are used where a constant would not compile."""
    return st.one_of(
        st.builds("({} {} {})".format, inner, st.sampled_from(BINARY), inner),
        # `a is 1` compiles with a warning, so compare names only.
        st.builds("({} {} {})".format, NAMES, st.sampled_from(COMPARE), NAMES),
        st.builds("({} {} {})".format, inner, st.sampled_from(["and", "or"]), inner),
        st.builds("{}[{}:]".format, NAMES, inner),
        st.builds("{}[:{}]".format, NAMES, inner),
        st.builds("{}[{}:{}]".format, NAMES, inner, inner),
        st.builds("{}[{}]".format, NAMES, inner),
    )


EXPRESSIONS: Final[st.SearchStrategy[str]] = st.recursive(ATOMS, _larger, max_leaves=6)

STATEMENTS: Final[st.SearchStrategy[str]] = st.one_of(
    st.builds("{} = {}".format, NAMES, EXPRESSIONS),
    st.builds(
        "{} {} {}".format, NAMES, st.sampled_from(["+=", "-=", "*=", "/=", "%="]), EXPRESSIONS
    ),
    st.builds("if {}:\n    a = {}".format, EXPRESSIONS, EXPRESSIONS),
    st.builds(
        "if {}:\n    a = {}\nelse:\n    b = {}".format, EXPRESSIONS, EXPRESSIONS, EXPRESSIONS
    ),
)

MODULES: Final[st.SearchStrategy[str]] = st.lists(STATEMENTS, min_size=1, max_size=4).map("\n".join)
