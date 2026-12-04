# Copyright 2026 The Fachwerk authors. Released under the MIT license.
"""`check_changed` and the read-only `git` helper: what changed since the last commit, without secret files."""

from __future__ import annotations

import subprocess
from typing import TYPE_CHECKING

import pytest

from fachwerk_mcp.code.toolbox import ToolError, git_tools
from fachwerk_mcp.code.toolbox.constants import MAX_CHECKED
from tests.support.projects import write_files
from tests.toolbox.support_repo_tools import (
    build,
    git,
    init_repo,
    needs_git,
    text_of,
)

if TYPE_CHECKING:
    from pathlib import Path

    from tests.toolbox.support_repo_tools import (
        Harness,
    )


pytestmark = needs_git


@pytest.fixture
def box(tmp_path: Path) -> Harness:
    """Return a toolbox on a committed project."""
    return init_repo(build(tmp_path / "proj", {".env": "SECRET_KEY=abc\n"}))


def edit(box: Harness) -> None:
    """Change one file, add a Python file and a secret file."""
    write_files(
        box.root,
        {
            "shop/views.py": text_of(box, "shop/views.py") + "\nCHANGED = 1\n",
            "shop/fresh.py": "FRESH = 2\n",
            ".env": "SECRET_KEY=changed\n",
        },
    )


# -- git
def test_git_returns_the_output_and_a_failure_as_text(box: Harness) -> None:
    assert "shop/views.py" in box.git(["ls-files"])
    failed = box.git(["no-such-command"])
    assert failed.startswith(git_tools.GIT_FAILED)


def test_a_project_that_is_no_repository_says_so(tmp_path: Path) -> None:
    plain = build(tmp_path / "plain")
    assert plain.git(["status"]).startswith("git failed")
    assert plain.check_changed() == "No changed Python files."


def test_a_git_that_cannot_run_or_hangs_is_reported(
    box: Harness, monkeypatch: pytest.MonkeyPatch
) -> None:
    def hang(*_args: object, **_kwargs: object) -> None:
        command = "git"
        raise subprocess.TimeoutExpired(command, 20)

    monkeypatch.setattr(subprocess, "run", hang)
    assert box.git(["status"]).startswith("git failed: ")
    monkeypatch.setattr(
        subprocess, "run", lambda *_a, **_k: (_ for _ in ()).throw(OSError("no git"))
    )
    assert box.git(["status"]) == "git failed: no git"


def test_the_configuration_of_the_repository_cannot_start_a_program(
    box: Harness,
) -> None:
    marker = box.root.parent / "ran"
    hook = box.root.parent / "monitor.sh"
    hook.write_text(f"#!/bin/sh\ntouch {marker}\n", encoding="utf-8")
    hook.chmod(0o755)
    git(box.root, "config", "core.fsmonitor", str(hook))
    box.git(["status", "--porcelain"])
    box.check_changed()
    assert not marker.exists()
    git(box.root, "status")  # a plain git does start it: the test is meaningful
    assert marker.exists()


def test_a_renamed_secret_and_the_prefix_settings_of_the_user_do_not_leak_a_diff(
    box: Harness,
) -> None:
    box.files.protected = (*box.files.protected, "secret_*.py")
    git(box.root, "config", "diff.noprefix", "true")
    git(box.root, "config", "diff.renames", "true")
    git(box.root, "mv", "shop/views.py", "shop/secret_views.py")
    git(box.root, "add", "-A")
    assert "secret_views" not in box.check_changed()
    write_files(box.root, {"shop/other.py": "VISIBLE = 1\n"})
    assert "shop/other.py" in box.check_changed()


def test_a_path_outside_the_project_is_refused(box: Harness) -> None:
    with pytest.raises(ToolError):
        box.check_changed("../elsewhere")


# -- check_changed
def test_check_changed_reports_one_line_per_changed_file(box: Harness) -> None:
    edit(box)
    checked = box.check_changed()
    assert checked.startswith("2 changed Python files:")
    assert "shop/views.py: Checks:" in checked
    assert "shop/fresh.py: Checks:" in checked


def test_details_come_only_with_findings(box: Harness) -> None:
    write_files(
        box.root, {"shop/clean.py": "CLEAN = 1\n", "shop/bad.py": "import os\n"}
    )
    checked = box.check_changed()
    assert "1 advice" in checked
    assert "Advice (ruff" in checked
    assert checked.count("Advice (ruff") == 1
    assert "shop/bad.py:1" in checked


def test_check_changed_can_be_narrowed_to_a_folder_or_a_file(box: Harness) -> None:
    write_files(
        box.root,
        {"shop/fresh.py": "FRESH = 1\n", "extra/more.py": "MORE = 1\n"},
    )
    assert box.check_changed("extra").startswith("1 changed Python files:")
    assert "extra/more.py" in box.check_changed("extra/more.py")
    assert "shop/fresh.py" not in box.check_changed("extra")
    assert box.check_changed(".").startswith("2 changed Python files:")
    assert (
        box.check_changed("shop/views.py")
        == "No changed Python files in shop/views.py."
    )


def test_check_changed_checks_a_limited_number_of_files(box: Harness) -> None:
    count = MAX_CHECKED + 3
    write_files(box.root, {f"many/f{n:02}.py": "X = 1\n" for n in range(count)})
    checked = box.check_changed()
    assert checked.startswith(f"{count} changed Python files, {MAX_CHECKED} checked:")
    assert checked.count("Checks:") == MAX_CHECKED
    assert (
        "[3 more not checked: many/f12.py, many/f13.py, many/f14.py; narrow down with path]"
        in checked
    )


def test_secret_python_files_are_not_checked(box: Harness) -> None:
    box.files.protected = (*box.files.protected, "secret_*.py")
    write_files(box.root, {"shop/secret_cfg.py": "import os\n"})
    assert box.check_changed() == "No changed Python files."


def test_deleted_files_are_not_checked(box: Harness) -> None:
    (box.root / "shop" / "views.py").unlink()
    assert box.check_changed() == "No changed Python files."
