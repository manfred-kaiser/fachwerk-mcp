# Copyright 2026 The Fachwerk authors. Released under the MIT license.
"""The index: what it records, what it leaves out, and that its answers never lag behind the disk (cache included)."""

from __future__ import annotations

import ast
import dataclasses
import json
import os
import shutil
import stat
from pathlib import Path
from unittest import mock

import pytest

from fachwerk_mcp.code import index as index_module
from fachwerk_mcp.code.index import (
    CACHE_NAME,
    CACHE_VERSION,
    Index,
    Stamp,
    analyse_source,
    empty_record,
    is_sql_text,
    query_method,
)

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"
SAMPLE = '''\
"""Sample module."""

import sqlite3
from typing import overload

CAP = 10
NAME: str = "y"
FIRST, SECOND = 1, 2
type Pair = tuple[int, int]


class Tray:
    """A box."""

    size = 3

    def grow(self) -> int:
        return self.size + 1


class Case(Tray):
    def grow(self) -> int:
        return 2


@overload
def push(item: int) -> int: ...
def push(item):
    return item


def worker(cursor, items):
    cursor.execute("SELECT id, name FROM items WHERE id = ?", (1,))
    items.execute("anything")
    return "Select a plugin from the list below"
'''


def write(root: Path, rel: str, text: str) -> Path:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def rewrite_in_place(path: Path, text: str) -> None:
    """Replace the content of a file by text of the same size and put the old modification time back."""
    before = path.stat()
    assert len(text.encode()) == before.st_size
    path.write_text(text, encoding="utf-8")
    os.utime(path, ns=(before.st_atime_ns, before.st_mtime_ns))
    after = path.stat()
    assert (after.st_size, after.st_mtime_ns) == (before.st_size, before.st_mtime_ns)


@pytest.fixture
def root(tmp_path: Path) -> Path:
    folder = tmp_path / "proj"
    write(folder, "pkg/__init__.py", '"""Package."""\n')
    write(folder, "pkg/core.py", "def alpha() -> int:\n    return 1\n")
    write(folder, "pkg/util.py", "from pkg.core import alpha\n\nVALUE = alpha()\n")
    write(folder, "main.py", "import pkg.util\n")
    return folder


@pytest.fixture
def cache_dir(tmp_path: Path) -> Path:
    return tmp_path / "cache"


def fresh_files(root: Path, *, skip: object = None) -> dict[str, dict[str, object]]:
    """Return what a freshly built index without a cache says."""
    fresh = Index(root, skip=skip)  # type: ignore[arg-type]
    fresh.build()
    return fresh.files


def assert_equals_fresh(index: Index) -> None:
    """Check that the answer of the index equals that of a new one, down to the order of the files."""
    expected = fresh_files(index.root)
    assert index.files == expected
    assert list(index.files) == list(expected)


# ------------------------------------------------------------------------------------------------- what is recorded


def test_the_index_knows_symbols_variables_bases_imports_and_sql(
    tmp_path: Path,
) -> None:
    root = tmp_path / "p"
    write(root, "sample.py", SAMPLE)
    index = Index(root)
    index.build()
    record = index.files["sample.py"]
    assert record["error"] == ""
    by_name = {s["q"]: s for s in record["symbols"]}
    assert by_name["Tray.grow"]["k"] == "method"
    assert by_name["Case"]["s"] == "(Tray)"
    assert by_name["worker"]["k"] == "function"
    assert record["classes"] == {"Tray": {"b": []}, "Case": {"b": ["Tray"]}}
    variables = {s["q"]: s for s in record["variables"]}
    assert set(variables) == {"CAP", "NAME", "FIRST", "SECOND", "Pair", "Tray.size"}
    assert variables["Pair"]["k"] == "type"
    assert (variables["CAP"]["l"], variables["CAP"]["e"]) == (6, 6)
    assert "sqlite3" in record["imps"]
    assert [row[1] for row in record["sql"]] == [
        "SELECT id, name FROM items WHERE id = ?"
    ]
    assert [row[1] for row in record["orm"]] == ["execute"]
    assert "size" in record["uses"]


