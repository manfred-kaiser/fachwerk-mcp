# Copyright 2026 The Fachwerk authors. Released under the MIT license.
# ruff: noqa: FBT001, FBT002
# The tool parameters (`include_body`, `substring`) are part of the tool schema and are passed by name by the SDK.
"""Orientation tools of the toolbox: `project_overview`, `list_files`, `outline`, `find_symbol` and `read_symbol`, plus the follow-up text the write tools append.

`project_overview` summarises the size, packages, tests and the style settings of the project. `list_files` and `outline` show the folder and file structure; `find_symbol`
and `read_symbol` find and read one definition together with facts from the index (bases, subclasses, overrides, users, tests, project code it calls). `follow_up` and
`changed_units` turn a change into the short "what does this touch" text the write tools put under their report.
"""

from __future__ import annotations

import ast
import builtins
import json
import re
import textwrap
import tomllib
from typing import TYPE_CHECKING, Any

from fachwerk_mcp.code.grep import glob_matches, split_globs
from fachwerk_mcp.code.index import SKIPPED_DIRS
from fachwerk_mcp.code.pyast import MODULE_UNIT, parent_unit, structure_diff
from fachwerk_mcp.code.refs import RefTarget
from fachwerk_mcp.code.rename import split_by_sureness
from fachwerk_mcp.code.search import (
    children_of,
    count_dependencies,
    match_symbols,
    outline_rows,
    page,
    parse_kinds,
    parse_pattern,
    parse_span,
    source_lines,
    split_scope,
    split_tests,
    symbol_line,
)
from fachwerk_mcp.code.toolbox.constants import (
    FOLLOW_LIMIT,
    FOLLOW_TESTS,
    FOLLOW_UNITS,
    FOLLOW_USES,
    IMPORT_LINE,
    LONG_DEFINITION,
    MAX_NAMES,
    MAX_OUTPUT,
)
from fachwerk_mcp.code.toolbox.helpers import (
    ToolError,
    clip,
    command_for_tests,
    is_test_path,
    output_limit,
    runner_target,
)
from fachwerk_mcp.code.toolbox.surface import ToolboxSurface

if TYPE_CHECKING:
    from pathlib import Path

    from fachwerk_mcp.code.index import Record

#: the most rows `outline` lists for a folder
OUTLINE_FOLDER_ROWS = 80
#: the most matches `find_symbol` shows, whatever the caller asks for
MAX_MATCHES = 200
#: the most lines of a body `find_symbol` shows per match with `include_body`
BODY_LINES = 40
#: the most lines `read_symbol` shows of one definition (when several are read at once: per definition)
READ_CAP = 400
READ_CAP_MANY = 120
#: the characters `read_symbol` may return for several definitions
READ_MANY_LIMIT = 14_000
#: the characters of the index facts under a definition
FACTS_LIMIT = 900
#: a name shorter than this is not looked up in the index (too many unrelated uses)
MIN_NAME_LENGTH = 4
#: lines of a long definition shown at its start, and around the requested line, when `read_symbol` is given `path:line`
HEAD_LINES = 6
FOCUS_WINDOW = 60
#: the most entries of a list that the overview shows
LIST_SHOWN = 40
SCRIPTS_SHOWN = 10
LARGEST_FILES = 5
PACKAGE_DEPTH = 3


def listing(items: list[str], shown: int) -> str:
    """Return the first `shown` items joined by commas, with ` ...` when there are more."""
    return ", ".join(items[:shown]) + (" ..." if len(items) > shown else "")


def style_summary(tool: dict[str, Any]) -> list[str]:
    """Summarize style and check settings of a `pyproject.toml` `[tool]` table, so that the model does not need to read the file."""
    facts = [
        text
        for text in (
            _ruff_fact(tool),
            _black_fact(tool),
            _mypy_fact(tool),
            _pytest_fact(tool),
        )
        if text
    ]
    commands = [
        command
        for name, command in (
            ("pytest", "pytest"),
            ("ruff", "ruff check ."),
            ("mypy", "mypy ."),
            ("black", "black --check ."),
            ("pylint", "pylint <package>"),
        )
        if name in tool
    ]
    result: list[str] = []
    if facts:
        result.append(
            "Style and checks (summary of pyproject.toml, no need to read it): "
            + "; ".join(facts),
        )
    if commands:
        result.append(
            "Check commands from the configuration (consult them on failure): "
            + "; ".join(commands),
        )
    return result


