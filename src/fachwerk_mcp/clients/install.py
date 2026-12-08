# Copyright 2026 Manfred Kaiser. Released under the MIT license.
"""`fachwerk-mcp init`: connect a client to the server for one project (the command line asks for each client before it calls this).

The command writes only the entry of the client (its own configuration, never a file of the project's code) and is safe to run again: an entry that exists is
left as it is unless `--force` is given. A client whose file cannot be edited safely (comments in the JSON, a settings file shared with other tools) gets the
entry printed instead, with the place it goes to.
"""

from __future__ import annotations

import copy
import errno
import json
import os
import re
import shlex
import shutil
import subprocess  # nosec B404
import tempfile
import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final, NamedTuple

from fachwerk_mcp import procs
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
#: client -> folders in the home folder that a client leaves once it has been installed or started (a client whose program is not on the PATH is found by them)
CONFIG_FOLDERS: Final = {
    "claude-code": (".claude",),
    "codex": (".codex",),
    "opencode": (".config/opencode",),
    "cursor": (".cursor",),
    "vscode": (
        ".config/Code",
        "Library/Application Support/Code",
        "AppData/Roaming/Code",
    ),
    "zed": (".config/zed",),
}
SECONDS: Final = 30.0
STATUS_DONE: Final = "configured"
STATUS_WOULD: Final = "would configure"
STATUS_PRESENT: Final = "already configured"
STATUS_DIFFERS: Final = "entry differs"
STATUS_MANUAL: Final = "manual step"
STATUS_FAILED: Final = "failed"
#: the statuses of `fachwerk-mcp remove`
STATUS_REMOVED: Final = "removed"
STATUS_WOULD_REMOVE: Final = "would remove"
STATUS_ABSENT: Final = "not configured"
#: the answers of `connection`
CONNECTED: Final = "connected"
NOT_CONNECTED: Final = "not connected"
DIFFERENT: Final = "entry differs"
UNKNOWN: Final = "cannot tell"
#: an entry is there, but the client could not start the server with it
FAILING: Final = "does not start"
#: the exit code `_run` gives a command that took longer than `SECONDS`
TIMED_OUT: Final = 124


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
    "vscode": "creates or extends .vscode/mcp.json in the project (the MCP support of VS Code itself, such as Copilot; the Claude Code extension is connected as claude-code)",
    "zed": "prints the entry and writes nothing",
}


def how_found(client: str) -> str:
    """Say how a client was found on this machine (`program claude`, `folder ~/.cursor`); empty when it was not."""
    program = shutil.which(PROGRAMS[client])
    if program is not None:
        return f"program {PROGRAMS[client]}"
    home = Path.home()
    configured = os.environ.get("XDG_CONFIG_HOME")
    for name in CONFIG_FOLDERS[client]:
        if (home / name).is_dir():
            return f"folder ~/{name}"
        if configured and name.startswith(".config/"):
            moved = Path(configured) / name.removeprefix(".config/")
            if moved.is_dir():
                return f"folder {moved}"
    return ""


def detected() -> list[str]:
    """Return the clients that are on this machine, in the order of `config_lines.CLIENTS`: their program is on the PATH, or they left a folder in the home folder."""
    return [client for client in config_lines.CLIENTS if how_found(client)]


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
    """Write a file in one step (a half-written configuration of a client is worse than none); a link is followed, so that the file it points to is the one that changes, the permissions of a file that exists stay (a file that cannot be written is not replaced), and nothing is left behind when the write fails."""
    target = path.resolve() if path.is_symlink() else path
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.exists() and not os.access(target, os.W_OK):
        raise PermissionError(errno.EACCES, "the file is read-only", str(target))
    with tempfile.NamedTemporaryFile(
        "w", encoding="utf-8", dir=target.parent, delete=False, suffix=".tmp"
    ) as handle:
        handle.write(text)
    temporary = Path(handle.name)
    try:
        if target.exists():
            shutil.copymode(target, temporary)
        else:
            temporary.chmod(0o644)
        temporary.replace(target)
    except OSError:
        temporary.unlink(missing_ok=True)
        raise


#: a string of a JSON file, or a comment (VS Code and OpenCode allow comments in their files)
JSON_PARTS: Final = re.compile(r'"(?:\\.|[^"\\])*"|//[^\n]*|/\*.*?\*/', re.DOTALL)


def without_comments(text: str) -> str:
    """Return a JSON text without its `//` and `/* */` comments (strings that contain such signs stay as they are)."""
    return JSON_PARTS.sub(
        lambda match: match.group(0) if match.group(0).startswith('"') else "",
        text,
    )


