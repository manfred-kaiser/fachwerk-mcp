# Copyright 2026 The Fachwerk authors. Released under the MIT license.
"""`FileAccess`: paths, reading and writing, stale detection by content, secrets, the commit guard."""

from __future__ import annotations

import errno
import os
import threading
from typing import TYPE_CHECKING
from unittest import mock

import pytest

from fachwerk_mcp.code.abort import CallCancelledError, call_scope
from fachwerk_mcp.code.toolbox import FileAccess, ToolError
from fachwerk_mcp.code.toolbox.files import MISSING
from fachwerk_mcp.projects.paths import DEFAULT_PROTECTED

if TYPE_CHECKING:
    from pathlib import Path


@pytest.fixture
def files(tmp_path: Path) -> FileAccess:
    """Build a file access on a small project folder."""
    root = tmp_path / "proj"
    (root / "blog").mkdir(parents=True)
    (root / "blog" / "models.py").write_text("x = 1\n", encoding="utf-8")
    (root / "notes.txt").write_text("hello\n", encoding="utf-8")
    (root / ".git").mkdir()
    (root / ".git" / "config").write_text("[core]\n", encoding="utf-8")
    return FileAccess(root)


def models(files: FileAccess) -> Path:
    """Return the path of the sample module."""
    return files.root / "blog" / "models.py"


# -- paths
def test_a_path_is_normalized_relative_to_the_root(files: FileAccess) -> None:
    assert files.rel("blog/models.py") == "blog/models.py"
    assert files.rel("./blog//models.py") == "blog/models.py"
    assert files.rel("blog/../notes.txt") == "notes.txt"
    assert files.rel("blog\\models.py") == "blog/models.py"
    assert files.rel("") == "."
    assert files.rel(".") == "."
    assert files.rel(str(files.root / "blog" / "models.py")) == "blog/models.py"
    assert files.absolute(".") == files.root
    assert files.absolute("blog/models.py") == models(files)


@pytest.mark.parametrize("name", ["../x.py", "..", "blog/../../x.py", "/etc/passwd"])
def test_a_path_that_leads_out_is_refused(files: FileAccess, name: str) -> None:
    with pytest.raises(ToolError, match="outside the project"):
        files.rel(name)


def test_the_git_folder_is_closed_to_the_tools(files: FileAccess) -> None:
    with pytest.raises(ToolError, match="reserved"):
        files.rel(".git/config")
    with pytest.raises(ToolError, match="reserved"):
        files.rel("blog/.git/x")
    assert ".git" not in [name for name, _ in files.list_dir(".")]


def test_a_link_is_not_followed(files: FileAccess, tmp_path: Path) -> None:
    outside = tmp_path / "outside.txt"
    outside.write_text("secret\n", encoding="utf-8")
    (files.root / "link.txt").symlink_to(outside)
    (files.root / "dirlink").symlink_to(tmp_path)
    with pytest.raises(ToolError, match="links"):
        files.rel("link.txt")
    with pytest.raises(ToolError, match="links"):
        files.rel("dirlink/outside.txt")
    names = [name for name, _ in files.list_dir(".")]
    assert "link.txt" not in names
    assert "dirlink" not in names
    assert "link.txt" not in files.walk(".", "*")


def test_listing_and_walking(files: FileAccess) -> None:
    (files.root / "blog" / "__pycache__").mkdir()
    (files.root / "blog" / "__pycache__" / "x.pyc").write_text("", encoding="utf-8")
    (files.root / ".hidden").mkdir()
    (files.root / ".hidden" / "a.py").write_text("", encoding="utf-8")
    assert files.list_dir(".") == [
        (".hidden", True),
        ("blog", True),
        ("notes.txt", False),
    ]
    assert files.walk(".", "*.py") == ["blog/models.py"]
    assert files.walk(".", "*.txt") == ["notes.txt"]
    assert files.walk("blog/models.py", "*.txt") == ["blog/models.py"]
    assert files.exists("notes.txt")
    assert not files.exists("blog")
    assert files.is_dir("blog")
    assert not files.is_dir("notes.txt")


# -- reading
def test_a_missing_file_and_a_folder_are_no_files(files: FileAccess) -> None:
    with pytest.raises(ToolError, match=r"missing\.py is not a file"):
        files.read("missing.py")
    with pytest.raises(ToolError, match="blog is not a file"):
        files.read("blog")


def test_a_binary_file_is_refused_with_a_hint(files: FileAccess) -> None:
    (files.root / "image.bin").write_bytes(b"\xff\xfe\x00\x81")
    with pytest.raises(ToolError, match="not a UTF-8 text file"):
        files.read("image.bin")


def test_an_unreadable_file_names_the_cause(files: FileAccess) -> None:
    with (
        mock.patch(
            "pathlib.Path.read_bytes",
            side_effect=OSError(errno.EACCES, "Permission denied"),
        ),
        pytest.raises(ToolError, match=r"cannot be read: Permission denied\."),
    ):
        files.read("notes.txt")


