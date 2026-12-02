"""A scripted language server that behaves like ty where it matters for the client (stdio, Content-Length framing).

It is configured by environment variables (the tests pass them through `LspConfig.env`):

- `FAKE_LOG`: a file; every message the server receives is appended as one JSON line `{"method": ..., "params": ...}`.
- `FAKE_ENCODING`: `utf-8` or `utf-16` (the `positionEncoding` it announces; it counts and reports columns that way), empty: it announces none (UTF-16).
- `FAKE_PULL`: `dynamic` (default: after `initialized` it registers `textDocument/diagnostic` with `documentSelector: null`, as ty does), `static`
  (`diagnosticProvider` in `initialize`), `none` (push only: it publishes diagnostics with the document version on `didOpen`).
- `FAKE_CRASH_ON`: when a diagnostic request for a document whose address ends with this text arrives, the process writes `boom` to stderr and exits with 3;
  `FAKE_CRASH_TIMES` (default 1000) limits how many processes crash that way (counted in the file `FAKE_CRASH_FILE`).
- `FAKE_HANG_ON`: requests for a document whose address ends with this text are never answered.
- `FAKE_FAIL_ONCE`: the first `textDocument/diagnostic` request gets an error answer (once per process).
- `FAKE_NO_PROVIDERS`: a comma separated list of capabilities that are left out of `initialize` (`hierarchy`, `rename`, `willRename`, `inlay`, `fix`).
- `FAKE_FIX_TITLE`: the title of a harmless code action (default `Remove unused import`).

Diagnostics: every line that contains `TYPE_ERROR` is an error at the column of that word, counted in the negotiated encoding; every line that contains
`WARN_ONLY` is a warning. Other requests answer from the text of the open document and are written so that the tests can read the position the client sent
(`hover` says `pos=<line>:<character>`) and check the position the client reads back (`definition` points at the word `TARGET`, counted in the encoding).
"""

import json
import os
import sys

inp = sys.stdin.buffer
out = sys.stdout.buffer
env = os.environ.get

ENCODING = env("FAKE_ENCODING", "")
PULL = env("FAKE_PULL", "dynamic")
LOG = env("FAKE_LOG", "")
CRASH_ON = env("FAKE_CRASH_ON", "")
HANG_ON = env("FAKE_HANG_ON", "")
OMIT = set(filter(None, env("FAKE_NO_PROVIDERS", "").split(",")))
texts = {}
versions = {}
failed_once = False
root_uri = ""


def read():
    length = None
    while True:
        line = inp.readline()
        if not line:
            return None
        if line in (b"\r\n", b"\n"):
            break
        name, _, value = line.decode().partition(":")
        if name.lower() == "content-length":
            length = int(value)
    return json.loads(inp.read(length))


def write(msg):
    body = json.dumps(msg).encode()
    out.write(b"Content-Length: %d\r\n\r\n" % len(body) + body)
    out.flush()


def log(msg):
    if LOG:
        with open(LOG, "a", encoding="utf-8") as handle:
            handle.write(
                json.dumps({"method": msg.get("method"), "params": msg.get("params")})
                + "\n"
            )


def units(line, column):
    """Return the offset in the negotiated encoding of a column counted in characters."""
    head = line[:column]
    if ENCODING == "utf-8":
        return len(head.encode("utf-8"))
    return len(head.encode("utf-16-le")) // 2


def column_of(text, line_no, word):
    rows = text.split("\n")
    if line_no >= len(rows) or word not in rows[line_no]:
        return None
    return units(rows[line_no], rows[line_no].index(word))


def diagnostics_of(uri):
    items = []
    for number, line in enumerate(texts.get(uri, "").split("\n")):
        for word, severity, code in (
            ("TYPE_ERROR", 1, "invalid-assignment"),
            ("WARN_ONLY", 2, "possibly-unbound"),
        ):
            if word in line:
                start = units(line, line.index(word))
                items.append(
                    {
                        "range": {
                            "start": {"line": number, "character": start},
                            "end": {"line": number, "character": start + len(word)},
                        },
                        "severity": severity,
                        "code": code,
                        "source": "fake-ty",
                        "message": "Fake  problem\n  in line %d" % (number + 1),
                    }
                )
    return items


