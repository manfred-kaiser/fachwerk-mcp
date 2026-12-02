# Copyright 2026 The Fachwerk authors. Released under the MIT license.
"""The differential test: apply a change through the real toolbox, and compare the verdict of the write gate with the verdict of the project's own chain on the same text.

For every mutation the harness records what the gate checked (a spy around `CodeGate.check`: the text as submitted, the text after the automatic rewrite, the verdict), then runs
the chain as commands on the text the gate worked out and on the original file. The chain's verdict is "new findings": what the changed text has that the original did not (the gate
blocks new findings only, legacy code is not its business). The classes:

- `agree_block`, `agree_pass`: the same verdict;
- `GAP`: the chain finds something new, the gate wrote the file; `GAP_SCOPE`: only a check of several files (dependents, duplicated blocks, import cycles) finds it, which a write
  of one file cannot see;
- `FALSE_BLOCK`: the gate refuses, the chain would accept;
- `CONFLICT`: the gate's own rewrite made a tool complain, or two tools demand opposite things.
"""

from __future__ import annotations

import shutil
import time
from collections import Counter
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from fachwerk_mcp.code.index import Index
from fachwerk_mcp.code.toolbox import Toolbox
from fachwerk_mcp.code.toolbox.files import FileAccess
from fachwerk_mcp.code.toolbox.helpers import ToolError
from tests.conformance import truth

if TYPE_CHECKING:
    from pathlib import Path

    from fachwerk_mcp.code.gate import CodeGate
    from fachwerk_mcp.code.gate_verdict import Verdict
    from tests.conformance.mutations import Mutation

#: the tools that need the whole project (duplicated blocks, import cycles)
PYLINT = ("pylint",)
ignored_folders = shutil.ignore_patterns(
    ".git",
    ".venv",
    ".venv-build",
    "__pycache__",
    ".*_cache",
    ".hypothesis",
    "build",
    "dist",
    "node_modules",
    "*.pdf",
    "*.jpeg",
    "*.png",
    "daten",
    "drafts",
    ".claude",
)
#: a refusal of the toolbox that has nothing to do with the chain
NOT_THE_CHAIN = (
    "The result would not be valid Python",
    "The change would also change code outside",
)
RULE_TOOLS = {
    "ruff": "ruff",
    "flake8": "flake8",
    "pylint": "pylint",
    "bandit": "bandit",
    "mypy": "mypy",
    "ast": "ast",
}


def copy_project(source: Path, target: Path) -> Path:
    """Copy a project to work on (never the project itself); an existing copy is replaced."""
    if target.exists():
        shutil.rmtree(target)
    shutil.copytree(source, target, ignore=ignored_folders, symlinks=False)
    return target


@dataclass
class Outcome:  # pylint: disable=too-many-instance-attributes
    """The result of one mutation: what the gate said, what the chain says, and how the two relate."""

    project: str
    profile: str
    kind: str
    rel: str
    description: str
    scope: str
    defect: bool
    gate_blocked: bool = False
    gate_reason: str = ""
    gate_rules: list[str] = field(default_factory=list)
    gate_seconds: float = 0.0
    truth_new: dict[str, int] = field(default_factory=dict)
    truth_scope_new: dict[str, int] = field(default_factory=dict)
    submitted_new: dict[str, int] = field(default_factory=dict)
    #: the text before the automatic rewrite was checked too (a rewrite happened)
    submitted_checked: bool = False
    #: findings of the chain that the rewritten text has and the text as submitted did not: the rewrite brought them in
    introduced: dict[str, int] = field(default_factory=dict)
    verdict: str = ""
    conflict: str = ""
    skipped: str = ""
    missed_tools: list[str] = field(default_factory=list)


