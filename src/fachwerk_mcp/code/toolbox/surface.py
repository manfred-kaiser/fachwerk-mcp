# Copyright 2026 Manfred Kaiser. Released under the MIT license.
"""`ToolboxSurface`: the methods one topic module calls on another.

The topic mixins depend on each other in a cycle (writing needs the overview's follow-up text, the overview needs the rename module's places, ...), so no linear
chain of mixins type-checks. Every method that is called across topic modules is declared here once, with its signature, and its body is `raise unwired()`.
The module that owns the method overrides it (mypy checks that the override has a compatible signature). Topic mixins derive from `ToolboxSurface`, not from
`ToolboxBase`, and call these methods through `self`. `Toolbox` lists all mixins before `ToolboxSurface`, so the real implementation always wins.

Rules for the topic agents:

* Change a stub only for a method your module owns, with a targeted edit of that one method (never rewrite this file), and keep the owner's name in the docstring.
* A method that is called by one module only does not belong here.
"""

# ruff: noqa: FBT001, FBT002, ARG002, ARG004
# pylint: disable=unused-argument
# The stubs repeat the signatures of the real tools (positional booleans are part of the tool schema); their bodies use no argument.

from __future__ import annotations

from typing import TYPE_CHECKING

from fachwerk_mcp.code.toolbox.base import ToolboxBase
from fachwerk_mcp.code.toolbox.constants import MAX_OUTPUT

if TYPE_CHECKING:
    from collections.abc import Collection

    from fachwerk_mcp.code.gate_verdict import Verdict
    from fachwerk_mcp.code.refs import RefTarget
    from fachwerk_mcp.code.rename import Place
    from fachwerk_mcp.code.toolbox.plans import Plan
    from fachwerk_mcp.lsp.hub import LspHub


def unwired() -> NotImplementedError:
    """Return the error for a stub that no module overrides (a `Toolbox` that was composed without the owner).

    The stubs `raise unwired()` instead of raising `NotImplementedError` themselves: pylint treats a method whose body only raises it as abstract and then asks
    every mixin to implement it.
    """
    return NotImplementedError(
        "this method is declared in surface.py, but the composed toolbox has no module that owns it"
    )


