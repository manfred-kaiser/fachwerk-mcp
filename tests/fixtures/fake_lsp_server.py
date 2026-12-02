"""Tiny fake language server for tests (stdio, Content-Length framing).

Modes by argument: normal (default), `garbage` (broken header after initialize), `huge` (announces a huge body),
`silent` (never answers requests), `die` (exits after initialize), `bridge` (for the WebSocket bridge: diagnostics on didOpen, requests to the client,
definition with a place outside the root, shows what the client answered),
`register` (like ty: after `initialized` it asks the client for `client/registerCapability` of `textDocument/diagnostic`, `workspace/configuration`,
`window/workDoneProgress/create` and an unknown method, reports the answers and `workspace/didChangeWatchedFiles` as `window/showMessage`; the request
`test/unregister` withdraws the registration), `stderr` (writes 300 lines to stderr before it answers `initialize`; `test/crash` writes `boom` and exits 7).
"""

import json
import sys

mode = sys.argv[1] if len(sys.argv) > 1 else "normal"
inp = sys.stdin.buffer
out = sys.stdout.buffer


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


root_uri = ""

if mode == "stderr":
    for number in range(300):
        sys.stderr.write("stderr line %d\n" % number)
    sys.stderr.flush()


def say(text):
    write(
        {
            "jsonrpc": "2.0",
            "method": "window/showMessage",
            "params": {"type": 3, "message": text},
        }
    )


while (msg := read()) is not None:
    method, rid = msg.get("method"), msg.get("id")
    if mode == "bridge":
        if method is None:  # a response of the client to a request of ours
            say("response " + json.dumps(msg, sort_keys=True))
            continue
        if method == "initialize":
            root_uri = (msg.get("params") or {}).get("rootUri") or ""
            say("rootUri " + root_uri)
        elif method == "initialized":
            say("initialized")
            write(
                {
                    "jsonrpc": "2.0",
                    "id": "cfg1",
                    "method": "workspace/configuration",
                    "params": {"items": [{"section": "python.analysis"}]},
                }
            )
        elif method == "textDocument/didOpen":
            uri = msg["params"]["textDocument"]["uri"]
            write(
                {
                    "jsonrpc": "2.0",
                    "method": "textDocument/publishDiagnostics",
                    "params": {
                        "uri": uri,
                        "diagnostics": [
                            {
                                "range": {
                                    "start": {"line": 0, "character": 0},
                                    "end": {"line": 0, "character": 3},
                                },
                                "severity": 1,
                                "message": "fake problem",
                            }
                        ],
                    },
                }
            )
            write(
                {
                    "jsonrpc": "2.0",
                    "method": "textDocument/publishDiagnostics",
                    "params": {"uri": "file:///etc/passwd", "diagnostics": []},
                }
            )
            write(
                {
                    "jsonrpc": "2.0",
                    "id": "edit1",
                    "method": "workspace/applyEdit",
                    "params": {"edit": {"changes": {}}},
                }
            )
            write(
                {
                    "jsonrpc": "2.0",
                    "id": "show1",
                    "method": "window/showDocument",
                    "params": {"uri": "file:///etc/passwd"},
                }
            )
            write({"jsonrpc": "2.0", "method": "evil/notification", "params": {}})
        elif method == "textDocument/didClose":
            say("didClose " + msg["params"]["textDocument"]["uri"])
        elif method == "textDocument/definition":
            write(
                {
                    "jsonrpc": "2.0",
                    "id": rid,
                    "result": [
                        {
                            "uri": root_uri + "/target.py",
                            "range": {
                                "start": {"line": 1, "character": 0},
                                "end": {"line": 1, "character": 1},
                            },
                        },
                        {
                            "uri": "file:///etc/passwd",
                            "range": {
                                "start": {"line": 0, "character": 0},
                                "end": {"line": 0, "character": 1},
                            },
                        },
                    ],
                }
            )
            continue
        elif method == "textDocument/crash":
            sys.exit(7)
        elif method == "workspace/executeCommand":
            say("EXECUTED")
        elif method == "shutdown":
            write({"jsonrpc": "2.0", "id": rid, "result": None})
            continue
    if mode == "register":
        if method is None:  # a response of the client to a request of ours
            say("response " + json.dumps(msg, sort_keys=True))
            continue
        if method == "initialized":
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
                                "registerOptions": {"interFileDependencies": True},
                            }
                        ]
                    },
                }
            )
            write(
                {
                    "jsonrpc": "2.0",
                    "id": "cfg1",
                    "method": "workspace/configuration",
                    "params": {"items": [{"section": "ty"}, {}]},
                }
            )
            write(
                {
                    "jsonrpc": "2.0",
                    "id": "wd1",
                    "method": "window/workDoneProgress/create",
                    "params": {"token": "t1"},
                }
            )
            write(
                {"jsonrpc": "2.0", "id": "unk1", "method": "evil/request", "params": {}}
            )
        elif method == "workspace/didChangeWatchedFiles":
            say("watched " + json.dumps(msg["params"], sort_keys=True))
        elif method == "test/unregister":
            write(
                {
                    "jsonrpc": "2.0",
                    "id": "unreg1",
                    "method": "client/unregisterCapability",
                    "params": {
                        "unregisterations": [
                            {"id": "diag-1", "method": "textDocument/diagnostic"}
                        ]
                    },
                }
            )
            write({"jsonrpc": "2.0", "id": rid, "result": "done"})
            continue
    if mode == "stderr" and method == "test/crash":
        sys.stderr.write("boom\n")
        sys.stderr.flush()
        sys.exit(7)
    if rid is None:
        if method == "exit":
            break
        continue
    if mode == "silent":
        continue
    if method == "initialize":
        write(
            {
                "jsonrpc": "2.0",
                "id": rid,
                "result": {
                    "capabilities": {
                        "completionProvider": {},
                        "definitionProvider": True,
                    }
                },
            }
        )
        if mode == "garbage":
            out.write(b"Bogus header\r\n\r\n")
            out.flush()
        elif mode == "huge":
            out.write(b"Content-Length: 999999999\r\n\r\n")
            out.flush()
        elif mode == "die":
            sys.exit(3)
    elif method == "textDocument/completion":
        write(
            {
                "jsonrpc": "2.0",
                "method": "window/logMessage",
                "params": {"message": "completing"},
            }
        )
        write(
            {
                "jsonrpc": "2.0",
                "id": rid,
                "result": [{"label": "print"}, {"label": "pass"}],
            }
        )
    elif method == "shutdown":
        write({"jsonrpc": "2.0", "id": rid, "result": None})
    else:
        write(
            {
                "jsonrpc": "2.0",
                "id": rid,
                "error": {"code": -32601, "message": "unknown " + str(method)},
            }
        )
