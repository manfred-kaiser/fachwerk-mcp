# Architecture and transports

![OpenCode, Claude Code and other MCP clients connect over stdio or HTTP to one fachwerk-mcp server. The server holds a registry of allowed projects, a symbol index, ruff, ty as language server and a sandbox, and works on several Python projects.](_static/architecture.svg)

## Transports

| Transport | Use it when | Notes |
|---|---|---|
| **stdio** (default) | the client starts the server itself | zero configuration, the project is the working directory; every client gets its own process |
| **Streamable HTTP** (`serve`) | one server for several clients and projects | one process shares index and language servers and keeps the global language-server budget; binds to `127.0.0.1`, checks `Host` and `Origin` against DNS rebinding, bearer token required |

The current protocol revision (2026-07-28) has no sessions, so the server keeps no
per-connection state. State belongs to the **project**, not to the connection. The SDK also
serves clients that still speak 2025-11-25.
