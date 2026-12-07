<p align="center">
  <img src="https://raw.githubusercontent.com/manfred-kaiser/fachwerk-mcp/main/docs/_static/icon.svg" width="96" height="96" alt="fachwerk-mcp">
</p>

<h1 align="center">fachwerk-mcp</h1>

<p align="center">
  <strong>Symbol index and checked write tools for coding agents on Python projects.</strong><br>
  Beta · tested on Linux
</p>

<p align="center">
  <a href="https://pypi.org/project/fachwerk-mcp"><img src="https://img.shields.io/pypi/v/fachwerk-mcp" alt="PyPI"></a>
  <a href="https://pypi.org/project/fachwerk-mcp"><img src="https://img.shields.io/pypi/pyversions/fachwerk-mcp" alt="Python versions"></a>
  <a href="https://github.com/manfred-kaiser/fachwerk-mcp/actions/workflows/ci.yml"><img src="https://github.com/manfred-kaiser/fachwerk-mcp/actions/workflows/ci.yml/badge.svg" alt="CI"></a>
  <a href="https://github.com/manfred-kaiser/fachwerk-mcp/blob/main/LICENSE"><img src="https://img.shields.io/github/license/manfred-kaiser/fachwerk-mcp" alt="License"></a>
</p>

An MCP server for Python projects, for Claude Code, Codex, Cursor, OpenCode and VS Code. The agent finds, reads and renames code by name (functions, classes, methods) instead of searching text, and every change is checked with ruff and ty before it is written. On a project of about 150 files, finding the callers of a function took 3 turns instead of 6, and a rename over three files 5.4 instead of 15.2.

## Quick start