def test_the_record_has_no_framework_specific_parts() -> None:
    assert set(empty_record()) == {
        "lines",
        "symbols",
        "variables",
        "classes",
        "uses",
        "imps",
        "sql",
        "orm",
        "error",
    }
    record = analyse_source("class Model(Base):\n    x = Field(max_length=3)\n", "m.py")
    assert record["classes"] == {"Model": {"b": ["Base"]}}


def test_a_file_that_does_not_parse_is_in_the_index_with_its_error(
    tmp_path: Path,
) -> None:
    write(tmp_path, "broken.py", "def broken(:\n")
    index = Index(tmp_path)
    index.build()
    assert "SyntaxError" in index.files["broken.py"]["error"]
    assert index.files["broken.py"]["symbols"] == []


def test_a_file_that_is_not_utf8_or_too_large_is_recorded_with_an_error(
    tmp_path: Path,
) -> None:
    (tmp_path / "latin.py").write_bytes(b"X = '\xe4'\n")
    write(tmp_path, "huge.py", "X = 1\n" + "#" * index_module.MAX_FILE_BYTES)
    index = Index(tmp_path)
    index.build()
    assert "utf-8" in index.files["latin.py"]["error"]
    assert index.files["huge.py"]["error"] == "file too large to index"


def test_a_byte_order_mark_is_not_code(tmp_path: Path) -> None:
    (tmp_path / "bom.py").write_bytes(b"\xef\xbb\xbfX = 1\n")
    index = Index(tmp_path)
    index.build()
    assert index.files["bom.py"]["error"] == ""


def test_sentences_are_not_sql_but_queries_are() -> None:
    assert not is_sql_text("Select a plugin from the list below")
    assert not is_sql_text("Select all from the menu")
    assert not is_sql_text("[dim]Select a plugin from the tree on the left.[/dim]")
    assert not is_sql_text("delete from the cache when it is stale")
    assert not is_sql_text("Create table of contents")
    assert not is_sql_text("drop table of contents")
    for text in (
        "DROP TABLE items",
        "drop table if exists items",
        "DELETE FROM the_items",
        "SELECT id, name FROM items WHERE id = ?",
        "select * from items",
        "INSERT INTO items (a) VALUES (1)",
        "UPDATE items SET a = 1",
        "DELETE FROM items WHERE a = 1",
        "SELECT count(*) FROM items",
    ):
        assert is_sql_text(text), text


def test_execute_counts_only_on_a_cursor_or_connection() -> None:
    def call(source: str) -> str:
        statement = ast.parse(source).body[0]
        assert isinstance(statement, ast.Expr)
        assert isinstance(statement.value, ast.Call)
        return query_method(statement.value)

    assert call("cursor.execute('x')") == "execute"
    assert call("self.conn.execute('x')") == "execute"
    assert call("connection.cursor().execute('x')") == "execute"
    assert call("executor.execute('x')") == ""
    assert call("items.execute('x')") == ""
    assert call("self._registered_subcommands[name].execute(args)") == ""
    assert call("self._store.execute('SELECT id FROM items')") == "execute"
    assert call("runner.executemany(f'INSERT INTO {table} VALUES (?)', rows)") == (
        "executemany"
    )
    assert call("runner.execute('Select a plugin from the tree')") == ""
    assert call("Model.objects.filter(a=1)") == "filter"


def test_the_fixture_project_is_indexed(tmp_path: Path) -> None:
    project = tmp_path / "codeproj"
    shutil.copytree(FIXTURES / "codeproj", project)
    index = Index(project)
    index.build()
    assert "blog/models.py" in index.files
    assert index.files["blog/services.py"]["sql"]
    assert index.find_module("blog.services") == "blog/services.py"
    assert "blog/services.py" in index.importers("blog/models.py")
    assert index.internal_imports("blog/services.py") == ["blog/models.py"]


def test_module_names_and_import_targets_in_the_corpus_layouts() -> None:
    mono = Index(FIXTURES / "corpus" / "monorepo")
    mono.build()
    assert mono.find_module("util.text") == "libs/util/util/text.py"
    assert "util.text" in mono.targets("libs/util/util/text.py")
    src = Index(FIXTURES / "corpus" / "srclib")
    src.build()
    assert "mathlib.core" in src.targets("src/mathlib/core.py")
    assert src.find_module("mathlib") == "src/mathlib/__init__.py"


