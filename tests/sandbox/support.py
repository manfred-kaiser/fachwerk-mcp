# Copyright 2026 The Fachwerk authors. Released under the MIT license.
"""Shared set-up of the sandbox tests: a substitute home folder and a stand-in for `bwrap`."""

from __future__ import annotations

import shutil
import stat
import tempfile
import unittest
from pathlib import Path

from fachwerk_mcp.sandbox import bwrap, config

#: a program that behaves like `bwrap` for everything but the isolation: it drops the arguments up to `--` and runs the rest
#: the private temporary folder of the sandbox, as a name to compare with
TMP = "/tmp"  # noqa: S108  # nosec B108 - compared, never used as a temporary folder of the tests

FAKE_BWRAP = """#!/bin/sh
while [ "$1" != "--" ]; do shift; done
shift
exec "$@"
"""


def real_state() -> bwrap.SandboxState:
    """Return the state of the real `bwrap` of this machine (checked once)."""
    return bwrap.probe()


REAL = real_state()
needs_bwrap = unittest.skipUnless(
    REAL.available,
    f"bubblewrap is not usable here: {REAL.reason}",
)


#: an interpreter that only says it ran (and with which arguments), to tell it from the `python` of the host
FAKE_INTERPRETER = '#!/bin/sh\necho FAKE-INTERPRETER "$@"\n'
#: an interpreter that lists the library folder of its installation (shows that more than `bin` is visible)
LIBRARY_INTERPRETER = (
    '#!/bin/sh\necho PLAIN-INTERPRETER "$(ls "$(dirname "$0")/../lib")"\n'
)


def program(path: Path, text: str) -> Path:
    """Write an executable script (the folders are made) and return its path."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    path.chmod(0o755)
    return path


def uv_layout(home: Path, project: Path) -> str:
    """Build a virtual environment in the project whose base interpreter lives below a (fake) home folder, like uv does; return its `python`."""
    prefix = home / ".local" / "share" / "uv" / "python" / "cpython-3.12"
    base = program(prefix / "bin" / "python3.12", FAKE_INTERPRETER)
    venv = project / ".venv"
    (venv / "bin").mkdir(parents=True)
    (venv / "pyvenv.cfg").write_text(f"home = {prefix / 'bin'}\n", encoding="utf-8")
    (venv / "bin" / "activate").write_text("# activate\n", encoding="utf-8")
    (venv / "bin" / "python").symlink_to(base)
    return str(venv / "bin" / "python")


def pyenv_layout(home: Path, *, library: bool = True) -> str:
    """Build a plain installation below a (fake) home folder, like pyenv does (no virtual environment); return its `python`."""
    prefix = home / ".pyenv" / "versions" / "3.12.1"
    python = program(prefix / "bin" / "python", LIBRARY_INTERPRETER)
    if library:
        (prefix / "lib" / "python3.12").mkdir(parents=True)
        (prefix / "lib" / "python3.12" / "os.py").write_text("", encoding="utf-8")
    return str(python)


def paths_of(
    paths_ro: list[str] | None = None,
    paths_rw: list[str] | None = None,
    programs: list[str] | None = None,
) -> config.SandboxPaths:
    """Return stored `[sandbox]` lists."""
    return config.SandboxPaths(
        paths_ro or [], paths_rw or [], programs or [], stored=True
    )


def fake_state(folder: Path) -> bwrap.SandboxState:
    """Return an available state whose program is a script that runs the command without any isolation (tests of the process handling only)."""
    program = folder / "fake-bwrap"
    program.write_text(FAKE_BWRAP, encoding="utf-8")
    program.chmod(program.stat().st_mode | stat.S_IXUSR)
    return bwrap.SandboxState(available=True, program=str(program))


class TempCase(unittest.TestCase):
    """A temporary folder that is removed afterwards."""

    def setUp(self) -> None:
        """Create the folder."""
        self.base = Path(tempfile.mkdtemp(prefix="fwmcp-sb-")).resolve()
        self.addCleanup(shutil.rmtree, self.base, ignore_errors=True)


class HomeCase(TempCase):
    """A substitute home folder with a secret, a project, a tool with its own environment and a folder of data."""

    def setUp(self) -> None:
        """Build the folders."""
        super().setUp()
        self.home = self.base / "home"
        (self.home / ".ssh").mkdir(parents=True)
        (self.home / ".ssh" / "id_ed25519").write_text("SECRET-KEY", encoding="utf-8")
        self.work = self.home / "projects" / "work"
        self.work.mkdir(parents=True)
        (self.work / "readme.txt").write_text("hello", encoding="utf-8")
        self.other = self.home / "projects" / "other"
        self.other.mkdir()
        self.tools = self.home / "tools"
        (self.tools / "bin").mkdir(parents=True)
        (self.tools / "pyvenv.cfg").write_text("home = /usr/bin\n", encoding="utf-8")
        self.tool = self.tools / "bin" / "tool"
        self.tool.write_text("#!/bin/sh\necho tool-runs\n", encoding="utf-8")
        self.tool.chmod(0o755)
        self.data = self.home / "data"
        self.data.mkdir()
        (self.data / "a.txt").write_text("data-content", encoding="utf-8")

    def spec(self, paths: config.SandboxPaths | None = None) -> bwrap.SandboxSpec:
        """Return the sandbox of the project with the given `[sandbox]` lists."""
        return bwrap.SandboxSpec(
            self.work, paths or config.SandboxPaths(), home=self.home
        )

    @staticmethod
    def binds(args: list[str], kind: str) -> list[str]:
        """Return the paths that follow `kind` in a list of arguments."""
        return [args[i + 1] for i, a in enumerate(args) if a == kind]
