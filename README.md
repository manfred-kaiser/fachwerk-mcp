<p align="center">
  <img src="https://raw.githubusercontent.com/manfred-kaiser/fachwerk-mcp/main/docs/_static/icon.svg" width="96" height="96" alt="fachwerk-mcp">
</p>

<h1 align="center">fachwerk-mcp</h1>

<p align="center">
  <strong>An MCP server for Python projects. Your coding agent reads, searches and changes code by symbol, and an edit is written only if it passes the checks, then as a whole or not at all.</strong><br>
  38 tools for navigation, language server, rename, move and tests. Syntax, structure, a small fixed set of ruff rules and insecure patterns can block an edit. ty of your project adds advice.<br>
  For individual developers who work with a coding agent. Tested on Linux.
</p>

<p align="center">
  <a href="https://pypi.org/project/fachwerk-mcp"><img src="https://img.shields.io/pypi/v/fachwerk-mcp" alt="PyPI"></a>
  <a href="https://pypi.org/project/fachwerk-mcp"><img src="https://img.shields.io/pypi/pyversions/fachwerk-mcp" alt="Python versions"></a>
  <a href="https://github.com/manfred-kaiser/fachwerk-mcp/actions/workflows/ci.yml"><img src="https://github.com/manfred-kaiser/fachwerk-mcp/actions/workflows/ci.yml/badge.svg" alt="CI"></a>
  <a href="https://github.com/manfred-kaiser/fachwerk-mcp/blob/main/LICENSE"><img src="https://img.shields.io/github/license/manfred-kaiser/fachwerk-mcp" alt="License"></a>
</p>

<p align="center">
  <img src="https://raw.githubusercontent.com/manfred-kaiser/fachwerk-mcp/main/docs/_static/demo.svg" width="760" alt="Answers of fachwerk-mcp for a change of four edits in three files. One edit uses yaml.load: the answer names the rule S506, the line and the safe alternative, and git status shows that nothing was written. With yaml.safe_load all three files are written, with an advice about an unused variable.">
</p>

---
## Checked and atomic

Every write goes through the checks in the same call. A change is written only if it passes, and a change over several files (up to 20 changes in 10 files) is written completely or not at all.
The agent gets every finding in the answer and fixes it. `code_undo_changes` takes a written change back.