class ToolboxSurface(ToolboxBase):  # pylint: disable=too-many-public-methods
    """Cross-topic method declarations; see the module docstring."""

    # --- overview (owner: overview.py) ---

    def file_outline(
        self,
        rel: str,
        scope: str = "",
        depth: int = -1,
        limit: int = MAX_OUTPUT,
    ) -> str:
        """Owner: overview.py. The outline of one file (or a scope in it)."""
        raise unwired()

    def follow_up(self, units: list[tuple[str, str]]) -> str:
        """Owner: overview.py. The follow-up text after a change to the given (path, qualified name) units."""
        raise unwired()

    @staticmethod
    def changed_units(rel: str, before: str, after: str) -> list[tuple[str, str]]:
        """Owner: overview.py. The (path, qualified name) units that differ between two texts of a file."""
        raise unwired()

    # --- references (owner: references.py) ---

    def _reference_targets(self, name: str) -> list[RefTarget]:
        """Owner: references.py. The definitions a name can mean."""
        raise unwired()

    def _family(self, target: RefTarget) -> set[tuple[str, str]]:
        """Owner: references.py. The definitions that override or are overridden by the target."""
        raise unwired()

    # --- search (owner: search_tools.py) ---

    def _unignored(self) -> set[str] | None:
        """Owner: search_tools.py. The files git does not ignore, or None when unknown."""
        raise unwired()

    def _search_files(self, starts: list[str], glob: str, exclude: str) -> list[str]:
        """Owner: search_tools.py. The files a search under the start paths covers."""
        raise unwired()

    # --- git (owner: git_tools.py) ---

    def git(self, arguments: list[str]) -> str:
        """Owner: git_tools.py. Run a read-only git command in the project and return its output."""
        raise unwired()

    def _changed_python(self, prefix: str = "") -> list[str]:
        """Owner: git_tools.py. The changed Python files (optionally below a prefix)."""
        raise unwired()

    # --- deleting (owner: deleting.py) ---

    def _broken_imports(self, files: list[str], modules: set[str]) -> str:
        """Owner: deleting.py. A report of imports of the given modules left in the files."""
        raise unwired()

    # --- renaming (owner: renaming.py) ---

    #: files the last `_target_places` did not scan because of its time limit
    places_skipped: int = 0

    def _target_places(
        self,
        target: RefTarget,
        seconds: float | None = None,
    ) -> tuple[list[Place], bool, dict[str, str]]:
        """Owner: renaming.py. The places a rename of the target touches (`seconds`: stop scanning files after this time, `places_skipped` says how many were left)."""
        raise unwired()

    # --- language server (owner: lsp_tools.py) ---

    def _hub(self) -> LspHub:
        """Owner: lsp_tools.py. The language-server hub, ToolError when there is none."""
        raise unwired()

    # --- writing (owner: writing.py) ---

    def write(
        self,
        rel: str,
        before: str,
        after: str,
        expect: tuple[str, str] | None = None,
        intended: dict[str, str] | None = None,
    ) -> str:
        """Owner: writing.py. Check and write one file through the gate; return the report."""
        raise unwired()

    def _commit(
        self,
        rel: str,
        before: str,
        verdict: Verdict,
        expect: tuple[str, str] | None,
        *,
        follow: bool = True,
    ) -> str:
        """Owner: writing.py. Write a file whose verdict passed; return the report."""
        raise unwired()

    def check(
        self,
        path: str,
        all_findings: bool = False,
    ) -> str:
        """Owner: writing.py. Check a file without changing it."""
        raise unwired()

    def _run_plan(self, rel: str, before: str, plan: Plan | str) -> str:
        """Owner: writing.py. Run a plan (or return its refusal text) through the gate."""
        raise unwired()

    def _plan_replace_variable(
        self,
        rel: str,
        before: str,
        symbol: str,
        new_source: str,
    ) -> Plan | str | None:
        """Owner: writing.py."""
        raise unwired()

    def _plan_replace_symbol(
        self,
        rel: str,
        before: str,
        symbol: str,
        new_source: str,
    ) -> Plan | str:
        """Owner: writing.py."""
        raise unwired()

    def _plan_add_code(
        self,
        rel: str,
        before: str,
        new_source: str,
        symbol: str,
        where: str,
    ) -> Plan | str:
        """Owner: writing.py."""
        raise unwired()

    def _plan_replace_in_symbol(
        self,
        rel: str,
        before: str,
        symbol: str,
        old_string: str,
        new_string: str,
        mode: str = "literal",
        allow_multiple: bool = False,
    ) -> Plan | str:
        """Owner: writing.py."""
        raise unwired()

    def _plan_delete_symbol(
        self,
        rel: str,
        before: str,
        symbol: str,
        *,
        force: bool = False,
        ignore: Collection[str] = (),
    ) -> Plan | str:
        """Owner: deleting.py."""
        raise unwired()

    # --- file edits (owner: file_edits.py) ---

    def _refuse_secret(self, rel: str, verb: str) -> None:
        """Owner: file_edits.py. Raise ToolError when the file is a secret."""
        raise unwired()

    def _plan_edit_file(
        self,
        rel: str,
        before: str,
        shown: str,
        old_string: str,
        new_string: str,
        mode: str = "literal",
        allow_multiple: bool = False,
    ) -> Plan | str:
        """Owner: file_edits.py."""
        raise unwired()

    def _check_overwrite(self, rel: str, before: str) -> None:
        """Owner: file_edits.py. Refuse to overwrite an existing file with a new text."""
        raise unwired()

    def _plan_lines(
        self,
        rel: str,
        before: str,
        first: int,
        last: int,
        new_text: str,
    ) -> Plan | str:
        """Owner: file_edits.py."""
        raise unwired()

    # --- batch (owner: batch.py) ---

    def _batch_target(self, number: int, item: dict[str, str]) -> str:
        """Owner: batch.py."""
        raise unwired()

    def _batch_load(self, rel: str, tool: str) -> str:
        """Owner: batch.py."""
        raise unwired()

    def _batch_step(
        self,
        rel: str,
        texts: dict[str, str],
        wanted: dict[str, str],
        item: dict[str, str],
        *,
        fresh: bool,
    ) -> str:
        """Owner: batch.py."""
        raise unwired()

    def _batch_verdicts(
        self,
        files: list[str],
        original: dict[str, str],
        texts: dict[str, str],
        intended: dict[str, dict[str, str]] | None = None,
    ) -> dict[str, Verdict]:
        """Owner: batch.py."""
        raise unwired()

    def _batch_commit(
        self,
        files: list[str],
        original: dict[str, str],
        verdicts: dict[str, Verdict],
        head: str,
        notes: list[str],
    ) -> str:
        """Owner: batch.py."""
        raise unwired()

    def _tell_servers(
        self,
        rels: list[str],
        *,
        created: bool = False,
        deleted: bool = False,
    ) -> None:
        """Owner: batch.py. Tell the language servers about written, created or deleted files (the hub offers `announce(root, changes)`)."""
        raise unwired()
