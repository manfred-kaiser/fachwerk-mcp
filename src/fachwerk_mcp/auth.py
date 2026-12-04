# Copyright 2026 The Fachwerk authors. Released under the MIT license.
"""Who is calling: tokens for the HTTP transport, a default caller for stdio.

Tokens are stored as hashes only. Each token carries an access level and may narrow the
project roots. The SDK's `TokenVerifier` hook checks them; `get_access_token()` gives the
verified token back inside a tool call.
"""

from __future__ import annotations

import contextlib
import hashlib
import hmac
import json
import os
import secrets
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

from mcp.server.auth.middleware.auth_context import get_access_token
from mcp.server.auth.provider import AccessToken

from fachwerk_mcp.settings import LEVELS, SettingsError, canonical_level, level_rank

if TYPE_CHECKING:
    from fachwerk_mcp.settings import Settings

TOKEN_BYTES = 32


@dataclass(frozen=True)
class Principal:
    """The caller of a tool: a name, an access level and, optionally, the roots it may use."""

    name: str
    level: str
    roots: tuple[Path, ...] | None = None

    def allows(self, level: str) -> bool:
        """Whether this caller may use a tool that needs `level`."""
        return level_rank(self.level) >= level_rank(level)


def _digest(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


class TokenStore:
    """The file with token hashes (mode 0600)."""

    def __init__(self, path: Path) -> None:
        """Use `path`; it is created on the first token."""
        self._path = path

    def _read(self) -> list[dict[str, Any]]:
        if not self._path.exists():
            return []
        try:
            data = json.loads(self._path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as error:
            msg = f"cannot read the token store {self._path}: {error}"
            raise SettingsError(msg) from error
        tokens = data.get("tokens") if isinstance(data, dict) else None
        if not isinstance(tokens, list):
            msg = f"the token store {self._path} has an unexpected format"
            raise SettingsError(msg)
        return tokens

    def _write(self, tokens: list[dict[str, Any]]) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        handle, temporary = tempfile.mkstemp(dir=self._path.parent, prefix=".tokens-")
        try:
            with os.fdopen(handle, "w", encoding="utf-8") as stream:
                json.dump({"tokens": tokens}, stream, indent=2)
            Path(temporary).chmod(0o600)
            Path(temporary).replace(self._path)
        except BaseException:
            with contextlib.suppress(OSError):
                Path(temporary).unlink()
            raise

    def create(
        self, name: str, level: str, roots: tuple[Path, ...] | None = None
    ) -> str:
        """Create a token; the clear text is returned once and never stored."""
        level = canonical_level(level)
        level_rank(level)
        tokens = self._read()
        if any(entry["name"] == name for entry in tokens):
            msg = f"a token named {name!r} already exists"
            raise SettingsError(msg)
        token = secrets.token_urlsafe(TOKEN_BYTES)
        tokens.append(
            {
                "name": name,
                "sha256": _digest(token),
                "level": level,
                "roots": None if roots is None else [str(r.resolve()) for r in roots],
                "created": int(time.time()),
            }
        )
        self._write(tokens)
        return token

    def revoke(self, name: str) -> bool:
        """Remove a token by name; whether there was one."""
        tokens = self._read()
        kept = [entry for entry in tokens if entry["name"] != name]
        if len(kept) == len(tokens):
            return False
        self._write(kept)
        return True

    def names(self) -> list[tuple[str, str]]:
        """Names and levels of all tokens, for listing."""
        return [(entry["name"], entry["level"]) for entry in self._read()]

    def lookup(self, token: str) -> dict[str, Any] | None:
        """Return the stored entry of a valid token, compared in constant time."""
        wanted = _digest(token)
        found: dict[str, Any] | None = None
        for entry in self._read():
            if hmac.compare_digest(entry["sha256"], wanted):
                found = entry
        return found


class StoredTokenVerifier:
    """The SDK's `TokenVerifier` over a `TokenStore`; the store is read on every request so that revoking takes effect at once."""

    def __init__(self, store: TokenStore) -> None:
        """Verify against `store`."""
        self._store = store

    async def verify_token(self, token: str) -> AccessToken | None:
        """Return the access info of a valid token, else `None`."""
        entry = self._store.lookup(token)
        if entry is None:
            return None
        # a token that 0.1.x stored with the level `run` is read as `write` (see `settings.DEPRECATED_LEVELS`): fewer rights, never more
        stored = entry["level"]
        level = canonical_level(stored) if isinstance(stored, str) else ""
        if level not in LEVELS:
            return None
        return AccessToken(
            token=token,
            client_id=entry["name"],
            scopes=[level],
            claims={"roots": entry["roots"]},
        )


class UnauthenticatedError(PermissionError):
    """A request that must carry a token arrived without a verified one."""


def current_principal(settings: Settings, *, token_required: bool = False) -> Principal:
    """Return the caller of the running tool: the verified token (HTTP), else the stdio default.

    On stdio the client starts the process itself, so it is the owner and gets the level
    from the settings. A server that requires tokens never falls back to that default.
    """
    token = get_access_token()
    if token is None:
        if token_required:
            msg = "no verified access token"
            raise UnauthenticatedError(msg)
        return Principal(name="local", level=settings.level)
    roots = (token.claims or {}).get("roots")
    return Principal(
        name=token.client_id,
        level=token.scopes[0],
        roots=None if roots is None else tuple(Path(r) for r in roots),
    )
