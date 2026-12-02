# Copyright 2026 The Fachwerk authors. Released under the MIT license.
"""The batch machinery: `apply_changes` (all or nothing), the planned texts the language servers see, the notifications of the hub and `sync_with_disk`."""

# pylint: disable=protected-access  # the tests call the machinery the tools are built from

from __future__ import annotations

import ast
import time
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from fachwerk_mcp.code.pyast import find_definition, head_dump
from fachwerk_mcp.code.toolbox import ToolError
from fachwerk_mcp.code.toolbox.constants import MAX_BATCH_FILES, MAX_CHANGES
from fachwerk_mcp.code.toolbox.plans import Plan
from fachwerk_mcp.lsp import config as lsp_config
from fachwerk_mcp.lsp.freshness import FILE_CHANGED, FILE_CREATED, FILE_DELETED
from tests.lsp.support import (
    fake_config,
    fake_configs,
    make_hub,
    missing_server_hub,
    read_log,
    wait_for,
)
from tests.toolbox.support_file_edits import (
    HEADLINE_30,
    SHOUT,
    EditBox,
    RecordingHub,
    add_code,
    create,
    dump,
    edit,
    make_box,
    replace_in,
    replace_symbol,
    snapshot,
)

if TYPE_CHECKING:
    from collections.abc import Iterator

    from fachwerk_mcp.code.gate_verdict import Verdict
    from fachwerk_mcp.lsp.hub import LspHub


@pytest.fixture
def box(tmp_path: Path) -> EditBox:
    return make_box(tmp_path / "proj")


def text(box: EditBox, rel: str) -> str:
    return (box.root / rel).read_text(encoding="utf-8")


def refused(box: EditBox, *changes: dict[str, str], raw: str | None = None) -> str:
    """Run `apply_changes` that must be refused: nothing may be written."""
    before = snapshot(box.root)
    history = len(box.history)
    changes_before = len(box.changes)
    with pytest.raises(ToolError) as caught:
        box.apply_changes(raw if raw is not None else dump(*changes))
    assert snapshot(box.root) == before, "nothing was written"
    assert len(box.changes) == changes_before
    assert len(box.history) == history
    return str(caught.value)


# -- apply_changes: the changes of a batch
def test_several_changes_in_one_file_are_one_write_and_one_change(box: EditBox) -> None:
    answer = box.apply_changes(
        dump(
            replace_symbol("pkg/models.py", "Article.headline", HEADLINE_30),
            add_code("pkg/models.py", "def shout() -> str:\n    return 'A'\n"),
            replace_in(
                "pkg/models.py",
                "Article.publish",
                "self.published = True",
                "self.published = not self.published",
            ),
        ),
    )
    assert "3 changes in 1 files applied" in answer
    assert answer.count("pkg/models.py written.") == 1
    models = text(box, "pkg/models.py")
    assert "width: int = 30" in models
    assert "def shout" in models
    assert "not self.published" in models
    assert [c.rel for c in box.changes] == ["pkg/models.py"]
    assert len(box.history) == 1


def test_changes_in_two_files_make_one_change_per_file_in_one_undo_group(
    box: EditBox,
) -> None:
    answer = box.apply_changes(
        dump(
            replace_symbol("pkg/models.py", "Article.headline", HEADLINE_30),
            replace_in(
                "pkg/services.py", "published_titles", "headline()", "headline(20)"
            ),
            edit("pkg/services.py", "title.lower()", "title.strip().lower()"),
        ),
    )
    assert "3 changes in 2 files applied (checked once per file at the end)." in answer
    assert [c.rel for c in box.changes] == ["pkg/models.py", "pkg/services.py"]
    assert "headline(20)" in text(box, "pkg/services.py")
    assert "title.strip().lower()" in text(box, "pkg/services.py")
    assert len(box.history) == 1
    assert [entry[0] for entry in box.history[0]] == [
        "pkg/models.py",
        "pkg/services.py",
    ]


def test_a_new_file_and_a_change_to_it_in_one_call(box: EditBox) -> None:
    box.apply_changes(
        dump(
            create("pkg/extra.py", "VALUE = 1\n"),
            add_code("pkg/extra.py", "def twice() -> int:\n    return VALUE * 2\n"),
        ),
    )
    assert "def twice" in text(box, "pkg/extra.py")
    assert box.changes[0].before is None


