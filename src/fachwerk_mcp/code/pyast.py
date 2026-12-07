# Copyright 2026 Manfred Kaiser. Released under the MIT license.
"""Syntax helpers of the code tools: definitions with line ranges, the structure of a module and the structural comparison of two versions of a file.

Standard library only (`ast`). The structural comparison is what keeps an edit honest: a tool that was meant to replace one function
must not change anything else (a wrong indentation or a pasted block that does not fit shows up here).
"""

from __future__ import annotations

import ast
import copy
import functools
import re
from typing import Any

type Definition = ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef
type Diff = tuple[list[str], list[str], list[str]]

MODULE_UNIT = "<module>"
SHOWN_UNITS = 8
#: how many texts the units are kept for: the original and every stage of a change over several files (the units are about three times the size of the text)
UNIT_CACHE_SIZE = 32


def short(node: ast.AST | None, limit: int = 80) -> str:
    """Return the source of a node on one line, cut at `limit` characters."""
    if node is None:
        return ""
    try:
        text = ast.unparse(node)
    except (ValueError, TypeError, RecursionError):
        return "?"
    text = " ".join(text.split())
    return text if len(text) <= limit else text[: limit - 3] + "..."


def child_bodies(node: ast.AST) -> list[list[ast.stmt]]:
    """Return the statement lists inside if, try, with, for and while (definitions are searched through them)."""
    if isinstance(node, ast.If | ast.For | ast.AsyncFor | ast.While):
        return [node.body, node.orelse]
    if isinstance(node, ast.With | ast.AsyncWith):
        return [node.body]
    if isinstance(node, ast.Try | getattr(ast, "TryStar", ast.Try)):
        return [
            node.body,
            node.orelse,
            node.finalbody,
            *[handler.body for handler in node.handlers],
        ]
    return []


def node_span(node: Definition | ast.stmt) -> tuple[int, int]:
    """Return the first line (decorators included) and the last line of a definition or statement."""
    decorators = getattr(node, "decorator_list", [])
    start = min([node.lineno, *[d.lineno for d in decorators]])
    return start, node.end_lineno or node.lineno


def split_ordinal(parts: list[str]) -> tuple[list[str], int]:
    """Return the name path without the `#n` suffix of its last part and the ordinal (1 when there is none)."""
    wanted = list(parts)
    if not wanted or "#" not in wanted[-1]:
        return wanted, 1
    wanted[-1], _, number = wanted[-1].partition("#")
    return wanted, int(number) if number.isdigit() and int(number) > 0 else 1


def find_definition(tree: ast.Module, parts: list[str]) -> Definition | None:
    """Find the definition for a qualified name such as `['Article', 'save']`, searching through if/try blocks.

    A name defined more than once (a property and its setter, `if`/`else`) is told apart by an ordinal: `['Article', 'name#2']` is the second one.
    """
    wanted, ordinal = split_ordinal(parts)
    seen = 0

    def search(body: list[ast.stmt], names: list[str]) -> Definition | None:
        nonlocal seen
        for node in body:
            if (
                isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef)
                and node.name == names[0]
            ):
                if len(names) == 1:
                    seen += 1
                    if seen == ordinal:
                        return node
                elif isinstance(node, ast.ClassDef):
                    found = search(node.body, names[1:])
                    if found is not None:
                        return found
            for sub in child_bodies(node):
                found = search(sub, names)
                if found is not None:
                    return found
        return None

    return search(tree.body, wanted) if wanted else None


def bound_names(node: ast.AST) -> list[str]:
    """Return the names a statement binds at its own level: the targets of `x = 1`, `x: int = 1`, `a, b = …`, `type X = …` (not attributes or subscripts)."""
    if isinstance(node, ast.Assign):
        targets = node.targets
    elif isinstance(node, ast.AnnAssign):
        targets = [node.target]
    elif isinstance(node, ast.TypeAlias):
        targets = [node.name]
    else:
        return []
    names: list[str] = []

    def take(target: ast.AST) -> None:
        if isinstance(target, ast.Name):
            names.append(target.id)
        elif isinstance(target, ast.Tuple | ast.List):
            for item in target.elts:
                take(item)
        elif isinstance(target, ast.Starred):
            take(target.value)

    for target in targets:
        take(target)
    return names


