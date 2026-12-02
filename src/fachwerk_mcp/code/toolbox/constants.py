# Copyright 2026 The Fachwerk authors. Released under the MIT license.
"""Limits, patterns and tool name tables shared by the toolbox modules.

Nothing here depends on the rest of the toolbox: the topic modules import what they need from this module.
"""

from __future__ import annotations

import re

MAX_OUTPUT = 8000
#: the most files that are opened in the language server besides the one asked about, when it looks for references (it only searches open files)
LSP_NEIGHBOURS = 40
#: most definitions of one name that `find_references` follows one by one (more: a search by name)
MAX_TARGETS = 30
REFERENCES_SHOWN = 60
REFERENCES_MAYBE = 20
#: the most a tool may be asked to return with its parameter `max_chars`
MAX_LIMIT = 30_000
READ_LINES = 200
LONG_DEFINITION = 150
LARGE_PY_LINES = 150
NOISY_LINES = 40
GREP_MAX_SHOWN = 40
GREP_PER_FILE = 10
GREP_PER_DEFINITION = 4
NOTES_LIMIT = 2000
MAX_NAMES = 5
FOLLOW_LIMIT = 600
#: a line of an import statement (also the name lines inside the brackets of a long one)
IMPORT_LINE = re.compile(r"\s*(from\b.*\bimport\b|import\b|\w+(\s+as\s+\w+)?,?\s*$)")
FOLLOW_UNITS = 3
FOLLOW_USES = 5
FOLLOW_TESTS = 4
FOLLOW_SCANNED = 12
MAX_CHANGES = 20
MAX_BATCH_FILES = 10
#: groups of changes that `undo_changes` can take back (the newest ones)
MAX_HISTORY = 30
#: new files that git_diff with a path shows as a diff, and their most lines
MAX_NEW_DIFFS = 5
MAX_NEW_LINES = 300
#: most files with remaining uses that a deletion lists (the text then counts the rest)
STILL_FILES = 20
#: most files whose imports are checked after a deletion or a move
IMPORT_CHECK_FILES = 40
#: most broken imports listed (the text then counts the rest)
IMPORT_PROBLEMS_SHOWN = 12
#: most project base classes followed to find an inherited member
MAX_ANCESTORS = 30
MAX_BATCH_CHARS = 100_000
#: most files `replace_in_files` changes in one call
MAX_REPLACE_FILES = 30
BATCH_REPORT = 5000
#: most files `check_changed` reports on in one call
MAX_CHECKED = 12

#: what the tools that refuse or fail while writing add to their message, and what the batch code looks for (see `NOTHING_WRITTEN`)
NOTHING_WRITTEN_TEXT = "Nothing was written."
BATCH_TOOLS: dict[str, tuple[tuple[str, ...], tuple[str, ...]]] = {
    # name: (required fields, optional fields) besides `tool` and `path`
    "replace_symbol": (("symbol", "new_source"), ()),
    "replace_in_symbol": (
        ("symbol", "old_string", "new_string"),
        ("mode", "allow_multiple"),
    ),
    "add_code": (("new_source",), ("symbol", "where")),
    "edit_file": (("old_string", "new_string"), ("mode", "allow_multiple")),
    "write_file": (("content",), ()),
}
SECRET_NAME = re.compile(r"KEY|TOKEN|SECRET|PASSWORD", re.IGNORECASE)
NOTHING_WRITTEN = re.compile(r"\s*Nothing was written\.")
DEFINITION_LINE = re.compile(r"^\s*(async\s+def|def|class)\s")
NOISY_FILE = re.compile(
    r"(^|/)(CHANGELOG|CHANGES|HISTORY|NEWS|LICENSE|COPYING|NOTICE|AUTHORS)[^/]*$|\.(lock|map|svg|csv|ipynb)$|\.min\.(js|css)$|package-lock\.json$|(^|/)(dist|build)/"
    r"|(^|/)(pyproject\.toml|setup\.cfg|tox\.ini|noxfile\.py|Makefile|Dockerfile|\.pre-commit-config\.ya?ml|requirements[^/]*\.(txt|in)|MANIFEST\.in)$|(^|/)\.github/workflows/",
    re.IGNORECASE,
)
WRITE_BY_SCRIPT = re.compile(
    r"\bsed\s+(-[A-Za-z]*i|--in-place)|\bperl\s+-[A-Za-z]*i|python[\d.]*\b.*(write_text\(|\.write\(|open\([^)]*[\"'][wa]\+?[\"'])",
    re.DOTALL,
)
#: a comment in code a model sent that stands in for code it left out (`# ...`, `# rest of the function unchanged`)
PLACEHOLDER_COMMENT = re.compile(
    r"#\s*(\.\.\.|…)|#.*\b(rest (of|is|stays)|unchanged|remains (as|the same)|existing code|as before)\b",
    re.IGNORECASE,
)

#: the tools that read the code and the repository, in the order they are offered (they need no permission beyond reading)
CODE_READ_TOOLS = (
    "project_overview",
    "list_files",
    "outline",
    "find_symbol",
    "read_symbol",
    "find_references",
    "find_implementations",
    "grep",
    "read_file",
    "find_strings",
    "git_history",
    "git_status",
    "git_diff",
)
#: the tools that only read (a call that repeats gets a hint, a change makes every earlier read stale)
READ_ONLY_TOOLS = (
    *CODE_READ_TOOLS,
    "check_changed",
    "check",
    "lsp_definition",
    "lsp_references",
    "lsp_hover",
    "lsp_symbols",
    "lsp_diagnostics",
    "restart_language_server",
)
WRITE_TOOLS = (
    "replace_symbol",
    "replace_in_symbol",
    "add_code",
    "apply_changes",
    "apply_patch",
    "replace_in_files",
    "rename_symbol",
    "edit_file",
    "write_file",
    "delete_symbol",
    "delete_file",
    "move_file",
    "undo_changes",
    "replace_lines",
    "delete_lines",
    "insert_at_line",
)
#: the tools by line number: not offered unless asked for (`Toolbox.line_tools`), they need the file to be read first
LINE_TOOLS = ("replace_lines", "delete_lines", "insert_at_line")
LSP_TOOLS = (
    "lsp_definition",
    "lsp_references",
    "lsp_hover",
    "lsp_symbols",
    "lsp_diagnostics",
    "restart_language_server",
)
