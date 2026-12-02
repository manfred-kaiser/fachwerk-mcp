# Copyright 2026 The Fachwerk authors. Released under the MIT license.
"""The client and the operations against the real `ty` and `ruff` (skipped when a program is missing).

The projects are tiny. Run the suite in a memory-limited scope (`systemd-run --user --scope -p MemoryMax=3G -p MemorySwapMax=0 pytest ...`) as the language
servers are real processes.
"""

from __future__ import annotations

import os
import shutil
import signal
import sys
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from fachwerk_mcp.lsp import config as lsp_config
from fachwerk_mcp.lsp.freshness import DiskChanges
from tests.lsp.support import git, real_hub, wait_for

if TYPE_CHECKING:
    from collections.abc import Iterator

    from fachwerk_mcp.lsp.hub import LspHub
    from fachwerk_mcp.lsp.models import Diagnostic

HAVE_TY = lsp_config.bundled("ty") is not None
HAVE_RUFF = lsp_config.bundled("ruff") is not None
needs_ty = pytest.mark.skipif(
    not HAVE_TY, reason="ty is not installed next to the interpreter or on PATH"
)
needs_ruff = pytest.mark.skipif(
    not HAVE_RUFF, reason="ruff is not installed next to the interpreter or on PATH"
)


@pytest.fixture
def hub() -> Iterator[LspHub]:
    made = real_hub()
    yield made
    made.close()


def write(root: Path, rel: str, text: str) -> None:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def codes(answer_value: list[Diagnostic]) -> list[str]:
    """Return the codes of errors and warnings; the unresolved-import rule is named differently by different ty versions."""
    found = [d.code for d in answer_value if d.severity in ("error", "warning")]
    return [
        "unresolved-import" if code == "import-not-found" else code for code in found
    ]


@pytest.fixture
def project(tmp_path: Path) -> Path:
    root = tmp_path / "project"
    write(root, "a.py", "def f(x: int) -> int:\n    return x\n")
    write(root, "b.py", "from a import f\n\nvalue: int = f(1)\n")
    return root.resolve()


# -- ty: freshness ----------------------------------------------------------------------------------------


@needs_ty
def test_ty_pulls_diagnostics_through_a_dynamic_registration(
    hub: LspHub, project: Path
) -> None:
    ops = hub.operations(project, "types")
    answer = ops.diagnostics("b.py", "x: int = 'text'\n")
    assert codes(answer.value) == ["invalid-assignment"]
    assert "diagnosticProvider" not in ops.client.capabilities
    assert ops.client.process is not None
    assert "textDocument/diagnostic" in ops.client.process.registered_methods()
    assert ops.client.codec.encoding == "utf-8"
    assert ops.client.open_documents == set(), "the candidate is closed again"


@needs_ty
def test_a_signature_changed_on_disk_is_seen_by_the_next_check_of_its_caller(
    hub: LspHub, project: Path
) -> None:
    ops = hub.operations(project, "types")
    assert codes(ops.diagnostics("b.py").value) == []
    write(
        project, "a.py", "def f(x: int, y: int) -> int:\n    return x + y\n"
    )  # an editor, `git checkout`, another tool
    after = codes(ops.diagnostics("b.py").value)
    assert after == ["missing-argument"]
    # the answer equals the one of a server that starts fresh
    with real_hub() as fresh:
        assert (
            codes(fresh.operations(project, "types").diagnostics("b.py").value) == after
        )


@needs_ty
def test_without_the_notification_ty_answers_for_a_project_that_no_longer_exists(
    hub: LspHub, project: Path
) -> None:
    """The reason for the whole freshness machinery (measured: 30 of 41 files differed after a checkout)."""
    ops = hub.operations(project, "types")
    assert codes(ops.diagnostics("b.py").value) == []
    write(project, "a.py", "def f(x: int, y: int) -> int:\n    return x + y\n")
    ops.client.watcher.scan = DiskChanges  # type: ignore[method-assign]
    assert (
        codes(ops.diagnostics("b.py").value) == []
    ), "stale: the server was never told"


