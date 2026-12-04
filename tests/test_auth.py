# Copyright 2026 The Fachwerk authors. Released under the MIT license.
"""Tokens are stored as hashes, checked in constant time and revocable at once."""

from __future__ import annotations

import json
import stat
from typing import TYPE_CHECKING

import pytest

from fachwerk_mcp.auth import Principal, StoredTokenVerifier, TokenStore
from fachwerk_mcp.settings import SettingsError

if TYPE_CHECKING:
    from pathlib import Path

    from fachwerk_mcp.storage.dirs import Dirs


def test_token_is_stored_only_as_hash_with_mode_0600(dirs: Dirs) -> None:
    store = TokenStore(dirs.token_file)
    token = store.create("laptop", "write")
    text = dirs.token_file.read_text()
    assert token not in text
    assert json.loads(text)["tokens"][0]["name"] == "laptop"
    assert stat.S_IMODE(dirs.token_file.stat().st_mode) == 0o600


def test_lookup_revoke_and_duplicate_names(dirs: Dirs) -> None:
    store = TokenStore(dirs.token_file)
    token = store.create("a", "read")
    assert store.lookup(token) is not None
    assert store.lookup(token + "x") is None
    with pytest.raises(SettingsError, match="already exists"):
        store.create("a", "read")
    assert store.revoke("a") is True
    assert store.lookup(token) is None
    assert store.revoke("a") is False


def test_broken_store_is_an_error_not_an_empty_list(dirs: Dirs) -> None:
    dirs.token_file.parent.mkdir(parents=True)
    dirs.token_file.write_text("{not json")
    with pytest.raises(SettingsError, match="token store"):
        TokenStore(dirs.token_file).names()


@pytest.mark.anyio
async def test_verifier_gives_level_and_roots(dirs: Dirs, tmp_path: Path) -> None:
    store = TokenStore(dirs.token_file)
    expected_root = str(tmp_path.resolve())
    token = store.create("ci", "write", roots=(tmp_path,))
    verifier = StoredTokenVerifier(store)
    access = await verifier.verify_token(token)
    assert access is not None
    assert (access.client_id, access.scopes) == ("ci", ["write"])
    assert access.claims == {"roots": [expected_root]}
    assert await verifier.verify_token("wrong") is None
    store.revoke("ci")
    assert await verifier.verify_token(token) is None


@pytest.mark.anyio
async def test_a_token_stored_with_the_deprecated_level_run_is_read_as_write(
    dirs: Dirs, capsys: pytest.CaptureFixture[str]
) -> None:
    store = TokenStore(dirs.token_file)
    token = store.create("old", "read")
    # what version 0.1.x wrote: the level `run`
    data = json.loads(dirs.token_file.read_text())
    data["tokens"][0]["level"] = "run"
    dirs.token_file.write_text(json.dumps(data))
    verifier = StoredTokenVerifier(store)
    first = await verifier.verify_token(token)
    second = await verifier.verify_token(token)
    assert first is not None
    assert first.scopes == ["write"]
    assert second is not None
    assert second.scopes == ["write"]
    warning = capsys.readouterr().err.strip().splitlines()
    assert len(warning) == 1  # once per process, not once per request
    assert "'run'" in warning[0]
    assert "'write'" in warning[0]


@pytest.mark.anyio
async def test_a_token_with_an_unknown_level_is_refused(dirs: Dirs) -> None:
    store = TokenStore(dirs.token_file)
    token = store.create("odd", "read")
    data = json.loads(dirs.token_file.read_text())
    data["tokens"][0]["level"] = "root"
    dirs.token_file.write_text(json.dumps(data))
    assert await StoredTokenVerifier(store).verify_token(token) is None


def test_creating_a_token_with_the_level_run_stores_write(dirs: Dirs) -> None:
    store = TokenStore(dirs.token_file)
    store.create("x", "run")
    assert store.names() == [("x", "write")]
    with pytest.raises(SettingsError, match="unknown access level"):
        store.create("y", "root")


def test_levels_include_the_lower_ones() -> None:
    assert Principal("x", "write").allows("read")
    assert Principal("x", "write").allows("write")
    assert not Principal("x", "read").allows("write")
    assert Principal("x", "read").allows("read")
