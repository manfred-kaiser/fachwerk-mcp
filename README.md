<p align="center">
  <img src="https://raw.githubusercontent.com/manfred-kaiser/fachwerk-mcp/main/docs/_static/icon.svg" width="96" height="96" alt="fachwerk-mcp">
</p>

<h1 align="center">fachwerk-mcp</h1>

<p align="center">
  <strong>Symbol tools for coding agents on Python projects. Finding callers took about half the turns or fewer, a rename a quarter to a third.</strong><br>
  Beta · tested on Linux
</p>

<p align="center">
  <a href="https://pypi.org/project/fachwerk-mcp"><img src="https://img.shields.io/pypi/v/fachwerk-mcp" alt="PyPI"></a>
  <a href="https://pypi.org/project/fachwerk-mcp"><img src="https://img.shields.io/pypi/pyversions/fachwerk-mcp" alt="Python versions"></a>
  <a href="https://github.com/manfred-kaiser/fachwerk-mcp/actions/workflows/ci.yml"><img src="https://github.com/manfred-kaiser/fachwerk-mcp/actions/workflows/ci.yml/badge.svg" alt="CI"></a>
  <a href="https://github.com/manfred-kaiser/fachwerk-mcp/blob/main/LICENSE"><img src="https://img.shields.io/github/license/manfred-kaiser/fachwerk-mcp" alt="License"></a>
</p>

An MCP server that gives your agent an index of every function, class and method (every "symbol") in your Python project, so it looks things up by name instead of searching files. One call finds all callers of a function, reads one method instead of the whole file, or renames a function over many files. On a project of about 150 files, finding callers took 2 to 3 turns instead of 5 to 6, and a rename over three files 4 to 5 instead of 12 to 17.7, with every task solved. The write tools check each change with ruff (linter) and ty (type checker) before it is written.

## Quick start