def test_migrations_are_left_out_of_the_symbols_unless_asked_for(
    tmp_path: Path,
) -> None:
    write(tmp_path, "app/migrations/0001_initial.py", "def forwards():\n    pass\n")
    write(tmp_path, "app/models.py", "def model():\n    pass\n")
    index = Index(tmp_path)
    index.build()
    assert {rel for rel, _ in index.symbols()} == {"app/models.py"}
    assert {rel for rel, _ in index.symbols(migrations=True)} == {
        "app/models.py",
        "app/migrations/0001_initial.py",
    }


# ------------------------------------------------------------------------------------------------- what is left out


def test_links_hidden_folders_and_secret_files_are_not_indexed(tmp_path: Path) -> None:
    write(tmp_path, "outside.py", "def outside():\n    pass\n")
    (tmp_path / "link.py").symlink_to(tmp_path / "outside.py")
    write(tmp_path, ".hidden/x.py", "X = 1\n")
    write(tmp_path, "secret_key.py", "X = 1\n")
    index = Index(tmp_path, skip=lambda rel: "secret" in rel)
    index.build()
    assert list(index.files) == ["outside.py"]


def test_worktrees_repositories_environments_and_caches_are_skipped(
    tmp_path: Path,
) -> None:
    write(tmp_path, "keep.py", "X = 1\n")
    write(tmp_path, "pkg/keep.py", "X = 1\n")
    skipped = [
        ".claude/worktrees/feature/mod.py",
        "pkg/.claude/worktrees/feature/mod.py",
        ".git/hooks/hook.py",
        "pkg/.git/x.py",
        ".venv/lib/python3.12/site-packages/dep.py",
        "venv/lib/dep.py",
        "env/lib/dep.py",
        "tools/custom-env/lib/python3.12/site-packages/dep.py",
        "node_modules/pkg/hook.py",
        "pkg/node_modules/pkg/hook.py",
        "__pycache__/x.py",
        ".mypy_cache/x.py",
        ".ruff_cache/x.py",
        ".pytest_cache/x.py",
        ".tox/py/x.py",
        "build/lib/x.py",
        "dist/x.py",
        "htmlcov/x.py",
        "lib/site-packages/x.py",
    ]
    for rel in skipped:
        write(tmp_path, rel, "X = 1\n")
    write(tmp_path, "tools/custom-env/pyvenv.cfg", "home = /usr/bin\n")
    index = Index(tmp_path)
    index.build()
    assert list(index.files) == ["keep.py", "pkg/keep.py"]


def test_a_project_below_a_hidden_folder_is_indexed(tmp_path: Path) -> None:
    root = tmp_path / ".claude" / "worktrees" / "feature"
    write(root, "mod.py", "X = 1\n")
    index = Index(root)
    index.build()
    assert list(index.files) == ["mod.py"]


def test_a_file_that_becomes_a_link_leaves_the_index(root: Path) -> None:
    index = Index(root)
    index.build()
    target = root / "pkg" / "core.py"
    moved = root.parent / "elsewhere.py"
    shutil.move(target, moved)
    target.symlink_to(moved)
    result = index.sync()
    assert result.deleted == ["pkg/core.py"]
    assert_equals_fresh(index)


# ------------------------------------------------------------------------------------------------- the cache


def test_the_cache_is_written_with_mode_0600_and_nothing_goes_into_the_project(
    root: Path, cache_dir: Path
) -> None:
    before = sorted(p.name for p in root.iterdir())
    index = Index(root, cache_dir=cache_dir)
    index.build()
    assert index.use_cache
    assert index.cache_path == cache_dir / CACHE_NAME
    assert stat.S_IMODE(index.cache_path.stat().st_mode) == 0o600
    assert sorted(p.name for p in root.iterdir()) == before
    assert [p.name for p in cache_dir.iterdir()] == [
        CACHE_NAME
    ], "no temporary files are left"


def test_without_a_cache_directory_nothing_is_written(root: Path) -> None:
    index = Index(root)
    index.build()
    assert not index.use_cache
    assert not index.save()


