# Copyright 2026 The Fachwerk authors. Released under the MIT license.
"""The index of a Python project for the code tools: definitions with line ranges, variables, imports, class bases, SQL strings and query calls.

Standard library only (`ast`). The index is built with the `ast` module, kept in memory and cached on disk in a directory the caller passes in
(`Dirs.project_cache(root)`, mode 0600, never in the project). Symbolic links, hidden folders (which covers `.git` and `.claude/worktrees`), virtual environments,
`node_modules`, caches and build output are not indexed; the caller can leave out more (`skip`, for secrets).

An answer of the index always equals what a freshly built index would say. Every record carries a stamp of the file it was made from (modification time, change
time, size, inode and the SHA-256 of the content). A record is reused only when it is proven to belong to the current content:

- `build` (a start, the cache of an earlier process) reads every file that has a record and compares the content hash; only files whose content differs are parsed again.
- `sync` and `refresh` (the in-memory records during a session) trust the stamp when modification time, change time, size and inode are unchanged and the stamp is old enough
  that a write cannot have hidden in the clock granularity; otherwise they compare the content hash as well. A file that is written, then set back to its old size and
  modification time, still changes its change time, and a stamp younger than two seconds is always checked by content.

The cache file has a format version, the Python version and the root it was made for; it is replaced atomically, so a reader never sees a half written file, and a cache
that does not fit is ignored. Files are parsed by several processes when many are new.
"""

from __future__ import annotations

import ast
import contextlib
import dataclasses
import hashlib
import json
import os
import re
import stat
import sys
import tempfile
import time
from concurrent.futures import ProcessPoolExecutor
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

from fachwerk_mcp.code.pyast import bound_names, child_bodies, node_span, short

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

    from fachwerk_mcp.code.pyast import Definition

type Record = dict[str, Any]
type Entry = tuple[Record, Stamp]

CACHE_VERSION = 5
CACHE_NAME = "index.json"
PYTHON_TAG = [sys.version_info.major, sys.version_info.minor]
MAX_FILE_BYTES = 1_000_000
PARALLEL_FROM = 300
#: a stamp whose change time lies this close before the moment it was taken is checked by content (the clock of a file system is coarse)
RACY_NS = 2_000_000_000
SKIPPED_DIRS = {
    ".git",
    "node_modules",
    ".venv",
    "venv",
    "env",
    "__pycache__",
    "__pypackages__",
    ".mypy_cache",
    ".ruff_cache",
    "site-packages",
    "dist-packages",
    "build",
    "dist",
    "staticfiles",
    "htmlcov",
}
MIN_USE_LENGTH = 3
MIN_SQL_LENGTH = 12
MAX_SQL = 200
MAX_ORM = 300
MAX_VARIABLES = 600
_COLUMN = r"(?:\*|[\w.\"`]+|\w+\([^()]*\))(?:\s+AS\s+\w+)?"
SQL_TEXT = re.compile(
    rf"\b(SELECT\s+(?:DISTINCT\s+)?{_COLUMN}(?:\s*,\s*{_COLUMN})*\s+FROM\s+[\w.\"`(]"
    r"|INSERT\s+INTO\s+[\w.\"`]+|UPDATE\s+[\w.\"`]+\s+SET\s+\w+\s*="
    r"|DELETE\s+FROM\s+[\w.\"`]+|(?:CREATE|ALTER|DROP)\s+TABLE\s+[\w.\"`]+"
    r"|JOIN\s+[\w.\"`]+\s+(?:\w+\s+)?ON\s)",
    re.IGNORECASE,
)
#: a lower case keyword sequence whose object is an article, a pronoun or a preposition is a sentence (`delete from the cache`)
SENTENCE_OBJECT = re.compile(
    r"\b(?:from|into|table|update|join)\s+"
    r"(?:the|a|an|this|that|these|those|your|my|our|its|their|all|each|every|any|some"
    r"|of|for|to|in|on|with)\b",
)
#: receivers whose `execute()` and `fetch…()` are database calls (a cursor, a connection, a session)
DB_RECEIVER = re.compile(
    r"^(c|cur|cursor|conn|connection|con|db|database|session|engine|tx|transaction)$|cursor|connection",
    re.IGNORECASE,
)
DB_ONLY_METHODS = {"execute", "executemany", "fetchone", "fetchall"}
ORM_METHODS = {
    "filter",
    "exclude",
    "annotate",
    "aggregate",
    "select_related",
    "prefetch_related",
    "raw",
    "execute",
    "executemany",
    "fetchone",
    "fetchall",
    "get_queryset",
    "bulk_create",
    "bulk_update",
    "update_or_create",
    "get_or_create",
}


