# Copyright 2026 The Fachwerk authors. Released under the MIT license.
"""The write gate with the language server `ty`: types in strict mode, only new errors block, and a server that is out is said so in the report, never a silent pass.

Most tests use the scripted fake server (`tests/fixtures/fake_ty_server.py`: a line with `TYPE_ERROR` is an error). The tests with the real `ty` skip when it is
missing; run them in a memory-limited scope: `systemd-run --user --scope -p MemoryMax=3G -p MemorySwapMax=0 pytest tests/code/test_gate_lsp.py`.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from fachwerk_mcp.code.gate import CodeGate
from fachwerk_mcp.lsp import config as lsp_config
from tests.code.gate_support import seed
from tests.lsp.support import make_hub, missing_server_hub
from tests.lsp.support import real_hub as start_real_hub

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path

    from fachwerk_mcp.lsp.hub import LspHub

HAVE_TY = lsp_config.bundled("ty") is not None
needs_ty = pytest.mark.skipif(
    not HAVE_TY, reason="ty is not installed next to the interpreter or on PATH"
)
CLEAN = "x = 1\ny = 2\n"
OLD_ERROR = 'x = "TYPE_ERROR"\ny = 2\n'


@pytest.fixture
def root(tmp_path: Path) -> Path:
    folder = tmp_path / "proj"
    folder.mkdir()
    (folder / "pyproject.toml").write_text(
        '[project]\nname = "demo"\n', encoding="utf-8"
    )
    return folder.resolve()


@pytest.fixture
def hubs() -> Iterator[list[LspHub]]:
    made: list[LspHub] = []
    yield made
    for hub in made:
        hub.close()


def gate_over(
    root: Path, hub: LspHub | None, *steps: str, mode: str = "strict"
) -> CodeGate:
    gate = CodeGate.from_config(root, "", None, hub)
    gate.mode = mode
    by_name = {a.name: a for a in gate.adapters}
    gate.adapters = [by_name[name] for name in steps]
    return gate


# -- the fake server -------------------------------------------------------------------------------------


def test_a_new_type_error_stops_the_write_in_strict_mode(
    root: Path, hubs: list[LspHub]
) -> None:
    hubs.append(make_hub())
    gate = gate_over(root, hubs[0], "ty_lsp", "ast_check")
    verdict = gate.check("a.py", CLEAN, 'x = 1\ny = "TYPE_ERROR"\n')
    assert "Nothing was written (mode strict)" in verdict.blocked
    assert "a.py:2" in verdict.blocked
    assert gate.check("a.py", CLEAN, "x = 1\ny = 3\n").blocked == ""


def test_an_error_the_old_text_had_is_counted_and_does_not_block(
    root: Path, hubs: list[LspHub]
) -> None:
    hubs.append(make_hub())
    gate = gate_over(root, hubs[0], "ty_lsp", "ast_check")
    verdict = gate.check(
        "a.py", OLD_ERROR, OLD_ERROR.replace("TYPE_ERROR", "TYPE_ERROR  # note")
    )
    assert verdict.blocked == ""
    assert verdict.known_types == 1
    assert verdict.findings == []
    assert "1 type errors on the changed lines existed before" in verdict.report()


def test_in_normal_mode_a_type_error_is_reported_and_does_not_block(
    root: Path, hubs: list[LspHub]
) -> None:
    hubs.append(make_hub())
    gate = gate_over(root, hubs[0], "ty_lsp", "ast_check", mode="normal")
    verdict = gate.check("a.py", CLEAN, 'x = 1\ny = "TYPE_ERROR"\n')
    assert verdict.blocked == ""
    assert len(verdict.findings) == 1
    assert "types: 1 open (ty)" in verdict.report()
    assert "language-server" not in verdict.report()


# -- the server is out ------------------------------------------------------------------------------------


def test_a_server_that_keeps_crashing_is_a_notice_in_every_report_and_no_exception(
    root: Path, hubs: list[LspHub]
) -> None:
    hubs.append(make_hub(FAKE_CRASH_ON="crash.py"))
    gate = gate_over(root, hubs[0], "ty_lsp", "ast_check")
    seed(root, {"crash.py": CLEAN})
    reports = []
    for after in ("x = 1\ny = 3\n", "x = 1\ny = 4\n", "x = 1\ny = 5\n"):
        before = (root / "crash.py").read_text(encoding="utf-8")
        verdict = gate.check("crash.py", before, after)
        assert verdict.blocked == "", "an unanswered check blocks nothing"
        assert "types-skipped" in verdict.ran
        reports.append(verdict.report())
        (root / "crash.py").write_text(after, encoding="utf-8")
    for report in reports:
        assert "language-server checks unavailable" in report
        assert "types of the language server: not checked" in report
    assert hubs[0].operations(root, "types").client.degraded


def test_the_other_checks_go_on_while_the_server_is_out(
    root: Path, hubs: list[LspHub]
) -> None:
    hubs.append(make_hub(FAKE_CRASH_ON="crash.py"))
    gate = gate_over(root, hubs[0], "ty_lsp", "ast_check")
    undefined = "def quiet() -> int:\n    return undefined_name_here\n"
    verdict = gate.check("crash.py", "", undefined)
    assert (
        "would make the run fail" in verdict.blocked
    ), "the built-in checks still hold the line"


def test_a_server_that_is_not_installed_is_said_so_with_the_reason(
    root: Path, hubs: list[LspHub]
) -> None:
    hubs.append(missing_server_hub())
    gate = gate_over(root, hubs[0], "ty_lsp", "ast_check")
    verdict = gate.check("a.py", "", CLEAN)
    assert verdict.blocked == ""
    assert (
        "language-server checks unavailable: ty the program `ty-for-the-test` was not found"
        in verdict.report()
    )


def test_a_gate_without_any_language_server_access_says_so(root: Path) -> None:
    gate = gate_over(root, None, "ty_lsp", "ast_check")
    assert (
        "language-server checks unavailable: no language-server access"
        in gate.check("a.py", "", CLEAN).report()
    )


# -- the real ty ------------------------------------------------------------------------------------------


@pytest.fixture
def real_hub(hubs: list[LspHub]) -> LspHub:
    hub = start_real_hub()
    hubs.append(hub)
    return hub


@needs_ty
def test_the_real_ty_blocks_a_new_error_and_lets_an_old_one_pass(
    root: Path, real_hub: LspHub
) -> None:
    gate = gate_over(root, real_hub, "ty_lsp", "ast_check")
    clean = "def f(x: int) -> int:\n    return x\n"
    bad = clean + '\n\ndef g() -> int:\n    return "a"\n'
    verdict = gate.check("a.py", clean, bad)
    assert "Nothing was written (mode strict)" in verdict.blocked
    assert "a.py:6" in verdict.blocked
    seed(root, {"a.py": bad})
    again = gate.check("a.py", bad, bad.replace('return "a"', 'return "a"  # old'))
    assert again.blocked == ""
    assert again.known_types == 1
    assert "language-server" not in again.report()
    assert "types" in again.ran
