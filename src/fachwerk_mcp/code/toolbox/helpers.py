# Copyright 2026 The Fachwerk authors. Released under the MIT license.
# ruff: noqa: C901
# pylint: disable=too-many-branches
"""Helpers of the toolbox that need no state: error type, output limits, texts for the model, name and import helpers, the list `changes` of `apply_changes`, atomic writes.

`ToolError` is the one exception of the toolbox: its text goes to the model as the answer of the tool (never a crash of the call). The functions here take values
and return values; the toolbox classes and `FileAccess` build on them.
"""

from __future__ import annotations

import ast
import contextlib
import difflib
import errno
import hashlib
import json
import os
import re
import secrets
import stat
import textwrap
import tomllib
from typing import TYPE_CHECKING, Any

from fachwerk_mcp.code.import_edits import parse_with_lines
from fachwerk_mcp.code.pyast import child_bodies, head_dump, line_opcodes
from fachwerk_mcp.code.toolbox.constants import (
    BATCH_TOOLS,
    MAX_BATCH_CHARS,
    MAX_CHANGES,
    MAX_LIMIT,
    MAX_OUTPUT,
    NOTHING_WRITTEN_TEXT,
)

if TYPE_CHECKING:
    from pathlib import Path


class ToolError(ValueError):
    """A tool cannot do what was asked: the text goes to the model as the answer (never a crash of the call)."""


def output_limit(max_chars: int, default: int = MAX_OUTPUT) -> int:
    """Return the output limit of a call: the parameter `max_chars` (0 = the default) between 500 and `MAX_LIMIT` characters."""
    return default if max_chars <= 0 else min(max(max_chars, 500), MAX_LIMIT)


def clip(text: str, limit: int = MAX_OUTPUT) -> str:
    """Cut a tool result at `limit` characters with a hint: at the end of a line when one lies in the last fifth, else at a space, so no word is cut in half."""
    if len(text) <= limit:
        return text
    floor = limit * 4 // 5
    end = text.rfind("\n", floor, limit + 1)
    if end < 0:
        end = text.rfind(" ", floor, limit + 1)
    if end < 0:
        end = limit
    rest = text.count("\n", end + 1) + 1
    return (
        text[:end].rstrip()
        + f"\n[Output shortened, {rest} more lines; narrow the request]"
    )


def similar_lines(text: str, wanted: str, count: int = 3) -> str:
    """Return the lines of `text` that look most like the first line of `wanted` (for the message when an exact text is not found)."""
    first = next((line.strip() for line in wanted.splitlines() if line.strip()), "")
    rows = {
        line.strip(): number
        for number, line in enumerate(text.splitlines(), start=1)
        if line.strip()
    }
    close = difflib.get_close_matches(first, list(rows), n=count, cutoff=0.5)
    if not close:
        return ""
    return " Similar lines: " + "; ".join(f"{rows[c]}: {c[:80]}" for c in close) + "."


def tolerant_matches(text: str, wanted: str) -> list[tuple[int, int]]:
    """Return the spans of `text` that hold the code `wanted` apart from its layout: spaces, line breaks and indentation between the tokens, and a trailing comma before a closing bracket (the formatter of the gate changes exactly these). Strings and comments stay as they are."""
    tokens = re.findall(
        r"\"\"\".*?\"\"\"|'''.*?'''|\"[^\"\n]*\"|'[^'\n]*'|#[^\n]*|\w+|[^\w\s]",
        wanted,
        re.DOTALL,
    )
    if not tokens:
        return []
    closing = {")", "]", "}"}
    pieces: list[str] = []
    previous = ""
    for token in tokens:
        if pieces:
            # whitespace is required between two words, optional elsewhere
            both_words = bool(re.match(r"\w", token)) and bool(
                re.search(r"\w$", previous),
            )
            pieces.append(r"\s+" if both_words else r"\s*")
        if token in closing:
            if previous == ",":
                pieces[-2] = (
                    "(?:,)?"  # the comma before the bracket may be there or not
                )
            elif pieces:
                pieces.append(r"(?:,\s*)?")
        pieces.append(re.escape(token))
        previous = token
    return [match.span() for match in re.finditer("".join(pieces), text)]


