# Copyright 2026 The Fachwerk authors. Released under the MIT license.
"""The scan of the disk: what is reported as created, changed and deleted, what is left out, when a restart is due."""

from __future__ import annotations

import os
import time
from typing import TYPE_CHECKING

from fachwerk_mcp.lsp.freshness import (
    FILE_CHANGED,
    FILE_CREATED,
    FILE_DELETED,
    DiskWatcher,
    venv_of,
)

if TYPE_CHECKING:
    from pathlib import Path


def put(root: Path, rel: str, text: str = "x = 1\n") -> Path:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def test_the_first_look_is_a_baseline(tmp_path: Path) -> None:
    put(tmp_path, "a.py")
    watcher = DiskWatcher(tmp_path)
    assert not watcher.scan()
    assert not watcher.scan()


def test_created_changed_and_deleted_files(tmp_path: Path) -> None:
    put(tmp_path, "a.py")
    put(tmp_path, "pkg/b.py", "b = 1\n")
    put(tmp_path, "types.pyi", "x: int\n")
    watcher = DiskWatcher(tmp_path)
    watcher.baseline()
    put(tmp_path, "pkg/c.py")
    put(tmp_path, "pkg/b.py", "b = 22\n")
    (tmp_path / "a.py").unlink()
    changes = watcher.scan()
    assert changes.created == ["pkg/c.py"]
    assert changes.changed == ["pkg/b.py"]
    assert changes.deleted == ["a.py"]
    assert not changes.restart
    assert not watcher.scan(), "what was reported is not reported again"
    pairs = dict(changes.notifications(lambda rel: "file:///r/" + rel))
    assert pairs == {
        "file:///r/pkg/c.py": FILE_CREATED,
        "file:///r/pkg/b.py": FILE_CHANGED,
        "file:///r/a.py": FILE_DELETED,
    }


def test_a_rewrite_of_the_same_size_in_the_same_moment_is_seen(tmp_path: Path) -> None:
    path = put(tmp_path, "a.py", "value = 1\n")
    watcher = DiskWatcher(tmp_path)
    watcher.baseline()
    stat = path.stat()
    path.write_text("value = 2\n", encoding="utf-8")
    os.utime(
        path, ns=(stat.st_atime_ns, stat.st_mtime_ns)
    )  # the clock of the file system did not tick
    changes = watcher.scan()
    assert changes.changed == [
        "a.py"
    ], "a recent file is compared by content, not only by its time"


def test_what_the_index_leaves_out_is_left_out_here(tmp_path: Path) -> None:
    put(tmp_path, "a.py")
    watcher = DiskWatcher(tmp_path)
    watcher.baseline()
    for rel in (
        ".git/hooks/x.py",
        "node_modules/p/x.py",
        "__pycache__/x.py",
        ".venv/lib/x.py",
        "build/x.py",
        ".claude/worktrees/w/x.py",
        ".hidden/x.py",
        "env/x.py",
    ):
        put(tmp_path, rel)
    put(tmp_path, "myenv/pyvenv.cfg", "home = /usr\n")
    put(tmp_path, "myenv/lib/x.py")
    put(tmp_path, "notes.txt", "no python")
    assert not watcher.scan()


def test_a_symbolic_link_is_not_followed(tmp_path: Path) -> None:
    put(tmp_path, "real.py")
    watcher = DiskWatcher(tmp_path)
    watcher.baseline()
    (tmp_path / "link.py").symlink_to(tmp_path / "real.py")
    assert not watcher.scan()


def test_a_configuration_file_asks_for_a_restart(tmp_path: Path) -> None:
    put(tmp_path, "pyproject.toml", "[tool.ruff]\n")
    put(tmp_path, "sub/ruff.toml", "line-length = 80\n")
    watcher = DiskWatcher(tmp_path)
    watcher.baseline()
    assert not watcher.scan()
    put(tmp_path, "pyproject.toml", "[tool.ruff]\nline-length = 100\n")
    assert "pyproject.toml changed" in watcher.scan().restart
    assert not watcher.scan().restart
    put(tmp_path, "ty.toml", "")
    assert "ty.toml was created" in watcher.scan().restart
    (tmp_path / "sub" / "ruff.toml").unlink()
    assert "sub/ruff.toml was deleted" in watcher.scan().restart


def test_the_environment_is_watched(tmp_path: Path) -> None:
    venv = tmp_path / "v"
    put(venv, "pyvenv.cfg", "home = /usr\n")
    put(venv, "bin/python", "")
    (venv / "lib" / "python3.13" / "site-packages").mkdir(parents=True)
    project = tmp_path / "project"
    project.mkdir()
    watcher = DiskWatcher(project, str(venv / "bin" / "python"))
    watcher.baseline()
    assert not watcher.scan().restart
    (venv / "lib" / "python3.13" / "site-packages" / "added").mkdir()
    time.sleep(0.01)
    assert "environment" in watcher.scan().restart
    put(venv, "pyvenv.cfg", "home = /usr/local\n")
    assert "environment" in watcher.scan().restart
    watcher.set_python(str(venv / "bin" / "python3"))
    assert "environment" in watcher.scan().restart


def test_mark_takes_what_the_tool_wrote_itself(tmp_path: Path) -> None:
    put(tmp_path, "a.py")
    watcher = DiskWatcher(tmp_path)
    watcher.baseline()
    put(tmp_path, "a.py", "x = 5\n")
    put(tmp_path, "new.py")
    watcher.mark(["a.py", "new.py", "notes.txt"])
    assert not watcher.scan()
    (tmp_path / "new.py").unlink()
    watcher.mark(["new.py"])
    assert not watcher.scan()


def test_venv_of(tmp_path: Path) -> None:
    put(tmp_path, "v/pyvenv.cfg", "")
    put(tmp_path, "v/bin/python", "")
    assert venv_of(str(tmp_path / "v" / "bin" / "python")) == tmp_path / "v"
    assert venv_of("/usr/bin/python3") is None
    assert venv_of("python3") is None
    assert venv_of("") is None
