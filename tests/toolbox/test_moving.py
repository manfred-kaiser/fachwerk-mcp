# Copyright 2026 The Fachwerk authors. Released under the MIT license.
"""`move_file`: a whole module or one definition, the imports of the other files, the refusals and all or nothing."""

from __future__ import annotations

import shutil
import sys
from pathlib import Path
from unittest import mock

import pytest

from fachwerk_mcp.code.index import Index
from fachwerk_mcp.code.toolbox import FileAccess, ToolError, moving
from tests.support.projects import write_files
from tests.support.sources import OLD_MODULE as OLD
from tests.toolbox.support_repo_tools import Harness, build, text_of

CORPUS = Path(__file__).resolve().parents[1] / "fixtures" / "corpus"
PLAIN = '"""Plain import."""\n\nimport shop.services\n\nVALUE = shop.services.slugify_title("a")\n'
RELATIVE = '"""Relative import."""\n\nfrom .services import slugify_title\n\nVALUE = slugify_title\n'
PACKAGE = {
    "mv/__init__.py": '"""Package."""\n',
    "mv/old.py": OLD,
    "mv/user.py": '"""Uses both."""\n\nfrom mv.old import moved, stay\n\nVALUE = (moved, stay)\n',
    "mv/rel_user.py": '"""Uses it relatively."""\n\nfrom .old import moved\n\nVALUE = moved\n',
}


@pytest.fixture
def box(tmp_path: Path) -> Harness:
    """Return a toolbox on the sample project."""
    return build(tmp_path / "proj")


@pytest.fixture
def pack(tmp_path: Path) -> Harness:
    """Return a toolbox on a project with the package `mv`, whose module `old.py` holds the code to move."""
    return build(tmp_path / "proj", PACKAGE)


def snapshot(box: Harness) -> dict[str, str]:
    """Return every file of the project with its text."""
    return {
        path.relative_to(box.root).as_posix(): path.read_text(encoding="utf-8")
        for path in sorted(box.root.rglob("*.py"))
    }


# -- a whole module
def test_move_file_rewrites_the_imports_and_undo_restores_everything(
    box: Harness,
) -> None:
    before = snapshot(box)
    text = box.move_file("shop/services.py", "shop/helpers.py")
    assert not (box.root / "shop" / "services.py").exists()
    assert "from shop.helpers import published_titles" in text_of(box, "shop/views.py")
    assert "from shop.helpers import slugify_title" in text_of(
        box, "shop/test_services.py"
    )
    head = text.splitlines()[0]
    assert head.startswith(
        "shop/services.py moved to shop/helpers.py; imports adjusted in: "
    )
    assert {"shop/views.py", "shop/test_services.py"} <= set(
        head.rstrip(".").split(": ")[1].split(", ")
    )
    assert box.version > 0
    assert [c.summary for c in box.changes[:2]] == [
        "moved to shop/helpers.py",
        "moved from shop/services.py",
    ]
    assert len(box.history) == 1  # one undo group for the whole move
    assert box.undo_changes().startswith("Undone: ")
    assert snapshot(box) == before


def test_move_file_tells_the_language_servers_and_undo_does_too(box: Harness) -> None:
    box.move_file("shop/services.py", "shop/helpers.py")
    assert (["shop/helpers.py"], True, False) in box.told
    assert (["shop/services.py"], False, True) in box.told
    box.told.clear()
    box.undo_changes()
    assert (["shop/services.py"], True, False) in box.told
    assert (["shop/helpers.py"], False, True) in box.told


def test_move_file_reports_an_import_it_could_not_rewrite(box: Harness) -> None:
    write_files(box.root, {"shop/plain.py": PLAIN})
    box.index.refresh("shop/plain.py")
    text = box.move_file("shop/services.py", "shop/helpers.py")
    assert "Still to check (names shop.services): shop/plain.py." in text
    assert "shop/plain.py:3: module shop.services no longer exists" in text
    assert "shop/views.py:" not in text.split("Imports checked")[1]


def test_a_relative_import_follows_the_module(box: Harness) -> None:
    write_files(box.root, {"shop/rel.py": RELATIVE})
    box.index.refresh("shop/rel.py")
    box.move_file("shop/services.py", "shop/helpers.py")
    assert "from .helpers import slugify_title" in text_of(box, "shop/rel.py")


def test_the_relative_imports_of_the_moved_file_are_adjusted(box: Harness) -> None:
    write_files(box.root, {"shop/rel.py": RELATIVE})
    box.index.refresh("shop/rel.py")
    box.move_file("shop/rel.py", "shop/sub/rel.py")
    assert "from ..services import slugify_title" in text_of(box, "shop/sub/rel.py")


