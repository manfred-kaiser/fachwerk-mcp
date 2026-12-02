# Copyright 2026 The Fachwerk authors. Released under the MIT license.
"""Memories of the code tools: short Markdown notes that a model keeps from one conversation to the next (decisions, how to run the tests, traps).

They live in a state directory the caller passes in (for a project: its state directory, notes in `<directory>/memory/<name>.md`), never in the project
folder. Notes that hold for every project live in a second directory shared by all projects (`<global_directory>/memory/<name>.md`); a name `global/<name>`
addresses those. A project that is opened cannot put text into them, and a memory never reaches a commit.

Rules: a name has lower case letters, digits, `_`, `.`, `-` (at most 64 characters, no path); a file holds at most `MAX_CHARS` characters, a scope at most `MAX_FILES`
files; a text that looks like a secret (key, token, password) is refused, memories are no place for them. Folders have mode 0700, files 0600; links are never followed.
"""

from __future__ import annotations

import os
import re
import time
from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from pathlib import Path

FOLDER = "memory"
GLOBAL = "global"
PROJECT = "project"
MAX_FILES = 100
MAX_CHARS = 20_000
NAME = re.compile(r"^[a-z0-9][a-z0-9_.-]{0,63}$")
#: shapes of secrets that never go into a memory (one pattern per kind; best effort, not a promise)
SECRETS = (
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
    re.compile(r"\bfwm_[A-Za-z0-9_.-]{16,}"),
    re.compile(
        r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}"
    ),
    re.compile(r"\b(?:sk|pk|rk)-[A-Za-z0-9_-]{20,}|\bglpat-[A-Za-z0-9_-]{16,}"),
    re.compile(r"\bAKIA[0-9A-Z]{16}\b|\bxox[baprs]-[A-Za-z0-9-]{10,}"),
    re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.eyJ[A-Za-z0-9_-]{10,}"),
    re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._~+/-]{16,}"),
    re.compile(
        r"(?i)\b(?:password|passwort|passwd|secret|api[_-]?key|token)\b\s*[:=]\s*['\"]?[^\s'\"]{6,}",
    ),
)


class MemoryRequestError(ValueError):
    """A memory request that cannot be done; the message says what to do instead."""


@dataclass(frozen=True)
class Entry:
    """One memory in a listing."""

    name: str
    chars: int
    modified: float

    def line(self) -> str:
        """Return the listing line: name, size, date."""
        day = time.strftime("%Y-%m-%d", time.localtime(self.modified))
        return f"{self.name} ({self.chars} characters, {day})"


def secret_line(text: str) -> int:
    """Return the number (from 1) of the first line that looks like a secret, 0 when there is none."""
    for number, line in enumerate(text.splitlines(), 1):
        if any(pattern.search(line) for pattern in SECRETS):
            return number
    return 0


