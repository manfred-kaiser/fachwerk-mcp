# Only checked code gets written

Most code tools let an agent write a file and leave the checking to a later step: a test run, a
CI job, you. By then the agent has moved on, and the broken edit is already on disk.
`fachwerk-mcp` turns this around. The agent submits an edit; the server edits, checks and only then writes, all in
**one tool call**. A failed check writes nothing and returns every finding.

## What a write goes through

| Step | What it does |
|---|---|
| **Syntax** | The text must parse, against the lowest Python version of the project (`requires-python`). |
| **Structure** | The syntax tree is compared per class and function with the old one. A change outside the intended definition, or a definition with another signature than the tool meant, is refused. |
| **Lint** | ruff with a fixed rule set, `--isolated`: invalid code blocks (`F632 value is 1`, `F601`, `E9`), undefined names and unused imports are advice. |
| **Security** | The security rules of ruff in files that are not tests: `yaml.load`, `verify=False`, `shell=True` with a variable, `eval`, `exec`, `pickle`, `mktemp`, `autoescape=False`, unsafe XML parsers block. |
| **Types** | ty of your project, as advice: an attribute that does not exist, a missing argument, too many arguments, an import that cannot be resolved. |

Only findings the old text did not have block a write or are listed; findings the file already had are counted. A change over several files (`code_apply_changes`,
`code_apply_patch`, `code_replace_in_files`, `code_rename_symbol`, `code_move_file`) is **all or nothing**: one blocked file blocks every file.

The write tools take only Python files (`.py`, `.pyi`). `code_edit_file`, `code_write_file`, `code_replace_in_files`, `code_apply_patch`, `code_delete_file` and the entries of
`code_apply_changes` refuse any other file with a message, and one such file in a call over several files refuses the whole call. Reading stays open to the whole project
(`code_read_file`, `code_grep`), except secret files and `.git`. Configuration, documentation and scripts are changed with the tools of your client.

A write is not reformatted and not fixed: the text on disk is the text the agent sent. A step that cannot run says so in the answer: ruff that is missing blocks the write
(`missing_tool = "warn"` turns that into a notice), ty that is missing or slow never holds a write up.

See [How the gate checks](gate.md) for the exact rules, the settings and the requirement ty.

## What it catches

| A typical mistake of a language model | Caught by |
|---|---|
| Code that does not parse, `# ... rest unchanged` placeholders | Syntax, placeholder check |
| `value is 1`, a duplicate key, `raise NotImplemented` | ruff, blocking |
| A shell command built from input, `yaml.load` without a safe loader, `verify=False` | Security rules, blocking |
| An unsafe XML parser, `pickle.loads`, `eval` | Security rules, blocking |
| An invented method or attribute (`Path.read_json()`) | ty, advice |
| A call with a missing or an extra argument | ty, advice |
| An import that does not exist | ty, advice |
| An edit that changes code outside the definition it was meant to change | Structure |

The shape of an answer to a rejected edit (shortened):

```text
Nothing was written: the new code has errors that would make the run fail:
- shop/orders.py:42:12 ruff F632 [error] Use `==` to compare constant literals
    42 |     if order.state is "open":
Correct the code and try again.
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
