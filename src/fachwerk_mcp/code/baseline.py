# Copyright 2026 The Fachwerk authors. Released under the MIT license.
"""The baseline of the gate: which findings are old, which are caused by the change.

A project that is not clean under the recommended chain has many findings. A correct change must not come back with them: a finding is **old** when the text before the change
had it, **new** when it did not, and only new findings are listed or block.

A finding is recognised by its *fingerprint*: tool, rule, message without numbers, the definition it lies in, and the text of its source line. It survives line moves and
reformatting of the surrounding code. Two passes tell old from new: first the exact fingerprints, then (for what is left) the relaxed key without the source line, so a legacy
finding on a line the agent edited but did not fix stays old. More findings of one kind than before: the excess is new. Findings that are gone are counted as fixed.

`ResultCache` keeps the result of a tool on a text (the before state of a file is paid for once per text, across sessions): keyed by the tool, its version, the hash of its
configuration (for the recommended chain the version of the policy too), and the hash of the text; never invalidated by time, bounded in size, written atomically.
"""

from __future__ import annotations

import ast
import contextlib
import hashlib
import json
import os
import re
import shutil

# git runs with a fixed argument list, never through a shell
import subprocess  # nosec B404
import sys
import tempfile
from dataclasses import dataclass
from functools import cache
from pathlib import Path
from typing import TYPE_CHECKING

from fachwerk_mcp.code.adapter_base import Finding

if TYPE_CHECKING:
    from collections.abc import Sequence

NUMBERS = re.compile(r"\b\d+\b")
#: a name in a message (`name`, 'name', "name"): it changes when the definition is renamed
QUOTED = re.compile(r"`[^`]*`|'[^']*'|\"[^\"]*\"")
SPACES = re.compile(r"\s+")
#: the most files the result cache keeps (the oldest are removed first)
CACHE_FILES = 4000
#: the cache is looked at for its size once in this many writes
PRUNE_EVERY = 50


def _normal(text: str) -> str:
    """Return text with whitespace collapsed."""
    return SPACES.sub(" ", text).strip()


def _owner(text: str, line: int) -> str:
    """Return the qualified name of the definition around a line (empty at module level or when the text does not parse)."""
    try:
        tree = ast.parse(text)
    except (SyntaxError, ValueError):
        return ""
    names: list[str] = []
    body: list[ast.stmt] = tree.body
    while True:
        for node in body:
            if isinstance(
                node, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef
            ) and node.lineno <= line <= (node.end_lineno or node.lineno):
                names.append(node.name)
                body = node.body
                break
        else:
            return ".".join(names)


@dataclass(frozen=True)
class Print:
    """The fingerprint of a finding: the relaxed key and the source line."""

    relaxed: tuple[str, str, str, str]
    line: str

    @property
    def exact(self) -> tuple[tuple[str, str, str, str], str]:
        """Return the key of the first pass."""
        return self.relaxed, self.line


def fingerprint(
    finding: Finding, text: str, lines: Sequence[str] | None = None
) -> Print:
    """Return the fingerprint of a finding in a text (`lines` are the lines of the text, to save splitting it again for every finding)."""
    rows = lines if lines is not None else text.split("\n")
    row = rows[finding.line - 1] if 0 < finding.line <= len(rows) else ""
    message = NUMBERS.sub("#", _normal(finding.text))
    where = f"{finding.path}: " if finding.path else ""
    return Print(
        (finding.source, finding.code, where + message, _owner(text, finding.line)),
        _normal(row),
    )


@dataclass
class Split:
    """What a change did to the findings: the new ones, how many old ones stay, how many are gone."""

    new: list[Finding]
    old: int = 0
    fixed: int = 0


