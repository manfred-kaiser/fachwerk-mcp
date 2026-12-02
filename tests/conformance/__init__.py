# Copyright 2026 The Fachwerk authors. Released under the MIT license.
"""The conformance harness: the verdict of the write gate against the verdict of the checking chain of a project.

Run it with `python -m tests.conformance --help`. It is not part of the default test run (it needs projects to work on and takes minutes); `test_fixture.py` in this folder is
the small version of the same checks that runs with the normal suite on the synthetic project in `tests/fixtures/conformance_project`.
"""