def missing_text_hint(text: str, wanted: str) -> str:
    """Return what to tell the model when the text it wants to replace is not in `text`: the formatter of the gate changes spaces, indentation and line breaks, so a text that differs only in those is named as such; else the most similar lines."""
    squash = re.compile(r"\s+")
    if wanted.strip() and squash.sub("", wanted) in squash.sub("", text):
        return " The text is in the file, but with different spaces, indentation or line breaks (the formatter changes them): read the current version with read_symbol and give it exactly like that."
    return similar_lines(text, wanted)


def format_changes(submitted: str, final: str, limit: int = 8) -> str:
    """Return the lines that the gate changed (formatter, safe fixes) in the text a tool handed in, as `Line N: before -> after`, at most `limit`: the model needs them to give a text exactly as it stands now."""
    old_lines, new_lines = submitted.splitlines(), final.splitlines()
    rows = []
    for tag, i_start, i_end, j_start, j_end in line_opcodes(submitted, final):
        if tag == "equal":
            continue
        if tag == "replace" and i_end - i_start == j_end - j_start:
            pairs = [
                (i, j, i + 1, j + 1)
                for i, j in zip(
                    range(i_start, i_end),
                    range(j_start, j_end),
                    strict=True,
                )
            ]
        else:
            pairs = [(i_start, j_start, i_end, j_end)]
        for first_old, first_new, last_old, last_new in pairs:
            old_part = old_lines[first_old:last_old]
            new_part = new_lines[first_new:last_new]
            old = " / ".join(s.strip() for s in old_part)[:90]
            new = " / ".join(s.strip() for s in new_part)[:90]
            if old_part and new_part and old == new:
                continue  # only the indentation differs: the tools indent themselves
            if not old_part:
                what = f"inserted: {new}" if new.strip(" /") else "blank line inserted"
            elif not new_part:
                what = f"removed: {old}" if old.strip(" /") else "blank line removed"
            else:
                what = f"{old or '(empty)'} -> {new or '(empty)'}"
            rows.append(f"Line {first_new + 1}: {what}")
    more = f"\n(+{len(rows) - limit} more changes)" if len(rows) > limit else ""
    return "\n".join(rows[:limit]) + more


def parts_of(symbol: str) -> list[str]:
    """Return the parts of a name path: `Class.method` and `Class/method` are the same."""
    return [part for part in re.split(r"[./]", symbol.strip()) if part]


def intended_heads(code: str, container: str = "") -> dict[str, str]:
    """Return the signatures (`pyast.head_dump`) of the definitions at the top of a piece of code, by qualified name inside `container`."""
    try:
        tree = ast.parse(textwrap.dedent(code))
    except SyntaxError:
        return {}
    prefix = f"{container}." if container and container != "<module>" else ""
    return {
        prefix + node.name: head_dump(node)
        for node in tree.body
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef)
    }


def test_command(root: Path) -> str:
    """Return the command that runs tests in this project (`pytest`, `python manage.py test`), or an empty string when it is not known."""
    tool: dict[str, Any] = {}
    with contextlib.suppress(OSError, ValueError):
        tool = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8")).get(
            "tool",
            {},
        )
    if "pytest" in tool or (root / "pytest.ini").is_file():
        return "pytest"
    return "python manage.py test" if (root / "manage.py").is_file() else ""


def is_pytest(command: str) -> bool:
    """Tell whether a test command runs pytest (`pytest`, `pytest -x`, `python -m pytest`): its targets are paths, otherwise module names."""
    words = command.split()
    return bool(words) and (
        words[0] == "pytest"
        or words[-2:] == ["-m", "pytest"]
        or words[:3] == ["python", "-m", "pytest"]
    )


