# Copyright 2026 The Fachwerk authors. Released under the MIT license.
"""Telling a language server what changed on the disk behind its back.

`ty` does not watch the disk itself: a file changed by an editor, `git checkout` or another tool stays as the server first read it, and the server then answers
for a project that no longer exists (measured: 30 of 41 files differed from a fresh server after a checkout; with the notification, none). So before every check
the client compares the disk with what it saw last time and sends `workspace/didChangeWatchedFiles` for created, changed and deleted Python files.

A change of a configuration file (`pyproject.toml`, `ty.toml`, `ruff.toml`, `.ruff.toml`) or of the virtual environment (the interpreter, `pyvenv.cfg`, the
`site-packages` folder) is not something a notification can express: those ask for a restart of the server.

The scan follows the rules of the index: no `.git`, virtual environments, `node_modules`, caches, build output, and no hidden folder (which keeps nested
`.claude/worktrees` out). Files are compared by their stat data; a file that was changed shortly before the scan is also compared by its content hash,
because the clock of a file system is coarse and a write can hide in the same tick (the rule of the index, `RACY_NS`).
"""

from __future__ import annotations

import hashlib
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

from fachwerk_mcp.code.index import RACY_NS, walk_project

if TYPE_CHECKING:
    import os
    from collections.abc import Callable, Iterable

#: the kinds of `workspace/didChangeWatchedFiles` (LSP `FileChangeType`)
FILE_CREATED, FILE_CHANGED, FILE_DELETED = 1, 2, 3
WATCHED_SUFFIXES = (".py", ".pyi")
#: a change of one of these files (anywhere in the project) restarts the servers
CONFIG_NAMES = frozenset({"pyproject.toml", "ty.toml", "ruff.toml", ".ruff.toml"})
#: files larger than this are compared by their stat data only
MAX_HASHED_BYTES = 2_000_000

Stat = tuple[int, int, int, int]


@dataclass(frozen=True)
class Stamp:
    """What was seen of a file: the stat data and, for a file that was just written, the hash of its content."""

    stat: Stat
    digest: str = ""


@dataclass
class DiskChanges:
    """What differs between the disk and the last look: relative paths (sorted) and, when a restart is due, why."""

    created: list[str] = field(default_factory=list)
    changed: list[str] = field(default_factory=list)
    deleted: list[str] = field(default_factory=list)
    restart: str = ""

    def __bool__(self) -> bool:
        """Tell whether anything differs."""
        return bool(self.created or self.changed or self.deleted or self.restart)

    def notifications(self, uri_of: Callable[[str], str]) -> list[tuple[str, int]]:
        """Return the `(uri, type)` pairs for `workspace/didChangeWatchedFiles`; `uri_of` maps a relative path to its address."""
        pairs = [(uri_of(rel), FILE_CREATED) for rel in self.created]
        pairs += [(uri_of(rel), FILE_CHANGED) for rel in self.changed]
        pairs += [(uri_of(rel), FILE_DELETED) for rel in self.deleted]
        return pairs


def _stat_of(info: os.stat_result) -> Stat:
    """Return what identifies a version of a file in the file system."""
    return (info.st_mtime_ns, info.st_ctime_ns, info.st_size, info.st_ino)


def _hash(path: Path, size: int) -> str:
    """Return the hash of a file's content ("" when it is too large or cannot be read)."""
    if size > MAX_HASHED_BYTES:
        return ""
    try:
        return hashlib.sha1(path.read_bytes(), usedforsecurity=False).hexdigest()
    except OSError:
        return ""


def venv_of(python: str) -> Path | None:
    """Return the virtual environment an interpreter belongs to (the folder with `pyvenv.cfg` above `bin/`), or None for a system interpreter."""
    if not python or not Path(python).is_absolute():
        return None
    folder = Path(python).parent.parent
    return folder if (folder / "pyvenv.cfg").is_file() else None


def active_environment(python: str) -> dict[str, Any] | None:
    """Return the `pythonExtension.activeEnvironment` option of ty for an interpreter in a virtual environment: its `sys.prefix` and, when `pyvenv.cfg` names it, its version.

    None for a system interpreter or an unknown one. The option goes flat into the initialization options (nested under `ty` it is dropped), and a `python` set in the
    configuration of the project beats it.
    """
    venv = venv_of(python)
    if venv is None:
        return None
    active: dict[str, Any] = {"executable": {"sysPrefix": str(venv)}}
    try:
        text = (venv / "pyvenv.cfg").read_text(encoding="utf-8", errors="replace")
    except OSError:
        text = ""
    for line in text.splitlines():
        key, _, value = line.partition("=")
        if key.strip() in ("version", "version_info"):
            major, _, rest = value.strip().partition(".")
            minor = rest.partition(".")[0]
            if major.isdigit() and minor.isdigit():
                active["version"] = {"major": int(major), "minor": int(minor)}
                break
    return {"pythonExtension": {"activeEnvironment": active}}


