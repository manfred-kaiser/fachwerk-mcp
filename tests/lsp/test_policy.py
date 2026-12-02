# Copyright 2026 The Fachwerk authors. Released under the MIT license.
"""What may pass to and from a language server: methods, addresses inside the root, no edits applied by the server."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

import pytest

from fachwerk_mcp.lsp import policy

if TYPE_CHECKING:
    from pathlib import Path


@pytest.fixture
def root(tmp_path: Path) -> str:
    folder = tmp_path / "proj"
    folder.mkdir()
    return str(folder.resolve())


def test_methods_allowed() -> None:
    assert policy.method_allowed("textDocument/hover", request=True)
    assert policy.method_allowed("initialize", request=True)
    assert policy.method_allowed("workspace/willRenameFiles", request=True)
    assert policy.method_allowed("workspace/didChangeWatchedFiles", request=False)
    assert not policy.method_allowed("workspace/didChangeWatchedFiles", request=True)
    assert not policy.method_allowed("workspace/executeCommand", request=True)
    assert not policy.method_allowed("workspace/applyEdit", request=False)
    assert not policy.method_allowed(None, request=True)
    assert not policy.method_allowed("textDocument/" + "x" * 100, request=True)


def test_uri_to_path_accepts_only_local_files() -> None:
    assert policy.uri_to_path("file:///a/b%20c.py") == "/a/b c.py"
    assert policy.uri_to_path("file://localhost/a/b.py") == "/a/b.py"
    assert policy.uri_to_path("file:///a/../b.py") == "/b.py"
    for bad in (
        "http://x/a.py",
        "file://host/a.py",
        "file:relative.py",
        "file:///a?q=1",
        "file:///a%00b",
        42,
        None,
    ):
        assert policy.uri_to_path(bad) is None


def test_path_roundtrip() -> None:
    uri = policy.path_to_uri("/a/b c/é.py")
    assert uri.startswith("file:///a/b%20c/")
    assert policy.uri_to_path(uri) == "/a/b c/é.py"


def test_inside_resolves_links(tmp_path: Path, root: str) -> None:
    outside = tmp_path / "outside"
    outside.mkdir()
    (tmp_path / "proj" / "link").symlink_to(outside)
    assert policy.inside(root, root)
    assert policy.inside(root + "/sub/file.py", root)
    assert not policy.inside(root + "-other/file.py", root)
    assert not policy.inside(root + "/link/file.py", root)


def test_check_client_accepts_questions_about_files_inside(root: str) -> None:
    message = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "textDocument/definition",
        "params": {"textDocument": {"uri": policy.path_to_uri(root + "/a.py")}},
    }
    assert policy.check_client(message, root) == "request"
    note = {"jsonrpc": "2.0", "method": "initialized", "params": {}}
    assert policy.check_client(note, root) == "notification"


@pytest.mark.parametrize(
    "message",
    [
        {"id": 1, "result": None},
        {"id": 1, "method": "workspace/applyEdit", "params": {}},
        {"id": 1, "method": "textDocument/hover", "params": 5},
        {"id": True, "method": "textDocument/hover", "params": {}},
        {
            "id": 1,
            "method": "textDocument/hover",
            "params": {"textDocument": {"uri": "file:///etc/passwd"}},
        },
        {
            "id": 1,
            "method": "textDocument/hover",
            "params": {"textDocument": {"uri": "http://example.com/a.py"}},
        },
    ],
)
def test_check_client_rejects(message: dict[str, Any], root: str) -> None:
    with pytest.raises(policy.Rejected):
        policy.check_client(message, root)


def test_check_client_limits_the_depth(root: str) -> None:
    deep: dict[str, Any] = {}
    node = deep
    for _ in range(policy.MAX_DEPTH + 5):
        node["x"] = {}
        node = node["x"]
    with pytest.raises(policy.Rejected) as raised:
        policy.check_client(
            {"id": 1, "method": "textDocument/hover", "params": deep}, root
        )
    assert raised.value.code == policy.ERR_INVALID_PARAMS


def test_initialize_keeps_only_the_capabilities(root: str) -> None:
    message = {
        "id": 1,
        "method": "initialize",
        "params": {"capabilities": {}, "rootUri": "file:///etc"},
    }
    assert policy.check_client(message, root) == "request"


def test_clean_result_drops_places_outside(root: str) -> None:
    inside = policy.path_to_uri(root + "/a.py")
    result = [
        {"uri": inside, "range": 1},
        {"uri": "file:///etc/passwd", "range": 2},
        {"targetUri": "file:///etc/passwd"},
        None,
    ]
    cleaned = policy.clean_result(result, root)
    assert cleaned == [{"uri": inside, "range": 1}, None]
    changes = {"changes": {inside: [1], "file:///etc/passwd": [2]}}
    assert policy.clean_result(changes, root) == {"changes": {inside: [1]}}
    assert policy.clean_result({"uri": "file:///etc/passwd"}, root) is None


def test_server_notifications(root: str) -> None:
    inside = policy.path_to_uri(root + "/a.py")
    good = {"method": "textDocument/publishDiagnostics", "params": {"uri": inside}}
    assert policy.check_server_notification(good, root) == good
    outside = {
        "method": "textDocument/publishDiagnostics",
        "params": {"uri": "file:///etc/x"},
    }
    assert policy.check_server_notification(outside, root) is None
    assert (
        policy.check_server_notification({"method": "evil/notification"}, root) is None
    )


def test_settings_for_walks_into_tables() -> None:
    settings = {"python": {"analysis": {"mode": "strict"}}}
    assert policy.settings_for(settings, "python.analysis") == {"mode": "strict"}
    assert policy.settings_for(settings, "python.analysis.mode") == "strict"
    assert policy.settings_for(settings, "other") == {}
    assert policy.settings_for(settings, None) == settings
    assert policy.settings_for(settings, "") == settings


def test_server_requests_are_answered_here(root: str) -> None:
    def ask(method: str, params: object = None) -> dict[str, Any]:
        return policy.answer_server_request(
            {"id": 7, "method": method, "params": params},
            {"ty": {"a": 1}},
            root,
        )

    configuration = ask("workspace/configuration", {"items": [{"section": "ty"}, {}]})
    assert configuration["result"] == [{"a": 1}, {"ty": {"a": 1}}]
    for method in (
        "client/registerCapability",
        "client/unregisterCapability",
        "window/workDoneProgress/create",
    ):
        assert ask(method)["result"] is None
    folders = ask("workspace/workspaceFolders")["result"]
    assert folders[0]["uri"] == policy.path_to_uri(root)
    edit = ask("workspace/applyEdit", {"edit": {}})
    assert edit["result"]["applied"] is False
    unknown = ask("window/showDocument", {"uri": "file:///etc/passwd"})
    assert unknown["error"]["code"] == policy.ERR_METHOD_NOT_FOUND
    assert unknown["id"] == 7
