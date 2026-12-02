# Copyright 2026 The Fachwerk authors. Released under the MIT license.
# ruff: noqa: ARG002 - the methods of an adapter have fixed signatures
# pylint: disable=unused-argument
"""Helpers for the tests of the write gate: scripted adapters that answer from the text they are given, and a gate built from them."""

from __future__ import annotations

import importlib.util
from typing import TYPE_CHECKING

import pytest

from fachwerk_mcp.code.adapter_base import Adapter, Project, StepResult
from fachwerk_mcp.code.gate import CodeGate

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from fachwerk_mcp.code.adapter_base import Finding

#: the tests that run the real bandit, flake8 and pylint need them in the environment
NEEDS_CHAIN = pytest.mark.skipif(
    any(
        importlib.util.find_spec(tool) is None
        for tool in ("bandit", "flake8", "pylint")
    ),
    reason="bandit, flake8 and pylint are needed for these tests",
)


class Scripted(Adapter):
    """An adapter with the given roles; each role answers with what `answers[role]` makes of the text (a function from text to a `StepResult`), else with nothing."""

    name = "scripted"

    def __init__(
        self,
        project: Project,
        roles: tuple[str, ...],
        answers: dict[str, Callable[[str], StepResult]],
        name: str = "scripted",
    ) -> None:
        """Take the roles and the answers; `calls` remembers what was asked."""
        super().__init__(project)
        self.roles = roles
        self.answers = answers
        self.name = name
        self.calls: list[tuple[str, str]] = []

    def _answer(self, role: str, text: str) -> StepResult:
        self.calls.append((role, text))
        answer = self.answers.get(role)
        return answer(text) if answer else StepResult()

    def lint(self, rel: str, text: str) -> StepResult:
        """Answer the lint role."""
        return self._answer("lint", text)

    def types(self, rel: str, text: str) -> StepResult:
        """Answer the types role."""
        return self._answer("types", text)

    def fix(self, rel: str, text: str) -> StepResult:
        """Answer the fix role."""
        return self._answer("fix", text)

    def format(self, rel: str, text: str) -> StepResult:
        """Answer the format role."""
        return self._answer("format", text)

    def check(
        self,
        rels: list[str],
        shadow: dict[str, str] | None = None,
    ) -> StepResult:
        """Answer the check role with the text of the first file: the shadow text when there is one, else the file on disk."""
        text = (shadow or {}).get(rels[0])
        if text is None:  # the file as it is on disk, as a real checker reads it
            path = self.project.root / rels[0]
            text = path.read_text(encoding="utf-8") if path.is_file() else ""
        self.calls.append(("check", text))
        answer = self.answers.get("check")
        return answer(text) if answer else StepResult()


def by_text(table: dict[str, list[Finding]]) -> Callable[[str], StepResult]:
    """Return an answer that gives the findings listed for the text (none for any other text)."""
    return lambda text: StepResult(findings=list(table.get(text, [])))


def contains(marker: str, finding: Finding) -> Callable[[str], StepResult]:
    """Return an answer that gives `finding` for every text that contains `marker`."""
    return lambda text: StepResult(findings=[finding] if marker in text else [])


def make_gate(
    root: Path,
    *adapters: Scripted | Adapter,
    mode: str = "normal",
) -> CodeGate:
    """Return a gate over `root` that uses exactly the given adapters (in this order)."""
    project = Project(root, "", {})
    gate = CodeGate(project, mode=mode, steps=[])
    gate.adapters = list(adapters)
    return gate


def scripted(
    root: Path,
    roles: tuple[str, ...],
    answers: dict[str, Callable[[str], StepResult]],
    name: str = "scripted",
) -> Scripted:
    """Return a scripted adapter for a project folder."""
    return Scripted(Project(root, "", {}), roles, answers, name)


def seed(root: Path, files: dict[str, str]) -> None:
    """Write the old state of files to disk (a checker that reads the file as it was before reads this)."""
    for rel, text in files.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
