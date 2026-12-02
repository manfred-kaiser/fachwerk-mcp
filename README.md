<p align="center">
  <img src="https://raw.githubusercontent.com/manfred-kaiser/fachwerk-mcp/main/docs/_static/icon.svg" width="96" height="96" alt="fachwerk-mcp">
</p>

<h1 align="center">fachwerk-mcp</h1>

<p align="center">
  <strong>An MCP server for Python projects. What a coding agent writes is checked before it reaches your files.</strong><br>
  Every edit passes your strict checks first: black, isort, ruff, flake8, pylint, bandit, mypy and ty. A failed check writes nothing.
</p>

<p align="center">
  <a href="https://pypi.org/project/fachwerk-mcp"><img src="https://img.shields.io/pypi/v/fachwerk-mcp" alt="PyPI"></a>
  <a href="https://pypi.org/project/fachwerk-mcp"><img src="https://img.shields.io/pypi/pyversions/fachwerk-mcp" alt="Python versions"></a>
  <a href="https://github.com/manfred-kaiser/fachwerk-mcp/actions/workflows/ci.yml"><img src="https://github.com/manfred-kaiser/fachwerk-mcp/actions/workflows/ci.yml/badge.svg" alt="CI"></a>
  <a href="https://github.com/manfred-kaiser/fachwerk-mcp/blob/main/LICENSE"><img src="https://img.shields.io/github/license/manfred-kaiser/fachwerk-mcp" alt="License"></a>
</p>

<p align="center">
  <img src="https://raw.githubusercontent.com/manfred-kaiser/fachwerk-mcp/main/docs/_static/demo.svg" width="760" alt="An edit with a forgotten import and an unhandled None is rejected with every finding and nothing is written; the corrected edit is written, with the places that use it and the tests to run.">
</p>

---

## Why

A coding agent writes code that looks right and sometimes is not: an invented API, a forgotten import, an unhandled `None`, a shell command built from input. Reading every diff is the
only safeguard most setups have, and it does not scale. fachwerk-mcp moves the checks in front of the write. The strict chain you would run in CI runs on every edit, the agent gets the
findings back at once and fixes them, and what reaches your files has already passed.

## How it keeps the code safe

- **Checked before it is written.** An edit goes through the write gate in the same call: syntax, structure, safe fixes, format, lint (ruff, flake8, pylint, bandit) and types (ty, mypy).
  All or nothing: if one check fails, nothing is written and the agent gets every finding. It catches what models get wrong, including `# ... rest unchanged` placeholders.
- **Strict by default, and your project cannot quietly weaken it.** The default profile `recommended` runs the chain with a strict policy that ships with the server and ignores the rule
  selections and ignore lists of the project. If your project checks with other linters, results can differ, and the server says so. You choose once per project, with a question in
  your client or `fachwerk-mcp gate set`: `recommended`, `project` (your tools with your settings; the server can then no longer ensure that its strict rules are kept) or `custom`.
  A tool of the chain that cannot run blocks the write and is named; nothing passes unchecked by accident.
- **Only what the agent causes.** Existing code is not clean, and an agent should not drown in findings it did not write. Findings a file had before the work (git HEAD) are counted, not
  listed; only new ones block. The strict rules apply to new code, so a project can move toward them without a clean-up first.
- **Least privilege.** Three levels: `read`, `write`, `run` (default). Tests and commands run only inside a sandbox (bubblewrap, no network, `.git` and credential files protected); if the
  sandbox cannot start, commands are refused. A model cannot change its own rights: it may *propose* a few settings (interpreter, test command, ...), and only you confirm them. Anything
  that widens its access or weakens the checks can never be proposed.
- **You can see what happened.** Settings live outside your project, every change is in an audit log, `server_info` says what is active and what is degraded, and the call log shows what
  the agent did.

## What it does not do

- It is not a proof of security. Linters find known patterns; they do not replace a review of what matters.
- New suppression comments (`# nosec`, `# noqa`, `# type: ignore`) are not checked yet. This is a known, accepted gap of 0.1.0 (see the [changelog](CHANGELOG.md)).
- Only the recommended chain is tested and measured. Other combinations work, but are not verified.
- Commands and tests need bubblewrap, so they run on Linux only; reading and editing do not depend on the sandbox.

## How well does it agree with your own checks?

The conformance harness (`python -m tests.conformance`) changes a project through the real tools and compares the verdict of the gate with the same chain run as plain commands. On five
Python projects, 10 changes each, the verdicts agreed in all but one case (a false block after a rename, fixed since and covered by a test). That is a small sample, and the harness is
there so you can run more on your own project.

## More

- **Made for Python.** Works on symbols, not lines; uses your virtual environment and your `pyproject.toml`; runs your tests with pytest.
- **Read little, write once.** Symbol index and reference search instead of whole files; one call per change.
- **One server for all your projects and clients.** Claude Code, Codex, Cursor, OpenCode, VS Code, Zed, ...
- **Little setup.** One command, no configuration file, all checking tools included. Nothing is written into your projects.

## Quick start

Run this inside your Python project:

```sh
claude mcp add fachwerk -- uvx fachwerk-mcp stdio
```