def span(line, start=0, end=1):
    return {
        "start": {"line": line, "character": start},
        "end": {"line": line, "character": end},
    }


def item(name, uri, line, kind=12):
    return {
        "name": name,
        "kind": kind,
        "detail": "pkg",
        "uri": uri,
        "range": span(line, 0, 9),
        "selectionRange": span(line, 4, 9),
    }


def capabilities():
    caps = {
        "positionEncoding": ENCODING or None,
        "definitionProvider": True,
        "referencesProvider": True,
        "hoverProvider": True,
        "documentSymbolProvider": True,
        "workspaceSymbolProvider": True,
        "implementationProvider": True,
        "signatureHelpProvider": {},
        "completionProvider": {"triggerCharacters": ["."]},
        "codeActionProvider": {},
        "documentFormattingProvider": True,
        "callHierarchyProvider": True,
        "typeHierarchyProvider": True,
        "renameProvider": {"prepareProvider": True},
        "inlayHintProvider": {},
        "workspace": {"fileOperations": {"willRename": {"filters": []}}},
    }
    if not ENCODING:
        del caps["positionEncoding"]
    if PULL == "static":
        caps["diagnosticProvider"] = {"interFileDependencies": True}
    for key, names in (
        ("hierarchy", ("callHierarchyProvider", "typeHierarchyProvider")),
        ("rename", ("renameProvider",)),
        ("inlay", ("inlayHintProvider",)),
    ):
        if key in OMIT:
            for name in names:
                caps.pop(name, None)
    if "willRename" in OMIT:
        caps["workspace"] = {}
    return caps


def maybe_crash(uri):
    if not CRASH_ON or not uri.endswith(CRASH_ON):
        return
    counter = env("FAKE_CRASH_FILE", "")
    limit = int(env("FAKE_CRASH_TIMES", "1000"))
    done = 0
    if counter and os.path.exists(counter):
        with open(counter, encoding="utf-8") as handle:
            done = int(handle.read() or 0)
    if done >= limit:
        return
    if counter:
        with open(counter, "w", encoding="utf-8") as handle:
            handle.write(str(done + 1))
    sys.stderr.write("boom: crash number %d\n" % (done + 1))
    sys.stderr.flush()
    os._exit(3)


def answer(rid, result):
    write({"jsonrpc": "2.0", "id": rid, "result": result})


