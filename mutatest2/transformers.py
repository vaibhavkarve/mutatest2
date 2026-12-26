"""The mutations that can be applied.

The ``CATEGORIES`` dictionary lists all
valid category codes that are valid filters. The primary classes are:

1. ``LocIndex``
2. ``MutateAST``

The ``LocIndex`` is a location index within a given Abstract Syntax Tree (AST) that can be mutated.
The ``MutateAST`` class walks the AST of a given source file to identify all of the locations,
and optionally create the mutation at that node. These are implemented in the ``Genome`` object.

``MutateAST`` is constructed from ``MutateBase`` and `ConstantAST``.
"""

import ast
import logging
from pathlib import Path

####################################################################################################
# AST TRANSFORMERS
####################################################################################################
from typing import Any, Final, NamedTuple, Protocol

LOGGER: logging.Logger = logging.getLogger(__name__)

CATEGORIES: Final[dict[str, str]] = {
    "AugAssign": "aa",
    "BinOp": "bn",
    "BinOpBC": "bc",
    "BinOpBS": "bs",
    "BoolOp": "bl",
    "Compare": "cp",
    "CompareIn": "cn",
    "CompareIs": "cs",
    "If": "if",
    "Index": "ix",
    "Constant": "ct",
    "SliceUS": "su",
}

# The methods of loggers that write a message.
LOG_METHODS: Final[frozenset[str]] = frozenset(
    {
        "critical",
        "debug",
        "error",
        "exception",
        "fatal",
        "info",
        "log",
        "success",
        "trace",
        "warn",
        "warning",
    }
)

# The ways to write a condition that is only true in the file that Python was started with.
MAIN_GUARDS: Final[frozenset[str]] = frozenset(
    {
        "__name__ == '__main__'",
        "__name__ != '__main__'",
        "'__main__' == __name__",
        "'__main__' != __name__",
    }
)

####################################################################################################
# CORE TYPES
####################################################################################################


class LocIndex(NamedTuple):
    """Location index within AST to mark mutation targets.

    The ``end_lineno`` and ``end_col_offset`` properties are set to ``None`` by default, because
    the AST does not promise them for every node.
    """

    ast_class: str
    lineno: int
    col_offset: int
    op_type: Any  # varies based on the visit_Node definition in MutateAST

    # The NodeSpan class is used to manage setting the values
    end_lineno: int | None = None
    end_col_offset: int | None = None


class MutationOpSet(NamedTuple):
    """Container for compatible mutation operations. Also used in the CLI display."""

    name: str
    desc: str
    operations: set[Any]
    category: str


class LocIndexNode(Protocol):
    """Type protocol for AST Nodes that include lineno and col_offset properties."""

    lineno: int
    col_offset: int


class NodeSpan(NamedTuple):
    """The span of a node in the source file.

    This is used to set the values in the LocIndex.
    """

    node: LocIndexNode

    @property
    def lineno(self) -> int:
        """Line number for the node."""
        return self.node.lineno

    @property
    def col_offset(self) -> int:
        """Col offset for the node."""
        return self.node.col_offset

    @property
    def end_lineno(self) -> int | None:
        """End line number for the node, or None if the node does not have one."""
        end: object = getattr(self.node, "end_lineno", None)
        return end if isinstance(end, int) else None

    @property
    def end_col_offset(self) -> int | None:
        """End col offset for the node, or None if the node does not have one."""
        end: object = getattr(self.node, "end_col_offset", None)
        return end if isinstance(end, int) else None


####################################################################################################
# MUTATE AST Definitions
####################################################################################################


def last_name(node: ast.expr) -> str:
    """Get the last part of a name with dots.

    Args:
        node: the expression

    Returns:
        ``c`` for ``a.b.c`` or ``c``, and an empty string for anything that doesn't end in a name.
    """
    if isinstance(node, ast.Name):
        return node.id
    return node.attr if isinstance(node, ast.Attribute) else ""


def is_logger(node: ast.expr) -> bool:
    """Tell from its name whether an expression is a logger.

    Args:
        node: the expression, such as ``self._logger`` or ``logging.getLogger("a")``

    Returns:
        True for names such as ``log``, ``LOGGER``, ``app_log`` and ``logging``, for what
        ``getLogger`` and ``get_logger`` return, and for what the methods of a logger return.
    """
    if isinstance(node, ast.Call):
        function: str = last_name(node.func)
        return function in {"getLogger", "get_logger"} or (
            isinstance(node.func, ast.Attribute) and is_logger(node.func.value)
        )
    name: str = last_name(node).lower()
    return name in {"log", "logging"} or name.endswith(("logger", "_log"))


def is_logging_call(node: ast.expr) -> bool:
    """Tell whether an expression only writes a log message, such as ``logger.info("Done")``.

    Args:
        node: the expression

    Returns:
        True for a call of one of the methods in ``LOG_METHODS`` of a logger.
    """
    return (
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr in LOG_METHODS
        and is_logger(node.func.value)
    )


