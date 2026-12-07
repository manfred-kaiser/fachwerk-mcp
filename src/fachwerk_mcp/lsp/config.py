# Copyright 2026 Manfred Kaiser. Released under the MIT license.
"""The language servers: `ruff` (comes with the package), `ty` (the one the user set up in the project) and the `[lsp.<name>]` tables of the user configuration.

The configuration is a parameter: the parsed document as a mapping, or the path of a TOML file. The command comes from that configuration only, never from a
request and never from a folder of a project. Example of a table:

    [lsp.ty]
    command = ["/home/me/venv/bin/ty", "server"]
    role = "types"                 # optional for ty and ruff: what the server is used for
    language = "python"            # optional: selects the default file extensions
    extensions = [".py", ".pyi"]   # optional
    max_rss_mb = 2048              # optional: the server is stopped above this memory
    idle_stop_seconds = 900        # optional: no use for this long stops the server
    settings = { }                 # optional: answers to `workspace/configuration`
    init_options = { }             # optional: `initializationOptions` of `initialize`
    env = { }                      # optional: extra environment variables of the server

Servers are looked up by *role*, not by name: `types` (navigation and type diagnostics, `ty`) and `lint` (lint, fixes and format, `ruff`).

Without a table of the same name the package uses its own `ruff` (`bundled`: the program in the scripts folder next to the interpreter that runs the package, or else on `PATH`).
`ty` is not bundled: the server needs the ty the user set up in the project (`fachwerk_mcp.code.ty_setup`, `project_server`). A table of the user always wins completely (nothing is merged).
"""

from __future__ import annotations

import importlib.metadata
import re
import shlex
import shutil
import sys
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from collections.abc import Mapping

NAME_PATTERN = re.compile(r"[a-z][a-z0-9_-]{0,23}\Z")
ENV_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,63}\Z")
DEFAULT_EXTENSIONS = {"python": (".py", ".pyi")}
DEFAULT_MAX_RSS_MB = 2048
DEFAULT_IDLE_STOP = 900
MAX_COMMAND_PARTS = 32
MAX_EXTENSION = 16
MAX_ENV_VALUE = 4096
SOURCE_USER = "user"
SOURCE_BUNDLED = "bundled"
SOURCE_PROJECT = "project"
ROLE_TYPES = "types"
ROLE_LINT = "lint"
#: the servers of the package: name -> (role, program, arguments)
BUNDLED_SERVERS: dict[str, tuple[str, str, tuple[str, ...]]] = {
    "ruff": (ROLE_LINT, "ruff", ("server",)),
}
BUNDLED_NAMES = tuple(BUNDLED_SERVERS)
DEFAULT_LANGUAGE = "python"
#: roles of servers whose name is the one of the package
DEFAULT_ROLES = {"ty": ROLE_TYPES, "ruff": ROLE_LINT}
SETUP_HINT = (
    "No language server is available. `ruff` is installed together with fachwerk-mcp (check the scripts folder of the Python environment that runs it, or PATH); "
    "`ty` is the one set up in the project (`fachwerk` with the topic `status` shows what is missing)."
)


@dataclass(frozen=True)
class LspConfig:
    """One configured language server."""

    name: str
    command: tuple[str, ...]
    role: str = ""
    language: str = DEFAULT_LANGUAGE
    extensions: tuple[str, ...] = ()
    max_rss_mb: int = DEFAULT_MAX_RSS_MB
    idle_stop: int = DEFAULT_IDLE_STOP
    settings: dict[str, Any] = field(default_factory=dict)
    init_options: dict[str, Any] = field(default_factory=dict)
    env: dict[str, str] = field(default_factory=dict)
    source: str = SOURCE_USER
    version: str = ""

    @property
    def program(self) -> str:
        """Return the name of the program (for messages; never the arguments)."""
        return Path(self.command[0]).name

    def available(self) -> bool:
        """Tell whether the program can be started (a path to an executable file, or a name on PATH)."""
        return shutil.which(self.command[0]) is not None


def find_executable(
    name: str,
    *,
    python: str | None = None,
    path: str | None = None,
) -> str | None:
    """Return the full path of a program: first next to the Python interpreter (its scripts folder), then on `PATH`; None when there is none.

    `python` (default: the running interpreter) and `path` (default: the `PATH` variable) are parameters for tests. The interpreter path is not resolved, so
    the scripts folder of a virtual environment is the one of the environment, not of the interpreter it was made from.
    """
    interpreter = sys.executable if python is None else python
    if interpreter:
        near = shutil.which(name, path=str(Path(interpreter).parent))
        if near is not None:
            return near
    return shutil.which(name, path=path)


def _distribution_version(name: str) -> str:
    """Return the installed version of a package, empty when unknown."""
    try:
        return importlib.metadata.version(name)
    except importlib.metadata.PackageNotFoundError:
        return ""


def bundled(
    name: str,
    *,
    python: str | None = None,
    path: str | None = None,
) -> LspConfig | None:
    """Return the default server of a name (`ty`, `ruff`), or None when the name is unknown or the program cannot be found."""
    spec = BUNDLED_SERVERS.get(name)
    if spec is None:
        return None
    role, program, arguments = spec
    binary = find_executable(program, python=python, path=path)
    if binary is None:
        return None
    return LspConfig(
        name=name,
        command=(binary, *arguments),
        role=role,
        language=DEFAULT_LANGUAGE,
        extensions=DEFAULT_EXTENSIONS[DEFAULT_LANGUAGE],
        source=SOURCE_BUNDLED,
        version=_distribution_version(program),
    )


