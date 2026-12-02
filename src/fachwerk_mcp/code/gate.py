# Copyright 2026 The Fachwerk authors. Released under the MIT license.
"""The write gate: every piece of code the agent submits runs through one chain **inside one tool call**.

The agent submits the code of a definition; the server does the rest and answers once:

1. **Syntax** (`ast`): code that does not parse is never written.
2. **Structure**: the syntax tree is compared per class and function with the old one; a change outside of the part the tool was meant to touch is refused.
3. **Safe fixes** (adapters with the role `fix`: isort, ruff `source.organizeImports` and `source.fixAll`), applied only where the model wrote.
4. **Format** (adapters with the role `format`: black, else ruff format). Only a file that was already clean is formatted as a whole; a formatter may not change the syntax tree.
5. **Lint** (adapters with the role `lint`: ruff, bandit, flake8, pylint as the profile says; the built-in `ast_check` when there is none): new findings of the classes *syntax*, *undefined name*
   and *chain* (a finding of a tool of the project's chain) block the write. A tool of the chain that cannot run blocks it too (setting `missing_tool`).
6. **Types** (adapters with the role `types`: the language server `ty`): in mode `strict` errors on the changed lines that the text did not have before block the write.
7. **Types before the write** (`check` adapters: mypy with the candidate as shadow file, `--shadow-file`): an error that the text did not have before stops the write (modes
   `strict`, `normal`); old errors and a checker that does not answer block nothing. For a change over several files the planned texts of the other files count
   (`CodeGate.planned`), a new file is on disk for the time of the check (`CodeGate.on_disk`).
8. **Report**: findings on the changed lines that the file had before are only counted (`Verdict.known`), new ones are listed. What the change **removed** (definitions,
   variables, lines, earlier findings that went away with their lines) has its own line; a deleted file is described by `describe_deleted_file`.

A change over several files is **all or nothing** (`CodeGate.check_batch`): one blocked file blocks every file of the batch.

A step that could not run is a **notice** of its own, never a silent skip. A language server that is not installed, crashed or is switched off after crashing gives the
notice `language-server checks unavailable: <reason>` in every report; mypy and ruff go on. Modes (`[code_gate] mode`): `strict`, `normal` (default), `off`
(syntax and structure only). The tools come from `fachwerk_mcp.code.adapters`; this module knows only the order.
"""

from __future__ import annotations

import ast
import contextlib
import textwrap
import tomllib
from typing import TYPE_CHECKING, Any

from fachwerk_mcp.code import env as code_env
from fachwerk_mcp.code import gate_removals
from fachwerk_mcp.code.abort import checkpoint
from fachwerk_mcp.code.adapter_base import (
    PYTHON_SUFFIXES,
    Adapter,
    Finding,
    Project,
    StepResult,
    fix_touches_only,
)
from fachwerk_mcp.code.adapters import adapter_classes
from fachwerk_mcp.code.baseline import Baseline, split_findings
from fachwerk_mcp.code.gate_baseline import (
    BaselineSteps,
    BatchVerdict,
    new_findings,
    promoted,
    same_tree,
)
from fachwerk_mcp.code.gate_profile import (
    ADAPTER_TOOLS,
    adapter_filter,
    build_plan,
    chain_lines,
)
from fachwerk_mcp.code.gate_removals import describe_deleted_file
from fachwerk_mcp.code.gate_verdict import (
    CONTEXT_FINDINGS,
    CONTEXT_LINES,
    FIXED_LINES_SHOWN,
    SHOWN_FINDINGS,
    Verdict,
)
from fachwerk_mcp.code.project_settings import GateSettings
from fachwerk_mcp.code.pyast import changed_lines as changed_line_numbers
from fachwerk_mcp.code.pyast import (
    constant_docstrings,
    find_definition,
    head_dump,
    node_span,
    structure_diff,
    structure_summary,
    unexpected_changes,
)

if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping
    from pathlib import Path

    from fachwerk_mcp.code.gate_profile import (
        GatePlan,
    )
    from fachwerk_mcp.lsp.hub import LspHub

MODES = ("strict", "normal", "off")
BLOCKING_LEVELS = {
    "strict": ("syntax", "name", "chain"),
    "normal": ("syntax", "name", "chain"),
}
#: modes in which a type error that the text did not have before stops the write (mypy before the write)
TYPE_BLOCKING_MODES = ("strict", "normal")
SEVERITY_ORDER = {"error": 0, "warning": 1}
#: the language-server notice every report carries while the server is out
UNAVAILABLE = "language-server checks unavailable: {}"
NO_CHANGE_REGION = " (only the changed definition)"
#: the commands of the configuration that format or lint a file type
COMMAND_ROLES = ("format", "lint")


