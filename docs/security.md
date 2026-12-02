# Security

- HTTP on loopback by default; requests with a foreign `Origin` or `Host` are refused.
- Bearer tokens, stored only as hashes, with a level, project roots and an optional expiry; revocable at any time.
- Tokens and secrets never appear in tool results, error messages or logs.
- A model cannot change its own rights. It may propose a few settings of a project (the interpreter, the test command, the folders left out of the index, ...); only the user confirms
  them, in a question of the client or on the command line (`fachwerk-mcp config approve`). There is no tool that approves a proposal. A setting that widens what the model may do, or one
  that weakens the checks of the write gate, can never be proposed.
- The settings of a project live in the user's configuration folder, never inside the project, and a setting in the project's `pyproject.toml` ranks below them. A project setting that
  could start a program or switch a check off is treated as a request and shown to the user, not applied.
- Every change of a setting is written to an append-only audit log (`audit.jsonl` in the state folder, mode 0600): who proposed it, who confirmed it, the old and the new value, the time.
  It holds no tokens or secrets.
- Limits for request size, time per call and output size.

Report problems as described in the [security policy](https://github.com/manfred-kaiser/fachwerk-mcp/blob/main/SECURITY.md).
