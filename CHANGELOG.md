# Changelog

All notable changes to this project are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Added

- ty of the project is required: every tool except `server_info`, `fachwerk_info`, `setup_status` and `config_*` is refused until ty is installed, configured and finds the environment.
- `setup_status` and the manual topic `setup` say what is missing and how to set ty up.
- Every write adds ty advice for new findings of the attribute, argument and import rules; it never blocks.
- Each ty finding carries a hint: fix the code first, and which ignore comment ty honors if it cannot be fixed (`# ty: ignore[rule]`, not the codes of mypy).
- `code_read_library_source` reads and searches installed libraries and the standard library of the project interpreter.
- The write gate blocks insecure patterns (`yaml.load`, `verify=False`, `shell=True` with a variable, `eval`, `pickle`, `mktemp`, `autoescape=False`, unsafe XML parsers); `# noqa: S...` or `# nosec` accepts one.
- The syntax is checked against the lowest Python version of the project (`requires-python`, else the Python of the server).
- A write that takes 1 s or longer ends its checks with a line `Time: 9.4 s (ruff 0.7, rest 0.4)`; the call log keeps the steps.
- A virtual environment activated with `VIRTUAL_ENV` (outside the project) is used as the project interpreter, after the setting and `FACHWERK_MCP_PYTHON`.
- The version of ruff is recorded per project; a changed version is warned once per session (`fachwerk-mcp gate versions`, `gate accept-versions`).

- The first write of a session names the Python version the syntax is checked against; `python_requires` of `setup.cfg` and `setup.py` is read when `requires-python` is missing.
- `code_rename_symbol` lists the places it left alone with file and line when the language server does not know the receiver.
- The first refused call names what the server found in the project (interpreter, ty, configuration, Python version, dependency tool, Django) with install commands, a configuration block and the decisions for the user.
- Refused calls after the first one in a session answer with one short sentence pointing to `setup_status` and `fachwerk_info`; a changed state gives the full message again.
- `setup_status` runs `ty check` over the project (10 s limit), names unresolved imports as an incomplete environment, warns when ty uses another environment than the project interpreter, and reports the ty version, its rule names and the message of ty about an invalid configuration.
- The manual topic `setup` is the same text as the first message; Django projects get the configuration with django-stubs, `missing-union-attribute` off and attribute and argument rules off for tests.
- A core rule switched off by an `[[overrides]]` entry for non-test files blocks like one switched off in `[rules]`; a configuration that ty rejects is named with ty's message.

### Changed

- `code_edit_file`, `code_write_file`, `code_replace_in_files`, `code_apply_patch`, `code_delete_file` and the tools by line number change only Python files (`.py`, `.pyi`).
- The message of a missing ty is short; the full instructions are in the manual topic `setup`, `setup_status` lists what is missing.
- `code_apply_changes` takes a JSON list as well as its text and answers a wrong value with an example.
- Advice is labelled `[hint]`, a multi-line ty message shows its first line cut at a word, `server_info` writes the project path once.
- The ty advice of a change over several files is made on the state after the whole change.
- The search for uses in the answer of a write stops after 1 s.
- The write gate has one profile, `light`: syntax, structure, a fixed set of ruff rules and the security rules of ruff; only new findings block.
- ty and ruff are the only linters; ty comes from the project, not from the server.

### Removed

- The profiles `recommended`, `project` and `custom`, black, isort, flake8, pylint, bandit, mypy, the baseline, the check of dependent files and the first-use question.
- The commands `gate set` and `baseline clear`, the setting `gate_mode` and the keys `mode`, `steps`, `tools`, `chosen`, `chain` and `pylint` of `[code_gate]`.
- The tools `code_run_command`, `code_git_status`, `code_git_diff`, `code_git_history`, `code_list_files` and `memory_*` (existing notes stay on disk); the question about a path outside the sandbox.
- The tool `code_run_tests`, the access level `run` and the bubblewrap sandbox: the server runs no command for the agent, the client runs the tests. The default level is `write` (37 tools). A level `run` on a command line, in a configuration file or in a stored token is still accepted, read as `write`, with one warning on stderr.
- The `[sandbox]` table and the settings `test_command`, `protect_git`, `paths_ro`, `paths_rw` and `programs`; a leftover `[sandbox]` table is named in the error. The test runner (`test_runner`) only shapes the hints that name the tests.

### Fixed

- The manual no longer says to restart the language server after a configuration change; ty restarts by itself.
- `code_undo_changes` takes back a rename, a batch or a move as one step also after 30 earlier changes.
- `code_add_code` puts new imports into the import block of the file and skips imports that are already there.
- `code_delete_symbol` keeps the usual number of blank lines and removes the comment block above the definition.
- `code_edit_file` accepts a new definition put in front of or behind the one `old_string` names.
- `code_run_tests` imports the sources of the project before an installed copy and finds pytest in `setup.cfg` and `tox.ini`.
- `fachwerk-mcp print-config` writes the absolute path of the installed `fachwerk-mcp` script when `uvx` is not on the PATH.
- The refusal "is not an allowed project" lists the allowed projects and says how to allow another one (`--root`).
- `code_replace_in_files` and `code_grep` find files with a glob that has a path (`docs/*.md`, `src/**/*.py`).
- `code_find_strings sql=true` no longer reports sentences such as `delete from the cache`, finds `DROP TABLE` and counts `.execute()` with an SQL string on any receiver.
- `code_project_overview` shows `dependencies dynamic` when the source of dynamic dependencies is unknown and marks a dynamic version.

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
