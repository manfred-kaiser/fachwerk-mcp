# fachwerk-mcp

MCP server for Python projects, written in Python. Coding agents can only write code that has
been checked: every edit passes syntax, structure, black, isort, ruff and mypy in the same call,
and a failed check writes nothing.

```console
$ fachwerk-mcp print-config opencode     # or claude-code, codex, cursor, vscode, zed
$ claude mcp add fachwerk -- uvx fachwerk-mcp stdio
```

Requires Python 3.12+. MIT licensed.

```{toctree}
:maxdepth: 1

quickstart
write-gate
gate
python
tools
projects
architecture
security
```
