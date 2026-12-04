# Copyright 2026 The Fachwerk authors. Released under the MIT license.
"""Diagnostics of a language server as findings (`Finding`), for the tool `code_lsp_diagnostics`."""

from __future__ import annotations

from typing import TYPE_CHECKING

from fachwerk_mcp.code.findings import Finding, short_message

if TYPE_CHECKING:
    from fachwerk_mcp.lsp.models import Diagnostic

MESSAGE_LIMIT = 300


def to_findings(
    items: list[Diagnostic], source: str, level: str = "lint"
) -> list[Finding]:
    """Turn diagnostics into findings (lines and columns from 1)."""
    return [
        Finding(
            item.range.start.line,
            item.code or source,
            short_message(item.message, MESSAGE_LIMIT),
            level,
            item.range.start.column,
            item.source or source,
            item.severity,
        )
        for item in items
    ]
