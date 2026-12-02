# Copyright 2026 The Fachwerk authors. Released under the MIT license.
"""The parts of the write gate that deal with the baseline and with telling new findings from old ones.

They are the read-only check against the baseline, the cached lint of the before state, the conflict between tools, and the helpers (`new_findings`, `promoted`, `same_tree`,
`BatchVerdict`).

`CodeGate` (`fachwerk_mcp.code.gate`) inherits `BaselineSteps`; the module is split from it only to keep both readable.
"""

from __future__ import annotations

import ast
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING

from fachwerk_mcp.code.adapter_base import StepResult
from fachwerk_mcp.code.baseline import content_hash, split_findings
from fachwerk_mcp.code.pyast import normalized_dump

if TYPE_CHECKING:
    from contextlib import AbstractContextManager as ContextManager
    from pathlib import Path

    from fachwerk_mcp.code.adapter_base import Adapter, Finding
    from fachwerk_mcp.code.baseline import Baseline
    from fachwerk_mcp.code.gate_profile import GatePlan
    from fachwerk_mcp.code.gate_verdict import Verdict


def new_findings(found: list[Finding], old: list[Finding]) -> list[Finding]:
    """Return the findings of `found` that `old` does not have (same rule and message, position ignored; a second one of the same kind is new)."""
    left = [f.key() for f in old]
    new: list[Finding] = []
    for finding in found:
        if finding.key() in left:
            left.remove(finding.key())  # there before: not the fault of this change
        else:
            new.append(finding)
    return new


@dataclass
class BatchVerdict:
    """What the gate found about a change over several files: one `Verdict` per file, and why nothing may be written (empty: every file may)."""

    verdicts: dict[str, Verdict] = field(default_factory=dict)
    blocked: str = ""

    @property
    def writable(self) -> bool:
        """Tell whether the whole batch may be written (all or nothing)."""
        return not self.blocked


def promoted(finding: Finding) -> Finding:
    """Return a lint finding of ruff as a finding of the chain (the project's own chain fails on it, so a new one stops the write); other findings stay as they are."""
    if finding.level == "lint" and finding.source == "ruff":
        return replace(finding, level="chain")
    return finding


def same_tree(first: str, second: str) -> bool:
    """Tell whether two Python texts have the same syntax tree (formatting only); a text that does not parse is not the same."""
    try:
        return normalized_dump(ast.parse(first)) == normalized_dump(ast.parse(second))
    except SyntaxError:
        return False


