"""Check that every variable has a type annotation, and list the ones that don't.

ruff's ``ANN`` rules cover the parameters and return values of functions. No rule of ruff or ty
covers variables, so ``just lint`` and CI also run this script. A variable is annotated where it is
assigned, as in ``count: int = 0``. Loops, ``with ... as``, unpacking, ``:=`` and ``case`` patterns
have no room for an annotation, so the variable is declared on a line of its own before them::

    path: Path
    for path in folder.iterdir():
        ...

The annotation comes first: with or before the first value. Only attributes that are set on ``self``
or ``cls``, and names that a function declares ``global``, may have theirs anywhere in the class or
the module.

Python has no syntax to annotate the variables of comprehensions, the parameters of lambdas and the
names after ``except ... as``, so those are left out.
"""

import argparse
import ast
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import NamedTuple, TypeAlias

FunctionNode: TypeAlias = ast.FunctionDef | ast.AsyncFunctionDef


class Missing(NamedTuple):
    """A variable without an annotation, at the place where it first gets a value."""

    lineno: int
    col_offset: int
    name: str


class Scope(ast.NodeVisitor):
    """The variables of one module, class or function, and those of every scope inside it."""

    def __init__(self, module: "Scope | None" = None, owner: "Scope | None" = None) -> None:
        """Create an empty scope.

        Args:
            module: the scope of the module that this scope is in, or None if it is the module
            owner: the class whose attributes are set on ``self`` here, or None outside of classes
        """
        self.module: Scope = module or self
        self.owner: Scope | None = owner
        # The first line where each name is annotated.
        self.annotated: dict[str, int] = {}
        self.assigned: list[Missing] = []
        # What the scopes inside assign here: the attributes of a class and the globals of a module.
        self.assigned_inside: list[Missing] = []
        self.global_names: set[str] = set()
        self.inner: list[Scope] = []

    def missing(self) -> Iterator[Missing]:
        """Find the variables without an annotation, here and in the scopes inside.

        Yields:
            Each variable once, where it first gets a value
        """
        late: list[Missing] = [
            variable
            for variable in self.assigned
            if self.annotated.get(variable.name, variable.lineno + 1) > variable.lineno
        ]
        never: list[Missing] = [
            variable for variable in self.assigned_inside if variable.name not in self.annotated
        ]
        seen: set[str] = set()
        variable: Missing
        for variable in sorted(late + never):
            if variable.name not in seen:
                seen.add(variable.name)
                yield variable
        scope: Scope
        for scope in self.inner:
            yield from scope.missing()

    def assign(self, name: str, node: ast.expr | ast.pattern) -> None:
        """Note that a variable gets a value.

        Args:
            name: the name of the variable
            node: the place where it gets the value
        """
        variable: Missing = Missing(node.lineno, node.col_offset, name)
        if name in self.global_names:
            self.module.assigned_inside.append(variable)
        else:
            self.assigned.append(variable)

    def annotate(self, name: str, lineno: int) -> None:
        """Note that a variable has an annotation.

        Args:
            name: the name of the variable
            lineno: the line of the annotation
        """
        self.annotated.setdefault(name, lineno)

    def visit_Name(self, node: ast.Name) -> None:
        """Every way to assign a name ends here, also loops, unpacking and ``:=``."""
        if isinstance(node.ctx, ast.Store):
            self.assign(node.id, node)

    def visit_Attribute(self, node: ast.Attribute) -> None:
        """Attributes of ``self`` belong to the class. Skip those of other objects."""
        if isinstance(node.ctx, ast.Store) and self.owner and is_self(node.value):
            self.owner.assigned_inside.append(
                Missing(node.lineno, node.col_offset, f"self.{node.attr}")
            )
        self.generic_visit(node)

    def visit_AnnAssign(self, node: ast.AnnAssign) -> None:
        """An annotation, with or without a value."""
        if isinstance(node.target, ast.Name):
            self.annotate(node.target.id, node.lineno)
        elif isinstance(node.target, ast.Attribute) and self.owner and is_self(node.target.value):
            self.owner.annotate(f"self.{node.target.attr}", node.lineno)
        if node.value:
            self.visit(node.value)

    def visit_Global(self, node: ast.Global) -> None:
        """The module has to annotate these."""
        self.global_names.update(node.names)

    def visit_Nonlocal(self, node: ast.Nonlocal) -> None:
        """The outer function has to annotate these, and it always assigns them too."""
        name: str
        for name in node.names:
            self.annotate(name, node.lineno)

    def visit_MatchAs(self, node: ast.MatchAs) -> None:
        """``case x`` and ``case ... as x``."""
        if node.name:
            self.assign(node.name, node)
        self.generic_visit(node)

    def visit_MatchStar(self, node: ast.MatchStar) -> None:
        """``case [*x]``."""
        if node.name:
            self.assign(node.name, node)

    def visit_MatchMapping(self, node: ast.MatchMapping) -> None:
        """``case {**x}``."""
        if node.rest:
            self.assign(node.rest, node)
        self.generic_visit(node)

    def visit_comprehension(self, node: ast.comprehension) -> None:
        """Skip the target, because it can't be annotated."""
        self.visit(node.iter)
        condition: ast.expr
        for condition in node.ifs:
            self.visit(condition)

    def visit_ClassDef(self, node: ast.ClassDef) -> None:
        """A class is a scope of its own, which also owns the attributes of ``self``."""
        scope: Scope = Scope(self.module)
        scope.owner = scope
        self.inner.append(scope)
        statement: ast.stmt
        for statement in node.body:
            scope.visit(statement)
        # What the class body defines, such as a property with a setter, has its type there.
        name: str
        for name in list(scope.annotated):
            scope.annotate(f"self.{name}", node.lineno)
        for statement in node.body:
            if isinstance(statement, FunctionNode):
                scope.annotate(f"self.{statement.name}", node.lineno)

    def visit_FunctionDef(self, node: FunctionNode) -> None:
        """A function is a scope of its own. ruff checks its parameters."""
        scope: Scope = Scope(self.module, self.owner)
        self.inner.append(scope)
        args: ast.arguments = node.args
        arg: ast.arg | None
        for arg in [*args.posonlyargs, *args.args, *args.kwonlyargs, args.vararg, args.kwarg]:
            if arg:
                scope.annotate(arg.arg, node.lineno)
        default: ast.expr | None
        for default in [*args.defaults, *args.kw_defaults]:
            if default:
                self.visit(default)
        statement: ast.stmt
        for statement in node.body:
            scope.visit(statement)

    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> None:
        """The same as a normal function."""
        self.visit_FunctionDef(node)


