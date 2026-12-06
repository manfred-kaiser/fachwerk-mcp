# Copyright 2026 Manfred Kaiser. Released under the MIT license.
"""`fachwerk-mcp init`: connect a client to the server for one project (the command line asks for each client before it calls this).

The command writes only the entry of the client (its own configuration, never a file of the project's code) and is safe to run again: an entry that exists is
left as it is unless `--force` is given. A client whose file cannot be edited safely (comments in the JSON, a settings file shared with other tools) gets the
entry printed instead, with the place it goes to.
"""

from __future__ import annotations

import json
import os
import shlex
import shutil
import subprocess  # nosec B404
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final

from fachwerk_mcp.clients import config_lines

#: client -> the program whose presence on the PATH shows that the client is installed
PROGRAMS: Final = {
    "claude-code": "claude",
    "codex": "codex",
    "opencode": "opencode",
    "cursor": "cursor",
    "vscode": "code",
    "zed": "zed",
}
#: client -> the configuration file in the project folder (the others are global or edited by a command)
PROJECT_FILES: Final = {
    "cursor": (".cursor/mcp.json",),
    "vscode": (".vscode/mcp.json",),
    "opencode": ("opencode.jsonc", "opencode.json"),
}
SECONDS: Final = 30.0
STATUS_DONE: Final = "configured"
STATUS_PRESENT: Final = "already configured"
STATUS_MANUAL: Final = "manual step"
STATUS_FAILED: Final = "failed"


@dataclass(frozen=True)
class Outcome:
    """What `init` did for one client."""

    client: str
    status: str
    text: str

    @property
    def ok(self) -> bool:
        """Tell whether the client is connected afterwards (or needs a step the text names)."""
        return self.status != STATUS_FAILED


#: client -> what `init` does for it, in one phrase (shown when the user is asked)
EFFECTS: Final = {
    "claude-code": "runs `claude mcp add-json` (this project, only for you)",
    "codex": "appends a table to the Codex configuration in your home folder (all projects)",
    "opencode": "creates or extends opencode.jsonc in the project",
    "cursor": "creates or extends .cursor/mcp.json in the project",
    "vscode": "creates or extends .vscode/mcp.json in the project",
    "zed": "prints the entry and writes nothing",
}


def detected() -> list[str]:
    """Return the clients whose program is on the PATH, in the order of `config_lines.CLIENTS`."""
    return [
        client
        for client in config_lines.CLIENTS
        if shutil.which(PROGRAMS[client]) is not None
    ]


def _merge(existing: dict[str, Any], new: dict[str, Any], *, force: bool) -> bool:
    """Put the entries of `new` into `existing` (nested tables are merged); return whether something changed. A value that exists stays unless `force`."""
    changed = False
    for key, value in new.items():
        held = existing.get(key)
        if isinstance(value, dict) and isinstance(held, dict):
            changed = _merge(held, value, force=force) or changed
        elif key not in existing or (force and held != value):
            existing[key] = value
            changed = True
    return changed