class Run:
    """One project under one profile: the pristine copy, the work copy, the toolbox, and the cache of what the chain says about the original files."""

    def __init__(
        self,
        name: str,
        pristine: Path,
        work: Path,
        profile: str,
        python: str,
        scratch: Path,
    ) -> None:
        """Prepare the work copy and the toolbox."""
        self.name, self.pristine, self.work, self.profile, self.python, self.scratch = (
            name,
            pristine,
            work,
            profile,
            python,
            scratch,
        )
        scratch.mkdir(parents=True, exist_ok=True)
        copy_project(pristine, work)
        self.index = Index(work)
        self.index.build()
        self.baseline: dict[tuple[str, str], truth.Findings] = {}

    def toolbox(self) -> tuple[Toolbox, list[tuple[str, str, str, Verdict]]]:
        """Return a fresh toolbox over the work copy and the list that its gate fills with what it checked."""
        box = Toolbox.create(
            FileAccess(self.work),
            self.index,
            python=self.python,
            cache_dir=self.scratch / "cache",
            overrides={"profile": self.profile},
        )
        seen: list[tuple[str, str, str, Verdict]] = []
        gate: CodeGate = box.gate
        original = gate.check

        def spy(
            rel: str,
            before: str,
            after: str,
            expect: tuple[str, str] | None = None,
            intended: dict[str, str] | None = None,
        ) -> Verdict:
            verdict = original(rel, before, after, expect, intended)
            seen.append((rel, before, after, verdict))
            return verdict

        gate.check = spy  # type: ignore[method-assign]
        return box, seen

    def restore(self, rels: set[str]) -> None:
        """Put files back as they are in the pristine copy."""
        for rel in rels:
            source = self.pristine / rel
            if source.is_file():
                shutil.copyfile(source, self.work / rel)
                self.index.refresh(rel)

    def findings(
        self,
        plan_box: Toolbox,
        rel: str,
        text: str | None,
        *,
        scope: str = "file",
        tools: tuple[str, ...] = (),
    ) -> truth.Findings:
        """Return what the chain finds in a file with this text (None: as it is on disk), run on the file in the work copy."""
        path = self.work / rel
        original = path.read_text(encoding="utf-8") if path.is_file() else None
        if text is not None:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")
        try:
            plan = plan_box.gate.plan
            # the harness gate is built with a plan
            assert plan is not None  # nosec B101
            if tools:
                total: truth.Findings = Counter()
                for tool in tools:
                    total.update(
                        truth.run_tool(
                            plan, tool, rel, self.python, self.scratch, scope=scope
                        )
                    )
                return total
            return truth.run_chain(plan, rel, self.python, self.scratch, scope=scope)
        finally:
            if text is not None:
                if original is None:
                    path.unlink(missing_ok=True)
                else:
                    path.write_text(original, encoding="utf-8")

    def baseline_of(
        self,
        box: Toolbox,
        rel: str,
        *,
        scope: str = "file",
        tools: tuple[str, ...] = (),
    ) -> truth.Findings:
        """Return what the chain finds in the original file (kept: it does not change)."""
        key = (rel, scope + ",".join(tools))
        if key not in self.baseline:
            self.baseline[key] = self.findings(box, rel, None, scope=scope, tools=tools)
        return self.baseline[key]

    def apply(self, mutation: Mutation, project: str) -> Outcome:
        """Apply a mutation through the toolbox and classify the result."""
        outcome = Outcome(
            project,
            self.profile,
            mutation.kind,
            mutation.rel,
            mutation.description,
            mutation.scope,
            mutation.defect,
        )
        box, seen = self.toolbox()
        started = time.monotonic()
        refused = ""
        try:
            mutation.run(box)
        except ToolError as error:
            refused = str(error)
        # a crash of a tool is a result of the run, not of the harness
        except Exception as error:  # noqa: BLE001  # pylint: disable=W0718
            outcome.skipped = f"{type(error).__name__}: {error}"
            self.restore({s[0] for s in seen} | {mutation.rel})
            return outcome
        outcome.gate_seconds = time.monotonic() - started
        last: dict[str, tuple[str, str, Verdict]] = {
            rel: (before, after, verdict) for rel, before, after, verdict in seen
        }
        blocked = [(rel, v) for rel, (_b, _a, v) in last.items() if v.blocked]
        if not last:
            outcome.skipped = refused[:200] or "no file was checked"
            return outcome
        if blocked and any(
            blocked[0][1].blocked.startswith(prefix) for prefix in NOT_THE_CHAIN
        ):
            outcome.skipped = blocked[0][1].blocked[:200]
            self.restore(set(last) | {mutation.rel})
            return outcome
        outcome.gate_blocked = bool(blocked) or bool(refused and not seen)
        outcome.gate_reason = (blocked[0][1].blocked if blocked else refused)[:300]
        outcome.gate_rules = sorted(
            {f"{f.source}:{f.code}" for _r, v in blocked for f in v.findings}
        )
        outcome.conflict = "; ".join(c for _r, v in blocked for c in v.conflicts) or (
            "Conflict between tools"
            if "Conflict between tools" in outcome.gate_reason
            else ""
        )
        try:
            self._compare(box, mutation, last, outcome)
        finally:
            self.restore(set(last) | {mutation.rel} | set(mutation.others))
        return outcome

    def _compare(
        self,
        box: Toolbox,
        mutation: Mutation,
        last: dict[str, tuple[str, str, Verdict]],
        outcome: Outcome,
    ) -> None:
        """Run the chain on what the gate worked out and classify."""
        paths = list(last)
        texts = {rel: v.text for rel, (_b, _a, v) in last.items()}
        submitted = {rel: v.submitted for rel, (_b, _a, v) in last.items()}
        new: truth.Findings = Counter()
        on_submitted: truth.Findings = Counter()
        self._warm(box, mutation, paths)
        written = {
            rel: (
                (self.work / rel).read_text(encoding="utf-8")
                if (self.work / rel).is_file()
                else None
            )
            for rel in paths
        }
        for (
            rel
        ) in (
            paths
        ):  # all candidate texts on disk together: a change over several files is consistent
            (self.work / rel).parent.mkdir(parents=True, exist_ok=True)
            (self.work / rel).write_text(texts[rel], encoding="utf-8")
        try:
            for rel in paths:
                new.update(
                    truth.new_findings(
                        self.findings(box, rel, None), self.baseline_of(box, rel)
                    )
                    if last[rel][0]
                    else self.findings(box, rel, None)
                )
            scope_new = self._scope_findings(box, mutation, paths)
        finally:
            for rel in paths:
                if written[rel] is None:
                    (self.work / rel).unlink(missing_ok=True)
                else:
                    (self.work / rel).write_text(written[rel] or "", encoding="utf-8")
        outcome.submitted_checked = any(submitted[rel] != texts[rel] for rel in paths)
        if outcome.submitted_checked:
            for rel in paths:
                if submitted[rel] != texts[rel]:
                    on_submitted.update(
                        truth.new_findings(
                            self.findings(box, rel, submitted[rel]),
                            self.baseline_of(box, rel),
                        )
                    )
        outcome.introduced = (
            {f"{t}:{c}": n for (t, c), n in sorted((new - on_submitted).items())}
            if outcome.submitted_checked
            else {}
        )
        outcome.truth_new = {f"{t}:{c}": n for (t, c), n in sorted(new.items())}
        outcome.truth_scope_new = {
            f"{t}:{c}": n for (t, c), n in sorted(scope_new.items())
        }
        outcome.submitted_new = {
            f"{t}:{c}": n for (t, c), n in sorted(on_submitted.items())
        }
        outcome.verdict = classify(outcome)
        if outcome.verdict == "agree_block":
            seen_tools = {rule.split(":")[0] for rule in outcome.gate_rules}
            outcome.missed_tools = sorted(
                {key.split(":")[0] for key in outcome.truth_new} - seen_tools
            )

    def _warm(self, box: Toolbox, mutation: Mutation, paths: list[str]) -> None:
        """Ask for every baseline the comparison needs while the files are still as they were (a baseline is kept: it must never be taken from a changed file)."""
        for rel in paths:
            self.baseline_of(box, rel)
        if mutation.scope == "dependents":
            for other in mutation.others:
                self.baseline_of(box, other, tools=("mypy", "pylint"))
        elif mutation.scope == "cross-file":
            for rel in [*paths, *mutation.others]:
                self.baseline_of(box, rel, scope="full", tools=("pylint",))

    def _scope_findings(
        self, box: Toolbox, mutation: Mutation, paths: list[str]
    ) -> truth.Findings:
        """Return what only a check of several files finds: callers that the change breaks, duplicated blocks, import cycles (pylint without its per-write exclusions, mypy on the callers)."""
        found: truth.Findings = Counter()
        if mutation.scope == "dependents":
            for other in mutation.others:
                tools = ("mypy", "pylint")
                found.update(
                    truth.new_findings(
                        self.findings(box, other, None, tools=tools),
                        self.baseline_of(box, other, tools=tools),
                    )
                )
        elif mutation.scope == "cross-file":
            for rel in [*paths, *mutation.others]:
                found.update(
                    truth.new_findings(
                        self.findings(box, rel, None, scope="full", tools=PYLINT),
                        self.baseline_of(box, rel, scope="full", tools=PYLINT),
                    )
                )
        return found


def classify(outcome: Outcome) -> str:
    """Return the class of an outcome (see the module text)."""
    if outcome.conflict or outcome.introduced:
        return "CONFLICT"
    if outcome.gate_blocked:
        return "agree_block" if outcome.truth_new else "FALSE_BLOCK"
    if outcome.truth_new:
        return "GAP"
    if outcome.truth_scope_new:
        return "GAP_SCOPE"
    return "agree_pass"
