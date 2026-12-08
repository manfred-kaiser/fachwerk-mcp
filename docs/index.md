# fachwerk-mcp

MCP server for Python projects, written in Python. Every edit of a coding agent is checked
before it is written: syntax, structure, ruff rules and insecure patterns can block it, ty adds
advice, and a blocked edit writes nothing. ruff and ty come with the server; the project only needs its Python environment.

```console
$ fachwerk-mcp print-config opencode     # or claude-code, codex, cursor, vscode, zed
$ claude mcp add-json fachwerk '{"type":"stdio","command":"uvx","args":["fachwerk-mcp","stdio"],"alwaysLoad":true}'
```

Requires Python 3.12+. MIT licensed.

```{toctree}
:maxdepth: 1

quickstart
write-gate
gate
security-checks
ty-setup
why-ruff-and-ty
measurements
measurements-0.3
related-research
measurements-0.3-plan
python
tools
tool-interface
projects
architecture
security
```
