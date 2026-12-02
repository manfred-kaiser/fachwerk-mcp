# Only checked code gets written

Most code tools let an agent write a file and leave the checking to a later step: a test run, a
CI job, you. By then the agent has moved on, and the broken edit is already on disk.
`fachwerk-mcp` turns this around. **There is no way to write Python through it without the
checks** (short of switching the gate to mode `off`, which you have to do on purpose). The agent submits an edit; the server edits, checks and only then writes, all in
**one tool call**:

![The write gate](_static/write-gate.svg)

## What it catches

The gate is built for the mistakes language models actually make when they write code. None of
these needs a test run or a code review to find:

| Typical mistake of an agent | Caught by |
|---|---|
| Uses a name and forgets the import (`Decimal`, `Path`, `defaultdict`) | Lint: undefined name (`F821`) blocks the write |
| Invents a method or attribute that does not exist (`Path.read_json()`, `queryset.first_or_none()`) | Types: mypy `attr-defined` |
| Forgets that a value can be `None` (`order.customer.rate` with `customer: Customer \| None`) | Types: mypy `union-attr` |
| Calls a function with the wrong or an invented argument (`apply_discount(order, currency="EUR")`) | Types: mypy `call-arg` |
| Writes a placeholder instead of the code (`# ... rest unchanged`, `pass  # TODO`) | Signature check refuses the edit |
| Pastes the new code into the wrong place or with the wrong indentation | Structure check: a change outside the intended function or class is refused |
| Rewrites a method and silently drops another one next to it | Structure check compares every class and function with the old tree |
| Adds an import it never uses, or leaves imports unsorted | Safe fixes: isort and ruff clean it up, on the lines the agent wrote |
| Leaves formatting to someone else | Format: black runs with your configuration |

Type findings depend on your types: the more of your code is annotated, the more mypy can find.

## The steps

| Step | What it guarantees |
|---|---|
| **Syntax** | Code that does not parse is never written (`ast`). |
| **Structure** | The syntax tree is compared per class and function with the old one. A change outside the part the agent meant to touch is refused: a wrong indent, a pasted block, an accidentally deleted method. |
| **Signature** | After fixes and formatting, the definition must stand in the file as intended: name, decorators, arguments, return type. Placeholders such as "rest unchanged" and names that already exist are refused. |
| **Safe fixes** | isort and ruff (`organizeImports`, `fixAll`), applied only to the lines the agent wrote. |
| **Format** | black, else ruff format, with your project's configuration. A formatter may not change the syntax tree. |
| **Lint** | New findings for syntax errors and undefined names block the write. A typo in a name never reaches the file. |
| **Types** | The language server (ty by default) and, before the write, **mypy**, which checks the candidate as a shadow file. A type error the text did not have before blocks the write. |

This is what sets it apart:

- **A failed check means nothing is written.** The file stays as it was, the agent gets every
  finding with file, line, column, rule and the source lines around it, and tries again.
  No half-applied edit to clean up.
- **All or nothing across files.** `code_apply_changes` (up to 20 changes in 5 files),
  `code_rename_symbol` and `code_apply_patch` run the chain once per file over the whole result.
  Only when every file passes is anything written; if a write fails, the files already written
  are put back. mypy sees the planned texts of the other files, so a rename that breaks a caller
  in another module is caught.
- **No unchecked back door.** `code_write_file` only creates new files and never replaces an
  existing Python file as a whole. `code_edit_file` on Python is bound to the surrounding
  definition. Other existing files are changed only after a read and only if they have not
  changed since.
- **Only new problems block.** Findings the file already had are counted, not listed, so an
  agent working in a legacy module is not stuck on old warnings.
- **Nothing is skipped silently.** If a step could not run (a tool is missing, mypy timed out,
  the language server is unavailable), the answer says so in a notice of its own.
- **Your rules, not ours.** The chain uses your `pyproject.toml`, `ruff.toml` and `mypy.ini`.
  Code that passes the gate is code that passes your CI.
- **The public APIs of the tools.** black, isort and mypy run as libraries in a worker process;
  ruff and ty as language servers. No shell, no parsing of console output.
- **Every change can be undone.** `code_undo_changes` takes back the last changes of these tools.

Three modes: `normal` (default: syntax, undefined names and new mypy errors block, the rest is
reported), `strict` (also type errors of the language server on the changed lines) and `off`
(syntax and structure only).

## The chain of the project

The gate runs the tools a Python project uses next to the formatter and type checker: black, isort, ruff, flake8, bandit, pylint and mypy. Which settings they run with is the
`profile` in `[code_gate]`:

- `recommended` (default): the server's own tools with a strict policy it ships (`policy.toml` in the package). The project's own rule selection, ignores and skip lists are ignored;
  only what a tool cannot work without comes from the project (Python version, source folders, names of its own packages, interpreter, plugins and stubs).
- `project`: the tools of the project's interpreter with the options of its own check commands (for example the relaxed bandit `-s` list for `tests/`).
- `custom`: per tool `off`, `project` or `recommended` (`[code_gate.chain]`).

Only the recommended chain is what we test and measure; other combinations work, but we have not verified them. A tool of the chain that cannot run is reported by name and blocks
the write (`missing_tool = "warn"` makes it a notice). A report names the tools that ran and those that did not.

**Existing findings never block.** Legacy code has findings under any strict chain. The gate compares the findings of the changed text with those of the text before (a fingerprint
of rule, message, definition and source line; a second finding of a kind is new), so a correct change comes back without them: `(N existing findings in this file ...)`.
`code_check` does the same against git HEAD (without git: the state at the first look of the server) and lists them with `existing=true`. `fachwerk-mcp baseline clear` forgets the
cache and the first-look snapshots.

**Scope.** The linters run on the changed file(s) only, pylint without `duplicate-code` and `cyclic-import` (the report says so), and pylint sees the planned texts of all files of a
batch. Defects that only show across files (a duplicated block, an import cycle, a caller broken by a changed signature in a module the gate did not look at) are not caught per write;
a full mode for them is not built yet.

The shape of an answer to a rejected edit (shortened). Both findings are typical for code written
by a language model: a name it used but forgot to import, and a value that may be `None`:

```text
Rejected, nothing written.
shop/orders.py:42:12  mypy  union-attr  [error]  Item "None" of "Customer | None" has no attribute "rate"
    42 |     rate = order.customer.rate
shop/orders.py:43:21  ruff  F821  [error]  Undefined name `Decimal`
    43 |     return total * (Decimal(1) - rate)
```

After a successful change the answer ends with what follows from it: where the changed symbol is
used (at most five places), which tests mention it, and the command that runs them
(`pytest tests/test_orders.py` or `python manage.py test shop.tests`). The agent knows what to
run next without searching.

## Fewer calls to get there

Reading is made cheap as well, so the agent spends its calls on the work and not on searching.
`code_read_symbol` returns a definition together with base classes, subclasses,
overrides, where it is mentioned, its tests and the project code it calls; `code_grep` shows each
hit inside its definition. The index updates only the files that changed. Counted for an ideal
agent (not measured with a model): changing a method takes two calls (read, replace), and adding
a field or method, or renaming across several files, takes one.