class DiskWatcher:
    """Remembers the Python files of a project and says what changed since the last look."""

    def __init__(self, root: Path, python: str = "") -> None:
        """Watch a project folder; `python` is the interpreter whose environment is watched too."""
        self.root = root
        self.python = python
        self._files: dict[str, Stamp] = {}
        self._config: dict[str, Stamp] = {}
        self._environment: tuple[object, ...] = ()
        self._lock = threading.Lock()
        self._known = False

    # -- the look at the disk ------------------------------------------------

    def _walk(self) -> Iterable[tuple[str, Path]]:
        """Yield the relative path and the path of every Python file and every configuration file of the project (rules of the index)."""
        for base, names in walk_project(self.root):
            for name in names:
                if name.endswith(WATCHED_SUFFIXES) or name in CONFIG_NAMES:
                    path = base / name
                    yield path.relative_to(self.root).as_posix(), path

    def _stamp(self, path: Path, previous: Stamp | None, now_ns: int) -> Stamp | None:
        """Return the stamp of a file now (None when it cannot be seen); the content is hashed when it was written just now or when the last look hashed it."""
        try:
            if path.is_symlink():
                return None
            info = path.stat()
        except OSError:
            return None
        stat = _stat_of(info)
        recent = now_ns - info.st_ctime_ns < RACY_NS
        if recent or (previous is not None and previous.digest):
            return Stamp(stat, _hash(path, info.st_size))
        return Stamp(stat)

    def _environment_signature(self) -> tuple[object, ...]:
        """Return what identifies the virtual environment: the interpreter path, `pyvenv.cfg` and the `site-packages` folders (their change times)."""
        venv = venv_of(self.python)
        parts: list[object] = [self.python]
        if venv is None:
            return tuple(parts)
        try:
            parts.append(_stat_of((venv / "pyvenv.cfg").stat()))
        except OSError:
            parts.append(None)
        for candidate in [
            *sorted(venv.glob("lib/python*/site-packages")),
            venv / "Lib" / "site-packages",
        ]:
            try:
                parts.append((str(candidate), candidate.stat().st_mtime_ns))
            except OSError:
                continue
        return tuple(parts)

    def _look(
        self, files: dict[str, Stamp], config: dict[str, Stamp]
    ) -> tuple[dict[str, Stamp], dict[str, Stamp]]:
        """Take a new look at the disk, reusing the hashes of the old stamps where they are still valid."""
        now_ns = time.time_ns()
        new_files: dict[str, Stamp] = {}
        new_config: dict[str, Stamp] = {}
        for rel, path in self._walk():
            name = path.name
            is_config = name in CONFIG_NAMES
            old = (config if is_config else files).get(rel)
            stamp = self._stamp(path, old, now_ns)
            if stamp is not None:
                (new_config if is_config else new_files)[rel] = stamp
        return new_files, new_config

    # -- public --------------------------------------------------------------

    def baseline(self) -> None:
        """Remember the disk as it is now (done when a server starts: it reads the disk itself)."""
        with self._lock:
            self._files, self._config = self._look({}, {})
            self._environment = self._environment_signature()
            self._known = True

    def scan(self) -> DiskChanges:
        """Compare the disk with the last look, remember the new state and return the differences (the first call is a `baseline` and finds nothing)."""
        with self._lock:
            if not self._known:
                self._files, self._config = self._look({}, {})
                self._environment = self._environment_signature()
                self._known = True
                return DiskChanges()
            files, config = self._look(self._files, self._config)
            changes = DiskChanges(
                created=sorted(set(files) - set(self._files)),
                deleted=sorted(set(self._files) - set(files)),
                changed=sorted(
                    rel
                    for rel in files.keys() & self._files.keys()
                    if self._differs(files[rel], self._files[rel])
                ),
            )
            changes.restart = self._restart_reason(config)
            self._files, self._config = files, config
            return changes

    def _restart_reason(self, config: dict[str, Stamp]) -> str:
        """Return why the servers must restart ("" when they need not): a configuration file or the environment changed."""
        for rel in sorted(set(config) | set(self._config)):
            if rel not in self._config:
                return f"configuration file {rel} was created"
            if rel not in config:
                return f"configuration file {rel} was deleted"
            if self._differs(config[rel], self._config[rel]):
                return f"configuration file {rel} changed"
        environment = self._environment_signature()
        if environment != self._environment:
            self._environment = environment
            return "the virtual environment changed"
        return ""

    @staticmethod
    def _differs(new: Stamp, old: Stamp) -> bool:
        """Tell whether a file differs from what was seen: other stat data, or (for a file that was hashed) other content."""
        if new.stat != old.stat:
            return True
        return bool(old.digest) and new.digest != old.digest

    def mark(self, rels: Iterable[str]) -> None:
        """Take the current state of files the server was told about itself (a write by the tool): the next scan does not report them again."""
        with self._lock:
            now_ns = time.time_ns()
            for rel in rels:
                if not rel.endswith(WATCHED_SUFFIXES) or not self._known:
                    continue
                path = self.root / rel
                stamp = self._stamp(path, self._files.get(rel), now_ns)
                if stamp is None:
                    self._files.pop(rel, None)
                else:
                    self._files[rel] = stamp

    def set_python(self, python: str) -> None:
        """Change the interpreter that is watched."""
        with self._lock:
            self.python = python
