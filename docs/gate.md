# How the gate checks

This page says which tools check an edit, with whose settings, and who decides that. The steps of the gate and what it catches are described in [Only checked code gets written](write-gate.md).

## The chain

An edit passes syntax and structure first. Then the chain of tools runs on the changed file or files: black, isort, ruff, flake8, bandit, pylint and mypy. Only findings that the text
did not have before block the write. Findings that were already there are counted, not listed.

## Three profiles

The profile says which settings the chain runs with.

| Profile | What runs | What you should know |
|---|---|---|
| `recommended` (default) | The tools of the chain with the strict policy that ships with the server. Your own rule selections, ignores and skip lists are not used; only what a tool cannot work without (the Python version, the source folders, plugins, stubs) comes from the project. | Results can differ from your own checks: the chain can report things your checks accept, and the other way round. Keep running your own checks too. |
| `project` | The tools the project names, with the options of its own check commands. | The server can no longer ensure that our strict rules are kept. Only the tools your project names run. |
| `custom` | Per tool `off`, `project` or `recommended`. | The same as `project` for every tool you do not name. |

Only the recommended chain is tested and measured by us. Other combinations work, but we do not verify them.

A tool that the project names but the gate does not run (a linter outside the chain) is reported by name, not run. A tool of the chain that cannot run is reported and blocks the write;
the setting `missing_tool = "warn"` turns that into a notice.

## Who decides

The profile is the user's decision, not the model's. A model can never propose `code_gate.profile`, `code_gate.chain`, `code_gate.tools`, `missing_tool` or any other setting that makes
the checks weaker. A model can propose the gate mode (`strict`, `normal`, `off`) like any other setting; the user confirms it (see [Tools](tools.md)).

### The first-use question

The first time a project is used, a client that can show a question (MCP elicitation) puts one to the user. It shows:

- the profile that is active now, and that it is the default and not yet confirmed;
- where the project's own settings differ from the recommended chain;
- the linters the project names that the gate does not run;
- the three choices with what each means, and that only the recommended chain is tested by us.

The answer is stored as `code_gate.chosen = true` together with the profile, in the settings file of the project. If the user declines, the default applies and the question is not asked
again in this session.

A client that cannot show a question is not asked. The default applies, `server_info` says that it is not confirmed, and the user answers on the command line:

```console
$ fachwerk-mcp gate show --project ~/projects/app
$ fachwerk-mcp gate set recommended --project ~/projects/app
$ fachwerk-mcp gate set custom --tool bandit=off --tool pylint=project --project ~/projects/app
```

`gate show` prints the profile, where each setting comes from, the differences and the notice that belongs to the profile. A change takes effect at the next call; the server needs no restart.
Every choice is written to the audit log.

## Where the settings live

| What | Where |
|---|---|
| Settings of the user for a project | `$XDG_CONFIG_HOME/fachwerk-mcp/projects/<hash>.toml` (outside the project) |
| Settings of the project | `[tool.fachwerk-mcp]` in `pyproject.toml`, read only, below the user's settings |
| Proposals of the model | `$XDG_STATE_HOME/fachwerk-mcp/proposals.jsonl` |
| Audit log of changes | `$XDG_STATE_HOME/fachwerk-mcp/audit.jsonl` |

A setting in `pyproject.toml` that could start a program or switch a check off is not applied. It is shown as a request, and the user decides.
