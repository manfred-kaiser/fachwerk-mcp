# Copyright 2026 The Fachwerk authors. Released under the MIT license.
# ruff: noqa: ARG002, ARG004 - the doubles keep the signatures of the methods they stand for
"""Fixtures for the tests of `file_edits.py` and `batch.py`.

A small project, a toolbox composed of the two mixins with test doubles for what the writing group owns, and a hub that records what it is told.

The doubles are small copies of the behaviour the mixins rely on: `write` and `_commit` check through the real gate (the built-in `ast_check`, or the adapters the test
passes), write the file and record the change; the planners of `replace_symbol`, `add_code` and `replace_in_symbol` work on the syntax tree. They are no part of the
code under test.
"""

# pylint: disable=abstract-method,unused-argument  # the stubs of `ToolboxSurface` that no test needs stay unimplemented

from __future__ import annotations

import ast
import json
import sys
from typing import TYPE_CHECKING

from fachwerk_mcp.code.adapter_base import Project
from fachwerk_mcp.code.gate import CodeGate
from fachwerk_mcp.code.index import Index
from fachwerk_mcp.code.pyast import find_definition, node_span
from fachwerk_mcp.code.toolbox.batch import Batch
from fachwerk_mcp.code.toolbox.file_edits import FileEdits
from fachwerk_mcp.code.toolbox.files import FileAccess
from fachwerk_mcp.code.toolbox.helpers import ToolError, intended_heads
from fachwerk_mcp.code.toolbox.plans import Change, Plan
from fachwerk_mcp.code.toolbox.surface import ToolboxSurface
from fachwerk_mcp.lsp.hub import LspHub
from tests.lsp.support import fake_config

if TYPE_CHECKING:
    from collections.abc import Sequence
    from pathlib import Path

    from fachwerk_mcp.code.gate_verdict import Verdict

#: the files of the sample project (`.env` and `key.pem` match the protected patterns)
SAMPLE = {
    "pkg/__init__.py": "",
    "pkg/models.py": (
        "class Article:\n"
        '    """A text."""\n'
        "\n"
        "    def headline(self, width: int = 40) -> str:\n"
        '        """Return the title."""\n'
        "        return self.title[:width]\n"
        "\n"
        "    def publish(self) -> None:\n"
        '        """Publish it."""\n'
        "        self.published = True\n"
    ),
    "pkg/services.py": (
        "from pkg.models import Article\n"
        "\n"
        "\n"
        "def slugify_title(title: str) -> str:\n"
        '    """Return a slug."""\n'
        '    return "-".join(title.lower().split())\n'
        "\n"
        "\n"
        "def published_titles() -> list[str]:\n"
        '    """Return the titles."""\n'
        "    return [Article().headline() for _ in range(3)]\n"
    ),
    "notes.txt": "a\nb\nc\n",
    "docs/guide.md": "Use the old name here.\n",
    ".env": "KEY=abc\n",
    "key.pem": "KEY=abc\n",
}

HEADLINE_30 = (
    "    def headline(self, width: int = 30) -> str:\n"
    '        """Return the title."""\n'
    "        return self.title[:width]\n"
)
SHOUT = (
    "    def shout(self) -> str:\n"
    '        """Return the title in capitals."""\n'
    "        return str(self.title).upper()\n"
)


class EditBox(FileEdits, Batch, ToolboxSurface):
    """The two mixins under test on the base, with doubles for the methods the writing and overview groups own."""

    # -- writing (double of `writing.py`)
    def write(
        self,
        rel: str,
        before: str,
        after: str,
        expect: tuple[str, str] | None = None,
        intended: dict[str, str] | None = None,
        *,
        prepared: bool = False,
    ) -> str:
        """Check one file through the gate and write it."""
        verdict = self.gate.check(rel, before, after, expect, intended)
        if prepared and not verdict.blocked:
            self.gate.mark_prepared(verdict)
        if verdict.blocked:
            raise ToolError(verdict.blocked)
        return self._commit(rel, before, verdict, expect)

    def _commit(
        self,
        rel: str,
        before: str,
        verdict: Verdict,
        expect: tuple[str, str] | None,
        *,
        follow: bool = True,
    ) -> str:
        """Write a checked text and record the change, as the real one does."""
        after = verdict.text
        if after == before:
            return f"No change: {rel} is already like this."
        self.files.write(rel, after)
        self.version += 1
        self.history.append([(rel, before or None, after)])
        self.changes.append(Change(rel, before or None, after))
        if rel.endswith(".py"):
            self.index.refresh(rel)
        self._tell_servers([rel], created=not before)
        return f"{rel} written."

    def _run_plan(self, rel: str, before: str, plan: Plan | str) -> str:
        """Write a plan, or give back its refusal."""
        if isinstance(plan, str):
            return plan
        text = self.write(rel, before, plan.after, plan.expect, plan.intended)
        return text + (f" {plan.note}" if plan.note else "")

    def _plan_replace_symbol(
        self,
        rel: str,
        before: str,
        symbol: str,
        new_source: str,
    ) -> Plan | str:
        """Replace the lines of a definition by the new source (the name stays)."""
        node = find_definition(ast.parse(before), symbol.split("."))
        if node is None:
            return f"{symbol} not found in {rel}."
        first, last = node_span(node)
        lines = before.split("\n")
        new = new_source.rstrip("\n").split("\n")
        after = "\n".join([*lines[: first - 1], *new, *lines[last:]])
        container = symbol.rpartition(".")[0]
        return Plan(after, ("subtree", symbol), intended_heads(new_source, container))

    def _plan_add_code(
        self,
        rel: str,
        before: str,
        new_source: str,
        symbol: str,
        where: str,
    ) -> Plan | str:
        """Append the code to the module, or put it after the named definition."""
        if not symbol:
            joined = before.rstrip("\n") + "\n\n\n" if before else ""
            return Plan(joined + new_source.rstrip("\n") + "\n", None)
        node = find_definition(ast.parse(before), symbol.split("."))
        if node is None:
            return f"{symbol} not found in {rel}."
        lines = before.split("\n")
        last = node_span(node)[1]
        at = last if where != "before" else node_span(node)[0] - 1
        new = ["", *new_source.rstrip("\n").split("\n")]
        container = symbol.rpartition(".")[0] or "<module>"
        return Plan(
            "\n".join([*lines[:at], *new, *lines[at:]]),
            ("container", container),
        )

    def _plan_replace_in_symbol(
        self,
        rel: str,
        before: str,
        symbol: str,
        old_string: str,
        new_string: str,
        mode: str = "literal",
        allow_multiple: bool = False,  # noqa: FBT001, FBT002 - repeats the real signature
    ) -> Plan | str:
        """Replace a literal text inside a definition."""
        node = find_definition(ast.parse(before), symbol.split("."))
        if node is None:
            return f"{symbol} not found in {rel}."
        first, last = node_span(node)
        lines = before.split("\n")
        body = "\n".join(lines[first - 1 : last])
        if old_string not in body:
            return f"old_string does not occur in {symbol}. Nothing was written."
        after = "\n".join(
            [
                *lines[: first - 1],
                body.replace(old_string, new_string, 1),
                *lines[last:],
            ],
        )
        return Plan(after, ("subtree", symbol))

    # -- overview (doubles of `overview.py`)
    def follow_up(self, units: list[tuple[str, str]]) -> str:
        """No facts about the users of a change."""
        return ""

    @staticmethod
    def changed_units(rel: str, before: str, after: str) -> list[tuple[str, str]]:
        """No units."""
        return []

    # -- search (double of `search_tools.py`)
    def _search_files(self, starts: list[str], glob: str, exclude: str) -> list[str]:
        """List the files below the start paths that match one of the comma separated patterns."""
        found: list[str] = []
        for start in starts:
            for pattern in glob.split(","):
                found.extend(self.files.walk(start, pattern.strip()))
        return sorted(dict.fromkeys(found))