def empty_record(error: str = "") -> Record:
    """Return the record of a file without content (not found, too large, not readable)."""
    return {
        "lines": 0,
        "symbols": [],
        "variables": [],
        "classes": {},
        "uses": [],
        "imps": [],
        "sql": [],
        "orm": [],
        "error": error,
    }


def resolve_imports(tree: ast.Module, rel: str) -> list[str]:
    """Return the dotted module names a file imports (relative imports resolved from the folder of the file)."""
    package = rel.split("/")[:-1]
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            if node.level:
                base = package[: max(len(package) - (node.level - 1), 0)]
                module = ".".join([*base, *([node.module] if node.module else [])])
            else:
                module = node.module or ""
            if module:
                names.add(module)
                names.update(
                    f"{module}.{alias.name}"
                    for alias in node.names
                    if alias.name != "*"
                )
    return sorted(names)


def _symbols(tree: ast.Module, record: Record) -> None:
    """Collect the definitions of a module with their line ranges and signatures, and the bases of the classes."""
    symbols: list[Record] = record["symbols"]

    def add(node: Definition, qual: str, kind: str, signature: str) -> None:
        start, end = node_span(node)
        doc = (ast.get_docstring(node) or "").strip().splitlines()
        symbols.append(
            {
                "q": qual,
                "n": node.name,
                "k": kind,
                "l": start,
                "e": end,
                "s": signature,
                "doc": doc[0][:80] if doc else "",
                "c": node.col_offset,
            },
        )

    def collect(body: list[ast.stmt], prefix: str, *, in_class: bool) -> None:
        for node in body:
            if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
                returns = f" -> {short(node.returns, 40)}" if node.returns else ""
                add(
                    node,
                    prefix + node.name,
                    "method" if in_class else "function",
                    f"({short(node.args, 110)}){returns}",
                )
            elif isinstance(node, ast.ClassDef):
                bases = [short(b, 40) for b in node.bases]
                qual = prefix + node.name
                add(node, qual, "class", f"({', '.join(bases)})" if bases else "")
                record["classes"][qual] = {"b": bases}
                collect(node.body, qual + ".", in_class=True)
            else:
                for sub in child_bodies(node):
                    collect(sub, prefix, in_class=in_class)

    collect(tree.body, "", in_class=False)


def is_sql_text(value: str) -> bool:
    """Tell whether a string literal is SQL: keyword sequences (`SELECT cols FROM t`, `INSERT INTO t`, …) written in capitals or in lower case, never a sentence such as `Select a plugin from the list` or `delete from the cache`."""
    match = SQL_TEXT.search(value)
    if match is None:
        return False
    found = match.group(1)
    first = found.split(None, 1)[0]
    if first.isupper():
        return True
    return not first.istitle() and SENTENCE_OBJECT.search(found) is None


def _sql_argument(node: ast.Call) -> bool:
    """Tell whether the first argument of a call is an SQL string literal (also an f-string with SQL in its literal parts)."""
    if not node.args:
        return False
    first = node.args[0]
    if isinstance(first, ast.Constant) and isinstance(first.value, str):
        return is_sql_text(first.value)
    if isinstance(first, ast.JoinedStr):
        parts = (
            part.value if isinstance(part, ast.Constant) else "x"
            for part in first.values
        )
        return is_sql_text("".join(str(part) for part in parts))
    return False


def query_method(node: ast.Call) -> str:
    """Return the method name of a database or ORM query call, else an empty string: `.execute()` and `.fetch…()` count only on a cursor, connection or session (by the name of the receiver) or with an SQL string as first argument, the ORM methods on anything."""
    func = node.func
    if not isinstance(func, ast.Attribute) or func.attr not in ORM_METHODS:
        return ""
    if func.attr not in DB_ONLY_METHODS:
        return func.attr
    receiver = func.value
    if isinstance(receiver, ast.Call) and isinstance(receiver.func, ast.Attribute):
        name = receiver.func.attr
    elif isinstance(receiver, ast.Name):
        name = receiver.id
    elif isinstance(receiver, ast.Attribute):
        name = receiver.attr
    else:
        name = ""
    return func.attr if DB_RECEIVER.search(name) or _sql_argument(node) else ""