def project_server(program: str, version: str = "", config_file: str = "") -> LspConfig:
    """Return the type server of a project: the ty the user set up there (`<program> server`); `config_file` is a configuration the server gives ty because the project has none."""
    return LspConfig(
        name="ty",
        command=(program, "server"),
        role=ROLE_TYPES,
        language=DEFAULT_LANGUAGE,
        extensions=DEFAULT_EXTENSIONS[DEFAULT_LANGUAGE],
        init_options={"configurationFile": config_file} if config_file else {},
        source=SOURCE_PROJECT,
        version=version,
    )


def _tables(source: Mapping[str, Any] | Path | str | None) -> dict[str, Any]:
    """Return the `[lsp.*]` tables of a configuration (a parsed mapping or a TOML path); empty for none, a missing or a damaged file."""
    data: Mapping[str, Any]
    if source is None:
        return {}
    if isinstance(source, (str, Path)):
        try:
            data = tomllib.loads(Path(source).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
    else:
        data = source
    table = data.get("lsp")
    return dict(table) if isinstance(table, dict) else {}


def _command(value: object) -> tuple[str, ...]:
    """Return the command as a tuple of strings: a list, or a string split like a shell would (no shell is used); empty when invalid."""
    parts: list[str]
    if isinstance(value, str):
        try:
            parts = shlex.split(value)
        except ValueError:
            return ()
    elif isinstance(value, list) and all(isinstance(p, str) for p in value):
        parts = list(value)
    else:
        return ()
    if not parts or len(parts) > MAX_COMMAND_PARTS or any("\0" in p for p in parts):
        return ()
    return tuple(parts)


def _int(value: object, default: int, low: int, high: int) -> int:
    """Return `value` when it is an integer in range, else `default`."""
    if isinstance(value, int) and not isinstance(value, bool) and low <= value <= high:
        return value
    return default


def _extensions(language: str, value: object) -> tuple[str, ...]:
    """Return the file name endings of a language (the configured ones, else the defaults)."""
    given = (
        value
        if isinstance(value, (list, tuple))
        else DEFAULT_EXTENSIONS.get(language, ())
    )
    return tuple(
        e
        for e in given
        if isinstance(e, str) and e.startswith(".") and len(e) <= MAX_EXTENSION
    )


def _env(value: object) -> dict[str, str]:
    """Return the extra environment variables of a table: valid names with text values; anything else is dropped."""
    if not isinstance(value, dict):
        return {}
    return {
        k: v
        for k, v in value.items()
        if isinstance(k, str)
        and ENV_NAME.match(k)
        and isinstance(v, str)
        and len(v) <= MAX_ENV_VALUE
        and "\0" not in v
    }


def _label(value: object, default: str) -> str:
    """Return a role or language name when it is a valid one, else `default`."""
    return value if isinstance(value, str) and NAME_PATTERN.match(value) else default


def _from_table(name: str, entry: dict[str, Any]) -> LspConfig | None:
    """Build the server of a user table, or None when it has no usable command."""
    command = _command(entry.get("command"))
    if not command:
        return None
    language = _label(
        entry.get("language"), DEFAULT_LANGUAGE if name in DEFAULT_ROLES else name
    )
    settings = entry.get("settings")
    init_options = entry.get("init_options")
    return LspConfig(
        name=name,
        command=command,
        role=_label(entry.get("role"), DEFAULT_ROLES.get(name, name)),
        language=language,
        extensions=_extensions(language, entry.get("extensions")),
        max_rss_mb=_int(entry.get("max_rss_mb"), DEFAULT_MAX_RSS_MB, 128, 1_000_000),
        idle_stop=_int(entry.get("idle_stop_seconds"), DEFAULT_IDLE_STOP, 10, 86_400),
        settings=settings if isinstance(settings, dict) else {},
        init_options=init_options if isinstance(init_options, dict) else {},
        env=_env(entry.get("env")),
    )


def load(
    source: Mapping[str, Any] | Path | str | None = None,
    *,
    with_bundled: bool = True,
    python: str | None = None,
    path: str | None = None,
) -> dict[str, LspConfig]:
    """Return the language servers by name: the tables of the configuration, and for `ty` and `ruff` without a table the default of the package.

    `source` is the parsed configuration (a mapping with an `lsp` table) or the path of a TOML file. A table of the user wins completely, also one without
    a usable command (that switches the default off); a missing or damaged file means no user table. `python` and `path` are passed to `bundled`.
    """
    tables = _tables(source)
    found: dict[str, LspConfig] = {}
    for name, entry in tables.items():
        if isinstance(entry, dict) and NAME_PATTERN.match(name):
            config = _from_table(name, entry)
            if config is not None:
                found[name] = config
    if with_bundled:
        for name in BUNDLED_NAMES:
            if (
                name not in tables
                and (config := bundled(name, python=python, path=path)) is not None
            ):
                found[name] = config
    return found


def for_role(servers: Mapping[str, LspConfig], role: str) -> LspConfig | None:
    """Return the server that has a role (the first by name when there are several), or None."""
    return next((servers[n] for n in sorted(servers) if servers[n].role == role), None)


def overview(
    source: Mapping[str, Any] | Path | str | None = None,
    *,
    python: str | None = None,
    path: str | None = None,
) -> dict[str, dict[str, Any]]:
    """Return for each default server: its version (empty when missing), whether it is present, and whether a table of the user replaces it."""
    tables = _tables(source)
    result: dict[str, dict[str, Any]] = {}
    for name in BUNDLED_NAMES:
        config = bundled(name, python=python, path=path)
        result[name] = {
            "role": DEFAULT_ROLES[name],
            "available": config is not None,
            "version": config.version if config else "",
            "overridden": name in tables,
        }
    return result


def setup_hint() -> str:
    """Return the text that tells what to do when no language server is available."""
    return SETUP_HINT
