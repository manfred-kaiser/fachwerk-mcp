# How the gate checks

This page says which tools check an edit, with whose settings, and who decides that. There is one profile, `light`.

## The checks of a write

1. **Syntax and structure** (the built-in check). The syntax is checked against the lowest Python version of the project: the lower bound of `requires-python` in `pyproject.toml`
   (`py39` for `>=3.9`), else the Python the server runs with. Syntax newer than that (`match` under 3.9) blocks, and the message names the version and where it comes from.
2. **ruff** `check --isolated` with the ruff of the server (`python -m ruff`). No configuration file of the project is read, and the environment of the project is not needed.
   Blocking: `E9,F524,F601,F631,F632,F701,F706,F901,PLE0101`. Advice: `F821,F822,F823,F401,F841,F811,B006,B015,E722`.
3. **Security rules of ruff** (flake8-bandit) in the same run, in files that are not tests (`tests/`, `test_*.py`, `*_test.py`, `conftest.py`).
   - Blocking: S102, S202, S301, S302, S306, S307, S313 to S319, S323, S501 to S504, S506 to S509, S602, S604, S605, S701. A `shell=True` call with a literal command is only advice.
   - Advice: S103 to S108, S113, S308, S310, S311, S324, S608.
   - `# noqa: S...` or `# nosec` on the line accepts a finding. The message of a blocking rule names the safe alternative and this way out. Details and known gaps: [Security checks of a write](security-checks.md).
4. **Comparison with the text before.** Only findings the old text did not have block the write (same rule and message, position ignored; every old finding cancels one new one).
5. **ty** as advice (see below). It never blocks.

The text that is written is the text that was submitted. There is no formatter, no automatic fix and no check of the files that use a changed name. The report is one line:
`Checks: syntax ok; universal lint: 0 new findings (ruff 0.17.6); ty 1.1.0, project: 0 new findings`.

Not checked: format, import order, style and design rules, type checks beyond the ty rules of the setup (attribute, optional value, module member, arguments, import), the files that use a changed name.

A ruff that cannot run (missing, crashed, timeout) blocks the write and the answer names the reason. `missing_tool = "warn"` in `[code_gate]` turns that into a notice. A change
over several files (`apply_changes`, `apply_patch`, `replace_in_files`, `rename_symbol`, `move_file`) is checked file by file and written only if every file passes.

The rule lists are constants of `fachwerk_mcp.code.light`.

## ty is a requirement

The server works for a project when ty can run there. ty is installed with the server and needs no configuration; what is checked:

1. A ty program is found: the one in the environment of the project interpreter (its scripts folder), else the one installed with the server, else the one on `PATH`. It is started with the environment of the project interpreter, so it knows the packages of the project.
2. ty finds the environment of the project: the interpreter is found (`fachwerk` with `topic=info` names it) or the ty configuration names `environment.python`.
3. The rules for a missing attribute, a missing argument, too many arguments and an import that cannot be resolved are not set to `ignore` (they are on by default). The rules for the attribute of an optional
   value, a name that is not in a module and a keyword argument that does not exist are reported when they are on and may be off.
4. ty accepts the configuration of the project, if there is one.

When one of them fails, every tool except `fachwerk` (with the topics `info`, `status`, `setup`, `settings`, `proposals`) and `config` answers `fachwerk-mcp is not usable: ty is not set up for this project.`, names
what is missing and how to fix it. Nothing is read or written. The check is cached per project and runs again when `pyproject.toml`, `ty.toml`,
the interpreter or the ty program change.

`fachwerk` with `topic=status` lists each point (program, version, configuration, environment, rules) and tells what is still missing. The same instructions are in the manual topic `setup`
(`fachwerk`), so a language model can do the setup together with the user: it looks at the project, asks the user which environment gets ty, whether it becomes a development
dependency and which version is pinned, installs only after the answer, and never uses `pip install -e` or a system-wide install.

A configuration that proved itself:

```toml
# pyproject.toml (an example, not a prescription)
[tool.ty.rules]
all = "ignore"
missing-attribute = "error"
missing-union-attribute = "error"
missing-module-member = "error"
missing-argument = "error"
too-many-positional-arguments = "error"
import-not-found = "error"
```

```toml
# ty.toml
[rules]
all = "ignore"
missing-attribute = "error"
missing-union-attribute = "error"
missing-module-member = "error"
missing-argument = "error"
too-many-positional-arguments = "error"
import-not-found = "error"
```

