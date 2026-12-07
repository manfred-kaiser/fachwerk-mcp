# Copyright 2026 Manfred Kaiser. Released under the MIT license.
# ruff: noqa: C901
# pylint: disable=too-many-branches
"""`ToolboxBase`: the state and the lookups every tool of the toolbox shares.

The toolbox is one object per project whose public methods are the tools. It is split into topic modules; each defines a **mixin** that derives from `ToolboxBase`
and uses only what this class declares. `Toolbox` (in `__init__.py`) lists the mixins before `ToolboxBase`. Mixins add methods, never fields: state belongs here.

The typed surface of `ToolboxBase`

Fields (a dataclass; the constructor takes the first ones, the rest have defaults):

* `files: FileAccess`: reads, writes, path checks, secrets, the "seen" bookkeeping (`files.rel`, `files.read`, `files.write`, `files.is_secret`, `files.mark_seen`, `files.stale`).
* `index: Index`: the syntax index (`index.files`, `index.refresh`, `index.symbols`, `index.generation`, ...).
* `gate: CodeGate`: the write gate. Required: pass one, or build the toolbox with `ToolboxBase.create`, which makes the default gate of the project.
* `python: str`: the interpreter of the project (`""` becomes the detected one).
* `lsp: LspHub | None`: the language-server hub, `None` when there is none.
* `notes: list[str]`, `reads: dict[str, list[int]]`: the model's notes and the sizes of what each file returned (`count_read`).
* `changes: list[Change]`: what the tools changed in this session, for the report; `history: list[list[HistoryEntry]]`: the groups `undo_changes` can take back
  (`HistoryEntry` = `(path, text before or None for a new file, text after or None for a deleted file)`), kept to `MAX_HISTORY`.
* `can_write: bool`, `line_tools: bool`: the write tools are on; the tools by line number are offered.
* `version: int`: counts the writes of the tools (a tool that changes files adds 1).
* `root: Path` (not a constructor argument): `files.root`.

The methods:

* `tool_names(*, write) -> list[str]`: the tools offered for the level.
* `locate(symbol) -> tuple[str, Record]`: one definition or variable by `path.py:Qual.name`, `Qual.name`, `Class/name`, `name`, `name#2`, `path.py:line`; `ToolError` with candidates.
* `owner_of(rel, line) -> str`: the qualified name of the innermost definition around a line (`"(module level)"` outside).
* `class_map() -> tuple[ClassTable, ClassTable]`: (class name to definitions, base class name to direct subclasses), cached by `index.generation`.
* `names_map() -> dict[str, list[tuple[str, Record]]]`: definition name to places, cached by `index.generation`.
* `_symbol(rel, qual) -> Record | None`, `_base_classes(rel, qual)`, `_ancestors(rel, qual)`, `_inherited(symbol)`: class and member lookups.
* `count_read(rel, text) -> None`.
* `_python_file(path, tool) -> str`: the checked relative path of a Python file (`ToolError` for another file); `_merge_history(mark) -> None`: join the undo groups
  made since `mark` into one; `_check_dependents(changes) -> str`: type check the files that use what a change alters before it is written (`ToolError` when it breaks one).

Types for the signatures: `ClassEntry`, `ClassTable`, `HistoryEntry`, `Record` (from `fachwerk_mcp.code.index`).
"""

from __future__ import annotations

import ast
import difflib
import re
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Self

from fachwerk_mcp.code.env import find_environment
from fachwerk_mcp.code.findings import PYTHON_SUFFIXES
from fachwerk_mcp.code.gate import CodeGate, find_project_python
from fachwerk_mcp.code.pyast import find_definition
from fachwerk_mcp.code.search import parse_pattern
from fachwerk_mcp.code.toolbox.constants import (
    CODE_READ_TOOLS,
    LINE_TOOLS,
    LSP_TOOLS,
    MAX_ANCESTORS,
    MAX_HISTORY,
    WRITE_TOOLS,
)
from fachwerk_mcp.code.toolbox.helpers import ToolError, is_test_path
from fachwerk_mcp.lsp.hub import ROLE_TYPES

