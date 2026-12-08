# Changelog

All notable changes to this project are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

## [0.4.0] - 2026-12-08

### Added

- `fachwerk-mcp init` ends with the checks of `doctor`: `Ready.` with the step each client needs to load the server, or `Still to do:` with the commands, in the order to run them. `Good to know:` lists what does not stop the server (an environment an editor activates instead of the one found, packages only tests need). `--no-check` leaves the checks out, `--dry-run` writes nothing and says what would be written.
- `init --python <path>` remembers the Python of the project (a program or an environment folder) in the settings of the user, never in the project; the program is started once and refused when it does not run. On a terminal without a Python found, `init` offers the hatch environments that exist and lets you type a path.
- `--json` for `init` and `doctor`: the result as data, never a question. Exit status: 0 when every client worked, 1 when a client failed, 2 for a wrong argument.
- `fachwerk-mcp remove [client ...] [--all] [--python] [--user] [--force] [--dry-run] [--json]` takes back what `init` wrote: the entry of a client (the file goes when nothing else is in it; a file with comments, or a Codex definition that cannot be cut out safely, is named for a step by hand) and, with `--python`, the remembered Python. Without a name it asks for each entry on a terminal.
- An environment that is activated by an editor (`VIRTUAL_ENV`) or selected in VS Code, VSCodium or Cursor with the Claude Code extension can differ from the one in the project, and the server then runs in that one. `init` and `doctor` say so (read-only, best effort); on a terminal `init` offers to fix one environment for the project. The `fachwerk` tool (topics `info`, `status`, `settings`) tells the agent the same.
- `doctor` reports what it did not check (`--no-start`), finds an environment folder that holds no interpreter that can be run, and says which clients are connected (also a file with comments, and a Codex table that differs). It starts the server the way each connected entry says (`uvx fachwerk-mcp stdio` with the variables of the entry) and asks Claude Code with `claude mcp get`; a failure is a `Still to do:` item.
- `fachwerk` with `topic=info` and `doctor` say which version runs and where it comes from: a package index (PyPI, unless pip or uv is set up for another one), a local folder (editable or a copy), git with the commit, an archive, or a source folder that was never installed, with the installer and the folder of the files. `doctor` shows a release as `ok` and anything else as a `note`, and says when an editable installation records another version than the code that runs.

### Changed

- hatch is run only with your consent, because `hatch env show` runs the code of a custom environment collector that the project's own configuration names. `init` asks first on a terminal; `init --hatch` and `doctor --hatch` say yes in advance. Without it the fix lines are the commands as text.
- `init` no longer asks whether to remember the Python of the project when the environment is found in it and nothing points elsewhere; `doctor` reports a change.
- `init` without a client name connects nothing and exits with 2 when there is no terminal to ask on, or when no client was found; it names the clients found. `--all` together with a client name is an error. A folder that is no Python project, a folder inside a project and the home folder are refused.
- The report of `doctor` has the statuses `ok`, `note`, `warn` and `FAIL`; what is only information is a `note`, so a report with nothing to do no longer looks like a warning.
- The first message about a missing environment names the steps for the manager of the project (hatch: `hatch env create`, then `init --python "$(hatch env find)"`) and offers `pip install -e .` only when the project lists its dependencies. The fix message for a ty rule that is switched off names the rules to switch on.

### Fixed

