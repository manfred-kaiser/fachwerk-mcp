# Copyright 2026 The Fachwerk authors. Released under the MIT license.
"""The symbol cache keeps rows by file name and text hash, per server command."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

from fachwerk_mcp.code.symcache import CACHE_NAME, MAX_ENTRIES, SymbolCache

if TYPE_CHECKING:
    from pathlib import Path


def test_rows_come_back_for_the_same_text_file_and_server_only(tmp_path: Path) -> None:
    cache = SymbolCache(tmp_path, "basedpyright --stdio")
    assert cache.get("a.py", "x = 1\n") is None
    assert cache.put("a.py", "x = 1\n", "L1 x")
    assert cache.get("a.py", "x = 1\n") == "L1 x"
    assert cache.get("a.py", "x = 2\n") is None  # another text
    assert cache.get("b.py", "x = 1\n") is None  # another file
    assert SymbolCache(tmp_path, "other").get("a.py", "x = 1\n") is None
    assert (tmp_path / CACHE_NAME).stat().st_mode & 0o777 == 0o600


def test_the_oldest_entries_go_first_and_a_broken_file_is_ignored(
    tmp_path: Path,
) -> None:
    cache = SymbolCache(tmp_path, "s")
    for number in range(MAX_ENTRIES + 5):
        cache.put(f"f{number}.py", "t", "rows")
    assert cache.get("f0.py", "t") is None
    assert cache.get(f"f{MAX_ENTRIES + 4}.py", "t") == "rows"
    (tmp_path / CACHE_NAME).write_text("{broken", encoding="utf-8")
    assert cache.get("f9.py", "t") is None
    assert cache.put("f9.py", "t", "again")
    assert cache.get("f9.py", "t") == "again"


def test_the_directory_is_created_and_no_temporary_file_stays(tmp_path: Path) -> None:
    directory = tmp_path / "deep" / "cache"
    cache = SymbolCache(directory, "s")
    assert cache.put("a.py", "", "rows")
    assert cache.get("a.py", "") == "rows"
    assert [item.name for item in directory.iterdir()] == [CACHE_NAME]


def test_putting_again_moves_the_entry_to_the_end(tmp_path: Path) -> None:
    cache = SymbolCache(tmp_path, "s")
    for number in range(MAX_ENTRIES):
        cache.put(f"f{number}.py", "t", "rows")
    cache.put("f0.py", "t", "fresh")  # now the newest
    cache.put("extra.py", "t", "rows")  # pushes out f1, not f0
    assert cache.get("f0.py", "t") == "fresh"
    assert cache.get("f1.py", "t") is None


def test_unicode_and_lone_surrogates_in_the_text_do_not_fail(tmp_path: Path) -> None:
    cache = SymbolCache(tmp_path, "s")
    assert cache.put("u.py", "name = 'Grüße ☃'\n", "rows")
    assert cache.get("u.py", "name = 'Grüße ☃'\n") == "rows"
    assert cache.put(
        "s.py", "x = '\udc80'\n", "rows"
    )  # `key` replaces what cannot be encoded
    assert cache.get("s.py", "x = '\udc80'\n") == "rows"


def test_wrong_shapes_of_the_cache_file_are_ignored(tmp_path: Path) -> None:
    cache = SymbolCache(tmp_path, "s")
    path = tmp_path / CACHE_NAME
    for content in (
        "[]",
        '{"version": 99, "server": "s", "entries": {}}',
        '{"version": 1, "server": "s", "entries": []}',
        "",
    ):
        path.write_text(content, encoding="utf-8")
        assert cache.get("a.py", "x") is None
    key = SymbolCache.key("a.py", "x")
    row = {"version": 1, "server": "s", "entries": {key: 5}}
    path.write_text(json.dumps(row), encoding="utf-8")
    assert cache.get("a.py", "x") is None  # a non-text row is dropped


def test_an_unwritable_place_gives_false(tmp_path: Path) -> None:
    blocker = tmp_path / "file"
    blocker.write_text("x", encoding="utf-8")
    assert SymbolCache(blocker / "sub", "s").put("a.py", "x", "rows") is False
