# Quick start in detail

## The short way: `init` and `doctor`

Run this inside your Python project (the project needs its `.venv` with the dependencies installed):

```sh
uvx fachwerk-mcp init          # asks for each client found on the machine
uvx fachwerk-mcp doctor        # optional: checks the installation and the project
```

`init` asks for each client it finds (`init <client>` names one and does not ask, `--all` connects all without asking; without a terminal and without a name it writes nothing). It writes only the entry of the client, never a file of your code, and does nothing for an entry that exists (`--force` replaces it, `--dry-run` only says what it would do):

| Client | What `init` does |
| --- | --- |
| Claude Code | runs `claude mcp add-json fachwerk ...` in the project folder (this project, only for you; `--user`: every project) |
| Codex | appends `[mcp_servers.fachwerk]` to `~/.codex/config.toml` (`CODEX_HOME`) |
| Cursor, VS Code, OpenCode | creates or extends `.cursor/mcp.json`, `.vscode/mcp.json`, `opencode.jsonc` in the project; a file with comments is not touched, the entry is printed |
| Zed | prints the entry and where it goes |

`doctor` checks ruff and ty, finds the environment of the project, runs `ty check` to see whether ty knows the packages the project imports, starts the server once over stdio the way a client does, and names the command that fixes each problem. It exits with 1 when something keeps the server from working.

The rest of this page is the same by hand.

## One project, one client (stdio)

Run this inside your Python project.

OpenCode: put the entry into `opencode.jsonc` (`fachwerk-mcp print-config opencode` prints it):

```json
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
claude mcp add-json fachwerk '{"type":"stdio","command":"uvx","args":["fachwerk-mcp","stdio"],"alwaysLoad":true}'
```

`alwaysLoad` keeps the tools in the context of Claude Code from the first turn. Without it Claude Code loads the tools of a server only when the model searches for them, and the model then writes with them but reads with its own search tools. In a measured comparison (ssh-mitm, two runs per cell) a question about the callers of a function took six turns and four text searches without it, and two turns with one `code_read` with `view=refs` call with it; a rename took 4 turns instead of 15.

That is the whole setup. Add `--level write` to turn tests off, or `--level read` for a read-only server
(in OpenCode as two more items of `command`).

- `uvx` runs the server without installing it; `fachwerk-mcp print-config <client>` writes the absolute path of the installed script instead when `uvx` is not on the PATH. With `pip`: `pip install fachwerk-mcp`,
  then use `fachwerk-mcp stdio` as the command (`fachwerk-mcp print-config claude-code` prints the command).
- Without `--root`, the folder you are in is the project root.
- One session can work on several projects: give the server every root (`fachwerk-mcp print-config claude-code --root ~/projects/app --root ~/projects/lib` writes them into the entry) and name the project in each call (`project="lib"`). `fachwerk` with `topic=info` without a name lists the projects. Each project has its own settings and sees its own packages (`fachwerk` with `topic=status` with the project name).
- ruff, which the write gate runs, and ty, which gives the advice, are installed with the package; nothing has to be set up in the project. A ty or a ty configuration the project has is respected (see [ty setup](ty-setup.md)). Install the dependencies of the project in its virtual environment, so that ty knows its packages.
- The client starts the server and ends it again. Every client gets its own process.

Other clients: `fachwerk-mcp print-config opencode | claude-code | codex | cursor | vscode | zed`
prints the entry for that client.

## Making the client use the tools

Connecting a project does not stop the client from editing Python files with its own tools; the server cannot block them, and a change made that way is not checked by the write gate. The server tells the client to use the `code_*` write tools, and a line in `CLAUDE.md` or `AGENTS.md` backs that up. In Claude Code you can also deny the client's own edit tools for Python files, in `.claude/settings.json` of the project:

```json
{ "permissions": { "deny": ["Edit(**/*.py)"] } }
```

An `Edit` rule also covers `Write`, `MultiEdit` and `NotebookEdit`, and subagents inherit it. It does not block `Bash`, so `sed` or a script can still change a file. Set the rule only after the server works for the project (`fachwerk` with `topic=status`): while it refuses its tools, nothing could change a Python file.

## Several projects or several clients (HTTP)

```sh
fachwerk-mcp serve --root ~/projects/app --root ~/projects/lib
```

Without `--root` the folder you are in is served. The server binds to `127.0.0.1`. On the
first start it creates an access token named `default`, shows it once on stderr (only its hash
is kept) and prints the entry that connects OpenCode and the command that connects Claude Code:

```sh
claude mcp add-json fachwerk '{"type":"http","url":"http://127.0.0.1:8808/mcp","headers":{"Authorization":"Bearer <token>"},"alwaysLoad":true}'
```

One process shares the index and the language servers between all clients. Every tool takes a
`project` argument that must be one of the roots. More tokens, narrower roots and levels:
`fachwerk-mcp token create claude --level read --root ~/projects/app`; `token list` and
`token revoke NAME` manage them, and a revoked token stops working at once.

## Access levels

| Level | Allows |
|---|---|
| `read` | everything that only reads |
| `write` (default) | plus the write tools, every change through the write gate |

Writing is the default because that is what most people expect from a coding agent. The write
gate refuses every edit that does not pass its checks. The server runs no tests and no other
command: the client runs them. A level `run` from version 0.1 is still accepted as `write`, with
a warning.

## Check that it works

```sh
fachwerk-mcp --version
claude mcp list          # fachwerk should show as connected
```