class MemoryStore:
    """The memories of one project (and the global ones) in the state directories the caller passes in."""

    def __init__(self, directory: Path, global_directory: Path | None = None) -> None:
        """Take the state directory of the project; `global_directory` holds the notes of all projects (without it, `global/<name>` is refused)."""
        self.folders = {PROJECT: directory / FOLDER}
        if global_directory is not None:
            self.folders[GLOBAL] = global_directory / FOLDER

    def _split(self, name: str) -> tuple[str, str]:
        """Return (scope, memory name) of a name such as `style` or `global/style`; `MemoryRequestError` when it is not valid."""
        scope = PROJECT
        if name.startswith(GLOBAL + "/"):
            scope, name = GLOBAL, name[len(GLOBAL) + 1 :]
        if not NAME.match(name):
            msg = (
                f"Invalid name {name!r}: allowed are lower case letters, digits, _ . - "
                "(at most 64 characters, no path); use `global/<name>` for memories of all projects."
            )
            raise MemoryRequestError(msg)
        if scope not in self.folders:
            msg = "Memories of all projects are not available here."
            raise MemoryRequestError(msg)
        return scope, name

    def _folder(self, scope: str, *, create: bool = False) -> Path:
        """Return the folder of a scope (created with mode 0700 when asked); a link in its place is refused."""
        folder = self.folders[scope]
        if folder.is_symlink():
            msg = "The memory folder is a link, which is not allowed."
            raise MemoryRequestError(msg)
        if create:
            folder.mkdir(parents=True, exist_ok=True, mode=0o700)
        return folder

    def _file(self, name: str, *, create: bool = False) -> Path:
        """Return the file of a memory."""
        scope, short = self._split(name)
        return self._folder(scope, create=create) / f"{short}.md"

    def listing(self) -> list[Entry]:
        """Return the memories of the project and the global ones (`global/<name>`), by name."""
        found: list[Entry] = []
        for scope in self.folders:
            prefix = f"{GLOBAL}/" if scope == GLOBAL else ""
            folder = self._folder(scope)
            try:
                files = sorted(folder.glob("*.md"))
            except OSError:
                continue
            for path in files:
                try:
                    stat = path.stat()
                except OSError:
                    continue
                if path.is_file() and not path.is_symlink():
                    found.append(Entry(prefix + path.stem, stat.st_size, stat.st_mtime))
        return found

    def read(self, name: str) -> str:
        """Return the text of a memory."""
        path = self._file(name)
        try:
            if path.is_symlink():
                msg = "The memory is a link, which is not allowed."
                raise MemoryRequestError(msg)
            return path.read_text(encoding="utf-8")
        except FileNotFoundError:
            msg = f"No memory {name!r}. Use memory_list to see the existing ones."
            raise MemoryRequestError(msg) from None
        except (OSError, UnicodeDecodeError) as exc:
            msg = f"The memory {name!r} cannot be read: {exc.__class__.__name__}."
            raise MemoryRequestError(msg) from None

    def _check_text(self, text: str) -> None:
        """Refuse a text that is too long, empty, or looks like a secret."""
        if not text.strip():
            msg = "The text is empty; use memory_delete to remove a memory."
            raise MemoryRequestError(msg)
        if len(text) > MAX_CHARS:
            msg = f"The text has {len(text)} characters, {MAX_CHARS} are allowed. Make it shorter or split it into several memories."
            raise MemoryRequestError(msg)
        line = secret_line(text)
        if line:
            msg = (
                f"Line {line} looks like a secret (key, token, password). "
                "Memories are no place for secrets; nothing was saved."
            )
            raise MemoryRequestError(msg)

    def write(self, name: str, text: str) -> str:
        """Create or replace a memory (atomic, mode 0600); return the answer for the model."""
        path = self._file(name)
        self._check_text(text)
        existing = path.is_file()
        scope, _short = self._split(name)
        folder = self._folder(scope)
        count = len(list(folder.glob("*.md"))) if folder.is_dir() else 0
        if not existing and count >= MAX_FILES:
            msg = f"There are already {MAX_FILES} memories in this scope; remove one with memory_delete."
            raise MemoryRequestError(msg)
        path = self._file(name, create=True)
        temp = path.with_suffix(".tmp")
        try:
            fd = os.open(
                temp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600
            )
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write(text)
            temp.replace(path)
        except OSError as exc:
            msg = f"The memory could not be saved: {exc.__class__.__name__}."
            raise MemoryRequestError(msg) from None
        return (
            f"{'Replaced' if existing else 'Saved'}: {name} ({len(text)} characters)."
        )

    def edit(self, name: str, old: str, new: str) -> str:
        """Replace a piece of text (exactly once) in a memory."""
        text = self.read(name)
        count = text.count(old) if old else 0
        if count != 1:
            msg = (
                "The old text does not occur."
                if count == 0
                else f"The old text occurs {count} times; give more context."
            )
            raise MemoryRequestError(msg)
        return self.write(name, text.replace(old, new))

    def delete(self, name: str) -> str:
        """Remove a memory."""
        path = self._file(name)
        try:
            path.unlink()
        except FileNotFoundError:
            msg = f"No memory {name!r}."
            raise MemoryRequestError(msg) from None
        except OSError as exc:
            msg = f"The memory could not be removed: {exc.__class__.__name__}."
            raise MemoryRequestError(msg) from None
        return f"Removed: {name}."
