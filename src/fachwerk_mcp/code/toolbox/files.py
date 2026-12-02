# Copyright 2026 The Fachwerk authors. Released under the MIT license.
"""Where the tools read and write: `FileAccess`, a project folder with paths relative to it.

What the class guarantees to the tools:

* a path never leads out of the project, into `.git` or through a link (`rel`);
* a file is read as UTF-8 text with one line feed per line end; byte order mark and CRLF line ends are remembered and restored by the write (`decode_text`, `encode_text`);
* a write is atomic and refuses a file that changed since the tool read it (`read`, `write`). A change is detected by the **content hash** of the file, not by its
  modification time: a file that was only touched (same content) is not a change, a change that keeps size and time is one;
* `seen` tells which files the model has read and in which state (`mark_seen`, `stale`): whole-file overwrites and the line tools need it;
* `is_secret` tells whether a file name matches one of the protected patterns (`.env`, keys, tokens ...). The patterns are a parameter of the constructor, the default is
  `fachwerk_mcp.projects.paths.DEFAULT_PROTECTED`. The class only answers; the tools that read or list files ask before they show anything.

A subclass can add rules (`is_secret`, `rel`) or a different route to the files; its `write` and `delete` are put under the commit guard of `fachwerk_mcp.code.abort`
automatically.
"""

from __future__ import annotations

import contextlib
import fnmatch
import os
import posixpath
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING, Any

from fachwerk_mcp.code.abort import commit_guard
from fachwerk_mcp.code.index import SKIPPED_DIRS
from fachwerk_mcp.code.toolbox.helpers import (
    ToolError,
    content_hash,
    file_hash,
    os_error_text,
    write_atomically,
)
from fachwerk_mcp.projects.paths import DEFAULT_PROTECTED

if TYPE_CHECKING:
    from collections.abc import Sequence

#: the state of a file that does not exist (what `seen` and the write guard hold instead of a content hash)
MISSING = "missing"
MSG_OUTSIDE = (
    "The path lies outside the project. The tools work only inside the project folder."
)


