# Copyright 2026 Manfred Kaiser. Released under the MIT license.
"""Hint text and hook template for Claude Code.

The symbolic code tools only help when the agent uses them. Claude Code reads whole files by habit; a hook can stop that and point to the symbol tools.
Hooks are only a suggestion: this module returns the text and the template, it writes nothing into the settings of the project or of the user (a hook
starts a command, so the owner of the settings decides where it goes).
"""

from __future__ import annotations

import json
import shlex

DEFAULT_SERVER = "fachwerk"
HOOK_FILE = ".claude/hooks/prefer_symbols.py"

#: The hook script: stands alone (standard library only), reads the call of Claude Code on standard input and stops a read of a whole Python file.
#: `{prefix}` becomes the prefix Claude Code gives the tools of the server (`mcp__<server>__`).
HOOK_SCRIPT = '''\
#!/usr/bin/env python3
"""PreToolUse hook: stop reading a whole Python file and point to the symbol tools (a reminder, not a lock)."""

import json
import sys

data = json.load(sys.stdin)
args = data.get("tool_input") or {}
path = str(args.get("file_path", ""))
if data.get("tool_name") == "Read" and path.endswith(".py") and not args.get("offset") and not args.get("limit"):
    sys.stderr.write(
        "Do not read whole Python files: {prefix}code_read with the file gives its outline, with a name or path:Class.method one definition. "
        "Read a whole file only with offset and limit.\\n",
    )
    sys.exit(2)
'''

HINT_TEXT = """\
Code tools ({server}): order is overview, symbols, change, check.
- Start with code_read (no target: the project overview), then use code_find and code_read instead of reading whole files.
- Read one definition with code_read and change it with code_replace_symbol or code_replace_in_symbol; write whole files only for new files.
- After every change read the check of the tool (format, lint, types); run the matching tests yourself with the tools of your client (the server runs no tests).
"""


def tool_prefix(server: str) -> str:
    """Return the prefix Claude Code puts before the tool names of the MCP server `server`."""
    return f"mcp__{server}__"


def hook_script(server: str = DEFAULT_SERVER) -> str:
    """Return the hook script with the tool names of the server `server`."""
    return HOOK_SCRIPT.replace("{prefix}", tool_prefix(server))


def hook_settings() -> str:
    """Return the `hooks` entry for `.claude/settings.json` (the script lives in `HOOK_FILE` of the project)."""
    command = f'python3 "$CLAUDE_PROJECT_DIR/{HOOK_FILE}"'
    hook = {"type": "command", "command": command}
    matcher = {"matcher": "Read", "hooks": [hook]}
    return json.dumps({"hooks": {"PreToolUse": [matcher]}}, indent=2)


def render(server: str = DEFAULT_SERVER) -> str:
    """Return the whole template for the server `server`: hint text, hook script and settings entry, with a note on where each part goes."""
    quoted = shlex.quote(HOOK_FILE)
    parts = [
        "# Nothing of this is written anywhere; you decide where it goes (a hook starts a command).",
        "",
        "# --- 1. Hint text (for CLAUDE.md in the project) ---",
        HINT_TEXT.replace("{server}", server).rstrip("\n"),
        "",
        f"# --- 2. Hook script (save as {quoted} in the project) ---",
        hook_script(server).rstrip("\n"),
        "",
        "# --- 3. Entry for .claude/settings.json (section hooks) ---",
        hook_settings(),
    ]
    return "\n".join(parts)