1. **Syntax** against the lowest Python version of the project.
2. **Structure.** A change outside the intended definition is refused.
3. **ruff** with a fixed rule set and `--isolated`, so your ruff configuration does not matter. 9 rule groups for invalid code block. 9 more rules are advice.
4. **Security rules of ruff** (the `S` rules, files that are not tests). 26 rules block: `yaml.load`, `verify=False`, `shell=True` with a variable, `eval`, `exec`, `pickle`, `mktemp`, `autoescape=False`, unsafe XML parsers. 12 rules are advice. `# noqa: S...` or `# nosec` accepts a finding.
5. **ty** of your project, with your configuration, as advice. It never blocks. Without a working ty setup the server refuses every tool call except the ones that explain the setup (see [ty is required](#2-ty-is-required)).

Only findings the old text did not have are listed or block. Formatting is your decision ([why the server does not format](https://github.com/manfred-kaiser/fachwerk-mcp/blob/main/docs/why-ruff-and-ty.md#why-the-server-does-not-format)). What the checks do not cover is
in [How the gate checks](https://github.com/manfred-kaiser/fachwerk-mcp/blob/main/docs/gate.md) and [Security checks of a write](https://github.com/manfred-kaiser/fachwerk-mcp/blob/main/docs/security-checks.md).

## What the combination adds

- A refused change never reaches the disk. The check runs on the text of the change before it is written.
- A change over several files is one decision: `code_apply_changes`, `code_rename_symbol` and `code_move_file` write all files or none.
- Symbol operations and the check are the same path. A rename over many files is checked like any other write.
- The answer names the rule, the line, the safe alternative and how to accept the finding. From the demo above:

```text
Nothing was written (all or nothing), the check refuses:
...
- shop/settings.py:14:22 ruff S506 [error] Probable use of unsafe `yaml.load`. Allows instantiation of
  arbitrary objects. Consider `yaml.safe_load`. Safe alternative: Use `yaml.safe_load` or
  `Loader=yaml.SafeLoader`. If the risk is accepted, add `# noqa: S506` to the line.
    12  def load_settings(path):
    13      with open(path) as fh:
    14>         return merge(yaml.load(fh))
    15
Correct the code and try again.
```

## Quick start

Run this inside your Python project. The server needs Python 3.12 or newer and [uv](https://docs.astral.sh/uv/) (`uvx` is part of uv, it runs a Python program without installing it into your project).

### 1. Add the server

*Claude Code:*

```sh
claude mcp add fachwerk -- uvx fachwerk-mcp stdio
```

*OpenCode:* put this into `opencode.jsonc` in the project (`fachwerk-mcp print-config opencode` prints it):

```jsonc
{
  "$schema": "https://opencode.ai/config.json",
  "mcp": {
    "servers": {
      "fachwerk": { "type": "local", "command": ["uvx", "fachwerk-mcp", "stdio"] }
    }
  }
}
```

`--level write` turns tests off (37 tools), `--level read` makes the server read-only (23 tools), and `--root <dir>` fixes the project. Without `--root`, the folder the client starts the server in is the root.

### 2. ty is required

ty of your project gives the advice. Without a working ty setup the server refuses every tool call except the ones that explain the setup. Your agent sets it up with you: the first refused call tells it what is missing (the full message is 7.8 to 10 kB), and it asks you for a few decisions, each with a proposed answer. To do it yourself, see [ty setup](https://github.com/manfred-kaiser/fachwerk-mcp/blob/main/docs/ty-setup.md).

### 3. Tell the model to use the tools

Add a line to `CLAUDE.md` or `AGENTS.md`, for example: "For every change to a Python file, use the `code_*` write tools of the fachwerk server, not the client's own edit tools or the shell." Claude Code shows the tools as `mcp__fachwerk__code_*`, OpenCode as `fachwerk_code_*`.

Optional, in Claude Code: this rule in `.claude/settings.json` of the project makes the write gate the only way to change `*.py` files.

```json
{"permissions": {"deny": ["Edit(**/*.py)"]}}
```

An `Edit` rule covers all built-in tools that edit files. Claude Code also applies it to Bash commands it can analyze, such as `sed` or a redirection. A script that opens the file itself can still change it. Set this rule only after ty is set up. Without ty the server refuses all its tools, and nothing could change a file.

`fachwerk-mcp gate show` says what the write gate checks. `claude mcp list` shows whether Claude Code is connected. The tool `server_info` lists the level, the tools and everything that is degraded. `setup_status` shows the state of ty.

## What else it does

Examples from a 10-file test project. The full list is in [Tools](https://github.com/manfred-kaiser/fachwerk-mcp/blob/main/docs/tools.md).

| Group | Tools | What it does |
| --- | --- | --- |
| Read and navigate | `code_project_overview`, `code_outline`, `code_find_symbol`, `code_read_symbol`, `code_grep` | `code_read_symbol Cart.total` returns the 3 lines of that method, not the 29-line file. `code_grep` groups hits by the function they stand in. |
| Uses and subclasses | `code_find_references`, `code_find_implementations` | From the symbol index. A use whose receiver is not proven, such as `cart.total()`, is listed apart as "likely". |
| Language server (ty) | `code_lsp_definition`, `code_lsp_hover`, `code_lsp_references`, `code_lsp_symbols`, `code_lsp_diagnostics` | Definition, type, errors, and uses of a name: exact, but slower than the index. `code_lsp_references` lists 30 places by default, 200 at most. |
| Strings and libraries | `code_find_strings`, `code_read_library_source` | `code_find_strings` searches string literals, docstrings excluded. `code_read_library_source` reads (only reads) the source of installed packages and of the standard library. |
| Change by symbol | `code_replace_symbol`, `code_replace_in_symbol`, `code_add_code`, `code_delete_symbol`, `code_replace_in_files`, `code_apply_patch` | These tools change only Python files (`.py`, `.pyi`); other files are changed by your client. `code_delete_symbol` stops while the symbol is used. `code_replace_in_files` has `dry_run` and `expected_count`: with another number of hits nothing is written. |
| Rename and move | `code_rename_symbol`, `code_move_file`, `code_undo_changes` | A rename follows the references over files with the language server. Places with an untyped receiver are listed, not renamed, unless `mode="by_name"`. A move fixes the imports of other files. `code_undo_changes` takes a rename or a move back as a whole. |
| Check and test | `code_check`, `code_check_changed`, `code_run_tests` | `code_check` checks a file without writing it. `code_run_tests` runs all tests or one. |
| Settings | `config_*` | `config_get` shows the settings with their source. `config_propose` records a proposal that you confirm. |

- Access levels: `read`, `write` and `run` (default). Tests run in a bubblewrap sandbox without network. The package `bubblewrap` must be installed: without it, tests are refused and all other tools work. The server runs no other commands and gives no git information: use your client or a separate MCP server for that.
- Settings live outside your project, and every change of a setting is in an audit log.
- Several projects and clients, 38 tools at the default level ([Tools](https://github.com/manfred-kaiser/fachwerk-mcp/blob/main/docs/tools.md)).

<p align="center">
  <img src="https://raw.githubusercontent.com/manfred-kaiser/fachwerk-mcp/main/docs/_static/architecture.svg" width="760" alt="OpenCode, Claude Code and other MCP clients connect over stdio or HTTP to one fachwerk-mcp server. The server holds a registry of allowed projects, a symbol index, ruff, ty as language server and a sandbox, and works on several Python projects.">
</p>

## Django and dynamic ORM objects

ty cannot see `Model.objects` without help. With django-stubs it finds typos in instance attributes, but it reports reverse relation names and `<field>_id` attributes as missing and does not check lookups. Details: [Django](https://github.com/manfred-kaiser/fachwerk-mcp/blob/main/docs/ty-setup.md#django).

## Status

Beta. The version is 0.x and interfaces can change. Tested on Linux.
The server runs on Python 3.12 to 3.14 (the versions of the CI). The projects it checks can target any Python version that `requires-python` names.
It was tried on [ssh-mitm](https://github.com/ssh-mitm/ssh-mitm), [webdav-rfc4918](https://github.com/manfred-kaiser/webdav-rfc4918) and [appimage](https://github.com/ssh-mitm/appimage).

## Advanced: one server for several projects or clients

`fachwerk-mcp serve` runs one server over HTTP on `127.0.0.1`, port 8808, with a bearer token. On the first start it creates the token `default` and prints it once, with the line that connects your client:

```sh
fachwerk-mcp serve --root ~/projects/app --root ~/projects/lib --level write
claude mcp add --transport http fachwerk http://127.0.0.1:8808/mcp --header "Authorization: Bearer <token>"
```

More tokens, levels, roots and OpenCode: [Quick start in detail](https://github.com/manfred-kaiser/fachwerk-mcp/blob/main/docs/quickstart.md).

## Compared with other tools

Based on the documentation and source code of each tool (state of 2026-12-03: Serena v2.1.0, Aider v0.86.2, OpenHands software-agent-sdk v1.66.0, SWE-agent v1.1.0). "Not found" means the point was not found there, not that it does not exist.

| | fachwerk-mcp | Serena | Aider | OpenHands | SWE-agent |
| --- | --- | --- | --- | --- | --- |
| Interface | MCP server | MCP server | CLI agent | SDK and agent server (MCP as a client) | CLI agent |
| Check before the write | Rejects the change before it is written | Diagnostics switched off in the code (`ENABLE_DIAGNOSTICS = False`) | Writes, then lints and asks whether to fix | Not found | Optional edit tool applies, lints and reverts on new errors; default reports only |
| Several files as one step | All or nothing, up to 20 changes in 10 files | Each file is written atomically; no rollback across files found in the code (its evaluation reports state otherwise) | Partial application | Patch is validated, then written file by file without rollback | No multi-file edit tools found |
| Edit by symbol | Yes (replace, rename, add, delete) | Yes | No, text based | No, text based | No, line range or str_replace |

Rows where fewer than three of the tools differ (languages, language server, undo, sandbox) are left out.

## Learn more

[Quick start in detail](https://github.com/manfred-kaiser/fachwerk-mcp/blob/main/docs/quickstart.md) ·
[The write gate](https://github.com/manfred-kaiser/fachwerk-mcp/blob/main/docs/write-gate.md) ·
[How the gate checks](https://github.com/manfred-kaiser/fachwerk-mcp/blob/main/docs/gate.md) ·
[Security checks of a write](https://github.com/manfred-kaiser/fachwerk-mcp/blob/main/docs/security-checks.md) ·
[ty setup](https://github.com/manfred-kaiser/fachwerk-mcp/blob/main/docs/ty-setup.md) ·
[Why ruff and ty](https://github.com/manfred-kaiser/fachwerk-mcp/blob/main/docs/why-ruff-and-ty.md) ·
[Made for Python](https://github.com/manfred-kaiser/fachwerk-mcp/blob/main/docs/python.md) ·
[Tools and access levels](https://github.com/manfred-kaiser/fachwerk-mcp/blob/main/docs/tools.md) ·
[Projects, caches, language servers](https://github.com/manfred-kaiser/fachwerk-mcp/blob/main/docs/projects.md) ·
[Architecture](https://github.com/manfred-kaiser/fachwerk-mcp/blob/main/docs/architecture.md) ·
[Security](https://github.com/manfred-kaiser/fachwerk-mcp/blob/main/docs/security.md)

Built on the official [MCP Python SDK](https://github.com/modelcontextprotocol/python-sdk). MIT licensed.
