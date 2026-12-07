# Several projects, caches and language servers

## Several projects in one server

Roots (a client telling the server its folders) are deprecated in the current specification, so
the server decides:

- You give it an **allowlist of project roots** (`--root`, repeatable, also for `stdio`; `print-config --root` writes them into a client entry), which a token can narrow further.
- Every tool that touches a project takes a `project` argument: the folder name or the full path of a root. With several roots, a call without one is refused; `fachwerk` with `topic=info` then lists the projects and the ty state of each.
- Each project has its own interpreter, ty, settings, index and undo history: nothing of one project is used for another.
- A path cannot leave its root: no `..`, no links out of it, no secret files (`.env`, keys), no `.git` internals.
- Calls into one project run one after the other; different projects run side by side.

## Caches, state and language servers

Nothing is written into your projects.

| What | Where |
|---|---|
| Symbol index cache | `$XDG_CACHE_HOME/fachwerk-mcp/<hash of the project path>/`, versioned, written atomically, validated by size, time and hash |
| Tokens (hashes only), logs | `$XDG_STATE_HOME/fachwerk-mcp/` (mode 0600) |
| Configuration | `$XDG_CONFIG_HOME/fachwerk-mcp/` |

Language servers run once per project and language. They start on first use, stop after idle
time and when the server stops (the whole process group), restart after a crash with a pause,
and are limited in number and memory. Several clients of one HTTP server share them; several
stdio clients do not.