def test_the_cache_carries_a_format_version(root: Path, cache_dir: Path) -> None:
    Index(root, cache_dir=cache_dir).build()
    data = json.loads((cache_dir / CACHE_NAME).read_text(encoding="utf-8"))
    assert data["version"] == CACHE_VERSION
    assert data["root"] == str(root)
    assert set(data["files"]) == {
        "main.py",
        "pkg/__init__.py",
        "pkg/core.py",
        "pkg/util.py",
    }
    assert data["files"]["main.py"]["stamp"]["digest"]


def test_only_changed_files_are_parsed_again(root: Path, cache_dir: Path) -> None:
    first = Index(root, cache_dir=cache_dir)
    first.build()
    assert first.parsed == 4
    unchanged = Index(root, cache_dir=cache_dir)
    unchanged.build()
    assert unchanged.parsed == 0
    write(
        root,
        "pkg/core.py",
        "def alpha() -> int:\n    return 1\n\n\ndef extra() -> int:\n    return 2\n",
    )
    second = Index(root, cache_dir=cache_dir)
    second.build()
    assert second.parsed == 1
    assert any(s["n"] == "extra" for _rel, s in second.symbols())
    assert second.files == fresh_files(root)


def test_a_touched_file_is_not_parsed_again(root: Path, cache_dir: Path) -> None:
    Index(root, cache_dir=cache_dir).build()
    os.utime(root / "main.py", ns=(1, 1))
    index = Index(root, cache_dir=cache_dir)
    index.build()
    assert index.parsed == 0


@pytest.mark.parametrize(
    "damage",
    [
        lambda path: path.write_text("{not json", encoding="utf-8"),
        lambda path: path.write_text("[]", encoding="utf-8"),
        lambda path: path.write_text('{"version": 4, "files": 3}', encoding="utf-8"),
        lambda path: path.write_bytes(b"\xff\xfe\x00"),
        lambda path: path.write_text("", encoding="utf-8"),
    ],
    ids=["syntax", "list", "files", "binary", "empty"],
)
def test_a_damaged_cache_is_ignored(
    root: Path, cache_dir: Path, damage: object
) -> None:
    Index(root, cache_dir=cache_dir).build()
    damage(cache_dir / CACHE_NAME)  # type: ignore[operator]
    index = Index(root, cache_dir=cache_dir)
    index.build()
    assert index.parsed == 4
    assert index.files == fresh_files(root)


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("version", CACHE_VERSION + 1),
        ("version", 0),
        ("python", [2, 7]),
        ("root", "/somewhere/else"),
    ],
)
def test_a_cache_of_another_format_python_or_root_is_ignored(
    root: Path, cache_dir: Path, key: str, value: object
) -> None:
    Index(root, cache_dir=cache_dir).build()
    path = cache_dir / CACHE_NAME
    data = json.loads(path.read_text(encoding="utf-8"))
    data[key] = value
    path.write_text(json.dumps(data), encoding="utf-8")
    index = Index(root, cache_dir=cache_dir)
    index.build()
    assert index.parsed == 4


def test_an_entry_that_is_not_shaped_like_one_is_parsed_again(
    root: Path, cache_dir: Path
) -> None:
    Index(root, cache_dir=cache_dir).build()
    path = cache_dir / CACHE_NAME
    data = json.loads(path.read_text(encoding="utf-8"))
    data["files"]["main.py"]["record"].pop("symbols")
    data["files"]["pkg/core.py"]["stamp"]["size"] = "big"
    data["files"]["pkg/util.py"] = "garbage"
    del data["files"]["pkg/__init__.py"]["stamp"]
    path.write_text(json.dumps(data), encoding="utf-8")
    index = Index(root, cache_dir=cache_dir)
    index.build()
    assert index.parsed == 4
    assert index.files == fresh_files(root)


def test_an_old_cache_in_the_project_is_neither_read_nor_deleted(
    root: Path, cache_dir: Path
) -> None:
    old = root / ".code-index" / "index" / "index.json"
    old.parent.mkdir(parents=True)
    old.write_text(
        json.dumps({"version": CACHE_VERSION, "files": {}}), encoding="utf-8"
    )
    index = Index(root, cache_dir=cache_dir)
    index.build()
    assert index.parsed == 4
    assert old.is_file()