def find_variable(tree: ast.Module, parts: list[str]) -> ast.stmt | None:
    """Find the statement that binds a module or class level variable (`['Box', 'size']`), also inside if/try blocks; a name bound twice is told apart by an ordinal (`size#2`), as with definitions."""
    wanted, ordinal = split_ordinal(parts)
    seen = 0

    def search(body: list[ast.stmt], names: list[str]) -> ast.stmt | None:
        nonlocal seen
        for node in body:
            if (
                isinstance(node, ast.ClassDef)
                and len(names) > 1
                and node.name == names[0]
            ):
                found = search(node.body, names[1:])
                if found is not None:
                    return found
            elif len(names) == 1 and names[0] in bound_names(node):
                seen += 1
                if seen == ordinal:
                    return node
            elif not isinstance(
                node,
                ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef,
            ):
                for sub in child_bodies(node):
                    found = search(sub, names)
                    if found is not None:
                        return found
        return None

    return search(tree.body, wanted)


def normalized_dump(node: ast.AST) -> str:
    """Return the syntax tree of a node as text without positions; docstrings are compared without differences in whitespace.

    The tree is not copied: the docstrings are normalized in place for the dump and put back before the function returns.
    """
    docstrings: list[tuple[ast.Constant, str]] = []
    for item in ast.walk(node):
        if (
            isinstance(
                item,
                ast.Module | ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef,
            )
            and item.body
        ):
            first = item.body[0]
            if (
                isinstance(first, ast.Expr)
                and isinstance(first.value, ast.Constant)
                and isinstance(first.value.value, str)
            ):
                docstrings.append((first.value, first.value.value))
    try:
        for constant, original in docstrings:
            constant.value = " ".join(original.split())
        return ast.dump(node)
    finally:
        for constant, original in docstrings:
            constant.value = original


def head_dump(node: Definition) -> str:
    """Return the signature of a definition as text: name, decorators, arguments, return type, bases (the body does not count).

    The node is not copied: its body is replaced for the dump and put back before the function returns.
    """
    body = node.body
    node.body = [ast.Pass()]
    try:
        return ast.dump(node)
    finally:
        node.body = body


class _Mask(ast.NodeTransformer):
    """Replaces the definitions inside a node by a placeholder and remembers them, so that a container is compared without its members."""

    def __init__(self, qual: str) -> None:
        """Remember the qualified name of the container."""
        self.qual = qual
        self.taken: list[tuple[str, Definition]] = []

    def take(self, child: Definition) -> ast.AST:
        """Take a definition out and leave a marker."""
        name = f"{self.qual}.{child.name}" if self.qual != MODULE_UNIT else child.name
        self.taken.append((name, child))
        return ast.Expr(ast.Constant(f"<{type(child).__name__} {child.name}>"))

    def visit_FunctionDef(  # pylint: disable=invalid-name  # NodeTransformer API
        self,
        node: ast.FunctionDef,
    ) -> ast.AST:
        """Take out a function."""
        return self.take(node)

    def visit_AsyncFunctionDef(  # pylint: disable=invalid-name  # NodeTransformer API
        self,
        node: ast.AsyncFunctionDef,
    ) -> ast.AST:
        """Take out an async function."""
        return self.take(node)

    def visit_ClassDef(  # pylint: disable=invalid-name  # NodeTransformer API
        self,
        node: ast.ClassDef,
    ) -> ast.AST:
        """Take out a class."""
        return self.take(node)