class FileAccess:
    """Where the tools read and write: a folder, paths relative to it (a subclass can add rules and a different route to the files)."""

    #: names that no tool touches
    hidden: tuple[str, ...] = (".git",)

    def __init_subclass__(
        cls,
        **kwargs: Any,  # noqa: ANN401 - passed on unchanged
    ) -> None:
        """Put the commit guard (`fachwerk_mcp.code.abort`) around `write` and `delete` of every subclass that overrides them."""
        super().__init_subclass__(**kwargs)
        for name in ("write", "delete"):
            method = cls.__dict__.get(name)
            if method is not None:
                setattr(cls, name, commit_guard(method))

    def __init__(
        self,
        root: Path,
        protected: Sequence[str] = DEFAULT_PROTECTED,
    ) -> None:
        """Take the root folder (resolved) and the protected file name patterns (`fnmatch` patterns matched against every part of a path)."""
        self.root = root.resolve()
        self.protected: tuple[str, ...] = tuple(protected)
        #: content hash (or `MISSING`) of each file as it was when the model read it (`mark_seen`); the key exists once the model has seen the file
        self.seen: dict[str, str] = {}
        #: content hash of each file as it was when this object read or wrote it: a write over a file that changed since is refused
        self.hashes: dict[str, str] = {}
        # (byte order mark, CRLF line ends) of each file as it was read: the tools work on plain text, a write restores the style
        self.styles: dict[str, tuple[bool, bool]] = {}

    def rel(self, name: str) -> str:
        """Return the normalized path relative to the root; `ToolError` for a path that leads out, into a hidden folder or through a link."""
        text = (name or ".").strip().replace("\\", "/")
        if text.startswith("/"):
            try:
                text = Path(text).relative_to(self.root).as_posix()
            except ValueError:
                raise ToolError(MSG_OUTSIDE) from None
        clean = posixpath.normpath(text)
        if clean == ".":
            return "."
        if clean.startswith("../") or clean == "..":
            raise ToolError(MSG_OUTSIDE)
        parts = clean.split("/")
        if any(part in self.hidden for part in parts):
            msg = "This path is reserved and closed to the tools. Choose another path in the project."
            raise ToolError(msg)
        walk = self.root
        for part in parts:
            walk /= part
            if walk.is_symlink():
                msg = "The tools neither read nor write through links (symlinks)."
                raise ToolError(msg)
        return clean

    def absolute(self, rel: str) -> Path:
        """Return the absolute path of a checked relative path."""
        return self.root if rel == "." else self.root / rel

    def state(self, rel: str) -> str:
        """Return the content hash of the file as it is on disk now (`MISSING` when it does not exist or cannot be read)."""
        return file_hash(self.absolute(rel)) or MISSING

    def mark_seen(self, rel: str) -> None:
        """Remember that the model read this file, and in which state (its content hash now): a whole-file overwrite and the line tools need it."""
        self.seen[rel] = self.state(rel)

    def stale(self, rel: str) -> bool:
        """Tell whether the file changed since the model read it (by content: a file that was only touched is not stale)."""
        known = self.seen.get(rel)
        return bool(known) and known != self.state(rel)

    def exists(self, rel: str) -> bool:
        """Tell whether the file exists."""
        return self.absolute(rel).is_file()

    def is_dir(self, rel: str) -> bool:
        """Tell whether the path is a folder."""
        return self.absolute(rel).is_dir()

    def decode_text(self, rel: str, text: str) -> str:
        """Return the text for the tools (no byte order mark, one line feed per line end) and remember the style of the file for `encode_text`."""
        bom = text.startswith("\ufeff")
        if bom:
            text = text[1:]
        crlf = "\r\n" in text and text.count("\r\n") == text.count("\n")
        if crlf:
            text = text.replace("\r\n", "\n")
        self.styles[rel] = (bom, crlf)
        return text

    def encode_text(self, rel: str, text: str) -> str:
        """Return the text as it goes to the disk: the byte order mark and the CRLF line ends of the file as it was read (a new file gets neither)."""
        bom, crlf = self.styles.get(rel, (False, False))
        if crlf:
            text = text.replace("\n", "\r\n")
        return "\ufeff" + text if bom else text

    def read(self, rel: str) -> str:
        """Return the text of a file (`ToolError` when it is missing or no UTF-8 text); its content hash is remembered for the write."""
        path = self.absolute(rel)
        if not path.is_file():
            msg = f"{rel} is not a file. list_files shows what is at this place."
            raise ToolError(msg)
        try:
            data = path.read_bytes()
            text = data.decode("utf-8")
        except UnicodeDecodeError:
            msg = f"{rel} is not a UTF-8 text file. The tools read only text; choose another file."
            raise ToolError(msg) from None
        except OSError as error:
            msg = f"{rel} cannot be read: {error.strerror}."
            raise ToolError(msg) from None
        self.hashes[rel] = content_hash(data)
        return self.decode_text(rel, text)

    @commit_guard
    def write(self, rel: str, text: str) -> None:
        """Write a file atomically (new folders are created); `ToolError` says why when the disk refuses or the file changed since it was read."""
        path = self.absolute(rel)
        known = self.hashes.get(rel)
        now = file_hash(path)
        if known is not None and now is not None and now != known:
            msg = f"{rel} has changed since you read it (from outside, for example by another program or by git). Nothing was written: read the file again with code_read_file and repeat the change."
            raise ToolError(msg)
        data = self.encode_text(rel, text).encode("utf-8")
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            write_atomically(path, data)
        except OSError as error:
            raise ToolError(os_error_text(rel, error)) from None
        written = content_hash(data)
        self.hashes[rel] = written
        if self.seen.get(rel):
            self.seen[rel] = (
                written  # the model's own write is not a change from outside
            )

    @commit_guard
    def delete(self, rel: str) -> None:
        """Remove a file again (a refused new file)."""
        with contextlib.suppress(OSError):
            self.absolute(rel).unlink()

    def list_dir(self, rel: str) -> list[tuple[str, bool]]:
        """Return (name, is folder) of the entries of a folder, folders first."""
        folder = self.absolute(rel)
        entries = sorted(folder.iterdir(), key=lambda item: (item.is_file(), item.name))
        return [
            (e.name, e.is_dir())
            for e in entries
            if e.name not in self.hidden and not e.is_symlink()
        ]

    def walk(self, start: str, pattern: str) -> list[str]:
        """Return the files below `start` (a folder or one file) whose name matches the pattern, without hidden folders and links."""
        base = self.absolute(start)
        if base.is_file():
            return [start]
        found: list[str] = []
        for folder, dirs, names in os.walk(base, followlinks=False):
            dirs[:] = sorted(
                d for d in dirs if d not in SKIPPED_DIRS and not d.startswith(".")
            )
            for name in sorted(names):
                path = Path(folder) / name
                if fnmatch.fnmatch(name, pattern) and not path.is_symlink():
                    found.append(path.relative_to(self.root).as_posix())
        return found

    def is_secret(self, rel: str) -> bool:
        """Tell whether a file must not be read, listed in a search or indexed for the model: a part of its path matches a protected pattern."""
        return any(
            part in self.hidden
            or any(fnmatch.fnmatchcase(part, pattern) for pattern in self.protected)
            for part in PurePosixPath(rel).parts
        )
