# Copyright 2026 The Fachwerk authors. Released under the MIT license.
"""The conformance harness on the small synthetic fixture project (the size that belongs in the normal suite); `python -m tests.conformance` runs it on real projects."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from fachwerk_mcp.code import workers
from tests.conformance import __main__ as harness
from tests.conformance import differential

if TYPE_CHECKING:
    from collections.abc import Iterator

FIXTURE = Path(__file__).resolve().parent.parent / "fixtures" / "conformance_project"
pytestmark = pytest.mark.skipif(
    any(
        importlib.util.find_spec(tool) is None
        for tool in ("bandit", "flake8", "flake8p", "pylint", "mypy", "black")
    ),
    reason="the whole chain is needed for the harness",
)


@pytest.fixture(autouse=True)
def _fresh_worker() -> Iterator[None]:
    yield
    workers.close_shared()


@pytest.mark.parametrize("profile", ["recommended", "project"])
def test_the_gate_agrees_with_the_chain_on_the_fixture(
    profile: str, tmp_path: Path
) -> None:
    outcomes = harness.run_project(
        "fixture", FIXTURE, profile, 5, 1, tmp_path, sys.executable
    )
    judged = [o for o in outcomes if not o.skipped]
    assert len(judged) >= 4, [o.skipped for o in outcomes]
    wrong = [
        (o.verdict, o.kind, o.gate_reason[:80])
        for o in judged
        if o.verdict not in {"agree_block", "agree_pass"}
    ]
    assert wrong == []


def test_the_classes_are_told_apart() -> None:
    base = differential.Outcome(
        "p", "recommended", "k", "a.py", "", "file", defect=False
    )
    assert differential.classify(base) == "agree_pass"
    base.truth_new = {"ruff:E1": 1}
    assert differential.classify(base) == "GAP"
    base.gate_blocked = True
    assert differential.classify(base) == "agree_block"
    base.truth_new = {}
    assert differential.classify(base) == "FALSE_BLOCK"
    base.truth_scope_new = {"pylint:R0801": 1}
    base.gate_blocked = False
    assert differential.classify(base) == "GAP_SCOPE"
    base.conflict = "black vs flake8"
    assert differential.classify(base) == "CONFLICT"