def split_findings(
    after: list[Finding], after_text: str, before: list[Finding], before_text: str
) -> Split:
    """Tell the new findings from the old ones: each finding of the text after the change takes the first unused finding of the text before that matches it.

    The passes go from strict to loose: the same definition and the same source line; the same definition; the same source line (the definition was renamed or moved). What is left
    over after the three passes is new, what is left over of the old findings is fixed.
    """
    after_lines, before_lines = after_text.split("\n"), before_text.split("\n")
    mine = [fingerprint(f, after_text, after_lines) for f in after]
    theirs = [fingerprint(f, before_text, before_lines) for f in before]
    keys = (
        lambda p: p.exact,
        lambda p: p.relaxed,
        lambda p: (p.relaxed[:3], p.line),
    )
    taken: set[int] = set()
    matched: set[int] = set()
    for key in keys:
        pool: dict[object, list[int]] = {}
        for index, print_ in enumerate(theirs):
            if index not in taken:
                pool.setdefault(key(print_), []).append(index)
        for index, print_ in enumerate(mine):
            if index in matched:
                continue
            candidates = pool.get(key(print_))
            if candidates:
                taken.add(candidates.pop(0))
                matched.add(index)
    _match_renamed(mine, theirs, matched, taken)
    new = [f for index, f in enumerate(after) if index not in matched]
    return Split(new, len(matched), len(before) - len(taken))


def _match_renamed(
    mine: list[Print],
    theirs: list[Print],
    matched: set[int],
    taken: set[int],
) -> None:
    """Last pass: a finding whose message names the renamed definition (`Missing return type annotation for public function `x``) is the old one when it is the only one of its rule left on both sides."""
    left_new: dict[tuple[str, str, str], list[int]] = {}
    left_old: dict[tuple[str, str, str], list[int]] = {}
    for index, print_ in enumerate(mine):
        if index not in matched:
            left_new.setdefault(_masked(print_), []).append(index)
    for index, print_ in enumerate(theirs):
        if index not in taken:
            left_old.setdefault(_masked(print_), []).append(index)
    for key, news in left_new.items():
        olds = left_old.get(key, [])
        if len(news) == 1 and len(olds) == 1:
            matched.add(news[0])
            taken.add(olds[0])


def _masked(print_: Print) -> tuple[str, str, str]:
    """Return tool, rule and the message with quoted names masked."""
    source, code, message, _owner_name = print_.relaxed
    return source, code, QUOTED.sub("_", message)


def content_hash(text: str) -> str:
    """Return the hash of a text."""
    return hashlib.sha256(text.encode("utf-8", "replace")).hexdigest()[:24]


class ResultCache:
    """The results of tools on texts, on disk in a folder of the server (never in the project)."""

    def __init__(self, folder: Path | None) -> None:
        """Keep results in `folder` (None: the temporary folder)."""
        self.folder = (
            folder
            if folder is not None
            else Path(tempfile.gettempdir()) / "fachwerk-mcp-baseline"
        )
        self._puts = 0

    def _path(self, key: Sequence[str]) -> Path:
        """Return the file of a key."""
        digest = hashlib.sha256("\x00".join(key).encode()).hexdigest()
        return self.folder / "results" / digest[:2] / f"{digest}.json"

    def get(self, key: Sequence[str]) -> list[Finding] | None:
        """Return the findings stored under a key (None: not stored, or unreadable)."""
        try:
            data = json.loads(self._path(key).read_text(encoding="utf-8"))
            return [Finding(**item) for item in data]
        except (OSError, ValueError, TypeError):
            return None

    def put(self, key: Sequence[str], findings: Sequence[Finding]) -> None:
        """Store findings; a folder that cannot be written is not an error (the cache is only a speed-up)."""
        path = self._path(key)
        with contextlib.suppress(OSError):
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_suffix(f".{os.getpid()}.tmp")
            tmp.write_text(json.dumps([f.__dict__ for f in findings]), encoding="utf-8")
            tmp.replace(path)
            self._prune()

    def _prune(self) -> None:
        """Remove the oldest results when there are more than `CACHE_FILES` (checked now and then, not on every write)."""
        self._puts += 1
        if self._puts % PRUNE_EVERY:
            return
        files = list((self.folder / "results").glob("*/*.json"))
        if len(files) <= CACHE_FILES:
            return
        files.sort(key=lambda p: p.stat().st_mtime)
        for path in files[: len(files) - CACHE_FILES]:
            path.unlink(missing_ok=True)

    def clear(self) -> int:
        """Remove every stored result and return how many there were."""
        files = list((self.folder / "results").glob("*/*.json"))
        for path in files:
            path.unlink(missing_ok=True)
        return len(files)


GIT_SECONDS = 10
#: the fields of a rename line of `git diff --name-status` (status, old path, new path)
RENAME_FIELDS = 3


