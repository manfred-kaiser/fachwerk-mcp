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

<p align="center">
  <a href="https://github.com/user-attachments/assets/8129abaf-5f03-4f62-b3fb-0780d2671b68"><img src="https://raw.githubusercontent.com/manfred-kaiser/fachwerk-mcp/main/docs/_static/video-poster.png" width="760" alt="Watch the explainer video of fachwerk-mcp"></a>
</p>

An MCP server for Python projects. `init` connects Claude Code, Codex, Cursor, OpenCode and VS Code (Zed: the entry is printed); the measurements below were made with Claude Code only. The agent finds, reads and renames code by name instead of searching text, and every change made with its write tools is checked before it is written.

## Install

Needs Python 3.12+ and [uv](https://docs.astral.sh/uv/getting-started/installation/), or `pip install fachwerk-mcp`. Your project needs a Python environment with its dependencies installed, the one that runs your code and tests (a `.venv` in the project folder is found by itself; any other, such as a hatch or poetry environment, you name once with `init --python <path>`): ty reads your packages from there. An environment for linters or documentation only is not the one.

```sh
uvx fachwerk-mcp init      # connects the clients it finds, asks before each entry, ends with "Ready" or "Still to do"
uvx fachwerk-mcp doctor    # checks the installation and the project again (optional)
```

`init <client>` skips the question, `--all` connects every client found, `--json` prints the result as data and never asks (for scripts and language models), `print-config <client>` prints an entry, `remove` takes back what `init` wrote. Codex gets the entry in your home configuration (all projects). ruff and ty come with the server; on a problem it names the fix. More: [quick start](https://github.com/manfred-kaiser/fachwerk-mcp/blob/main/docs/quickstart.md), [ty setup](https://github.com/manfred-kaiser/fachwerk-mcp/blob/main/docs/ty-setup.md).

## Fewer turns, lower cost

Four tasks chosen by the author, one model (Sonnet in Claude Code), one project ([ssh-mitm](https://github.com/ssh-mitm/ssh-mitm), 139 Python files), fachwerk-mcp 0.3.0.dev0, all 55 runs solved. "Own tools" are the search, read and edit tools of the client, 8 runs per task (for the first three, pooled over two series; the pooling rule was set after the interim results). With fachwerk-mcp: 5 runs per task for the first three, 8 for the last.

| Task | Own tools | With fachwerk-mcp | Saving |
|---|---|---|---|
| Callers of a function | 6.0 turns, $0.061 | **3.0 turns, $0.046** | 50 % turns, 26 % cost |
| Rename over three files | 15.2 turns, $0.084 | **5.4 turns, $0.062** | 65 % turns, 26 % cost |
| Change a signature | 16.2 turns, $0.111 | **7.2 turns, $0.088** | 56 % turns, 21 % cost |
| Fix a real bug shown by an integration test | 16.8 turns, $0.177 | **14.0 turns, $0.151** | 16 % turns, 14 % cost |

Cost is an API-price estimate; a subscription does not pay it. The tool descriptions add about 6,600 tokens to the first turn (and so to every request). One model, one project; turns and cost, not code quality. [The record](https://github.com/manfred-kaiser/fachwerk-mcp/blob/main/docs/measurements-0.3.md) has setup, prompts, checks and the result tables (the raw data of this series is not published); `fachwerk-mcp measure` runs your own tasks on your own project.

## How it works

<p align="center">
  <img src="https://raw.githubusercontent.com/manfred-kaiser/fachwerk-mcp/main/docs/_static/architecture.svg" width="760" alt="OpenCode, Claude Code and other MCP clients connect over stdio or HTTP to one fachwerk-mcp server. The server holds a registry of allowed projects, a symbol index, ruff and ty as language server, and works on several Python projects.">
</p>

What you get:

- A change with a syntax error, a dangerous call (`yaml.load`, `eval`, `pickle`) or an edit outside the code it names is blocked, and nothing is written.
- A rename, move or edit over several files is written completely or not at all.
- Every change can be previewed as a diff (`dry_run`) and taken back (changes made since the server started).
- The agent finds callers, reads one method instead of the whole file and renames across files by name. On the four measured tasks that took fewer turns and lower cost (table above).
- Everything runs on your machine. The server makes no network calls of its own, and index, settings and logs are stored outside your project.
- The server gives the agent no shell and no test runner. One server can serve several projects and clients (`fachwerk-mcp serve`).

The agent has 19 tools for this ([list](https://github.com/manfred-kaiser/fachwerk-mcp/blob/main/docs/tools.md)).

### Write gate

Changes made with the `code_*` write tools are checked before anything is written ([gate](https://github.com/manfred-kaiser/fachwerk-mcp/blob/main/docs/gate.md)). A finding blocks the write or is advice: shown, with the change still written. The rule set is fixed; your ruff configuration is ignored.

<p align="center">
  <img src="https://raw.githubusercontent.com/manfred-kaiser/fachwerk-mcp/main/docs/_static/demo.svg" width="760" alt="Demo: a change of four edits in three files uses yaml.load. The answer names the rule S506, the line and the safe alternative, and nothing is written. With yaml.safe_load all three files are written, with an advice about an unused variable.">
</p>

- Syntax, for the lowest Python version of the project.
- Structure: a change stays inside the definition it names.
- ruff: rules for certain errors block (syntax errors); an unused import or variable is advice.
- [Security](https://github.com/manfred-kaiser/fachwerk-mcp/blob/main/docs/security-checks.md): ruff `S` rules in non-test files. `yaml.load`, `eval` and `pickle` block, other findings are advice.
- ty: advice only, with your project's configuration.

No formatter, no automatic fix. On four projects the blocking rules refused none of 867 harmless changes and none of 560 half-finished edit states, all made by the author ([details](https://github.com/manfred-kaiser/fachwerk-mcp/blob/main/docs/why-ruff-and-ty.md)).

### Limits

- Python only: the write tools change `.py` and `.pyi` files.
- The gate cannot block the client's own file tools; the [quick start](https://github.com/manfred-kaiser/fachwerk-mcp/blob/main/docs/quickstart.md) shows how to switch them off.
- A hostile agent can accept a finding with `# noqa: S...`.
- A rename lists calls with an unknown receiver and a non-unique name instead of changing them (`by_name=true` renames them).
- First version, interfaces can change, tested on Linux. [Django](https://github.com/manfred-kaiser/fachwerk-mcp/blob/main/docs/ty-setup.md#django) needs help for `Model.objects`.

## Related research

The most relevant of 15 papers on coding agents, tools and cost. They are 2026 preprints, not peer reviewed unless noted, and none tests this server. [All 15 with caveats](https://github.com/manfred-kaiser/fachwerk-mcp/blob/main/docs/related-research.md).

- [TurnCost](https://arxiv.org/abs/2610.15093) (Kumar, Pandey): the turn count explains 84 % of the variance in log cost over 600 trajectories.
- [CODESTRUCT](https://arxiv.org/abs/2604.05407) (Kim et al., ACL 2026): editing named code entities gives 1.2 to 5.0 % higher Pass@1 and 12 to 38 % fewer tokens.
- [Code Isn't Memory](https://arxiv.org/abs/2606.22417) (Bhola et al.): a structural index had a lower cost per solved task than agentic grep.
- [Does a Language Server Save Tokens?](https://arxiv.org/abs/2608.13568) (Xu): "conditional and usually negative"; grep solved every multi-file rename. fachwerk-mcp answers from its own index, which the paper does not test.
- [CodeAnchor](https://arxiv.org/abs/2606.26979) (Lin et al.): in a 20-task pilot, agents rarely used an optional call-graph tool. fachwerk-mcp loads its tools from the first turn.

## Support the project

fachwerk-mcp is an open-source project with no sponsor and no company behind it. If it helps you, a star on [GitHub](https://github.com/manfred-kaiser/fachwerk-mcp) is a thank-you and a motivation to keep developing tools like it. Bug reports and feedback on `init` are just as welcome.

[Changelog](https://github.com/manfred-kaiser/fachwerk-mcp/blob/main/CHANGELOG.md) · Built on the official [MCP Python SDK](https://github.com/modelcontextprotocol/python-sdk). MIT licensed.