def handle_request(method, rid, params):
    global failed_once, root_uri
    uri = (params.get("textDocument") or {}).get("uri", "")
    text = texts.get(uri, "")
    if method == "initialize":
        root_uri = params.get("rootUri") or ""
        answer(rid, {"capabilities": capabilities(), "serverInfo": {"name": "fake-ty"}})
    elif method == "textDocument/diagnostic":
        maybe_crash(uri)
        if HANG_ON and uri.endswith(HANG_ON):
            return
        if env("FAKE_FAIL_ONCE") and not failed_once:
            failed_once = True
            write(
                {
                    "jsonrpc": "2.0",
                    "id": rid,
                    "error": {"code": -32603, "message": "one failure"},
                }
            )
            return
        answer(rid, {"kind": "full", "items": diagnostics_of(uri)})
    elif method == "textDocument/hover":
        pos = params["position"]
        answer(
            rid,
            {
                "contents": {
                    "kind": "plaintext",
                    "value": "pos=%d:%d" % (pos["line"], pos["character"]),
                }
            },
        )
    elif method in ("textDocument/definition", "textDocument/implementation"):
        line = params["position"]["line"]
        column = column_of(text, line, "TARGET")
        found = [
            {"uri": uri, "range": span(line, column or 0, (column or 0) + 6)},
            {"uri": "file:///etc/passwd", "range": span(0, 0, 1)},
            {
                "targetUri": uri,
                "targetRange": span(line, 0, 20),
                "targetSelectionRange": span(line, column or 0, (column or 0) + 6),
            },
        ]
        answer(rid, found)
    elif method == "textDocument/references":
        answer(
            rid,
            [
                {"uri": uri, "range": span(0, 0, 3)},
                {"uri": root_uri + "/other.py", "range": span(2, 4, 8)},
                {"uri": "file:///etc/hosts", "range": span(0, 0, 1)},
            ],
        )
    elif method == "textDocument/documentSymbol":
        answer(
            rid,
            [
                {
                    "name": "Outer",
                    "kind": 5,
                    "range": span(0, 0, 9),
                    "selectionRange": span(0, 6, 11),
                    "children": [
                        {
                            "name": "inner",
                            "kind": 6,
                            "range": span(1, 0, 9),
                            "selectionRange": span(1, 8, 13),
                        }
                    ],
                }
            ],
        )
    elif method == "workspace/symbol":
        query = params.get("query", "")
        answer(
            rid,
            [
                {
                    "name": query or "Sym",
                    "kind": 5,
                    "location": {"uri": root_uri + "/found.py", "range": span(3, 0, 5)},
                },
                {
                    "name": "Foreign",
                    "kind": 5,
                    "location": {
                        "uri": "file:///usr/lib/other.py",
                        "range": span(0, 0, 1),
                    },
                },
            ],
        )
    elif method == "textDocument/signatureHelp":
        answer(
            rid,
            {
                "signatures": [
                    {
                        "label": "(x: int, y: str) -> bool",
                        "documentation": {"kind": "markdown", "value": "Does it."},
                        "parameters": [{"label": "x: int"}, {"label": [9, 15]}],
                    }
                ],
                "activeSignature": 0,
                "activeParameter": 1,
            },
        )
    elif method == "textDocument/completion":
        trigger = (params.get("context") or {}).get("triggerCharacter", "")
        answer(
            rid,
            {
                "isIncomplete": False,
                "items": [
                    {"label": "attr" + trigger, "kind": 5, "detail": "int"},
                    {"label": "method", "kind": 2},
                ],
            },
        )
    elif method == "textDocument/inlayHint":
        answer(
            rid,
            [
                {
                    "position": {"line": 0, "character": 1},
                    "label": [{"value": ": "}, {"value": "int"}],
                    "kind": 1,
                },
                {"position": {"line": 1, "character": 0}, "label": "x=", "kind": 2},
            ],
        )
    elif method == "textDocument/prepareCallHierarchy":
        answer(rid, [item("target", uri, 0)])
    elif method == "callHierarchy/incomingCalls":
        answer(
            rid,
            [
                {
                    "from": item("caller", root_uri + "/caller.py", 4),
                    "fromRanges": [span(5, 4, 10)],
                },
                {"from": item("outside", "file:///usr/lib/x.py", 4), "fromRanges": []},
            ],
        )
    elif method == "callHierarchy/outgoingCalls":
        answer(
            rid,
            [
                {
                    "to": item("callee", root_uri + "/callee.py", 2),
                    "fromRanges": [span(0, 4, 10)],
                }
            ],
        )
    elif method == "textDocument/prepareTypeHierarchy":
        answer(rid, [item("Base", uri, 0, 5)])
    elif method == "typeHierarchy/subtypes":
        child = item("Child", root_uri + "/child.py", 1, 5)
        answer(rid, [child, dict(child), item("Other", root_uri + "/child.py", 8, 5)])
    elif method == "typeHierarchy/supertypes":
        answer(rid, [item("object", "file:///usr/lib/typeshed/builtins.pyi", 100, 5)])
    elif method == "textDocument/rename":
        new = params["newName"]
        answer(
            rid,
            {
                "changes": {
                    uri: [{"range": span(0, 0, 3), "newText": new}],
                    root_uri + "/other.py": [{"range": span(2, 4, 8), "newText": new}],
                    "file:///etc/hosts": [{"range": span(0, 0, 1), "newText": new}],
                }
            },
        )
    elif method == "workspace/willRenameFiles":
        files = params["files"]
        answer(
            rid,
            {
                "documentChanges": [
                    {
                        "textDocument": {"uri": root_uri + "/user.py", "version": None},
                        "edits": [{"range": span(0, 5, 10), "newText": "new.name"}],
                    },
                    {
                        "kind": "rename",
                        "oldUri": files[0]["oldUri"],
                        "newUri": files[0]["newUri"],
                    },
                    {"kind": "delete", "uri": "file:///etc/hosts"},
                ]
            },
        )
    elif method == "textDocument/formatting":
        answer(
            rid,
            [
                {
                    "range": {
                        "start": {"line": 0, "character": 0},
                        "end": {"line": len(text.split("\n")), "character": 0},
                    },
                    "newText": text.replace("  ", " "),
                }
            ],
        )
    elif method == "textDocument/codeAction":
        only = (params.get("context") or {}).get("only") or []
        actions = []
        if not only or "quickfix" in only:
            actions += [
                {
                    "title": "Ignore `invalid-assignment` for this line",
                    "kind": "quickfix",
                    "edit": {
                        "changes": {
                            uri: [
                                {
                                    "range": span(0, 99, 99),
                                    "newText": "  # ty: ignore[invalid-assignment]",
                                }
                            ]
                        }
                    },
                },
                {
                    "title": "Disable for this line",
                    "kind": "quickfix",
                    "edit": {
                        "changes": {
                            uri: [
                                {"range": span(0, 99, 99), "newText": "  # noqa: F401"}
                            ]
                        }
                    },
                },
                {
                    "title": env("FAKE_FIX_TITLE", "Remove unused import"),
                    "kind": "quickfix",
                    "edit": {
                        "changes": {
                            uri: [{"range": span(0, 0, 0), "newText": "# fixed\n"}]
                        }
                    },
                },
                {
                    "title": "Quiet it",
                    "kind": "quickfix",
                    "edit": {
                        "changes": {
                            uri: [
                                {
                                    "range": span(1, 99, 99),
                                    "newText": "  # type: ignore",
                                }
                            ]
                        }
                    },
                },
            ]
        if "fix" not in OMIT and (
            not only or any(k.startswith("source.") for k in only)
        ):
            actions.append(
                {
                    "title": "Fix all",
                    "kind": "source.fixAll.ruff",
                    "edit": {
                        "changes": {
                            uri: [{"range": span(0, 0, 0), "newText": "# fixed all\n"}]
                        }
                    },
                }
            )
        answer(rid, actions)
    elif method == "shutdown":
        answer(rid, None)
    else:
        write(
            {
                "jsonrpc": "2.0",
                "id": rid,
                "error": {"code": -32601, "message": "unknown " + str(method)},
            }
        )