def find_project_python(
    root: Path,
    *,
    global_file: Path | None = None,
    project_file: Path | None = None,
) -> str:
    """Return the interpreter of the project (`env.project_environment`: the setting of the project, `FACHWERK_MCP_PYTHON`, a virtual environment in the project, poetry, pipenv, conda, pyenv, else `python3`); mypy and the language server need it to find the packages of the project."""
    return code_env.project_environment(
        root,
        global_file=global_file,
        project_file=project_file,
    ).python


def read_gate_config(path: Path | None) -> dict[str, Any]:
    """Return the table `[code_gate]` of a configuration file (empty when there is none or it cannot be read)."""
    if path is None:
        return {}
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    table = data.get("code_gate")
    return table if isinstance(table, dict) else {}


def command_tools(given: object) -> dict[str, dict[str, list[str]]]:
    """Return the commands of `[code_gate.tools.<extension>]` that are well formed (argument lists of strings for `format` and `lint`)."""
    tools: dict[str, dict[str, list[str]]] = {}
    for ext, entry in given.items() if isinstance(given, dict) else []:
        if isinstance(entry, dict):
            tools[str(ext).lstrip(".")] = {
                k: [str(a) for a in v]
                for k, v in entry.items()
                if k in COMMAND_ROLES
                and isinstance(v, list)
                and all(isinstance(a, str) for a in v)
            }
    return tools