- Claude Code: the state of the entry comes from the status line of `claude mcp get` (connected, failed with its reason, waiting for approval). An entry that does not connect is "entry differs" for `init` and a failed check for `doctor`; a `claude mcp get` that does not answer in time is "cannot tell", not "not connected".
- OpenCode: `init` and `doctor` compare only the entry (`mcp.servers.fachwerk`), not `$schema`; a differing entry or a value that is no table is reported on the first run; comments, trailing commas and a byte order mark are read; the older flat entry `mcp.fachwerk`, which OpenCode prefers, and entries in `.opencode/` or in the global configuration (`XDG_CONFIG_HOME` counts) are found; the written file keeps non-ASCII text; a read-only file is not replaced.
- Codex: the table is appended only when the result is valid TOML (an `mcp_servers` written as an inline table needs a manual step); a file written by `init` keeps its permissions.
- `doctor` suggests `rm -rf` only for a folder that is shown to be an environment (`pyvenv.cfg` or `conda-meta`); `conftest.py`, `test_*.py`, `*_test.py` and `noxfile.py` count as test files for the packages only tests need.
- A Python program that cannot be run is no environment (setting, `FACHWERK_MCP_PYTHON` and the places searched alike); the note says what to name instead.
- A rule that ty knows under an old name (`unresolved-import`) counts as switched off when the configuration sets it to `ignore`.
- Ctrl-C ends the commands with `Interrupted.` and status 130; `init` without standard input does not crash; writing a client file that fails (a folder without write permission) prints the entry to add by hand.
- `doctor` and `init` start the program of an entry in a file of the project (`.cursor/mcp.json`, `.vscode/mcp.json`, `opencode.json`) only when it is exactly what `init` writes; an entry that names another program or sets variables is reported as differing and not run, because anyone who wrote the project can write that file. Entries in your own Codex file are started as before.
- `remove` takes out an entry of Claude Code only when it starts fachwerk-mcp (`--force` removes another one) and only in the scope it is asked for (`--user` for the user scope); a Codex table with settings of yours (a timeout, an `env` table) stays unless `--force`, and the comment above the next table is kept. `claude mcp get` failing for another reason than a missing entry is no longer taken for "no entry".
- `init --python` refuses a program that does not answer as a Python 3. `init` no longer says that the start of the server was not checked, shows the full text of each item under `Still to do:`, and passes `--hatch` on to its closing check. `doctor --no-start` does not ask Claude Code with `claude mcp get`, which starts the server.
- Advice names `uvx fachwerk-mcp ...` when `fachwerk-mcp` is not on the PATH but `uvx` is, so the commands it prints run for a user who started it with `uvx`. A start of an entry that fails names the reason instead of `ExceptionGroup`, and its fix is to run the entry by hand, not `--force`.
- The origin line names a source folder when the code that runs is not where the installation put it (a copy of the source on the search path next to another installation).

## [0.3.0] - 2026-12-07

### Fixed

- `code_edit_file` accepts a field put in front of a method and a text that reaches from the end of a class into the code behind it.
- `code_replace_symbol` accepts new definitions next to the replaced one (same class or module, not in the file yet); it no longer drops them from the check.
- `code_add_code` with `where="start"` puts the new lines in front of the first statement behind the docstring.
- The refusal of a change outside the named code says which part the edit covers.
- `code_edit_file` accepts a text that reaches over several definitions (the end of one class and the head of the next).
- `code_delete_symbol` deletes a module level or class level variable.
- The language servers and the type advice of the write gate use the `python` setting of the project, also for an environment outside the project folder.
- `config` no longer waits without end for a question the client never answers: after two minutes the proposal stays pending.

### Changed

Breaking: tool names and argument names change; there is no compatibility layer.