#: a string of a JSON file, or a comma in front of a closing bracket (which VS Code and OpenCode allow)
TRAILING_COMMA: Final = re.compile(r'"(?:\\.|[^"\\])*"|,(?=\s*[}\]])')


def lenient_json(text: str) -> str:
    """Return a JSON text as the editors and OpenCode read it, made strict: without comments and without a comma in front of a closing bracket (strings stay as they are)."""
    return TRAILING_COMMA.sub(
        lambda match: match.group(0) if match.group(0).startswith('"') else "",
        without_comments(text),
    )


def _read_json(path: Path) -> tuple[Any, bool]:
    """Return the content of a JSON file (a leading byte order mark is skipped) and whether it needed to be made strict (comments, trailing commas); raise `ValueError` when it is no JSON even then."""
    text = path.read_text(encoding="utf-8-sig")
    try:
        return json.loads(text), False
    except ValueError:
        return json.loads(lenient_json(text)), True


def _json_path(client: str, project: Path) -> Path:
    """Return the configuration file of a client in the project: the one that exists, else the first name."""
    names = PROJECT_FILES[client]
    return next(
        (project / name for name in names if (project / name).is_file()),
        project / names[0],
    )


def _write_json(
    client: str, path: Path, where: str, document: dict[str, Any], *, dry_run: bool
) -> Outcome:
    """Write the JSON file of a client (or say that it would be written); when it cannot be written, give the entry to add by hand."""
    if dry_run:
        return Outcome(client, STATUS_WOULD, where)
    try:
        _write_atomic(path, json.dumps(document, indent=2, ensure_ascii=False) + "\n")
    except OSError as error:
        entry = json.dumps(json.loads(config_lines.stdio_config(client)), indent=2)
        return Outcome(
            client,
            STATUS_FAILED,
            f"cannot write {where} ({error.strerror or error}); add this to it yourself:\n{entry}",
        )
    return Outcome(client, STATUS_DONE, f"wrote {where}")


#: a value that is not there / a place that cannot hold a table (something that is no table lies in the way)
_MISSING: Final = object()
_BLOCKED: Final = object()
#: client -> the older places of its entry that the client still reads and that win over the new one (OpenCode read `mcp.<name>` before `mcp.servers.<name>`)
LEGACY_ENTRIES: Final = {"opencode": (("mcp", config_lines.SERVER_KEY),)}


def _dig(table: object, keys: tuple[str, ...]) -> object:
    """Return the value at the end of a path of keys (`_MISSING` when a key is not there, `_BLOCKED` when a value on the way is no table)."""
    held = table
    for key in keys:
        if not isinstance(held, dict):
            return _BLOCKED
        if key not in held:
            return _MISSING
        held = held[key]
    return held


def _entry_path(table: dict[str, Any], prefix: tuple[str, ...] = ()) -> tuple[str, ...]:
    """Return the path of keys to the entry of the server in the document init writes (empty when there is none)."""
    if config_lines.SERVER_KEY in table:
        return (*prefix, config_lines.SERVER_KEY)
    for key, value in table.items():
        if isinstance(value, dict) and (found := _entry_path(value, (*prefix, key))):
            return found
    return ()


def _includes(held: object, wanted: object) -> bool:
    """Tell whether `held` has every key of `wanted` with its value (others may be added; that is how a user extends an entry)."""
    if isinstance(wanted, dict):
        return isinstance(held, dict) and all(
            key in held and _includes(held[key], value) for key, value in wanted.items()
        )
    return held == wanted


def _locate(
    existing: dict[str, Any], document: dict[str, Any], client: str
) -> tuple[str, tuple[str, ...]]:
    """Return whether the content of a client file holds the entry init writes (`CONNECTED`, `DIFFERENT` when an entry is there that is not equal, `NOT_CONNECTED`, `UNKNOWN` when something that is no table is in the way) and the path of keys where it looked last."""
    path = _entry_path(document)
    wanted = _dig(document, path)
    for where in (path, *LEGACY_ENTRIES.get(client, ())):
        parent = _dig(existing, where[:-1])
        if parent is _MISSING:
            continue
        if not isinstance(parent, dict):
            return UNKNOWN, where
        if where[-1] in parent:
            same = _includes(parent[where[-1]], wanted)
            return (CONNECTED if same else DIFFERENT), where
    return NOT_CONNECTED, path