def _ruff_fact(tool: dict[str, Any]) -> str:
    """Return the `ruff: ...` fact of the tool table, or an empty string when ruff is not configured."""
    if "ruff" not in tool:
        return ""
    ruff = tool["ruff"]
    lint = ruff.get("lint", {}) if isinstance(ruff.get("lint"), dict) else {}
    select = lint.get("select", ruff.get("select"))
    ignored = lint.get("ignore", ruff.get("ignore", []))
    parts = (
        f"line-length {ruff['line-length']}" if "line-length" in ruff else "",
        f"target {ruff['target-version']}" if "target-version" in ruff else "",
        f"select {json.dumps(select)[:80]}" if select else "",
        f"{len(ignored)} ignored rules" if ignored else "",
    )
    return "ruff: " + (", ".join(part for part in parts if part) or "configured")


def _black_fact(tool: dict[str, Any]) -> str:
    """Return the `black: ...` fact, or an empty string."""
    if "black" not in tool:
        return ""
    return f"black: line-length {tool['black'].get('line-length', 88)}"


def _mypy_fact(tool: dict[str, Any]) -> str:
    """Return the `mypy: ...` fact, or an empty string."""
    if "mypy" not in tool:
        return ""
    mypy = tool["mypy"]
    keys = ", ".join(
        f"{key}={mypy[key]}" for key in ("strict", "python_version") if key in mypy
    )
    return "mypy: " + (keys or "configured")


def _pytest_fact(tool: dict[str, Any]) -> str:
    """Return the `pytest: ...` fact, or an empty string."""
    if "pytest" not in tool:
        return ""
    options = tool["pytest"].get("ini_options", {})
    keys = ", ".join(
        f"{key}={json.dumps(options[key])[:60]}"
        for key in ("testpaths", "addopts")
        if key in options
    )
    return "pytest: " + (keys or "configured")