- 19 tools instead of 37. `code_read`, `code_find`, `code_grep` and `code_check` replace the 15 read tools (`code_outline`, `code_find_symbol`, `code_read_symbol`, `code_read_file`, `code_read_library_source`, `code_find_references`, `code_find_implementations`, `code_find_strings`, `code_project_overview`, `code_check_changed` and the five `code_lsp_*` tools).
- `fachwerk` replaces `server_info`, `setup_status`, `fachwerk_info`, `config_get`, `config_status` and `code_restart_language_server` (argument `topic`); `config` replaces `config_propose`.
- The list of tools the client receives is a quarter smaller (16,900 characters instead of 22,500).
- One argument vocabulary for all tools (`target`, `query`, `scope`, `old`, `new`, `regex`, `all_matches`, `dry_run`, `limit`, `offset`, `max_chars`, `context` and a few more) and one target syntax: a path, `path:Class.method`, `path:10-40`, a name, or `pkg:module` for a library.
- The write tools, the line tools, `code_apply_changes` (`ops`, each change with a `target`) and `config` (`settings`) use that vocabulary.
- A refused call starts with `Refused:`.
- A write starts its answer with the line `Target: ...`; a name that several definitions have is refused with the matches and a `Next:` line.
- Every write tool takes `dry_run`: it checks the change and shows it as a diff without writing.
- `fachwerk-mcp measure` keeps a folder per run (command, stderr, diff, final working copy, check output, server state) and adds the cost in dollars and the cache tokens to `runs.csv`; `--warmup` makes one run per arm first that is not counted.
- `fachwerk-mcp measure --server PROGRAM` names the server of the arms with the server, to compare two installed versions.

### Added

- `fachwerk-mcp doctor` warns when a hook or a settings file of Claude Code names a tool that no longer exists.

## [0.2.0] - 2026-12-06

### Added

- `fachwerk-mcp measure tasks.toml`: runs tasks of your own with Claude Code, with its own tools and with the server (arms `own`, `on-demand`, `always`), in a copy of the project per run, decides with a check command whether each task was solved, and writes `runs.csv`, `summary.md` and the raw streams. It starts paid agent sessions, so it asks first (`--yes`, `--dry-run`), and it continues an interrupted measurement. See [measurements](docs/measurements.md).
- `not-callable` is the eighth rule of the ty advice (a call of a value that is not callable, `f(x)()` where `f` returns a string). Evidence in [why ruff and ty](docs/why-ruff-and-ty.md), 3.3: a real defect of an agent run that tests did not catch, 238 of 238 mutants found, and no false alarm on the new code of 72 runs. Optional like `unknown-argument`: a project may switch it off.
- `docs/measurements.md` and `docs/measurements-runs.csv`: the series of measurements (turns with and without the tools; Opus, Sonnet, Haiku) with setup, prompts, checks, versions, every table and the data of each run.
- `fachwerk-mcp init [client ...]` connects clients to the server: with names it does what is named; without names it asks for each client found (`--all`: without asking; no terminal: nothing is written): `claude mcp add` for Claude Code, a table in the Codex configuration, the JSON files of Cursor, VS Code and OpenCode (a file with comments is left alone and the entry printed). It writes only the entry of the client, runs again without harm, and has `--dry-run`, `--force`, `--project` and `--user`.
- `apply_changes` takes `delete_symbol` as a change; uses in files the same call has already changed do not hold the deletion back.
- A name that is not found is answered with the similar definitions (`Did you mean src/a.py:Leaf.own?`).
- The call log names more reasons for a refusal (`no_match`, `placeholder`, `wrong_name`, `too_many`) instead of `other`.
- `hatch run mutate:run` is an opt-in mutation test of the modules whose text the agent reads; the test suite runs with `pytest -n 4` (a quarter of the time).
- `fachwerk-mcp doctor` checks the installation and a project (ruff, ty, the environment, the packages ty cannot resolve), starts the server once over stdio as a client does, names the fix for each problem and exits with 1 when one keeps the server from working.
- ty is installed with the server (dependency `ty>=1.0,<2`, like ruff) and needs no configuration of the project: its defaults report every rule the server uses. A ty in the project environment is preferred, a `ty.toml` or `[tool.ty]` table is respected. Every tool except `server_info`, `fachwerk_info`, `setup_status` and `config_*` is refused only when ty cannot run: no program, no environment, a required rule switched off, or a configuration ty rejects.
- A Django project without django-stubs and without a ty configuration: the server gives ty a configuration from its state folder (never from the project) that reads Django as `Any`, so models, managers and fields raise no false findings such as `Class has no attribute objects`. A ty configuration of the project wins; with django-stubs installed ty gets nothing extra.
- ty is always started with the virtual environment of the project interpreter (`VIRTUAL_ENV`, as for the language server), also for its checks in `setup_status`, so a ty that lives elsewhere knows the packages of the project.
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

