# Copyright 2026 The Fachwerk authors. Released under the MIT license.
"""Settings of the server: allowed roots, access level, bind address, limits.

Read from the configuration file; the command line overrides single values.
"""

from __future__ import annotations

import functools
import sys
import tomllib
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final

if TYPE_CHECKING:
    from collections.abc import Mapping

LEVELS: Final = ("read", "write")
"""Access levels in ascending order: each level includes the ones before it."""

DEFAULT_LEVEL: Final = "write"

# Version 0.1.x also had the level `run` (write, plus tests in a sandbox). The server runs no command for the agent any more, so what is left of `run` is `write`.
# A command line, a configuration file or a stored token that still says `run` must keep working: it is read as `write` (never as more rights) and one warning
# line on stderr names the new level. The alias is resolved only by `canonical_level`; everything else sees the two levels of `LEVELS`.
DEPRECATED_LEVELS: Final = {"run": "write"}

DEFAULT_PORT: Final = 8808


class SettingsError(ValueError):
    """The configuration is invalid."""


@functools.cache
def warn_deprecated(level: str, current: str) -> None:
    """Print the warning about a deprecated level name to stderr, once per process and name."""
    sys.stderr.write(
        f"fachwerk-mcp: warning: the access level {level!r} no longer exists "
        f"(the server runs no commands); it is treated as {current!r}. Use {current!r}.\n"
    )


def canonical_level(level: str) -> str:
    """Return the level a name stands for: a deprecated name gives its replacement (with a warning on stderr), any other text is returned as it is."""
    current = DEPRECATED_LEVELS.get(level)
    if current is None:
        return level
    warn_deprecated(level, current)
    return current


def level_rank(level: str) -> int:
    """Return the position of `level` in `LEVELS`; unknown levels are an error."""
    try:
        return LEVELS.index(level)
    except ValueError:
        msg = f"unknown access level {level!r}; use one of {', '.join(LEVELS)}"
        raise SettingsError(msg) from None


@dataclass(frozen=True)
class Settings:
    """Everything configurable. The defaults need no setup: edits go through the write gate."""

    roots: tuple[Path, ...] = ()
    level: str = DEFAULT_LEVEL
    host: str = "127.0.0.1"
    port: int = DEFAULT_PORT
    allowed_hosts: tuple[str, ...] = ()
    allowed_origins: tuple[str, ...] = ()
    max_language_servers: int = 4
    language_server_idle_seconds: float = 600.0
    protected_names: tuple[str, ...] = field(default_factory=tuple)
    line_tools: bool = False

    def __post_init__(self) -> None:
        """Reject values that cannot work."""
        level_rank(self.level)
        if not 0 <= self.port <= 65535:  # noqa: PLR2004
            msg = f"port out of range: {self.port}"
            raise SettingsError(msg)
        if not isinstance(self.line_tools, bool):
            msg = "line_tools must be true or false"
            raise SettingsError(msg)
        if self.max_language_servers < 1:
            msg = "max_language_servers must be at least 1"
            raise SettingsError(msg)
        if self.language_server_idle_seconds <= 0:
            msg = "language_server_idle_seconds must be positive"
            raise SettingsError(msg)

    def with_overrides(self, **values: Any) -> Settings:  # noqa: ANN401
        """Return a copy with the given values replaced; `None` values are skipped."""
        return replace(self, **{k: v for k, v in values.items() if v is not None})


#: tables that 0.1.x knew and that are gone, with the hint the error message adds (the server refuses to start with a message, never with a stack trace)
REMOVED_TABLES: Final = {"sandbox": "the sandbox was removed; delete this table"}
_STRING_LISTS: Final = ("allowed_hosts", "allowed_origins", "protected_names")
OTHER_TABLES: Final = ("projects", "lsp", "code_gate")
"""Tables of the configuration file that other modules read (project settings, language servers, write gate). A leftover `[sandbox]` table of 0.1.x is an unknown setting."""


def _expand(value: str, base: Path) -> Path:
    path = Path(value).expanduser()
    return (path if path.is_absolute() else base / path).resolve()


def from_mapping(data: Mapping[str, Any], base: Path) -> Settings:
    """Build `Settings` from parsed TOML; relative roots are taken relative to `base`."""
    known = {
        "roots",
        "level",
        "host",
        "port",
        "max_language_servers",
        "language_server_idle_seconds",
        "line_tools",
        *_STRING_LISTS,
        *OTHER_TABLES,
    }
    unknown = sorted(set(data) - known)
    if unknown:
        named = (
            f"{key} ({REMOVED_TABLES[key]})" if key in REMOVED_TABLES else key
            for key in unknown
        )
        msg = f"unknown setting(s): {', '.join(named)}"
        raise SettingsError(msg)
    values: dict[str, Any] = {}
    roots = data.get("roots", [])
    if not isinstance(roots, list) or not all(isinstance(r, str) for r in roots):
        msg = "roots must be a list of paths"
        raise SettingsError(msg)
    values["roots"] = tuple(_expand(r, base) for r in roots)
    for key in _STRING_LISTS:
        items = data.get(key, [])
        if not isinstance(items, list) or not all(isinstance(i, str) for i in items):
            msg = f"{key} must be a list of strings"
            raise SettingsError(msg)
        values[key] = tuple(items)
    for key in (
        "level",
        "host",
        "port",
        "max_language_servers",
        "language_server_idle_seconds",
        "line_tools",
    ):
        if key in data:
            values[key] = data[key]
    if isinstance(values.get("level"), str):
        values["level"] = canonical_level(values["level"])
    return Settings(**values)


def load(config_file: Path) -> Settings:
    """Read the configuration file; a missing file means the defaults."""
    if not config_file.exists():
        return Settings()
    try:
        data = tomllib.loads(config_file.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError) as error:
        msg = f"cannot read {config_file}: {error}"
        raise SettingsError(msg) from error
    return from_mapping(data, config_file.parent)