def handle_notification(method, params):
    uri = (params.get("textDocument") or {}).get("uri", "")
    if method == "textDocument/didOpen":
        document = params["textDocument"]
        texts[uri] = document["text"]
        versions[uri] = document["version"]
        if PULL == "none":
            maybe_crash(uri)
            write(
                {
                    "jsonrpc": "2.0",
                    "method": "textDocument/publishDiagnostics",
                    "params": {
                        "uri": uri,
                        "version": document["version"],
                        "diagnostics": diagnostics_of(uri),
                    },
                }
            )
    elif method == "textDocument/didClose":
        texts.pop(uri, None)
        if PULL == "none":
            # a server clears the diagnostics of a closed document: an empty push for the version that is gone
            write(
                {
                    "jsonrpc": "2.0",
                    "method": "textDocument/publishDiagnostics",
                    "params": {
                        "uri": uri,
                        "version": versions.get(uri),
                        "diagnostics": [],
                    },
                }
            )
    elif method == "initialized" and PULL == "dynamic":
        write(
            {
                "jsonrpc": "2.0",
                "id": "reg1",
                "method": "client/registerCapability",
                "params": {
                    "registrations": [
                        {
                            "id": "diag-1",
                            "method": "textDocument/diagnostic",
                            "registerOptions": {
                                "documentSelector": None,
                                "identifier": "fake-ty",
                                "interFileDependencies": True,
                            },
                        }
                    ]
                },
            }
        )
    elif method == "exit":
        sys.exit(0)


while (msg := read()) is not None:
    log(msg)
    method, rid = msg.get("method"), msg.get("id")
    if method is None:
        continue  # a response of the client to a request of ours
    if rid is None:
        handle_notification(method, msg.get("params") or {})
    else:
        handle_request(method, rid, msg.get("params") or {})
