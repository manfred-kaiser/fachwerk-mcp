# Copyright 2026 Manfred Kaiser. Released under the MIT license.
"""Start Claude Code in headless mode for one run, with or without the server."""

from __future__ import annotations

import json
import subprocess  # nosec B404
from typing import TYPE_CHECKING, Final

from fachwerk_mcp.clients import config_lines
from fachwerk_mcp.measure.tasks import OWN_TOOLS

if TYPE_CHECKING:
    from collections.abc import Sequence
    from pathlib import Path

#: the ways to give the agent its tools: only its own, the server loaded when the model searches for it, the server loaded from the first turn
OWN: Final = "own"
ON_DEMAND: Final = "on-demand"
ALWAYS: Final = "always"
ARMS: Final = (OWN, ON_DEMAND, ALWAYS)
SERVER_TOOLS: Final = "mcp__fachwerk"
STATE_FOLDERS: Final = ("STATE", "CONFIG", "CACHE")


def server_config(arm: str, state: Path, server: str = "") -> str | None:
    """Return the MCP configuration (JSON) for an arm; None for the arm without the server.

    The server gets its own state, configuration and cache folders under `state`, so no run learns from an earlier one. `server` is the program that starts the server (a path); empty takes the entry that `init` writes for this installation.
    """
    if arm == OWN:
        return None
    entry = config_lines.claude_code_entry()
    if server:
        entry["command"] = server
        entry["args"] = ["stdio"]
    entry["env"] = {
        f"XDG_{name}_HOME": str(state / name.lower()) for name in STATE_FOLDERS
    }
    if arm == ON_DEMAND:
        entry.pop("alwaysLoad", None)
    return json.dumps({"mcpServers": {config_lines.SERVER_KEY: entry}})


def command(
    prompt: str,
    *,
    model: str,
    arm: str,
    allow: Sequence[str],
    config: Path | None,
    budget: float,
) -> list[str]:
    """Return the command of one run; `config` is the file with the MCP configuration of the arm (None: no server)."""
    tools = [*OWN_TOOLS, *allow, *([SERVER_TOOLS] if arm != OWN else [])]
    words = [
        "claude",
        "-p",
        prompt,
        "--model",
        model,
        "--output-format",
        "stream-json",
        "--verbose",
        "--max-budget-usd",
        f"{budget:g}",
        "--permission-mode",
        "acceptEdits",
        "--setting-sources",
        "project",
        "--no-session-persistence",
        "--allowedTools",
        ",".join(tools),
        "--strict-mcp-config",
    ]
    if config is not None:
        words += ["--mcp-config", str(config)]
    return words


def run(
    words: Sequence[str],
    folder: Path,
    seconds: float,
    *,
    stderr_to: Path | None = None,
) -> tuple[str, str]:
    """Run the agent in `folder`; return its output and a status: `ok`, `timeout`, or what went wrong.

    What the agent wrote to stderr is saved to `stderr_to` when that is given.
    """
    try:
        done = subprocess.run(  # noqa: S603  # nosec B603 - the program is Claude Code, started by name
            list(words),
            cwd=folder,
            capture_output=True,
            text=True,
            timeout=seconds,
            check=False,
            stdin=subprocess.DEVNULL,
        )
    except subprocess.TimeoutExpired as error:
        # the output of a run that timed out can be bytes or missing
        partial = [
            (
                part.decode("utf-8", errors="replace")
                if isinstance(part, bytes)
                else part or ""
            )
            for part in (error.stdout, error.stderr)
        ]
        if stderr_to is not None:
            stderr_to.write_text(partial[1], encoding="utf-8")
        return partial[0], "timeout"
    except OSError as error:
        return "", f"cannot start claude: {error.strerror or error}"
    if stderr_to is not None:
        stderr_to.write_text(done.stderr or "", encoding="utf-8")
    return done.stdout, "ok" if done.returncode == 0 else f"exit {done.returncode}"
