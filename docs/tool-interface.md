# The tool interface

All tools use one set of argument names, one way to name a target and one shape of answer. A contract test compares the schema of every tool with the table below, so a tool cannot bring a second name for the same thing.

## A target

`target` says what a call is about. It is one text:

| Form | Names |
|---|---|
| `src/shop/pricing.py` | a file (a folder for the read tools) |
| `src/shop/pricing.py:Article.headline` | a definition: a function, a class, a method or a module level variable |
| `src/shop/pricing.py:Article.headline#2` | the second definition of that name in the file (a property and its setter, an overload) |
| `src/shop/pricing.py:10-40` | lines (read tools) |
| `Article.headline` or `headline` | a definition by name, when the name is unique in the project |
| `pkg:requests.api` or `pkg:requests.api:Session.send` | the source of an installed library |

A path that has a colon in its name is written `./a:b.py`.

A write that names several definitions is refused. The answer lists them with their line and decorator and a `Next:` line with the targets to use. A read tool shows every match.

## The arguments

The same name has the same type and the same meaning in every tool.

| Name | Meaning |
|---|---|
| `target` | what the call is about (see above) |
| `query` | the text or the name that is searched (`code_find`, `code_grep`) |
| `scope` | where to search or change: a folder, a file or a glob |
| `view`, `kind`, `region`, `severity` | choose how to read, which kind of definition, which part of the text, which findings |
| `depth`, `precise`, `exact`, `changed`, `references`, `all_findings` | options of the read tools |
| `limit`, `offset`, `max_chars`, `context` | limits of an answer |
| `old`, `new` | the text to replace and the new text; for a move or a rename `new` is the new path or name |
| `regex`, `all_matches`, `where`, `by_name`, `force`, `expected`, `hits` | options of the write tools |
| `dry_run` | check and show the change as a diff, write nothing (every write tool) |
| `ops`, `patch` | the changes of `code_apply_changes` and the diff of `code_apply_patch` |
| `start_line`, `end_line`, `line` | the line tools |
| `settings`, `reason` | `config` |
| `topic`, `restart`, `self_test` | `fachwerk` |
| `project` | every tool: which project |

The vocabulary is in `src/fachwerk_mcp/toolsets/code/vocabulary.py`.

## The answers

- A refused call starts with `Refused:`. A write that is refused ends with `Nothing was written.`
- A write starts with `Target: ...`, the target it resolved. A name that is unknown or not unique gets a `Next:` line.
- A cut list says how to continue.

## What replaced what (0.3.0)

| 0.2 tool | 0.3 call |
|---|---|
| `code_project_overview` | `code_read` with no target |
| `code_outline`, `code_read_symbol`, `code_read_file` | `code_read` with a target |
| `code_read_library_source` | `code_read` with `pkg:module` |
| `code_find_references`, `code_lsp_references` | `code_read` with `view=refs` (`precise` for the language server) |
| `code_find_implementations` | `code_read` with `view=impls` |
| `code_lsp_definition`, `code_lsp_hover` | `code_read` with `view=def`, `view=type` |
| `code_find_symbol`, `code_lsp_symbols` | `code_find` |
| `code_find_strings` | `code_grep` with `region=strings` or `region=sql` |
| `code_check_changed` | `code_check` with no target |
| `code_lsp_diagnostics` | `code_check` with `severity` |
| `server_info` | `fachwerk` with `topic=info` |
| `setup_status` | `fachwerk` with `topic=status` |
| `fachwerk_info` | `fachwerk` with a manual topic |
| `config_get`, `config_status` | `fachwerk` with `topic=settings`, `topic=proposals` |
| `code_restart_language_server` | `fachwerk` with `topic=servers` and `restart` |
| `config_propose` | `config` |

The write tools keep their names. Their arguments changed: `path` and `symbol` became `target`, `old_string` and `new_string` became `old` and `new`, `new_source` and `content` became `new`, `mode="regex"` became `regex=true`, `changes` became `ops`.
