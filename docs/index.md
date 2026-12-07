# fachwerk-mcp

MCP server for Python projects, written in Python. Every edit of a coding agent is checked
before it is written: syntax, structure, ruff rules and insecure patterns can block it, ty adds
advice, and a blocked edit writes nothing. ty is set up in the project by the user.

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
measurement-0.3
python
tools
tool-interface
projects
architecture
security
```
