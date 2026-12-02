# Copyright 2026 The Fachwerk authors. Released under the MIT license.
"""Cache of the symbol lists of the language server (`lsp_symbols`), kept on disk by the hash of the file text.

A symbol list depends on the text of the file only, so a hit is always right; the server is not needed for it (it need not even start). The file lies in the directory the
caller passes in (a cache directory of the user, never the project); it holds the lists of the last `MAX_ENTRIES` files and is replaced as a whole.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from pathlib import Path

CACHE_NAME = "lsp-symbols.json"
CACHE_VERSION = 1
MAX_ENTRIES = 300


class SymbolCache:
    """The rows of `lsp_symbols` for a file and a text, for one language server (its command)."""

    def __init__(self, directory: Path, server: str) -> None:
        """Take the directory of the cache and the command of the server (another command is another cache)."""
        self.path = directory / CACHE_NAME
        self.server = server

    @staticmethod
    def key(rel: str, text: str) -> str:
        """Return the key of a file with this text."""
        digest = hashlib.sha256(text.encode("utf-8", "replace")).hexdigest()
        return f"{rel}:{digest}"

    def _load(self) -> dict[str, str]:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        if (
            isinstance(data, dict)
            and data.get("version") == CACHE_VERSION
            and data.get("server") == self.server
            and isinstance(data.get("entries"), dict)
        ):
            return {k: v for k, v in data["entries"].items() if isinstance(v, str)}
        return {}

    def get(self, rel: str, text: str) -> str | None:
        """Return the rows kept for the file with this text, None when there are none."""
        return self._load().get(self.key(rel, text))

    def put(self, rel: str, text: str, rows: str) -> bool:
        """Keep the rows (mode 0600, atomic, the oldest entries go first); return False when the file cannot be written (then it only runs slower next time)."""
        entries = self._load()
        entries.pop(self.key(rel, text), None)
        entries[self.key(rel, text)] = rows
        while len(entries) > MAX_ENTRIES:
            entries.pop(next(iter(entries)))
        payload = json.dumps(
            {"version": CACHE_VERSION, "server": self.server, "entries": entries},
            separators=(",", ":"),
        )
        temp = self.path.with_suffix(".tmp")
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            fd = os.open(
                temp,
                os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW,
                0o600,
            )
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write(payload)
            temp.replace(self.path)
        except OSError:
            with contextlib.suppress(OSError):
                temp.unlink()
            return False
        return True
