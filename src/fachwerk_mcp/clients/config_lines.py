# Copyright 2026 Manfred Kaiser. Released under the MIT license.
"""Configuration lines that register the server with Claude Code, Codex, Cursor, VS Code and Zed.

Two ways to connect:

* **stdio**: the client starts `uvx fachwerk-mcp stdio` itself (`stdio_config`); without `uvx` on the PATH the entry uses the absolute path of the
  `fachwerk-mcp` script of this installation instead (`launcher`). The default level `write` needs no flag; `--level <x>` is added only when it differs.
* **HTTP**: a running `fachwerk-mcp serve` (`http_config`); the client sends a bearer token. The functions take the token as an argument and write a
  placeholder when none is given, so a token never ends up in a file by accident.

The formats follow the documentation of each client. Every function returns the text; nothing is written anywhere.
"""

from __future__ import annotations

import json
import shlex
import shutil
import sys
from pathlib import Path
from typing import TYPE_CHECKING, Final

from fachwerk_mcp.settings import DEFAULT_LEVEL

if TYPE_CHECKING:
    from collections.abc import Sequence

SERVER_KEY: Final = "fachwerk"
PROGRAM: Final = "uvx"
PACKAGE: Final = "fachwerk-mcp"
DEFAULT_URL: Final = "http://127.0.0.1:8808/mcp"
OPENCODE_SCHEMA: Final = "https://opencode.ai/config.json"
TOKEN_PLACEHOLDER: Final = "<token>"  # noqa: S105 - a placeholder, not a credential
TOKEN_ENV: Final = (
    "FACHWERK_MCP_TOKEN"  # noqa: S105 - the name of an environment variable
)
CLIENTS: Final = ("opencode", "claude-code", "codex", "cursor", "vscode", "zed")

#: where the entry goes, per client
DESTINATIONS: Final = {
    "claude-code": "Claude Code: run the command (it writes ~/.claude.json; add --scope project for .mcp.json in the project).",
    "codex": "Codex CLI: ~/.codex/config.toml",
    "cursor": "Cursor: .cursor/mcp.json in the project or ~/.cursor/mcp.json",
    "opencode": "OpenCode: opencode.jsonc in the project (`opencode mcp add` writes to the global configuration; see its --help)",
    "vscode": "VS Code: .vscode/mcp.json in the project",
    "zed": "Zed: settings.json (section context_servers)",
}


def _json(data: object) -> str:
    """Write data as indented JSON."""
    return json.dumps(data, indent=2)


def _literal(value: object) -> str:
    """Write a string or a list of strings as a TOML literal (a JSON string is a valid TOML basic string)."""
    return json.dumps(value)


def launcher() -> list[str]:
    """Return the words that start the server: `uvx fachwerk-mcp` when `uvx` is on the PATH, else the absolute path of the `fachwerk-mcp` script of this installation (the one next to the running interpreter, else the first on the PATH)."""
    if shutil.which(PROGRAM):
        return [PROGRAM, PACKAGE]
    own = Path(sys.executable).parent / PACKAGE
    found = shutil.which(PACKAGE)
    if own.is_file() or not found:
        return [str(own)]
    return [str(Path(found).absolute())]


def launcher_note() -> str:
    """Return the line that says why the entry does not use `uvx` (empty when it does)."""
    command = launcher()
    return "" if command[0] == PROGRAM else f"{PROGRAM} not found, using {command[0]}"


def stdio_command(level: str = DEFAULT_LEVEL, roots: Sequence[str] = ()) -> list[str]:
    """Return the command a client runs to start the server over stdio (`--root` for each project root given: one server, several projects)."""
    command = [*launcher(), "stdio"]
    if level != DEFAULT_LEVEL:
        command += ["--level", level]
    for root in roots:
        command += ["--root", root]
    return command


def serve_command(host: str | None = None, port: int | None = None) -> list[str]:
    """Return the command that starts the HTTP daemon (`--host` and `--port` only when given)."""
    command = [PACKAGE, "serve"]
    if host:
        command += ["--host", host]
    if port is not None:
        command += ["--port", str(port)]
    return command


def _entry(level: str, roots: Sequence[str] = ()) -> dict[str, object]:
    command = stdio_command(level, roots)
    return {"command": command[0], "args": command[1:]}


def _bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def claude_code_entry(
    level: str = DEFAULT_LEVEL, roots: Sequence[str] = ()
) -> dict[str, object]:
    """Return the stdio entry for Claude Code: `alwaysLoad` keeps the tools in the context from the first turn.

    Claude Code otherwise loads the tools of a server only when the model searches for them, and in a measured comparison the model then never searched for the
    reading tools: it answered a question about callers with four text searches, six turns and about 1,000 output tokens; with `alwaysLoad` it used one
    `code_read` call with view refs, two turns and 170 tokens.
    """
    command = stdio_command(level, roots)
    return {
        "type": "stdio",
        "command": command[0],
        "args": command[1:],
        "alwaysLoad": True,
    }


def claude_add_json(entry: dict[str, object], *, scope: str = "") -> list[str]:
    """Return the `claude mcp add-json` command that stores `entry` (`scope`: `local`, `user` or `project`; empty: the default, `local`)."""
    scoped = ["--scope", scope] if scope else []
    return ["claude", "mcp", "add-json", *scoped, SERVER_KEY, json.dumps(entry)]


# ----- stdio ------------------------------------------------------------------------------------------------------------------------------------
def claude_code(level: str = DEFAULT_LEVEL, roots: Sequence[str] = ()) -> str:
    """Return the `claude mcp add-json` command for stdio."""
    return shlex.join(claude_add_json(claude_code_entry(level, roots)))