For a Django project the manual topic `setup` has a measured recommendation (django treated as untyped, tests excluded from the attribute and argument rules) and says what it costs:
a wrong `self` attribute in a class with a Django base is not reported. `src.root` does not exist in ty and must not be used.

`environment.python` is not needed when the project has a `.venv` (ty finds it); the Python version comes from `requires-python`. With a wrong interpreter ty reports hundreds
of findings instead of none, so check the interpreter first and install all development dependencies.

### What ty adds to a write

The ty of the project runs as language server with the configuration and the interpreter of the project. The candidate text is opened on it without being written. Its findings of the
eight rules above (`missing-attribute`, `missing-union-attribute`, `missing-module-member`, `missing-argument`, `too-many-positional-arguments`, `unknown-argument`, `import-not-found`, `not-callable`; names of the installed version, a name an older or newer version does not know is skipped) are compared with those of the text before. Only new ones are listed, as
advice, whatever severity the configuration gives them.

- ty missing, crashed or slower than 5 s: the write goes through and the answer says `ty not available`, `ty crashed`, `ty switched off` or `ty timeout`.
- A request that gets no answer in time is cancelled and ty keeps running. Only when two requests in a row get no answer and ty does not answer a short probe either, it is replaced. That is not counted as a crash.
- Only the end of the ty process counts as a crash. The second crash within 60 s switches ty off for the project; after 60 s the next write tries to start it again, or `fachwerk` with `topic=servers` and `restart` does at once.
- The limit of one request (15 s) and of the first diagnostics after a start (80 s) lies below the limit of a call (150 s).
- More than ten unresolved imports in one text: one notice, `ty: environment not found or incomplete, advice unreliable`, instead of every finding.
- ty honours a bare `# type: ignore` but not `# type: ignore[code]` with a mypy code, so it can report old code that did not change. Only findings a change brought new are listed.

Measured on a 740 line module, one write through the gate: 0.22 s without ty, 0.32 s with ty on the first call (the server starts) and 0.27 s after that.

The `code_read` views `def` and `type` and `code_check` with `severity` use the same ty of the project. Without ty they are refused like every other tool.

## Settings of the gate

```toml
[code_gate]
missing_tool = "block"   # block | warn: what a ruff that cannot run does to a write
```

`missing_tool` is the only setting. A model can never propose it. The former settings of the profiles `recommended`, `project` and `custom` (`profile`, `mode`, `steps`, `tools`,
`chosen`, `chain`, `pylint`) do not exist any more: a value other than `light` for `profile`, and every removed key, is named in `fachwerk` with `topic=info` and `gate show` and ignored.

```console
$ fachwerk-mcp gate show --project ~/projects/app
```

prints the profile, the rules, the target version of the syntax check, what is not checked, the problems of the settings and the version of ruff.

## Version of ruff

The server does not pin ruff exactly (`ruff>=0.17,<0.18`), so an update can bring other rules. The server records the version per project in
`$XDG_STATE_HOME/fachwerk-mcp/projects/<hash>/tool-versions.json`, outside the project. When it differs, the first answer of a session for the project starts with a warning, and
`fachwerk` with `topic=info` and `fachwerk-mcp gate versions` show it. The warning does not block anything.

```console
$ fachwerk-mcp gate versions --project ~/projects/app
Tool versions recorded 2026-11-20T09:12:40+00:00 (first use of the project): DIFFERENT now, the gate can judge differently than before:
- ruff: 0.17.1 -> 0.17.6
$ fachwerk-mcp gate accept-versions --project ~/projects/app
```

Only you accept a new version. There is no tool for it, and `config` refuses the key. Each record is written to the audit log.

## Where the settings live

| What | Where |
|---|---|
| Settings of the user for a project | `$XDG_CONFIG_HOME/fachwerk-mcp/projects/<hash>.toml` (outside the project) |
| Settings of the project | `[tool.fachwerk-mcp]` in `pyproject.toml`, read only, below the user's settings |
| Proposals of the model | `$XDG_STATE_HOME/fachwerk-mcp/proposals.jsonl` |
| Audit log of changes | `$XDG_STATE_HOME/fachwerk-mcp/audit.jsonl` |
| Recorded ruff version | `$XDG_STATE_HOME/fachwerk-mcp/projects/<hash>/tool-versions.json` |

A setting in `pyproject.toml` that could start a program or switch a check off is not applied. It is shown as a request, and the user decides.