def runner_target(command: str, rel: str) -> str:
    """Return the argument that runs one test file: a path for pytest, a module name for the `manage.py test` and `unittest` runners."""
    return rel if is_pytest(command) else rel.removesuffix(".py").replace("/", ".")


def command_for_tests(root: Path, override: str = "") -> str:
    """Return the command that runs the tests: the one the user set for the project (`override`), else the detected one."""
    return override or test_command(root)


def local_use_lines(tree: ast.AST, name: str) -> set[int]:
    """Return the lines where `name` is a local variable, parameter or import alias of a function (not the module level definition of the same name): such a use must not be listed as a use of the definition."""
    lines: set[int] = set()
    for func in ast.walk(tree):
        if not isinstance(func, ast.FunctionDef | ast.AsyncFunctionDef | ast.Lambda):
            continue
        args = func.args
        bound = {
            a.arg
            for a in (*args.posonlyargs, *args.args, *args.kwonlyargs)
            if a.arg == name
        }
        for node in ast.walk(func):
            if isinstance(node, ast.Name) and node.id == name:
                if isinstance(node.ctx, ast.Store | ast.Del):
                    bound.add(name)
            elif isinstance(node, ast.ExceptHandler) and node.name == name:
                bound.add(name)
        if bound:
            lines.update(
                node.lineno
                for node in ast.walk(func)
                if isinstance(node, ast.Name) and node.id == name
            )
    return lines


def use_lines(tree: ast.AST, name: str) -> list[int]:
    """Return the lines where `name` is used by syntax: as a name (not a local variable of a function), as an attribute (`x.name`, the line of the attribute) or in an import."""
    local = local_use_lines(tree, name)
    lines: set[int] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Name) and node.id == name and node.lineno not in local:
            lines.add(node.lineno)
        elif isinstance(node, ast.Attribute) and node.attr == name:
            lines.add(node.end_lineno or node.lineno)
        elif isinstance(node, ast.Import | ast.ImportFrom):
            lines.update(
                alias.lineno
                for alias in node.names
                if name in {alias.name.rsplit(".", 1)[-1], alias.asname}
            )
    return sorted(lines)


def top_level_names(source: str) -> set[str] | None:
    """Return the names a module defines at its top level (definitions, assignments, imports, also inside if and try), or None when that cannot be told (syntax error, `import *`, a module `__getattr__`)."""
    try:
        tree = ast.parse(source)
    except (SyntaxError, ValueError):
        return None
    names: set[str] = set()
    pending: list[list[ast.stmt]] = [tree.body]
    while pending:
        for node in pending.pop():
            if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef):
                if node.name == "__getattr__":
                    return None
                names.add(node.name)
            elif isinstance(node, ast.Import):
                names.update(
                    alias.asname or alias.name.split(".", 1)[0] for alias in node.names
                )
            elif isinstance(node, ast.ImportFrom):
                if any(alias.name == "*" for alias in node.names):
                    return None
                names.update(alias.asname or alias.name for alias in node.names)
            elif isinstance(node, ast.Assign | ast.AnnAssign | ast.AugAssign):
                targets = (
                    node.targets if isinstance(node, ast.Assign) else [node.target]
                )
                names.update(
                    sub.id
                    for target in targets
                    for sub in ast.walk(target)
                    if isinstance(sub, ast.Name)
                )
            elif isinstance(node, ast.TypeAlias) and isinstance(node.name, ast.Name):
                names.add(node.name.id)
            pending.extend(child_bodies(node))
    return names


def module_name(rel: str) -> str:
    """Return the dotted module name of a Python file by its path (`pkg/mod.py` is `pkg.mod`, `pkg/__init__.py` is `pkg`; a leading `src/` is dropped)."""
    parts = rel.removesuffix(".py").split("/")
    if parts and parts[0] == "src" and len(parts) > 1:
        parts = parts[1:]
    if parts and parts[-1] == "__init__":
        parts = parts[:-1]
    return ".".join(parts)