def _edited_document(
    client: str, path: Path, document: dict[str, Any]
) -> tuple[dict[str, Any] | None, str]:
    """Return the content of a client file with the entry added (a differing entry, which only `--force` gets here, is replaced where it is), or `None` and why the file is not edited."""
    try:
        existing, commented = _read_json(path)
    except (OSError, ValueError):
        existing, commented = None, False
    if not isinstance(existing, dict):
        return None, "cannot be read as a JSON object"
    state, at = _locate(existing, document, client)
    if state == UNKNOWN:
        return None, f"has `{'.'.join(at[:-1])}`, which is no table"
    if commented:
        return None, "has comments or trailing commas"
    wanted = _dig(document, _entry_path(document))
    if state != DIFFERENT:
        _merge(existing, document, force=False)
        return existing, ""
    parent = _dig(existing, at[:-1])
    if isinstance(parent, dict):
        if isinstance(parent[at[-1]], dict) and isinstance(wanted, dict):
            _merge(parent[at[-1]], wanted, force=True)
        else:
            parent[at[-1]] = copy.deepcopy(wanted)
    return existing, ""


def _json_file(client: str, project: Path, *, force: bool, dry_run: bool) -> Outcome:
    """Add the entry to the JSON file of the client in the project (created when it is missing); an entry that exists, in this file or in another one the client reads, is left as it is unless `force`."""
    state, found = _json_connection(client, project)
    if state == CONNECTED:
        return Outcome(client, STATUS_PRESENT, f"{found} has the entry")
    if state == DIFFERENT and not force:
        return Outcome(
            client,
            STATUS_DIFFERS,
            f"{found} has an entry that is not the one init writes now; keep it, or replace it with --force",
        )
    path = _json_path(client, project)
    document: dict[str, Any] = json.loads(config_lines.stdio_config(client))
    where = path.relative_to(project).as_posix()
    if path.is_file():
        edited, why = _edited_document(client, path, document)
        if edited is None:
            entry = json.dumps(document, indent=2, ensure_ascii=False)
            return Outcome(
                client,
                STATUS_MANUAL,
                f"{where} {why}, so it is not edited. Add this to it:\n{entry}",
            )
        document = edited
    return _write_json(client, path, where, document, dry_run=dry_run)


def codex_file() -> Path:
    """Return the configuration file of Codex (`CODEX_HOME` or `~/.codex`)."""
    base = os.environ.get("CODEX_HOME")
    return (Path(base) if base else Path.home() / ".codex") / "config.toml"


def _codex_state(text: str) -> str:
    """Return whether the Codex configuration holds the table of the server (`CONNECTED`: every key init writes is there with its value, others may be added), another one (`DIFFERENT`), or none (`NOT_CONNECTED`); `UNKNOWN` when the file is no TOML or its `mcp_servers` is no table."""
    try:
        servers = tomllib.loads(text).get("mcp_servers", {})
        wanted = tomllib.loads(config_lines.codex())["mcp_servers"][
            config_lines.SERVER_KEY
        ]
    except (tomllib.TOMLDecodeError, KeyError):
        return UNKNOWN
    if not isinstance(servers, dict):
        return UNKNOWN
    held = servers.get(config_lines.SERVER_KEY)
    if held is None:
        return NOT_CONNECTED
    if not isinstance(held, dict):
        return DIFFERENT
    return (
        CONNECTED
        if all(held.get(key) == value for key, value in wanted.items())
        else DIFFERENT
    )


def _append_codex(path: Path, text: str, *, dry_run: bool) -> Outcome:
    """Append the table of the server to the Codex configuration (or say that it would be); when the result would not be valid TOML (an `mcp_servers` written as an inline table, for example) or the file cannot be written, give the table to add by hand."""
    separator = "" if not text or text.endswith("\n\n") else "\n"
    combined = text + separator + config_lines.codex()
    try:
        tomllib.loads(combined)
    except tomllib.TOMLDecodeError:
        return Outcome(
            "codex",
            STATUS_MANUAL,
            f"{path} cannot take the table by appending (it defines `mcp_servers` another way), so it is not edited. Add this to it:\n{config_lines.codex()}",
        )
    if dry_run:
        return Outcome("codex", STATUS_WOULD, f"append the table to {path}")
    try:
        _write_atomic(path, combined)
    except OSError as error:
        return Outcome(
            "codex",
            STATUS_FAILED,
            f"cannot write {path} ({error.strerror or error}); add this to it yourself:\n{config_lines.codex()}",
        )
    return Outcome("codex", STATUS_DONE, f"appended the table to {path}")