def test_a_module_can_be_moved_to_another_package(box: Harness) -> None:
    box.move_file("shop/services.py", "core/services.py")
    assert "from core.services import published_titles" in text_of(box, "shop/views.py")


def test_a_blocked_move_leaves_no_new_file(box: Harness) -> None:
    blocked = mock.Mock(blocked="broken")
    with mock.patch.object(box.gate, "check", return_value=blocked):
        text = box.move_file("shop/services.py", "shop/helpers.py")
    assert text.startswith("Nothing was moved (all or nothing), the check refuses:\n")
    assert "shop/views.py: broken" in text
    assert not (box.root / "shop" / "helpers.py").exists()
    assert (box.root / "shop" / "services.py").exists()
    assert not box.history
    assert (["shop/helpers.py"], False, True) in box.told


def test_a_check_that_raises_also_removes_the_new_file(box: Harness) -> None:
    with (
        mock.patch.object(box.gate, "check", side_effect=RuntimeError("boom")),
        pytest.raises(RuntimeError),
    ):
        box.move_file("shop/services.py", "shop/helpers.py")
    assert not (box.root / "shop" / "helpers.py").exists()
    assert (box.root / "shop" / "services.py").exists()


def test_move_file_refuses_what_it_cannot_do(box: Harness) -> None:
    before = snapshot(box)
    assert box.move_file("shop/services.py", "shop/views.py") == (
        "shop/views.py already exists. Nothing was changed. Choose another target name."
    )
    assert "does not exist or is a folder" in box.move_file("shop/nope.py", "shop/x.py")
    assert box.move_file("shop/services.py", "shop/x.txt").startswith(
        "Only Python files (.py) can be moved."
    )
    assert "__init__.py of a package is not moved" in box.move_file(
        "shop/__init__.py", "shop/start.py"
    )
    assert "__init__.py of a package is not moved" in box.move_file(
        "shop/services.py", "shop/__init__.py"
    )
    assert snapshot(box) == before
    assert not box.history


def test_move_file_never_touches_a_secret(tmp_path: Path) -> None:
    box = build(tmp_path / "proj")
    box.files.protected = (*box.files.protected, "secret_*.py")
    write_files(box.root, {"shop/secret_cfg.py": "X = 1\n"})
    with pytest.raises(ToolError, match="look like secrets"):
        box.move_file("shop/secret_cfg.py", "shop/open.py")
    with pytest.raises(ToolError, match="look like secrets"):
        box.move_file("shop/services.py", "shop/secret_new.py")
    with pytest.raises(ToolError, match="look like secrets"):
        box.move_file("shop/services.py", "shop/secret_new.py", "slugify_title")


def test_move_file_stays_inside_the_project(box: Harness) -> None:
    with pytest.raises(ToolError):
        box.move_file("shop/services.py", "../outside.py")


# -- one definition
def test_the_code_its_imports_and_the_importers_move_together(pack: Harness) -> None:
    text = pack.move_file("mv/old.py", "mv/new.py", "moved")
    head = text.splitlines()[0]
    assert head.startswith(
        "moved moved from mv/old.py to mv/new.py; imports adjusted in: "
    )
    assert {"mv/user.py", "mv/rel_user.py"} <= set(
        head.rstrip(".").split(": ")[1].split(", ")
    )
    new = text_of(pack, "mv/new.py")
    assert "import os" in new
    assert "from typing import Any" in new
    assert "from mv.old import LIMIT, helper" in new
    assert "# Explains moved.\n@staticmethod\ndef moved(" in new
    old = text_of(pack, "mv/old.py")
    assert "def moved" not in old
    assert "Explains moved" not in old
    assert "def stay" in old
    user = text_of(pack, "mv/user.py")
    assert "from mv.old import stay" in user
    assert "from mv.new import moved" in user
    assert "from .new import moved" in text_of(pack, "mv/rel_user.py")


def test_one_undo_brings_a_moved_definition_back(pack: Harness) -> None:
    before = snapshot(pack)
    pack.move_file("mv/old.py", "mv/new.py", "moved")
    assert len(pack.history) == 1
    pack.undo_changes()
    assert snapshot(pack) == before
    assert not (pack.root / "mv" / "new.py").exists()


def test_the_old_module_imports_a_symbol_it_still_uses(tmp_path: Path) -> None:
    extra = (
        OLD
        + '\n\ndef lonely() -> int:\n    """No dependencies."""\n    return 7\n\n\ndef again() -> int:\n    """Use lonely."""\n    return lonely()\n'
    )
    box = build(tmp_path / "proj", {**PACKAGE, "mv/old.py": extra})
    box.move_file("mv/old.py", "mv/new.py", "lonely")
    assert "from mv.new import lonely" in text_of(box, "mv/old.py")
    assert "def lonely" in text_of(box, "mv/new.py")