@needs_ty
def test_a_new_and_a_deleted_module_change_how_imports_resolve(
    hub: LspHub, project: Path
) -> None:
    ops = hub.operations(project, "types")
    write(project, "c.py", "from late import g\n")
    assert codes(ops.diagnostics("c.py").value) == ["unresolved-import"]
    write(project, "late.py", "def g() -> int:\n    return 1\n")
    assert codes(ops.diagnostics("c.py").value) == []
    (project / "late.py").unlink()
    assert codes(ops.diagnostics("c.py").value) == ["unresolved-import"]


@needs_ty
def test_a_candidate_for_one_file_is_seen_when_another_file_is_checked(
    hub: LspHub, project: Path
) -> None:
    ops = hub.operations(project, "types")
    candidate = "def f(x: int, y: int) -> int:\n    return x + y\n"
    answer = ops.diagnostics("b.py", overlay={"a.py": candidate})
    assert codes(answer.value) == ["missing-argument"]
    assert (project / "a.py").read_text(encoding="utf-8").startswith("def f(x: int) ")
    assert (
        codes(ops.diagnostics("b.py").value) == []
    ), "the overlay was closed with the check"


@needs_ty
def test_a_changed_ty_configuration_restarts_ty_and_changes_the_answer(
    hub: LspHub, project: Path
) -> None:
    ops = hub.operations(project, "types")
    text = "x: int = 'text'\n"
    assert codes(ops.diagnostics("b.py", text).value) == ["invalid-assignment"]
    first = ops.client.process
    write(project, "ty.toml", '[rules]\ninvalid-assignment = "ignore"\n')
    assert codes(ops.diagnostics("b.py", text).value) == []
    assert ops.client.process is not first
    assert "ty.toml" in ops.client.last_restart_reason


@needs_ty
def test_a_changed_pyproject_restarts_ty(hub: LspHub, project: Path) -> None:
    write(project, "pyproject.toml", '[project]\nname = "demo"\n')
    ops = hub.operations(project, "types")
    text = "x: int = 'text'\n"
    assert codes(ops.diagnostics("b.py", text).value) == ["invalid-assignment"]
    first = ops.client.process
    write(
        project,
        "pyproject.toml",
        '[project]\nname = "demo"\n\n[tool.ty.rules]\ninvalid-assignment = "ignore"\n',
    )
    assert codes(ops.diagnostics("b.py", text).value) == []
    assert ops.client.process is not first


@needs_ty
def test_the_virtual_environment_of_the_project_is_the_one_ty_uses(
    tmp_path: Path, project: Path
) -> None:
    venv = tmp_path / "venv"
    version = f"{sys.version_info.major}.{sys.version_info.minor}"
    (venv / "bin").mkdir(parents=True)
    (venv / "bin" / "python").symlink_to(sys.executable)
    (venv / "pyvenv.cfg").write_text(
        f"home = {Path(sys.executable).parent}\nversion = {version}.0\n",
        encoding="utf-8",
    )
    package = venv / "lib" / f"python{version}" / "site-packages" / "thirdparty"
    package.mkdir(parents=True)
    (package / "__init__.py").write_text(
        "def helper() -> int:\n    return 1\n", encoding="utf-8"
    )
    write(project, "uses.py", "import thirdparty\n\nvalue: int = thirdparty.helper()\n")
    with real_hub() as bare:
        assert "unresolved-import" in codes(
            bare.operations(project, "types").diagnostics("uses.py").value
        )
    with real_hub(lambda _root: str(venv / "bin" / "python")) as equipped:
        ops = equipped.operations(project, "types")
        assert codes(ops.diagnostics("uses.py").value) == []
        assert ops.client.process is not None
        assert ops.client.status()["python"] == str(venv / "bin" / "python")


# -- ty: operations ------------------------------------------------------------------------------------------


NON_ASCII = 'äb = "é€😀"; value = f(2)\n'


@needs_ty
def test_positions_after_non_ascii_text_are_right_with_the_encoding_ty_chose(
    hub: LspHub, project: Path
) -> None:
    write(project, "u.py", "from a import f\n\n" + NON_ASCII)
    ops = hub.operations(project, "types")
    column = NON_ASCII.index("f(2)") + 1
    definition = ops.definition("u.py", 3, column).value
    assert [(loc.path, loc.line) for loc in definition] == [("a.py", 1)]
    hover = ops.hover("u.py", 3, column).value
    assert hover is not None
    assert "def f(x: int) -> int" in hover.text
    assert hover.range is not None
    assert hover.range.start.column == column, "the range comes back in characters"
    references = ops.references("u.py", 3, column).value
    assert ("u.py", 3, column) in [(r.path, r.line, r.column) for r in references]
    inlay = ops.inlay_hints("u.py").value
    assert any(h.kind == "parameter" and h.label.startswith("x") for h in inlay)