def rewrite_imports(source: str, old: str, new: str) -> str:
    """Return the source with the imports of the module `old` pointed at `new`: `from old import x`, `import old as y` and `from pkg import mod` when the module only gets another name in the same package. Other forms stay (the caller reports what mentions the old name)."""
    parsed = parse_with_lines(source)
    if parsed is None:
        return source
    tree, lines = parsed
    old_pkg, _, old_leaf = old.rpartition(".")
    new_pkg, _, new_leaf = new.rpartition(".")
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.level == 0:
            index = node.lineno - 1
            if node.module == old:
                lines[index] = re.sub(
                    rf"(\bfrom\s+){re.escape(old)}\b",
                    rf"\g<1>{new}",
                    lines[index],
                    count=1,
                )
            elif old_pkg and node.module == old_pkg == new_pkg:
                for alias in node.names:
                    if alias.name == old_leaf:
                        row = alias.lineno - 1
                        lines[row] = re.sub(
                            rf"\b{re.escape(old_leaf)}\b",
                            new_leaf,
                            lines[row],
                            count=1,
                        )
        elif isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name == old and alias.asname:
                    row = alias.lineno - 1
                    lines[row] = re.sub(
                        rf"\b{re.escape(old)}(\s+as\b)",
                        rf"{new}\g<1>",
                        lines[row],
                        count=1,
                    )
    return "".join(lines)


def is_test_path(rel: str) -> bool:
    """Tell whether a path is a test file."""
    return "test" in rel.rsplit("/", 1)[-1] or "/tests/" in "/" + rel


def load_changes(raw: object) -> list[object]:
    """Return the entries of the list `changes` of `apply_changes` (JSON text or a list the model sent directly); `ToolError` when it is no list of 1 to 20 entries."""
    if isinstance(raw, str):
        if len(raw) > MAX_BATCH_CHARS:
            msg = f"changes is too large ({len(raw)} characters, at most {MAX_BATCH_CHARS}). Split it into several calls."
            raise ToolError(msg)
        try:
            raw = json.loads(raw)
        except ValueError as error:
            msg = (
                f"changes is not valid JSON ({str(error)[:80]}). Expected a list like "
                f'[{{"tool": "replace_symbol", "path": "a.py", "symbol": "A.f", "new_source": "..."}}]. {NOTHING_WRITTEN_TEXT}'
            )
            raise ToolError(msg) from None
    if not isinstance(raw, list) or not 1 <= len(raw) <= MAX_CHANGES:
        msg = f"changes must be a list of 1 to {MAX_CHANGES} changes. {NOTHING_WRITTEN_TEXT}"
        raise ToolError(msg)
    return raw


def parse_changes(raw: object) -> list[dict[str, str]]:
    """Check the list `changes` of `apply_changes` strictly and return its entries (`tool`, `path` and the fields of that tool); `ToolError` names the entry that is wrong."""
    items: list[dict[str, str]] = []
    for number, entry in enumerate(load_changes(raw), start=1):
        if not isinstance(entry, dict):
            msg = f"Change {number}: an object with tool and path expected. {NOTHING_WRITTEN_TEXT}"
            raise ToolError(msg)
        tool = entry.get("tool")
        if not isinstance(tool, str) or tool not in BATCH_TOOLS:
            msg = f"Change {number}: tool must be one of {', '.join(BATCH_TOOLS)}. {NOTHING_WRITTEN_TEXT}"
            raise ToolError(msg)
        required, optional = BATCH_TOOLS[tool]
        allowed = {"tool", "path", *required, *optional}
        unknown = sorted(set(entry) - allowed)
        missing = [k for k in ("path", *required) if k not in entry]
        if unknown or missing:
            msg = (
                f"Change {number} ({tool}): "
                + (f"missing: {', '.join(missing)}. " if missing else "")
                + (f"Unknown: {', '.join(unknown)}. " if unknown else "")
                + f"Allowed: {', '.join(sorted(allowed - {'tool'}))}. {NOTHING_WRITTEN_TEXT}"
            )
            raise ToolError(msg)
        if isinstance(entry.get("allow_multiple"), bool):
            entry["allow_multiple"] = "true" if entry["allow_multiple"] else "false"
        bad = [k for k, v in entry.items() if not isinstance(v, str)]
        if bad or not entry["path"].strip():
            msg = f"Change {number} ({tool}): {', '.join(bad) or 'path'} must be a non-empty text. {NOTHING_WRITTEN_TEXT}"
            raise ToolError(msg)
        items.append({k: str(v) for k, v in entry.items()})
    return items


