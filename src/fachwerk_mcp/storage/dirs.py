# Copyright 2026 The Fachwerk authors. Released under the MIT license.
"""The directories the server uses (XDG base directories); nothing is ever written into a project."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Mapping

APP_NAME = "fachwerk-mcp"


@dataclass(frozen=True)
class Dirs:
    """Configuration, state and cache directory of the server."""

    config: Path
    state: Path
    cache: Path

    @classmethod
    def from_environment(cls, env: Mapping[str, str], home: Path | None = None) -> Dirs:
        """Resolve the directories from `XDG_*_HOME`, falling back to the defaults below `home`."""
        base = home if home is not None else Path.home()

        def pick(variable: str, default: Path) -> Path:
            value = env.get(variable, "")
            # The specification says relative paths must be ignored.
            chosen = Path(value) if value and Path(value).is_absolute() else default
            return chosen / APP_NAME

        return cls(
            config=pick("XDG_CONFIG_HOME", base / ".config"),
            state=pick("XDG_STATE_HOME", base / ".local" / "state"),
            cache=pick("XDG_CACHE_HOME", base / ".cache"),
        )

    @property
    def config_file(self) -> Path:
        """The optional configuration file."""
        return self.config / "config.toml"

    @property
    def token_file(self) -> Path:
        """The store with the hashes of the access tokens."""
        return self.state / "tokens.json"

    @staticmethod
    def _digest(root: Path) -> str:
        return hashlib.sha256(str(root.resolve()).encode()).hexdigest()[:16]

    def project_cache(self, root: Path) -> Path:
        """Return the cache directory of one project root, named by a hash of its resolved path."""
        return self.cache / self._digest(root)

    def project_state(self, root: Path) -> Path:
        """Return the state directory of one project root (notes, undo history, call log)."""
        return self.state / "projects" / self._digest(root)

    @property
    def global_state(self) -> Path:
        """Return the state directory for data shared by all projects (global notes)."""
        return self.state / "global"

    def project_config(self, root: Path) -> Path:
        """Return the configuration file of one project root (confirmed project settings)."""
        return self.config / "projects" / f"{self._digest(root)}.toml"

    @property
    def audit_file(self) -> Path:
        """The audit log: every change of a setting, with who proposed and who confirmed it."""
        return self.state / "audit.jsonl"

    @property
    def proposals_file(self) -> Path:
        """The log of the proposals of all projects (proposed, approved, rejected); the command line reads it too."""
        return self.state / "proposals.jsonl"
