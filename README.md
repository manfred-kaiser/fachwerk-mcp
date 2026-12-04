<p align="center">
  <img src="https://raw.githubusercontent.com/manfred-kaiser/fachwerk-mcp/main/docs/_static/icon.svg" width="96" height="96" alt="fachwerk-mcp">
</p>

<h1 align="center">fachwerk-mcp</h1>

<p align="center">
  <strong>An MCP server that checks Python changes before your coding agent writes them.</strong><br>
  Beta · tested on Linux
</p>

<p align="center">
  <a href="https://pypi.org/project/fachwerk-mcp"><img src="https://img.shields.io/pypi/v/fachwerk-mcp" alt="PyPI"></a>
  <a href="https://pypi.org/project/fachwerk-mcp"><img src="https://img.shields.io/pypi/pyversions/fachwerk-mcp" alt="Python versions"></a>
  <a href="https://github.com/manfred-kaiser/fachwerk-mcp/actions/workflows/ci.yml"><img src="https://github.com/manfred-kaiser/fachwerk-mcp/actions/workflows/ci.yml/badge.svg" alt="CI"></a>
  <a href="https://github.com/manfred-kaiser/fachwerk-mcp/blob/main/LICENSE"><img src="https://img.shields.io/github/license/manfred-kaiser/fachwerk-mcp" alt="License"></a>
</p>

<p align="center">
  <img src="https://raw.githubusercontent.com/manfred-kaiser/fachwerk-mcp/main/docs/_static/demo.svg" width="760" alt="Demo: a change of four edits in three files uses yaml.load. The answer names the rule S506, the line and the safe alternative, and nothing is written. With yaml.safe_load all three files are written, with an advice about an unused variable.">
</p>

## Quick start

Needs Python 3.12+, [uv](https://docs.astral.sh/uv/getting-started/installation/) (brings `uvx`) and your project's `.venv` with its dependencies installed.

**1. Add the server** in your project, before you start your agent (or restart it):

```sh
claude mcp add fachwerk -- uvx fachwerk-mcp stdio
```

Other clients (`opencode`, `codex`, `cursor`, `vscode`, `zed`): `uvx fachwerk-mcp print-config <client>`.

**2. Let your agent set up ty.** The server refuses its tools until ty is set up in your project. Send your agent this message:

> Set up fachwerk-mcp for this project: call `setup_status`, then `fachwerk_info` with the topic `setup`. Ask me once, in a single question box, every decision with the proposed answer. If the repository has sample projects or test fixtures, exclude them with `[tool.ty.src]` `exclude`.

Done when `setup_status` says `ty is set up`. More: [ty setup](https://github.com/manfred-kaiser/fachwerk-mcp/blob/main/docs/ty-setup.md), [Quick start in detail](https://github.com/manfred-kaiser/fachwerk-mcp/blob/main/docs/quickstart.md).

<p align="center">
  <img src="https://raw.githubusercontent.com/manfred-kaiser/fachwerk-mcp/main/docs/_static/architecture.svg" width="760" alt="OpenCode, Claude Code and other MCP clients connect over stdio or HTTP to one fachwerk-mcp server. The server holds a registry of allowed projects, a symbol index, ruff and ty as language server, and works on several Python projects.">
</p>

## How it works

The `code_*` tools replace the client's Python file tools. Writes go through the [write gate](https://github.com/manfred-kaiser/fachwerk-mcp/blob/main/docs/gate.md), which checks the new text in memory:

- **Syntax** for the lowest Python version of the project.
- **Structure**: the change stays inside the definition it names.
- **ruff** with a fixed rule set, ignoring your ruff configuration.
- **[Security](https://github.com/manfred-kaiser/fachwerk-mcp/blob/main/docs/security-checks.md)**: ruff `S` rules in non-test files. Dangerous calls such as `yaml.load`, `eval` or `pickle` block, the rest is advice.
- **ty** with your project's configuration, as advice only.

If a check blocks, nothing is written: the answer lists every finding with rule, line and safe alternative, and the agent retries. Otherwise the change is written. A change over several files (up to 20 changes in 10 files) is all or nothing. Only findings the old text did not have count.

## Tools

Examples; the [full list](https://github.com/manfred-kaiser/fachwerk-mcp/blob/main/docs/tools.md) has 37.

- **Read and navigate:** `code_project_overview`, `code_read_symbol` (one method, not the whole file), `code_grep`
- **Find and inspect:** `code_find_references`, `code_find_implementations` (symbol index); `code_lsp_definition`, `code_lsp_diagnostics` (ty, slower)
- **Change:** `code_replace_symbol`, `code_apply_patch`, `code_replace_in_files`, `code_rename_symbol` (untyped receivers are listed, not renamed, unless `mode="by_name"`), `code_move_file`, `code_undo_changes`
- **Check without writing:** `code_check`, `code_check_changed`

## Limits

- Only changes made with the `code_*` write tools are checked. They change only `.py` and `.pyi` files.
- The checks stop careless code, not a hostile agent: `# noqa: S...` or `# nosec` in new code accepts a finding.
- Access levels are `read` and `write` (default). Not included: shell commands and git.
- Several projects or clients: `fachwerk-mcp serve` (HTTP on `127.0.0.1`, bearer token).
- Version 0.x: interfaces can change. macOS and Windows are not tested.
- Django: ty cannot see `Model.objects` without help and reports reverse relation names as missing even with django-stubs ([Django](https://github.com/manfred-kaiser/fachwerk-mcp/blob/main/docs/ty-setup.md#django)).
- Settings and caches live in the XDG folders, not in your project ([Security](https://github.com/manfred-kaiser/fachwerk-mcp/blob/main/docs/security.md)).

[Changelog](https://github.com/manfred-kaiser/fachwerk-mcp/blob/main/CHANGELOG.md) · Built on the official [MCP Python SDK](https://github.com/modelcontextprotocol/python-sdk). MIT licensed.