def batch_paths(raw: object) -> list[str]:
    """Return the paths named in a list `changes` without checking anything else (empty when it cannot be read)."""
    try:
        entries = load_changes(raw)
    except ToolError:
        return []
    return [
        str(e["path"])
        for e in entries
        if isinstance(e, dict) and isinstance(e.get("path"), str)
    ]


# --------------------------------------------------------------------------------------------------------------------------- files on disk
def write_atomically(path: Path, data: bytes) -> None:
    """Write a file through a temporary file in the same folder: the target holds either the old or the new content, never a half written one.

    Steps: create the temporary file exclusively (no existing file or link is touched; mode of the old file, else the umask applies), write all bytes, flush to disk, rename over the
    target (`os.replace`), flush the folder. A failure at any step removes the temporary file and leaves the target as it was; `OSError` tells why (no space, no permission).
    """
    mode = None
    with contextlib.suppress(OSError):
        mode = stat.S_IMODE(path.stat().st_mode)
    tmp = path.with_name(f".fw-write-{secrets.token_hex(8)}.tmp")
    fd = os.open(
        tmp,
        os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC,
        0o666,
    )
    try:
        try:
            if mode is not None:
                os.fchmod(fd, mode)
            view = memoryview(data)
            while view:
                view = view[os.write(fd, view) :]
            os.fsync(fd)
        finally:
            os.close(fd)
        tmp.replace(path)
    except BaseException:
        with contextlib.suppress(OSError):
            tmp.unlink()
        raise
    with contextlib.suppress(OSError):
        folder = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(folder)  # the rename itself should survive a crash
        finally:
            os.close(folder)


def os_error_text(rel: str, error: OSError) -> str:
    """Return a message for a file that could not be written: the cause and the next step (no absolute path)."""
    code = error.errno
    if code in (errno.ENOSPC, errno.EDQUOT):
        why = "The disk is full. Free some space and try again; the file is unchanged."
    elif code in (errno.EACCES, errno.EPERM):
        why = "No permission to write. Check the permissions of the file and of its folder (the user of the server needs write access); the file is unchanged."
    elif code == errno.EROFS:
        why = "The file system is read-only; the file is unchanged."
    elif code == errno.ENAMETOOLONG:
        why = "The file name is too long. Choose a shorter name."
    else:
        why = f"{error.strerror or type(error).__name__}; the file is unchanged."
    return f"{rel} cannot be written: {why}"


def file_signature(path: Path) -> tuple[int, int] | None:
    """Return (modification time in ns, size) of a file, None when it does not exist."""
    try:
        info = path.stat()
    except OSError:
        return None
    return info.st_mtime_ns, info.st_size


def content_hash(data: bytes) -> str:
    """Return the hash (SHA-256, hex) of the bytes of a file: what `FileAccess` compares to tell whether a file changed since it was read."""
    return hashlib.sha256(data).hexdigest()


def file_hash(path: Path) -> str | None:
    """Return the content hash of a file, None when it cannot be read (missing, a folder, no permission)."""
    try:
        return content_hash(path.read_bytes())
    except OSError:
        return None