def test_a_cache_directory_that_cannot_be_written_only_costs_speed(
    root: Path, tmp_path: Path
) -> None:
    blocked = tmp_path / "blocked"
    blocked.write_text("a file, not a directory", encoding="utf-8")
    index = Index(root, cache_dir=blocked)
    index.build()
    assert len(index.files) == 4
    assert not index.save()


def test_a_failed_write_leaves_the_old_cache_and_no_temporary_file(
    root: Path, cache_dir: Path
) -> None:
    index = Index(root, cache_dir=cache_dir)
    index.build()
    before = (cache_dir / CACHE_NAME).read_bytes()
    with mock.patch.object(Path, "replace", side_effect=OSError("disk full")):
        assert not index.save()
    assert (cache_dir / CACHE_NAME).read_bytes() == before
    assert [p.name for p in cache_dir.iterdir()] == [CACHE_NAME]


def test_a_rebuild_ignores_the_cache(root: Path, cache_dir: Path) -> None:
    Index(root, cache_dir=cache_dir).build()
    index = Index(root, cache_dir=cache_dir)
    index.build(rebuild=True)
    assert index.parsed == 4


def test_many_new_files_are_parsed_by_several_processes(
    root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    for number in range(12):
        write(
            root,
            f"many/m{number}.py",
            f"def f{number}() -> int:\n    return {number}\n",
        )
    expected = fresh_files(root)
    monkeypatch.setattr(index_module, "PARALLEL_FROM", 3)
    index = Index(root)
    index.build()
    assert index.parsed == len(expected)
    assert index.files == expected


# ------------------------------------------------------------------------------------------------- never stale


def test_a_stale_cache_entry_is_never_returned_after_an_edit_of_the_same_size_and_time(
    root: Path, cache_dir: Path
) -> None:
    Index(root, cache_dir=cache_dir).build()
    rewrite_in_place(root / "pkg" / "core.py", "def omega() -> int:\n    return 1\n")
    index = Index(root, cache_dir=cache_dir)
    index.build()
    assert index.parsed == 1
    assert [s["n"] for s in index.files["pkg/core.py"]["symbols"]] == ["omega"]
    assert index.files == fresh_files(root)


def test_a_cache_entry_is_not_returned_for_a_file_that_changed_while_no_one_looked(
    root: Path, cache_dir: Path
) -> None:
    Index(root, cache_dir=cache_dir).build()
    write(root, "pkg/core.py", "def beta() -> str:\n    return 'x'\n")
    write(root, "pkg/new.py", "NEW = 1\n")
    (root / "main.py").unlink()
    (root / "pkg" / "util.py").rename(root / "pkg" / "tools.py")
    index = Index(root, cache_dir=cache_dir)
    index.build()
    assert index.files == fresh_files(root)
    assert set(index.files) == {
        "pkg/__init__.py",
        "pkg/core.py",
        "pkg/new.py",
        "pkg/tools.py",
    }


def test_sync_sees_an_edit_with_another_size(root: Path) -> None:
    index = Index(root)
    index.build()
    write(
        root,
        "pkg/core.py",
        "def alpha() -> int:\n    return 1\n\n\ndef more() -> int:\n    return 2\n",
    )
    result = index.sync()
    assert (result.created, result.changed, result.deleted) == ([], ["pkg/core.py"], [])
    assert_equals_fresh(index)


def test_sync_sees_an_edit_with_the_same_size_and_the_same_modification_time(
    root: Path,
) -> None:
    index = Index(root)
    index.build()
    rewrite_in_place(root / "pkg" / "core.py", "def omega() -> int:\n    return 1\n")
    result = index.sync()
    assert result.changed == ["pkg/core.py"]
    assert [s["n"] for s in index.files["pkg/core.py"]["symbols"]] == ["omega"]
    assert_equals_fresh(index)


def test_sync_sees_an_edit_of_the_same_size_even_when_the_stamp_is_old_enough_to_be_trusted(
    root: Path,
) -> None:
    index = Index(root)
    index.build()
    # a test ages the stamps instead of waiting two seconds
    stamps = index._stamps  # pylint: disable=protected-access
    for rel, stamp in list(stamps.items()):
        stamps[rel] = dataclasses.replace(
            stamp, seen_ns=stamp.seen_ns + 3 * index_module.RACY_NS
        )
    assert not index.sync(), "an untouched project is trusted without reading"
    rewrite_in_place(root / "pkg" / "core.py", "def omega() -> int:\n    return 1\n")
    result = index.sync()
    assert result.changed == [
        "pkg/core.py"
    ], "a write changes the change time even when size and modification time are put back"
    assert_equals_fresh(index)


def test_sync_sees_created_deleted_and_renamed_files(root: Path) -> None:
    index = Index(root)
    index.build()
    write(root, "pkg/new.py", "NEW = 1\n")
    (root / "main.py").unlink()
    (root / "pkg" / "util.py").rename(root / "pkg" / "tools.py")
    result = index.sync()
    assert result.created == ["pkg/new.py", "pkg/tools.py"]
    assert result.deleted == ["main.py", "pkg/util.py"]
    assert not result.changed
    assert_equals_fresh(index)
    assert index.dotted()["pkg/tools.py"] == "pkg.tools"


def test_sync_sees_a_file_that_is_replaced_by_one_of_the_same_size_and_time(
    root: Path,
) -> None:
    index = Index(root)
    index.build()
    path = root / "pkg" / "core.py"
    before = path.stat()
    replacement = root / "pkg" / "core.py.new"
    replacement.write_text("def omega() -> int:\n    return 1\n", encoding="utf-8")
    os.utime(replacement, ns=(before.st_atime_ns, before.st_mtime_ns))
    replacement.replace(path)
    assert index.sync().changed == ["pkg/core.py"]
    assert_equals_fresh(index)


def test_sync_sees_a_file_that_changes_again_right_after_a_sync(root: Path) -> None:
    index = Index(root)
    index.build()
    path = root / "pkg" / "core.py"
    for number in range(6):
        rewrite_text = f"def a{number}() -> int:\n    return 1\n"
        write(root, "pkg/core.py", rewrite_text)
        assert index.sync().changed == ["pkg/core.py"]
        assert [s["n"] for s in index.files["pkg/core.py"]["symbols"]] == [f"a{number}"]
    assert path.read_text(encoding="utf-8").startswith("def a5")
    assert_equals_fresh(index)


def test_sync_of_a_project_without_changes_parses_and_reports_nothing(
    root: Path,
) -> None:
    index = Index(root)
    index.build()
    generation = index.generation
    with mock.patch.object(index_module, "analyse_file") as parse:
        assert not index.sync()
    parse.assert_not_called()
    assert index.generation == generation


def test_a_touched_file_is_not_a_change(root: Path) -> None:
    index = Index(root)
    index.build()
    os.utime(root / "main.py", ns=(1, 1))
    with mock.patch.object(index_module, "analyse_file") as parse:
        assert not index.sync()
    parse.assert_not_called()


def test_sync_of_an_index_that_was_never_built_builds_it(root: Path) -> None:
    index = Index(root)
    result = index.sync()
    assert result.created == sorted(index.files)
    assert_equals_fresh(index)


def test_sync_of_an_empty_project_stays_empty_and_sees_the_first_file(
    tmp_path: Path,
) -> None:
    index = Index(tmp_path)
    index.build()
    assert not index.sync()
    write(tmp_path, "first.py", "X = 1\n")
    assert index.sync().created == ["first.py"]
    assert_equals_fresh(index)


def test_sync_writes_the_cache_when_something_changed(
    root: Path, cache_dir: Path
) -> None:
    index = Index(root, cache_dir=cache_dir)
    index.build()
    write(root, "pkg/new.py", "NEW = 1\n")
    index.sync()
    later = Index(root, cache_dir=cache_dir)
    later.build()
    assert later.parsed == 0
    assert "pkg/new.py" in later.files


def test_sync_with_many_changes_equals_a_fresh_index(
    root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    index = Index(root)
    index.build()
    monkeypatch.setattr(index_module, "PARALLEL_FROM", 3)
    for number in range(10):
        write(root, f"many/m{number}.py", f"V{number} = {number}\n")
    assert len(index.sync().created) == 10
    assert_equals_fresh(index)


def test_a_file_that_cannot_be_read_does_not_break_a_sync_and_is_not_reported_again(
    root: Path,
) -> None:
    index = Index(root)
    index.build()
    path = root / "pkg" / "core.py"
    path.chmod(0)
    try:
        if os.access(path, os.R_OK):
            pytest.skip("permissions are not enforced (running as root)")
        first = index.sync()
        assert first.changed == ["pkg/core.py"]
        assert "Permission" in index.files["pkg/core.py"]["error"]
        assert not index.sync()
    finally:
        path.chmod(0o644)
    assert index.sync().changed == ["pkg/core.py"]
    assert_equals_fresh(index)


def test_the_skip_function_is_applied_again_at_every_sync(root: Path) -> None:
    hidden: set[str] = set()
    index = Index(root, skip=lambda rel: rel in hidden)
    index.build()
    hidden.add("main.py")
    assert index.sync().deleted == ["main.py"]
    hidden.clear()
    assert index.sync().created == ["main.py"]
    assert index.files == fresh_files(root)


def test_refresh_returns_the_current_record(root: Path) -> None:
    index = Index(root)
    index.build()
    unchanged = index.files["pkg/core.py"]
    assert index.refresh("pkg/core.py") is unchanged
    write(
        root,
        "pkg/core.py",
        "def omega() -> int:\n    return 1\n\n\ndef other() -> int:\n    return 2\n",
    )
    record = index.refresh("pkg/core.py")
    assert [s["n"] for s in record["symbols"]] == ["omega", "other"]
    assert_equals_fresh(index)


def test_refresh_sees_an_edit_of_the_same_size_and_time_a_new_and_a_removed_file(
    root: Path,
) -> None:
    index = Index(root)
    index.build()
    rewrite_in_place(root / "pkg" / "core.py", "def omega() -> int:\n    return 1\n")
    assert [s["n"] for s in index.refresh("pkg/core.py")["symbols"]] == ["omega"]
    write(root, "aaa.py", "A = 1\n")
    assert index.refresh("aaa.py")["variables"][0]["n"] == "A"
    assert next(iter(index.files)) == "aaa.py", "the order stays that of a fresh index"
    (root / "main.py").unlink()
    assert index.refresh("main.py")["error"] == "file not found"
    assert "main.py" not in index.files
    assert_equals_fresh(index)


def test_the_generation_and_the_derived_names_follow_every_change(root: Path) -> None:
    index = Index(root)
    index.build()
    generation = index.generation
    assert index.dotted()["pkg/util.py"] == "pkg.util"
    write(root, "pkg/extra.py", "X = 1\n")
    index.sync()
    assert index.generation > generation
    assert index.dotted()["pkg/extra.py"] == "pkg.extra"
    assert index.importers("pkg/core.py") == ["pkg/util.py"]


# ------------------------------------------------------------------------------------------------- the stamp


def test_a_young_stamp_is_never_trusted() -> None:
    info = mock.Mock(st_mtime_ns=100, st_ctime_ns=200, st_size=5, st_ino=7)
    old = Stamp(100, 200, 5, 7, "x", seen_ns=200 + index_module.RACY_NS + 1)
    young = Stamp(100, 200, 5, 7, "x", seen_ns=200 + index_module.RACY_NS)
    assert old.trusts(info)
    assert not young.trusts(info)


@pytest.mark.parametrize(
    "changed",
    [{"st_mtime_ns": 101}, {"st_ctime_ns": 201}, {"st_size": 6}, {"st_ino": 8}],
)
def test_a_stamp_is_not_trusted_when_any_file_system_value_differs(
    changed: dict[str, int],
) -> None:
    values = {
        "st_mtime_ns": 100,
        "st_ctime_ns": 200,
        "st_size": 5,
        "st_ino": 7,
        **changed,
    }
    stamp = Stamp(100, 200, 5, 7, "x", seen_ns=10**12)
    assert not stamp.trusts(mock.Mock(**values))


def test_an_unreadable_stamp_is_never_trusted() -> None:
    info = mock.Mock(st_mtime_ns=0, st_ctime_ns=0, st_size=0, st_ino=0)
    assert not Stamp.unreadable(10**12).trusts(info)
