# Copyright 2026 The Fachwerk authors. Released under the MIT license.
"""Self test of the code tools for one project (`server_info` with `self_test`).

Answers yes or no with the reason. The checks: the checking tools, the index of the project (read only), the write gate with a **probe write in a temporary copy**
(the configuration files of the project and one small module are copied; the project itself is never written: check, replace, take back, create a file) and the
protection against a file that changed meanwhile. The probe leaves nothing behind.
"""

from __future__ import annotations

import shutil
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Final

from fachwerk_mcp.code import workers
from fachwerk_mcp.code.gate import CodeGate
from fachwerk_mcp.code.index import Index
from fachwerk_mcp.code.toolbox import FileAccess, Toolbox
from fachwerk_mcp.code.toolbox import ToolError as ToolboxError

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping
    from typing import Any

    from fachwerk_mcp.lsp.hub import LspHub

#: configuration files of the checking tools that are copied into the probe folder (never secrets)
CONFIG_FILES: Final = (
    "pyproject.toml",
    "setup.cfg",
    "tox.ini",
    ".flake8",
    ".pylintrc",
    "ruff.toml",
    ".ruff.toml",
    "mypy.ini",
    ".editorconfig",
)
PROBE_MODULE: Final = "health_probe.py"
PROBE_SOURCE: Final = '''"""A small module for the self test."""


def add(first: int, second: int) -> int:
    """Return the sum of two numbers."""
    return first + second
'''
PROBE_REPLACEMENT: Final = '''def add(first: int, second: int) -> int:
    """Return the sum of two numbers."""
    total = first + second
    return total
'''
NEW_MODULE: Final = '"""New."""\n\nVALUE = 1\n'


@dataclass
class Check:
    """The result of one check: a name, whether it worked, and the reason (a sentence; the next step when it did not work)."""

    name: str
    ok: bool
    detail: str
    seconds: float = 0.0
    #: a check that only informs (the tools work without it): it does not turn the result into "no"
    optional: bool = False


@dataclass
class Report:
    """All checks of a self test."""

    root: str
    checks: list[Check] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        """Tell whether every check that matters worked."""
        return all(c.ok for c in self.checks if not c.optional)

    def lines(self) -> list[str]:
        """Return the report as lines: one per check, then the result with the first reason when it is a no."""
        rows = [
            f"{'yes ' if c.ok else ('info' if c.optional else 'NO  ')} {c.name}: {c.detail} ({c.seconds:.1f} s)"
            for c in self.checks
        ]
        failed = [c for c in self.checks if not c.ok and not c.optional]
        if failed:
            rows.append(f"Result: NO. {failed[0].name}: {failed[0].detail}")
        else:
            rows.append("Result: YES, the code tools are ready.")
        return rows


def _timed(
    report: Report, name: str, check: Callable[[], str], *, optional: bool = False
) -> None:
    """Run one check: a returned text is the detail of a success, an exception is a failure with its message; add the result to the report."""
    started = time.monotonic()
    try:
        detail, ok = check(), True
    except (
        ToolboxError,
        OSError,
        ValueError,
        AssertionError,
        KeyError,
        TypeError,
    ) as error:
        detail, ok = f"{type(error).__name__}: {error}", False
    report.checks.append(
        Check(
            name, ok, detail, time.monotonic() - started, optional=optional and not ok
        )
    )


def _tools_check() -> str:
    """Say which checking tools answer."""
    versions = workers.shared_worker().call("versions", 30)
    if "error" in versions:
        msg = f"the work process for black, isort and mypy does not answer ({versions.get('detail') or versions['error']})"
        raise OSError(msg)
    return ", ".join(
        f"{name} {version or 'missing'}" for name, version in versions.items()
    )


def _index_check(root: Path) -> str:
    """Build the index of the project (read only) and report the files and the ones that cannot be parsed."""
    index = Index(root)
    index.build()
    if not index.files:
        msg = "the folder has no Python files (or the folder is wrong)"
        raise ValueError(msg)
    broken = [rel for rel, record in index.files.items() if record.get("error")]
    note = f", {len(broken)} file(s) cannot be parsed (syntax error)" if broken else ""
    return f"{len(index.files)} Python files in {index.seconds:.1f} s{note}"


def _probe_folder(root: Path, target: Path) -> None:
    """Copy the configuration files of the project and the probe module into the folder."""
    for name in CONFIG_FILES:
        source = root / name
        if source.is_file() and not source.is_symlink():
            shutil.copyfile(source, target / name)
    (target / PROBE_MODULE).write_text(PROBE_SOURCE, encoding="utf-8")


def _probe_box(
    probe: Path,
    python: str,
    config_file: Path,
    hub: LspHub,
    overrides: Mapping[str, Any],
) -> Toolbox:
    """Return a toolbox on the probe folder, with the settings of the project for the gate."""
    index = Index(probe)
    gate = CodeGate.from_config(
        probe,
        python,
        config_file,
        lsp=hub,
        overrides=overrides,
        cache_dir=probe / ".probe-cache",
    )
    box = Toolbox(FileAccess(probe), index, gate, python=python, lsp=hub)
    box.sync_with_disk()
    return box


def _write_check(box: Toolbox) -> str:
    """Check, change, take back and create with the tools; nothing may stay behind but what the tools wrote."""
    probe = box.root
    first = box.check(PROBE_MODULE)
    box.replace_symbol(PROBE_MODULE, "add", PROBE_REPLACEMENT)
    if "total = first + second" not in (probe / PROBE_MODULE).read_text(
        encoding="utf-8"
    ):
        msg = "the change is not in the file although the tool reports it"
        raise ValueError(msg)
    box.undo_changes(1)
    if (probe / PROBE_MODULE).read_text(encoding="utf-8") != PROBE_SOURCE:
        msg = "taking back the change did not restore the old text"
        raise ValueError(msg)
    box.write_file("health_new.py", NEW_MODULE)
    if any(p.name.startswith(".fw-write-") for p in probe.iterdir()):
        msg = "temporary files stay behind after a write"
        raise ValueError(msg)
    return f"check, replace, undo and create work in a copy ({first.splitlines()[0][:80] if first else 'no report'})"


def _stale_check(probe: Path) -> str:
    """Check that a file that changes between reading and writing is not overwritten."""
    files = FileAccess(probe)
    files.read(PROBE_MODULE)
    (probe / PROBE_MODULE).write_text("# changed from outside\n", encoding="utf-8")
    try:
        files.write(PROBE_MODULE, "# written by the tool\n")
    except ToolboxError:
        return "a file that changed after it was read is not overwritten"
    msg = "a file that changed from outside was overwritten"
    raise ValueError(msg)


def run(
    root: Path,
    *,
    hub: LspHub,
    python: str,
    config_file: Path,
    overrides: Mapping[str, Any],
) -> Report:
    """Run the self test for a project folder and return the report; the project is read, never written."""
    report = Report(str(root))
    _timed(report, "checking tools", _tools_check)
    _timed(report, "index", lambda: _index_check(root))
    with tempfile.TemporaryDirectory(prefix="fachwerk-mcp-health-") as folder:
        probe = Path(folder)
        _probe_folder(root, probe)
        box_holder: list[Toolbox] = []

        def write() -> str:
            box_holder.append(_probe_box(probe, python, config_file, hub, overrides))
            return _write_check(box_holder[0])

        _timed(report, "write gate (copy)", write)
        _timed(report, "change from outside", lambda: _stale_check(probe))
        hub.drop(probe)
    return report