def only_logs(node: ast.If) -> bool:
    """Tell whether an ``if`` makes no difference except for log messages.

    Args:
        node: the statement

    Returns:
        True if all branches only log, and the condition itself doesn't do anything. A function that
        the condition calls might. Only ``len`` and the methods of loggers are known not to.
    """
    part: ast.AST
    for part in ast.walk(node.test):
        if isinstance(part, ast.NamedExpr | ast.Await | ast.Yield | ast.YieldFrom):
            return False
        if isinstance(part, ast.Call) and not (
            (isinstance(part.func, ast.Name) and part.func.id == "len")
            or (isinstance(part.func, ast.Attribute) and is_logger(part.func.value))
        ):
            return False

    return all(
        (isinstance(statement, ast.Expr) and is_logging_call(statement.value))
        or (isinstance(statement, ast.If) and only_logs(statement))
        for statement in node.body + node.orelse
    )


def is_type_checking(test: ast.expr) -> bool:
    """Tell whether a condition is ``TYPE_CHECKING`` or ``typing.TYPE_CHECKING``.

    Args:
        test: the condition of an ``if``

    Returns:
        True if the code below it never runs, because only type checkers read it.
    """
    return (isinstance(test, ast.Name) and test.id == "TYPE_CHECKING") or (
        isinstance(test, ast.Attribute) and test.attr == "TYPE_CHECKING"
    )


def is_guard(test: ast.expr) -> bool:
    """Tell whether a condition has the same value in every test run.

    Args:
        test: the condition of an ``if``

    Returns:
        True for ``TYPE_CHECKING`` and ``__name__ == "__main__"``, and for the opposites.
    """
    if isinstance(test, ast.UnaryOp) and isinstance(test.op, ast.Not):
        return is_type_checking(test.operand)
    # The text is the same for both kinds of quotes.
    return is_type_checking(test) or (
        isinstance(test, ast.Compare) and ast.unparse(test) in MAIN_GUARDS
    )


def has_room_for_bool(hint: ast.expr) -> bool:
    """Whether a type hint may allow ``True`` and ``False``.

    Args:
        hint: the type hint, which may be text such as ``"int | None"``

    Returns:
        True if the hint names ``bool``, ``Any``, ``object``, ``True`` or ``False``, or says nothing
        about the type, such as ``Final``, or can't be read.
    """
    if isinstance(hint, ast.Constant) and isinstance(hint.value, str):
        try:
            return has_room_for_bool(ast.parse(hint.value, mode="eval").body)
        except SyntaxError:
            return True
    if isinstance(hint, ast.Name | ast.Attribute) and last_name(hint) in {"Final", "ClassVar"}:
        return True
    part: ast.AST
    for part in ast.walk(hint):
        if isinstance(part, ast.Name | ast.Attribute) and last_name(part) in {
            "bool",
            "Any",
            "object",
        }:
            return True
        if isinstance(part, ast.Constant) and isinstance(part.value, bool):
            return True
        # A part in quotes, as in Optional["bool"].
        if isinstance(part, ast.Constant) and part is not hint and isinstance(part.value, str):
            if has_room_for_bool(part):
                return True
    return False


def is_typed_none(value: ast.expr, hint: ast.expr | None) -> bool:
    """Whether a value is a ``None`` that its type hint doesn't let become ``True`` or ``False``.

    Args:
        value: a default or an assigned value
        hint: the type hint, if there is one

    Returns:
        True if the value should be left alone
    """
    is_none: bool = isinstance(value, ast.Constant) and value.value is None
    return is_none and hint is not None and not has_room_for_bool(hint)


def is_text_or_list(value: ast.expr) -> bool:
    """Whether the code shows that a value is a string, bytes or a list.

    Args:
        value: an operand

    Returns:
        True for literals such as ``"a"``, ``f"{a}"``, ``[a]`` and ``[a for a in b]``
    """
    if isinstance(value, ast.Constant):
        return isinstance(value.value, str | bytes)
    return isinstance(value, ast.JoinedStr | ast.List | ast.ListComp)


