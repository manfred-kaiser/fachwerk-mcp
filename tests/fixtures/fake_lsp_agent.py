"""Tiny language server for the tests of the coding agent (stdio, Content-Length framing): diagnostics for lines with TYPE_ERROR, definition, references, hover, symbols.

A request for the document `crash.py` ends the process (for the test of a server that fails).
"""

import json
import sys

inp, out = sys.stdin.buffer, sys.stdout.buffer
texts = {}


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


def span(line, start=0, end=1):
    return {
        "start": {"line": line, "character": start},
        "end": {"line": line, "character": end},
    }


while (msg := read()) is not None:
    method, rid, params = msg.get("method"), msg.get("id"), msg.get("params") or {}
    uri = (params.get("textDocument") or {}).get("uri", "")
    if method == "initialize":
        write(
            {
                "jsonrpc": "2.0",
                "id": rid,
                "result": {
                    "capabilities": {
                        "diagnosticProvider": {},
                        "definitionProvider": True,
                    }
                },
            }
        )
    elif method == "textDocument/didOpen":
        texts[uri] = params["textDocument"]["text"]
    elif method == "textDocument/didClose":
        texts.pop(uri, None)
    elif method == "textDocument/diagnostic":
        if uri.endswith("crash.py"):
            sys.exit(3)
        items = [
            {
                "range": span(n, 0, 5),
                "severity": 1,
                "code": "reportGeneralTypeIssues",
                "source": "fake",
                "message": "Fake type error",
            }
            for n, line in enumerate(texts.get(uri, "").split("\n"))
            if "TYPE_ERROR" in line
        ]
        write({"jsonrpc": "2.0", "id": rid, "result": {"kind": "full", "items": items}})
    elif method == "textDocument/definition":
        write(
            {
                "jsonrpc": "2.0",
                "id": rid,
                "result": [{"uri": uri, "range": span(0, 4, 8)}],
            }
        )
    elif method == "textDocument/references":
        write(
            {
                "jsonrpc": "2.0",
                "id": rid,
                "result": [
                    {"uri": uri, "range": span(0, 4, 8)},
                    {"uri": uri, "range": span(2, 4, 8)},
                    {"uri": "file:///etc/passwd", "range": span(1, 0, 1)},
                ],
            }
        )
    elif method == "textDocument/hover" and uri.endswith("hang.py"):
        pass  # never answers (for the tests of the time limit and of the cancellation)
    elif method == "textDocument/hover" and uri.endswith("garbage.py"):
        out.write(b"Content-Length: 5\r\n\r\n{nope")  # an answer that is no JSON
        out.flush()
    elif method == "textDocument/hover":
        write(
            {
                "jsonrpc": "2.0",
                "id": rid,
                "result": {
                    "contents": {
                        "kind": "plaintext",
                        "value": "(function) headline(width: int) -> str",
                    }
                },
            }
        )
    elif method == "textDocument/documentSymbol":
        write(
            {
                "jsonrpc": "2.0",
                "id": rid,
                "result": [
                    {
                        "name": "Outer",
                        "range": span(0, 0, 9),
                        "selectionRange": span(0, 6, 11),
                        "children": [
                            {
                                "name": "inner",
                                "range": span(1, 0, 9),
                                "selectionRange": span(1, 8, 13),
                            }
                        ],
                    }
                ],
            }
        )
    elif method == "workspace/symbol":
        write(
            {
                "jsonrpc": "2.0",
                "id": rid,
                "result": [
                    {
                        "name": "Outer",
                        "location": {
                            "uri": "file://" + params.get("query", ""),
                            "range": span(0),
                        },
                    }
                ],
            }
        )
    elif method == "shutdown":
        write({"jsonrpc": "2.0", "id": rid, "result": None})
    elif method == "exit":
        break
    elif rid is not None:
        write({"jsonrpc": "2.0", "id": rid, "result": None})
