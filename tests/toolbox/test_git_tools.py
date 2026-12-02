# Copyright 2026 The Fachwerk authors. Released under the MIT license.
"""`git_history`, `git_status`, `git_diff` and `check_changed`: what changed since the last commit, without secret files."""

from __future__ import annotations

import subprocess
from typing import TYPE_CHECKING

import pytest

from fachwerk_mcp.code.toolbox import ToolError, git_tools
from fachwerk_mcp.code.toolbox.constants import (
    MAX_CHECKED,
    MAX_NEW_DIFFS,
    MAX_NEW_LINES,
)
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
    assert plain.git_status().startswith("git failed")
    assert plain.git_diff().startswith("git failed")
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
    box.git_status()
    box.git_diff()
    assert not marker.exists()
    git(box.root, "status")  # a plain git does start it: the test is meaningful
    assert marker.exists()


# -- git_history
def test_history_names_the_commit_of_a_line_and_the_last_commits(box: Harness) -> None:
    text = box.git_history("shop/views.py", 3)
    assert text.startswith("Line 3: commit ")
    assert "2026-01-02 Tester: start" in text
    assert "Last commits of the file:\n" in text
    assert "2026-01-02 Tester: start" in text.split("Last commits of the file:")[1]


def test_history_of_a_file_without_commits_says_none(box: Harness) -> None:
    write_files(box.root, {"shop/fresh.py": "FRESH = 2\n"})
    assert box.git_history("shop/fresh.py").endswith("Last commits of the file:\nnone")


# -- git_status
def test_status_names_the_kind_of_each_change_and_hides_secrets(box: Harness) -> None:
    edit(box)
    status = box.git_status()
    assert status.startswith("Branch: main")
    assert "modified: shop/views.py" in status
    assert "new, untracked: shop/fresh.py" in status
    assert ".env" not in status
    assert "##" not in status


def test_status_knows_staged_deleted_and_renamed_files(box: Harness) -> None:
    write_files(box.root, {"shop/staged.py": "STAGED = 1\n"})
    git(box.root, "add", "shop/staged.py")
    git(box.root, "rm", "-q", "shop/test_services.py")
    git(box.root, "mv", "shop/views.py", "shop/pages.py")
    status = box.git_status()
    assert "new, staged: shop/staged.py" in status
    assert "deleted: shop/test_services.py" in status
    assert "renamed: shop/views.py -> shop/pages.py" in status


def test_a_clean_project_says_so(box: Harness) -> None:
    assert box.git_status().endswith("No changes since the last commit.")
    assert box.git_diff() == "No changes to tracked files."
    assert box.check_changed() == "No changed Python files."


# -- git_diff
def test_diff_shows_the_changes_and_lists_new_files(box: Harness) -> None:
    edit(box)
    diff = box.git_diff()
    assert "+CHANGED = 1" in diff
    assert "New files (untracked): shop/fresh.py" in diff
    assert "SECRET_KEY" not in diff
    assert "New files" not in box.git_diff("shop/views.py")


def test_diff_of_a_new_file_shows_its_lines(box: Harness) -> None:
    edit(box)
    diff = box.git_diff("shop/fresh.py")
    assert "+++ b/shop/fresh.py" in diff
    assert "+FRESH = 2" in diff
    assert "new file (untracked)" in diff
    assert "+FRESH = 2" in box.git_diff("shop")
    assert "More new files" not in box.git_diff("shop")


def test_a_long_new_file_is_cut_and_many_new_files_are_listed(box: Harness) -> None:
    long = "".join(f"V{n} = {n}\n" for n in range(MAX_NEW_LINES + 20))
    many = {f"extra/new_{n}.py": "X = 1\n" for n in range(MAX_NEW_DIFFS + 2)}
    write_files(box.root, {"shop/long.py": long, **many})
    assert "[+20 more lines]" in box.git_diff("shop/long.py")
    listing = box.git_diff("extra")
    assert "More new files (untracked): extra/new_" in listing
    assert listing.count("new file (untracked)") == MAX_NEW_DIFFS


def test_staged_diff_shows_only_what_is_staged(box: Harness) -> None:
    edit(box)
    assert box.git_diff(staged=True) == "No changes to tracked files."
    git(box.root, "add", "shop/views.py")
    staged = box.git_diff(staged=True)
    assert "+CHANGED = 1" in staged
    assert "fresh" not in staged


def test_a_secret_file_that_git_tracks_is_not_shown(box: Harness) -> None:
    assert ".env" in box.git(["ls-files"])
    edit(box)
    git(box.root, "add", ".env")
    assert "SECRET_KEY=changed" in box.git(["diff", "--cached"])
    assert "SECRET_KEY" not in box.git_diff() + box.git_diff(staged=True)
    assert ".env" not in box.git_status()


def test_a_renamed_secret_and_the_prefix_settings_of_the_user_do_not_leak_a_diff(
    box: Harness,
) -> None:
    box.files.protected = (*box.files.protected, "secret_*.py")
    git(box.root, "config", "diff.noprefix", "true")
    git(box.root, "config", "diff.renames", "true")
    git(box.root, "mv", "shop/views.py", "shop/secret_views.py")
    (box.root / "shop" / "secret_views.py").write_text(
        text_of(box, "shop/secret_views.py") + "\nPASSWORD_VALUE = 1\n",
        encoding="utf-8",
    )
    git(box.root, "add", "-A")
    for diff in (box.git_diff(), box.git_diff(staged=True)):
        assert "PASSWORD_VALUE" not in diff
    assert "secret_views" not in box.git_status()
    write_files(box.root, {"shop/other.py": "VISIBLE = 1\n"})
    git(box.root, "add", "-A")
    assert "+VISIBLE = 1" in box.git_diff(staged=True)


def test_a_path_outside_the_project_is_refused(box: Harness) -> None:
    with pytest.raises(ToolError):
        box.git_diff("../elsewhere")
    with pytest.raises(ToolError):
        box.git_history("../elsewhere.py")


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
    assert "lint: 1 open" in checked
    assert "Open, you decide" in checked
    assert checked.count("Open, you decide") == 1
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
    assert "secret_cfg" not in box.git_status()


def test_deleted_files_are_not_checked(box: Harness) -> None:
    (box.root / "shop" / "views.py").unlink()
    assert box.check_changed() == "No changed Python files."
