# Copyright 2026 Manfred Kaiser. Released under the MIT license.
"""The write gate: every piece of code the agent submits runs through the same few checks **inside one tool call**.

1. **Syntax** (`ast`): code that does not parse is never written.
2. **Structure**: the syntax tree is compared per class and function with the old one; a change outside of the part the tool was meant to touch is refused.
3. **Lint** (the profile `light`, `fachwerk_mcp.code.light`): ruff with a small fixed rule set and the security rules, the syntax checked against the lowest Python version of
   the project. Only findings the old text did not have block the write; advice is reported. A ruff that cannot run blocks the write (setting `missing_tool`).

The text that is written is the text that was submitted: nothing is formatted or fixed. A change over several files is **all or nothing** (`CodeGate.check_batch`): one blocked
file blocks every file of the batch.
"""

from __future__ import annotations

import ast
import contextlib
import textwrap
from typing import TYPE_CHECKING

from fachwerk_mcp.code import env as code_env
from fachwerk_mcp.code import light, timing
from fachwerk_mcp.code.abort import checkpoint
from fachwerk_mcp.code.gate_removals import describe_deleted_file
from fachwerk_mcp.code.gate_verdict import (
    CONTEXT_FINDINGS,
    CONTEXT_LINES,
    SHOWN_FINDINGS,
    BatchVerdict,
    Verdict,
)
from fachwerk_mcp.code.project_settings import GateSettings, read_gate_config
from fachwerk_mcp.code.pyast import (
    constant_docstrings,
    find_definition,
    head_dump,
    meant_text,
    new_definition_hint,
    structure_diff,
    structure_summary,
    unexpected_changes,
)

if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping
    from pathlib import Path

    from fachwerk_mcp.code.findings import Finding
    from fachwerk_mcp.code.ty_advice import TyAdvice

SEVERITY_ORDER = {"error": 0, "warning": 1}
#: the notice of a language server that is out (the tools of the language server are not part of the gate)
UNAVAILABLE = "language-server checks unavailable: {}"


def find_project_python(
    root: Path,
    *,
    global_file: Path | None = None,
    project_file: Path | None = None,
) -> str:
    """Return the interpreter of the project (`env.project_environment`: the setting of the project, `FACHWERK_MCP_PYTHON`, a virtual environment in the project, poetry, pipenv, conda, pyenv, else `python3`); the language server needs it to find the packages of the project."""
    return code_env.project_environment(
        root,
        global_file=global_file,
        project_file=project_file,
    ).python


