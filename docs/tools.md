# Tool sets and access levels

The server offers 19 tools by default (22 with `line_tools = true`, which adds `code_replace_lines`, `code_delete_lines` and `code_insert_at_line`). The names below are the names a client sees. Every tool takes an optional `project` (a folder name or an absolute path). All tools use one set of argument names and one way to name a target: see [the tool interface](tool-interface.md).

## Access levels

| Level | Allows |
|---|---|
| `read` | everything that only reads |
| `write` (default) | plus the write tools, every edit through the write gate |

A tool above the level of the caller is not listed and a direct call is refused.

The server gives the agent no shell and no test runner. It runs only ruff, ty and a read-only `git` (to list the changed files for `code_check` and to recognise worktrees). For those use the client itself or a separate MCP server. A level `run` of version 0.1 is still accepted as `write`, with a warning.

## Tools by level

| Level | Tools |
|---|---|
| `read` (5) | `code_read`, `code_find`, `code_grep`, `code_check`, `fachwerk` |
| `write` (14) | `code_replace_symbol`, `code_replace_in_symbol`, `code_add_code`, `code_apply_changes`, `code_apply_patch`, `code_replace_in_files`, `code_rename_symbol`, `code_edit_file`, `code_write_file`, `code_delete_symbol`, `code_delete_file`, `code_move_file`, `code_undo_changes`, `config` |

Each level includes the ones below it: 5 tools at `read`, 19 at `write`. `line_tools = true` adds three write tools.

## The read tools

| Tool | Use it when | What it does |
|---|---|---|
| `code_read` | you know the name or the path | Reads a definition (with facts from the index: base classes, subclasses, uses, tests), a file (a Python file gives its outline), a folder, `path:10-40`, a library (`pkg:requests.api`), or with no target the project overview. `view` chooses another way to look: `outline`, `source`, `overview`, `refs` (the uses of a name), `impls` (subclasses), `def` and `type` (the language server). `precise` asks the language server for `refs`. |
| `code_find` | you know part of a name or the kind | Finds definitions and variables by name, with `kind`, `scope`, `exact`, `depth` and `limit`. |
| `code_grep` | you know only the text | Searches with a regular expression, the hits grouped by the definition they are in; `region` limits a Python search to the code, the strings or the SQL. |
| `code_check` | before you finish | Checks files without changing them. No target: the files changed since the last commit. A file: its findings. With `severity` or `references`, or a definition as target: the type findings of the language server. |
| `fachwerk` | you need the manual or the state | The manual and the state of the server, one `topic` per call: `info`, `status`, `settings`, `proposals`, `servers`, and the manual topics. |

`code_read` and `code_grep` read the whole project, except secret files and `.git`.

The `glob` of `code_grep` and `code_replace_in_files` matches the file name (`*.py`); a pattern with a slash (`docs/*.md`, `src/**/*.py`) matches the path from the project folder, where `*` stays within one folder and `**` stands for any number of folders.

## The write tools

Thirteen tools change Python files, every change through the write gate; `config` proposes settings (below). All of them take `dry_run=true`: the gate checks the change and the answer shows it as a diff without writing.

The write tools `code_edit_file`, `code_write_file`, `code_replace_in_files`, `code_apply_patch`, `code_delete_file`, the entries of `code_apply_changes` and the tools by line number change only Python files (`.py`, `.pyi`); another file is refused, and one such file in a call over several files refuses the whole call. Change other files (configuration, documentation, scripts) with the tools of your client.

A write starts its answer with a line that names what the target was (`Target: pkg/models.py:Article.headline (lines 10-14)`). A name that several definitions have is refused with the matches and a `Next:` line that gives the targets to use. `code_replace_in_files` takes `expected` (the number of hits you expect; if it differs, nothing happens) and `hits` (only some of the numbered hits).

## Information about the server

`fachwerk` with a `topic`:

- `info` shows the state and rights of the server: the level, the projects, what is degraded (a tool or language server that is missing), the state of ty, the gate profile and the proposals that wait for the user.
- `status` shows whether ty is set up for the project and what is still missing.
- `servers` shows the language servers; with `restart` (`all`, `types` or `lint`) it starts them again.
- `settings` and `proposals`: see below.
- `setup`, `start` and the other manual topics: the manual of the server, one topic per call (`setup`: how to set up ty).

Without ty set up in the project every call is refused with the list of what is missing, except `fachwerk` with the topics `info`, `status`, `setup`, `settings` and `proposals`, and `config`.

## Settings of a project

A model can read and propose the settings of a project; the user decides.

| Call | Level | What it does |
|---|---|---|
| `fachwerk` with the topic `settings` | `read` | Shows each effective setting with its source (`default`, `detected`, `pyproject` or `user`). Where the server cannot decide (several interpreters, several test runners, several source folders) it lists the candidates and the evidence instead of choosing. |
| `config` (`settings`, `reason`) | `write` | Records a proposal with a reason. It changes nothing by itself. |
| `fachwerk` with the topic `proposals` | `read` | Lists the proposals of the project: pending, approved, rejected. |

There is deliberately no tool that approves a proposal. The user confirms it in one of two ways:

- The client shows a question (MCP elicitation) with the old and the new value and the reason. Accepting applies the change at once; declining keeps everything as it is, and the same
  proposal is not asked again in this session.
- A client that cannot show a question leaves the proposal pending. The user runs `fachwerk-mcp config list`, then `config show <id>` and `config approve <id>` or `config reject <id>`.

A model can propose: the interpreter (`python`), the folders with the packages (`source_roots`), the test runner (`test_runner`, it only shapes the hints that name the tests), the folders left out
of the index (`ignore`), file name patterns kept from the model (`protected`), and the language server on or off (`language_server`).

A model can never propose a setting that widens what it may do (the access level, the allowed roots) or a setting that
weakens the checks (`code_gate.profile`, `code_gate.missing_tool`). The user sets those in the configuration file (see [How the gate checks](gate.md)).

The settings are stored in `$XDG_CONFIG_HOME/fachwerk-mcp/projects/<hash>.toml`, never inside the project. They rank above `[tool.fachwerk-mcp]` in the project's `pyproject.toml`, which
the server only reads. Every change is written to the audit log in `$XDG_STATE_HOME/fachwerk-mcp/audit.jsonl` with the proposer, the confirmer, the old and the new value and the time.