def _variables(tree: ast.Module, record: Record) -> None:
    """Collect the module and class level variables (`x = 1`, `x: int = 1`, tuples, `type X = …`) as symbols of the kind `variable` (or `type`) with the full range of their statement."""
    found: list[Record] = record["variables"]

    def collect(body: list[ast.stmt], prefix: str) -> None:
        for node in body:
            if isinstance(node, ast.ClassDef):
                collect(node.body, f"{prefix}{node.name}.")
            elif isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
                continue
            elif names := bound_names(node):
                is_alias = isinstance(node, ast.TypeAlias)
                value = getattr(node, "value", None)
                signature = ""
                if isinstance(node, ast.AnnAssign):
                    signature = f": {short(node.annotation, 40)}"
                if value is not None and len(names) == 1:
                    signature += f" = {short(value, 50)}"
                found.extend(
                    {
                        "q": prefix + name,
                        "n": name,
                        "k": "type" if is_alias else "variable",
                        "l": node.lineno,
                        "e": node.end_lineno or node.lineno,
                        "s": signature,
                        "doc": "",
                        "c": node.col_offset,
                    }
                    for name in names
                )
            else:
                for sub in child_bodies(node):
                    collect(sub, prefix)

    collect(tree.body, "")
    del found[MAX_VARIABLES:]


def analyse_source(text: str, rel: str) -> Record:
    """Parse one Python file and return what the tools need: symbols, variables, class bases, used names, imports, SQL strings and query calls."""
    record = empty_record()
    record["lines"] = len(text.splitlines())
    try:
        tree = ast.parse(text)
    except (SyntaxError, ValueError, RecursionError) as error:
        record["error"] = f"{type(error).__name__}: {error}"
        return record
    _symbols(tree, record)
    _variables(tree, record)
    uses: set[str] = set()
    sql_rows: list[list[Any]] = record["sql"]
    orm_rows: list[list[Any]] = record["orm"]
    for node in ast.walk(tree):
        if (
            isinstance(node, ast.Constant)
            and isinstance(node.value, str)
            and len(node.value) >= MIN_SQL_LENGTH
            and len(sql_rows) < MAX_SQL
            and is_sql_text(node.value)
        ):
            sql_rows.append([node.lineno, " ".join(node.value.split())[:120]])
        elif (
            isinstance(node, ast.Call)
            and query_method(node)
            and len(orm_rows) < MAX_ORM
        ):
            orm_rows.append([node.lineno, query_method(node)])
        if isinstance(node, ast.Name):
            uses.add(node.id)
        elif isinstance(node, ast.Attribute):
            uses.add(node.attr)
        elif isinstance(node, ast.ImportFrom | ast.Import):
            uses.update(alias.name.rsplit(".", 1)[-1] for alias in node.names)
    record["uses"] = sorted(n for n in uses if len(n) >= MIN_USE_LENGTH)
    record["imps"] = resolve_imports(tree, rel)
    return record


@dataclass(frozen=True)
class Stamp:
    """What a record was made from: the file system data of the file and the hash of its content (empty when the content was not read)."""

    mtime_ns: int
    ctime_ns: int
    size: int
    inode: int
    digest: str
    seen_ns: int

    @classmethod
    def of(cls, info: os.stat_result, digest: str, seen_ns: int) -> Stamp:
        """Take the stamp of a file from its `stat` result, the hash of its content and the clock before it was read."""
        return cls(
            info.st_mtime_ns,
            info.st_ctime_ns,
            info.st_size,
            info.st_ino,
            digest,
            seen_ns,
        )

    @classmethod
    def unreadable(cls, seen_ns: int) -> Stamp:
        """Return the stamp of a file that could not be read; it never matches, so the file is looked at again."""
        return cls(0, 0, 0, 0, "", seen_ns)

    def trusts(self, info: os.stat_result) -> bool:
        """Tell whether the file system data alone proves that the file is unchanged: all of it equal and the stamp old enough that a write cannot hide in the clock granularity."""
        current = (info.st_mtime_ns, info.st_ctime_ns, info.st_size, info.st_ino)
        recorded = (self.mtime_ns, self.ctime_ns, self.size, self.inode)
        if current != recorded:
            return False
        return 0 < self.ctime_ns < self.seen_ns - RACY_NS


