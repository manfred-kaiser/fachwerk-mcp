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

Needs Python 3.12+ and [uv](https://docs.astral.sh/uv/getting-started/installation/) (brings `uvx`), or `pip install fachwerk-mcp`. Your project needs its virtual environment with the dependencies installed (`.venv` in the project folder): ty reads your packages from there.

**1. Connect your client** from the project folder, before you start your agent (or restart it):

```sh
uvx fachwerk-mcp init
```

`init` finds the clients on your machine (Claude Code, Codex, OpenCode, Cursor, VS Code; Zed gets the entry printed), asks for each one whether to connect it, and writes nothing but the entry of that client. Name a client to skip the question (`uvx fachwerk-mcp init claude-code`), use `--all` to connect every client found without asking, or print the entry yourself (`uvx fachwerk-mcp print-config <client>`). Without a terminal (a script, an agent) and without a name it writes nothing and says what to name. Run it again whenever you like, an entry that exists stays.

**2. Check it** (optional): `uvx fachwerk-mcp doctor` checks the installation and the project, starts the server once the way a client does, and says what to do about each problem.

**3. Start working.** Nothing else has to be set up: ruff and ty are installed with the server, and ty needs no configuration. It is started with your project's `.venv`, so it knows the packages you installed there. A ty or a ty configuration your project has is respected. If something is really wrong (no environment found, a required ty rule switched off), the server answers with what and the command that fixes it, and `setup_status` lists it. More: [ty setup](https://github.com/manfred-kaiser/fachwerk-mcp/blob/main/docs/ty-setup.md), [Quick start in detail](https://github.com/manfred-kaiser/fachwerk-mcp/blob/main/docs/quickstart.md).

<p align="center">
  <img src="https://raw.githubusercontent.com/manfred-kaiser/fachwerk-mcp/main/docs/_static/architecture.svg" width="760" alt="OpenCode, Claude Code and other MCP clients connect over stdio or HTTP to one fachwerk-mcp server. The server holds a registry of allowed projects, a symbol index, ruff and ty as language server, and works on several Python projects.">
</p>

## How it works

The `code_*` tools replace the client's Python file tools. Writes go through the [write gate](https://github.com/manfred-kaiser/fachwerk-mcp/blob/main/docs/gate.md), which checks the new text in memory:

- **Syntax** for the lowest Python version of the project.
- **Structure**: the change stays inside the definition it names.
- **ruff** with a fixed rule set, ignoring your ruff configuration.
- **[Security](https://github.com/manfred-kaiser/fachwerk-mcp/blob/main/docs/security-checks.md)**: ruff `S` rules in non-test files. Dangerous calls such as `yaml.load`, `eval` or `pickle` block, the rest is advice.
- **ty** (installed with the server, your project's configuration is respected), as advice only.

If a check blocks, nothing is written: the answer lists every finding with rule, line and safe alternative, and the agent retries. Otherwise the change is written. A change over several files (up to 20 changes in 10 files) is all or nothing. Only findings the old text did not have count.

## Fewer turns

The best argument so far: **for tasks about symbols the agent needs fewer turns.** One call to `code_find_references` or `code_rename_symbol` replaces a series of searches, reads and edits, and every turn adds time and context.

An agent (Claude Code) got three tasks on a real Python project of about 150 files ([ssh-mitm](https://github.com/ssh-mitm/ssh-mitm), commit d516621): name the callers of a function, rename a function over three files, and fix a seeded bug. Each result was checked afterwards (the tests, or the list of callers against the real one), and every run in the table solved its task. Each cell shows turns, seconds and output tokens, averaged over the runs (Opus and Sonnet: 2 runs, Haiku: 3 runs):

| Task | Model | Own tools only | fachwerk, tools loaded on demand | fachwerk, tools always loaded |
|---|---|---|---|---|
| Callers of a function | Opus | 6 turns, 10 s, 870 tokens | not measured | **3 turns, 5 s, 260 tokens** |
| | Sonnet | 6 turns, 9 s, 980 tokens | 6 turns, 10 s, 1,130 tokens | **2 turns, 3 s, 170 tokens** |
| | Haiku | 5 turns, 8 s, 1,620 tokens | 6 turns, 8 s, 1,630 tokens | **2.7 turns, 4 s, 550 tokens** |
| Rename over three files | Opus | 12 turns, 27 s, 2,000 tokens | not measured | **4 turns, 15 s, 450 tokens** |
| | Sonnet | 15.5 turns, 28 s, 2,700 tokens | 5.5 turns, 16 s, 660 tokens | **4 turns, 14 s, 450 tokens** |
| | Haiku | 17.7 turns, 27 s, 4,000 tokens | 6.7 turns, 18 s, 1,510 tokens | **5 turns, 17 s, 1,230 tokens** |
| Fix a seeded bug | Opus | 9.5 turns, 20 s, 1,690 tokens | not measured | 9 turns, 18 s, 1,220 tokens |
| | Sonnet | 8.5 turns, 14 s, 1,400 tokens | 9 turns, 15 s, 1,430 tokens | 8.5 turns, 13 s, 1,150 tokens |
| | Haiku | 11 turns, 19 s, 3,100 tokens | 10.7 turns, 19 s, 2,950 tokens | 11.3 turns, 18 s, 2,700 tokens |

What it says: when the task is about symbols, the symbol tools save about half of the turns for finding callers and two thirds to three quarters for a rename, with all three models, the strongest (Opus) and the smallest (Haiku) alike. For the bug fix they change nothing. Claude Code loads the tools of an MCP server only when the model searches for them, and the model then writes with them but reads with its own search. That is why `init` registers the server with `alwaysLoad` (the right column). The tool descriptions add about 8,000 tokens of context to every turn, but the conversation itself grows much less: during the rename, the context grew by about 1,100 tokens with fachwerk and by about 7,300 with the own tools (Opus; Sonnet 1,000 and 4,800, Haiku 2,800 and 11,300). So the model has less to carry along and less to keep apart. Whether that also makes the results better is not measured here: every run solved its task. One answer out of six that used text search named the wrong function as a caller (Sonnet).

A second set of three tasks (change a signature over five callers, add a required field, rename a member that other classes share; Opus 2 runs, Sonnet 4 runs, Haiku 3 runs per cell) showed the same for the two larger models: Opus needed 7 instead of 11.7 turns on average (signature 13.5 to 7.5, field 10.5 to 7.5, shadow 11 to 6) and 24 instead of 33 seconds, Sonnet 7.2 instead of 12.5 turns and 20 instead of 29 seconds. Haiku showed no difference there (12 against 12.7, 8.3 against 7, 10 against 10.3 turns).

What it does not say: it is one project, six tasks the author chose, a few runs each, three models and one client. It counts turns and tokens, not the quality of the code. All runs were solved with and without the write gate, so the gate has not shown a measurable benefit yet: it refused one edit that was invalid Python (correctly), and it refused two correct edits (a fault the measurement uncovered, since fixed). Read it as a first sign that the direction is right, not as a benchmark. [The full record](https://github.com/manfred-kaiser/fachwerk-mcp/blob/main/docs/measurements.md) has the setup, the prompts, the checks, the versions, every table and the data of each run; `fachwerk-mcp measure` runs your own tasks the same way on your project.

## Related research

Four preprints (2026, not peer reviewed; the author read their abstracts) touch the ideas behind fachwerk-mcp. None of them measures symbol tools or the number of turns: the result above stands on its own measurement.

- [Look Before You Leap: Pre-Action Verification for LLM Agents](https://arxiv.org/abs/2609.11957) (Althoubi): a cheap, deterministic check before an action takes effect catches 95.8 % of invalid shell commands at 10.0 % false positives. For code edits, edits addressed by line number corrupt files silently, and edits addressed by function name only hit the wrong function in 12.7 % of the cases of its benchmark. That is the reason to check that a change stays inside the definition it names.
- [V³AST-Bench](https://arxiv.org/abs/2610.35188) (Feng et al.): in 86,496 runs of 11 models in 5 agent harnesses, recognising a risk in the text does not reliably stop a harmful action (Claude Opus 4.8 in Claude Code: verified harm on 20.9 % of the risk tasks). The authors ask for safety that is enforced while the agent works, which is what a blocking check does.
- [AI Coding Agents Need Better Compiler Remarks](https://arxiv.org/abs/2604.13927) (Deo et al.): precise, structured feedback gave agents a 3.3 times higher success rate than ambiguous feedback in their compiler-optimisation tasks. The answers of the write gate name rule, line and a safe alternative for the same reason.
- [Context Has a Price](https://arxiv.org/abs/2611.22238) (Yang et al.): with prefix caching, a shorter context does not make a run cheaper by itself, because agents may take more steps to make up for it. The measurement here counts turns and context, not prices.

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