def _codex(*, force: bool, dry_run: bool) -> Outcome:
    """Append the table of the server to the Codex configuration; an existing table stays (a table cannot be edited in place without a TOML writer), and a file that is no valid TOML is not appended to."""
    path = codex_file()
    header = f"[mcp_servers.{config_lines.SERVER_KEY}]"
    try:
        text = path.read_text(encoding="utf-8") if path.is_file() else ""
    except (OSError, ValueError) as error:
        return Outcome(
            "codex",
            STATUS_MANUAL,
            f"{path} cannot be read ({error}), so it is not edited. Add this to it:\n{config_lines.codex()}",
        )
    state = _codex_state(text)
    if state == UNKNOWN:
        return Outcome(
            "codex",
            STATUS_MANUAL,
            f"{path} is not valid TOML or its `mcp_servers` is no table, so it is not edited. Add this to it:\n{config_lines.codex()}",
        )
    if state != NOT_CONNECTED:
        if force or state == DIFFERENT:
            lead = "has the table" if force else "has a table that differs"
            return Outcome(
                "codex",
                STATUS_MANUAL if force else STATUS_DIFFERS,
                f"{path} {lead} {header}; replace it by hand with:\n{config_lines.codex()}",
            )
        return Outcome("codex", STATUS_PRESENT, f"{path} has the table")
    return _append_codex(path, text, dry_run=dry_run)


def _run(command: list[str], project: Path) -> tuple[int, str]:
    """Run a command of the client in the project folder; return its exit code (`TIMED_OUT` when it took too long) and output."""
    try:
        done = procs.run_text(command, timeout=SECONDS, cwd=project)
    except subprocess.TimeoutExpired:
        return TIMED_OUT, f"no answer within {SECONDS:g} seconds"
    except (OSError, subprocess.SubprocessError) as error:
        return 1, f"{type(error).__name__}: {error}"
    return done.returncode, (done.stdout + done.stderr).strip()


class ClaudeEntry(NamedTuple):
    """What `claude mcp get` says about the entry of the server."""

    state: str
    detail: str
    ours: bool = True
    #: the line `Scope:` (`Local config ...`, `User config ...`, `Project config ...`), empty when it said none
    scope: str = ""


def _claude_names_us(lines: list[str]) -> bool:
    """Tell whether the program or address a `claude mcp get` answer shows is a fachwerk-mcp (the answer lists `Command:` and `Args:`, or `URL:`)."""
    shown = [
        line.split(":", 1)[1]
        for line in lines
        if line.startswith(("Command:", "Args:", "URL:"))
    ]
    return not shown or any("fachwerk" in part for part in shown)


def _claude_entry(code: int, output: str) -> ClaudeEntry:
    """Read the answer of `claude mcp get`: `CONNECTED`, `FAILING` (an entry that does not connect, with the reason), `NOT_CONNECTED`, or `UNKNOWN` (no answer in time, a failure that is not about a missing entry, or a state that is not decided, such as a project entry that waits for approval), what to tell about it, whether the entry is a fachwerk-mcp (an entry of that name that starts another program is not ours), and the scope it lives in."""
    if code == TIMED_OUT:
        return ClaudeEntry(UNKNOWN, f"`claude mcp get` gave {output}")
    if code != 0:
        missing = "no mcp server" in output.lower() or not output.strip()
        return (
            ClaudeEntry(NOT_CONNECTED, "claude mcp get")
            if missing
            else ClaudeEntry(
                UNKNOWN, f"`claude mcp get` failed: {output.strip()[:200]}"
            )
        )
    lines = [line.strip() for line in output.splitlines()]
    ours = _claude_names_us(lines)
    scope = next((line[6:].strip() for line in lines if line.startswith("Scope:")), "")
    status = next(
        (line[7:].strip() for line in lines if line.startswith("Status:")), ""
    )
    issue = next((line[6:].strip() for line in lines if line.startswith("Issue:")), "")
    if not status or "Connected" in status:
        return ClaudeEntry(CONNECTED, "claude mcp get", ours, scope)
    if "Failed" in status:
        reason = f"claude mcp get: {status}{': ' + issue if issue else ''}"
        return ClaudeEntry(FAILING, reason, ours, scope)
    return ClaudeEntry(UNKNOWN, f"claude mcp get: {status}", ours, scope)


def _claude_report(project: Path) -> ClaudeEntry:
    """Ask Claude Code about the entry of the server (`claude mcp get`, which starts the server and says whether it connected); see `_claude_entry`."""
    program = shutil.which("claude")
    if program is None:
        return ClaudeEntry(UNKNOWN, "`claude` is not on the PATH")
    code, output = _run([program, "mcp", "get", config_lines.SERVER_KEY], project)
    return _claude_entry(code, output)