def _structure_of(tree: ast.Module) -> dict[str, str]:
    """Return the units of a module like `structure`, but take the tree apart while doing so (the caller owns it and does not use it afterwards)."""
    units: dict[str, str] = {}

    def add(qual: str, text: str) -> None:
        key, number = qual, 1
        while key in units:  # the same name defined twice (if/else)
            number += 1
            key = f"{qual}#{number}"
        units[key] = text

    def container(masked: ast.Module | ast.ClassDef, qual: str) -> None:
        mask = _Mask(qual)
        body: list[ast.stmt] = []
        for stmt in masked.body:
            result = mask.visit(stmt)
            body.extend(result if isinstance(result, list) else [result])
        masked.body = body
        add(qual, normalized_dump(masked))
        for child_qual, child in mask.taken:
            if isinstance(child, ast.ClassDef):
                container(child, child_qual)
            else:
                add(child_qual, normalized_dump(child))

    container(tree, MODULE_UNIT)
    return units


@functools.lru_cache(maxsize=UNIT_CACHE_SIZE)
def _units_of_text(text: str) -> dict[str, str]:
    """Return the units of a text (`SyntaxError` when it does not parse); the same text comes up several times in one call, the result is read only."""
    return _structure_of(ast.parse(text))


def structure(tree: ast.Module) -> dict[str, str]:
    """Split a module into units (the module code, every class without its members, every function or method): qualified name to normalized syntax tree text.

    The tree is left as it is (the work is done on a copy).
    """
    return _structure_of(copy.deepcopy(tree))


def structure_diff(before: str, after: str) -> Diff:
    """Return (changed, added, removed) units between two versions of a Python file (`SyntaxError` when one of them does not parse)."""
    old, new = _units_of_text(before), _units_of_text(after)
    return (
        sorted(q for q in old.keys() & new.keys() if old[q] != new[q]),
        sorted(set(new) - set(old)),
        sorted(set(old) - set(new)),
    )


def parent_unit(qual: str) -> str:
    """Return the unit that contains a qualified name."""
    return qual.rsplit(".", 1)[0] if "." in qual else MODULE_UNIT


def unexpected_changes(expect: tuple[str, str], diff: Diff) -> list[str]:
    """Return the changed, added or removed units outside of what a tool was supposed to touch.

    `expect` is `('subtree', name)` for a definition that is replaced or edited, or `('container', name)` for code that is inserted into a class or module.
    """
    changed, added, removed = diff
    kind, name = expect
    bad: list[str] = []
    if kind == "subtrees":
        # several places in several definitions (one per line of `name`): a change is
        # unexpected only when no one of the definitions accounts for it
        per_name = [
            unexpected_changes(
                ("container" if one == MODULE_UNIT else "subtree", one),
                diff,
            )
            for one in name.split("\n")
        ]
        return [
            item for item in per_name[0] if all(item in other for other in per_name)
        ]
    if kind == "subtree":
        parent = parent_unit(name)
        renamed = name in removed

        def inside(qual: str) -> bool:
            return qual == name or qual.startswith(name + ".")

        bad += [
            f"changed {q}"
            for q in changed
            if not inside(q) and not (q == parent and (added or removed))
        ]
        bad += [
            f"added {q}"
            for q in added
            if not inside(q) and not (renamed and parent_unit(q) == parent)
        ]
        bad += [f"removed {q}" for q in removed if not inside(q)]
    else:
        bad += [f"changed {q}" for q in changed if q != name]
        bad += [
            f"added {q}"
            for q in added
            if name != MODULE_UNIT and not q.startswith(name + ".")
        ]
        bad += [f"removed {q}" for q in removed]
    return bad


def new_definition_hint(bad: list[str]) -> str:
    """Return the sentence that says where a new definition goes when the unexpected changes include an added one (empty otherwise)."""
    if not any(item.startswith("added ") for item in bad):
        return ""
    return " A definition that is new belongs in its own change: `code_add_code` (`where` before or after a symbol), or several changes in one `code_apply_changes`."