def test_a_definition_moves_into_an_existing_module(pack: Harness) -> None:
    write_files(pack.root, {"mv/new.py": '"""New."""\n\nimport os\n\nEXISTING = 1\n'})
    pack.index.refresh("mv/new.py")
    pack.move_file("mv/old.py", "mv/new.py", "moved")
    new = text_of(pack, "mv/new.py")
    assert new.count("import os") == 1
    assert "from typing import Any" in new
    assert "EXISTING = 1\n\n\n# Explains moved." in new


def test_a_definition_that_cannot_move_is_refused_and_nothing_changes(
    pack: Harness,
) -> None:
    before = snapshot(pack)
    for symbol in ("LIMIT", "nothing_here"):
        text = pack.move_file("mv/old.py", "mv/new.py", symbol)
        assert "is not a function or class at module level" in text
    assert snapshot(pack) == before
    assert not (pack.root / "mv" / "new.py").exists()


def test_a_definition_that_exists_in_the_target_is_refused(pack: Harness) -> None:
    write_files(pack.root, {"mv/new.py": "def moved() -> int:\n    return 0\n"})
    text = pack.move_file("mv/old.py", "mv/new.py", "moved")
    assert "already exists in the target file" in text


def test_moving_a_definition_refuses_the_same_file_and_other_files(
    pack: Harness,
) -> None:
    assert pack.move_file("mv/old.py", "mv/old.py", "moved").startswith(
        "Source and target are the same file."
    )
    assert "does not exist or is a folder" in pack.move_file(
        "mv/nope.py", "mv/new.py", "moved"
    )
    with pytest.raises(ToolError, match="move_file understands only Python files"):
        pack.move_file("mv/old.py", "mv/new.txt", "moved")


def test_a_blocked_symbol_move_writes_nothing(pack: Harness) -> None:
    before = snapshot(pack)
    blocked = mock.Mock(blocked="broken")
    with (
        mock.patch.object(pack.gate, "check", return_value=blocked),
        pytest.raises(ToolError, match=r"Nothing was moved \(all or nothing\)"),
    ):
        pack.move_file("mv/old.py", "mv/new.py", "moved")
    assert snapshot(pack) == before


def test_a_move_that_touches_too_many_files_is_refused(
    pack: Harness, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(moving, "MAX_BATCH_FILES", 2)
    with pytest.raises(ToolError, match=r"touches 4 files, at most 2 per call"):
        pack.move_file("mv/old.py", "mv/new.py", "moved")
    assert not (pack.root / "mv" / "new.py").exists()


def test_files_that_still_name_the_symbol_are_listed(pack: Harness) -> None:
    write_files(pack.root, {"mv/dyn.py": "import mv.old\n\nVALUE = mv.old.moved\n"})
    pack.index.refresh("mv/dyn.py")
    text = pack.move_file("mv/old.py", "mv/new.py", "moved")
    assert (
        "Still to check (they name moved, perhaps through the module mv.old): mv/dyn.py."
        in text
    )


# -- layouts
def copy_corpus(name: str, target: Path) -> Harness:
    """Copy a corpus folder and return a toolbox on it."""
    shutil.copytree(CORPUS / name, target, ignore=shutil.ignore_patterns("__pycache__"))
    index = Index(target)
    index.build()
    return Harness.create(
        FileAccess(target),
        index,
        python=sys.executable,
        overrides={"profile": "recommended", "steps": ["ast_check"]},
    )


def test_in_a_src_layout_the_package_imports_follow(tmp_path: Path) -> None:
    corpus = copy_corpus("srclib", tmp_path / "lib")
    answer = corpus.move_file("src/mathlib/core.py", "src/mathlib/arith.py")
    assert (corpus.root / "src/mathlib/arith.py").is_file()
    assert not (corpus.root / "src/mathlib/core.py").exists()
    assert "from mathlib.arith import" in text_of(corpus, "src/mathlib/__init__.py")
    assert "imports adjusted in: src/mathlib/__init__.py" in answer


def test_in_a_monorepo_the_service_import_follows_the_library(tmp_path: Path) -> None:
    corpus = copy_corpus("monorepo", tmp_path / "repo")
    corpus.move_file("libs/util/util/text.py", "libs/util/util/words.py")
    assert "from util.words import shout" in text_of(
        corpus, "services/api/api/handlers.py"
    )
    corpus.undo_changes()
    assert "from util.text import shout" in text_of(
        corpus, "services/api/api/handlers.py"
    )