def codex(level: str = DEFAULT_LEVEL, roots: Sequence[str] = ()) -> str:
    """Return the `config.toml` section for stdio."""
    entry = _entry(level, roots)
    return f"[mcp_servers.{SERVER_KEY}]\ncommand = {_literal(entry['command'])}\nargs = {_literal(entry['args'])}\n"


def cursor(level: str = DEFAULT_LEVEL, roots: Sequence[str] = ()) -> str:
    """Return the `mcp.json` content for stdio."""
    return _json({"mcpServers": {SERVER_KEY: _entry(level, roots)}})


def vscode(level: str = DEFAULT_LEVEL, roots: Sequence[str] = ()) -> str:
    """Return the `.vscode/mcp.json` content for stdio."""
    return _json({"servers": {SERVER_KEY: {"type": "stdio", **_entry(level, roots)}}})


def zed(level: str = DEFAULT_LEVEL, roots: Sequence[str] = ()) -> str:
    """Return the `context_servers` setting for stdio."""
    return _json({"context_servers": {SERVER_KEY: _entry(level, roots)}})


def opencode(level: str = DEFAULT_LEVEL, roots: Sequence[str] = ()) -> str:
    """Return the `opencode.jsonc` content for stdio."""
    return _json(
        {
            "$schema": OPENCODE_SCHEMA,
            "mcp": {
                "servers": {
                    SERVER_KEY: {
                        "type": "local",
                        "command": stdio_command(level, roots),
                    },
                },
            },
        },
    )


# ----- HTTP -------------------------------------------------------------------------------------------------------------------------------------
def claude_code_http(url: str = DEFAULT_URL, token: str = TOKEN_PLACEHOLDER) -> str:
    """Return the `claude mcp add-json` command for the HTTP daemon."""
    entry: dict[str, object] = {
        "type": "http",
        "url": url,
        "headers": {"Authorization": f"Bearer {token}"},
        "alwaysLoad": True,
    }
    return shlex.join(claude_add_json(entry))


def codex_http(url: str = DEFAULT_URL) -> str:
    """Return the `config.toml` section for the HTTP daemon; Codex reads the token from the environment variable `FACHWERK_MCP_TOKEN`."""
    return f"[mcp_servers.{SERVER_KEY}]\nurl = {_literal(url)}\nbearer_token_env_var = {_literal(TOKEN_ENV)}\n"


def cursor_http(url: str = DEFAULT_URL, token: str = TOKEN_PLACEHOLDER) -> str:
    """Return the `mcp.json` content for the HTTP daemon."""
    return _json(
        {"mcpServers": {SERVER_KEY: {"url": url, "headers": _bearer(token)}}},
    )


def vscode_http(url: str = DEFAULT_URL, token: str = TOKEN_PLACEHOLDER) -> str:
    """Return the `.vscode/mcp.json` content for the HTTP daemon."""
    return _json(
        {
            "servers": {
                SERVER_KEY: {"type": "http", "url": url, "headers": _bearer(token)},
            },
        },
    )


def zed_http(url: str = DEFAULT_URL, token: str = TOKEN_PLACEHOLDER) -> str:
    """Return the `context_servers` setting for the HTTP daemon."""
    return _json(
        {"context_servers": {SERVER_KEY: {"url": url, "headers": _bearer(token)}}},
    )


def opencode_http(url: str = DEFAULT_URL, token: str = TOKEN_PLACEHOLDER) -> str:
    """Return the `opencode.jsonc` content for the HTTP daemon (OAuth is switched off: the server uses a bearer token)."""
    return _json(
        {
            "$schema": OPENCODE_SCHEMA,
            "mcp": {
                "servers": {
                    SERVER_KEY: {
                        "type": "remote",
                        "url": url,
                        "oauth": False,
                        "headers": _bearer(token),
                    },
                },
            },
        },
    )


def stdio_config(
    client: str, level: str = DEFAULT_LEVEL, roots: Sequence[str] = ()
) -> str:
    """Return the stdio entry for `client` (one of `CLIENTS`); `roots` are project roots written into it as `--root`."""
    match client:
        case "claude-code":
            return claude_code(level, roots)
        case "codex":
            return codex(level, roots)
        case "cursor":
            return cursor(level, roots)
        case "vscode":
            return vscode(level, roots)
        case "opencode":
            return opencode(level, roots)
        case "zed":
            return zed(level, roots)
    msg = f"unknown client {client!r}; use one of {', '.join(CLIENTS)}"
    raise ValueError(msg)


def http_config(
    client: str,
    url: str = DEFAULT_URL,
    token: str = TOKEN_PLACEHOLDER,
) -> str:
    """Return the entry for `client` (one of `CLIENTS`) that connects to the HTTP daemon at `url`."""
    match client:
        case "claude-code":
            return claude_code_http(url, token)
        case "codex":
            return codex_http(url)
        case "cursor":
            return cursor_http(url, token)
        case "vscode":
            return vscode_http(url, token)
        case "opencode":
            return opencode_http(url, token)
        case "zed":
            return zed_http(url, token)
    msg = f"unknown client {client!r}; use one of {', '.join(CLIENTS)}"
    raise ValueError(msg)


def destination(client: str) -> str:
    """Return a line that says where the entry of `client` goes."""
    try:
        return DESTINATIONS[client]
    except KeyError:
        msg = f"unknown client {client!r}; use one of {', '.join(CLIENTS)}"
        raise ValueError(msg) from None