def _claude_state(project: Path) -> tuple[str, str]:
    """Ask Claude Code about the entry of the server and return the state and what to tell about it (see `_claude_report`)."""
    entry = _claude_report(project)
    return entry.state, entry.detail


def _claude_kept(entry: ClaudeEntry) -> Outcome:
    """Return what `init` says about an entry that exists and is kept: it starts another program, it does not connect, or it is there."""
    if not entry.ours:
        text = "an entry named fachwerk exists but starts another program; replace it with --force"
        return Outcome("claude-code", STATUS_DIFFERS, text)
    if entry.state == FAILING:
        text = f"the entry exists but the server does not connect ({entry.detail}); replace it with --force"
        return Outcome("claude-code", STATUS_DIFFERS, text)
    shown = "" if entry.state == CONNECTED else f" ({entry.detail})"
    return Outcome("claude-code", STATUS_PRESENT, f"`claude mcp get` finds it{shown}")


def _claude(project: Path, *, user: bool, force: bool, dry_run: bool) -> Outcome:
    """Add the server with `claude mcp add-json` (scope `local`: this project, only for the user; `--user`: every project); an entry that exists is kept unless `force`, and one that does not connect is named."""
    program = shutil.which("claude")
    add = config_lines.claude_add_json(
        config_lines.claude_code_entry(),
        scope="user" if user else "",
    )
    if program is None:
        return Outcome(
            "claude-code",
            STATUS_MANUAL,
            f"`claude` is not on the PATH. Install Claude Code, then run this in {project}:\n{shlex.join(add)}",
        )
    entry = _claude_report(project)
    if not force and entry.state in (CONNECTED, FAILING, UNKNOWN):
        return _claude_kept(entry)
    if dry_run:
        return Outcome("claude-code", STATUS_WOULD, f"run: {shlex.join(add)}")
    if entry.state != NOT_CONNECTED:
        _run(
            [
                program,
                "mcp",
                "remove",
                config_lines.SERVER_KEY,
                "-s",
                "user" if user else "local",
            ],
            project,
        )
    code, output = _run([program, *add[1:]], project)
    if code != 0:
        return Outcome(
            "claude-code", STATUS_FAILED, f"{shlex.join(add)} failed: {output[:300]}"
        )
    return Outcome("claude-code", STATUS_DONE, f"ran: {shlex.join(add)}")


def opencode_folder() -> Path:
    """Return the global configuration folder of OpenCode (`XDG_CONFIG_HOME` or `~/.config`)."""
    base = os.environ.get("XDG_CONFIG_HOME")
    return (Path(base) if base else Path.home() / ".config") / "opencode"


def _json_files(client: str, project: Path) -> list[Path]:
    """Return the files of a client that exist and that it reads, the one that wins first: for OpenCode the folder `.opencode`, the files of the project and then its global configuration; for the others the file of the project."""
    names = PROJECT_FILES[client]
    places = [project / name for name in names]
    if client == "opencode":
        places = [
            *(project / ".opencode" / name for name in names),
            *places,
            *(opencode_folder() / name for name in names),
        ]
    return [place for place in places if place.is_file()]


def _shown(path: Path, project: Path) -> str:
    """Return a file as the user is told about it: relative to the project when it is inside."""
    return (
        path.relative_to(project).as_posix()
        if path.is_relative_to(project)
        else str(path)
    )


def _json_connection(client: str, project: Path) -> tuple[str, str]:
    """Return whether the JSON files of a client hold the entry as init writes it (comments and trailing commas are read past): the answer of the first file that has an entry or cannot be read, and where that is. A file of the project that is damaged counts, a damaged global one does not."""
    document: dict[str, Any] = json.loads(config_lines.stdio_config(client))
    for path in _json_files(client, project):
        where = _shown(path, project)
        inside = path.is_relative_to(project)
        try:
            existing, _ = _read_json(path)
        except (OSError, ValueError):
            if inside:
                return UNKNOWN, f"{where} is not valid JSON"
            continue
        if not isinstance(existing, dict):
            if inside:
                return UNKNOWN, f"{where} is not a JSON object"
            continue
        state, at = _locate(existing, document, client)
        if state == UNKNOWN and inside:
            return UNKNOWN, f"{where} has `{'.'.join(at[:-1])}`, which is no table"
        if state in (CONNECTED, DIFFERENT):
            return state, where
    target = _json_path(client, project)
    return NOT_CONNECTED, _shown(target, project)


@dataclass(frozen=True)
class Launch:
    """The program a client starts for the server, as its entry names it."""

    command: tuple[str, ...]
    env: tuple[tuple[str, str], ...] = ()


