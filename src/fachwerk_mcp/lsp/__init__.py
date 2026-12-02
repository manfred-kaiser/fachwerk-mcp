# Copyright 2026 The Fachwerk authors. Released under the MIT license.
"""Language server clients: process handling, message framing, configuration, policy. One process per project and language, started on first use, stopped when idle and when the server stops.

Modules: `process.py`, `framing.py`, `config.py`, `policy.py` (process layer); `client.py`, `hub.py`, `freshness.py`, `positions.py`, `convert.py`, `models.py`, `interpreter.py`, `suppress.py` (protocol layer); `operations.py` (navigation and refactoring requests); `adapters.py` (ruff and ty as gate adapters).
"""