def test_a_change_builds_on_the_state_the_earlier_changes_made(box: EditBox) -> None:
    box.apply_changes(
        dump(
            add_code("pkg/models.py", SHOUT.replace("    ", "", 1)),
            replace_in("pkg/models.py", "shout", ".upper()", ".lower()"),
        ),
    )
    models = text(box, "pkg/models.py")
    assert models.count("def shout") == 1
    assert ".lower()" in models
    assert ".upper()" not in models


def test_the_same_changes_in_the_wrong_order_name_the_change(box: EditBox) -> None:
    message = refused(
        box,
        replace_in("pkg/models.py", "shout", ".upper()", ".lower()"),
        add_code("pkg/models.py", "def shout() -> str:\n    return 'A'.upper()\n"),
    )
    assert "Change 1 of 2 (replace_in_symbol shout) refused" in message
    assert "all files are unchanged" in message
    assert "the other changes are not applied either" in message


def test_one_bad_change_at_the_end_writes_nothing_to_any_file(box: EditBox) -> None:
    message = refused(
        box,
        replace_symbol("pkg/models.py", "Article.headline", HEADLINE_30),
        replace_in("pkg/services.py", "published_titles", "headline()", "headline(20)"),
        replace_symbol("pkg/services.py", "gone", "def gone() -> None:\n    pass\n"),
    )
    assert "Change 3 of 3 (replace_symbol gone) refused" in message


def test_code_that_changes_something_else_is_refused_with_the_number(
    box: EditBox,
) -> None:
    message = refused(
        box,
        replace_symbol("pkg/models.py", "Article.headline", HEADLINE_30),
        replace_symbol(
            "pkg/services.py",
            "slugify_title",
            "def slugify_title(title: str) -> str:\n    return title\n\n\ndef extra() -> int:\n    return 1\n",
        ),
    )
    assert "Change 2 of 2" in message
    assert "outside of what was meant" in message


def test_invalid_syntax_and_a_missing_symbol_are_refused(box: EditBox) -> None:
    message = refused(
        box,
        replace_symbol("pkg/models.py", "Article.headline", HEADLINE_30),
        replace_symbol(
            "pkg/models.py",
            "Article.publish",
            "    def publish(self) -> None:\n        self.save(\n",
        ),
    )
    assert "Change 2 of 2" in message
    assert "not be valid Python" in message
    assert "Article.nope not found" in refused(
        box,
        replace_symbol(
            "pkg/models.py", "Article.nope", HEADLINE_30.replace("headline", "nope")
        ),
    )
    assert "does not occur" in refused(
        box,
        replace_in("pkg/models.py", "Article.publish", "text that is not there", "x"),
    )


def test_the_result_of_an_edit_that_breaks_the_syntax_is_refused_before_the_gate(
    box: EditBox,
) -> None:
    message = refused(
        box,
        edit(
            "pkg/services.py",
            "def slugify_title(title: str) -> str:",
            "def slugify_title(title: str) -> str",
        ),
    )
    assert "Change 1 of 1" in message
    assert "not be valid Python" in message