if TYPE_CHECKING:
    from collections.abc import Mapping
    from pathlib import Path
    from typing import Any

    from fachwerk_mcp.code.index import Index, Record
    from fachwerk_mcp.code.toolbox.files import FileAccess
    from fachwerk_mcp.code.toolbox.plans import Change
    from fachwerk_mcp.lsp.hub import LspHub

type ClassEntry = tuple[str, str]
"""A class of the project: (file, qualified name)."""
type ClassTable = dict[str, list[ClassEntry]]
"""Class name to its definitions, or base class name to its direct subclasses."""
type HistoryEntry = tuple[str, str | None, str | None]
"""One file of an undo group: (path, text before or None for a new file, text after or None for a deleted file)."""

MODULE_LEVEL = "(module level)"


@dataclass
class ToolboxBase:
    """The tools of the set `code` for one project: state and lookups; the topic mixins add the tools (docstring = description, signature = schema)."""

    files: FileAccess
    index: Index
    gate: CodeGate
    python: str = ""
    lsp: LspHub | None = None
    notes: list[str] = field(default_factory=list)
    reads: dict[str, list[int]] = field(default_factory=dict)
    changes: list[Change] = field(default_factory=list)
    can_write: bool = True
    #: offer the tools that work by line number (off by default)
    line_tools: bool = False
    #: set for the length of one call by the tool layer: a write goes through the gate and answers what it would do, but writes nothing
    preview: bool = False
    #: the command of the test runner the user chose for the project, which the hints name (empty: the detected one)
    test_override: str = ""
    version: int = 0
    #: what `undo_changes` can take back: groups of entries, the newest last
    history: list[list[HistoryEntry]] = field(default_factory=list)
    #: whether the answer of a write already named the target Python version (once per project and session)
    target_noted: bool = False
    #: how many groups were ever put into `history` (a mark that survives the cut at `MAX_HISTORY`, unlike the length)
    history_added: int = 0
    root: Path = field(init=False)
    _classes: tuple[int, ClassTable, ClassTable] | None = field(
        init=False,
        default=None,
        repr=False,
    )
    _names: tuple[int, dict[str, list[tuple[str, Record]]]] | None = field(
        init=False,
        default=None,
        repr=False,
    )

    def __post_init__(self) -> None:
        """Take the root of the files and the interpreter of the project (the detected one when none was given)."""
        self.root = self.files.root
        self.python = self.python or find_environment(self.root).python

    @classmethod
    def create(
        cls,
        files: FileAccess,
        index: Index,
        *,
        python: str = "",
        lsp: LspHub | None = None,
        config_file: Path | None = None,
        overrides: Mapping[str, Any] | None = None,
    ) -> Self:
        """Build the toolbox with the default gate of the project.

        The gate follows `[code_gate]` in `config_file`, with `overrides` (the project's own table) on top; `python` is the
        interpreter; when empty, the one named in `config_file` for the project or the detected one. `can_write` and `line_tools` are plain attributes: set them
        on the result.
        """
        interpreter = python or find_project_python(
            files.root,
            global_file=config_file,
        )
        gate = CodeGate.from_config(files.root, config_file, overrides=overrides)
        return cls(files, index, gate, python=interpreter, lsp=lsp)

    # -- the tools on offer
    def tool_names(self, *, write: bool) -> list[str]:
        """Return the names of the tools for the permissions of the caller (the language-server tools only when a server is set up); the MCP server and any other front end get the same ones."""
        names = [*CODE_READ_TOOLS, "note"]
        names += ["check", "check_changed"]
        if self.lsp is not None and not self.lsp.problem(ROLE_TYPES, self.root):
            names += list(LSP_TOOLS)
        if write:
            names += [
                name
                for name in WRITE_TOOLS
                if self.line_tools or name not in LINE_TOOLS
            ]
        return names

    # -- shared helpers
    def _python_file(self, path: str, tool: str) -> str:
        """Return the relative path of a Python file; `ToolError` for other files (the index, the syntax tree and the type server only understand Python)."""
        rel = self.files.rel(path)
        if not rel.endswith(PYTHON_SUFFIXES):
            msg = f"{tool} understands only Python files (.py, .pyi); {rel} is not one. Read other files with code_read and code_grep; change them with the tools of your client."
            raise ToolError(msg)
        return rel

    def _require_python(self, rel: str, tool: str) -> None:
        """Refuse (`ToolError`) a file that is not Python for a tool that writes: the checks of the write gate only exist for Python. The caller has checked the path and the secret files before."""
        if not rel.endswith(PYTHON_SUFFIXES):
            msg = (
                f"{tool} changes only Python files (.py, .pyi); {rel} is not one. "
                "Change other files with the tools of your client. Nothing was written."
            )
            raise ToolError(msg)

    def _push_history(self, group: list[HistoryEntry]) -> None:
        """Put one undo group in and keep the newest `MAX_HISTORY` groups."""
        self.history.append(group)
        self.history_added += 1
        del self.history[:-MAX_HISTORY]

    def _history_mark(self) -> int:
        """Return the mark for `_merge_history` and `_drop_history`: it stays right when the history is cut."""
        return self.history_added

    def _drop_history(self, mark: int) -> None:
        """Remove the undo groups made since `mark` (a write that was put back)."""
        count = min(self.history_added - mark, len(self.history))
        if count > 0:
            del self.history[-count:]
        self.history_added = mark

    def _merge_history(self, mark: int) -> None:
        """Join the undo entries made since `mark` into one group (a batch or a rename is taken back as a whole) and keep the newest groups only."""
        count = min(self.history_added - mark, len(self.history))
        merged = (
            [entry for group in self.history[-count:] for entry in group]
            if count > 0
            else []
        )
        if count > 0:
            del self.history[-count:]
        self.history_added = mark
        if merged:
            self._push_history(merged)

    def _hinted_file(self, hint: str) -> str:
        """Return the file a `path.py` hint names: the path from the project root, or the one Python file whose path ends with it (`pyast.py`, `code/pyast.py`); `ToolError` when there is none or several."""
        rel = self.files.rel(hint)
        if self.files.exists(rel):
            return rel
        tail = "/" + rel
        found = [path for path in self.index.scan() if path.endswith(tail)]
        if len(found) == 1:
            return found[0]
        if found:
            msg = f"{hint} names {len(found)} files: {', '.join(found[:8])}. Give more of the path."
            raise ToolError(msg)
        msg = f"There is no Python file {hint} in the project. Use code_find with the name of the definition, or code_read with a folder to see the files."
        raise ToolError(msg)

    def _similar_names(self, name: str, hint: str) -> str:
        """Return the sentence that follows "No definition named": the definitions with a similar name (a guessed name is the usual reason), or the advice to search."""
        wanted = name.rsplit(".", 1)[-1].lower()
        names: dict[str, str] = {}
        for rel, sym in self.index.symbols(migrations=bool(hint), variables=False):
            if not hint or rel == hint:
                names.setdefault(sym["n"].lower(), f"{rel}:{sym['q']}")
        close = difflib.get_close_matches(wanted, list(names), n=3, cutoff=0.7)
        if not close:
            return "Use code_find with part of the name."
        return "Did you mean " + " or ".join(names[item] for item in close) + "?"

    # -- lookups
    def locate(self, symbol: str) -> tuple[str, Record]:
        """Find one definition or variable by `path.py:Qual.name`, `Qual.name`, `Class/name`, `name`, `name#2` or `path.py:line`; `ToolError` with candidates when it is unclear. `path.py` may be the end of the path (`pyast.py`)."""
        hint, name = "", symbol.strip()
        other = re.fullmatch(r"([^:\s]+\.\w{1,8}):.+", name)
        if other and not other.group(1).endswith(PYTHON_SUFFIXES):
            msg = f"A definition is only in Python files (.py, .pyi); {other.group(1)} is not one. Read other files with code_read and code_grep."
            raise ToolError(msg)
        by_line = re.fullmatch(r"(.+\.py):(\d+)", name)
        if by_line:
            rel_line = self._hinted_file(by_line.group(1))
            number = int(by_line.group(2))
            record = self.index.refresh(rel_line)
            covering = [s for s in record["symbols"] if s["l"] <= number <= s["e"]] or [
                s for s in record.get("variables", []) if s["l"] <= number <= s["e"]
            ]
            if not covering:
                msg = f"Line {number} of {rel_line} is in no definition (module level code). Use code_read with `path:first-last`."
                raise ToolError(msg)
            return rel_line, min(covering, key=lambda s: s["e"] - s["l"])
        if ":" in name and name.split(":", 1)[0].endswith(".py"):
            hint, name = name.split(":", 1)
            hint = self._hinted_file(hint)
            self.index.refresh(hint)
        pattern = parse_pattern(name)
        if pattern.parts:
            name = ".".join(pattern.parts)
        found = [
            (rel, sym)
            for rel, sym in self.index.symbols(migrations=bool(hint), variables=True)
            if (not hint or rel == hint)
            and (
                sym["q"] == name
                or ("." not in name and sym["n"] == name)
                or sym["q"].endswith("." + name)
            )
        ]
        if pattern.ordinal:
            same = sorted(
                (item for item in found if item[1]["q"] == name),
                key=lambda item: (item[0], item[1]["l"]),
            )
            found = same[pattern.ordinal - 1 : pattern.ordinal]
        if len(found) > 1:
            definitions = [
                item for item in found if item[1]["k"] not in {"variable", "type"}
            ]
            narrowed = [
                item for item in (definitions or found) if not is_test_path(item[0])
            ]
            exact = [item for item in (narrowed or found) if item[1]["q"] == name]
            found = exact or narrowed or found
        if not found:
            msg = f"No definition named {symbol}. {self._similar_names(name, hint)}"
            raise ToolError(msg)
        if len(found) > 1:
            # several definitions of one name in one file (setter, overload, conditional) are told apart by their ordinal
            counted: dict[tuple[str, str], int] = {}
            names = []
            for rel, sym in found[:8]:
                key = (rel, sym["q"])
                counted[key] = counted.get(key, 0) + 1
                twins = sum((r, s["q"]) == key for r, s in found) > 1
                names.append(
                    f"{rel}:{sym['q']}" + (f"#{counted[key]}" if twins else ""),
                )
            listing = "; ".join(names)
            msg = f"{symbol} is ambiguous ({len(found)} matches). Give path:name, for example: {listing}"
            raise ToolError(msg)
        return found[0]

    def owner_of(self, rel: str, line: int) -> str:
        """Return the qualified name of the innermost definition around a line."""
        inside = [
            s
            for s in self.index.files.get(rel, {"symbols": []})["symbols"]
            if s["l"] <= line <= s["e"]
        ]
        return (
            min(inside, key=lambda s: s["e"] - s["l"])["q"] if inside else MODULE_LEVEL
        )

    def class_map(self) -> tuple[ClassTable, ClassTable]:
        """Return (class name to definitions, base class name to direct subclasses), rebuilt when the index changed."""
        if self._classes is None or self._classes[0] != self.index.generation:
            classes: ClassTable = {}
            subs: ClassTable = {}
            for rel, record in self.index.files.items():
                for qual, info in record["classes"].items():
                    if "." in qual:
                        continue
                    classes.setdefault(qual, []).append((rel, qual))
                    for base in info["b"]:
                        subs.setdefault(
                            re.split(r"[\[(]", base)[0].rsplit(".", 1)[-1],
                            [],
                        ).append((rel, qual))
            self._classes = (self.index.generation, classes, subs)
        return self._classes[1], self._classes[2]

    def names_map(self) -> dict[str, list[tuple[str, Record]]]:
        """Return definition name to [(file, symbol)] without migrations, rebuilt when the index changed."""
        if self._names is None or self._names[0] != self.index.generation:
            names: dict[str, list[tuple[str, Record]]] = {}
            for rel, sym in self.index.symbols():
                names.setdefault(sym["n"], []).append((rel, sym))
            self._names = (self.index.generation, names)
        return self._names[1]

    def _symbol(self, rel: str, qual: str) -> Record | None:
        """Return the indexed definition `qual` of a file, or None."""
        return next(
            (
                s
                for s in self.index.files.get(rel, {"symbols": []})["symbols"]
                if s["q"] == qual
            ),
            None,
        )

    def _base_classes(self, rel: str, qual: str) -> list[ClassEntry]:
        """Return the project classes `(file, qualified name)` a class names as its bases, in their order; a name that several project classes share is taken from the same file, else from the imports of the file, else outside the tests."""
        record = self.index.files.get(rel)
        if record is None:
            return []
        classes, _subs = self.class_map()
        imported = set(record["imps"])
        found: list[ClassEntry] = []
        for base in record["classes"].get(qual, {"b": []})["b"]:
            key = re.split(r"[\[(]", base)[0].rsplit(".", 1)[-1]
            candidates = [c for c in classes.get(key, []) if c != (rel, qual)]
            preferred = (
                [c for c in candidates if c[0] == rel]
                or [
                    c
                    for c in candidates
                    if any(
                        f"{target}.{c[1]}" in imported
                        for target in self.index.targets(c[0])
                    )
                ]
                or [c for c in candidates if not is_test_path(c[0])]
                or candidates
            )
            if preferred:
                found.append(preferred[0])
        return found

    def _ancestors(self, rel: str, qual: str) -> list[ClassEntry]:
        """Return the project base classes of a class, nearest first (depth first, left to right; like the method resolution order of Python for hierarchies without diamonds), at most `MAX_ANCESTORS`."""
        order: list[ClassEntry] = []
        pending = list(reversed(self._base_classes(rel, qual)))
        while pending and len(order) < MAX_ANCESTORS:
            item = pending.pop()
            if item in order or item == (rel, qual):
                continue
            order.append(item)
            pending.extend(reversed(self._base_classes(*item)))
        return order

    def _inherited(self, symbol: str) -> tuple[str, Record, str] | None:
        """Find `Class.name` that the class does not define itself: in its project base classes; return `(file, definition, note)` or None. `ToolError` for an `__init__` that `@dataclass` writes."""
        hint, name = "", symbol.strip()
        if ":" in name and name.split(":", 1)[0].endswith(".py"):
            hint, name = name.split(":", 1)
            hint = self.files.rel(hint)
        owner, _, member = name.rpartition(".")
        if not owner or not member or "." in owner:
            return None
        classes, _subs = self.class_map()
        owners = [c for c in classes.get(owner, []) if not hint or c[0] == hint]
        if len(owners) > 1:
            owners = [c for c in owners if not is_test_path(c[0])] or owners
        if len(owners) != 1:
            return None
        rel, qual = owners[0]
        for base_rel, base_qual in self._ancestors(rel, qual):
            found = self._symbol(base_rel, f"{base_qual}.{member}")
            if found is not None:
                note = f"# {owner}.{member} is not defined in {owner} ({rel}), inherited from {base_qual} ({base_rel}:{found['l']})\n"
                return base_rel, found, note
        if member == "__init__":
            node = find_definition(ast.parse(self.files.read(rel)), [qual])
            if isinstance(node, ast.ClassDef) and any(
                "dataclass" in ast.unparse(d) for d in node.decorator_list
            ):
                post = self._symbol(rel, f"{qual}.__post_init__")
                msg = (
                    f"{owner}.__init__ is not in the source: @dataclass generates it from the fields of the class ({rel}:{node.lineno}, code_read {owner} shows them)."
                    + (
                        f" Own steps afterwards: {owner}.__post_init__ ({rel}:{post['l']})."
                        if post
                        else ""
                    )
                )
                raise ToolError(msg)
        return None

    def count_read(self, rel: str, text: str) -> None:
        """Count what was returned for the summary of read files."""
        self.reads.setdefault(rel, []).append(len(text))
