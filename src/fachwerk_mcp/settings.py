# Copyright 2026 The Fachwerk authors. Released under the MIT license.
"""Settings of the server: allowed roots, access level, bind address, limits.

Read from the configuration file; the command line overrides single values.
"""

from __future__ import annotations

import tomllib
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final

if TYPE_CHECKING:
    from collections.abc import Mapping

LEVELS: Final = ("read", "write", "run")
"""Access levels in ascending order: each level includes the ones before it."""

DEFAULT_PORT: Final = 8808


class SettingsError(ValueError):
    """The configuration is invalid."""


def level_rank(level: str) -> int:
    """Return the position of `level` in `LEVELS`; unknown levels are an error."""
    try:
        return LEVELS.index(level)
    except ValueError:
        msg = f"unknown access level {level!r}; use one of {', '.join(LEVELS)}"
        raise SettingsError(msg) from None


@dataclass(frozen=True)
class Settings:
    """Everything configurable. The defaults need no setup: edits go through the write gate, tests and commands run in a sandbox."""

    roots: tuple[Path, ...] = ()
    level: str = "run"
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


_STRING_LISTS: Final = ("allowed_hosts", "allowed_origins", "protected_names")
OTHER_TABLES: Final = ("projects", "sandbox", "lsp", "code_gate")
"""Tables of the configuration file that other modules read (project settings, sandbox, language servers, write gate)."""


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
        msg = f"unknown setting(s): {', '.join(unknown)}"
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