Needs Python 3.12+ and [uv](https://docs.astral.sh/uv/getting-started/installation/) (brings `uvx`), or `pip install fachwerk-mcp`. Your project needs a virtual environment with its dependencies installed (a `.venv` in the project folder is found by itself): ty reads your packages from there.

**1. Connect your client.** Run this in the project folder, then start (or restart) your agent:

```sh
uvx fachwerk-mcp init
```

`init` finds the clients on your machine (Claude Code, Codex, OpenCode, Cursor, VS Code; for Zed it prints the entry) and asks for each one whether to connect it. It writes only that client's entry (for OpenCode, Cursor and VS Code a file in the project folder), and an entry that exists stays. Name a client to skip the question (`uvx fachwerk-mcp init claude-code`), use `--all` to connect every client found, or print an entry yourself (`uvx fachwerk-mcp print-config <client>`). For Claude Code the entry makes it load the tools from the first turn.

**2. Check it** (optional): `uvx fachwerk-mcp doctor` checks the installation and the project, starts the server once as a client would, and says how to fix each problem.

**3. Start working.** ruff and ty come with the server and need no configuration; ty uses your ty configuration if you have one. If something is wrong (no environment found, a ty rule the checks depend on switched off), the server says what and gives the command that fixes it; `fachwerk` with `topic=status` lists the same. More: [ty setup](https://github.com/manfred-kaiser/fachwerk-mcp/blob/main/docs/ty-setup.md), [Quick start in detail](https://github.com/manfred-kaiser/fachwerk-mcp/blob/main/docs/quickstart.md).

## Fewer turns

Claude Code ran three tasks on a Python project of about 150 files ([ssh-mitm](https://github.com/ssh-mitm/ssh-mitm), commit d516621): name the callers of a function, rename a function over three files, and fix a seeded bug. A check after each run (the tests, or the list of callers against the real one) decided whether the task was solved. Every run in the table was solved. Each cell is the average of 2 runs (Opus, Sonnet) or 3 runs (Haiku). "Without" means the client's own search, read and edit tools; "with" means fachwerk-mcp loaded from the first turn.

| Task | Model | Without fachwerk-mcp | With fachwerk-mcp |
|---|---|---|---|
| Callers of a function | Opus | 6 turns, 10 s | **3 turns, 5 s** |
| | Sonnet | 6 turns, 9 s | **2 turns, 3 s** |
| | Haiku | 5 turns, 8 s | **2.7 turns, 4 s** |
| Rename over three files | Opus | 12 turns, 27 s | **4 turns, 15 s** |
| | Sonnet | 15.5 turns, 28 s | **4 turns, 14 s** |
| | Haiku | 17.7 turns, 27 s | **5 turns, 17 s** |
| Fix a seeded bug | Opus | 9.5 turns, 20 s | 9 turns, 18 s |
| | Sonnet | 8.5 turns, 14 s | 8.5 turns, 13 s |
| | Haiku | 11 turns, 19 s | 11.3 turns, 18 s |

Time fell with the turns: 4 to 6 s less for callers, 10 to 14 s less for a rename. The bug fix needed about the same number of turns with and without the tools. The tool descriptions add about 9,000 tokens to the first turn; the symbol tasks still needed half the turns or fewer. A second set of three tasks (change a signature, add a required field, rename a member shared by other classes) showed the same for Opus and Sonnet, averaged over the three: Opus 7 turns instead of 11.7, Sonnet 7.2 instead of 12.5. Haiku needed 10 either way.

Version 0.3.0 has 19 tools with one argument vocabulary instead of 37. Sonnet on four tasks of the same project, 5 to 8 runs per arm, 46 of 46 solved ([record](https://github.com/manfred-kaiser/fachwerk-mcp/blob/main/docs/measurements-0.3.md)):

| Task | Own tools | 0.2 | 0.3 | Saving of 0.3 against own tools |
|---|---|---|---|---|
| Callers of a function | 6.0 turns | 3.0 | **3.0** | 50 % |
| Rename over three files | 15.2 | 6.0 | **5.4** | 65 % |
| Change a signature | 16.2 | 10.0 | **7.2** | 56 % |
| Find a cause without the test naming it | 16.8 | not run | **14.0** | 16 % (interval 6 to 25 %) |

The cost per run falls by 14 to 26 %. Against 0.2 only the signature task changed clearly (10.0 to 7.2 turns); the others stayed the same or fell slightly. The tasks are regular and the new tool texts are shorter as well as fewer, so the numbers do not say how much of the gain is the smaller set. The last task was repaired five times before it measured a search; its test used to name the cause.

One project, six tasks, 2 or 3 runs each in the first series; the measurement covers turns and tokens, not code quality. [The full record](https://github.com/manfred-kaiser/fachwerk-mcp/blob/main/docs/measurements.md) has the setup, prompts, checks and data of every run, and `fachwerk-mcp measure` runs your own tasks on your own project with the same method.

## Tools

19 tools. The [full list](https://github.com/manfred-kaiser/fachwerk-mcp/blob/main/docs/tools.md) describes each one, [the interface](https://github.com/manfred-kaiser/fachwerk-mcp/blob/main/docs/tool-interface.md) the argument names and the way to name a target. Access is `read` or `write` (default). The server gives the agent no shell and no test runner; it runs only ruff, ty and a read-only `git` (to find the files `code_check` checks).

- **Read:** `code_read` (a definition, a file, an outline, `path:10-40`, a library with `pkg:module`, the uses of a name with `view=refs`, the project overview with no target), `code_find` (by part of a name or kind), `code_grep` (hits grouped by the definition they are in)
- **Check without writing:** `code_check` (the changed files, one file, or the type findings of ty)
- **Change:** `code_rename_symbol`, `code_replace_symbol`, `code_replace_in_symbol`, `code_edit_file`, `code_apply_changes`, `code_move_file`, `code_undo_changes` and six more; every one takes `dry_run`
- **State and settings:** `fachwerk` (the manual and the state of the server), `config` (propose a setting; the user confirms)

How they behave:

- **One target syntax.** A path, `path:Class.method`, `path:10-40`, a name or `pkg:module` names what a call is about, in every tool. A write that names several definitions is refused with the matches.
- **Rename by definition.** `code_rename_symbol` renames one definition with its overrides and calls; a second function of the same name stays, and a name already in use in that scope is refused. Calls whose receiver it cannot resolve are listed with file and line, so nothing is skipped silently (`by_name=true` renames them too). Strings, comments and other files are not touched, and the answer says so.
- **All or nothing.** A change over several files (a rename, `code_apply_changes`, `code_move_file`) is written only if every file passes the gate.
- **Moves keep imports working.** `code_move_file` fixes the imports in other files, relative ones too, and can move a single function or class with the imports it needs.
- **Undo.** `code_undo_changes` takes back the last changes of the write tools; a change whose files you edited differently since stays untouched. Only changes made since the server started can be undone.
- **Always current.** An answer of the index equals what a freshly built index would say. The index, settings and logs live in the XDG folders, not in your project.
- **Local.** ruff, ty and the index run on your machine; the server makes no network calls of its own (`fachwerk-mcp measure` runs Claude Code, which does).

<p align="center">
  <img src="https://raw.githubusercontent.com/manfred-kaiser/fachwerk-mcp/main/docs/_static/architecture.svg" width="760" alt="OpenCode, Claude Code and other MCP clients connect over stdio or HTTP to one fachwerk-mcp server. The server holds a registry of allowed projects, a symbol index, ruff and ty as language server, and works on several Python projects.">
</p>

One client by default. For several projects or clients, `fachwerk-mcp serve` shares one server (HTTP, by default on `127.0.0.1`, bearer token).

## Write gate

Every change made with the `code_*` write tools goes through the [write gate](https://github.com/manfred-kaiser/fachwerk-mcp/blob/main/docs/gate.md), which checks the new text before anything is written. These tools replace the client's Python file tools. A finding either blocks the write or is advice: shown, with the change still written.

<p align="center">
  <img src="https://raw.githubusercontent.com/manfred-kaiser/fachwerk-mcp/main/docs/_static/demo.svg" width="760" alt="Demo: a change of four edits in three files uses yaml.load. The answer names the rule S506, the line and the safe alternative, and nothing is written. With yaml.safe_load all three files are written, with an advice about an unused variable.">
</p>

- **Syntax** for the lowest Python version of the project.
- **Structure**: a change stays inside the definition it names.
- **ruff** with a fixed rule set, so the same change gets the same answer in every project; your ruff configuration is ignored. Rules for certain errors block (for example syntax errors); an unused import or variable is advice.
- **[Security](https://github.com/manfred-kaiser/fachwerk-mcp/blob/main/docs/security-checks.md)**: ruff `S` rules in non-test files. Dangerous calls such as `yaml.load`, `eval` or `pickle` block. Other findings are advice.
- **ty**: advice only, it never blocks a write. It uses your project's configuration.

If a check blocks, nothing is written. The answer lists every finding with rule, line and safe alternative, and the agent retries. `code_apply_changes` takes up to 20 changes in 10 files. The gate judges only what a change introduces: findings that the old text already had do not count. The text that is written is the text the agent sent; there is no formatter and no automatic fix.

In a test on four projects, the blocking rules refused none of 867 harmless changes and none of 560 half-finished edit states (the changes and states were made by the author; [details](https://github.com/manfred-kaiser/fachwerk-mcp/blob/main/docs/why-ruff-and-ty.md)). The structure check once refused two correct edits; that bug is fixed. The gate is a first version and not tuned yet; tuning is planned.

## Scope and limits

- The gate covers every change made with the `code_*` write tools, which change `.py` and `.pyi` files. Other files go through your client's tools.
- The checks catch mistakes, not a hostile agent: `# noqa: S...` or `# nosec` in new code accepts a finding.
- Version 0.x: interfaces can change.
- Django: ty cannot see `Model.objects` without help, and it reports reverse relation names as missing even with django-stubs ([details](https://github.com/manfred-kaiser/fachwerk-mcp/blob/main/docs/ty-setup.md#django)).

## Related research

Published work on coding agents mostly points the same way as the measurement. Most are 2026 preprints, not peer reviewed unless noted, summarised from their abstracts. None tests these tools.
- [TurnCost](https://arxiv.org/abs/2610.15093) (Kumar, Pandey): in 600 coding-agent trajectories, the turn count explains 84% of the variance in log cost, the size of the observations 4%. The authors do not show that turns can be removed without losing task success; here every run was checked for success.
- [The Limits of Long-Context Reasoning in Automated Bug Fixing](https://arxiv.org/abs/2602.16069) (Raju et al., ICLR 2026 workshop): successful agent trajectories usually stay under 20k to 30k tokens, and longer accumulated context correlates with lower success. [Understanding Code Agent Behaviour](https://arxiv.org/abs/2511.00197) (Majgaonkar et al.) found failed trajectories consistently longer than successful ones. Both are correlations: a hard task also makes a long one.
- [SWE-agent](https://arxiv.org/abs/2405.15793) (Yang et al., NeurIPS 2024): language-model agents need interfaces designed for them, much as developers need IDEs.
- [CODESTRUCT](https://arxiv.org/abs/2604.05407) (Kim et al., accepted at ACL 2026): an agent that reads and edits named code entities (AST nodes) instead of text spans improves Pass@1 by 1.2 to 5.0% and uses 12 to 38% fewer tokens for most models on SWE-Bench Verified.
- [Formal Architecture Descriptors as Navigation Primitives](https://arxiv.org/abs/2604.13108) (Jin): giving the agent the architecture of the code reduces navigation steps by 33 to 44% in 24 localization tasks (one model, Claude Sonnet 4.6).
- [Code Isn't Memory](https://arxiv.org/abs/2606.22417) (Bhola et al.): a structural codebase index had a lower cost per solved task than an agentic-grep baseline (compared across two agent harnesses; model fixed at Claude Opus 4.7, three seeds). The authors expect the benefit where changes span several files.
- [Look Before You Leap: Pre-Action Verification for LLM Agents](https://arxiv.org/abs/2609.11957) (Althoubi): a cheap, deterministic check before an action takes effect caught 95.8% of invalid shell commands at 10.0% false positives. In its benchmark, edits addressed by function name hit the wrong function in 12.7% of cases; the structure check does not catch that, it only stops an edit that leaves the definition it names.
- [V³AST-Bench](https://arxiv.org/abs/2610.35188) (Feng et al.): in 86,496 runs of 11 models in 5 harnesses, recognising a risk does not reliably stop a harmful action. The gate checks before anything is written, so it does not depend on the agent noticing the risk.
- [AI Coding Agents Need Better Compiler Remarks](https://arxiv.org/abs/2604.13927) (Deo et al., a 3-page workshop paper): precise compiler remarks gave a 3.3 times higher success rate in compiler-optimisation tasks. The answers of the gate name rule, line and a safe alternative in the same spirit.
- [Does a Language Server Save Tokens for Coding Agents?](https://arxiv.org/abs/2608.13568) (Xu): a preliminary study on Python and TypeScript with three Claude models, which found the answer "conditional and usually negative". Models default to grep for named symbols, and an added language server cost 6 to 118% more tokens. In multi-file renames grep solved every task, while a language server that only returns locations failed about three quarters of them by missing a call site. fachwerk-mcp answers references from its own index, and `code_rename_symbol` edits the files and lists what it left alone; the paper does not test that design.
- [How Much Static Structure Do Code Agents Need?](https://arxiv.org/abs/2606.26979) (CodeAnchor): in a pilot on 20 SWE-bench tasks, agents rarely used an optional call-graph tool and relied on grep. fachwerk-mcp loads its tools from the first turn, so the agent has them without having to ask for them.
- [Tool Attention Is All You Need](https://arxiv.org/abs/2604.21816) (Sadani, Kumar): loading every tool description up front costs tokens on every turn, estimated at 10k to 60k with several servers (projections, not measurements). The descriptions of fachwerk-mcp are about 9,000 tokens, and the runs above include them.
- [An Empirical Study of Harness Design for Coding Agents](https://arxiv.org/abs/2609.20804) (Fan et al.) and [Context Has a Price](https://arxiv.org/abs/2611.22238) (Yang et al.) both say turns are not the whole bill. Predefined tools help models that are weak with bash, strong bash users do well with bash alone, and with prefix caching shorter prompts do not guarantee cheaper runs. All three models gained on the symbol tasks here; the measurement counts turns and tokens, not prices.

[Changelog](https://github.com/manfred-kaiser/fachwerk-mcp/blob/main/CHANGELOG.md) · Built on the official [MCP Python SDK](https://github.com/modelcontextprotocol/python-sdk). MIT licensed.