class MutateBase(ast.NodeTransformer):
    """AST NodeTransformer to replace nodes with mutations by visits."""

    def __init__(
        self,
        target_idx: LocIndex | None = None,
        mutation: Any | None = None,
        readonly: bool = False,
        src_file: Path | str | None = None,
    ) -> None:
        """Create the AST node transformer for mutations.

        If readonly is set to True then no transformations are applied;
        however, the locs attribute is updated with the locations of nodes that could
        be transformed. This allows the class to function both as an inspection method
        and as a mutation transformer.

        Note that different nodes handle the ``LocIndex`` differently based on the context. For
        example, ``visit_BinOp`` uses direct AST types, while ``visit_Constant`` uses values,
        and ``visit_AugAssign`` uses custom strings in a dictionary mapping.

        All ``visit_`` methods take the ``node`` as an argument and rely on the class properties.

        This class is designed to be used with ``ConstantMixin``, as ``MutateAST`` does. If the
        base class is used directly, constants are not visited.

        Args:
            target_idx: Location index for the mutation in the AST
            mutation: the mutation to apply, may be a type or a value
            readonly: flag for read-only operations, used to visit nodes instead of transform
            src_file: Source file name, used for logging purposes
        """
        self.locs: set[LocIndex] = set()

        # managed via @property
        self._target_idx: LocIndex | None = target_idx
        self._mutation: Any = mutation
        self._readonly: bool = readonly
        self._src_file: Path | str | None = src_file

    @property
    def target_idx(self) -> LocIndex | None:
        """Location index for the mutation in the AST."""
        return self._target_idx

    @property
    def mutation(self) -> Any | None:
        """The mutation to apply, may be a type or a value."""
        return self._mutation

    @property
    def readonly(self) -> bool:
        """A flag for read-only operations, used to visit nodes instead of transform."""
        return self._readonly

    @property
    def src_file(self) -> Path | str | None:
        """Source file name, used for logging purposes."""
        return self._src_file

    def visit_AnnAssign(self, node: ast.AnnAssign) -> ast.AST:
        """Visit both sides of an assignment such as ``x: int = 1``, but not the type hint."""
        node.target = self.visit(node.target)
        if node.value is not None and not is_typed_none(node.value, node.annotation):
            node.value = self.visit(node.value)
        return node

    def visit_arguments(self, node: ast.arguments) -> ast.AST:
        """Visit the defaults, except a ``None`` whose parameter can't be a bool.

        In ``path: Path | None = None``, a type checker rejects ``True`` and ``False``. The
        parameters themselves aren't visited: all that they hold is a type hint.
        """
        positional: list[ast.arg] = [*node.posonlyargs, *node.args]
        arg: ast.arg
        default: ast.expr | None
        i: int
        first: int = len(positional) - len(node.defaults)
        for i, default in enumerate(node.defaults):
            if not is_typed_none(default, positional[first + i].annotation):
                node.defaults[i] = self.visit(default)
        for i, (arg, default) in enumerate(zip(node.kwonlyargs, node.kw_defaults, strict=True)):
            if default is not None and not is_typed_none(default, arg.annotation):
                node.kw_defaults[i] = self.visit(default)
        return node

    def visit_FunctionDef(self, node: ast.FunctionDef) -> ast.AST:
        """Visit all of a function except the type hint of what it returns."""
        return self._visit_function(node)

    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> ast.AST:
        """Visit all of an async function except the type hint of what it returns."""
        return self._visit_function(node)

    def _visit_function(self, node: ast.FunctionDef | ast.AsyncFunctionDef) -> ast.AST:
        """Hide the return type while the rest of the function is visited."""
        returns: ast.expr | None
        returns, node.returns = node.returns, None
        self.generic_visit(node)
        node.returns = returns
        return node

    def visit_TypeAlias(self, node: ast.AST) -> ast.AST:
        """Skip ``type X = int | None``, which is new in Python 3.12."""
        return node

    def visit_TypeVar(self, node: ast.AST) -> ast.AST:
        """Skip type parameters such as ``T: int | str``, which are new in Python 3.12."""
        return node

    def visit_Call(self, node: ast.Call) -> ast.AST:
        """Skip calls that only log. Tests rarely check log messages, and few should."""
        return node if is_logging_call(node) else self.generic_visit(node)

    def visit_Assert(self, node: ast.Assert) -> ast.AST:
        """Visit the condition of an ``assert``, but not its message."""
        node.test = self.visit(node.test)
        return node

    def visit_Raise(self, node: ast.Raise) -> ast.AST:
        """Skip the arguments of the exception. Tests rarely check the words of an error."""
        if isinstance(node.exc, ast.Call):
            node.exc.func = self.visit(node.exc.func)
        elif node.exc is not None:
            node.exc = self.visit(node.exc)
        if node.cause is not None:
            node.cause = self.visit(node.cause)
        return node

    def visit_AugAssign(self, node: ast.AugAssign) -> ast.AST:
        """AugAssign is ``-=, +=, /=, *=``. It is skipped if the value is a string or a list."""
        self.generic_visit(node)
        if is_text_or_list(node.value):
            return node

        # custom mapping of string keys to ast operations that can be used
        # in the nodes since these overlap with BinOp types
        aug_mappings: dict[str, type] = {
            "AugAssign_Add": ast.Add,
            "AugAssign_Sub": ast.Sub,
            "AugAssign_Mult": ast.Mult,
            "AugAssign_Div": ast.Div,
        }

        rev_mappings: dict[type, str] = {v: k for k, v in aug_mappings.items()}
        idx_op: str | None = rev_mappings.get(type(node.op))

        # edge case protection in case the mapping isn't known for substitution
        # in that instance, return the node and take no action
        if not idx_op:
            LOGGER.debug(
                "visit_AugAssign: %s: (%s, %s): unknown aug_assignment: %s",
                self.src_file,
                node.lineno,
                node.col_offset,
                type(node.op),
            )
            return node

        node_span: NodeSpan = NodeSpan(node)
        idx: LocIndex = LocIndex(
            ast_class="AugAssign",
            lineno=node_span.lineno,
            col_offset=node_span.col_offset,
            op_type=idx_op,
            end_lineno=node_span.end_lineno,
            end_col_offset=node_span.end_col_offset,
        )

        self.locs.add(idx)

        if idx == self.target_idx and self.mutation in aug_mappings and not self.readonly:
            LOGGER.debug(
                "visit_AugAssign: %s: mutating idx: %s with %s",
                self.src_file,
                self.target_idx,
                self.mutation,
            )
            return ast.copy_location(
                ast.AugAssign(
                    target=node.target,
                    op=aug_mappings[self.mutation](),  # awkward syntax to call type from mapping
                    value=node.value,
                ),
                node,
            )

        LOGGER.debug(
            "visit_AugAssign: %s: (%s, %s): no mutations applied.",
            self.src_file,
            node.lineno,
            node.col_offset,
        )
        return node

    def visit_BinOp(self, node: ast.BinOp) -> ast.AST:
        """BinOp nodes are bit-shifts and general operators like add, divide, etc.

        Arithmetic on a string or a list is skipped. Another operator nearly always raises a
        ``TypeError`` there, so every test that runs the line would detect it.
        """
        self.generic_visit(node)
        if is_text_or_list(node.left) or is_text_or_list(node.right):
            return node

        # default case for this node, can be BinOpBC or BinOpBS
        ast_class: str = "BinOp"
        op_type: type[ast.operator] = type(node.op)

        # binop_bit_cmp_types: Set[type] = {ast.BitAnd, ast.BitOr, ast.BitXor}
        if op_type in {ast.BitAnd, ast.BitOr, ast.BitXor}:
            ast_class = "BinOpBC"

        # binop_bit_shift_types: Set[type] = {ast.LShift, ast.RShift}
        if op_type in {ast.LShift, ast.RShift}:
            ast_class = "BinOpBS"

        node_span: NodeSpan = NodeSpan(node)
        idx: LocIndex = LocIndex(
            ast_class=ast_class,
            lineno=node_span.lineno,
            col_offset=node_span.col_offset,
            op_type=op_type,
            end_lineno=node_span.end_lineno,
            end_col_offset=node_span.end_col_offset,
        )

        self.locs.add(idx)

        if idx == self.target_idx and self.mutation and not self.readonly:
            LOGGER.debug(
                "visit_BinOp: %s: mutating idx: %s with %s",
                self.src_file,
                self.target_idx,
                self.mutation,
            )
            return ast.copy_location(
                ast.BinOp(left=node.left, op=self.mutation(), right=node.right), node
            )

        LOGGER.debug(
            "visit_BinOp: %s: (%s, %s): no mutations applied.",
            self.src_file,
            node.lineno,
            node.col_offset,
        )
        return node

    def visit_BoolOp(self, node: ast.BoolOp) -> ast.AST:
        """Boolean operations, AND/OR."""
        self.generic_visit(node)

        node_span: NodeSpan = NodeSpan(node)
        idx: LocIndex = LocIndex(
            ast_class="BoolOp",
            lineno=node_span.lineno,
            col_offset=node_span.col_offset,
            op_type=type(node.op),
            end_lineno=node_span.end_lineno,
            end_col_offset=node_span.end_col_offset,
        )
        self.locs.add(idx)

        if idx == self.target_idx and self.mutation and not self.readonly:
            LOGGER.debug(
                "visit_BoolOp: %s: mutating idx: %s with %s",
                self.src_file,
                self.target_idx,
                self.mutation,
            )
            return ast.copy_location(ast.BoolOp(op=self.mutation(), values=node.values), node)

        LOGGER.debug(
            "visit_BoolOp: %s: (%s, %s): no mutations applied.",
            self.src_file,
            node.lineno,
            node.col_offset,
        )
        return node

    def visit_Compare(self, node: ast.Compare) -> ast.AST:
        """Compare nodes are ``==, >=, is, in`` etc. There are multiple Compare categories."""
        self.generic_visit(node)

        # taking only the first operation in the compare node
        # in basic testing, things like (a==b)==1 still end up with lists of 1,
        # but since the AST docs specify a list of operations this seems safer.
        # idx = LocIndex("CompareIs", node.lineno, node.col_offset, type(node.ops[0]))

        cmpop_is_types: set[type] = {ast.Is, ast.IsNot}
        cmpop_in_types: set[type] = {ast.In, ast.NotIn}
        op_type: type[ast.cmpop] = type(node.ops[0])
        node_span: NodeSpan = NodeSpan(node)

        locidx_kwargs: dict[str, Any] = {
            "lineno": node_span.lineno,
            "col_offset": node_span.col_offset,
            "op_type": op_type,
            "end_lineno": node_span.end_lineno,
            "end_col_offset": node_span.end_col_offset,
        }

        if op_type in cmpop_is_types:
            idx: LocIndex = LocIndex(ast_class="CompareIs", **locidx_kwargs)
        elif op_type in cmpop_in_types:
            idx = LocIndex(ast_class="CompareIn", **locidx_kwargs)
        else:
            idx = LocIndex(ast_class="Compare", **locidx_kwargs)

        self.locs.add(idx)

        if idx == self.target_idx and self.mutation and not self.readonly:
            LOGGER.debug(
                "visit_Compare: %s: mutating idx: %s with %s",
                self.src_file,
                self.target_idx,
                self.mutation,
            )

            # TODO: Determine when/how this case would actually be called
            if len(node.ops) > 1:
                # unlikely test case where the comparison has multiple values
                LOGGER.debug(
                    "visit_Compare: %s: multiple compare ops in node, len: %s",
                    self.src_file,
                    len(node.ops),
                )
                existing_ops: list[ast.cmpop] = [i for i in node.ops]
                mutation_ops: list[Any] = [self.mutation()] + existing_ops[1:]

                return ast.copy_location(
                    ast.Compare(left=node.left, ops=mutation_ops, comparators=node.comparators),
                    node,
                )

            else:
                # typical comparison case, will also catch (a==b)==1 as an example.
                LOGGER.debug("visit_Compare: %s: single comparison node operation", self.src_file)
                return ast.copy_location(
                    ast.Compare(
                        left=node.left, ops=[self.mutation()], comparators=node.comparators
                    ),
                    node,
                )

        LOGGER.debug(
            "visit_Compare: %s: (%s, %s): no mutations applied.",
            self.src_file,
            node.lineno,
            node.col_offset,
        )
        return node

    def visit_If(self, node: ast.If) -> ast.AST:
        """If statements e.g. If ``x == y`` is transformed to ``if True`` and ``if False``.

        A statement that only decides whether to log is skipped.

        Conditions such as ``TYPE_CHECKING`` and ``__name__ == "__main__"`` are left alone. They are
        the same in every test run, so a mutant of them says nothing about the tests.

        This visit method only works when the appropriate Mixin is used.
        """
        if is_guard(node.test):
            return self._visit_guard(node)
        if only_logs(node):
            return node

        self.generic_visit(node)

        # default for a comparison is "If_Statement" which will be changed to True/False
        # If_Statement is not set as a mutation target, controlled in get_mutations function
        if_type: str = "If_Statement"

        if_mutations: dict[str, ast.Constant] = {
            "If_True": ast.Constant(value=True),
            "If_False": ast.Constant(value=False),
        }
        if isinstance(node.test, ast.Constant):
            if_type = f"If_{bool(node.test.value)}"

        node_span: NodeSpan = NodeSpan(node)
        idx: LocIndex = LocIndex(
            ast_class="If",
            lineno=node_span.lineno,
            col_offset=node_span.col_offset,
            op_type=if_type,
            end_lineno=node_span.end_lineno,
            end_col_offset=node_span.end_col_offset,
        )
        self.locs.add(idx)

        if idx == self.target_idx and self.mutation and not self.readonly:
            LOGGER.debug(
                "visit_If: %s: mutating idx: %s with %s",
                self.src_file,
                self.target_idx,
                self.mutation,
            )
            return ast.fix_missing_locations(
                ast.copy_location(
                    ast.If(test=if_mutations[self.mutation], body=node.body, orelse=node.orelse),
                    node,
                )
            )

        LOGGER.debug(
            "visit_If: %s: (%s, %s): no mutations applied.",
            self.src_file,
            node.lineno,
            node.col_offset,
        )
        return node

    def _visit_guard(self, node: ast.If) -> ast.AST:
        """Visit only the code that can run below a guard, and not its condition."""
        body: list[ast.stmt] = node.body
        test: ast.expr = node.test
        node.test = ast.Constant(value="")  # Strings are never mutated.
        if is_type_checking(test):
            node.body = []
        self.generic_visit(node)
        node.test = test
        if is_type_checking(test):
            node.body = body
        return node

    def Constant(self, node: ast.Constant) -> ast.AST:
        """Constants: ``True, False, None``."""
        self.generic_visit(node)

        node_span: NodeSpan = NodeSpan(node)
        idx: LocIndex = LocIndex(
            ast_class="Constant",
            lineno=node_span.lineno,
            col_offset=node_span.col_offset,
            op_type=node.value,
            end_lineno=node_span.end_lineno,
            end_col_offset=node_span.end_col_offset,
        )
        self.locs.add(idx)

        if idx == self.target_idx and not self.readonly:
            LOGGER.debug(
                "visit_Constant: %s: mutating idx: %s with %s",
                self.src_file,
                self.target_idx,
                self.mutation,
            )
            return ast.copy_location(ast.Constant(value=self.mutation), node)

        LOGGER.debug(
            "visit_Constant: %s: (%s, %s): no mutations applied.",
            self.src_file,
            node.lineno,
            node.col_offset,
        )
        return node

    def visit_Subscript(self, node: ast.Subscript) -> ast.AST:
        """Subscript operations: slices e.g., ``x[1:]`` or ``y[::2]``, and indices, ``x[0]``."""
        self.generic_visit(node)
        idx: LocIndex | None = None

        # Subscripts have slice properties with col/lineno, slice itself does not have line/col
        # Index is also a valid Subscript slice property
        slice: ast.expr = node.slice
        if not isinstance(slice, ast.Slice):
            return self._visit_index(node)

        # Built "on the fly" based on the various conditions for operation types
        # The RangeChange options are added in the later if/else cases
        slice_mutations: dict[str, ast.Slice] = {
            "Slice_UnboundUpper": ast.Slice(lower=slice.upper, upper=None, step=slice.step),
            "Slice_UnboundLower": ast.Slice(lower=None, upper=slice.lower, step=slice.step),
            "Slice_Unbounded": ast.Slice(lower=None, upper=None, step=slice.step),
        }

        node_span: NodeSpan = NodeSpan(node)
        locidx_kwargs: dict[str, Any] = {
            "lineno": node_span.lineno,
            "col_offset": node_span.col_offset,
            "end_lineno": node_span.end_lineno,
            "end_col_offset": node_span.end_col_offset,
        }

        # Unbounded Swap Operation
        # upper slice range e.g. x[:2] will become x[2:]
        if slice.lower is None and slice.upper is not None:
            idx = LocIndex(
                ast_class="SliceUS",
                op_type="Slice_UnboundLower",
                **locidx_kwargs,
            )
            self.locs.add(idx)

        # lower slice range e.g. x[1:] will become x[:1]
        if slice.upper is None and slice.lower is not None:
            idx = LocIndex(
                ast_class="SliceUS",
                op_type="Slice_UnboundUpper",
                **locidx_kwargs,
            )
            self.locs.add(idx)

        # Apply Mutation
        if idx == self.target_idx and not self.readonly:
            LOGGER.debug(
                "visit_Subscript: %s: mutating idx: %s with %s",
                self.src_file,
                self.target_idx,
                self.mutation,
            )

            mutation: ast.Slice = slice_mutations[str(self.mutation)]
            # uses AST.fix_missing_locations since the values of ast.Num and  ast.UnaryOp also need
            # lineno and col-offset values. This is a recursive fix.
            return ast.fix_missing_locations(
                ast.copy_location(
                    ast.Subscript(value=node.value, slice=mutation, ctx=node.ctx), node
                )
            )

        LOGGER.debug(
            "visit_Subscript: %s: (%s, %s): no mutations applied.",
            self.src_file,
            node.lineno,
            node.col_offset,
        )
        return node

    def _visit_index(self, node: ast.Subscript) -> ast.AST:
        """Subscripts with one whole number e.g., ``x[0]``, ``x[2]`` or ``x[-1]``."""
        value: int
        op_type: str | None
        match node.slice:
            # True and False are whole numbers in Python too. They belong to the Constant category.
            case ast.Constant(value=int(value)) if not isinstance(value, bool):
                op_type = "Index_NumPos" if value else "Index_NumZero"
            # -0 is left out, because it is the same as 0.
            case ast.UnaryOp(op=ast.USub(), operand=ast.Constant(value=int(value))) if value:
                op_type = "Index_NumNeg"
            case _:
                op_type = None

        if op_type is None:
            LOGGER.debug(
                "visit_Subscript: %s: (%s, %s): not a slice or a number.",
                self.src_file,
                node.lineno,
                node.col_offset,
            )
            return node

        index_mutations: dict[str, ast.expr] = {
            "Index_NumZero": ast.Constant(value=0),
            "Index_NumPos": ast.Constant(value=1),
            "Index_NumNeg": ast.UnaryOp(op=ast.USub(), operand=ast.Constant(value=1)),
        }

        node_span: NodeSpan = NodeSpan(node.slice)
        idx: LocIndex = LocIndex(
            ast_class="Index",
            lineno=node_span.lineno,
            col_offset=node_span.col_offset,
            op_type=op_type,
            end_lineno=node_span.end_lineno,
            end_col_offset=node_span.end_col_offset,
        )
        self.locs.add(idx)

        if idx == self.target_idx and self.mutation and not self.readonly:
            LOGGER.debug(
                "visit_Subscript: %s: mutating idx: %s with %s",
                self.src_file,
                self.target_idx,
                self.mutation,
            )
            index: ast.expr = ast.copy_location(index_mutations[self.mutation], node.slice)
            return ast.fix_missing_locations(
                ast.copy_location(ast.Subscript(value=node.value, slice=index, ctx=node.ctx), node)
            )

        LOGGER.debug(
            "visit_Subscript: %s: (%s, %s): no mutations applied.",
            self.src_file,
            node.lineno,
            node.col_offset,
        )
        return node


