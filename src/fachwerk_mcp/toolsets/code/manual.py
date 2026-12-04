# Copyright 2026 The Fachwerk authors. Released under the MIT license.
"""The manual on demand (`fachwerk_info`): short topics, so that the tool descriptions do not have to carry them.

The texts that explain the whole server (order of work, what the checks mean, limits) live here and are fetched by the model when it needs them, not sent with
every request.
"""

from __future__ import annotations

from typing import Final

from fachwerk_mcp.code.ty_guide import GENERIC_GUIDE

LIMITS: Final = (
    "Answers are cut at {max_chars} characters (`FACHWERK_MCP_MAX_CHARS` changes it) and a call runs for at most {seconds} seconds. Calls of one project run one after the "
    "other. No links, no secret files (`.env`, keys, tokens), no paths outside the project, nothing inside `.git`. Tests run only in the sandbox (no network, "
    "only the project folder writable). The server runs no shell commands and gives no git information: for those use the client itself or a separate MCP server."
)

#: topic -> (what it is about, the text)
TOPICS: Final[dict[str, tuple[str, str]]] = {
    "tools": (
        "order of work and which tool for what",
        (
            "Order: 1. code_project_overview (layout, test command, style, check commands). 2. Find and read with code_find_symbol, code_outline, code_read_symbol, "
            "code_grep and code_find_references instead of whole files. 3. Change through symbols: code_replace_symbol (a whole definition), code_replace_in_symbol "
            "(one place inside it), code_add_code (a new definition), code_apply_changes (several changes, all or nothing), code_rename_symbol, code_delete_symbol, "
            "code_move_file. 4. Read the report after every change: it names the checks that ran and what they found; fix open findings at once and do not format "
            "by hand. 5. code_run_tests (level run), code_check_changed at the end. Names inside the texts of tools and messages are written without the prefix `code_`."
        ),
    ),
    "python": (
        "rules for Python code",
        (
            "The style comes from the project (code_project_overview summarizes pyproject.toml: line length, rule set, type checking). New definitions get type hints and "
            "a docstring like their neighbours; imports stay at the top and follow the project's way; change existing Python files through symbols, do not rewrite them "
            "whole; move files only with code_move_file (it adjusts the imports); run the tests of the module after a change. "
            "The write tools take only Python files (.py, .pyi); other files (pyproject.toml, documentation, scripts) are changed with the tools of the client, "
            "read_file and code_grep read them."
        ),
    ),
    "checks": (
        "the write gate and its reports",
        (
            "Every change goes through the write gate: syntax (against the lowest Python version of the project), structure (nothing outside what was meant), "
            "a fixed set of ruff rules and security rules. A new syntax error, a new serious ruff finding or a new insecure pattern prevents the write, and the text says why; "
            "advice never blocks. Nothing is formatted or fixed for you: the text is written as you sent it. code_check checks "
            "one file without changing it and names the interpreter that ran; code_check_changed checks every changed file. A report always names the checks that "
            "ran and those that could not. Unresolved imports: look at the interpreter (server_info) and set it in the user configuration "
            '(`[projects."<folder>"] python`).'
        ),
    ),
    "setup": (
        "set up ty for the project (required; the server does nothing without it)",
        GENERIC_GUIDE,
    ),
    "profiles": (
        "profiles and levels",
        (
            "The level of the token (read, write, run) is the upper limit; a profile only restricts: read (read only), plan (read only, may propose settings), edit (change code, "
            "no tests), auto (everything, the tools do not report themselves as destructive). The profile comes from the user configuration of the project "
            '(`[projects."<folder>"] profile`, `read_only`, `exclude_tools`). server_info names the effective profile.'
        ),
    ),
    "projects": (
        "several projects",
        (
            "The server knows a list of allowed project folders. Every tool takes an optional `project` (a folder name, or an absolute path of an allowed folder or one "
            "of its git worktrees); it may be left out when the server serves one project. Each project has its own index, language servers, and interpreter; "
            "nothing is shared between projects."
        ),
    ),
    "limits": ("limits of the server", LIMITS),
}


def topic_list() -> str:
    """Return the topics with one line each."""
    lines = [f"- {name}: {about}" for name, (about, _text) in TOPICS.items()]
    lines.append("- start: get to know a project (with its overview)")
    return "\n".join(lines)


def limits_text(max_chars: int, seconds: float) -> str:
    """Return the text about the limits of the server with the values in force."""
    return LIMITS.replace("{max_chars}", f"{max_chars:,}").replace(
        "{seconds}", f"{seconds:g}"
    )


def answer(
    topic: str,
    overview: str | None = None,
    *,
    max_chars: int = 40_000,
    seconds: float = 150.0,
) -> str:
    """Return the text of a topic; the list of topics for an empty or unknown one. `start` adds the overview of the project (`overview`) when given."""
    key = topic.strip().lower()
    if key == "start":
        head = (
            "For every change to a Python file, use the code_* write tools (code_edit_file, code_replace_symbol, code_apply_changes, ...), not an editor, shell redirects, sed or scripts: "
            "only the write tools check a change before it is written. "
            "Getting to know a project: 1. the overview below, 2. the central files with code_outline, 3. note the test command "
            "and the style from the overview."
        )
        if overview is None:
            return head + " The overview is code_project_overview."
        return f"{head}\n\nOverview:\n{overview}"
    if key == "limits":
        return limits_text(max_chars, seconds)
    if key in TOPICS:
        return TOPICS[key][1]
    prefix = f"Unknown topic {topic!r}. " if topic.strip() else ""
    return f"{prefix}Topics of fachwerk_info:\n{topic_list()}"