That is all. The project you are in is the root; nothing else to install or configure.
Other clients: `fachwerk-mcp print-config <client>` prints the entry for Claude Code, Codex,
Cursor, VS Code, Zed and more. Prefer `pip`? `pip install fachwerk-mcp`, then use
`fachwerk-mcp stdio` in the command above.

**Several projects or several clients?** Run one shared server instead; it prints the line that
connects your client:

```sh
fachwerk-mcp serve --root ~/projects/app --root ~/projects/lib --level write
```

Requires Python 3.12 or newer.

## Connect your agent

`fachwerk-mcp print-config <client>` prints the exact entry for each client
(`claude-code`, `codex`, `cursor`, `opencode`, `vscode`, `zed`); add `--level read|write` to
write a lower access level into it. The two clients below in detail.

### Claude Code

Run this inside your project; it registers the server for you (user scope, stored in `~/.claude.json`):

```sh
claude mcp add fachwerk -- uvx fachwerk-mcp stdio
```

| You want | Command |
| --- | --- |
| The server only for this project, shared with your team through `.mcp.json` | `claude mcp add --scope project fachwerk -- uvx fachwerk-mcp stdio` |
| Edits but no commands | `claude mcp add fachwerk -- uvx fachwerk-mcp stdio --level write` |
| Read-only | `claude mcp add fachwerk -- uvx fachwerk-mcp stdio --level read` |
| A fixed project, whatever folder you start in | `claude mcp add fachwerk -- uvx fachwerk-mcp stdio --root ~/projects/app` |
| The shared server (`fachwerk-mcp serve`) | `claude mcp add --transport http fachwerk http://127.0.0.1:8808/mcp --header "Authorization: Bearer <token>"` |

Check with `claude mcp list`, or `/mcp` inside Claude Code. The tools show up as
`mcp__fachwerk__code_*`. Claude Code keeps its own `Edit` and `Write` tools next to them; to make
the write gate the only way to change files, deny those two in your permission settings
(`"permissions": {"deny": ["Edit", "Write"]}` in `.claude/settings.json`), so every edit has to
pass the checks. Run `/mcp` to reconnect after you update `fachwerk-mcp`.

### OpenCode

Put this into `opencode.jsonc` in your project (or into your global OpenCode config). OpenCode's
current configuration keeps servers under `mcp.servers`:

```jsonc
{
  "$schema": "https://opencode.ai/config.json",
  "mcp": {
    "servers": {
      "fachwerk": {
        "type": "local",
        "command": ["uvx", "fachwerk-mcp", "stdio"]
      }
    }
  }
}
```

- **Lower access level:** append `"--level", "write"` (or `"read"`) to `command`.
- **Fixed project:** append `"--root", "/home/you/projects/app"`.
- **The shared server:** use `{"type": "remote", "url": "http://127.0.0.1:8808/mcp", "oauth": false, "headers": {"Authorization": "Bearer <token>"}}` instead of the `local` entry.
- **Switch it off for a while:** add `"disabled": true` to the server entry.
- **Global instead of per project:** `opencode mcp add --global` makes a server available in every project; without `--global` it writes to the project configuration.

OpenCode names the tools `fachwerk_code_*` (server name, underscore, tool name). To make the
write gate the only way to change files, deny OpenCode's own `edit` and `write` tools in its
permission settings; the [OpenCode MCP documentation](https://opencode.ai/docs/mcp-servers/)
has the current rules.

### Until the package is on PyPI

Install from a checkout and give the client the full path instead of `uvx fachwerk-mcp`:

```sh
git clone https://github.com/manfred-kaiser/fachwerk-mcp && cd fachwerk-mcp
python -m venv .venv && .venv/bin/pip install -e .
claude mcp add fachwerk -- "$PWD/.venv/bin/fachwerk-mcp" stdio --root ~/projects/app
```

In OpenCode, use `["/path/to/fachwerk-mcp/.venv/bin/fachwerk-mcp", "stdio", "--root", "/path/to/app"]` as `command`.

## Learn more

[Quick start in detail](https://github.com/manfred-kaiser/fachwerk-mcp/blob/main/docs/quickstart.md) ·
[The write gate](https://github.com/manfred-kaiser/fachwerk-mcp/blob/main/docs/write-gate.md) ·
[How the gate checks](https://github.com/manfred-kaiser/fachwerk-mcp/blob/main/docs/gate.md) ·
[Made for Python](https://github.com/manfred-kaiser/fachwerk-mcp/blob/main/docs/python.md) ·
[Tools and access levels](https://github.com/manfred-kaiser/fachwerk-mcp/blob/main/docs/tools.md) ·
[Projects, caches, language servers](https://github.com/manfred-kaiser/fachwerk-mcp/blob/main/docs/projects.md) ·
[Architecture](https://github.com/manfred-kaiser/fachwerk-mcp/blob/main/docs/architecture.md) ·
[Security](https://github.com/manfred-kaiser/fachwerk-mcp/blob/main/docs/security.md)

Built on the official [MCP Python SDK](https://github.com/modelcontextprotocol/python-sdk). MIT licensed.