def meant_text(expect: tuple[str, str]) -> str:
    """Return the sentence that says which part of the file an edit was allowed to change (starts with a space, so it follows another sentence)."""
    kind, name = expect
    if kind == "subtrees":
        return f" The edit covers {', '.join(name.split(chr(10)))}."
    if kind == "container":
        where = "the module level" if name == MODULE_UNIT else f"{name} itself"
        return f" The edit covers {where}, not the other definitions in it."
    return f" The edit covers the definition {name}."


def structure_summary(diff: Diff) -> str:
    """Return a short text of what changed in the structure of a file (`changed: x`), empty without a change in the code."""
    changed, added, removed = diff
    parents = {parent_unit(q) for q in [*added, *removed]}
    changed = [
        q for q in changed if q not in parents
    ]  # a container whose members came or went is not a change of its own
    parts = [
        f"{label}: {', '.join(items[:SHOWN_UNITS])}{' …' if len(items) > SHOWN_UNITS else ''}"
        for label, items in (
            ("changed", changed),
            ("added", added),
            ("removed", removed),
        )
        if items
    ]
    return "; ".join(parts)


def parameter_names(args: ast.arguments) -> list[str]:
    """Return the names of all parameters of a function or lambda: positional-only, positional, keyword-only, `*args` and `**kwargs`."""
    return [
        a.arg
        for a in (
            *args.posonlyargs,
            *args.args,
            *args.kwonlyargs,
            args.vararg,
            args.kwarg,
        )
        if a is not None
    ]


def imported_module(node: ast.ImportFrom, rel: str) -> str:
    """Return the dotted module of a `from … import` (a relative import resolved from the folder of the file `rel`)."""
    if not node.level:
        return node.module or ""
    package = rel.split("/")[:-1]
    base = package[: max(len(package) - (node.level - 1), 0)]
    return ".".join([*base, *([node.module] if node.module else [])])


def name_positions(text: str, name: str) -> list[tuple[int, int]]:
    """Return (line index, column) of every code occurrence of an identifier: names, attributes, definitions, arguments, keywords, imports."""
    tree = ast.parse(text)
    lines = text.splitlines()
    found: set[tuple[int, int]] = set()

    def add(line: int, byte_col: int) -> None:
        if not 0 <= line < len(lines):
            return
        col = len(
            lines[line].encode("utf-8")[:byte_col].decode("utf-8", "ignore"),
        )  # columns of the syntax tree are UTF-8 byte offsets
        if lines[line][col : col + len(name)] == name:
            found.add((line, col))

    for node in ast.walk(tree):
        if isinstance(node, ast.Name) and node.id == name:
            add(node.lineno - 1, node.col_offset)
        elif (
            isinstance(node, ast.Attribute)
            and node.attr == name
            and node.end_lineno is not None
        ):
            add(node.end_lineno - 1, (node.end_col_offset or 0) - len(name.encode()))
        elif (
            isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef)
            and node.name == name
        ):
            match = re.search(
                rf"\b(?:def|class)\s+({re.escape(name)})\b",
                lines[node.lineno - 1],
            )
            if match:
                found.add((node.lineno - 1, match.start(1)))
        elif (isinstance(node, ast.arg | ast.keyword) and node.arg == name) or (
            isinstance(node, ast.alias) and node.name == name and node.asname is None
        ):
            add(node.lineno - 1, node.col_offset)
    return sorted(found)


def constant_docstrings(tree: ast.AST) -> set[int]:
    """Return the ids of the nodes that are docstrings (of a module, class or function)."""
    found: set[int] = set()
    for node in ast.walk(tree):
        if (
            isinstance(
                node,
                ast.Module | ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef,
            )
            and node.body
            and isinstance(node.body[0], ast.Expr)
            and isinstance(node.body[0].value, ast.Constant)
        ):
            found.add(id(node.body[0].value))
    return found


def as_record(value: Any) -> dict[str, Any]:  # noqa: ANN401 - JSON data of the cache
    """Return a value of the cache as a record, or an empty one."""
    return value if isinstance(value, dict) else {}