class RecordingHub(LspHub):
    """A hub without servers that records what the toolbox tells it."""

    def __init__(self) -> None:
        """Start without any configured server."""
        super().__init__({"ty": fake_config("ty", "types")}, tick_seconds=3600)
        self.told: list[tuple[Path, list[tuple[str, int]]]] = []

    def announce(self, root: Path, changes: Sequence[tuple[str, int]]) -> None:
        """Record the call."""
        self.told.append((root, list(changes)))

    def kinds(self) -> list[tuple[str, int]]:
        """Return every announced (path, kind) in order."""
        return [pair for _root, changes in self.told for pair in changes]


def write_sample(root: Path, extra: dict[str, str] | None = None) -> None:
    """Write the sample project (and `extra` files) below `root`."""
    for rel, text in {**SAMPLE, **(extra or {})}.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")


def make_gate(
    root: Path,
    hub: LspHub | None = None,
    steps: Sequence[str] = (),
) -> CodeGate:
    """Return a gate with the built-in `ast_check` (or the adapters named by `steps`, from the language-server hub when there is one)."""
    if not steps:
        return CodeGate(Project(root, "", {}), steps=["ast_check"])
    gate = CodeGate.from_config(root, "", None, hub)
    gate.mode = "strict"
    by_name = {a.name: a for a in gate.adapters}
    gate.adapters = [by_name[name] for name in steps]
    return gate


def make_box(
    root: Path,
    *,
    hub: LspHub | None = None,
    steps: Sequence[str] = (),
    extra: dict[str, str] | None = None,
) -> EditBox:
    """Build the sample project below `root` and a toolbox over it."""
    root.mkdir(parents=True, exist_ok=True)
    write_sample(root, extra)
    index = Index(root)
    index.build()
    files = FileAccess(root)
    gate = make_gate(files.root, hub, steps)
    box = EditBox(files, index, gate, python=sys.executable, lsp=hub)
    box.line_tools = True
    return box


def snapshot(root: Path) -> dict[str, bytes]:
    """Return the content of every file below `root`."""
    return {
        p.relative_to(root).as_posix(): p.read_bytes()
        for p in sorted(root.rglob("*"))
        if p.is_file()
    }


def dump(*changes: dict[str, str]) -> str:
    """Return the JSON text of a list of changes for `apply_changes`."""
    return json.dumps(list(changes))


def replace_symbol(path: str, symbol: str, new_source: str) -> dict[str, str]:
    """Return a `replace_symbol` change of a batch."""
    return {
        "tool": "replace_symbol",
        "path": path,
        "symbol": symbol,
        "new_source": new_source,
    }


def replace_in(path: str, symbol: str, old: str, new: str) -> dict[str, str]:
    """Return a `replace_in_symbol` change of a batch."""
    return {
        "tool": "replace_in_symbol",
        "path": path,
        "symbol": symbol,
        "old_string": old,
        "new_string": new,
    }


def add_code(
    path: str,
    new_source: str,
    symbol: str = "",
    where: str = "after",
) -> dict[str, str]:
    """Return an `add_code` change of a batch."""
    return {
        "tool": "add_code",
        "path": path,
        "symbol": symbol,
        "where": where,
        "new_source": new_source,
    }


def edit(path: str, old: str, new: str) -> dict[str, str]:
    """Return an `edit_file` change of a batch."""
    return {"tool": "edit_file", "path": path, "old_string": old, "new_string": new}


def create(path: str, content: str) -> dict[str, str]:
    """Return a `write_file` change of a batch."""
    return {"tool": "write_file", "path": path, "content": content}