- `allow_multiple` of `edit_file`, `replace_in_symbol` and `apply_changes` also works for a literal text (it replaces every occurrence); before, it needed `mode="regex"`. A text that occurred twice was the most frequent refusal in the measurement (5 of 8 refusals of the tools), and the regular expressions the agents wrote instead led to a failed call of their own. The refusal now names `allow_multiple=true`.
- Claude Code is connected with `claude mcp add-json` and `alwaysLoad: true` (`init`, `print-config`, the daemon hint): Claude Code otherwise loads the tools of a server only when the model searches for them, and the model then does not use the reading tools. Measured on a real project, two runs per task: callers of a function 2 turns and about 170 output tokens instead of 6 turns and about 1,000; a rename 4 turns instead of 15, 450 output tokens instead of 2,700.
- A message about a deleted definition no longer says "Warning ... still used" for hits by name: the uses the syntax assigns to it refuse the deletion, the others are named as "also occurs ... which the index cannot tie to the deleted definition".
- A report no longer shows an empty line after the last line of the text as a line of its own.
- A regular expression with an empty group `()` is refused: it is almost always the parentheses of a call written as in the code, matches only the text before them and leaves the old parentheses behind (`detect(os.environ)()`); the answer says to write `\(\)`.
- `replace_in_symbol`: an `old_string` that ends with a line break keeps whole lines when the `new_string` does not end with one.
- The first refused call of a session is a few lines: what is missing, the command that fixes it for the tool of the project (`uv sync`, `poetry install`, a venv with `pip install -r requirements.txt` or `-e .`), and the way back (`setup_status`). The long instructions are the manual topic `setup`.
- A ty program is searched in the environment of the project, then next to the server, then on the `PATH` (a ty the user has elsewhere does not change what the server was tested with).
- `fachwerk-mcp print-config <client> --root <path>` (repeatable) writes the project roots into the entry, so one stdio server works on several projects; `server_info` without a project lists the projects and the ty state of each instead of refusing the call.
- The install command for ty follows the project: `uv add --group <group>` or `uv add --optional <extra>` with the dependency group or extra the project keeps its tools in (named for lint, check, type or dev), `uv add --dev` only when it has none; the `pyproject.toml` line names the extra too, and a `uv` that is not on the PATH is said next to its command.
- `setup_status` sorts unresolved imports: modules of the project itself with the folders for `extra-paths`, and packages that are not installed with the files that import them and the `[[overrides]]` entry for those missing on purpose. It says that the other findings stay as they are, and the setup instructions warn against `ty check` by hand with another `VIRTUAL_ENV`.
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

- `edit_file` (alone and in `apply_changes`) refused a text that ends with a line break when it was the last line of a definition, for example a new field after the last field of a dataclass ("would also alter code outside of what was meant"). The line of a text is now the line of its last character. Found in two of four runs of a measurement.
- `code_read_symbol` and every tool that takes `path.py:name` accept the end of the path (`pyast.py:name`, `code/pyast.py:name`); an unknown file or one that fits several files is named in the error instead of "No definition named …".
- A tool call with an argument the tool does not have (`old_text` for `old_string`) was silently ignored or answered with a long validation report. It is now answered at once with the unknown name, the closest real name and the list of the arguments; nothing is done.
- The manual no longer says to restart the language server after a configuration change; ty restarts by itself.
- `code_undo_changes` takes back a rename, a batch or a move as one step also after 30 earlier changes.
- `code_add_code` puts new imports into the import block of the file and skips imports that are already there.
- `code_delete_symbol` keeps the usual number of blank lines and removes the comment block above the definition.
- `code_edit_file` accepts a new definition put in front of or behind the one `old_string` names.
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