def _write_atomic(path: Path, text: str) -> None:
    """Write a file in one step (a half-written configuration of a client is worse than none)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(
        "w", encoding="utf-8", dir=path.parent, delete=False, suffix=".tmp"
    ) as handle:
        handle.write(text)
    Path(handle.name).replace(path)


def _json_file(client: str, project: Path, *, force: bool, dry_run: bool) -> Outcome:
    """Add the entry to the JSON file of the client in the project (created when it is missing)."""
    names = PROJECT_FILES[client]
    path = next(
        (project / name for name in names if (project / name).is_file()),
        project / names[0],
    )
    document: dict[str, Any] = json.loads(config_lines.stdio_config(client))
    where = path.relative_to(project).as_posix()
    if path.is_file():
        try:
            existing = json.loads(path.read_text(encoding="utf-8"))
        except ValueError:
            existing = None
        if not isinstance(existing, dict):
            return Outcome(
                client,
                STATUS_MANUAL,
                f"{where} has comments or is not a JSON object, so it is not edited. Add this to it:\n{json.dumps(document, indent=2)}",
            )
        if not _merge(existing, document, force=force):
            return Outcome(client, STATUS_PRESENT, f"{where} has the entry")
        document = existing
    if dry_run:
        return Outcome(client, STATUS_DONE, f"would write {where}")
    _write_atomic(path, json.dumps(document, indent=2) + "\n")
    return Outcome(client, STATUS_DONE, f"wrote {where}")


def codex_file() -> Path:
    """Return the configuration file of Codex (`CODEX_HOME` or `~/.codex`)."""
    base = os.environ.get("CODEX_HOME")
    return (Path(base) if base else Path.home() / ".codex") / "config.toml"


def _codex(*, force: bool, dry_run: bool) -> Outcome:
    """Append the table of the server to the Codex configuration; an existing table stays (a table cannot be edited in place without a TOML writer)."""
    path = codex_file()
    header = f"[mcp_servers.{config_lines.SERVER_KEY}]"
    text = path.read_text(encoding="utf-8") if path.is_file() else ""
    if header in text:
        if force:
            return Outcome(
                "codex",
                STATUS_MANUAL,
                f"{path} has the table {header}; replace it by hand with:\n{config_lines.codex()}",
            )
        return Outcome("codex", STATUS_PRESENT, f"{path} has the table")
    if dry_run:
        return Outcome("codex", STATUS_DONE, f"would append the table to {path}")
    separator = "" if not text or text.endswith("\n\n") else "\n"
    _write_atomic(path, text + separator + config_lines.codex())
    return Outcome("codex", STATUS_DONE, f"appended the table to {path}")


def _run(command: list[str], project: Path) -> tuple[int, str]:
    """Run a command of the client in the project folder; return its exit code and output."""
    try:
        done = subprocess.run(  # noqa: S603  # nosec B603 - the client program found on the PATH, arguments fixed
            command,
            cwd=project,
            capture_output=True,
            text=True,
            timeout=SECONDS,
            check=False,
            stdin=subprocess.DEVNULL,
        )
    except (OSError, subprocess.SubprocessError) as error:
        return 1, f"{type(error).__name__}: {error}"
    return done.returncode, (done.stdout + done.stderr).strip()


def _claude(project: Path, *, user: bool, force: bool, dry_run: bool) -> Outcome:
    """Add the server with `claude mcp add-json` (scope `local`: this project, only for the user; `--user`: every project)."""
    program = shutil.which("claude")
    add = config_lines.claude_add_json(
        config_lines.claude_code_entry(),
        scope="user" if user else "",
    )
    if program is None:
        return Outcome(
            "claude-code",
            STATUS_MANUAL,
            f"`claude` is not on the PATH. Run: {shlex.join(add)}",
        )
    code, _ = _run([program, "mcp", "get", config_lines.SERVER_KEY], project)
    if code == 0 and not force:
        return Outcome("claude-code", STATUS_PRESENT, "`claude mcp get` finds it")
    if dry_run:
        return Outcome("claude-code", STATUS_DONE, f"would run: {shlex.join(add)}")
    if code == 0:
        _run([program, "mcp", "remove", config_lines.SERVER_KEY], project)
    code, output = _run([program, *add[1:]], project)
    if code != 0:
        return Outcome(
            "claude-code", STATUS_FAILED, f"{shlex.join(add)} failed: {output[:300]}"
        )
    return Outcome("claude-code", STATUS_DONE, f"ran: {shlex.join(add)}")


def configure(
    client: str,
    project: Path,
    *,
    user: bool = False,
    force: bool = False,
    dry_run: bool = False,
) -> Outcome:
    """Connect one client to the server for `project`; `user` makes it hold for every project where the client allows it, `dry_run` only says what would be done."""
    match client:
        case "claude-code":
            return _claude(project, user=user, force=force, dry_run=dry_run)
        case "codex":
            return _codex(force=force, dry_run=dry_run)
        case "cursor" | "vscode" | "opencode":
            return _json_file(client, project, force=force, dry_run=dry_run)
        case "zed":
            return Outcome(
                "zed",
                STATUS_MANUAL,
                f"{config_lines.destination('zed')}. Add this to it:\n{config_lines.zed()}",
            )
    msg = f"unknown client {client!r}; use one of {', '.join(config_lines.CLIENTS)}"
    raise ValueError(msg)
