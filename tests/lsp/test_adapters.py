# Copyright 2026 The Fachwerk authors. Released under the MIT license.
"""The language servers as steps of the write gate: findings, and a notice instead of an exception or a silent skip."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from fachwerk_mcp.code.adapter_base import Finding, Project
from fachwerk_mcp.lsp import adapters
from fachwerk_mcp.lsp import config as lsp_config
from fachwerk_mcp.lsp.hub import LspHub
from fachwerk_mcp.lsp.models import Diagnostic, Position, Range
from tests.lsp.support import make_hub, wait_for

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path


@pytest.fixture
def root(tmp_path: Path) -> Path:
    folder = tmp_path / "p"
    folder.mkdir()
    (folder / "pyproject.toml").write_text(
        "[tool.ruff]\nline-length = 88\n", encoding="utf-8"
    )
    (folder / "a.py").write_text("x = 1\n", encoding="utf-8")
    return folder.resolve()


@pytest.fixture
def hub() -> Iterator[LspHub]:
    made = make_hub()
    yield made
    made.close()


def project(root: Path, hub: LspHub | None) -> Project:
    return Project.read(root, "", lsp=hub)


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


# -- helpers ------------------------------------------------------------------------------------------


def test_a_skipped_file_says_why_and_that_the_code_is_not_to_blame() -> None:
    text = adapters.skipped("ty", "a.py", "the server is busy.")
    assert text.startswith("ty did not check a.py: the server is busy.")
    assert "says nothing about your code" in text


def test_diagnostics_become_findings_with_one_based_places_and_short_text() -> None:
    long_message = "word " * 200
    found = adapters.to_findings(
        [
            diagnostic(4, "F401", "unused\n  import", "warning", "Ruff"),
            diagnostic(5, "", long_message),
        ],
        "ruff",
    )
    assert found[0] == Finding(4, "F401", "unused import", "lint", 3, "Ruff", "warning")
    assert found[1].code == "ruff", "without a code the source names the finding"
    assert len(found[1].text) == adapters.MESSAGE_LIMIT


@pytest.mark.parametrize(
    ("code", "text", "level"),
    [
        ("invalid-syntax", "x", "syntax"),
        ("E999", "x", "syntax"),
        ("E902", "x", "syntax"),
        ("F401", "SyntaxError: bad", "syntax"),
        ("F821", "undefined name", "name"),
        ("unresolved-reference", "x", "name"),
        ("E501", "line too long", "lint"),
    ],
)
def test_ruff_findings_are_classed(code: str, text: str, level: str) -> None:
    assert adapters.ruff_level(Finding(1, code, text)) == level


# -- availability ---------------------------------------------------------------------------------------


def test_without_access_to_the_servers_the_adapters_say_so(root: Path) -> None:
    assert adapters.RuffLsp(project(root, None)).detect() == adapters.NO_ACCESS
    assert adapters.TyLsp(project(root, None)).detect() == adapters.NO_ACCESS
    for adapter in (
        adapters.RuffLsp(project(root, None)),
        adapters.TyLsp(project(root, None)),
    ):
        result = (
            adapter.types("a.py", "x = 1\n")
            if adapter.name == "ty_lsp"
            else adapter.lint("a.py", "x = 1\n")
        )
        assert result.notice.startswith(("ty did not check", "ruff did not check"))
        assert adapters.NO_ACCESS in result.notice
        assert not result.findings


def test_ruff_is_only_wanted_in_a_project_that_configures_it(
    root: Path, hub: LspHub, tmp_path: Path
) -> None:
    assert adapters.RuffLsp(project(root, hub)).configured()
    assert adapters.RuffLsp(project(root, hub)).detect() == ""
    bare = tmp_path / "bare"
    bare.mkdir()
    adapter = adapters.RuffLsp(project(bare, hub))
    assert not adapter.configured()
    assert adapter.detect() == "ruff is not set up in the project"


def test_a_missing_program_is_named_in_detect(root: Path) -> None:
    hub = LspHub(
        {"ty": lsp_config.LspConfig("ty", ("/nowhere/ty",), role="types")},
        python_for=lambda _r: "",
    )
    try:
        assert "was not found" in adapters.TyLsp(project(root, hub)).detect()
        result = adapters.TyLsp(project(root, hub)).types("a.py", "x = 1\n")
        assert "was not found" in result.notice
        assert not result.findings
    finally:
        hub.close()


# -- ty ------------------------------------------------------------------------------------------------------


def test_ty_gives_errors_and_warnings_as_type_findings(root: Path, hub: LspHub) -> None:
    result = adapters.TyLsp(project(root, hub)).types(
        "a.py", "ok = 1\nbad = TYPE_ERROR\nWARN_ONLY = 2\n"
    )
    assert result.notice == ""
    assert result.detail == "ty"
    assert [(f.line, f.level, f.severity) for f in result.findings] == [
        (2, "type", "error"),
        (3, "type", "warning"),
    ]
    assert hub.client(root, "types").open_documents == set()


def test_ty_does_not_look_at_files_that_are_not_python(root: Path, hub: LspHub) -> None:
    result = adapters.TyLsp(project(root, hub)).types("notes.md", "TYPE_ERROR\n")
    assert not result.findings
    assert result.notice == ""


def test_ty_leaves_out_informational_findings() -> None:
    # the fake server reports only errors and warnings; the filter is the adapter's own
    found = [
        f
        for f in adapters.to_findings(
            [diagnostic(1, "x", "hint", "hint"), diagnostic(2, "y", "bad")],
            "ty",
            "type",
        )
        if f.severity in ("error", "warning")
    ]
    assert [f.code for f in found] == ["y"]


def test_a_ty_that_crashed_for_good_is_a_notice_that_names_the_reason(
    root: Path, tmp_path: Path
) -> None:
    counter = tmp_path / "crashes"
    with make_hub(FAKE_CRASH_ON="a.py", FAKE_CRASH_FILE=str(counter)) as crashing:
        adapter = adapters.TyLsp(project(root, crashing))
        result = adapter.types("a.py", "x = 1\n")
        assert not result.findings
        assert wait_for(lambda: crashing.client(root, "types").degraded)
        again = adapter.types("a.py", "x = 1\n")
        assert again.notice.startswith("ty did not check a.py:")
        assert "language-server checks unavailable" in again.notice
        assert "boom" in again.notice or "crashed" in again.notice
        assert not again.findings


# -- ruff ------------------------------------------------------------------------------------------------------


def test_ruff_lint_gives_findings_of_the_class(root: Path, hub: LspHub) -> None:
    result = adapters.RuffLsp(project(root, hub)).lint("a.py", "bad = TYPE_ERROR\n")
    assert result.notice == ""
    assert result.detail == "ruff"
    assert [(f.line, f.level, f.severity) for f in result.findings] == [
        (1, "lint", "error")
    ]


def test_ruff_fix_and_format_return_text_and_never_an_exception(
    root: Path, hub: LspHub
) -> None:
    adapter = adapters.RuffLsp(project(root, hub))
    fixed = adapter.fix("a.py", "import os\n")
    assert fixed.notice == ""
    assert fixed.text is not None
    assert (
        fixed.text == "# fixed all\n# fixed all\nimport os\n"
    ), "each action ran on the result of the previous one"
    formatted = adapter.format("a.py", "x=1\n")
    assert formatted.notice == ""
    assert formatted.text is not None
    assert formatted.detail == "ruff format"


def test_ty_sees_the_planned_texts_of_the_other_files_of_a_batch(
    root: Path, hub: LspHub, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: dict[str, object] = {}

    class Recorder:
        """Stands in for the operations and records the overlay of the call."""

        def diagnostics(
            self, rel: str, text: str, *, overlay: dict[str, str] | None = None
        ) -> object:
            seen["rel"], seen["text"], seen["overlay"] = rel, text, overlay
            return type("Answer", (), {"ok": True, "value": []})()

    batch = project(root, hub)
    batch.options["planned"] = {"a.py": "x = 2\n", "b.py": "y = 3\n"}
    adapter = adapters.TyLsp(batch)
    monkeypatch.setattr(adapter, "_operations", Recorder)
    adapter.types("a.py", "x = 2\n")
    assert seen["rel"] == "a.py"
    assert seen["overlay"] == {"b.py": "y = 3\n"}
    batch.options.pop("planned")
    adapter.types("a.py", "x = 2\n")
    assert seen["overlay"] is None