class ConstantMixin:
    """Mixin that visits constants, applied to MutateBase."""

    def visit_Constant(self, node: ast.Constant) -> ast.AST:
        """Visit ``True, False, None`` and skip numbers and strings, which are constants too.

        Reference: https://bugs.python.org/issue32892
        """
        if isinstance(node.value, bool) or node.value is None:
            return self.Constant(node)  # type: ignore

        return node


class MutateAST(ConstantMixin, MutateBase):
    """Implementation of the MutateAST class based on running environment."""


####################################################################################################
# TRANSFORMER FUNCTIONS
####################################################################################################

# How the operations look in code. ``x`` and ``i`` stand for any expression.
SYMBOLS: Final[dict[Any, str]] = {
    ast.Add: "+",
    ast.Sub: "-",
    ast.Mult: "*",
    ast.Div: "/",
    ast.FloorDiv: "//",
    ast.Mod: "%",
    ast.Pow: "**",
    ast.BitAnd: "&",
    ast.BitOr: "|",
    ast.BitXor: "^",
    ast.LShift: "<<",
    ast.RShift: ">>",
    ast.Eq: "==",
    ast.NotEq: "!=",
    ast.Lt: "<",
    ast.LtE: "<=",
    ast.Gt: ">",
    ast.GtE: ">=",
    ast.Is: "is",
    ast.IsNot: "is not",
    ast.In: "in",
    ast.NotIn: "not in",
    ast.And: "and",
    ast.Or: "or",
    "AugAssign_Add": "+=",
    "AugAssign_Sub": "-=",
    "AugAssign_Mult": "*=",
    "AugAssign_Div": "/=",
    "If_Statement": "if x",
    "If_True": "if True",
    "If_False": "if False",
    "Index_NumZero": "[0]",
    "Index_NumPos": "[1]",
    "Index_NumNeg": "[-1]",
    "Slice_UnboundUpper": "[i:]",
    "Slice_UnboundLower": "[:i]",
    "Slice_Unbounded": "[:]",
}


