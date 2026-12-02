# Copyright 2026 The Fachwerk authors. Released under the MIT license.
"""What may pass between a client and a language server: allowed methods and `file:` addresses inside the root (pure functions, no I/O except `realpath`).

A message that reaches a language server is not trusted: it may ask the questions of an IDE (`textDocument/*`, a few more) about files below the root of
the project. Everything else is dropped, and what the server asks of its client is answered here (`answer_server_request`): the server may not make the
client apply edits or open documents.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any
from urllib.parse import quote, unquote, urlsplit

MAX_DEPTH = 40
MAX_METHOD = 80
MAX_URI = 4096
CLIENT_REQUESTS = frozenset(
    {
        "initialize",
        "shutdown",
        "completionItem/resolve",
        "codeAction/resolve",
        "inlayHint/resolve",
        "callHierarchy/incomingCalls",
        "callHierarchy/outgoingCalls",
        "typeHierarchy/subtypes",
        "typeHierarchy/supertypes",
        "workspace/symbol",
        "workspace/willRenameFiles",
    },
)
CLIENT_NOTIFICATIONS = frozenset(
    {
        "initialized",
        "exit",
        "$/cancelRequest",
        "workspace/didChangeConfiguration",
        "workspace/didChangeWatchedFiles",
    },
)
SERVER_NOTIFICATIONS = frozenset(
    {"textDocument/publishDiagnostics", "window/showMessage"},
)
ERR_METHOD_NOT_FOUND = -32601
ERR_INVALID_PARAMS = -32602
MSG_OUTSIDE = "address outside the workspace"
URI_KEYS = ("uri", "targeturi", "rooturi", "olduri", "newuri")


class Rejected(Exception):  # noqa: N818 - not an error of the program but a verdict
    """A message is not allowed to pass; `code` is the JSON-RPC error code for a request."""

    def __init__(self, message: str, code: int = ERR_METHOD_NOT_FOUND) -> None:
        """Remember the reason and the error code."""
        super().__init__(message)
        self.code = code


def method_allowed(method: object, *, request: bool) -> bool:
    """Tell whether a client may send this method (as a request or as a notification)."""
    if not isinstance(method, str) or not method or len(method) > MAX_METHOD:
        return False
    if method.startswith("textDocument/"):
        return True
    return method in (CLIENT_REQUESTS if request else CLIENT_NOTIFICATIONS)


def uri_to_path(uri: object) -> str | None:
    """Return the normalized absolute path of a `file:` address, or None for anything else (other schemes, a host, a relative or odd path)."""
    if not isinstance(uri, str) or len(uri) > MAX_URI:
        return None
    try:
        parts = urlsplit(uri)
    except ValueError:
        return None
    if parts.scheme != "file" or parts.netloc not in ("", "localhost") or parts.query:
        return None
    path = unquote(parts.path)
    if not path.startswith("/") or "\0" in path:
        return None
    return os.path.normpath(path)


def inside(path: str, root: str) -> bool:
    """Tell whether `path` lies in `root` (or is it), after resolving links (a link inside the root that points out is outside)."""
    root = os.path.realpath(root)
    real = os.path.realpath(path)
    return real == root or real.startswith(root.rstrip(os.sep) + os.sep)


def uri_ok(uri: object, root: str) -> bool:
    """Tell whether `uri` is a `file:` address of a place inside the root."""
    path = uri_to_path(uri)
    return path is not None and inside(path, root)


def path_to_uri(path: str) -> str:
    """Return the `file:` address of an absolute path."""
    return "file://" + quote(path, safe="/")


def _value_ok(key: object, item: object, root: str) -> bool:
    """Tell whether a map entry is harmless: a root path or an address (by key name or by looking like one) must lie inside the root."""
    low = str(key).lower()
    if isinstance(item, str) and low == "rootpath":
        return inside(os.path.normpath(item), root)
    if isinstance(item, str) and (low in URI_KEYS or item.startswith("file:")):
        return uri_ok(item, root)
    return not (isinstance(key, str) and key.startswith("file:")) or uri_ok(key, root)


def _walk(value: Any, root: str, depth: int = 0) -> None:  # noqa: ANN401 - JSON
    """Raise `Rejected` when a value holds an address outside the root or nests too deep."""
    if depth > MAX_DEPTH:
        msg = "message nested too deep"
        raise Rejected(msg, ERR_INVALID_PARAMS)
    if isinstance(value, dict):
        for key, item in value.items():
            if not _value_ok(key, item, root):
                raise Rejected(MSG_OUTSIDE, ERR_INVALID_PARAMS)
            _walk(item, root, depth + 1)
    elif isinstance(value, list):
        for item in value:
            _walk(item, root, depth + 1)


def check_client(message: dict[str, Any], root: str) -> str:
    """Check a message for the server; return its kind (`request` or `notification`) or raise `Rejected`.

    Responses of the client (to requests of the server) never pass: the server's requests are answered here.
    """
    method = message.get("method")
    if method is None:
        msg = "responses of the client are not forwarded"
        raise Rejected(msg)
    is_request = "id" in message
    if not method_allowed(method, request=is_request):
        msg = f"method not allowed: {str(method)[:60]}"
        raise Rejected(msg)
    params = message.get("params")
    if params is not None and not isinstance(params, (dict, list)):
        msg = "invalid params"
        raise Rejected(msg, ERR_INVALID_PARAMS)
    if is_request and (
        isinstance(message["id"], bool) or not isinstance(message["id"], (int, str))
    ):
        msg = "invalid id"
        raise Rejected(msg, ERR_INVALID_PARAMS)
    if method == "initialize" and isinstance(params, dict):
        params = {
            "capabilities": params.get("capabilities"),
        }  # root and options are the hub's own
    _walk(params, root)
    return "request" if is_request else "notification"


def clean_result(value: Any, root: str, depth: int = 0) -> Any:  # noqa: ANN401 - JSON
    """Return a result of the server without the places outside the root (list entries and map keys are dropped, a single place becomes null)."""
    if depth > MAX_DEPTH:
        return None
    if isinstance(value, list):
        out = []
        for item in value:
            cleaned = clean_result(item, root, depth + 1)
            if cleaned is not None or item is None:
                out.append(cleaned)
        return out
    if isinstance(value, dict):
        for key in ("uri", "targetUri"):
            if isinstance(value.get(key), str) and not uri_ok(value[key], root):
                return None
        return {
            k: clean_result(v, root, depth + 1)
            for k, v in value.items()
            if not (
                isinstance(k, str) and k.startswith("file:") and not uri_ok(k, root)
            )
        }
    return value


def check_server_notification(
    message: dict[str, Any],
    root: str,
) -> dict[str, Any] | None:
    """Return the notification of the server for the client, or None when it must not pass (method not in the list, address outside the root)."""
    if message.get("method") not in SERVER_NOTIFICATIONS:
        return None
    params = message.get("params")
    if message["method"] == "textDocument/publishDiagnostics" and (
        not isinstance(params, dict) or not uri_ok(params.get("uri"), root)
    ):
        return None
    return message


def settings_for(
    settings: dict[str, Any],
    section: object,
) -> Any:  # noqa: ANN401 - JSON
    """Return the part of the configured settings a `workspace/configuration` item asks for (`a.b` walks into tables); `{}` when there is none."""
    if not isinstance(section, str) or not section:
        return settings
    node: Any = settings
    for name in section.split("."):
        if not isinstance(node, dict) or name not in node:
            return {}
        node = node[name]
    return node


def answer_server_request(
    message: dict[str, Any],
    settings: dict[str, Any],
    root: str,
) -> dict[str, Any]:
    """Return the response to a request of the server; it is answered here and never passed on.

    Edits (`workspace/applyEdit`) and showing documents (`window/showDocument`) are refused; capabilities and progress are accepted.
    """
    method = message.get("method")
    reply: dict[str, Any] = {"jsonrpc": "2.0", "id": message.get("id")}
    if method == "workspace/configuration":
        params = message.get("params")
        items = params.get("items") if isinstance(params, dict) else None
        reply["result"] = [
            settings_for(
                settings,
                item.get("section") if isinstance(item, dict) else None,
            )
            for item in (items if isinstance(items, list) else [])
        ]
    elif method in (
        "client/registerCapability",
        "client/unregisterCapability",
        "window/workDoneProgress/create",
    ):
        reply["result"] = None
    elif method == "workspace/workspaceFolders":
        reply["result"] = [
            {
                "uri": path_to_uri(root),
                "name": Path(root).name or "root",
            },
        ]
    elif method == "workspace/applyEdit":
        reply["result"] = {
            "applied": False,
            "failureReason": "the client does not apply edits of a language server",
        }
    else:
        reply["error"] = {
            "code": ERR_METHOD_NOT_FOUND,
            "message": "not supported by the client",
        }
    return reply
