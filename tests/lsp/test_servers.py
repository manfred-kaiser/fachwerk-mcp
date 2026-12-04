# Copyright 2026 The Fachwerk authors. Released under the MIT license.
"""The real `ty` and `ruff` as language servers, on a tiny project (skipped when a program is missing)."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

import pytest

from fachwerk_mcp.lsp import config, policy, process
from tests.lsp.support import ty_program

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path

CLIENT_CAPABILITIES = {
    "textDocument": {"diagnostic": {"dynamicRegistration": True}},
    "workspace": {"configuration": True},
}


def start(name: str, root: Path) -> process.LspProcess:
    program = ty_program() if name == "ty" else None
    server = config.project_server(program) if program else config.bundled(name)
    if server is None:
        pytest.skip(f"{name} is not installed next to the interpreter or on PATH")
    proc = process.LspProcess(
        server.command, root, extra_env=server.env, settings=server.settings
    )
    proc.start()
    return proc


def initialize(proc: process.LspProcess, root: Path) -> dict[str, Any]:
    result: Any = proc.request(
        "initialize",
        {
            "processId": None,
            "rootUri": policy.path_to_uri(str(root)),
            "capabilities": CLIENT_CAPABILITIES,
        },
        timeout=30,
    )
    proc.notify("initialized", {})
    return dict(result["capabilities"])


@pytest.fixture
def project(tmp_path: Path) -> Path:
    (tmp_path / "a.py").write_text('x: int = "a"\n', encoding="utf-8")
    return tmp_path


@pytest.fixture
def ty_server(project: Path) -> Iterator[process.LspProcess]:
    proc = start("ty", project)
    yield proc
    proc.stop(grace=1)


def test_ty_registers_pull_diagnostics_dynamically(
    ty_server: process.LspProcess, project: Path
) -> None:
    capabilities = initialize(ty_server, project)
    assert "diagnosticProvider" not in capabilities
    assert ty_server.wait_for_registration("textDocument/diagnostic", timeout=15)
    uri = policy.path_to_uri(str(project / "a.py"))
    ty_server.notify(
        "textDocument/didOpen",
        {
            "textDocument": {
                "uri": uri,
                "languageId": "python",
                "version": 1,
                "text": (project / "a.py").read_text(encoding="utf-8"),
            },
        },
    )
    report: Any = ty_server.request(
        "textDocument/diagnostic", {"textDocument": {"uri": uri}}, timeout=15
    )
    assert [d["code"] for d in report["items"]] == ["invalid-assignment"]


def test_ty_accepts_changed_files_notifications(
    ty_server: process.LspProcess, project: Path
) -> None:
    initialize(ty_server, project)
    ty_server.notify_watched_files([(policy.path_to_uri(str(project / "a.py")), 2)])
    assert ty_server.request("shutdown", timeout=10) is None


def test_ruff_serves_lint_and_format(tmp_path: Path) -> None:
    proc = start("ruff", tmp_path)
    try:
        capabilities = initialize(proc, tmp_path)
        assert capabilities["documentFormattingProvider"]
        assert "diagnosticProvider" in capabilities
        assert capabilities["codeActionProvider"]
    finally:
        proc.stop(grace=1)
