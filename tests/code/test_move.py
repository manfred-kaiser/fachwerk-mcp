# Copyright 2026 The Fachwerk authors. Released under the MIT license.
"""Moving one function or class into another module: the imports it needs, the importers, refusals, all or nothing."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from fachwerk_mcp.code.import_edits import module_parts
from fachwerk_mcp.code.index import Index
from fachwerk_mcp.code.move import MovePlan, plan_move, retarget_importer
from tests.support.sources import OLD_MODULE as OLD

if TYPE_CHECKING:
    from pathlib import Path


USER = '''"""Uses both."""

from move_pkg.old import moved, stay

VALUE = (moved, stay)
'''

RELATIVE_USER = '''"""Uses it relatively."""

from .old import moved

VALUE = moved
'''

OLD_PATH = "move_pkg/old.py"
NEW_PATH = "move_pkg/new.py"


def module_name(rel: str) -> str:
    parts = module_parts(rel)
    return ".".join(parts[:-1] if parts[-1] == "__init__" else parts)


def move(root: Path, symbol: str = "moved", target: str = NEW_PATH) -> MovePlan | str:
    """Do what the toolbox does: plan, point the importers at the new module, write all or nothing."""
    old_text = (root / OLD_PATH).read_text(encoding="utf-8")
    new_file = root / target
    new_text = new_file.read_text(encoding="utf-8") if new_file.exists() else ""
    plan = plan_move(
        old_text,
        new_text,
        symbol,
        module_parts(OLD_PATH),
        module_parts(target),
        module_name(OLD_PATH),
        module_name(target),
    )
    if isinstance(plan, str):
        return plan
    index = Index(root)
    index.build()
    texts = {OLD_PATH: plan.old_text, target: plan.new_text}
    pairs = [(module_name(OLD_PATH), module_name(target))]
    for other in index.importers(OLD_PATH):
        if other in (OLD_PATH, target):
            continue
        source = (root / other).read_text(encoding="utf-8")
        updated = retarget_importer(
            source,
            other.split("/")[:-1],
            symbol,
            module_parts(OLD_PATH),
            module_parts(target),
            pairs,
        )
        if updated != source:
            texts[other] = updated
    for rel, text in texts.items():
        (root / rel).write_text(text, encoding="utf-8")
    return plan


@pytest.fixture
def root(tmp_path: Path) -> Path:
    folder = tmp_path / "move_pkg"
    folder.mkdir()
    for name, text in (
        ("__init__.py", '"""Package."""\n'),
        ("old.py", OLD),
        ("user.py", USER),
        ("rel_user.py", RELATIVE_USER),
    ):
        (folder / name).write_text(text, encoding="utf-8")
    return tmp_path


def text(root: Path, rel: str) -> str:
    return (root / rel).read_text(encoding="utf-8")


def test_the_code_its_imports_and_the_importers_move_together(root: Path) -> None:
    move(root)
    new = text(root, NEW_PATH)
    assert "import os" in new
    assert "from typing import Any" in new
    assert "from move_pkg.old import LIMIT, helper" in new
    assert "# Explains moved.\n@staticmethod\ndef moved(" in new
    old = text(root, OLD_PATH)
    assert "def moved" not in old
    assert "Explains moved" not in old
    assert "def stay" in old
    user = text(root, "move_pkg/user.py")
    assert "from move_pkg.old import stay" in user
    assert "from move_pkg.new import moved" in user


def test_a_relative_importer_follows(root: Path) -> None:
    move(root)
    assert "from .new import moved" in text(root, "move_pkg/rel_user.py")


def test_the_old_module_imports_the_symbol_when_it_still_uses_it(root: Path) -> None:
    (root / OLD_PATH).write_text(
        OLD
        + '\n\ndef lonely() -> int:\n    """No dependencies."""\n    return 7\n\n\ndef again() -> int:\n    """Use lonely."""\n    return lonely()\n',
        encoding="utf-8",
    )
    plan = move(root, "lonely")
    assert isinstance(plan, MovePlan)
    assert plan.kept_in_old
    assert "from move_pkg.new import lonely" in text(root, OLD_PATH)
    assert "def lonely" in text(root, NEW_PATH)


def check_refused(root: Path, answer: MovePlan | str, expected: str) -> None:
    assert isinstance(answer, str)
    assert expected in answer
    assert "Nothing was changed." in answer
    assert text(root, OLD_PATH) == OLD
    assert not (root / NEW_PATH).exists()


@pytest.mark.parametrize("symbol", ["LIMIT", "nothing_here", "Shape.area"])
def test_a_method_or_variable_or_missing_name_is_refused(
    root: Path, symbol: str
) -> None:
    check_refused(
        root, move(root, symbol), "is not a function or class at module level"
    )


def test_a_circular_dependency_is_refused(root: Path) -> None:
    (root / OLD_PATH).write_text(
        OLD.replace("return helper()", "return helper() + moved(1)"), encoding="utf-8"
    )
    answer = move(root)
    assert isinstance(answer, str)
    assert "would import each other" in answer
    assert not (root / NEW_PATH).exists()


def test_an_existing_name_in_the_target_is_refused(root: Path) -> None:
    (root / NEW_PATH).write_text(
        "def moved() -> int:\n    return 0\n", encoding="utf-8"
    )
    answer = move(root)
    assert isinstance(answer, str)
    assert "already exists in the target file" in answer
    assert text(root, OLD_PATH) == OLD


def test_an_imported_name_in_the_target_is_refused(root: Path) -> None:
    (root / NEW_PATH).write_text("from elsewhere import moved\n", encoding="utf-8")
    answer = move(root)
    assert isinstance(answer, str)
    assert "already exists in the target file" in answer


def test_a_target_that_is_not_python_is_refused(root: Path) -> None:
    (root / NEW_PATH).write_text("def broken(:\n", encoding="utf-8")
    answer = move(root)
    assert isinstance(answer, str)
    assert "A module is not valid Python" in answer
    assert "line 1" in answer
    assert text(root, OLD_PATH) == OLD


def test_a_source_that_is_not_python_is_refused() -> None:
    answer = plan_move("def broken(:\n", "", "x", ["old"], ["new"], "old", "new")
    assert isinstance(answer, str)
    assert "A module is not valid Python" in answer


def test_imports_go_below_the_import_block_and_the_code_to_the_end(root: Path) -> None:
    (root / NEW_PATH).write_text(
        '"""New."""\n\nimport os\n\nEXISTING = 1\n', encoding="utf-8"
    )
    move(root)
    new = text(root, NEW_PATH)
    assert new.count("import os") == 1
    assert "from typing import Any" in new
    assert "EXISTING = 1\n\n\n# Explains moved." in new


def test_a_class_moves_with_its_decorators(root: Path) -> None:
    (root / OLD_PATH).write_text(
        OLD + "\n\n@dataclass\nclass Box:\n    size: int = LIMIT\n", encoding="utf-8"
    )
    move(root, "Box")
    new = text(root, NEW_PATH)
    assert "@dataclass\nclass Box:" in new
    assert "from move_pkg.old import LIMIT" in new
    assert "class Box" not in text(root, OLD_PATH)


def test_plan_move_names_the_imports() -> None:
    plan = plan_move(OLD, "", "moved", ["old"], ["new"], "old", "new")
    assert isinstance(plan, MovePlan)
    assert sorted(plan.added, key=lambda item: item != "from typing import Any") == [
        "from typing import Any",
        "import os",
        "from old import LIMIT, helper",
    ]
    assert not plan.kept_in_old


def test_a_relative_import_of_the_moved_code_keeps_pointing_at_the_same_module() -> (
    None
):
    old = "from . import sibling\nfrom .helpers import tool\n\n\ndef moved() -> int:\n    return sibling.x + tool()\n"
    plan = plan_move(
        old,
        "",
        "moved",
        ["pkg", "old"],
        ["pkg", "sub", "new"],
        "pkg.old",
        "pkg.sub.new",
    )
    assert isinstance(plan, MovePlan)
    assert plan.added == ["from .. import sibling", "from ..helpers import tool"]


def test_a_statement_with_other_names_is_split() -> None:
    result = retarget_importer(
        "from old import a, moved as m\n",
        [],
        "moved",
        ["old"],
        ["new"],
        [("old", "new")],
    )
    assert result == "from old import a\nfrom new import moved as m\n"


def test_a_file_that_is_not_python_is_returned_unchanged() -> None:
    source = "from old import (\n"
    assert (
        retarget_importer(source, [], "moved", ["old"], ["new"], [("old", "new")])
        == source
    )


def test_an_indented_import_keeps_its_indent_and_line_ending() -> None:
    source = "def f():\n    from old import moved\n    return moved\n"
    result = retarget_importer(source, [], "moved", ["old"], ["new"], [("old", "new")])
    assert result == "def f():\n    from new import moved\n    return moved\n"