def analyse_file(root: str, rel: str) -> Entry:
    """Read and analyse one file below `root` (a top-level function, so that worker processes can run it); return its record and its stamp."""
    path = Path(root) / rel
    seen = time.time_ns()
    try:
        with path.open("rb") as handle:
            info = os.fstat(handle.fileno())
            data = handle.read(MAX_FILE_BYTES + 1)
    except OSError as error:
        return empty_record(str(error)), Stamp.unreadable(seen)
    if len(data) > MAX_FILE_BYTES:
        return empty_record("file too large to index"), Stamp.of(info, "", seen)
    digest = hashlib.sha256(data).hexdigest()
    try:
        text = data.decode("utf-8-sig")  # a BOM is not code
    except UnicodeDecodeError as error:
        return empty_record(str(error)), Stamp.of(info, digest, seen)
    return analyse_source(text, rel), Stamp.of(info, digest, seen)


def _still_valid(
    root: Path, rel: str, stamp: Stamp, *, trust_stamp: bool
) -> Stamp | None:
    """Return the stamp of a file whose record is still right (the same, or renewed after the data of the file system changed but the content did not), None when it must be parsed again."""
    path = root / rel
    seen = time.time_ns()
    try:
        info = path.lstat()
    except OSError:
        return None
    if not stat.S_ISREG(info.st_mode):
        return None
    if trust_stamp and stamp.trusts(info):
        return stamp
    if not stamp.digest or info.st_size > MAX_FILE_BYTES:
        return None
    try:
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
    except OSError:
        return None
    return Stamp.of(info, digest, seen) if digest == stamp.digest else None


