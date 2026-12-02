# Quick start in detail

## One project, one client (stdio)

Run this inside your Python project.

OpenCode: put the entry into `opencode.jsonc` (`fachwerk-mcp print-config opencode` prints it):

```jsonc
{
  "$schema": "https://opencode.ai/config.json",
  "mcp": {
    "servers": {
      "fachwerk": { "type": "local", "command": ["uvx", "fachwerk-mcp", "stdio"] }
    }
  }
}
```

Claude Code:

```sh
claude mcp add fachwerk -- uvx fachwerk-mcp stdio
```

That is the whole setup. Add `--level write` to turn commands off, or `--level read` for a read-only server
(in OpenCode as two more items of `command`).

- `uvx` runs the server without installing it. With `pip`: `pip install fachwerk-mcp`,
  then use `fachwerk-mcp stdio` as the command (`claude mcp add fachwerk -- fachwerk-mcp stdio`).
- Without `--root`, the folder you are in is the project root.
- Everything the write gate and the language server need (black, isort, mypy, ruff, ty)
  is installed with the package; there are no extras to remember.
- The client starts the server and ends it again. Every client gets its own process.

Other clients: `fachwerk-mcp print-config opencode | claude-code | codex | cursor | vscode | zed`
prints the entry for that client.

## Several projects or several clients (HTTP)

```sh
fachwerk-mcp serve --root ~/projects/app --root ~/projects/lib
```

Without `--root` the folder you are in is served. The server binds to `127.0.0.1`. On the
first start it creates an access token named `default`, shows it once on stderr (only its hash
is kept) and prints the entry that connects OpenCode and the command that connects Claude Code:

```sh
claude mcp add --transport http fachwerk http://127.0.0.1:8808/mcp --header "Authorization: Bearer <token>"
```

One process shares the index and the language servers between all clients. Every tool takes a
`project` argument that must be one of the roots. More tokens, narrower roots and levels:
`fachwerk-mcp token create claude --level read --root ~/projects/app`; `token list` and
`token revoke NAME` manage them, and a revoked token stops working at once.

## Access levels

| Level | Allows |
|---|---|
| `read` | everything that only reads |
| `write` | plus the write tools, every change through the write gate |
| `run` (default) | plus tests and commands, only inside a sandbox (bubblewrap, no network) |

Writing and running tests are the default because that is what most people expect from a
coding agent. If the server offered no controlled way to run the tests, the agent would use a
shell of its own, with no checks at all. The write gate refuses every edit that does not pass its
checks, and commands only run inside the sandbox. If the sandbox cannot start (for example
`bwrap` is missing), commands are refused with a message that says so; they never run without it.

## Check that it works

```sh
fachwerk-mcp --version
claude mcp list          # fachwerk should show as connected
```
