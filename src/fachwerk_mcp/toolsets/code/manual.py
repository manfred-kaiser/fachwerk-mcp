# Copyright 2026 The Fachwerk authors. Released under the MIT license.
"""The manual on demand (`fachwerk_info`): short topics, so that the tool descriptions do not have to carry them.

The texts that explain the whole server (order of work, what the checks mean, limits) live here and are fetched by the model when it needs them, not sent with
every request.
"""

from __future__ import annotations

from typing import Final

LIMITS: Final = (
    "Answers are cut at {max_chars} characters (`FACHWERK_MCP_MAX_CHARS` changes it) and a call runs for at most {seconds} seconds. Calls of one project run one after the "
    "other. No links, no secret files (`.env`, keys, tokens), no paths outside the project, nothing inside `.git`. Commands run only in the sandbox (no network, "
    "only the project folder writable)."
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
            "by hand. 5. code_run_tests (level run), code_git_diff at the end. Names inside the texts of tools and messages are written without the prefix `code_`."
        ),
    ),
    "python": (
        "rules for Python code",
        (
            "The style comes from the project (code_project_overview summarizes pyproject.toml: line length, rule set, type checking). New definitions get type hints and "
            "a docstring like their neighbours; imports stay at the top and follow the project's way; change existing Python files through symbols, do not rewrite them "
            "whole; move files only with code_move_file (it adjusts the imports); run the tests of the module after a change."
        ),
    ),
    "checks": (
        "the write gate and its reports",
        (
            "Every change goes through the write gate: syntax, structure (nothing outside what was meant), safe fixes, formatter, lint, types. A new syntax or name "
            "error (in strict mode also a new type error) prevents the write, and the text says why. `formatted: yes` means: do not format by hand. code_check checks "
            "one file without changing it and names the interpreter that ran; code_check_changed checks every changed file. A report always names the checks that "
            "ran and those that could not. Unresolved imports: look at the interpreter (server_info) and set it in the user configuration "
            '(`[projects."<folder>"] python`).'
        ),
    ),
    "memories": (
        "notes that last across conversations (memory_*)",
        (
            "memory_list shows the notes, memory_read reads one, memory_write creates or replaces one, memory_edit changes one place, memory_delete removes one. Names: "
            "lower case letters, digits, `_ . -`; `global/<name>` holds for all projects. Notes live in the state folder of the user, not in the project, and never reach "
            "a commit. At most 20,000 characters and 100 notes per scope. Never secrets: such texts are refused."
        ),
    ),
    "profiles": (
        "profiles and levels",
        (
            "The level of the token (read, write, run) is the upper limit; a profile only restricts: read (read only), plan (read and write notes), edit (change code, "
            "no commands), auto (everything, the tools do not report themselves as destructive). The profile comes from the user configuration of the project "
            '(`[projects."<folder>"] profile`, `read_only`, `exclude_tools`). server_info names the effective profile.'
        ),
    ),
    "projects": (
        "several projects",
        (
            "The server knows a list of allowed project folders. Every tool takes an optional `project` (a folder name, or an absolute path of an allowed folder or one "
            "of its git worktrees); it may be left out when the server serves one project. Each project has its own index, language servers, interpreter and notes; "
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
            "Getting to know a project: 1. memory_list (earlier notes), 2. the overview below, 3. the central files with code_outline, 4. note the test command "
            "and the style from the overview, 5. keep what matters with memory_write."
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