class OverviewTools(ToolboxSurface):
    """Orientation tools: overview, listing, outline, symbol search and symbol reading, and the follow-up text."""

    def project_overview(self) -> str:
        """Summarise the project: size, packages, tests, style and check commands. Call it first in a project; it saves reading pyproject.toml and listing folders."""
        files = self.index.files
        lines = [
            f"Files: {len(files)} Python files, {sum(r['lines'] for r in files.values())} lines, {sum(len(r['symbols']) for r in files.values())} definitions",
        ]
        pyproject = self.root / "pyproject.toml"
        if pyproject.is_file():
            lines.extend(self._pyproject_facts(pyproject))
        packages = sorted(
            {
                rel.rsplit("/", 1)[0]
                for rel in files
                if rel.endswith("/__init__.py") and rel.count("/") <= PACKAGE_DEPTH
            },
        )
        lines.append(
            "Packages: "
            + (listing(packages, LIST_SHOWN) if packages else "none (single modules)"),
        )
        test_files, other_test_files = split_tests(
            rel for rel in files if is_test_path(rel)
        )
        lines.append(
            f"Tests: {len(test_files)} test files"
            + (f", {other_test_files} more in test folders" if other_test_files else "")
            + (f", for example {test_files[0]}" if test_files else ""),
        )
        biggest = sorted(files.items(), key=lambda item: -item[1]["lines"])[
            :LARGEST_FILES
        ]
        lines.append(
            "Largest files: "
            + ", ".join(f"{rel} ({rec['lines']})" for rel, rec in biggest),
        )
        return clip("\n".join(lines))

    def _pyproject_facts(self, pyproject: Path) -> list[str]:
        """Return the overview lines taken from `pyproject.toml`: name, entry points, style and check commands."""
        try:
            data = tomllib.loads(pyproject.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            data = {}
        lines: list[str] = []
        project = data.get("project", {})
        if project.get("name"):
            lines.append(
                f"pyproject: {project.get('name')} {project.get('version', '')}, {count_dependencies(self.root, data)}",
            )
        scripts = {
            **project.get("scripts", {}),
            **data.get("tool", {}).get("poetry", {}).get("scripts", {}),
        }
        if scripts:
            lines.append(
                "Entry points: "
                + ", ".join(
                    f"{k} = {v}" for k, v in list(scripts.items())[:SCRIPTS_SHOWN]
                ),
            )
        lines.extend(style_summary(data.get("tool", {})))
        return lines

    def list_files(
        self,
        path: str = ".",
        depth: int = 1,
        pattern: str = "",
        max_chars: int = 0,
    ) -> str:
        """List a folder; with `depth` 0 or more levels the folders below it too, with `pattern` (for example `test_*.py`, comma for several) the files by name at every level. Files git ignores are left out.

        `depth` is the number of levels (1: only the folder, 0: all); `pattern` is a file name pattern, comma for several.
        """
        rel = self.files.rel(path)
        if not self.files.is_dir(rel):
            return f"{path} is not a folder."
        limit = output_limit(max_chars)
        allowed = self._unignored()
        patterns = split_globs(pattern)
        if depth == 1 and not patterns:
            return clip("\n".join(self._folder_rows(rel, allowed)), limit)
        base = 0 if rel == "." else rel.count("/") + 1
        listed: list[str] = []
        collapsed: dict[str, int] = {}
        for found in self.files.walk(rel, "*"):
            if self.files.is_secret(found) or (
                allowed is not None and found not in allowed
            ):
                continue
            if patterns and not glob_matches(found, patterns):
                continue
            level = found.count("/") + 1 - base
            if depth > 0 and not patterns and level > depth:
                top = "/".join(found.split("/")[: base + depth])
                collapsed[top] = collapsed.get(top, 0) + 1
                continue
            listed.append(found)
        rows = [
            *listed,
            *(f"{top}/ (+{n} files)" for top, n in sorted(collapsed.items())),
        ]
        if not rows:
            return f"No files in {path}" + (f" matching {pattern}." if pattern else ".")
        shown: list[str] = []
        used = 0
        for row in sorted(rows):
            if used + len(row) + 1 > limit - 120 and shown:
                break
            shown.append(row)
            used += len(row) + 1
        rest = len(rows) - len(shown)
        more = (
            f"\n[{rest} more of {len(rows)}; give a narrower path, pattern or max_chars]"
            if rest
            else ""
        )
        return "\n".join(shown) + more

    def _folder_rows(self, rel: str, allowed: set[str] | None) -> list[str]:
        """Return the entries of one folder (folders with a trailing slash), without hidden, skipped and ignored ones."""
        folders: set[str] = set()
        for name in allowed or ():
            parts = name.split("/")[:-1]
            folders.update("/".join(parts[: i + 1]) for i in range(len(parts)))
        rows = []
        for name, is_dir in self.files.list_dir(rel):
            if name in SKIPPED_DIRS or name.startswith("."):
                continue
            full = name if rel == "." else f"{rel}/{name}"
            if allowed is not None and (
                full not in folders if is_dir else full not in allowed
            ):
                continue
            rows.append(name + ("/" if is_dir else ""))
        return rows

    def outline(self, path: str, depth: int = -1, max_chars: int = 0) -> str:
        """Outline a Python file or a folder: definitions with lines and signatures, fields, variables. Several paths with a comma; `path.py:Class` or `path.py:100-300` shows a part (and is how a cut outline is continued).

        `depth` is the number of levels below the top one (0: only the top level).
        """
        limit = output_limit(max_chars)
        many = [part for part in re.split(r"\s*,\s*", path.strip()) if part][:MAX_NAMES]
        if len(many) > 1:
            return clip(
                "\n\n".join(
                    self.outline(part, depth, limit // len(many)) for part in many
                ),
                limit,
            )
        target, scope = split_scope(path)
        rel = self.files.rel(target)
        if self.files.is_dir(rel):
            prefix = "" if rel == "." else rel + "/"
            rows = []
            for name, record in sorted(self.index.files.items()):
                if name.startswith(prefix):
                    names = [s["n"] for s in record["symbols"] if "." not in s["q"]][:6]
                    rows.append(f"{name}  {record['lines']} lines  {', '.join(names)}")
            more = (
                f"\n[{len(rows) - OUTLINE_FOLDER_ROWS} more files, give a narrower folder]"
                if len(rows) > OUTLINE_FOLDER_ROWS
                else ""
            )
            return (
                clip("\n".join(rows[:OUTLINE_FOLDER_ROWS]) + more, limit)
                if rows
                else f"No Python files under {path}."
            )
        if not rel.endswith((".py", ".pyi")):
            return f"{rel}: outline only outlines Python files (.py, .pyi); read other files with read_file or grep."
        return self.file_outline(rel, scope=scope, depth=depth, limit=limit)

    def file_outline(
        self,
        rel: str,
        scope: str = "",
        depth: int = -1,
        limit: int = MAX_OUTPUT,
    ) -> str:
        """Return the outline text of one indexed file: imports, importers, definitions with line ranges, model fields, variables; `scope` is a definition (`Class`) or a span of lines (`100-300`), the text is cut between two rows at `limit` and names the call that goes on."""
        record = self.index.refresh(rel)
        if record.get("error"):
            return f"{rel}: {record['error']}"
        span = parse_span(scope) if scope else None
        if (
            scope
            and span is None
            and not any(
                s["q"] == scope or s["q"].startswith(scope + ".")
                for s in record["symbols"]
            )
        ):
            names = [s["q"] for s in record["symbols"] if "." not in s["q"]][:12]
            return f"{scope} is not a definition in {rel}. Top level: {', '.join(names)}. outline {rel} shows everything."
        head = [f"# {rel} ({record['lines']} lines)"]
        if not scope:
            internal = (
                self.index.internal_imports(rel) if rel in self.index.files else []
            )
            importers = self.index.importers(rel) if rel in self.index.files else []
            if internal:
                head.append("imports from the project: " + listing(internal, 12))
            if importers:
                head.append(
                    f"imported by {len(importers)} files: " + listing(importers, 8)
                )
        rows = outline_rows(
            record,
            scope="" if span else scope,
            depth=depth,
            first=span[0] if span else 0,
            last=span[1] if span else 0,
        )
        return page(rows, head, rel, limit)

    def find_symbol(
        self,
        name: str,
        kind: str = "",
        depth: int = 0,
        include_body: bool = False,
        substring: bool = True,
        max_matches: int = 30,
    ) -> str:
        """Find definitions and variables by name or path: `Class/method` (end of the path), `/Class/method` (whole path), `name#2` (the second of that name).

        `kind` is class, function, method, variable or type (comma for several, `!` excludes); `depth` shows the members down to that level; `include_body` adds the source (at most 40 lines per match).
        """
        try:
            kinds = parse_kinds(kind)
        except ValueError as error:
            raise ToolError(str(error)) from None
        pattern = parse_pattern(name)
        if not pattern.parts:
            return "Give a name (for example Class.method)."
        hits = match_symbols(
            self.index.symbols(variables=True),
            pattern,
            kinds=kinds,
            substring=substring,
            is_test=is_test_path,
        )
        shown = min(max(max_matches, 1), MAX_MATCHES)
        rows: list[str] = []
        for _rank, rel, sym in hits[:shown]:
            rows.append(symbol_line(rel, sym))
            record = self.index.files[rel]
            if depth > 0:
                rows.extend(
                    "  " + symbol_line(rel, child)
                    for child in children_of(record, sym, depth)
                )
            if include_body:
                lines = self.files.read(rel).splitlines()
                body = lines[sym["l"] - 1 : sym["e"]]
                rows.extend("    " + line for line in body[:BODY_LINES])
                if len(body) > BODY_LINES:
                    rows.append(
                        f"    [... {len(body) - BODY_LINES} more lines, read_symbol {rel}:{sym['q']}]",
                    )
        more = (
            f"\n[{len(hits) - shown} more, give a longer name, kind or max_matches]"
            if len(hits) > shown
            else ""
        )
        return (
            clip("\n".join(rows) + more)
            if rows
            else f"No definition matches {name}. Try grep."
        )

    def read_symbol(self, symbol: str, context: int = 0) -> str:
        """Read one definition together with facts from the index (subclasses, uses, tests). Several with a comma.

        `symbol` is a name, `Class.method`, `path.py:name` or `path.py:line` (after a grep hit).
        """
        names = [part for part in re.split(r"\s*,\s*", symbol.strip()) if part][
            :MAX_NAMES
        ]
        if len(names) <= 1:
            return self._read_one(names[0] if names else symbol, context, READ_CAP)
        parts = []
        for name in names:
            try:
                parts.append(self._read_one(name, context, READ_CAP_MANY))
            except ToolError as error:
                parts.append(f"{name}: {error}")
        return clip("\n\n".join(parts), READ_MANY_LIMIT)

    def _read_one(self, symbol: str, context: int, cap: int) -> str:
        """Read one definition: its source (a window around the line for a long definition) and the index facts."""
        inherited = ""
        try:
            rel, sym = self.locate(symbol)
        except ToolError:
            found = self._inherited(symbol)
            if found is None:
                raise
            rel, sym, inherited = found
        record = self.index.refresh(rel)
        # the fresh record of the same definition: with several of one name (setter, overload, conditional) the one that was asked for, not the first
        same = [s for s in record["symbols"] if s["q"] == sym["q"]]
        sym = next(
            (s for s in same if s["l"] == sym["l"]),
            same[0] if len(same) == 1 else sym,
        )
        lines = source_lines(self.files.read(rel))
        focus_match = re.fullmatch(r".+\.py:(\d+)", symbol.strip())
        focus = int(focus_match.group(1)) if focus_match else 0
        start, end = max(sym["l"] - context, 1), min(sym["e"] + context, len(lines))
        header = f"# {rel}:{sym['l']}-{sym['e']} {sym['k']} {sym['q']}\n{inherited}"
        source = "\n".join(lines[sym["l"] - 1 : sym["e"]])
        facts = self._footer(rel, sym, source)
        tail_facts = f"\n--- from the index ---\n{facts}" if facts else ""
        if focus and end - start + 1 > LONG_DEFINITION:
            top = lines[start - 1 : start + HEAD_LINES - 1]
            low = max(focus - FOCUS_WINDOW, start + HEAD_LINES)
            high = min(focus + FOCUS_WINDOW, end)
            gap = (
                f"\n# [... lines {start + HEAD_LINES}-{low - 1} omitted ...]\n"
                if low > start + HEAD_LINES
                else "\n"
            )
            tail = f"\n# [... lines {high + 1}-{end} omitted ...]" if high < end else ""
            note = f"# The definition has {end - start + 1} lines; shown: the beginning and lines {low}-{high} around line {focus}. For other parts use read_file with offset and limit.\n"
            text = (
                header
                + note
                + clip("\n".join(top) + gap + "\n".join(lines[low - 1 : high]) + tail)
                + tail_facts
            )
        else:
            shown = lines[start - 1 : min(end, start + cap - 1)]
            more = (
                f"\n[cut at {cap} lines, the definition ends at line {sym['e']}; read the rest with read_file offset and limit]"
                if end - start + 1 > cap
                else ""
            )
            text = header + clip("\n".join(shown)) + more + tail_facts
        self.count_read(rel, text)
        return text

    def _footer(self, rel: str, sym: Record, source: str) -> str:
        """Return facts from the index about a definition: hierarchy, where it is mentioned, tests, project code it calls."""
        parts: list[str] = []
        name = sym["n"]
        if sym["k"] == "class":
            parts.extend(self._class_facts(rel, sym))
        elif sym["k"] == "method" and "." in sym["q"]:
            over, base_methods = self._override_facts(rel, sym)
            if over:
                parts.append("Overridden in: " + listing(over, 5))
            parts.extend(f"Overrides: {item}" for item in base_methods)
        if not (name.startswith("__") and name.endswith("__")) and (
            len(name) >= MIN_NAME_LENGTH
        ):
            parts.extend(self._mention_facts(rel, name))
        if sym["k"] in {"function", "method"}:
            called = self._called_project_code(rel, sym, source)
            if called:
                parts.append("Calls project code: " + ", ".join(called[:8]))
        return (
            clip("\n".join("  " + part for part in parts), FACTS_LIMIT) if parts else ""
        )

    def _class_facts(self, rel: str, sym: Record) -> list[str]:
        """Return the facts about a class: its base classes (with the file of a project class) and its subclasses."""
        parts: list[str] = []
        classes, subs = self.class_map()
        info = self.index.files[rel]["classes"].get(sym["q"], {"b": []})
        bases = []
        for base in info["b"]:
            key = re.split(r"[\[(]", base)[0].rsplit(".", 1)[-1]
            bases.append(f"{base} ({classes[key][0][0]})" if key in classes else base)
        if bases:
            parts.append("Base classes: " + ", ".join(bases))
        children = [f"{q} ({r})" for r, q in subs.get(sym["n"], []) if q != sym["n"]]
        if children:
            parts.append(f"Subclasses ({len(children)}): " + listing(children, 6))
        return parts

    def _mention_facts(self, rel: str, name: str) -> list[str]:
        """Return where a name is mentioned in other files and which tests mention it."""
        parts: list[str] = []
        users = [
            r for r, rec in self.index.files.items() if r != rel and name in rec["uses"]
        ]
        tests = [r for r in users if is_test_path(r)]
        others = [r for r in users if r not in tests and "/migrations/" not in "/" + r]
        if others:
            parts.append(
                f"Mentioned in {len(others)} other files: "
                + listing(sorted(others), 5),
            )
        if tests:
            parts.append("Tests that mention it: " + ", ".join(sorted(tests)[:4]))
        return parts

    def _called_project_code(self, rel: str, sym: Record, source: str) -> list[str]:
        """Return the project definitions a function calls, as `Name (file:line)`: only calls whose target `_resolve_call` can name with some certainty (a plain name that is not a builtin, or `self.x()` / `cls.x()`); `text.append()` or `hashlib.sha256()` are left out."""
        try:
            tree = ast.parse(textwrap.dedent(source))
        except SyntaxError:
            return []
        called: list[str] = []
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            func = node.func
            if isinstance(func, ast.Name) and not hasattr(builtins, func.id):
                target = self._resolve_call(rel, sym, func.id, on_self=False)
            elif (
                isinstance(func, ast.Attribute)
                and isinstance(func.value, ast.Name)
                and func.value.id in {"self", "cls"}
            ):
                target = self._resolve_call(rel, sym, func.attr, on_self=True)
            else:
                continue
            if target is None or (target[0] == rel and target[1]["q"] == sym["q"]):
                continue
            item = f"{target[1]['q']} ({target[0]}:{target[1]['l']})"
            if item not in called:
                called.append(item)
        return called

    def _resolve_call(
        self,
        rel: str,
        sym: Record,
        callee: str,
        *,
        on_self: bool,
    ) -> tuple[str, Record] | None:
        """Return the project definition `(file, symbol)` a call inside `sym` reaches, or None when that is not clear. `self.x()` and `cls.x()`: the class of the method, then its project base classes. A plain name: the file itself, then its imports, then the one definition of that name in the project (outside the tests for code that is no test)."""
        if on_self:
            if sym["k"] != "method":
                return None
            owner = sym["q"].rsplit(".", 1)[0]
            for class_rel, class_qual in [(rel, owner), *self._ancestors(rel, owner)]:
                found = self._symbol(class_rel, f"{class_qual}.{callee}")
                if found is not None:
                    return class_rel, found
            return None
        local = self._symbol(rel, callee)
        if local is not None:
            return rel, local
        for imp in self.index.files[rel]["imps"]:
            module, _, last = imp.rpartition(".")
            if last != callee or not module:
                continue
            target = self.index.find_module(module)
            found = self._symbol(target, callee) if target else None
            if found is not None:
                return target, found
        candidates = [
            (other, s)
            for other, s in self.names_map().get(callee, [])
            if "." not in s["q"] and (is_test_path(rel) or not is_test_path(other))
        ]
        return candidates[0] if len(candidates) == 1 else None

    def _override_facts(
        self,
        rel: str,
        sym: Record,
    ) -> tuple[list[str], list[str]]:
        """Return for a method (where it is overridden, which method of a base class it overrides), each as `Class.method (file)`."""
        owner, method = sym["q"].rsplit(".", 1)
        classes, subs = self.class_map()
        over = [
            f"{q}.{method} ({r})"
            for r, q in subs.get(owner.rsplit(".", 1)[-1], [])
            if any(s["q"] == f"{q}.{method}" for s in self.index.files[r]["symbols"])
        ]
        base_methods: list[str] = []
        for base in self.index.files[rel]["classes"].get(owner, {"b": []})["b"]:
            for r, q in classes.get(re.split(r"[\[(]", base)[0].rsplit(".", 1)[-1], [])[
                :1
            ]:
                if any(
                    s["q"] == f"{q}.{method}" for s in self.index.files[r]["symbols"]
                ):
                    base_methods.append(f"{q}.{method} ({r})")
        return over, base_methods

    def follow_up(self, units: list[tuple[str, str]]) -> str:
        """Return the short facts about what a change touches (users, tests with the command to run them, overrides) for the changed definitions `(file, qualified name)`; empty when there is nothing."""
        shown = units[:FOLLOW_UNITS]
        rows: list[str] = []
        for rel, qual in shown:
            rows.extend(self._unit_rows(rel, qual, many=len(shown) > 1))
        if not rows:
            return ""
        head = "Consequences (from the index, assigned to the definition, not type-checked):\n"
        text = "\n".join(f"  {row}" for row in rows)
        if len(head) + len(text) > FOLLOW_LIMIT:
            text = text[: FOLLOW_LIMIT - len(head) - 4].rsplit(",", 1)[0] + " ..."
        return head + text

    def _unit_rows(self, rel: str, qual: str, *, many: bool) -> list[str]:
        """Return the follow-up rows of one changed definition (users, tests, overrides); with `many` units each row starts with the name."""
        sym = self._symbol(rel, qual)
        if sym is None:
            return []
        rows: list[str] = []
        label = f"{sym['n']}: " if many else ""
        name = sym["n"]
        if not (name.startswith("__") and name.endswith("__")) and (
            len(name) >= MIN_NAME_LENGTH
        ):
            used, tests = self._mentions(rel, sym)
            if used:
                rows.append(f"{label}Used in: " + ", ".join(used))
            if tests:
                command = command_for_tests(self.root, self.test_override)
                files = list(dict.fromkeys(t.split("::")[0] for t in tests))
                rows.append(
                    f"{label}Tests: "
                    + ", ".join(tests)
                    + (
                        f". Run: {command} {runner_target(command, files[0])}"
                        if command
                        else ""
                    ),
                )
        if sym["k"] == "method" and "." in qual:
            over, base_methods = self._override_facts(rel, sym)
            if base_methods:
                rows.append(f"{label}Overrides: " + ", ".join(base_methods[:3]))
            if over:
                rows.append(f"{label}Overridden in: " + ", ".join(over[:3]))
        return rows

    def _mentions(self, rel: str, sym: Record) -> tuple[list[str], list[str]]:
        """Return where a definition is used (`file:line (definition)`, at most 5) and in which tests (`file::Test`, at most 4): the uses the syntax assigns to this definition (imports, `self`, the class family), not every use of the name."""
        target = RefTarget(rel, sym["q"], sym["k"], sym["l"], sym["e"])
        places, unique, texts = self._target_places(target)
        found, _left = split_by_sureness(
            [p for p in places if p.how != "Definition"],
            unique=unique,
        )
        found.sort(key=lambda p: (p.rel != rel, "/migrations/" in p.rel, p.rel, p.line))
        used: list[str] = []
        tests: list[str] = []
        for place in found:
            if place.rel == rel and sym["l"] <= place.line <= sym["e"]:
                continue
            rows = texts.get(place.rel, "").split("\n")
            if place.line <= len(rows) and IMPORT_LINE.match(rows[place.line - 1]):
                continue  # an import is no use that a change can break
            owner = self.owner_of(place.rel, place.line)
            if is_test_path(place.rel):
                item = f"{place.rel}::{owner}"
                if item not in tests and len(tests) < FOLLOW_TESTS:
                    tests.append(item)
            elif len(used) < FOLLOW_USES:
                used.append(f"{place.rel}:{place.line} ({owner})")
        return used, tests

    @staticmethod
    def changed_units(rel: str, before: str, after: str) -> list[tuple[str, str]]:
        """Return the definitions `(file, qualified name)` that a change put in or changed, without containers that only gained or lost members."""
        try:
            changed, added, removed = structure_diff(before, after)
        except SyntaxError:
            return []
        parents = {parent_unit(q) for q in [*added, *removed]}
        return [
            (rel, q)
            for q in [*(c for c in changed if c not in parents), *added]
            if q != MODULE_UNIT
        ]