def is_self(node: ast.expr) -> bool:
    """Whether an expression is the object or the class that a method works on."""
    return isinstance(node, ast.Name) and node.id in {"self", "cls"}


def missing_annotations(source: str) -> list[Missing]:
    """Find the variables without an annotation in a module.

    Args:
        source: the source code of the module

    Returns:
        The variables, in the order of the source
    """
    scope: Scope = Scope()
    scope.visit(ast.parse(source))
    return sorted(scope.missing())


def python_files(paths: list[Path]) -> Iterator[Path]:
    """Find the Python files in folders.

    Args:
        paths: folders to search and files to use as they are

    Yields:
        Each file, except those in hidden folders such as ``.venv``
    """
    path: Path
    for path in paths:
        if path.is_file():
            yield path
            continue
        file: Path
        for file in sorted(path.rglob("*.py")):
            if not any(part.startswith(".") for part in file.relative_to(path).parts):
                yield file


def main() -> int:
    """Print the variables without an annotation.

    Returns:
        The exit code, which is 1 if there are any
    """
    parser: argparse.ArgumentParser = argparse.ArgumentParser(
        description="Check that every variable has a type annotation."
    )
    parser.add_argument("paths", nargs="*", type=Path, default=[Path()], help="files or folders")
    args: argparse.Namespace = parser.parse_args()
    count: int = 0
    file: Path
    for file in python_files(args.paths):
        variable: Missing
        for variable in missing_annotations(file.read_text(encoding="utf-8")):
            count += 1
            print(
                f"{file}:{variable.lineno}:{variable.col_offset + 1}: "
                f"`{variable.name}` has no type annotation"
            )
    print(f"Found {count} variables without a type annotation." if count else "All annotated.")
    return 1 if count else 0


if __name__ == "__main__":
    sys.exit(main())