def as_code(operation: Any) -> str:
    """Write an operation as it looks in code.

    Args:
        operation: the ``op_type`` of a ``LocIndex``, or a mutation

    Returns:
        For example ``>=`` for ``ast.GtE``. Constants such as ``True`` stay as they are.
    """
    return SYMBOLS.get(operation, str(operation))


def get_compatible_operation_sets() -> list[MutationOpSet]:
    """Utility function to return a list of compatible AST mutations with names.

    All of the mutation transformation sets that are supported by mutatest2 are defined here.
    See: https://docs.python.org/3/library/ast.html#abstract-grammar

    This is used to create the search space in finding mutations for a target, and
    also to list the support operations in the CLI help function.

    Returns:
        List of ``MutationOpSets`` that have substitutable operations
    """
    # AST operations that are sensible mutations for each other
    binop_types: set[type] = {ast.Add, ast.Sub, ast.Div, ast.Mult, ast.Pow, ast.Mod, ast.FloorDiv}
    binop_bit_cmp_types: set[type] = {ast.BitAnd, ast.BitOr, ast.BitXor}
    binop_bit_shift_types: set[type] = {ast.LShift, ast.RShift}
    cmpop_types: set[type] = {ast.Eq, ast.NotEq, ast.Lt, ast.LtE, ast.Gt, ast.GtE}
    cmpop_is_types: set[type] = {ast.Is, ast.IsNot}
    cmpop_in_types: set[type] = {ast.In, ast.NotIn}
    boolop_types: set[type] = {ast.And, ast.Or}

    # Python built-in constants (singletons) that can be used with Constant AST node
    const_singletons: set[bool | None] = {True, False, None}

    # Custom augmentation ops to differentiate from bin_op types
    # these are defined for substitution within the visit_AugAssign node and need to match
    aug_assigns: set[str] = {"AugAssign_Add", "AugAssign_Sub", "AugAssign_Mult", "AugAssign_Div"}

    # Custom references for substitutions of zero, positive, and negative iterable indicies
    index_types: set[str] = {"Index_NumPos", "Index_NumNeg", "Index_NumZero"}

    # Custom references for If statement substitutions
    # only If_True and If_False will be applied as mutations
    if_types: set[str] = {"If_True", "If_False", "If_Statement"}

    # Custom references for subscript substitutions for slice mutations
    slice_bounded_types: set[str] = {"Slice_UnboundUpper", "Slice_UnboundLower", "Slice_Unbounded"}

    return [
        MutationOpSet(
            name="AugAssign",
            desc="Augmented assignment e.g. += -= /= *=",
            operations=aug_assigns,
            category=CATEGORIES["AugAssign"],
        ),
        MutationOpSet(
            name="BinOp",
            desc="Binary operations e.g. + - * / %",
            operations=binop_types,
            category=CATEGORIES["BinOp"],
        ),
        MutationOpSet(
            name="BinOp Bit Comparison",
            desc="Bitwise comparison operations e.g. x & y, x | y, x ^ y",
            operations=binop_bit_cmp_types,
            category=CATEGORIES["BinOpBC"],
        ),
        MutationOpSet(
            name="BinOp Bit Shifts",
            desc="Bitwise shift operations e.g. << >>",
            operations=binop_bit_shift_types,
            category=CATEGORIES["BinOpBS"],
        ),
        MutationOpSet(
            name="BoolOp",
            desc="Boolean operations e.g. and or",
            operations=boolop_types,
            category=CATEGORIES["BoolOp"],
        ),
        MutationOpSet(
            name="Compare",
            desc="Comparison operations e.g. == >= <= > <",
            operations=cmpop_types,
            category=CATEGORIES["Compare"],
        ),
        MutationOpSet(
            name="Compare In",
            desc="Compare membership e.g. in, not in",
            operations=cmpop_in_types,
            category=CATEGORIES["CompareIn"],
        ),
        MutationOpSet(
            name="Compare Is",
            desc="Compare identity e.g. is, is not",
            operations=cmpop_is_types,
            category=CATEGORIES["CompareIs"],
        ),
        MutationOpSet(
            name="If",
            desc="If statement tests e.g. original statement, True, False",
            operations=if_types,
            category=CATEGORIES["If"],
        ),
        MutationOpSet(
            name="Index",
            desc="Index values for iterables e.g. i[-1], i[0], i[0][1]",
            operations=index_types,
            category=CATEGORIES["Index"],
        ),
        MutationOpSet(
            name="Constant",
            desc="Constant mutations: True becomes False, and False and None become True",
            operations=const_singletons,
            category=CATEGORIES["Constant"],
        ),
        MutationOpSet(
            name="Slice Unbounded Swap",
            desc=(
                "Slice mutations to swap lower/upper values, x[2:] (unbound upper) to x[:2],"
                " (unbound lower). Steps are not changed."
            ),
            operations=slice_bounded_types,
            category=CATEGORIES["SliceUS"],
        ),
    ]


