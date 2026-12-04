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
    if not has_imports and not has_docstring:
        index = comment_header_end(lines)
    return min(index, len(lines)), has_imports, has_docstring


def comment_header_end(lines: list[str]) -> int:
    """Return the number of lines of the comment header at the top of a file (a shebang, a coding line, a licence): comment lines followed by a blank line; 0 when the first code stands directly below the comments (they belong to it)."""
    end = 0
    while end < len(lines) and lines[end].startswith("#"):
        end += 1
    if end and end < len(lines) and lines[end].strip():
        return 0
    return end


def future_position(tree: ast.Module, lines: list[str]) -> tuple[int, bool]:
    """Return `(index, has_future)` for a new `from __future__` import: below the last one, else below the docstring or comment header."""
    body = list(tree.body)
    index = comment_header_end(lines)
    if (
        body
        and isinstance(body[0], ast.Expr)
        and isinstance(body[0].value, ast.Constant)
        and isinstance(body[0].value.value, str)
    ):
        index = body[0].end_lineno or body[0].lineno
        body = body[1:]
    has_future = False
    for node in body:
        if not (isinstance(node, ast.ImportFrom) and node.module == "__future__"):
            break
        index = node.end_lineno or node.lineno
        has_future = True
    return min(index, len(lines)), has_future


def import_only(source: str) -> list[ast.Import | ast.ImportFrom] | None:
    """Return the statements of `source` when it holds nothing but imports (at least one), else None."""
    try:
        body = ast.parse(source).body
    except SyntaxError:
        return None
    found = [n for n in body if isinstance(n, ast.Import | ast.ImportFrom)]
    return found if found and len(found) == len(body) else None


def _keys(node: ast.Import | ast.ImportFrom) -> list[tuple[str, int, str, str | None]]:
    """Return what an import binds: `(module, level, name, alias)` per name."""
    module, level = (
        (node.module or "", node.level) if isinstance(node, ast.ImportFrom) else ("", 0)
    )
    return [(module, level, a.name, a.asname) for a in node.names]


def missing_imports(tree: ast.Module, new: list[ast.Import | ast.ImportFrom]) -> str:
    """Return the text of the imports in `new` the top level of `tree` does not hold yet (a statement that is partly there keeps only its new names); empty when all are there."""
    have = {
        key
        for node in tree.body
        if isinstance(node, ast.Import | ast.ImportFrom)
        for key in _keys(node)
    }
    out: list[str] = []
    for node in new:
        fresh = [
            alias
            for alias, key in zip(node.names, _keys(node), strict=True)
            if key not in have
        ]
        if len(fresh) == len(node.names):
            out.append(ast.unparse(node))
        elif fresh:
            node.names = fresh
            out.append(ast.unparse(node))
    return "\n".join(out)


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


def _indent_of(line: str) -> int:
    """Return the number of leading spaces of a line."""
    return len(line) - len(line.lstrip(" "))


def remove_lines(lines: list[str], start: int, end: int, indent: int) -> list[str]:
    """Return `lines` without the lines `start` to `end` (1-based, inclusive) of a definition at column `indent`, with the blank lines at the gap set to the number the text had around it.

    The larger of the two gaps stays (two at module level, one between methods). The blank lines go entirely at the start and at the end of the file, directly below the line that opens the block, and above the end of a block the definition closed (there the gap below stays).
    """
    above, below = lines[: start - 1], lines[end:]
    gap_above = len(above) - len(_strip_blank(above))
    gap_below = len(below) - len(_strip_blank(below, leading=True))
    code_above = above[: len(above) - gap_above]
    code_below = below[gap_below:]
    if not code_below or not code_above:
        return [*code_above, *code_below]
    last, following = code_above[-1], code_below[0]
    if _indent_of(following) < indent:
        gap = gap_below
    elif last.rstrip().endswith(":") and _indent_of(last) < indent:
        gap = 0
    else:
        gap = max(gap_above, gap_below)
    return [*code_above, *([""] * gap), *code_below]


def _strip_blank(lines: list[str], *, leading: bool = False) -> list[str]:
    """Return `lines` without the blank lines at the start (`leading`) or at the end."""
    kept = list(lines)
    while kept and not kept[0 if leading else -1].strip():
        kept.pop(0 if leading else -1)
    return kept