def _git_text(root: Path, *arguments: str) -> str | None:
    """Return the output of one read-only git call in `root` (None: no git, not a repository, a failed call or a time out)."""
    executable = shutil.which("git")
    if executable is None:
        return None
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    try:
        done = subprocess.run(  # noqa: S603 - fixed list of arguments, no shell  # nosec B603
            [executable, "-C", str(root), "-c", "core.fsmonitor=false", *arguments],
            capture_output=True,
            check=False,
            env=env,
            timeout=GIT_SECONDS,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    return done.stdout.decode("utf-8", "replace") if done.returncode == 0 else None


@cache
def tool_version(python: str, tool: str) -> str:
    """Return the version of a tool in the environment of an interpreter (part of the key of cached results; `?` when it cannot be told)."""
    code = f"import importlib.metadata as m;print(m.version({tool!r}))"
    try:
        done = subprocess.run(  # noqa: S603 - fixed list of arguments, no shell  # nosec B603
            [python or sys.executable, "-c", code],
            capture_output=True,
            text=True,
            check=False,
            timeout=GIT_SECONDS,
        )
    except (OSError, subprocess.TimeoutExpired):
        return "?"
    return done.stdout.strip() or "?" if done.returncode == 0 else "?"


class Baseline:
    """Where the before state of a file comes from, and the cache of what the tools found in it.

    `text_before` is the text a file had before this work: for a file under git the text of HEAD (also when the file was renamed since: git tells the old name), for a file that
    git does not know in a repository (a new file) an empty text, and without git (or when HEAD cannot be read) the text at the first touch, which `touch` keeps in the cache
    folder of the project. The state of a project that is not under git is thus the state at the first look of the server, which is stated in the report.
    """

    def __init__(self, root: Path, folder: Path | None) -> None:
        """Keep the baseline of the project in `root` in `folder` (the cache folder of the project; None: the temporary folder)."""
        self.root = root
        self.folder = (
            folder
            if folder is not None
            else Path(tempfile.gettempdir())
            / "fachwerk-mcp-baseline"
            / content_hash(str(root))
        )
        self.results = ResultCache(self.folder)
        self.source = ""

    def _snapshot_path(self, rel: str) -> Path:
        """Return the file of the first-touch snapshot of a path."""
        return self.folder / "first-touch" / content_hash(rel)

    def touch(self, rel: str, text: str) -> None:
        """Keep the text of a file at its first touch (a file that is already kept stays as it is); the text of a new file is empty."""
        path = self._snapshot_path(rel)
        if path.exists():
            return
        with contextlib.suppress(OSError):
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_suffix(f".{os.getpid()}.tmp")
            tmp.write_text(text, encoding="utf-8")
            tmp.replace(path)

    def _head(self, rel: str) -> str | None:
        """Return the text of the file in HEAD, following a rename; "" for a file that is new in a repository; None when the project is not under git."""
        if _git_text(self.root, "rev-parse", "--git-dir") is None:
            return None
        if _git_text(self.root, "rev-parse", "--verify", "--quiet", "HEAD") is None:
            return ""
        shown = _git_text(self.root, "show", f"HEAD:{rel}")
        if shown is not None:
            return shown
        renames = (
            _git_text(self.root, "diff", "-M", "--name-status", "HEAD", "--", ".") or ""
        )
        for row in renames.splitlines():
            parts = row.split("\t")
            if (
                len(parts) == RENAME_FIELDS
                and parts[0].startswith("R")
                and parts[2] == rel
            ):
                return _git_text(self.root, "show", f"HEAD:{parts[1]}") or ""
        return ""

    def text_before(self, rel: str, current: str) -> str:
        """Return the before state of a file (see the class text); `current` is kept as the first touch when git cannot tell."""
        head = self._head(rel)
        if head is not None:
            self.source = "git HEAD"
            return head
        self.source = "the first look of the server"
        self.touch(rel, current)
        try:
            return self._snapshot_path(rel).read_text(encoding="utf-8")
        except OSError:
            return current

    def clear(self) -> int:
        """Forget the cached results and the first-touch snapshots of the project; return how many files were removed."""
        removed = self.results.clear()
        snapshots = list((self.folder / "first-touch").glob("*"))
        for path in snapshots:
            path.unlink(missing_ok=True)
        return removed + len(snapshots)