@needs_ty
def test_hierarchies_references_rename_and_moves_on_a_small_project(
    hub: LspHub, tmp_path: Path
) -> None:
    root = tmp_path / "hier"
    write(
        root,
        "shapes.py",
        "class Base:\n    def area(self) -> float:\n        return 0.0\n\n\nclass Square(Base):\n    def area(self) -> float:\n        return 1.0\n\n\nclass Round(Base):\n    pass\n",
    )
    write(
        root,
        "use.py",
        "from shapes import Base, Square\n\n\ndef total(item: Base) -> float:\n    return item.area() + Square().area()\n",
    )
    ops = hub.operations(root.resolve(), "types")
    implementations = ops.implementation("shapes.py", 1, 7).value
    assert {(i.path, i.line) for i in implementations} >= {
        ("shapes.py", 6),
        ("shapes.py", 11),
    }
    hierarchy = ops.type_hierarchy("shapes.py", 1, 7).value
    names = [s.name for s in hierarchy.subtypes]
    assert sorted(names) == ["Round", "Square"], "each subtype once"
    incoming = ops.call_hierarchy("shapes.py", 2, 9, "incoming").value
    assert any(e.item.name == "total" for e in incoming.calls)
    outgoing = ops.call_hierarchy("use.py", 4, 5, "outgoing").value
    assert {e.item.name for e in outgoing.calls} >= {"area", "Square"}
    signature = ops.signature_help("use.py", 5, 38).value
    assert signature is not None
    assert signature.signatures
    typing = "from shapes import Base\n\n\ndef total(item: Base) -> float:\n    return item.\n"
    members = ops.members("use.py", 5, 17, text=typing).value
    assert "area" in [m.label for m in members]
    assert [s.name for s in ops.workspace_symbols("Square").value] == ["Square"]
    rename = ops.rename("shapes.py", 6, 7, "Rect").value
    assert sorted(f.path for f in rename.files) == ["shapes.py", "use.py"]
    move = ops.will_rename_files([("shapes.py", "geometry.py")]).value
    assert [f.path for f in move.files] == ["use.py"]
    assert (root / "shapes.py").exists(), "nothing was applied"
    assert not (root / "geometry.py").exists()


@needs_ty
def test_ty_offers_no_ignore_actions_that_get_through(
    hub: LspHub, project: Path
) -> None:
    ops = hub.operations(project, "types")
    actions = ops.code_actions("b.py", "x: int = 'text'\n").value
    for action in actions:
        assert "ignore" not in action.title.lower()
        for edit in action.edit.files:
            assert all("ignore" not in e.new_text for e in edit.edits)


# -- ty: crashes ------------------------------------------------------------------------------------------------


@needs_ty
def test_a_killed_ty_is_started_again_and_a_second_kill_switches_the_checks_off(
    hub: LspHub, project: Path
) -> None:
    ops = hub.operations(project, "types")
    text = "x: int = 'text'\n"
    assert codes(ops.diagnostics("b.py", text).value) == ["invalid-assignment"]
    client = ops.client

    def kill() -> None:
        assert client.process is not None
        assert client.process.proc is not None
        os.killpg(client.process.proc.pid, signal.SIGKILL)

    kill()
    assert wait_for(lambda: client.crash_count == 1)
    assert codes(ops.diagnostics("b.py", text).value) == [
        "invalid-assignment"
    ], "restarted once"
    kill()
    assert wait_for(lambda: client.degraded)
    answer = ops.diagnostics("b.py", text)
    assert not answer.ok
    assert answer.degraded
    assert answer.unavailable.startswith("language-server checks unavailable")
    assert "crashed" in answer.unavailable
    assert ops.restart().ok
    assert codes(ops.diagnostics("b.py", text).value) == ["invalid-assignment"]


# -- worktrees ---------------------------------------------------------------------------------------------------