def test_crlf_and_the_byte_order_mark_are_restored_by_the_write(
    files: FileAccess,
) -> None:
    path = files.root / "win.py"
    path.write_bytes(b"\xef\xbb\xbfa = 1\r\nb = 2\r\n")
    text = files.read("win.py")
    assert text == "a = 1\nb = 2\n"
    files.write("win.py", text + "c = 3\n")
    assert path.read_bytes() == b"\xef\xbb\xbfa = 1\r\nb = 2\r\nc = 3\r\n"


def test_mixed_line_ends_are_not_rewritten(files: FileAccess) -> None:
    path = files.root / "mixed.py"
    path.write_bytes(b"a = 1\r\nb = 2\nc = 3\n")
    text = files.read("mixed.py")
    assert "\r" in text
    files.write("mixed.py", text)
    assert path.read_bytes() == b"a = 1\r\nb = 2\nc = 3\n"


def test_a_new_file_gets_no_byte_order_mark_and_unix_line_ends(
    files: FileAccess,
) -> None:
    files.write("fresh/new.py", "a = 1\n")
    assert (files.root / "fresh" / "new.py").read_bytes() == b"a = 1\n"


# -- writing and stale detection
def test_a_write_creates_folders_and_leaves_no_temporary_file(
    files: FileAccess,
) -> None:
    files.write("deep/er/new.py", "x = 1\n")
    folder = files.root / "deep" / "er"
    assert (folder / "new.py").read_text(encoding="utf-8") == "x = 1\n"
    assert [p.name for p in folder.iterdir()] == ["new.py"]


def test_a_file_that_changed_since_it_was_read_is_not_overwritten(
    files: FileAccess,
) -> None:
    files.read("blog/models.py")
    models(files).write_text("# saved by another program\n", encoding="utf-8")
    with pytest.raises(
        ToolError, match=r"has changed since you read it.*read the file again"
    ):
        files.write("blog/models.py", "# from the tool\n")
    assert models(files).read_text(encoding="utf-8") == "# saved by another program\n"
    files.read("blog/models.py")
    files.write("blog/models.py", "# from the tool\n")  # read again: allowed
    files.write("blog/models.py", "# once more\n")  # the second write follows the first
    assert models(files).read_text(encoding="utf-8") == "# once more\n"


def test_a_change_that_keeps_size_and_modification_time_is_detected(
    files: FileAccess,
) -> None:
    """The old test compared size and time only; the content hash sees this one."""
    path = models(files)
    files.read("blog/models.py")
    before = path.stat()
    path.write_text("x = 2\n", encoding="utf-8")  # same size
    os.utime(path, ns=(before.st_atime_ns, before.st_mtime_ns))  # same time
    assert path.stat().st_size == before.st_size
    assert path.stat().st_mtime_ns == before.st_mtime_ns
    with pytest.raises(ToolError, match="has changed since you read it"):
        files.write("blog/models.py", "x = 3\n")
    assert path.read_text(encoding="utf-8") == "x = 2\n"


def test_a_file_that_was_only_touched_is_not_a_change(files: FileAccess) -> None:
    path = models(files)
    files.read("blog/models.py")
    files.mark_seen("blog/models.py")
    os.utime(path, (1, 1))
    assert not files.stale("blog/models.py")
    files.write("blog/models.py", "x = 5\n")
    assert path.read_text(encoding="utf-8") == "x = 5\n"


def test_a_file_that_was_never_read_is_written_without_the_guard(
    files: FileAccess,
) -> None:
    models(files).write_text("x = 2\n", encoding="utf-8")
    files.write("blog/models.py", "x = 3\n")
    assert models(files).read_text(encoding="utf-8") == "x = 3\n"


def test_a_file_that_vanished_is_written_again(files: FileAccess) -> None:
    files.read("blog/models.py")
    models(files).unlink()
    files.write("blog/models.py", "x = 9\n")
    assert models(files).read_text(encoding="utf-8") == "x = 9\n"


def test_the_write_names_the_cause_and_the_next_step(files: FileAccess) -> None:
    cases = [
        (errno.ENOSPC, "disk is full.*unchanged"),
        (errno.EACCES, "No permission to write.*permissions"),
        (errno.EROFS, "read-only"),
    ]
    for code, expected in cases:
        with (
            mock.patch(
                "fachwerk_mcp.code.toolbox.files.write_atomically",
                side_effect=OSError(code, "x"),
            ),
            pytest.raises(ToolError, match=expected),
        ):
            files.write("blog/models.py", "x\n")
    assert models(files).read_text(encoding="utf-8") == "x = 1\n"