def test_a_change_that_names_a_signature_it_does_not_deliver_is_refused(
    box: EditBox,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    current = text(box, "pkg/models.py")
    monkeypatch.setattr(
        box,
        "_plan_replace_symbol",
        lambda *_a: Plan(current, None, {"Article.headline": "other signature"}),
    )
    message = refused(
        box, replace_symbol("pkg/models.py", "Article.headline", HEADLINE_30)
    )
    assert "does not have the intended signature" in message
    monkeypatch.setattr(
        box,
        "_plan_replace_symbol",
        lambda *_a: Plan(current, None, {"Article.ghost": "x"}),
    )
    assert "Article.ghost is not at the expected place" in refused(
        box,
        replace_symbol("pkg/models.py", "Article.headline", HEADLINE_30),
    )


def test_the_gate_blocks_a_file_as_a_whole_and_names_its_changes(box: EditBox) -> None:
    message = refused(
        box,
        replace_symbol("pkg/models.py", "Article.headline", HEADLINE_30),
        replace_symbol(
            "pkg/services.py",
            "slugify_title",
            'def slugify_title(title: str) -> str:\n    """Return a slug."""\n    return undefined_thing(title)\n',
        ),
    )
    assert "Nothing was written (all or nothing), the check refuses" in message
    assert "pkg/services.py (changes 2)" in message
    assert "undefined_thing" in message
    assert "pkg/models.py" not in message.partition("pkg/services.py")[0]


def test_paths_outside_of_the_root_and_secret_files_refuse_the_whole_batch(
    box: EditBox,
) -> None:
    good = replace_symbol("pkg/models.py", "Article.headline", HEADLINE_30)
    message = refused(box, good, edit("../outside.py", "a", "b"))
    assert "Change 2 (edit_file ../outside.py) refused" in message
    assert "outside the project" in message
    assert "credentials file" in refused(box, good, edit("key.pem", "abc", "xyz"))
    message = refused(box, create("new.pem", "KEY=1\n"))
    assert "credentials file" in message
    assert "is not written" in message
    assert "reserved" in refused(box, good, edit(".git/config", "a", "b"))
    assert "understands only Python files" in refused(
        box,
        replace_in("notes.txt", "x", "a", "b"),
    )


def test_an_existing_python_file_is_not_overwritten_and_a_file_is_not_created_twice(
    box: EditBox,
) -> None:
    assert "exists already" in refused(box, create("pkg/models.py", "x = 1\n"))
    message = refused(box, create("n.py", "A = 1\n"), create("n.py", "A = 2\n"))
    assert "already changed in this call" in message
    assert not (box.root / "n.py").exists()


def test_a_text_file_must_be_read_before_it_is_overwritten_in_a_batch(
    box: EditBox,
) -> None:
    assert "you have not read it" in refused(box, create("notes.txt", "x\n"))
    box.files.mark_seen("notes.txt")
    box.apply_changes(dump(create("notes.txt", "x\n")))
    assert text(box, "notes.txt") == "x\n"


def test_the_limits_are_20_changes_and_10_files(box: EditBox) -> None:
    one = replace_in(
        "pkg/models.py",
        "Article.publish",
        "self.published = True",
        "self.published = True",
    )
    assert f"1 to {MAX_CHANGES}" in refused(box, *[one] * (MAX_CHANGES + 1))
    assert f"1 to {MAX_CHANGES}" in refused(box, raw="[]")
    files = [
        create(f"gen/m{n}.py", f"V{n} = {n}\n") for n in range(MAX_BATCH_FILES + 1)
    ]
    assert f"at most {MAX_BATCH_FILES}" in refused(box, *files)
    box.apply_changes(dump(*files[:MAX_BATCH_FILES]))
    assert len(box.changes) == MAX_BATCH_FILES
    assert "too large" in refused(box, raw="[" + " " * 200_000 + "]")


def test_twenty_changes_in_one_file_work(box: EditBox) -> None:
    box.apply_changes(
        dump(
            *[
                add_code("pkg/many.py", f"def f{n}() -> int:\n    return {n}\n")
                for n in range(MAX_CHANGES)
            ]
        ),
    )
    assert text(box, "pkg/many.py").count("def f") == MAX_CHANGES
    assert len(box.changes) == 1


def test_a_malformed_input_is_a_clear_message(box: EditBox) -> None:
    assert "not valid JSON" in refused(box, raw="[{'tool': 1}]")
    assert "must be a list" in refused(box, raw='{"tool": "edit_file"}')
    assert "an object" in refused(box, raw='["edit_file"]')
    assert "tool must be one of" in refused(
        box, raw='[{"tool": "delete_file", "path": "a.py"}]'
    )
    assert "missing: new_source" in refused(
        box, raw='[{"tool": "replace_symbol", "path": "pkg/models.py", "symbol": "A"}]'
    )
    assert "Unknown: extra" in refused(
        box,
        raw='[{"tool": "edit_file", "path": "a.py", "old_string": "a", "new_string": "b", "extra": "x"}]',
    )
    assert "must be a non-empty text" in refused(
        box, raw='[{"tool": "write_file", "path": "a.py", "content": 5}]'
    )
    assert "path must be" in refused(
        box, raw='[{"tool": "write_file", "path": " ", "content": "a"}]'
    )


def test_the_batch_tools_are_offered_only_with_the_right_to_write(box: EditBox) -> None:
    assert "apply_changes" in box.tool_names(write=True, run=False)
    assert "apply_changes" not in box.tool_names(write=False, run=True)


def test_an_unchanged_result_writes_nothing(box: EditBox) -> None:
    answer = box.apply_changes(
        dump(
            replace_in(
                "pkg/models.py",
                "Article.publish",
                "self.published = True",
                "self.published = True",
            )
        ),
    )
    assert "No change" in answer
    assert box.changes == []


def test_a_file_that_cannot_be_written_puts_the_earlier_ones_back(
    box: EditBox,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    before = snapshot(box.root)
    real = box.files.write

    def failing_write(rel: str, content: str) -> None:
        if rel == "pkg/services.py":
            msg = "The file has changed."
            raise ToolError(msg)
        real(rel, content)

    monkeypatch.setattr(box.files, "write", failing_write)
    with pytest.raises(ToolError) as caught:
        box.apply_changes(
            dump(
                create("pkg/fresh.py", "A = 1\n"),
                replace_symbol("pkg/models.py", "Article.headline", HEADLINE_30),
                replace_in(
                    "pkg/services.py", "published_titles", "headline()", "headline(20)"
                ),
            ),
        )
    assert "Writing failed: The file has changed." in str(caught.value)
    assert "Files already written were put back" in str(caught.value)
    assert snapshot(box.root) == before
    assert box.changes == []
    assert box.history == []


def test_the_gate_runs_once_per_file_at_the_end_not_after_each_change(
    box: EditBox,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[str] = []
    real = box.gate.check

    def counted(
        rel: str,
        before: str,
        after: str,
        expect: tuple[str, str] | None = None,
        intended: dict[str, str] | None = None,
    ) -> Verdict:
        calls.append(rel)
        return real(rel, before, after, expect, intended)

    monkeypatch.setattr(box.gate, "check", counted)
    box.apply_changes(
        dump(
            replace_symbol("pkg/models.py", "Article.headline", HEADLINE_30),
            add_code("pkg/models.py", "def shout() -> str:\n    return 'A'\n"),
            replace_in(
                "pkg/models.py",
                "Article.publish",
                "self.published = True",
                "self.published = False",
            ),
            replace_in(
                "pkg/services.py", "published_titles", "headline()", "headline(20)"
            ),
        ),
    )
    assert calls == ["pkg/models.py", "pkg/services.py"]


def test_a_plan_the_tools_formatted_marks_its_file_as_prepared(
    box: EditBox,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    marked: list[str] = []
    real_mark = box.gate.mark_prepared
    real_plan = box._plan_edit_file

    def mark(verdict: Verdict) -> None:
        marked.append(verdict.rel)
        real_mark(verdict)

    def formatted(
        rel: str,
        before: str,
        shown: str,
        old: str,
        new: str,
        mode: str,
        multiple: bool,  # noqa: FBT001 - the arguments of the planner
    ) -> Plan | str:
        plan = real_plan(rel, before, shown, old, new, mode, multiple)
        if isinstance(plan, Plan):
            plan.formatted = True
        return plan

    monkeypatch.setattr(box.gate, "mark_prepared", mark)
    monkeypatch.setattr(box, "_plan_edit_file", formatted)
    box.apply_changes(
        dump(edit("pkg/models.py", "self.published = True", "self.published = False"))
    )
    assert marked == ["pkg/models.py"]


def test_the_notes_of_the_plans_are_in_the_answer(box: EditBox) -> None:
    answer = box.apply_changes(
        dump(
            edit(
                "pkg/services.py",
                "def slugify_title(title:str)->str:",
                "def slugify_title(title: str) -> str:",
            )
        ),
    )
    assert (
        "Change 1: Note: old_string matched only after adjusting the formatting"
        in answer
    )


def test_the_footer_of_the_follow_up_is_added_once(
    box: EditBox, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        box, "follow_up", lambda units: "Consequences: none." if units else ""
    )
    monkeypatch.setattr(
        box, "changed_units", lambda *_a: [("pkg/models.py", "Article.headline")]
    )
    answer = box.apply_changes(
        dump(
            replace_symbol("pkg/models.py", "Article.headline", HEADLINE_30),
            replace_in(
                "pkg/services.py", "published_titles", "headline()", "headline(20)"
            ),
        ),
    )
    assert answer.count("Consequences: none.") == 1
    assert answer.endswith("Consequences: none.")


def test_the_answer_is_clipped(box: EditBox, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        box, "_commit", lambda rel, *_a, **_k: f"{rel} written. " + "x" * 6000
    )
    answer = box.apply_changes(
        dump(replace_symbol("pkg/models.py", "Article.headline", HEADLINE_30))
    )
    assert "Output shortened" in answer


# -- the heads a tool meant to put in
def test_heads_problem_names_a_missing_definition_and_a_changed_signature() -> None:
    source = "def f(a: int) -> int:\n    return a\n"
    node = find_definition(ast.parse(source), ["f"])
    assert node is not None
    head = head_dump(node)
    assert EditBox._heads_problem(source, {}) == ""
    assert EditBox._heads_problem(source, {"f": head}) == ""
    assert "not at the expected place" in EditBox._heads_problem(source, {"g": head})
    assert "intended signature" in EditBox._heads_problem(
        "def f(a: str) -> int:\n    return 1\n",
        {"f": head},
    )


# -- the language servers (notifications of the hub)
def test_the_servers_are_told_kinds_of_changes_and_only_python_files(
    tmp_path: Path,
) -> None:
    hub = RecordingHub()
    box = make_box(tmp_path / "proj", hub=hub)
    box._tell_servers(["a.py", "b.pyi", "notes.txt"])
    box._tell_servers(["c.py"], created=True)
    box._tell_servers(["d.py"], deleted=True)
    box._tell_servers([])
    box._tell_servers(["notes.txt"])
    assert hub.kinds() == [
        ("a.py", FILE_CHANGED),
        ("b.pyi", FILE_CHANGED),
        ("c.py", FILE_CREATED),
        ("d.py", FILE_DELETED),
    ]
    assert {root for root, _changes in hub.told} == {box.root}


def test_without_a_hub_nobody_is_told(box: EditBox) -> None:
    box._tell_servers(["a.py"], created=True)  # no error
    assert box.lsp is None


def test_planned_texts_show_the_texts_and_announce_a_new_file_while_it_is_on_disk(
    tmp_path: Path,
) -> None:
    hub = RecordingHub()
    box = make_box(tmp_path / "proj", hub=hub)
    texts = {"pkg/models.py": "X = 1\n", "pkg/new.py": "Y = 2\n", "notes.txt": "n\n"}
    with box._planned_texts(texts):
        assert box.gate.planned == {"pkg/models.py": "X = 1\n", "pkg/new.py": "Y = 2\n"}
        assert (box.root / "pkg/new.py").read_text(encoding="utf-8") == "Y = 2\n"
        assert hub.kinds() == [("pkg/new.py", FILE_CREATED)]
    assert not (box.root / "pkg/new.py").exists()
    assert box.gate.planned == {}
    assert hub.kinds() == [("pkg/new.py", FILE_CREATED), ("pkg/new.py", FILE_DELETED)]
    assert text(box, "pkg/models.py") != "X = 1\n", "an existing file stays as it is"


def _break_inside(box: EditBox) -> None:
    """Fail inside the planned texts of a new file in new folders."""
    with box._planned_texts({"deep/er/new.py": "Y = 2\n"}):
        msg = "the check broke"
        raise RuntimeError(msg)


def test_planned_texts_clean_up_when_the_check_fails(tmp_path: Path) -> None:
    hub = RecordingHub()
    box = make_box(tmp_path / "proj", hub=hub)
    with pytest.raises(RuntimeError):
        _break_inside(box)
    assert not (box.root / "deep").exists()
    assert box.gate.planned == {}
    assert hub.kinds() == [
        ("deep/er/new.py", FILE_CREATED),
        ("deep/er/new.py", FILE_DELETED),
    ]


def test_planned_texts_tell_nobody_about_files_that_exist(tmp_path: Path) -> None:
    hub = RecordingHub()
    box = make_box(tmp_path / "proj", hub=hub)
    with box._planned_texts({"pkg/models.py": "X = 1\n"}):
        pass
    assert not hub.told


def test_a_write_announces_the_file_as_changed_and_a_new_file_as_created(
    tmp_path: Path,
) -> None:
    hub = RecordingHub()
    box = make_box(tmp_path / "proj", hub=hub)
    box.edit_file("pkg/models.py", "self.published = True", "self.published = False")
    box.write_file("pkg/fresh.py", "A = 1\n")
    assert hub.kinds() == [
        ("pkg/models.py", FILE_CHANGED),
        ("pkg/fresh.py", FILE_CREATED),
    ]


# -- sync_with_disk
def test_sync_with_disk_without_changes_tells_nobody(tmp_path: Path) -> None:
    hub = RecordingHub()
    box = make_box(tmp_path / "proj", hub=hub)
    result = box.sync_with_disk()
    assert not result
    assert not hub.told
    assert box.version == 0


def test_sync_with_disk_picks_up_outside_changes_and_tells_the_servers(
    tmp_path: Path,
) -> None:
    hub = RecordingHub()
    box = make_box(tmp_path / "proj", hub=hub)
    time.sleep(0.01)
    (box.root / "pkg/models.py").write_text(
        "class Article:\n    pass\n", encoding="utf-8"
    )
    (box.root / "pkg/outside.py").write_text("A = 1\n", encoding="utf-8")
    (box.root / "pkg/services.py").unlink()
    result = box.sync_with_disk()
    assert result.created == ["pkg/outside.py"]
    assert result.changed == ["pkg/models.py"]
    assert result.deleted == ["pkg/services.py"]
    assert sorted(hub.kinds()) == sorted(
        [
            ("pkg/outside.py", FILE_CREATED),
            ("pkg/models.py", FILE_CHANGED),
            ("pkg/services.py", FILE_DELETED),
        ],
    )
    assert "pkg/outside.py" in box.index.files
    assert "pkg/services.py" not in box.index.files
    assert box.version == 0, "version counts the writes of the tools only"
    assert not box.sync_with_disk(), "the second call finds nothing new"


def test_sync_with_disk_works_without_a_language_server(box: EditBox) -> None:
    (box.root / "pkg/outside.py").write_text("A = 1\n", encoding="utf-8")
    assert box.sync_with_disk().created == ["pkg/outside.py"]


# -- the language servers with the scripted fake server
def fake_hub(log: Path, **env: str) -> LspHub:
    """Return a hub over the fake servers; only `ty` is told the log file and the variables."""
    configs = fake_configs()
    configs["ty"] = fake_config(
        "ty", "types", source=lsp_config.SOURCE_BUNDLED, FAKE_LOG=str(log), **env
    )
    return make_hub(configs)


@pytest.fixture
def served(tmp_path: Path) -> Iterator[tuple[EditBox, Path]]:
    """Return a toolbox whose gate asks the fake `ty` (strict mode) and whose server is already running."""
    log = tmp_path / "server.log"
    hub = fake_hub(log)
    box = make_box(tmp_path / "proj", hub=hub, steps=("ty_lsp", "ast_check"))
    assert hub.operations(box.root).diagnostics("pkg/models.py", "x = 1\n").ok
    yield box, log
    hub.close()


def file_events(log: Path) -> list[tuple[str, int]]:
    """Return the (file name, kind) pairs the fake server was told with `didChangeWatchedFiles`, in order."""
    return [
        (Path(str(change["uri"])).name, int(change["type"]))
        for entry in read_log(log)
        if entry["method"] == "workspace/didChangeWatchedFiles"
        for change in entry["params"]["changes"]
    ]


def opened(log: Path) -> list[tuple[str, str]]:
    """Return the (file name, text) pairs of the documents the fake server saw opened, in order."""
    return [
        (
            Path(str(entry["params"]["textDocument"]["uri"])).name,
            str(entry["params"]["textDocument"]["text"]),
        )
        for entry in read_log(log)
        if entry["method"] == "textDocument/didOpen"
    ]


def test_the_server_sees_the_planned_texts_and_then_the_written_files(
    served: tuple[EditBox, Path],
) -> None:
    box, log = served
    box.apply_changes(
        dump(
            create("pkg/extra.py", "VALUE = 1\n"),
            edit(
                "pkg/services.py",
                "from pkg.models import Article\n",
                "from pkg.extra import VALUE\nfrom pkg.models import Article\n",
            ),
        ),
    )
    assert wait_for(lambda: len(file_events(log)) >= 4)
    events = file_events(log)
    assert [kind for name, kind in events if name == "extra.py"] == [
        FILE_CREATED,
        FILE_DELETED,
        FILE_CREATED,
    ]
    assert [kind for name, kind in events if name == "services.py"] == [FILE_CHANGED]
    # the new file is told about before the check and removal comes after it: created, deleted, then written
    assert events.index(("extra.py", FILE_DELETED)) < len(events) - 1
    seen = opened(log)
    extra = [t for n, t in seen if n == "extra.py"]
    assert extra == [
        "VALUE = 1\n",
        "VALUE = 1\n",
    ], "once as the checked file, once next to services.py"
    services = [t for n, t in seen if n == "services.py"]
    assert services
    assert all(t.startswith("from pkg.extra import VALUE\n") for t in services)
    assert text(box, "pkg/extra.py") == "VALUE = 1\n"


def test_a_blocked_batch_leaves_no_new_file_and_the_server_is_told_it_is_gone(
    served: tuple[EditBox, Path],
) -> None:
    box, log = served
    before = snapshot(box.root)
    with pytest.raises(ToolError) as caught:
        box.apply_changes(
            dump(
                create("pkg/extra.py", "VALUE = 1\n"),
                create("pkg/bad.py", 'x = "TYPE_ERROR"\n'),
            ),
        )
    assert "Nothing was written (all or nothing), the check refuses" in str(
        caught.value
    )
    assert "pkg/bad.py" in str(caught.value)
    assert "pkg/extra.py" not in str(caught.value)
    assert snapshot(box.root) == before
    assert wait_for(lambda: len(file_events(log)) >= 4)
    events = file_events(log)
    assert [kind for name, kind in events if name == "extra.py"] == [
        FILE_CREATED,
        FILE_DELETED,
    ]
    assert [kind for name, kind in events if name == "bad.py"] == [
        FILE_CREATED,
        FILE_DELETED,
    ]
    assert box.changes == []


def test_only_a_new_error_blocks_a_batch(tmp_path: Path) -> None:
    log = tmp_path / "server.log"
    hub = fake_hub(log)
    old_error = 'x = "TYPE_ERROR"\ny = 2\n'
    box = make_box(
        tmp_path / "proj",
        hub=hub,
        steps=("ty_lsp", "ast_check"),
        extra={"old.py": old_error},
    )
    try:
        answer = box.apply_changes(dump(edit("old.py", "y = 2", "y = 3")))
        assert "old.py written." in answer
        with pytest.raises(ToolError) as caught:
            box.apply_changes(dump(edit("old.py", "y = 3", 'y = "TYPE_ERROR"')))
        assert "Nothing was written (all or nothing)" in str(caught.value)
        assert "old.py:2" in str(caught.value)
    finally:
        hub.close()


def test_a_missing_language_server_is_said_and_the_batch_goes_on(
    tmp_path: Path,
) -> None:
    hub = missing_server_hub()
    box = make_box(tmp_path / "proj", hub=hub, steps=("ty_lsp", "ast_check"))
    try:
        files = ["pkg/models.py"]
        original = {"pkg/models.py": text(box, "pkg/models.py")}
        changed = {"pkg/models.py": original["pkg/models.py"].replace("True", "False")}
        verdicts = box._batch_verdicts(files, original, changed, {"pkg/models.py": {}})
        verdict = verdicts["pkg/models.py"]
        assert verdict.blocked == ""
        assert "language-server checks unavailable" in verdict.report()
        undefined = "def quiet() -> int:\n    return undefined_name_here\n"
        message = refused(box, create("pkg/quiet.py", undefined))
        assert (
            "Nothing was written (all or nothing)" in message
        ), "the other checks still hold the line"
        box.apply_changes(
            dump(
                edit("pkg/models.py", "self.published = True", "self.published = False")
            )
        )
        assert "self.published = False" in text(box, "pkg/models.py")
    finally:
        hub.close()


def test_sync_with_disk_tells_a_running_server(served: tuple[EditBox, Path]) -> None:
    box, log = served
    time.sleep(0.01)
    (box.root / "pkg/outside.py").write_text("A = 1\n", encoding="utf-8")
    (box.root / "pkg/services.py").unlink()
    result = box.sync_with_disk()
    assert result.created == ["pkg/outside.py"]
    assert wait_for(lambda: len(file_events(log)) >= 2)
    events = file_events(log)
    assert ("outside.py", FILE_CREATED) in events
    assert ("services.py", FILE_DELETED) in events
