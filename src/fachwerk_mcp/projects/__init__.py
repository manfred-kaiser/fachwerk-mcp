# Copyright 2026 The Fachwerk authors. Released under the MIT license.
"""Several projects in one server: the allowlist of roots, the registry that holds the state of each project (index, language servers, write gate, lock), idle eviction.

Planned: `registry.py`, `roots.py` (allowlist, path checks, no links out of a root), `workspace.py` (file access of the tools).
"""
