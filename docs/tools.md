# Tool sets and access levels

The server offers 38 tools by default (41 with `line_tools = true`, which adds `replace_lines`, `delete_lines` and `insert_at_line`). The names below are the names a client sees, with the
prefix `code_` for the code tools. Every tool takes an optional `project` (a folder name or an absolute path).

## Access levels

| Level | Allows |
|---|---|
| `read` | everything that only reads |
| `write` | plus the write tools, every edit through the write gate |
| `run` (default) | plus tests, only inside a sandbox (bubblewrap, no network) |

A tool above the level of the caller is not listed and a direct call is refused.

The server runs no shell commands and gives no git information. For those use the client itself or a separate MCP server. Only the tests run in the sandbox: `code_run_tests` starts the test command of the project (the setting `test_command`, or pytest or `manage.py test`).

## Tools by level

| Level | Tools |
|---|---|
| `read` (23) | `code_project_overview`, `code_outline`, `code_find_symbol`, `code_read_symbol`, `code_find_references`, `code_find_implementations`, `code_grep`, `code_read_file`, `code_read_library_source`, `code_find_strings`, `code_check_changed`, `code_check`, `code_lsp_definition`, `code_lsp_references`, `code_lsp_hover`, `code_lsp_symbols`, `code_lsp_diagnostics`, `code_restart_language_server`, `config_get`, `config_status`, `server_info`, `setup_status`, `fachwerk_info` |
| `write` (14) | `code_replace_symbol`, `code_replace_in_symbol`, `code_add_code`, `code_apply_changes`, `code_apply_patch`, `code_replace_in_files`, `code_rename_symbol`, `code_edit_file`, `code_write_file`, `code_delete_symbol`, `code_delete_file`, `code_move_file`, `code_undo_changes`, `config_propose` |
| `run` (1) | `code_run_tests` |

Each level includes the ones below it: 23 tools at `read`, 37 at `write`, 38 at `run`. `line_tools = true` adds three write tools (`code_replace_lines`, `code_delete_lines`, `code_insert_at_line`).

The write tools `code_edit_file`, `code_write_file`, `code_replace_in_files`, `code_apply_patch`, `code_delete_file`, the entries of `code_apply_changes` and the tools by line number change only Python files (`.py`, `.pyi`); another file is refused, and one such file in a call over several files refuses the whole call. `code_read_file` and `code_grep` read the whole project, except secret files and `.git`. Change other files (configuration, documentation, scripts) with the tools of your client.

The `glob` of `code_grep` and `code_replace_in_files` matches the file name (`*.py`); a pattern with a slash (`docs/*.md`, `src/**/*.py`) matches the path from the project folder, where `*` stays within one folder and `**` stands for any number of folders.

## Information about the server

- `server_info` shows the state and rights of the server: the level, the projects, what is degraded (a tool or language server that is missing), the state of ty, the gate profile and the
  proposals that wait for the user.
- `setup_status` shows whether ty is set up for the project and what is still missing.
- `fachwerk_info(topic)` is the manual of the server, one topic per call (topic `setup`: how to set up ty).

Without ty set up in the project every tool except `server_info`, `setup_status`, `fachwerk_info` and the `config_*` tools is refused with the list of what is missing.

## Settings of a project

Three tools let a model read and propose the settings of a project; the user decides.

| Tool | Level | What it does |
|---|---|---|
| `config_get` | `read` | Shows each effective setting with its source (`default`, `detected`, `pyproject` or `user`). Where the server cannot decide (several interpreters, several test runners, several source folders) it lists the candidates and the evidence instead of choosing. |
| `config_propose` | `write` | Records a proposal with a reason. It changes nothing by itself. |
| `config_status` | `read` | Lists the proposals of the project: pending, approved, rejected. |

There is deliberately no tool that approves a proposal. The user confirms it in one of two ways:

- The client shows a question (MCP elicitation) with the old and the new value and the reason. Accepting applies the change at once; declining keeps everything as it is, and the same
  proposal is not asked again in this session.
- A client that cannot show a question leaves the proposal pending. The user runs `fachwerk-mcp config list`, then `config show <id>` and `config approve <id>` or `config reject <id>`.

A model can propose: the interpreter (`python`), the folders with the packages (`source_roots`), the test runner (`test_runner`) and the test command (`test_command`), the folders left out
of the index (`ignore`), file name patterns kept from the model (`protected`), and the language server on or off (`language_server`).

A model can never propose a setting that widens what it may do (the access level, the allowed roots, the places outside the sandbox, the switches of the sandbox) or a setting that
weakens the checks (`code_gate.profile`, `code_gate.missing_tool`). The user sets those in the configuration file (see [How the gate checks](gate.md)).

The settings are stored in `$XDG_CONFIG_HOME/fachwerk-mcp/projects/<hash>.toml`, never inside the project. They rank above `[tool.fachwerk-mcp]` in the project's `pyproject.toml`, which
the server only reads. Every change is written to the audit log in `$XDG_STATE_HOME/fachwerk-mcp/audit.jsonl` with the proposer, the confirmer, the old and the new value and the time.