@pytest.mark.skipif(os.geteuid() == 0, reason="root may write everywhere")
def test_without_write_permission_nothing_is_written_and_the_message_says_why(
    files: FileAccess,
) -> None:
    folder = files.root / "blog"
    folder.chmod(0o555)
    try:
        with pytest.raises(ToolError, match="No permission to write"):
            files.write("blog/models.py", "x\n")
    finally:
        folder.chmod(0o755)
    assert models(files).read_text(encoding="utf-8") == "x = 1\n"


def test_delete_removes_a_file_and_ignores_a_missing_one(files: FileAccess) -> None:
    files.delete("notes.txt")
    assert not files.exists("notes.txt")
    files.delete("notes.txt")


# -- what the model has seen
def test_seen_follows_the_content_not_the_time(files: FileAccess) -> None:
    assert not files.stale("blog/models.py")  # never seen: not stale
    files.mark_seen("blog/models.py")
    assert "blog/models.py" in files.seen
    assert not files.stale("blog/models.py")
    models(files).write_text("x = 2\n", encoding="utf-8")
    assert files.stale("blog/models.py")
    files.mark_seen("blog/models.py")
    assert not files.stale("blog/models.py")


def test_the_own_write_is_not_a_change_from_outside(files: FileAccess) -> None:
    files.read("blog/models.py")
    files.mark_seen("blog/models.py")
    files.write("blog/models.py", "x = 2\n")
    assert not files.stale("blog/models.py")


def test_a_write_does_not_mark_a_file_as_seen(files: FileAccess) -> None:
    files.write("blog/other.py", "y = 1\n")
    assert "blog/other.py" not in files.seen


def test_a_file_that_is_deleted_afterwards_is_stale(files: FileAccess) -> None:
    files.mark_seen("notes.txt")
    (files.root / "notes.txt").unlink()
    assert files.stale("notes.txt")
    assert files.state("notes.txt") == MISSING


def test_a_missing_file_that_appears_is_stale(files: FileAccess) -> None:
    files.mark_seen("later.py")
    assert files.seen["later.py"] == MISSING
    (files.root / "later.py").write_text("a = 1\n", encoding="utf-8")
    assert files.stale("later.py")


# -- secrets
@pytest.mark.parametrize(
    "rel",
    [
        ".env",
        "config/.env.local",
        "keys/server.pem",
        "deploy/id_rsa",
        "a/credentials-prod.json",
    ],
)
def test_the_default_patterns_protect_secret_files(files: FileAccess, rel: str) -> None:
    assert files.is_secret(rel)


@pytest.mark.parametrize(
    "rel", ["blog/models.py", "notes.txt", "environment.py", "keyboard.py"]
)
def test_ordinary_files_are_no_secrets(files: FileAccess, rel: str) -> None:
    assert not files.is_secret(rel)


def test_a_folder_part_can_protect_a_whole_path(files: FileAccess) -> None:
    assert FileAccess(files.root, ("secrets",)).is_secret("secrets/a.txt")
    assert not files.is_secret("secrets/a.txt")


def test_the_patterns_come_from_the_parameter(tmp_path: Path) -> None:
    custom = FileAccess(tmp_path, protected=("*.vault",))
    assert custom.is_secret("a/b.vault")
    assert not custom.is_secret(".env")  # the parameter replaces the default
    both = FileAccess(tmp_path, protected=(*DEFAULT_PROTECTED, "*.vault"))
    assert both.is_secret(".env")
    assert both.is_secret("x.vault")
    assert FileAccess(tmp_path).protected == DEFAULT_PROTECTED


def test_the_git_folder_counts_as_secret(files: FileAccess) -> None:
    assert files.is_secret(".git/config")


# -- the commit guard
def test_a_call_that_was_cancelled_does_not_write(files: FileAccess) -> None:
    cancel = threading.Event()
    cancel.set()
    with call_scope(cancel), pytest.raises(CallCancelledError):
        files.write("blog/models.py", "x = 99\n")
    assert models(files).read_text(encoding="utf-8") == "x = 1\n"
    with call_scope(cancel), pytest.raises(CallCancelledError):
        files.delete("notes.txt")
    assert files.exists("notes.txt")


def test_a_subclass_that_overrides_write_is_guarded_too(files: FileAccess) -> None:
    class Logging(FileAccess):
        """A file access that remembers its writes."""

        def write(self, rel: str, text: str) -> None:
            """Write and remember."""
            self.log.append(rel)
            super().write(rel, text)

        log: list[str] = []  # noqa: RUF012  # test double

    cancel = threading.Event()
    cancel.set()
    sub = Logging(files.root)
    with call_scope(cancel), pytest.raises(CallCancelledError):
        sub.write("blog/models.py", "x = 99\n")
    assert not Logging.log
    assert models(files).read_text(encoding="utf-8") == "x = 1\n"
    sub.write("blog/models.py", "x = 5\n")  # outside a call: no state, no guard
    assert Logging.log == ["blog/models.py"]
