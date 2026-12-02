# Copyright 2026 The Fachwerk authors. Released under the MIT license.
"""Moving one function or class from a module into another (C10): the text of both modules, the imports the moved code needs, and the imports of the other files that name it.

Pure functions on texts; the toolbox reads the files, runs every changed file through the write gate and writes all or nothing.
"""

from __future__ import annotations

import ast
from dataclasses import dataclass, field

from fachwerk_mcp.code.import_edits import (
    parse_with_lines,
    relative_spec,
    resolve_from,
)
from fachwerk_mcp.code.insert import comment_block_start, import_block_position
from fachwerk_mcp.code.pyast import node_span
from fachwerk_mcp.code.search import source_lines

DEFINITIONS = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)


@dataclass
class MovePlan:
    """The result of `plan_move`: the new texts of both modules and what was added to them."""

    old_text: str
    new_text: str
    added: list[str] = field(default_factory=list)
    kept_in_old: bool = False


def _record_import(
    node: ast.Import | ast.ImportFrom, imports: dict[str, ast.stmt]
) -> None:
    """Remember the names an import statement binds."""
    if isinstance(node, ast.Import):
        for alias in node.names:
            imports[alias.asname or alias.name.split(".")[0]] = node
    else:
        for alias in node.names:
            if alias.name != "*":
                imports[alias.asname or alias.name] = node


def _defined_in(node: ast.stmt) -> set[str]:
    """Return the names a top-level statement defines (a definition or an assignment)."""
    if isinstance(node, DEFINITIONS):
        return {node.name}
    if isinstance(node, ast.Assign):
        return {
            n.id for t in node.targets for n in ast.walk(t) if isinstance(n, ast.Name)
        }
    if isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
        return {node.target.id}
    return set()


def top_level_names(tree: ast.Module) -> tuple[dict[str, ast.stmt], set[str]]:
    """Return (name, the import statement that binds it) and the names defined at the top level of a module (also in `if` and `try` blocks for the imports)."""
    imports: dict[str, ast.stmt] = {}
    defined: set[str] = set()

    def visit(body: list[ast.stmt], *, nested: bool) -> None:
        for node in body:
            if isinstance(node, ast.Import | ast.ImportFrom):
                _record_import(node, imports)
            elif isinstance(node, ast.If | ast.Try):
                visit(node.body, nested=True)
                visit(node.orelse, nested=True)
                for handler in getattr(node, "handlers", []):
                    visit(handler.body, nested=True)
            elif not nested:
                defined.update(_defined_in(node))

    visit(tree.body, nested=False)
    return imports, defined


def loaded_names(node: ast.AST) -> set[str]:
    """Return every simple name that appears in a piece of code."""
    return {n.id for n in ast.walk(node) if isinstance(n, ast.Name)}


def import_statement(
    node: ast.stmt,
    name: str,
    old_package: list[str],
    new_package: list[str],
) -> str | None:
    """Return the statement that imports `name` the way `node` of the old module does, for a module in `new_package` (a relative import keeps pointing at the same module)."""
    if isinstance(node, ast.Import):
        for alias in node.names:
            if (alias.asname or alias.name.split(".")[0]) == name:
                return f"import {alias.name}" + (
                    f" as {alias.asname}" if alias.asname else ""
                )
        return None
    if not isinstance(node, ast.ImportFrom):
        return None
    module = node.module or ""
    if node.level:
        target = resolve_from(old_package, node.level, node.module)
        if target is None:
            return None
        module = relative_spec(new_package, target) or ".".join(target)
    for alias in node.names:
        if (alias.asname or alias.name) == name:
            return f"from {module} import {alias.name}" + (
                f" as {alias.asname}" if alias.asname else ""
            )
    return None


def insert_imports(text: str, statements: list[str]) -> str:
    """Return `text` with the import statements below its last import (or below its docstring)."""
    if not statements:
        return text
    lines = source_lines(text)
    index, has_imports, has_docstring = import_block_position(ast.parse(text), lines)
    block = list(statements)
    if not has_imports:
        if has_docstring and index:
            block = ["", *block]
        if index < len(lines):
            block = [*block, ""]
    return "\n".join([*lines[:index], *block, *lines[index:]]) + "\n"