class BaselineSteps:
    """The methods of `CodeGate` that need the baseline (the gate supplies the attributes and the other steps they use)."""

    if TYPE_CHECKING:
        baseline: Baseline
        mode: str
        root: Path
        open: dict[str, list[Finding]]

        @property
        def plan(self) -> GatePlan | None:
            """The plan of the gate."""

        _planned: dict[str, str]
        _cache_runs: bool

        def check(self, rel: str, before: str, after: str) -> Verdict:
            """Run this step of the gate."""
            raise NotImplementedError

        def after_write(self, rel: str, before: str, after: str) -> Verdict:
            """Run this step of the gate."""
            raise NotImplementedError

        @staticmethod
        def merge_findings(found: list[Finding]) -> list[Finding]:
            """Run this step of the gate."""
            raise NotImplementedError

        def usable(self, role: str, rel: str | None = None) -> list[Adapter]:
            """Run this step of the gate."""
            raise NotImplementedError

        def on_disk(self, texts: dict[str, str]) -> ContextManager[list[str]]:
            """Run this step of the gate."""
            raise NotImplementedError

    def check_read_only(
        self, rel: str, text: str, *, existing: bool = False
    ) -> Verdict:
        """Check an existing file without changing it, against the baseline: only the findings the file has beyond its state before this work (git HEAD, or the first look of the server) are listed, the others are counted (`Verdict.legacy`). With `existing` every finding is listed.

        The before state is checked with the same tools (served from the result cache when the text was checked before), the findings are matched by fingerprint (`fachwerk_mcp.code.baseline`).
        """
        before = (
            text
            if existing or not rel.endswith(".py")
            else self.baseline.text_before(rel, text)
        )
        earlier: list[Finding] = []
        if before != text:
            self._cache_runs = True
            try:
                earlier = [
                    *self.check(rel, before, before).findings,
                    *self._mypy_findings(rel, before),
                ]
            finally:
                self._cache_runs = False
        verdict = self.check(rel, text, text)
        post = self.after_write(rel, text, text)
        verdict.findings = self.merge_findings([*verdict.findings, *post.findings])
        verdict.ran.extend(post.ran)
        verdict.notices.extend(post.notices)
        if existing or not rel.endswith(".py"):
            self.open[rel] = list(verdict.findings)
            return verdict
        if before == text:
            earlier = list(verdict.findings)
        split = split_findings(verdict.findings, text, earlier, before)
        verdict.legacy += len(verdict.findings) - len(split.new)
        verdict.findings = split.new
        verdict.baseline_source = self.baseline.source
        if split.new:
            self.open[rel] = list(split.new)
        else:
            self.open.pop(rel, None)
        return verdict

    def _mypy_findings(self, rel: str, text: str) -> list[Finding]:
        """Return the findings of the checks that need the file on disk (mypy) for a text, the text standing in for the file."""
        found: list[Finding] = []
        if self.mode == "off":
            return found
        for adapter in self.usable("check", rel):
            with self.on_disk({rel: text}):
                result = adapter.check([rel], {rel: text})
            if not result.notice:
                found.extend(result.findings)
        return found

    def cached_lint(self, adapter: Adapter, rel: str, text: str) -> StepResult:
        """Lint a text as it stands (nothing is written); the result is kept in the result cache of the baseline."""
        return self._lint_before(adapter, rel, text)

    def _lint_before(self, adapter: Adapter, rel: str, before: str) -> StepResult:
        """Lint the text before the change; what a tool found in a text is kept in the result cache of the baseline (key: tool, version, settings, policy version, file, text and planned texts)."""
        key = adapter.cache_key(rel)
        if key is None:
            return adapter.lint(rel, before)
        planned = "\x00".join(
            f"{k}\x01{content_hash(v)}"
            for k, v in sorted(self._planned.items())
            if k != rel
        )
        full = (*key, content_hash(before), planned)
        hit = self.baseline.results.get(full)
        if hit is not None:
            return StepResult(findings=hit, detail=adapter.name)
        result = adapter.lint(rel, before)
        if not result.unavailable and not result.notice:
            self.baseline.results.put(full, result.findings)
        return result

    def _conflict_text(
        self,
        verdict: Verdict,
        used: list[Adapter],
        blocking: list[Finding],
    ) -> str:
        """Return the text that names a conflict between tools, or an empty string: a blocking finding that the candidate has only because an automatic rewrite (a fix or the formatter) changed the text.

        The text as the model submitted it is linted again for this; a finding that is not in it was brought in by the rewrite, and no text may satisfy both tools.
        """
        if verdict.submitted == verdict.text or not (
            verdict.fixed or verdict.formatted
        ):
            return ""
        earlier: list[Finding] = []
        for adapter in used:
            if adapter.name != "ast_check" and "lint" in adapter.roles:
                earlier.extend(adapter.lint(verdict.rel, verdict.submitted).findings)
        if self.plan is not None and self.plan.strict_lint():
            earlier = [promoted(f) for f in earlier]
        brought = new_findings(blocking, earlier)
        if not brought:
            return ""
        rewriters = ", ".join(
            [*verdict.fixed, *([verdict.formatted] if verdict.formatted else [])]
        )
        lines = "; ".join(f"{f.source} {f.code} on line {f.line}" for f in brought[:4])
        verdict.conflicts.append(lines)
        return (
            f"\nConflict between tools: your text did not have {lines}; the automatic rewrite ({rewriters}) brought it in. "
            "No text can satisfy both tools. Do not submit the same shape again: write the code differently (split or shorten the expression, move the comment), "
            "or ask the user to settle the two tools. The gate does not decide between them."
        )