Needs Python 3.12+ and [uv](https://docs.astral.sh/uv/getting-started/installation/) (brings `uvx`), or `pip install fachwerk-mcp`. Your project needs a virtual environment with its dependencies installed (a `.venv` in the project folder is found by itself): ty reads your packages from there.

**1. Connect your client.** Run this in the project folder, then start (or restart) your agent:

```sh
uvx fachwerk-mcp init
```

`init` detects Claude Code, Codex, OpenCode, Cursor and VS Code (Zed: it prints the entry) and asks before it writes each entry. `init <client>` skips the question, `--all` connects every client found, `print-config <client>` prints an entry. Codex gets the entry in your home configuration, so it applies to all projects.

**2. Check it** (optional): `uvx fachwerk-mcp doctor` checks the installation and the project, starts the server once as a client would, and names the fix for each problem.

**3. Start working.** ruff and ty come with the server. On a problem the server names it and gives the fix; `fachwerk` with `topic=status` lists all. More: [ty setup](https://github.com/manfred-kaiser/fachwerk-mcp/blob/main/docs/ty-setup.md), [quick start in detail](https://github.com/manfred-kaiser/fachwerk-mcp/blob/main/docs/quickstart.md).

## Fewer turns

Sonnet in Claude Code, four tasks on [ssh-mitm](https://github.com/ssh-mitm/ssh-mitm) (about 150 files), 46 of 46 runs solved. "Own tools" are the search, read and edit tools of the client, 8 runs per task. With fachwerk-mcp: 5 runs per task for the first three, 8 for the last.

| Task | Own tools | With fachwerk-mcp | Saving |
|---|---|---|---|
| Callers of a function | 6.0 turns, $0.061 | **3.0 turns, $0.046** | 50 % turns, 26 % cost |
| Rename over three files | 15.2 turns, $0.084 | **5.4 turns, $0.062** | 65 % turns, 26 % cost |
| Change a signature | 16.2 turns, $0.111 | **7.2 turns, $0.088** | 56 % turns, 21 % cost |
| Find a cause in the source | 16.8 turns, $0.177 | **14.0 turns, $0.151** | 16 % turns, 14 % cost |

Cost is an API-price estimate. The tool descriptions add about 6,600 tokens to the first turn. One model, one project; turns and cost, not code quality. [The record](https://github.com/manfred-kaiser/fachwerk-mcp/blob/main/docs/measurements-0.3.md) has setup, prompts, checks and data; an [earlier series](https://github.com/manfred-kaiser/fachwerk-mcp/blob/main/docs/measurements.md) used Opus, Sonnet and Haiku. `fachwerk-mcp measure` runs your own tasks on your own project.

## Scope and limits

- Python only. The write tools change `.py` and `.pyi` files; other files go through your client's tools.
- The gate covers changes made with the `code_*` write tools. It cannot block the client's own file tools; the [quick start](https://github.com/manfred-kaiser/fachwerk-mcp/blob/main/docs/quickstart.md) shows how to switch them off.
- The checks catch mistakes. A hostile agent can add `# noqa: S...` or `# nosec` to accept a finding.
- A rename leaves a call alone when its receiver is unknown and the name is not unique. The answer lists it with file and line, and `by_name=true` renames it too.
- The gate is a first version. Version 0.x: interfaces can change. Tested on Linux.
- Django: ty cannot see `Model.objects` without help, and it reports reverse relation names as missing even with django-stubs ([details](https://github.com/manfred-kaiser/fachwerk-mcp/blob/main/docs/ty-setup.md#django)).

## Tools

19 tools: [the list](https://github.com/manfred-kaiser/fachwerk-mcp/blob/main/docs/tools.md), [argument names and targets](https://github.com/manfred-kaiser/fachwerk-mcp/blob/main/docs/tool-interface.md). Access is `read` or `write` (default). The server gives the agent no shell and no test runner; it runs ruff, ty and a read-only `git`.

- Read: `code_read` (a definition, a file, an outline, `path:10-40`, a library with `pkg:module`, the uses of a name with `view=refs`, the project overview with no target), `code_find`, `code_grep`
- Check: `code_check` (the changed files, one file, or the type findings of ty)
- Change: 13 tools, among them `code_rename_symbol`, `code_replace_symbol`, `code_apply_changes`, `code_move_file` and `code_undo_changes`; all take `dry_run`
- State and settings: `fachwerk` (manual and state of the server), `config` (propose a setting, the user confirms)

A target is a path, `path:Class.method`, `path:10-40`, a name or `pkg:module`, in every tool. A write that names several definitions is refused with the matches. A change over several files is written only if every file passes the gate. `code_move_file` fixes the imports in other files. `code_undo_changes` takes back the last changes made since the server started. The index, settings and logs are stored in the XDG folders. The server makes no network calls of its own (`fachwerk-mcp measure` runs Claude Code, which does).

<p align="center">
  <img src="https://raw.githubusercontent.com/manfred-kaiser/fachwerk-mcp/main/docs/_static/architecture.svg" width="760" alt="OpenCode, Claude Code and other MCP clients connect over stdio or HTTP to one fachwerk-mcp server. The server holds a registry of allowed projects, a symbol index, ruff and ty as language server, and works on several Python projects.">
</p>

For several projects or clients, `fachwerk-mcp serve` shares one server (HTTP on `127.0.0.1`, bearer token).

## Write gate

Changes made with the `code_*` write tools are checked before anything is written ([gate](https://github.com/manfred-kaiser/fachwerk-mcp/blob/main/docs/gate.md)). A finding blocks the write or is advice: shown, with the change still written. The rule set is fixed, your ruff configuration is ignored.

<p align="center">
  <img src="https://raw.githubusercontent.com/manfred-kaiser/fachwerk-mcp/main/docs/_static/demo.svg" width="760" alt="Demo: a change of four edits in three files uses yaml.load. The answer names the rule S506, the line and the safe alternative, and nothing is written. With yaml.safe_load all three files are written, with an advice about an unused variable.">
</p>

- Syntax, for the lowest Python version of the project.
- Structure: a change stays inside the definition it names.
- ruff: rules for certain errors block (syntax errors); an unused import or variable is advice.
- [Security](https://github.com/manfred-kaiser/fachwerk-mcp/blob/main/docs/security-checks.md): ruff `S` rules in non-test files. `yaml.load`, `eval` and `pickle` block, other findings are advice.
- ty: advice only. It uses your project's configuration.

A blocked write lists every finding with rule, line and safe alternative, and the agent retries. `code_apply_changes` takes up to 20 changes in 10 files and writes all or nothing. The gate counts only the findings a change adds. There is no formatter and no automatic fix.

On four projects the blocking rules refused none of 867 harmless changes and none of 560 half-finished edit states. The author made the changes and states ([details](https://github.com/manfred-kaiser/fachwerk-mcp/blob/main/docs/why-ruff-and-ty.md)).

## Related research

Published work on coding agents mostly points the same way as the measurement. Most entries are 2026 preprints, not peer reviewed unless noted. None tests this server. [Details and caveats of all 15](https://github.com/manfred-kaiser/fachwerk-mcp/blob/main/docs/related-research.md).

- [TurnCost](https://arxiv.org/abs/2610.15093) (Kumar, Pandey): the turn count explains 84 % of the variance in log cost over 600 trajectories, the size of the observations 4 %.
- [The Limits of Long-Context Reasoning](https://arxiv.org/abs/2602.16069) (Raju et al.) and [Understanding Code Agent Behaviour](https://arxiv.org/abs/2511.00197) (Majgaonkar et al.): longer trajectories go with lower success. Both are correlations.
- [SWE-agent](https://arxiv.org/abs/2405.15793) (Yang et al.): language-model agents need interfaces designed for them.
- [CODESTRUCT](https://arxiv.org/abs/2604.05407) (Kim et al., ACL 2026): editing named code entities instead of text spans gives 1.2 to 5.0 % higher Pass@1 and 12 to 38 % fewer tokens for most of six models.
- [Code Isn't Memory](https://arxiv.org/abs/2606.22417) (Bhola et al.): a structural codebase index had a lower cost per solved task than an agentic-grep baseline (Claude Opus 4.7, three seeds).
- [Does a Language Server Save Tokens?](https://arxiv.org/abs/2608.13568) (Xu): "conditional and usually negative"; grep solved every multi-file rename. fachwerk-mcp answers from its own index, which the paper does not test.
- [CodeAnchor](https://arxiv.org/abs/2606.26979) (Lin et al.): in a pilot on 20 SWE-bench tasks, agents rarely used an optional call-graph tool and relied on grep. fachwerk-mcp loads its tools from the first turn.
- [Look Before You Leap](https://arxiv.org/abs/2609.11957) (Althoubi): a check before an action caught 95.8 % of invalid shell commands; edits addressed by function name hit the wrong function in 12.7 % of cases.
- [Tool Attention Is All You Need](https://arxiv.org/abs/2604.21816) (Sadani, Kumar): practitioner reports put loading all tool descriptions at 10k to 60k tokens per turn with several servers; here it is about 6,600.

[Changelog](https://github.com/manfred-kaiser/fachwerk-mcp/blob/main/CHANGELOG.md) · Built on the official [MCP Python SDK](https://github.com/modelcontextprotocol/python-sdk). MIT licensed.