class CodeGate:
    """The checks of one project: the settings and the root; the checks themselves keep no state."""

    def __init__(
        self,
        root: Path,
        settings: GateSettings | None = None,
        ty: TyAdvice | None = None,
    ) -> None:
        """Take the project root, the settings of the gate and the ty step (None: no ty advice)."""
        self.root = root
        self.settings = settings or GateSettings()
        self.ty = ty

    @classmethod
    def from_config(
        cls,
        root: Path,
        config_file: Path | None = None,
        *,
        overrides: Mapping[str, object] | None = None,
        ty: TyAdvice | None = None,
    ) -> CodeGate:
        """Build the gate for a project with the settings of `[code_gate]` in the user configuration; `overrides` (the user's per project table) replace the same keys."""
        table = {**read_gate_config(config_file), **(overrides or {})}
        return cls(root, GateSettings.from_table(table), ty)

    # -- code the agent submits
    @staticmethod
    def prepare_code(
        new_source: str,
        target: int,
    ) -> tuple[str, bool, str]:
        """Return (code at its final indentation, False, note) for code that goes in at column `target`; `ValueError` when it is not valid Python.

        Code that already has the indentation it will have in the file is taken over exactly (so the content of multi-line strings stays as written); code without
        outer indentation is indented. Nothing is formatted.
        """
        raw = new_source.strip("\n")
        first = next((line for line in raw.splitlines() if line.strip()), "")
        given = len(first) - len(first.lstrip(" "))
        if given == target > 0 and target % 4 == 0:
            depth = target // 4
            wrapper = [f"{'    ' * level}if 1:" for level in range(depth)]
            try:
                ast.parse("\n".join([*wrapper, raw]) + "\n")
            except SyntaxError as error:
                msg = f"new_source is not valid Python ({error.msg}, line {(error.lineno or depth + 1) - depth}). Nothing was written. Correct the code and submit it again."
                raise ValueError(msg) from None
            return raw, False, ""
        code = textwrap.dedent(raw).strip("\n")
        try:
            tree = ast.parse(code)
        except SyntaxError as error:
            msg = f"new_source is not valid Python ({error.msg}, line {error.lineno}). Nothing was written. Correct the code and submit it again."
            raise ValueError(msg) from None
        text = textwrap.indent(code, " " * target)
        docstrings = constant_docstrings(tree)
        multiline = any(
            isinstance(n, ast.Constant)
            and isinstance(n.value, str)
            and (n.end_lineno or 0) > n.lineno
            and id(n) not in docstrings
            for n in ast.walk(tree)
        )
        note = (
            "Note: multi-line strings were indented with the code. To keep their content exact, submit the code with the indentation it has in the file."
            if multiline and target
            else ""
        )
        return text, False, note

    # -- the checks
    def check(
        self,
        rel: str,
        before: str,
        after: str,
        expect: tuple[str, str] | None = None,
        intended: dict[str, str] | None = None,
        overlay: Mapping[str, str] | None = None,
    ) -> Verdict:
        """Run a candidate text through the checks. `Verdict.blocked` says why it must not be written (a text for the agent); otherwise `Verdict.text` is what to write.

        With `before == after` this is the read-only check of an existing file. `intended` maps the qualified names of the definitions the tool meant to put in
        to their signature (`pyast.head_dump`): the file must hold exactly these definitions with exactly these signatures, else nothing is written.
        `overlay` (from `bundle`) are the texts the other files of the same change get, for the type check.
        """
        verdict = Verdict(after, rel=rel)
        if rel.endswith(".py"):
            self._syntax_and_structure(verdict, before, after, expect)
            if verdict.blocked:
                return verdict
            checkpoint()
            self._in_place(verdict, intended)
            if verdict.blocked:
                return verdict
            self._lint(verdict, before)
            if not verdict.blocked:
                self._ty(verdict, before, overlay)
        verdict.findings = self.merge_findings(verdict.findings)
        return verdict

    @timing.timed("structure")
    def _syntax_and_structure(
        self,
        verdict: Verdict,
        before: str,
        after: str,
        expect: tuple[str, str] | None,
    ) -> None:
        """Block a text that is not valid Python, and a change that does more than it meant to (the structure check against the text before)."""
        try:
            ast.parse(after)
        except SyntaxError as error:
            verdict.blocked = f"The result would not be valid Python ({error.msg}, line {error.lineno}). Nothing was written. Correct the code and try again."
            return
        if before and before != after:
            self._structure(verdict, before, expect)

    @staticmethod
    def _structure(
        verdict: Verdict,
        before: str,
        expect: tuple[str, str] | None,
    ) -> None:
        """Compare the structure with the old text: nothing outside of the intended part may change."""
        try:
            diff = structure_diff(before, verdict.text)
        except SyntaxError:
            return
        if expect is not None:
            bad = unexpected_changes(expect, diff)
            if bad:
                verdict.blocked = (
                    f"The change would also change code outside of what was meant: {', '.join(bad[:8])}.{meant_text(expect)} "
                    "That usually means wrong indentation or an inserted block that does not fit."
                    f"{new_definition_hint(bad)} Nothing was written. Check the code and try again."
                )
                return
        verdict.summary = structure_summary(diff)

    @staticmethod
    def _in_place(verdict: Verdict, intended: dict[str, str] | None) -> None:
        """Check that the definitions the tool meant to put in stand in the result with the intended signature."""
        if not intended:
            return
        tree = ast.parse(verdict.text)
        for qual, head in intended.items():
            node = find_definition(tree, qual.split("."))
            if node is None:
                verdict.blocked = f"After the change {qual} does not stand in the expected place in the file. Nothing was written. Check the code and the indentation."
                return
            if head_dump(node) != head:
                verdict.blocked = f"After the change {qual} does not have the intended signature (name, decorators, arguments, return type). Nothing was written."
                return

    @timing.timed("light lint")
    def _lint(self, verdict: Verdict, before: str) -> None:
        """Run ruff on the candidate: a finding the old text did not have blocks the write, advice is reported, a ruff that cannot run blocks the write."""
        write = before != verdict.text
        result = light.check(self.root, verdict.rel, before, verdict.text)
        if result.error:
            text = light.failure_text(result.error, crashed=result.crashed)
            if write and self.settings.missing_tool == "block":
                verdict.blocked = f'Nothing was written: {text} Make ruff available in the environment of the server, or the user can set `missing_tool = "warn"` in `[code_gate]`.'
            else:
                verdict.notices.append(text)
                verdict.light_line = f"Checks: syntax ok; universal lint: not run (ruff {light.ruff_version()})"
            return
        verdict.legacy = result.legacy
        if result.blocking and write:
            verdict.findings = result.blocking
            insecure = any(f.level == "security" for f in result.blocking)
            head = (
                "the new code has errors that would make the run fail or insecure patterns"
                if insecure
                else "the new code has errors that would make the run fail"
            )
            verdict.blocked = f"Nothing was written: {head}:\n" + self._block_text(
                verdict, result.blocking
            )
            return
        verdict.findings = [*result.blocking, *result.advice]
        verdict.errors = len(result.blocking)
        verdict.light_line = light.checks_line(result)

    @timing.timed("ty")
    def _ty(
        self, verdict: Verdict, before: str, overlay: Mapping[str, str] | None = None
    ) -> None:
        """Add the advice of ty (never blocking): new findings of a few rules, or the reason ty gave none."""
        if self.ty is None:
            return
        result = self.ty.check(verdict.rel, before, verdict.text, overlay)
        verdict.findings.extend(result.findings)
        if verdict.light_line:
            verdict.light_line += f"; {result.line}"
        else:
            verdict.light_line = f"Checks: {result.line}"
        if result.notice:
            verdict.notices.append(result.notice)
        verdict.advice_by = f"ruff {light.ruff_version()}, {self.ty.setup.origin_text}"

    def _block_text(self, verdict: Verdict, blocking: list[Finding]) -> str:
        """Return the findings that block a write, with the lines of the candidate, as text for the agent."""
        shown = Verdict(
            verdict.text,
            verdict.rel,
            findings=self.merge_findings(blocking),
        )
        return "\n".join(shown.finding_lines()) + "\nCorrect the code and try again."

    @staticmethod
    def merge_findings(found: list[Finding]) -> list[Finding]:
        """Sort (errors first, then by line) and remove doubles: the same problem reported twice is one."""
        unique: dict[tuple[int, str], Finding] = {}
        for finding in found:
            unique.setdefault(finding.dedupe_key(), finding)
        return sorted(
            unique.values(),
            key=lambda f: (SEVERITY_ORDER.get(f.severity, 2), f.line),
        )

    def check_read_only(self, rel: str, text: str) -> Verdict:
        """Check an existing file without changing it: every finding of the profile is listed (the ones that would block a write first)."""
        return self.check(rel, text, text)

    # -- a change over several files
    @contextlib.contextmanager
    def bundle(
        self, changes: Mapping[str, tuple[str, str]]
    ) -> Iterator[dict[str, str]]:
        """Prepare the type check of a change over several files and yield the `overlay` to give to `check` for each of them.

        The overlay holds the text after the change of every Python file, so ty sees the files as they will be together. A file the change creates is on the disk while the
        block runs (ty resolves imports from the disk only) and removed afterwards; the caller writes it for real.
        """
        python = {
            rel: (before, after)
            for rel, (before, after) in changes.items()
            if rel.endswith(".py")
        }
        overlay = {rel: after for rel, (_before, after) in python.items()}
        if self.ty is None:
            yield overlay
            return
        created = {
            rel: after
            for rel, (before, after) in python.items()
            if not before and not (self.root / rel).exists()
        }
        with self.ty.staged(created):
            yield overlay

    def check_batch(self, changes: Mapping[str, tuple[str, str]]) -> BatchVerdict:
        """Check a change over several files, all or nothing: `changes` maps a path to (text before, text after; before is empty for a new file).

        If one file is blocked, the whole batch is: `BatchVerdict.blocked` names every blocked file and why. The gate writes nothing itself.
        """
        with self.bundle(changes) as overlay:
            verdicts = {
                rel: self.check(rel, before, after, overlay=overlay)
                for rel, (before, after) in changes.items()
            }
        problems = [f"{rel}: {v.blocked}" for rel, v in verdicts.items() if v.blocked]
        if not problems:
            return BatchVerdict(verdicts)
        return BatchVerdict(
            verdicts,
            "Nothing was written (all or nothing), the checks refuse:\n"
            + "\n".join(problems),
        )


__all__ = [
    "CONTEXT_FINDINGS",
    "CONTEXT_LINES",
    "SEVERITY_ORDER",
    "SHOWN_FINDINGS",
    "UNAVAILABLE",
    "BatchVerdict",
    "CodeGate",
    "Verdict",
    "describe_deleted_file",
    "find_project_python",
]
