# Copyright 2026 The Fachwerk authors. Released under the MIT license.
"""The operations against the scripted fake server: plain data out, positions in characters, policy applied, suppressions removed."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from fachwerk_mcp.lsp.models import Position, Range
from fachwerk_mcp.lsp.operations import Operations
from tests.lsp.support import make_client

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path

    from fachwerk_mcp.lsp.client import LspClient

# non-ASCII text before the names: ä, é, € (2 and 3 bytes) and 😀 (4 bytes, 2 UTF-16 units)
TEXT = 'äb = "é€😀"; value = TARGET\nsecond = 1\n'
VALUE_COLUMN = TEXT.index("value") + 1
TARGET_COLUMN = TEXT.index("TARGET") + 1


@pytest.fixture
def root(tmp_path: Path) -> Path:
    folder = tmp_path / "project"
    folder.mkdir()
    (folder / "m.py").write_text(TEXT, encoding="utf-8")
    return folder.resolve()


def ops_for(root: Path, made: list[LspClient], **env: str) -> Operations:
    client = make_client(root, **env)  # type: ignore[arg-type]  # the keys are FAKE_* variables, never `limits`
    made.append(client)
    return Operations(client)


@pytest.fixture
def made() -> Iterator[list[LspClient]]:
    clients: list[LspClient] = []
    yield clients
    for client in clients:
        client.close(wait=1)


@pytest.mark.parametrize(
    ("encoding", "expected"), [("utf-8", 19), ("utf-16", 13), ("", 13)]
)
def test_the_position_sent_is_converted_to_the_negotiated_encoding(
    root: Path,
    made: list[LspClient],
    encoding: str,
    expected: int,
) -> None:
    ops = ops_for(root, made, FAKE_ENCODING=encoding)
    answer = ops.hover("m.py", 1, VALUE_COLUMN)
    assert answer.ok
    assert answer.value is not None
    assert answer.value.text == f"pos=0:{expected}"


@pytest.mark.parametrize("encoding", ["utf-8", "utf-16", ""])
def test_the_positions_read_are_converted_back_to_characters(
    root: Path, made: list[LspClient], encoding: str
) -> None:
    ops = ops_for(root, made, FAKE_ENCODING=encoding)
    answer = ops.definition("m.py", 1, VALUE_COLUMN)
    assert answer.ok
    start = Position(1, TARGET_COLUMN)
    assert [loc.path for loc in answer.value] == ["m.py"]
    assert answer.value[0].range == Range(start, Position(1, TARGET_COLUMN + 6))
    assert (
        TEXT.split("\n", maxsplit=1)[0][start.column - 1 : start.column + 5] == "TARGET"
    )


def test_diagnostics_columns_are_characters_too(
    root: Path, made: list[LspClient]
) -> None:
    ops = ops_for(root, made, FAKE_ENCODING="utf-8")
    text = 'é = "€"; bad = TYPE_ERROR\n'
    answer = ops.diagnostics("m.py", text)
    assert [(d.range.start, d.severity, d.code, d.source) for d in answer.value] == [
        (
            Position(1, text.index("TYPE_ERROR") + 1),
            "error",
            "invalid-assignment",
            "fake-ty",
        ),
    ]
    assert answer.value[0].message == "Fake  problem\n  in line 1"


def test_places_outside_the_project_are_dropped_from_every_answer(
    root: Path, made: list[LspClient]
) -> None:
    ops = ops_for(root, made)
    definition = ops.definition("m.py", 1, VALUE_COLUMN)
    assert all(not loc.external for loc in definition.value)
    assert len(definition.value) == 1, "the link to the same place is no second place"
    references = ops.references("m.py", 1, VALUE_COLUMN)
    assert sorted({loc.path for loc in references.value}) == ["m.py", "other.py"]
    symbols = ops.workspace_symbols("Thing")
    assert [(s.name, s.path, s.kind) for s in symbols.value] == [
        ("Thing", "found.py", "class")
    ]


def test_external_places_come_back_only_when_asked_for(
    root: Path, made: list[LspClient]
) -> None:
    ops = ops_for(root, made)
    answer = ops.definition("m.py", 1, VALUE_COLUMN, include_external=True)
    assert any(loc.external and loc.path == "/etc/passwd" for loc in answer.value)


def test_document_symbols_nest(root: Path, made: list[LspClient]) -> None:
    answer = ops_for(root, made).document_symbols("m.py")
    assert [(s.name, s.kind, [c.name for c in s.children]) for s in answer.value] == [
        ("Outer", "class", ["inner"])
    ]


def test_signature_help_members_and_inlay_hints(
    root: Path, made: list[LspClient]
) -> None:
    ops = ops_for(root, made)
    help_ = ops.signature_help("m.py", 1, VALUE_COLUMN).value
    assert help_ is not None
    assert help_.signatures[0].label == "(x: int, y: str) -> bool"
    assert help_.signatures[0].parameters == (
        "x: int",
        "y: str",
    ), "a pair of offsets is read from the label"
    assert help_.signatures[0].documentation == "Does it."
    assert help_.active_parameter == 1
    after_dot = ops.members("m.py", 1, 5, text="obj.attr").value
    assert [(i.label, i.kind, i.detail) for i in after_dot] == [
        ("attr.", "field", "int"),
        ("method", "method", ""),
    ]
    no_dot = ops.members("m.py", 1, 3, text="obj.attr").value
    assert no_dot[0].label == "attr"
    hints = ops.inlay_hints("m.py").value
    assert [(h.label, h.kind) for h in hints] == [
        (": int", "type"),
        ("x=", "parameter"),
    ]


def test_call_hierarchy_in_both_directions(root: Path, made: list[LspClient]) -> None:
    ops = ops_for(root, made)
    incoming = ops.call_hierarchy("m.py", 1, VALUE_COLUMN, "incoming").value
    assert incoming.direction == "incoming"
    assert [r.name for r in incoming.roots] == ["target"]
    assert [(e.item.name, e.item.location.path) for e in incoming.calls] == [
        ("caller", "caller.py")
    ], "the foreign caller is dropped"
    assert incoming.calls[0].sites == (Range(Position(6, 5), Position(6, 11)),)
    outgoing = ops.call_hierarchy("m.py", 1, VALUE_COLUMN, "outgoing").value
    assert [(e.item.name, e.item.location.path) for e in outgoing.calls] == [
        ("callee", "callee.py")
    ]


def test_type_hierarchy_reports_each_class_once(
    root: Path, made: list[LspClient]
) -> None:
    result = ops_for(root, made).type_hierarchy("m.py", 1, VALUE_COLUMN).value
    assert [r.name for r in result.roots] == ["Base"]
    assert [s.name for s in result.subtypes] == [
        "Child",
        "Other",
    ], "the server sends Child twice"
    assert result.supertypes == (), "object lies outside the project"
    only = ops_for(root, made).type_hierarchy("m.py", 1, VALUE_COLUMN, "subtypes").value
    assert only.supertypes == ()
    assert len(only.subtypes) == 2


def test_rename_and_moved_files_give_edits_and_apply_nothing(
    root: Path, made: list[LspClient]
) -> None:
    ops = ops_for(root, made)
    edit = ops.rename("m.py", 1, VALUE_COLUMN, "renamed").value
    assert [f.path for f in edit.files] == ["m.py", "other.py"]
    assert edit.files[0].edits[0].new_text == "renamed"
    assert (root / "m.py").read_text(encoding="utf-8") == TEXT
    moved = ops.will_rename_files([("old.py", "new/name.py")]).value
    assert [f.path for f in moved.files] == ["user.py"]
    assert [(o.kind, o.path, o.new_path) for o in moved.operations] == [
        ("rename", "old.py", "new/name.py")
    ]
    assert moved.paths() == ["new/name.py", "old.py", "user.py"]
    assert not (root / "new").exists()


def test_paths_outside_the_project_are_a_value_error(
    root: Path, made: list[LspClient]
) -> None:
    ops = ops_for(root, made)
    with pytest.raises(ValueError, match="not a file of the project"):
        ops.hover("../outside.py", 1, 1)
    with pytest.raises(ValueError, match="cannot be read"):
        ops.hover("missing.py", 1, 1)
    with pytest.raises(ValueError, match="not a file of the project"):
        ops.will_rename_files([("m.py", "../x.py")])


def test_a_feature_the_server_does_not_offer_is_said_so(
    root: Path, made: list[LspClient]
) -> None:
    ops = ops_for(root, made, FAKE_NO_PROVIDERS="hierarchy,rename,inlay,willRename")
    for answer in (
        ops.call_hierarchy("m.py", 1, 1),
        ops.type_hierarchy("m.py", 1, 1),
        ops.rename("m.py", 1, 1, "x"),
        ops.inlay_hints("m.py"),
        ops.will_rename_files([("m.py", "n.py")]),
    ):
        assert not answer.ok
        assert "does not offer" in answer.unavailable
        assert answer.unavailable.startswith("language-server checks unavailable")
    assert ops.hover("m.py", 1, 1).ok, "the other features are not affected"


# -- suppressions ---------------------------------------------------------------------------------------------


def test_code_actions_that_only_silence_a_finding_are_never_offered(
    root: Path, made: list[LspClient]
) -> None:
    ops = ops_for(root, made)
    answer = ops.code_actions("m.py", "value: int = 'x'  # TYPE_ERROR\n")
    assert [a.title for a in answer.value] == ["Remove unused import", "Fix all"]


def test_a_title_that_hides_a_suppression_does_not_help(
    root: Path, made: list[LspClient]
) -> None:
    ops = ops_for(root, made, FAKE_FIX_TITLE="Disable for this line")
    titles = [a.title for a in ops.code_actions("m.py", "x = 1\n").value]
    assert "Disable for this line" not in titles
    assert titles == ["Fix all"]


def test_fix_applies_each_action_to_the_text_the_previous_one_left(
    root: Path, made: list[LspClient]
) -> None:
    ops = ops_for(root, made)
    fixed = ops.fix(
        "m.py", "x = 1\n", kinds=("source.organizeImports.ruff", "source.fixAll.ruff")
    )
    assert fixed.value == "# fixed all\n# fixed all\nx = 1\n"


def test_format_applies_the_edits_of_the_server(
    root: Path, made: list[LspClient]
) -> None:
    assert ops_for(root, made).format("m.py", "a  =  1\n").value == "a = 1\n"


def test_restart_gives_the_state(root: Path, made: list[LspClient]) -> None:
    ops = ops_for(root, made)
    ops.hover("m.py", 1, 1)
    status = ops.restart()
    assert status.ok
    assert status.value["running"] is True
    assert ops.status()["degraded"] is False
