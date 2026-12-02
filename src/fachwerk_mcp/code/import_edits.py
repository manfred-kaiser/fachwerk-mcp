# Copyright 2026 The Fachwerk authors. Released under the MIT license.
"""Imports that change when a module moves to another folder or gets another name (C10): relative imports, `from package import module` across packages, and the relative imports inside the moved file.

All paths here are lists of folder and module names relative to the project (`["blog", "models"]` for `blog/models.py`), so the result does not depend on how the index names modules.
"""

from __future__ import annotations

import ast
import re

#: the first line of a `from` statement up to the word `import`
FROM_HEAD = re.compile(
    r"^(?P<lead>\s*from\s+)(?P<module>\.*[\w.]*)(?P<tail>\s+import\b)"
)


def module_parts(rel: str) -> list[str]:
    """Return the names of a Python file path without the suffix."""
    return rel.removesuffix(".py").split("/")


def resolve_from(
    package: list[str], level: int, module: str | None
) -> list[str] | None:
    """Return the full path of what `from <dots><module> import` names, seen from a file in `package`; None when it leads above the project."""
    if level > len(package) + 1:
        return None
    base = package[: len(package) - (level - 1)] if level else []
    return [*base, *(module.split(".") if module else [])]


def relative_spec(package: list[str], target: list[str]) -> str | None:
    """Return the text after `from ` that names `target` from a file in `package` (`.`, `..util`, `.models`); None when they share no folder."""
    common = 0
    while (
        common < len(package)
        and common < len(target)
        and package[common] == target[common]
    ):
        common += 1
    if common == 0 and package:
        return None
    return "." * (len(package) - common + 1) + ".".join(target[common:])


def parse_with_lines(source: str) -> tuple[ast.Module, list[str]] | None:
    """Return the syntax tree of `source` and its lines with their line endings; None when the text does not parse."""
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return None
    return tree, source.splitlines(keepends=True)


def _replace_head(lines: list[str], node: ast.ImportFrom, spec: str) -> bool:
    """Put `spec` (the text after `from`) into the first line of the statement; False when the line has another shape."""
    row = node.lineno - 1
    matched = FROM_HEAD.match(lines[row])
    if not matched:
        return False
    lines[row] = (
        matched.group("lead")
        + spec
        + matched.group("tail")
        + lines[row][matched.end() :]
    )
    return True


def _module_import(
    new_package: list[str], new_leaf: str, old_leaf: str, alias: str | None
) -> str:
    """Return the statement that imports the moved module `new_leaf` from `new_package` under the name the file used before."""
    name = alias or (old_leaf if old_leaf != new_leaf else "")
    suffix = f" as {name}" if name else ""
    if new_package:
        return f"from {'.'.join(new_package)} import {new_leaf}{suffix}"
    return f"import {new_leaf}{suffix}"


def rewrite_importer(
    source: str,
    package: list[str],
    old: list[str],
    new: list[str],
) -> str:
    """Return the text of a file in `package` with its relative imports and its `from package import module` pointed at the moved module (`old` and `new` are module paths); anything else stays."""
    parsed = parse_with_lines(source)
    if parsed is None:
        return source
    tree, lines = parsed
    old_package, new_package = old[:-1], new[:-1]
    for node in ast.walk(tree):
        if not isinstance(node, ast.ImportFrom):
            continue
        target = resolve_from(package, node.level, node.module)
        if target is None:
            continue
        if node.level and target == old:
            spec = relative_spec(package, new)
            if spec:
                _replace_head(lines, node, spec)
        elif (
            target == old_package
            and old_package != new_package
            and len(node.names) == 1
            and node.names[0].name == old[-1]
            and node.end_lineno == node.lineno
        ):
            alias = node.names[0].asname
            if node.level:
                spec = relative_spec(package, new_package)
                if spec is None:
                    continue
                name = alias or (old[-1] if old[-1] != new[-1] else "")
                text = f"from {spec} import {new[-1]}" + (f" as {name}" if name else "")
            else:
                text = _module_import(new_package, new[-1], old[-1], alias)
            indent = lines[node.lineno - 1][: node.col_offset]
            lines[node.lineno - 1] = (
                f"{indent}{text}\n"
                if lines[node.lineno - 1].endswith("\n")
                else f"{indent}{text}"
            )
    return "".join(lines)


def rewrite_moved(source: str, old: list[str], new: list[str]) -> str:
    """Return the text of the module that moves from `old` to `new` with its relative imports pointed at the same modules as before."""
    old_package, new_package = old[:-1], new[:-1]
    if old_package == new_package:
        return source
    parsed = parse_with_lines(source)
    if parsed is None:
        return source
    tree, lines = parsed
    for node in ast.walk(tree):
        if not isinstance(node, ast.ImportFrom) or not node.level:
            continue
        target = resolve_from(old_package, node.level, node.module)
        if target is None:
            continue
        spec = relative_spec(new_package, target) or ".".join(target)
        _replace_head(lines, node, spec or ".")
    return "".join(lines)
