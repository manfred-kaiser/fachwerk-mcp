# Copyright 2026 The Fachwerk authors. Released under the MIT license.
"""Where `add_code` puts new code in a file when it is not next to a named definition (C5): the import block and the comments that belong to a definition."""

from __future__ import annotations

import ast


def import_block_position(tree: ast.Module, lines: list[str]) -> tuple[int, bool, bool]:
    """Return `(index, has_imports, has_docstring)` for new imports: `index` is the number of lines above the insertion (below the last import of the block at the top of the file, else below the docstring, else 0)."""
    body = list(tree.body)
    index = 0
    has_docstring = False
    if (
        body
        and isinstance(body[0], ast.Expr)
        and isinstance(body[0].value, ast.Constant)
        and isinstance(body[0].value.value, str)
    ):
        index = body[0].end_lineno or body[0].lineno
        has_docstring = True
        body = body[1:]
    has_imports = False
    for node in body:
        if not isinstance(node, ast.Import | ast.ImportFrom):
            break
        index = node.end_lineno or node.lineno
        has_imports = True
    return min(index, len(lines)), has_imports, has_docstring


def comment_block_start(lines: list[str], index: int, indent: int) -> int:
    """Return the index of the first line of the comment block that stands directly above line `index` at the same indentation (`index` itself when there is none)."""
    start = index
    while start > 0:
        above = lines[start - 1]
        if above.strip().startswith("#") and len(above) - len(above.lstrip()) == indent:
            start -= 1
        else:
            break
    return start
