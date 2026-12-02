# Changelog

All notable changes to this project are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

## [0.1.0] - 2026-12-02

First release.

### Added

- **The write gate.** Every edit passes syntax, structure, signature, safe fixes (isort, ruff), format (black), lint and types before a file is touched. The edit is all or nothing: a failed
  check writes nothing and returns every finding. Several changes can be applied together (`code_apply_changes`).
- **The recommended chain** with a strict policy that ships with the server: black, isort, ruff, flake8, pylint, bandit, mypy and ty (language server). The tools are regular dependencies,
  so nothing needs to be installed next to the server.
- **Profiles.** `recommended` (the default) runs the chain with the shipped policy and ignores the project's own tool settings; `project` runs the tools the project names with its own
  settings; `custom` chooses per tool. A tool of the chain that cannot run blocks the write and is named (`missing_tool = "warn"` makes it a notice).
- **Baseline.** Only findings that an edit causes block it. What a file already had before the work (git HEAD, or the state at the first look) is counted, not listed;
  `code_check existing=true` lists it. Gone findings are counted as fixed. Results are cached by tool, version, settings, policy version and content.
- **Conformance harness** (`python -m tests.conformance`): mutates a project through the real tools and compares the verdict of the gate with the chain run as plain commands.
- **46 tools** in three levels (`read`, `write`, `run`): reading and searching by symbol, writing by symbol, rename, move, delete and undo, git, language-server queries, notes
  (`memory_*`), tests and commands. Tests and commands run only inside a sandbox (bubblewrap, no network, `.git` and credential files protected); without a sandbox they are refused.
- **Configuration tools** `config_get`, `config_propose` and `config_status`: the model reads the effective settings of a project with their sources and the open questions, and proposes changes
  of the interpreter, source folders, test runner and command, excluded folders, protected file patterns, the language server and the gate mode. It cannot apply them: the user confirms
  through a question of the client (MCP elicitation) or with `fachwerk-mcp config list|show|approve|reject`. Settings that widen what the model may do or weaken the checks can never be
  proposed. Confirmed settings are stored outside the project (`$XDG_CONFIG_HOME/fachwerk-mcp/projects/<hash>.toml`) and every change is written to an audit log.
- **First-use question** for the write gate: the user chooses `recommended`, `project` or `custom` once per project through the client's form, or with `fachwerk-mcp gate show|set` when the
  client cannot show one. `server_info` says whether the choice was confirmed and what the chosen profile runs.
- **Transports and clients:** stdio (`fachwerk-mcp stdio`) and HTTP on loopback with bearer tokens (`fachwerk-mcp serve`, `fachwerk-mcp token`). `fachwerk-mcp print-config` prints the entry for
  Claude Code, Codex, Cursor, OpenCode, VS Code and Zed.
- A call log with `fachwerk-mcp calls`, `fachwerk-mcp baseline clear`, and `fachwerk_info` as the manual inside the server.
- Documentation: quick start, the write gate, how the gate checks, made for Python, tools and access levels, projects, architecture and security.

### Known limits

- New suppression comments (`# nosec`, `# noqa`, `# type: ignore`, `# pylint: disable`) and changes to a project's lint configuration are not checked yet. Legitimate suppressions exist,
  so a later version has to allow them with a reason instead of blocking them.
- Whole-project checks (duplicate code, import cycles, types of the files that depend on the changed one) do not run on every write; `check_changed` and a full run cover them.
- The count of findings a project already has and the names of the serious ones are not yet part of the first-use question.
- Black and ruff's `COM812` (trailing comma) can disagree about a call that black joins onto one line. The gate then names the conflict and refuses; no text satisfies both tools.
- `source_roots` is stored as a setting but nothing acts on it yet.
- Linux only for commands and tests (bubblewrap).