def _needed_imports(
    node: ast.AST,
    symbol: str,
    old_names: tuple[dict[str, ast.stmt], set[str]],
    new_names: tuple[dict[str, ast.stmt], set[str]],
    packages: tuple[list[str], list[str]],
) -> tuple[list[str], list[str]]:
    """Return the import statements the moved code needs in the new module, and the names it takes from the rest of the old module."""
    imports, defined = old_names
    new_imports, new_defined = new_names
    needed: list[str] = []
    from_old: list[str] = []
    for name in sorted(loaded_names(node) - {symbol}):
        if name in new_defined or name in new_imports:
            continue
        if name in imports:
            statement = import_statement(imports[name], name, *packages)
            if statement and statement not in needed:
                needed.append(statement)
        elif name in defined:
            from_old.append(name)
    return needed, from_old


def plan_move(
    old_text: str,
    new_text: str,
    symbol: str,
    old_parts: list[str],
    new_parts: list[str],
    old_dotted: str,
    new_dotted: str,
) -> MovePlan | str:
    """Return the texts after moving `symbol` from the old module to the new one, or the reason why it cannot be done."""
    try:
        tree = ast.parse(old_text)
        new_tree = ast.parse(new_text)
    except SyntaxError as error:
        return f"A module is not valid Python ({error.msg}, line {error.lineno}). Nothing was changed."
    node = next(
        (n for n in tree.body if isinstance(n, DEFINITIONS) and n.name == symbol),
        None,
    )
    if node is None:
        return f"{symbol} is not a function or class at module level of this file (methods and nested definitions cannot be moved). Nothing was changed."
    imports, defined = top_level_names(tree)
    new_imports, new_defined = top_level_names(new_tree)
    if symbol in new_defined or symbol in new_imports:
        return f"{symbol} already exists in the target file. Nothing was changed."
    lines = source_lines(old_text)
    start, end = node_span(node)
    first = comment_block_start(lines, start - 1, 0)
    cut = lines[first:end]
    rest = [*lines[:first], *lines[end:]]
    while rest and rest[-1] == "":
        rest.pop()
    rest_text = "\n".join(rest) + "\n" if rest else ""
    needed, from_old = _needed_imports(
        node,
        symbol,
        (imports, defined),
        (new_imports, new_defined),
        (old_parts[:-1], new_parts[:-1]),
    )
    kept = symbol in loaded_names(ast.parse(rest_text))
    if kept and from_old:
        return (
            f"{symbol} needs {', '.join(from_old)} from this file and is still used here: after the move both modules would import each other. "
            "Resolve the dependency first (for example by moving the names it uses along). Nothing was changed."
        )
    if from_old:
        needed.append(f"from {old_dotted} import {', '.join(from_old)}")
    if kept:
        rest_text = insert_imports(rest_text, [f"from {new_dotted} import {symbol}"])
    body = source_lines(new_text)
    while body and body[-1] == "":
        body.pop()
    moved = [*body, "", "", *cut] if body else list(cut)
    return MovePlan(
        rest_text,
        insert_imports("\n".join(moved) + "\n", needed),
        needed,
        kept,
    )


def render_from(indent: str, module: str, names: list[ast.alias]) -> str:
    """Return one `from module import names` statement line (without the line ending)."""
    listed = ", ".join(a.name + (f" as {a.asname}" if a.asname else "") for a in names)
    return f"{indent}from {module} import {listed}"


def retarget_importer(
    source: str,
    package: list[str],
    symbol: str,
    old_parts: list[str],
    new_parts: list[str],
    pairs: list[tuple[str, str]],
) -> str:
    """Return the text of a file with `from old import symbol` pointed at the new module (other names of the statement stay); `pairs` are the dotted names (old, new) under which the module is imported."""
    parsed = parse_with_lines(source)
    if parsed is None:
        return source
    tree, lines = parsed
    found: list[tuple[ast.ImportFrom, str]] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.ImportFrom) or not any(
            a.name == symbol for a in node.names
        ):
            continue
        if node.level:
            if resolve_from(package, node.level, node.module) == old_parts:
                found.append(
                    (node, relative_spec(package, new_parts) or ".".join(new_parts)),
                )
        else:
            for old_name, new_name in pairs:
                if node.module == old_name:
                    found.append((node, new_name))
                    break
    for node, target in sorted(found, key=lambda item: item[0].lineno, reverse=True):
        row, last = node.lineno - 1, (node.end_lineno or node.lineno)
        indent = lines[row][: node.col_offset]
        ending = "\n" if lines[last - 1].endswith("\n") else ""
        moved = [a for a in node.names if a.name == symbol]
        others = [a for a in node.names if a.name != symbol]

        module = "." * node.level + (node.module or "")
        rows = [render_from(indent, target, moved)]
        if others:
            rows.insert(0, render_from(indent, module, others))
        lines[row:last] = [f"{text}\n" for text in rows[:-1]] + [rows[-1] + ending]
    return "".join(lines)