def _write_atomic(path: Path, text: str) -> None:
    """Write a file next to its place (mode 0600) and move it over the old one, so that nobody reads half of it."""
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd, temp_name = tempfile.mkstemp(dir=path.parent, prefix=".index-", suffix=".tmp")
    temp = Path(temp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        temp.replace(path)
    except OSError:
        with contextlib.suppress(OSError):
            temp.unlink()
        raise


def _entry_from_json(item: object) -> Entry | None:
    """Return the record and stamp of one cache entry, None when it is not shaped like one."""
    if not isinstance(item, dict):
        return None
    record, raw = item.get("record"), item.get("stamp")
    template = empty_record()
    if (
        not isinstance(record, dict)
        or record.keys() != template.keys()
        or not all(isinstance(record[k], type(v)) for k, v in template.items())
        or not isinstance(raw, dict)
    ):
        return None
    try:
        stamp = Stamp(**raw)
    except TypeError:
        return None
    numbers = (stamp.mtime_ns, stamp.ctime_ns, stamp.size, stamp.inode, stamp.seen_ns)
    if not all(
        isinstance(n, int) and not isinstance(n, bool) for n in numbers
    ) or not isinstance(stamp.digest, str):
        return None
    return record, stamp


def _differs(old: Entry, new: Entry) -> bool:
    """Tell whether a file that was parsed again has other content than before (by the hash; a file whose content was not read counts as changed when its record or file system data differ)."""
    (old_record, old_stamp), (new_record, new_stamp) = old, new
    if old_stamp.digest or new_stamp.digest:
        return old_stamp.digest != new_stamp.digest
    return old_record != new_record or dataclasses.replace(
        old_stamp, seen_ns=0
    ) != dataclasses.replace(new_stamp, seen_ns=0)


def walk_project(root: Path) -> Iterator[tuple[Path, list[str]]]:
    """Yield (folder, file names) for every folder of a project the index looks at: links are not followed; hidden folders, virtual environments and build output are left out."""
    for folder, dirs, names in os.walk(root, followlinks=False):
        dirs[:] = [
            d
            for d in dirs
            if d not in SKIPPED_DIRS
            and not d.startswith(".")
            and not (Path(folder) / d / "pyvenv.cfg").is_file()
        ]
        yield Path(folder), names


@dataclass
class SyncResult:
    """The files that differed between the index and the disk when `Index.sync` ran (relative paths, sorted)."""

    created: list[str] = field(default_factory=list)
    changed: list[str] = field(default_factory=list)
    deleted: list[str] = field(default_factory=list)

    def __bool__(self) -> bool:
        """Tell whether anything differed."""
        return bool(self.created or self.changed or self.deleted)


class Index:
    """The index of all Python files of a project, cached on disk and refreshed per file when it changes."""

    def __init__(
        self,
        root: Path,
        *,
        cache_dir: Path | None = None,
        skip: Callable[[str], bool] | None = None,
    ) -> None:
        """Remember the root; `cache_dir` is where the cache file lives (None: no cache on disk); `skip(rel)` leaves a file out (secret names)."""
        self.root = root
        self.skip = skip or (lambda _rel: False)
        self.files: dict[str, Record] = {}
        self.cache_path = cache_dir / CACHE_NAME if cache_dir is not None else None
        self.parsed = 0
        self.seconds = 0.0
        self.generation = 0
        self._stamps: dict[str, Stamp] = {}
        self._built = False
        self._dotted: dict[str, str] = {}

    @property
    def use_cache(self) -> bool:
        """Tell whether the index keeps a cache file on disk."""
        return self.cache_path is not None

    def scan(self) -> list[str]:
        """Return the relative paths of the Python files, sorted (links are not followed and not indexed; hidden folders, virtual environments and build output are left out)."""
        found: list[str] = []
        for base, names in walk_project(self.root):
            for name in names:
                if not name.endswith(".py"):
                    continue
                path = base / name
                rel = path.relative_to(self.root).as_posix()
                if path.is_symlink() or not path.is_file() or self.skip(rel):
                    continue
                found.append(rel)
        return sorted(found)

    def _load(self) -> dict[str, Entry]:
        """Return the entries of the cache file (empty when there is none or it was made by another format, Python version or root)."""
        if self.cache_path is None:
            return {}
        try:
            data = json.loads(self.cache_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        if (
            not isinstance(data, dict)
            or data.get("version") != CACHE_VERSION
            or data.get("python") != PYTHON_TAG
            or data.get("root") != str(self.root)
            or not isinstance(data.get("files"), dict)
        ):
            return {}
        entries: dict[str, Entry] = {}
        for rel, item in data["files"].items():
            if entry := _entry_from_json(item):
                entries[rel] = entry
        return entries

    def _analyse_many(self, todo: list[str]) -> dict[str, Entry]:
        """Parse the files; many of them are parsed by several processes."""
        if len(todo) > PARALLEL_FROM:
            with ProcessPoolExecutor(max_workers=min(8, os.cpu_count() or 2)) as pool:
                results = pool.map(
                    analyse_file, [str(self.root)] * len(todo), todo, chunksize=40
                )
                return dict(zip(todo, results, strict=True))
        return {rel: analyse_file(str(self.root), rel) for rel in todo}

    def _assemble(
        self,
        rels: list[str],
        known: dict[str, Entry],
        *,
        trust_stamp: bool,
    ) -> tuple[dict[str, Entry], list[str]]:
        """Return the entries of `rels` (sorted by path) and the files that had to be parsed: records of `known` are reused only when they are proven to belong to the current content."""
        entries: dict[str, Entry] = {}
        todo: list[str] = []
        for rel in rels:
            old = known.get(rel)
            stamp = (
                _still_valid(self.root, rel, old[1], trust_stamp=trust_stamp)
                if old
                else None
            )
            if old and stamp:
                entries[rel] = (old[0], stamp)
            else:
                todo.append(rel)
        entries.update(self._analyse_many(todo))
        return dict(sorted(entries.items())), todo

    def _adopt(self, entries: dict[str, Entry]) -> None:
        """Swap in a new table (a reader in another thread never sees a half built index)."""
        self.files = {rel: entry[0] for rel, entry in entries.items()}
        self._stamps = {rel: entry[1] for rel, entry in entries.items()}
        self._dotted = {}
        self._built = True

    def build(self, *, rebuild: bool = False) -> None:
        """Index all files; records of the cache come back only for files whose content hash still matches, many new files are parsed in parallel; `rebuild` ignores the cache."""
        started = time.monotonic()
        rels = self.scan()
        cached = {} if rebuild else self._load()
        entries, todo = self._assemble(rels, cached, trust_stamp=False)
        self._adopt(entries)
        self.parsed = len(todo)
        if self.use_cache and (todo or cached.keys() != entries.keys()):
            self.save()
        self.generation += 1
        self.seconds = time.monotonic() - started

    def sync(self) -> SyncResult:
        """Bring the index up to date with the disk (changes from outside: an editor, `git checkout`, another tool) and say which files differ.

        Files whose stamp proves them unchanged are not read; the others are compared by content hash and parsed again only when the content differs, so the result equals
        a fresh `build`. The cache file is not read (the records in memory are compared). An index that was never built is a full `build`.
        """
        if not self._built:
            self.build()
            return SyncResult(created=sorted(self.files))
        rels = self.scan()
        old_files = self.files
        known = {rel: (old_files[rel], self._stamps[rel]) for rel in old_files}
        entries, todo = self._assemble(rels, known, trust_stamp=True)
        created = [rel for rel in rels if rel not in old_files]
        deleted = [rel for rel in old_files if rel not in entries]
        changed = [
            rel
            for rel in todo
            if rel in old_files and _differs(known[rel], entries[rel])
        ]
        result = SyncResult(created, sorted(changed), sorted(deleted))
        self._adopt(entries)
        if result:
            self.generation += 1
            if self.use_cache:
                self.save()
        return result

    def save(self) -> bool:
        """Write the cache file (mode 0600, atomic); return False when that is not possible (the index then works, only slower at the next start)."""
        if self.cache_path is None:
            return False
        payload = json.dumps(
            {
                "version": CACHE_VERSION,
                "python": PYTHON_TAG,
                "root": str(self.root),
                "files": {
                    rel: {"stamp": asdict(self._stamps[rel]), "record": record}
                    for rel, record in self.files.items()
                },
            },
            separators=(",", ":"),
        )
        try:
            _write_atomic(self.cache_path, payload)
        except OSError:
            return False
        return True

    def refresh(self, rel: str) -> Record:
        """Return the record of a file, parsing it again when it changed on disk (or was created or removed)."""
        old, stamp = self.files.get(rel), self._stamps.get(rel)
        if old is not None and stamp is not None:
            renewed = _still_valid(self.root, rel, stamp, trust_stamp=True)
            if renewed is not None:
                self._stamps[rel] = renewed
                return old
        try:
            (self.root / rel).stat()
        except OSError:
            self.files.pop(rel, None)
            self._stamps.pop(rel, None)
            self._dotted = {}
            self.generation += 1
            return empty_record("file not found")
        record, new_stamp = analyse_file(str(self.root), rel)
        self.files[rel] = record
        self._stamps[rel] = new_stamp
        self.files = dict(sorted(self.files.items()))
        self._dotted = {}
        self.generation += 1
        return record

    def symbols(
        self,
        *,
        migrations: bool = False,
        variables: bool = False,
    ) -> Iterator[tuple[str, Record]]:
        """Yield (relative path, symbol record) for every indexed definition (with `variables` also the module and class level variables)."""
        for rel, record in self.files.items():
            if not migrations and "/migrations/" in "/" + rel:
                continue
            for symbol in record["symbols"]:
                yield rel, symbol
            if variables:
                for symbol in record.get("variables", []):
                    yield rel, symbol

    def dotted(self) -> dict[str, str]:
        """Return relative path to dotted module name."""
        if not self._dotted:
            for rel in self.files:
                parts = rel[:-3].split("/")
                if parts[-1] == "__init__":
                    parts = parts[:-1]
                self._dotted[rel] = ".".join(parts)
        return self._dotted

    def find_module(self, dotted: str) -> str:
        """Return the file of a dotted module name (the match may start below the project root, as in a `src` layout)."""
        best = ""
        for rel, name in self.dotted().items():
            if (name == dotted or name.endswith("." + dotted)) and (
                not best or len(rel) < len(best)
            ):
                best = rel
        return best

    def targets(self, rel: str) -> set[str]:
        """Return the dotted names under which other files may import a file.

        The full name, the name without a `src` or `lib` prefix, and the trailing parts of the name (at least two): in a monorepo or a namespace package the import root is a folder inside the project
        (`libs/util/util/text.py` is imported as `util.text`).
        """
        name = self.dotted().get(rel, "")
        first, _, rest = name.partition(".")
        found = {name, rest} - {""} if first in {"src", "lib"} else {name} - {""}
        parts = name.split(".")
        found.update(".".join(parts[start:]) for start in range(1, len(parts) - 1))
        return found

    def importers(self, rel: str) -> list[str]:
        """Return the files that import the module of `rel`."""
        wanted = self.targets(rel)
        return sorted(
            other
            for other, record in self.files.items()
            if other != rel and wanted & set(record["imps"])
        )

    def internal_imports(self, rel: str) -> list[str]:
        """Return the project files that `rel` imports."""
        known = {name: path for path in self.files for name in self.targets(path)}
        result = {
            known[imp]
            for imp in self.files[rel]["imps"]
            if imp in known and known[imp] != rel
        }
        return sorted(result)
