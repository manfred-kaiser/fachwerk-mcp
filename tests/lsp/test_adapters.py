# Copyright 2026 The Fachwerk authors. Released under the MIT license.
"""Diagnostics of a language server as findings."""

from __future__ import annotations

from fachwerk_mcp.code.findings import Finding
from fachwerk_mcp.lsp import adapters
from fachwerk_mcp.lsp.models import Diagnostic, Position, Range


def diagnostic(
    line: int, code: str, message: str, severity: str = "error", source: str = ""
) -> Diagnostic:
    return Diagnostic(
        Range(Position(line, 3), Position(line, 5)),
        severity,
        code,
        message,
        source,
        (),
    )


def test_diagnostics_become_findings_with_one_based_places_and_short_text() -> None:
    long_message = "word " * 200
    found = adapters.to_findings(
        [
            diagnostic(
                4, "F401", "unused import\ninfo: detail line", "warning", "Ruff"
            ),
            diagnostic(5, "", long_message),
        ],
        "ruff",
    )
    assert found[0] == Finding(4, "F401", "unused import", "lint", 3, "Ruff", "warning")
    assert found[1].code == "ruff", "without a code the source names the finding"
    assert len(found[1].text) <= adapters.MESSAGE_LIMIT
    assert found[1].text.endswith("word...")
    assert "  " not in found[1].text