# The replacements of a comparison that are used unless all of them are asked for. A test that
# detects these two detects the others too, or nearly always (Just, Kapfhammer and Schweiggert,
# 2014).
FEWER_COMPARISONS: Final[dict[type, frozenset[type]]] = {
    ast.Lt: frozenset({ast.LtE, ast.NotEq}),
    ast.LtE: frozenset({ast.Lt, ast.Eq}),
    ast.Gt: frozenset({ast.GtE, ast.NotEq}),
    ast.GtE: frozenset({ast.Gt, ast.Eq}),
    ast.Eq: frozenset({ast.LtE, ast.GtE}),
    ast.NotEq: frozenset({ast.Lt, ast.Gt}),
}


def get_mutations_for_target(target: LocIndex) -> set[Any]:
    """Given a target, find all the mutations that could apply from the AST definitions.

    A constant only gets the one of the opposite truth value. ``None`` and ``False`` usually act the
    same, so replacing one with the other tells little about the tests, and trying both in place of
    ``True`` repeats a trial.

    Args:
        target: the location index target

    Returns:
        Set of types that can mutated into the target location.
    """
    if target.op_type is None or isinstance(target.op_type, bool):
        return {not target.op_type}

    search_space: list[set[Any]] = [m.operations for m in get_compatible_operation_sets()]
    mutation_ops: set[Any] = set()

    potential_ops: set[Any]
    for potential_ops in search_space:
        if target.op_type in potential_ops:
            LOGGER.debug("Potential mutation operations found for target: %s", target.op_type)
            mutation_ops = potential_ops.copy()
            mutation_ops.remove(target.op_type)

            # Special case for If_Statement since that is a default to transform to True or False
            # but not a validation mutation target by itself
            if "If_Statement" in mutation_ops:
                mutation_ops.remove("If_Statement")

            break

    return mutation_ops