class CodeGate(BaselineSteps):  # pylint: disable=too-many-public-methods
    """The checks of one project: the adapters in their order, the strictness, the notices already given."""

    def __init__(
        self,
        project: Project,
        *,
        mode: str = "normal",
        steps: list[str] | None = None,
        settings: GateSettings | None = None,
    ) -> None:
        """Take the project, the mode, (optional) the names of the adapters to use in their order (default: all that fit), and the settings (profile, missing tool, pylint)."""
        self.project = project
        self.root = project.root
        self.settings = settings or GateSettings(
            mode=mode if mode in MODES else "normal"
        )
        self.mode = mode if mode in MODES else "normal"
        classes = adapter_classes()
        if steps:
            by_name = {c.name: c for c in classes}
            classes = [by_name[s] for s in steps if s in by_name]
        self.adapters: list[Adapter] = [c(project) for c in classes]
        self.open: dict[str, list[Finding]] = {}
        self.told: set[str] = set()
        self._planned: dict[str, str] = {}
        #: the before state of files and the cache of what the tools found in it
        self.baseline = Baseline(project.root, project.cache_dir)
        #: while set, runs on a text before the change are served from the cache (read-only checks against the baseline)
        self._cache_runs = False
        self._pending_notices: list[tuple[str, bool]] = []
        #: the tools of the chain that could not check the candidate in this call (text for the report)
        self._failed: list[str] = []
        self.planned = {}

    @classmethod
    def from_config(
        cls,
        root: Path,
        python: str,
        config_file: Path | None,
        lsp: LspHub | None = None,
        *,
        overrides: Mapping[str, Any] | None = None,
        cache_dir: Path | None = None,
    ) -> CodeGate:
        """Build the gate for a project with the settings of `[code_gate]` (`mode`, `steps`, `tools`) in the user configuration.

        `overrides` are the keys of the user's per project `code_gate` table (`ProjectSettings.code_gate`); they replace the same keys of the global table.
        `cache_dir` is where mypy keeps its cache (never in the project).
        """
        table = {**read_gate_config(config_file), **(overrides or {})}
        settings = GateSettings.from_table(table)
        project = Project.read(
            root,
            python or find_project_python(root, global_file=config_file),
            config_file,
            lsp,
            {"tools": command_tools(table.get("tools"))},
            cache_dir,
        )
        project.plan = build_plan(
            root,
            settings,
            project.python,
            project.tool,
            cache_dir,
        )
        return cls(
            project,
            mode=settings.mode,
            steps=list(settings.steps) if settings.steps else None,
            settings=settings,
        )

    @property
    def plan(self) -> GatePlan | None:
        """The plan of the gate: which tools run with whose settings (None for a gate built without one)."""
        return self.project.plan

    # -- planned texts of a change over several files
    @property
    def planned(self) -> dict[str, str]:
        """The planned texts of the other files of a change over several files (what the type checkers see besides the candidate)."""
        return self._planned

    @planned.setter
    def planned(self, texts: dict[str, str]) -> None:
        """Set the planned texts; the adapters read them from `Project.options["planned"]` (the language-server adapter opens them next to the candidate)."""
        self._planned = texts
        self.project.options["planned"] = texts

    # -- which adapter does what
    def usable(self, role: str, rel: str | None = None) -> list[Adapter]:
        """Return the adapters with a role that can work for this project. A configured tool that cannot work becomes a notice; so does the language server of the role `types`, which is part of the gate (`language-server checks unavailable: <reason>`)."""
        found = []
        why_not = adapter_filter(self.plan)
        for adapter in self.adapters:
            if role not in adapter.roles:
                continue
            if (
                rel is not None
                and not rel.endswith(".py")
                and adapter.name != "command"
            ):
                continue  # for other files only a command of the configuration works
            if why_not(adapter.name, rel or ""):
                continue  # the profile does not use this tool (or not for this file)
            reason = adapter.detect()
            if not reason:
                found.append(adapter)
            elif role == "types":
                self._pending_notices.append((UNAVAILABLE.format(reason), True))
            elif adapter.required and adapter.configured():
                self._tool_failed(adapter, reason)
            elif adapter.configured():
                self._pending_notices.append((f"{adapter.name}: {reason}", False))
        return found

    def _tool_failed(self, adapter: Adapter, reason: str) -> None:
        """Record that a tool of the chain cannot check (not a pass: the write is blocked unless the setting `missing_tool` says `warn`)."""
        tool = ADAPTER_TOOLS.get(adapter.name, adapter.name)
        plan = self.plan
        how = (
            "named by the project"
            if plan is not None and plan.policy_of(tool) == "project"
            else "part of the recommended chain"
        )
        text = f"{tool} is {how} but not available: {reason}; this write was NOT checked by it."
        if text not in self._failed:
            self._failed.append(text)

    def _notice(self, verdict: Verdict, text: str, *, always: bool = False) -> None:
        """Add a notice about a step that could not run: once per gate (not again in every call), or in every report when `always` (a language server that is out)."""
        if not text:
            return
        if always:
            if text not in verdict.notices:
                verdict.notices.append(text)
        elif text not in self.told:
            self.told.add(text)
            verdict.notices.append(text)

    def _step_notice(self, verdict: Verdict, result: StepResult) -> None:
        """Pass on the notice of a step; the notice of the language server is `always`."""
        self._notice(verdict, result.notice, always="language-server" in result.notice)

    def format_source(self, rel: str, text: str) -> str | None:
        """Format source with the formatter of the project; None when there is none or it failed."""
        for adapter in self.usable("format", rel) if self.mode != "off" else []:
            if rel.endswith(".py") and adapter.name == "command":
                continue
            result = adapter.format(rel, text)
            if result.text is not None:
                return result.text
        return None

    # -- code the agent submits
    def format_snippet(self, rel: str, code: str, indent: int) -> str:
        """Format a piece of code that will be inserted at the given indentation; unchanged when that fails."""
        depth = indent // 4 if indent % 4 == 0 else 0
        wrapper = [f"{'    ' * level}if 1:" for level in range(depth)]
        result = self.format_source(
            rel,
            "\n".join([*wrapper, textwrap.indent(code, "    " * depth)]) + "\n",
        )
        if result is None:
            return code
        lines = result.splitlines()
        if lines[:depth] != wrapper:
            return code
        pad = "    " * depth
        text = "\n".join(line.removeprefix(pad) for line in lines[depth:]).strip("\n")
        try:
            ast.parse(text)
        except SyntaxError:
            return code
        return text

    def prepare_code(
        self,
        rel: str,
        new_source: str,
        target: int,
    ) -> tuple[str, bool, str]:
        """Return (code at its final indentation, formatted, note) for code that goes in at column `target`; `ValueError` when it is not valid Python.

        Code that already has the indentation it will have in the file is taken over exactly (so the content of multi-line strings stays as written); code without
        outer indentation is indented. In both cases the formatter of the project runs on it at the right depth.
        """
        raw = new_source.strip("\n")
        first = next((line for line in raw.splitlines() if line.strip()), "")
        given = len(first) - len(first.lstrip(" "))
        if given == target > 0 and target % 4 == 0:
            return self._prepare_indented(rel, raw, target)
        code = textwrap.dedent(raw).strip("\n")
        try:
            tree = ast.parse(code)
        except SyntaxError as error:
            msg = f"new_source is not valid Python ({error.msg}, line {error.lineno}). Nothing was written. Correct the code and submit it again."
            raise ValueError(msg) from None
        formatted = self.format_snippet(rel, code, target)
        text = textwrap.indent(formatted, " " * target)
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
        return text, formatted != code, note

    def _prepare_indented(
        self,
        rel: str,
        raw: str,
        target: int,
    ) -> tuple[str, bool, str]:
        """Return the result of `prepare_code` for code that already has the indentation of the file."""
        depth = target // 4
        wrapper = [f"{'    ' * level}if 1:" for level in range(depth)]
        try:
            ast.parse("\n".join([*wrapper, raw]) + "\n")
        except SyntaxError as error:
            msg = f"new_source is not valid Python ({error.msg}, line {(error.lineno or depth + 1) - depth}). Nothing was written. Correct the code and submit it again."
            raise ValueError(msg) from None
        text = raw
        result = self.format_source(rel, "\n".join([*wrapper, raw]) + "\n")
        if result is not None:
            lines = result.splitlines()
            candidate = "\n".join(lines[depth:]).strip("\n")
            if lines[:depth] == wrapper:
                with contextlib.suppress(SyntaxError):
                    ast.parse("\n".join([*wrapper, candidate]) + "\n")
                    text = candidate
        return text, text != raw, ""

    # -- the chain
    def check(
        self,
        rel: str,
        before: str,
        after: str,
        expect: tuple[str, str] | None = None,
        intended: dict[str, str] | None = None,
    ) -> Verdict:
        """Run a candidate text through the chain. `Verdict.blocked` says why it must not be written (a text for the agent); otherwise `Verdict.text` is what to write.

        With `before == after` this is the read-only check of an existing file. `intended` maps the qualified names of the definitions the tool meant to put in
        to their signature (`pyast.head_dump`): after fixes and formatting the file must hold exactly these definitions with exactly these signatures, else nothing is written.
        """
        verdict = Verdict(after, rel=rel, submitted=after)
        if before != after and rel.endswith(".py"):
            # without git the state at the first touch is the baseline of the file
            self.baseline.touch(rel, before)
        self._pending_notices.clear()
        self._failed.clear()
        verdict.steps = 1
        if rel.endswith(".py"):
            self._syntax_and_structure(verdict, before, after, expect)
            if verdict.blocked:
                return verdict
        if self.mode != "off":
            self._run_steps(verdict, before, expect, intended)
            if verdict.blocked:
                return verdict
        if before and before != after:
            self._describe_change(verdict, before)
        for text, always in self._pending_notices:
            self._notice(verdict, text, always=always)
        verdict.chain = chain_lines(self.plan)
        verdict.findings = self.merge_findings(verdict.findings)
        if verdict.findings:
            self.open[rel] = list(verdict.findings)
        else:
            self.open.pop(rel, None)
        return verdict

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

    def _run_steps(
        self,
        verdict: Verdict,
        before: str,
        expect: tuple[str, str] | None,
        intended: dict[str, str] | None,
    ) -> None:
        """Run the steps after syntax and structure: fixes, format, in-place check, lint, types, mypy; stop at the first that blocks. An abandoned call stops between the steps."""
        checkpoint()
        self._fix(verdict, before)
        self._format(verdict, before)
        if not verdict.formatted:
            names = list(intended or ())
            if not names and expect and expect[0] in ("subtree", "subtrees"):
                names = [one for one in expect[1].split("\n") if "<" not in one]
            self._format_regions(verdict, names)
        self._in_place(verdict, intended)
        for step in (self._lint, self._types, self._check_candidate):
            if verdict.blocked:
                return
            checkpoint()
            step(verdict, before)
        if not verdict.blocked:
            self._chain_failures(verdict, before)

    def _chain_failures(self, verdict: Verdict, before: str) -> None:
        """Say that a tool of the chain could not check: a write is blocked (setting `missing_tool = "block"`, the default), a read-only check and `warn` only report it, in every report."""
        if not self._failed:
            return
        verdict.skipped.extend(self._failed)
        if before != verdict.text and self.settings.missing_tool == "block":
            verdict.blocked = (
                "Nothing was written: "
                + " ".join(self._failed)
                + ' Make the tool available in the interpreter of the project, or the user can set `missing_tool = "warn"` in `[code_gate]`.'
            )
            return
        for line in self._failed:
            self._notice(verdict, line, always=True)

    def _describe_change(self, verdict: Verdict, before: str) -> None:
        """Say what the change touched in the structure and what it removed (named definitions, variables, lines)."""
        verdict.lines_removed, verdict.lines_added = gate_removals.line_counts(
            before,
            verdict.text,
        )
        if not verdict.rel.endswith(".py"):
            return
        with contextlib.suppress(SyntaxError):
            verdict.summary = (
                structure_summary(structure_diff(before, verdict.text))
                or verdict.summary
            )
            verdict.removed = gate_removals.removed_names(before, verdict.text)

    @staticmethod
    def merge_findings(found: list[Finding]) -> list[Finding]:
        """Sort (errors first, then by line) and remove doubles: the same problem from the linter and the language server is one."""
        unique: dict[tuple[int, str], Finding] = {}
        for finding in found:
            unique.setdefault(finding.dedupe_key(), finding)
        return sorted(
            unique.values(),
            key=lambda f: (SEVERITY_ORDER.get(f.severity, 2), f.line),
        )

    def _structure(
        self,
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
                    f"The change would also change code outside of what was meant: {', '.join(bad[:8])}. "
                    "That usually means wrong indentation or an inserted block that does not fit. Nothing was written. Check the code and try again."
                )
                return
        verdict.summary = structure_summary(diff)

    def _format_regions(self, verdict: Verdict, names: list[str]) -> None:
        """Format only the definitions the tool put in (for a file that was not clean before: formatting it whole would show lines the model did not touch)."""
        if not verdict.rel.endswith(".py") or not names or not self.formatter():
            return
        label = self.formatter() + NO_CHANGE_REGION
        for name in names:
            tree = ast.parse(verdict.text)
            node = find_definition(tree, name.split("."))
            if node is None:
                continue
            start, end = node_span(node)
            lines = verdict.text.split("\n")
            code = textwrap.dedent("\n".join(lines[start - 1 : end]))
            formatted = self.format_snippet(verdict.rel, code, node.col_offset)
            if formatted == code:
                # the formatter ran on the definition and had nothing to change: say so ("formatted: no" would read as "not formatted")
                verdict.formatted = verdict.formatted or label
                continue
            body = textwrap.indent(formatted, " " * node.col_offset).split("\n")
            candidate = "\n".join([*lines[: start - 1], *body, *lines[end:]])
            if same_tree(candidate, verdict.text):
                verdict.text = candidate
                verdict.formatted = label

    def formatter(self) -> str:
        """Return the name of the formatter for Python (empty when there is none)."""
        for adapter in self.usable("format"):
            if adapter.name != "command":
                return adapter.name
        return ""

    def mark_prepared(self, verdict: Verdict) -> None:
        """Say in the report that the code was formatted before it went into the text (the formatter ran on the code the model sent, so the check afterwards found nothing left to format)."""
        if not verdict.formatted and self.formatter():
            verdict.formatted = self.formatter() + NO_CHANGE_REGION

    @staticmethod
    def _in_place(verdict: Verdict, intended: dict[str, str] | None) -> None:
        """Check that the definitions the tool meant to put in stand in the result with the intended signature (the formatter and the fixes ran before)."""
        if not intended or not verdict.rel.endswith(".py"):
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

    def _accepted_fix(
        self,
        verdict: Verdict,
        result: StepResult,
        mine: set[int],
    ) -> str | None:
        """Return the fixed text when it may be taken (it differs, touches only lines the model wrote, and parses), else None."""
        fixed = result.text
        if fixed is None or fixed == verdict.text:
            return None
        if not fix_touches_only(verdict.text, fixed, mine):
            return None
        try:
            ast.parse(fixed)
        except SyntaxError:
            return None
        return fixed

    def _fix(self, verdict: Verdict, before: str) -> None:
        """Apply the safe fixes where the model wrote; a fix anywhere else is not applied."""
        if not verdict.rel.endswith(".py") or before == verdict.text:
            return
        mine = changed_line_numbers(before, verdict.text)
        for adapter in self.usable("fix", verdict.rel):
            verdict.steps += 1
            result = adapter.fix(verdict.rel, verdict.text)
            self._step_notice(verdict, result)
            fixed = self._accepted_fix(verdict, result, mine)
            if fixed is None:
                continue
            lines = changed_line_numbers(verdict.text, fixed)
            shown = ", ".join(str(n) for n in sorted(lines)[:FIXED_LINES_SHOWN])
            more = " ..." if len(lines) > FIXED_LINES_SHOWN else ""
            what = result.detail or adapter.name
            verdict.text = fixed
            verdict.fixed.append(f"{what} (line {shown}{more})" if lines else what)
            mine = changed_line_numbers(before, verdict.text)

    def _was_clean(self, verdict: Verdict, adapter: Adapter, before: str) -> bool:
        """Tell whether the old file was formatted already: only then the candidate is formatted as a whole."""
        old = adapter.format(verdict.rel, before)
        self._step_notice(verdict, old)
        return old.text is not None and old.text == before

    def _format(self, verdict: Verdict, before: str) -> None:
        """Format the candidate when the file was clean before; a formatter that changes the syntax tree is ignored."""
        rel = verdict.rel
        for adapter in self.usable("format", rel):
            if rel.endswith(".py") == (adapter.name == "command"):
                continue
            verdict.steps += 1
            if before and not self._was_clean(verdict, adapter, before):
                return  # the file was not clean before: formatting it whole would show lines the model did not touch
            result = adapter.format(rel, verdict.text)
            self._step_notice(verdict, result)
            if result.text is None:
                continue
            if (
                result.text != verdict.text
                and rel.endswith(".py")
                and not same_tree(result.text, verdict.text)
            ):
                return
            again = adapter.format(rel, result.text)
            if again.text is not None and again.text != result.text:
                self._notice(
                    verdict,
                    f"{adapter.name}: the formatting is not stable (a second run still changes something); the first run was taken.",
                )
            verdict.text = result.text
            verdict.formatted = result.detail or adapter.name
            return

    def _run_linter(
        self,
        verdict: Verdict,
        adapter: Adapter,
        before: str,
    ) -> tuple[list[Finding], list[Finding]] | None:
        """Run one lint adapter on the candidate and (to tell old findings from new ones) on the old text; None when it did not run (the reason is recorded)."""
        write = bool(before) and before != verdict.text
        tool = ADAPTER_TOOLS.get(adapter.name, adapter.name)
        if adapter.slow and self.settings.pylint == "check" and before != verdict.text:
            verdict.reduced.append(
                f"{tool}: not run on writes (setting pylint = check); `check` runs it"
            )
            return None
        verdict.steps += 1
        result = (
            self._lint_before(adapter, verdict.rel, verdict.text)
            if self._cache_runs
            else adapter.lint(verdict.rel, verdict.text)
        )
        self._step_notice(verdict, result)
        if result.unavailable:
            self._tool_failed(adapter, result.unavailable)
            return None
        verdict.tools.append(adapter.name)
        old: list[Finding] = []
        if write and (result.findings or not adapter.lazy_baseline):
            earlier = self._lint_before(adapter, verdict.rel, before)
            if earlier.unavailable:
                self._tool_failed(adapter, earlier.unavailable)
            else:
                old = earlier.findings
        if adapter.slow:
            verdict.reduced.append(
                f"{tool}: file only; duplicate-code and cyclic-import not checked in this run"
            )
        return result.findings, old

    def _lint(self, verdict: Verdict, before: str) -> None:
        """Lint the candidate: new findings of the blocking classes stop the write, the others on the changed lines are reported."""
        linters = self.usable("lint", verdict.rel)
        if not linters:
            return
        used = [a for a in linters if a.name != "ast_check"] or linters
        found: list[Finding] = []
        old: list[Finding] = []
        for adapter in used:
            answer = self._run_linter(verdict, adapter, before)
            if answer is not None:
                found.extend(answer[0])
                old.extend(answer[1])
        verdict.ran.append("lint")
        if self.plan is not None and self.plan.strict_lint():
            found = [promoted(f) for f in found]
            old = [promoted(f) for f in old]
        split = split_findings(found, verdict.text, old, before)
        new = split.new
        blocking = [f for f in new if f.level in BLOCKING_LEVELS.get(self.mode, ())]
        if blocking and before != verdict.text:
            verdict.findings = blocking
            verdict.blocked = (
                "Nothing was written: the new code has errors that would make the run fail:\n"
                + self._block_text(verdict, blocking)
                + self._conflict_text(verdict, used, blocking)
            )
            return
        if old:
            verdict.removal_fixed = gate_removals.vanished_with_lines(
                old,
                found,
                gate_removals.deleted_lines(before, verdict.text),
            )
            verdict.legacy = split.old
        self._collect_lint(verdict, before, found, new)

    @staticmethod
    def _collect_lint(
        verdict: Verdict,
        before: str,
        found: list[Finding],
        new: list[Finding],
    ) -> None:
        """Put the lint findings on the changed lines into the verdict: new ones are listed, old ones counted."""
        changed = (
            changed_line_numbers(before, verdict.text)
            if before != verdict.text
            else None
        )
        fresh = {id(f) for f in new}
        for f in found:
            if f.level == "type" or (changed is not None and f.line not in changed):
                continue
            if changed is None or id(f) in fresh:
                verdict.findings.append(f)
            else:
                verdict.known += 1

    def _block_text(self, verdict: Verdict, blocking: list[Finding]) -> str:
        """Return the findings that block a write, with the lines of the candidate, as text for the agent."""
        shown = Verdict(
            verdict.text,
            verdict.rel,
            findings=self.merge_findings(blocking),
        )
        return "\n".join(shown.finding_lines()) + "\nCorrect the code and try again."

    def _types(self, verdict: Verdict, before: str) -> None:
        """Ask the language server about the candidate: errors on the changed lines; in mode `strict` the ones the old text did not have stop the write. A server that is out is a notice in the report, never a silent pass."""
        if not verdict.rel.endswith(".py"):
            return
        checkers = self.usable("types", verdict.rel)
        if not checkers:
            if any("types" in a.roles for a in self.adapters):
                verdict.ran.append("types-skipped")
            return
        changed = (
            changed_line_numbers(before, verdict.text)
            if before != verdict.text
            else None
        )
        for adapter in checkers:
            verdict.steps += 1
            result = adapter.types(verdict.rel, verdict.text)
            self._step_notice(verdict, result)
            if result.notice:
                verdict.ran.append(
                    "types-skipped"
                )  # the report says that the types were not checked
                continue
            verdict.ran.append("types")
            verdict.tools.append(adapter.name)
            mine = [f for f in result.findings if changed is None or f.line in changed]
            if mine and before and before != verdict.text:
                mine = self._without_old_types(verdict, adapter, before, mine)
            verdict.findings.extend(mine)
            errors = [f for f in mine if f.severity == "error"]
            if self.mode == "strict" and errors and before != verdict.text:
                verdict.blocked = (
                    "Nothing was written (mode strict): the language server reports type errors in your changed lines:\n"
                    + self._block_text(verdict, errors)
                )

    def _without_old_types(
        self,
        verdict: Verdict,
        adapter: Adapter,
        before: str,
        mine: list[Finding],
    ) -> list[Finding]:
        """Return the type findings of the changed lines without the ones the old text had too (same rule and message, e.g. a model field without stubs): those are counted, not listed, never reminded of."""
        old = adapter.types(verdict.rel, before)
        verdict.steps += 1
        if old.notice:
            return mine
        fresh = new_findings(mine, old.findings)
        verdict.known_types += len(mine) - len(fresh)
        return fresh

    @contextlib.contextmanager
    def on_disk(self, texts: dict[str, str]) -> Iterator[list[str]]:
        """Put the files of `texts` that do not exist yet on disk for the time of a check (the type checkers resolve imports from disk only) and remove them again; give the paths that were created."""
        created: list[Path] = []
        folders: list[Path] = []
        try:
            for rel, text in texts.items():
                target = self.root / rel
                if not rel.endswith(".py") or target.exists():
                    continue
                missing = [p for p in target.parents if not p.exists()]
                for folder in reversed(missing):
                    folder.mkdir()
                    folders.append(folder)
                target.write_text(text, encoding="utf-8")
                created.append(target)
            yield [t.relative_to(self.root).as_posix() for t in created]
        finally:
            for target in created:
                target.unlink(missing_ok=True)
            for folder in reversed(folders):
                with contextlib.suppress(OSError):
                    folder.rmdir()

    @contextlib.contextmanager
    def planned_texts(self, texts: dict[str, str]) -> Iterator[list[str]]:
        """Show the planned texts of a change over several files to the checkers while the files are checked (nothing is committed yet); a new file is on disk for that time. Give the paths that were created."""
        self.planned = {rel: t for rel, t in texts.items() if rel.endswith(".py")}
        try:
            with self.on_disk(self.planned) as created:
                yield created
        finally:
            self.planned = {}

    def _mypy_new_errors(
        self,
        verdict: Verdict,
        adapter: Adapter,
        before: str,
        texts: dict[str, str],
    ) -> tuple[list[Finding], StepResult | None]:
        """Run mypy on the candidate (and, to tell old errors from new ones, on the old state): return the errors the old state did not have, and the result (None when mypy did not answer)."""
        rel = verdict.rel
        with self.on_disk(texts):
            result = adapter.check([rel], texts)
            self._step_notice(verdict, result)
            if result.notice:
                return [], None
            verdict.ran.append("check")
            verdict.tools.append(adapter.name)
            errors = [f for f in result.findings if f.severity == "error"]
            old = StepResult()
            if errors and before:
                verdict.steps += 1
                old = adapter.check(
                    [rel],
                    {k: v for k, v in texts.items() if k != rel},
                )
                self._step_notice(verdict, old)
                if old.notice:
                    errors = []  # without the old state nothing is known to be new
        own = split_findings(
            [f for f in errors if not f.path],
            verdict.text,
            [f for f in old.findings if not f.path],
            before,
        ).new
        elsewhere = new_findings(
            [f for f in errors if f.path], [f for f in old.findings if f.path]
        )
        return [*own, *elsewhere], result

    def _check_candidate(self, verdict: Verdict, before: str) -> None:
        """Type check the candidate before it is written (mypy with the candidate as shadow file): an error that the text did not have before stops the write; a checker that does not answer blocks nothing."""
        rel = verdict.rel
        if not rel.endswith(".py") or before == verdict.text:
            return
        checkers = self.usable("check", rel)
        if not checkers:
            return
        texts = {**self.planned, rel: verdict.text}
        changed = changed_line_numbers(before, verdict.text)
        for adapter in checkers:
            verdict.pre_checked = True
            verdict.steps += 1
            new, result = self._mypy_new_errors(verdict, adapter, before, texts)
            if result is None:
                continue
            verdict.findings.extend(
                f for f in result.findings if f.line in changed or f in new
            )
            if new and self.mode in TYPE_BLOCKING_MODES:
                verdict.blocked = (
                    "Nothing was written: the new code has type errors (mypy) that were not there before:\n"
                    + self._block_text(verdict, new)
                )
                return

    # -- a change over several files
    def check_batch(self, changes: Mapping[str, tuple[str, str]]) -> BatchVerdict:
        """Check a change over several files, all or nothing: `changes` maps a path to (text before, text after; before is empty for a new file).

        The checkers see the planned texts of all files, so a file that uses what another one of the batch adds is not reported as wrong. If one file is blocked, the whole batch is:
        `BatchVerdict.blocked` names every blocked file and why, and the open findings of the gate stay as they were (nothing of the batch is written, so nothing of it is
        reminded of). The gate writes nothing itself.
        """
        kept = {rel: list(found) for rel, found in self.open.items()}
        with self.planned_texts({rel: after for rel, (_b, after) in changes.items()}):
            verdicts = {
                rel: self.check(rel, before, after)
                for rel, (before, after) in changes.items()
            }
        problems = [f"{rel}: {v.blocked}" for rel, v in verdicts.items() if v.blocked]
        if not problems:
            return BatchVerdict(verdicts)
        self.open = kept
        return BatchVerdict(
            verdicts,
            "Nothing was written (all or nothing), the checks refuse:\n"
            + "\n".join(problems),
        )

    # -- after the write
    def after_write(self, rel: str, before: str, after: str) -> Verdict:
        """Run the checks that need the file on disk (mypy) for a written file; the findings on the changed lines go into the result."""
        verdict = Verdict(after, rel=rel)
        if self.mode == "off" or not rel.endswith(".py"):
            return verdict
        for adapter in self.usable("check", rel):
            verdict.steps += 1
            result = adapter.check([rel])
            self._step_notice(verdict, result)
            if result.notice:
                continue
            verdict.ran.append("check")
            verdict.tools.append(adapter.name)
            changed = changed_line_numbers(before, after) if before != after else None
            verdict.findings.extend(
                f for f in result.findings if changed is None or f.line in changed
            )
        verdict.findings = self.merge_findings(verdict.findings)
        if verdict.findings:
            self.open[rel] = self.merge_findings(
                [*self.open.get(rel, []), *verdict.findings],
            )
        return verdict

    # -- self check before the turn ends
    def pending(self) -> list[str]:
        """Return the open findings of the files changed in this turn (lines for the agent); empty when there are none."""
        return [
            f"{rel}:{f.line} {f.source} {f.code} {f.text}"
            for rel, found in self.open.items()
            for f in found
            if f.severity == "error"
        ][:SHOWN_FINDINGS]


__all__ = [
    "BLOCKING_LEVELS",
    "CONTEXT_FINDINGS",
    "CONTEXT_LINES",
    "FIXED_LINES_SHOWN",
    "MODES",
    "PYTHON_SUFFIXES",
    "SEVERITY_ORDER",
    "SHOWN_FINDINGS",
    "TYPE_BLOCKING_MODES",
    "UNAVAILABLE",
    "Adapter",
    "BatchVerdict",
    "CodeGate",
    "Finding",
    "Project",
    "StepResult",
    "Verdict",
    "command_tools",
    "describe_deleted_file",
    "find_project_python",
    "new_findings",
    "read_gate_config",
    "same_tree",
]