@needs_ty
def test_a_worktree_is_its_own_project_for_ty(
    hub: LspHub, project: Path, tmp_path: Path
) -> None:
    if shutil.which("git") is None:
        pytest.skip("git is not installed")
    git(project, "init", "-q", "-b", "main")
    git(project, "add", ".")
    git(project, "commit", "-q", "-m", "first")
    other = tmp_path / "linked"
    git(project, "worktree", "add", "-q", "-b", "feature", str(other))
    other = other.resolve()
    write(other, "a.py", "def f(x: int, y: int) -> int:\n    return x + y\n")
    main_ops, other_ops = hub.operations(project, "types"), hub.operations(
        other, "types"
    )
    assert main_ops.client is not other_ops.client
    assert codes(main_ops.diagnostics("b.py").value) == []
    assert codes(other_ops.diagnostics("b.py").value) == ["missing-argument"]
    references = other_ops.references("b.py", 3, 14).value
    assert references
    assert all(not r.external for r in references)
    assert main_ops.client.process is not other_ops.client.process


# -- ruff ----------------------------------------------------------------------------------------------------------


@pytest.fixture
def ruff_project(tmp_path: Path) -> Path:
    root = tmp_path / "ruffy"
    write(
        root,
        "pyproject.toml",
        '[tool.ruff]\nline-length = 88\n\n[tool.ruff.lint]\nselect = ["E", "F", "I"]\n',
    )
    return root.resolve()


@needs_ruff
def test_ruff_lints_a_candidate_with_the_configuration_of_the_project(
    hub: LspHub, ruff_project: Path
) -> None:
    write(ruff_project, "t.py", "x = 1\n")
    ops = hub.operations(ruff_project, "lint")
    answer = ops.diagnostics("t.py", "import os\n\nVALUE = 1\n")
    assert [
        (d.code, d.range.start.line) for d in answer.value if d.severity == "warning"
    ] == [("F401", 1)]
    assert ops.client.capabilities["diagnosticProvider"]


@needs_ruff
def test_ruff_formats_and_fixes_each_action_on_the_text_the_previous_one_left(
    hub: LspHub, ruff_project: Path
) -> None:
    write(ruff_project, "t.py", "x = 1\n")
    ops = hub.operations(ruff_project, "lint")
    messy = 'import sys\nimport os\n\nprint(os.name)\nvalue = "ä€"  ;  other=1\n'
    fixed = ops.fix("t.py", messy).value
    assert "import sys" not in fixed
    assert fixed.startswith("import os\n")
    assert 'value = "ä€"' in fixed
    formatted = ops.format("t.py", fixed).value
    assert formatted.endswith('value = "ä€"\nother = 1\n')


@needs_ruff
def test_ruff_quick_fixes_that_only_add_noqa_are_never_offered(
    hub: LspHub, ruff_project: Path
) -> None:
    write(ruff_project, "t.py", "x = 1\n")
    ops = hub.operations(ruff_project, "lint")
    text = "import os\n\nVALUE = 1\n"
    raw_actions = ops.code_actions("t.py", text, only=["quickfix"]).value
    titles = [a.title for a in raw_actions]
    assert titles, "the real quick fix (remove the import) is still offered"
    assert any("Remove unused import" in t for t in titles)
    for action in raw_actions:
        assert "noqa" not in action.title.lower()
        assert "disable" not in action.title.lower()
        for edit in action.edit.files:
            assert all("noqa" not in e.new_text for e in edit.edits)


@needs_ruff
def test_ruff_reports_a_syntax_error_as_a_finding(
    hub: LspHub, ruff_project: Path
) -> None:
    write(ruff_project, "t.py", "x = 1\n")
    answer = hub.operations(ruff_project, "lint").diagnostics(
        "t.py", "def broken(:\n    pass\n"
    )
    assert answer.ok
    assert any(d.severity == "error" for d in answer.value)


@needs_ruff
def test_a_lint_server_does_not_pretend_to_navigate(
    hub: LspHub, ruff_project: Path
) -> None:
    write(ruff_project, "t.py", "x = 1\n")
    answer = hub.operations(ruff_project, "lint").definition("t.py", 1, 1)
    assert not answer.ok
    assert "does not offer" in answer.unavailable