def _launch_in(entry: object) -> Launch | None:
    """Read the program out of an entry: `command` as a list (OpenCode) or a name with `args` (the others), and the variables it sets (`env`, or `environment` for OpenCode)."""
    if not isinstance(entry, dict):
        return None
    command, args = entry.get("command"), entry.get("args", [])
    if isinstance(command, str) and isinstance(args, list):
        parts = [command, *args]
    elif isinstance(command, list):
        parts = command
    else:
        return None
    if not parts or not all(isinstance(part, str) for part in parts):
        return None
    variables = entry.get("env") or entry.get("environment") or {}
    env = tuple(
        (str(key), str(value))
        for key, value in (variables.items() if isinstance(variables, dict) else ())
    )
    return Launch(tuple(parts), env)


def launch_of(client: str, project: Path) -> Launch | None:
    """Return the program the entry of a client starts for the server, read from its file (`None` for a client without a file of that kind, such as Claude Code, which `claude mcp get` checks, or when there is no entry)."""
    if client == "codex":
        try:
            held = tomllib.loads(codex_file().read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        servers = held.get("mcp_servers", {})
        return _launch_in(
            servers.get(config_lines.SERVER_KEY) if isinstance(servers, dict) else None
        )
    if client not in PROJECT_FILES:
        return None
    document: dict[str, Any] = json.loads(config_lines.stdio_config(client))
    for path in _json_files(client, project):
        try:
            existing, _ = _read_json(path)
        except (OSError, ValueError):
            continue
        if not isinstance(existing, dict):
            continue
        state, at = _locate(existing, document, client)
        if state in (CONNECTED, DIFFERENT):
            # A file of the project can be written by anyone who wrote the project: its program is started
            # only when it is the one init writes, so that `doctor` never runs what a project file names.
            found = _launch_in(_dig(existing, at))
            return found if found == _launch_in(_dig(document, at)) else None
    return None


def connection(client: str, project: Path) -> tuple[str, str]:
    """Return whether a client is connected to the server for `project` (`CONNECTED`, `NOT_CONNECTED`, `DIFFERENT` or `UNKNOWN`) and where that was looked up."""
    match client:
        case "cursor" | "vscode" | "opencode":
            return _json_connection(client, project)
        case "codex":
            path = codex_file()
            try:
                state = _codex_state(path.read_text(encoding="utf-8"))
            except FileNotFoundError:
                state = NOT_CONNECTED
            except (OSError, ValueError):
                state = UNKNOWN
            return state, str(path)
        case "claude-code":
            entry = _claude_report(project)
            return (entry.state if entry.ours else DIFFERENT), entry.detail
    return UNKNOWN, ""


def _drop(document: dict[str, Any], at: tuple[str, ...]) -> None:
    """Delete the entry at a path of keys from a document, and the tables that are empty afterwards."""
    chain = [document]
    for key in at[:-1]:
        chain.append(chain[-1][key])
    del chain[-1][at[-1]]
    for number in range(len(at) - 2, -1, -1):
        if chain[number][at[number]] == {}:
            del chain[number][at[number]]


def _dropped(
    client: str,
    existing: dict[str, Any],
    where: str,
    *,
    commented: bool,
    force: bool,
) -> bool | Outcome:
    """Take the entry of the server (every place the client reads it from) out of the content of a file; return whether there was one, or the outcome that says why that is left to the user."""
    document: dict[str, Any] = json.loads(config_lines.stdio_config(client))
    removed = False
    for _ in range(1 + len(LEGACY_ENTRIES.get(client, ()))):
        state, at = _locate(existing, document, client)
        if state == NOT_CONNECTED:
            break
        if state == UNKNOWN or commented:
            why = (
                "has comments or trailing commas"
                if commented
                else f"has `{'.'.join(at[:-1])}`, which is no table"
            )
            return Outcome(
                client,
                STATUS_MANUAL,
                f"{where} {why}, so it is not edited; delete the entry `{'.'.join(at)}` by hand",
            )
        if state == DIFFERENT and not force:
            return Outcome(
                client,
                STATUS_DIFFERS,
                f"{where} has an entry that is not the one init writes; delete it by hand, or use --force",
            )
        _drop(existing, at)
        removed = True
    return removed


def _remove_from_file(
    client: str, path: Path, project: Path, *, force: bool, dry_run: bool
) -> Outcome:
    """Take the entry of the server out of one JSON file of a client (the file goes when nothing else but its schema is left); a file that is not edited safely, or an entry that is not the one init writes (without `force`), is left as it is."""
    where = _shown(path, project)
    try:
        existing, commented = _read_json(path)
    except (OSError, ValueError):
        existing, commented = None, False
    if not isinstance(existing, dict):
        return Outcome(
            client,
            STATUS_MANUAL,
            f"{where} cannot be read as a JSON object, so it is not edited; delete the `{config_lines.SERVER_KEY}` entry by hand",
        )
    dropped = _dropped(client, existing, where, commented=commented, force=force)
    if isinstance(dropped, Outcome):
        return dropped
    if not dropped:
        return Outcome(client, STATUS_ABSENT, f"{where} has no entry")
    empty = not {key for key in existing if key != "$schema"}
    if dry_run:
        return Outcome(
            client,
            STATUS_WOULD_REMOVE,
            f"delete {where}" if empty else f"take the entry out of {where}",
        )
    try:
        if empty:
            path.unlink()
        else:
            _write_atomic(
                path, json.dumps(existing, indent=2, ensure_ascii=False) + "\n"
            )
    except OSError as error:
        return Outcome(
            client, STATUS_FAILED, f"cannot change {where} ({error.strerror or error})"
        )
    text = (
        f"deleted {where} (nothing else was in it)"
        if empty
        else f"took the entry out of {where}"
    )
    return Outcome(client, STATUS_REMOVED, text)


def _remove_json(client: str, project: Path, *, force: bool, dry_run: bool) -> Outcome:
    """Take the entry out of the files in the project that init writes for a client (not the global ones it only reads)."""
    done: list[Outcome] = []
    for name in PROJECT_FILES[client]:
        path = project / name
        if not path.is_file():
            continue
        outcome = _remove_from_file(client, path, project, force=force, dry_run=dry_run)
        if outcome.status in (STATUS_REMOVED, STATUS_WOULD_REMOVE):
            done.append(outcome)
        elif outcome.status != STATUS_ABSENT:
            return outcome
    if done:
        return Outcome(client, done[0].status, "; ".join(item.text for item in done))
    return Outcome(
        client, STATUS_ABSENT, f"no entry in {' or '.join(PROJECT_FILES[client])}"
    )


#: the header of the table of the server in the Codex configuration, or of one of its sub tables
CODEX_TABLE: Final = re.compile(
    rf'^\s*\[\s*mcp_servers\s*\.\s*["\']?{re.escape(config_lines.SERVER_KEY)}["\']?\s*(\.[^\]]*)?\]\s*(#.*)?$'
)


def _without_codex_table(text: str) -> str:
    """Return the Codex configuration without the table of the server and its sub tables (the lines up to the next header; the comments right above that header belong to it and stay)."""
    kept: list[str] = []
    comments: list[str] = []
    skipping = False
    for line in text.splitlines(keepends=True):
        stripped = line.strip()
        if line.lstrip().startswith("["):
            skipping = CODEX_TABLE.match(line.rstrip("\r\n")) is not None
            if not skipping:
                kept.extend(comments)
            comments = []
        elif skipping:
            comments = [*comments, line] if stripped.startswith("#") else []
            continue
        if not skipping:
            kept.append(line)
    result = "".join(kept).rstrip()
    return result + "\n" if result else ""


def _codex_additions(text: str) -> list[str]:
    """Return the keys of the Codex table of the server that init does not write (settings the user added: a timeout, an `env` table)."""
    try:
        servers = tomllib.loads(text).get("mcp_servers", {})
    except tomllib.TOMLDecodeError:
        return []
    table = servers.get(config_lines.SERVER_KEY) if isinstance(servers, dict) else None
    if not isinstance(table, dict):
        return []
    return sorted(set(table) - {"command", "args"})


def _codex_cut(text: str, path: Path, *, force: bool) -> str | Outcome:
    """Return the Codex configuration without the table of the server, or the outcome that says why that is left to the user (there is no table, it is not the one init writes, or it cannot be cut out safely)."""
    state = _codex_state(text)
    if state == NOT_CONNECTED:
        return Outcome("codex", STATUS_ABSENT, f"{path} has no table")
    if state == DIFFERENT and not force:
        return Outcome(
            "codex",
            STATUS_DIFFERS,
            f"{path} has a table that is not the one init writes; delete it by hand, or use --force",
        )
    if state == CONNECTED and not force:
        extra = _codex_additions(text)
        if extra:
            return Outcome(
                "codex",
                STATUS_DIFFERS,
                f"{path} has the table with settings of yours besides the ones init writes ({', '.join(extra)}); delete it by hand, or use --force",
            )
    result = _without_codex_table(text)
    try:
        left = tomllib.loads(result).get("mcp_servers", {})
    except tomllib.TOMLDecodeError:
        left = {config_lines.SERVER_KEY: 1}
    if state == UNKNOWN or (isinstance(left, dict) and config_lines.SERVER_KEY in left):
        return Outcome(
            "codex",
            STATUS_MANUAL,
            f"{path} defines the server in a way that cannot be taken out safely; delete `mcp_servers.{config_lines.SERVER_KEY}` by hand",
        )
    return result


def _remove_codex(*, force: bool, dry_run: bool) -> Outcome:
    """Take the table of the server out of the Codex configuration, when that leaves a valid file."""
    path = codex_file()
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return Outcome("codex", STATUS_ABSENT, f"{path} does not exist")
    except (OSError, ValueError) as error:
        return Outcome(
            "codex",
            STATUS_MANUAL,
            f"{path} cannot be read ({error}); delete the table `[mcp_servers.{config_lines.SERVER_KEY}]` by hand",
        )
    result = _codex_cut(text, path, force=force)
    if isinstance(result, Outcome):
        return result
    if dry_run:
        return Outcome("codex", STATUS_WOULD_REMOVE, f"take the table out of {path}")
    try:
        _write_atomic(path, result)
    except OSError as error:
        return Outcome(
            "codex", STATUS_FAILED, f"cannot write {path} ({error.strerror or error})"
        )
    return Outcome("codex", STATUS_REMOVED, f"took the table out of {path}")


def _remove_refusal(entry: ClaudeEntry, *, user: bool, force: bool) -> Outcome | None:
    """Return why `remove` leaves the Claude Code entry alone (there is none, it lives in another scope than the one `remove` takes out, or it starts another program), or `None` when it may be removed."""
    if entry.state == NOT_CONNECTED:
        return Outcome("claude-code", STATUS_ABSENT, "`claude mcp get` finds no entry")
    if entry.scope and not entry.scope.startswith("User" if user else "Local"):
        text = (
            f"the entry lives in the scope `{entry.scope}`, not in the {'user' if user else 'local'} scope that this would remove"
            + ("" if user else " (--user takes out an entry for every project)")
        )
        return Outcome("claude-code", STATUS_ABSENT, text)
    if not entry.ours and not force:
        text = "the entry named fachwerk starts another program, so init did not write it; use --force to remove it"
        return Outcome("claude-code", STATUS_DIFFERS, text)
    return None


def _remove_claude(project: Path, *, user: bool, force: bool, dry_run: bool) -> Outcome:
    """Take the server out of Claude Code with `claude mcp remove` (scope `local`: this project, only for the user; `--user`: every project); an entry that starts another program stays unless `force`."""
    command = [
        "claude",
        "mcp",
        "remove",
        config_lines.SERVER_KEY,
        "-s",
        "user" if user else "local",
    ]
    program = shutil.which("claude")
    if program is None:
        return Outcome(
            "claude-code",
            STATUS_MANUAL,
            f"`claude` is not on the PATH. Run this in {project}:\n{shlex.join(command)}",
        )
    refusal = _remove_refusal(_claude_report(project), user=user, force=force)
    if refusal is not None:
        return refusal
    if dry_run:
        return Outcome(
            "claude-code", STATUS_WOULD_REMOVE, f"run: {shlex.join(command)}"
        )
    code, output = _run([program, *command[1:]], project)
    if code != 0:
        return Outcome(
            "claude-code",
            STATUS_FAILED,
            f"{shlex.join(command)} failed: {output[:300]}",
        )
    return Outcome("claude-code", STATUS_REMOVED, f"ran: {shlex.join(command)}")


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


def unconfigure(
    client: str,
    project: Path,
    *,
    user: bool = False,
    force: bool = False,
    dry_run: bool = False,
) -> Outcome:
    """Take back what `configure` wrote for one client (the entry only, never the rest of a file); an entry that is not the one init writes stays unless `force`, a file that cannot be edited safely is named for a step by hand."""
    match client:
        case "claude-code":
            return _remove_claude(project, user=user, force=force, dry_run=dry_run)
        case "codex":
            return _remove_codex(force=force, dry_run=dry_run)
        case "cursor" | "vscode" | "opencode":
            return _remove_json(client, project, force=force, dry_run=dry_run)
        case "zed":
            return Outcome(
                "zed",
                STATUS_MANUAL,
                f"init writes nothing for Zed; delete the `{config_lines.SERVER_KEY}` entry in its settings by hand",
            )
    msg = f"unknown client {client!r}; use one of {', '.join(config_lines.CLIENTS)}"
    raise ValueError(msg)
