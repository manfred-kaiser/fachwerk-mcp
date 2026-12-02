# Copyright 2026 The Fachwerk authors. Released under the MIT license.
"""The write gate with the real in-process tools: black, mypy (the candidate as shadow file) and the built-in syntax checks, in a small project in a temporary folder.

Language servers are not used here (`test_gate_lsp.py`).
"""

from __future__ import annotations

import importlib.util
import sys
from typing import TYPE_CHECKING

import pytest

from fachwerk_mcp.code import workers
from fachwerk_mcp.code.adapter_base import StepResult
from fachwerk_mcp.code.adapters import MypyApi
from fachwerk_mcp.code.gate import CodeGate

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path

pytestmark = pytest.mark.skipif(
    any(importlib.util.find_spec(tool) is None for tool in ("mypy", "black")),
    reason="mypy and black are needed for these tests",
)

SERVICES = '"""Services."""\n\n\ndef slugify_title(title: str) -> str:\n    """Return a slug."""\n    return "-".join(title.lower().split())\n'
BAD_RETURN = 'def bad() -> int:\n    return "no"\n'
OLD_ERROR = '\n\ndef old_error() -> int:\n    return "old"\n\n\ndef fine() -> int:\n    return 1\n'
PYPROJECT = '[project]\nname = "demo"\n\n[tool.black]\nline-length = 88\n\n[tool.mypy]\nstrict = true\n'


@pytest.fixture(autouse=True)
def _fresh_worker() -> Iterator[None]:
    yield
    workers.close_shared()


@pytest.fixture
def root(tmp_path: Path) -> Path:
    folder = tmp_path / "demo"
    (folder / "blog").mkdir(parents=True)
    (folder / "pyproject.toml").write_text(PYPROJECT, encoding="utf-8")
    (folder / "blog" / "__init__.py").write_text("", encoding="utf-8")
    (folder / "blog" / "services.py").write_text(SERVICES, encoding="utf-8")
    return folder


def gate_for(root: Path, *steps: str, mode: str = "normal") -> CodeGate:
    gate = CodeGate.from_config(
        root, sys.executable, None, cache_dir=root.parent / "cache"
    )
    gate.mode = mode
    by_name = {a.name: a for a in gate.adapters}
    gate.adapters = [by_name[name] for name in steps]
    return gate


def text_of(root: Path, rel: str) -> str:
    return (root / rel).read_text(encoding="utf-8")


def snapshot(root: Path) -> set[str]:
    return {
        p.relative_to(root).as_posix()
        for p in root.rglob("*")
        if "__pycache__" not in p.parts and ".mypy_cache" not in p.parts
    }


# -- mypy before the write ----------------------------------------------------------------------------------


# A type error that the text did not have before stops the write; an old one does not.
def mypy_gate(root: Path, mode: str = "normal") -> CodeGate:
    return gate_for(root, "mypy_api", "ast_check", mode=mode)


def test_a_new_type_error_is_refused_with_the_line(root: Path) -> None:
    before = text_of(root, "blog/services.py")
    verdict = mypy_gate(root).check(
        "blog/services.py", before, before + "\n\n" + BAD_RETURN
    )
    assert "Nothing was written" in verdict.blocked
    assert "blog/services.py:" in verdict.blocked
    assert "return-value" in verdict.blocked
    assert text_of(root, "blog/services.py") == before, "the gate never writes"


def test_an_old_error_in_the_file_does_not_block_another_change(root: Path) -> None:
    (root / "blog" / "old.py").write_text('"""Old."""\n' + OLD_ERROR, encoding="utf-8")
    before = text_of(root, "blog/old.py")
    verdict = mypy_gate(root).check(
        "blog/old.py", before, before.replace("return 1", "return 2")
    )
    assert verdict.blocked == ""
    assert "return 2" in verdict.text


def test_an_error_that_moves_to_another_line_is_still_the_old_one(root: Path) -> None:
    (root / "blog" / "old.py").write_text('"""Old."""\n' + OLD_ERROR, encoding="utf-8")
    before = text_of(root, "blog/old.py")
    after = before.replace(
        '"""Old."""\n', '"""Old."""\n\n\ndef first() -> int:\n    return 0\n'
    )
    assert mypy_gate(root).check("blog/old.py", before, after).blocked == ""


def test_an_old_error_that_names_a_renamed_function_is_still_the_old_one(
    root: Path,
) -> None:
    old = '"""Old."""\n\n\ndef helper(x):\n    return x\n\n\ndef caller() -> int:\n    return helper(1)\n'
    (root / "blog" / "old.py").write_text(old, encoding="utf-8")
    after = old.replace("helper", "helper_renamed")
    verdict = mypy_gate(root).check("blog/old.py", old, after)
    assert verdict.blocked == "", verdict.blocked


def test_a_second_error_of_the_same_kind_is_new(root: Path) -> None:
    (root / "blog" / "old.py").write_text('"""Old."""\n' + OLD_ERROR, encoding="utf-8")
    before = text_of(root, "blog/old.py")
    after = before + '\n\ndef old_error_two() -> int:\n    return "old"\n'
    assert "return-value" in mypy_gate(root).check("blog/old.py", before, after).blocked


def test_the_mode_off_checks_nothing(root: Path) -> None:
    before = text_of(root, "blog/services.py")
    verdict = mypy_gate(root, "off").check(
        "blog/services.py", before, before + "\n\n" + BAD_RETURN
    )
    assert verdict.blocked == ""
    assert not verdict.ran


def test_a_checker_that_does_not_answer_blocks_nothing_and_says_so(
    root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    notice = "mypy was stopped after 120 s (time limit); the check is missing."
    monkeypatch.setattr(MypyApi, "check", lambda *_a, **_k: StepResult(notice=notice))
    before = text_of(root, "blog/services.py")
    verdict = mypy_gate(root).check(
        "blog/services.py", before, before + "\n\n" + BAD_RETURN
    )
    assert verdict.blocked == ""
    assert "time limit" in verdict.report()


def test_the_candidate_check_does_not_leave_files_behind(root: Path) -> None:
    before = snapshot(root)
    verdict = mypy_gate(root).check("blog/fresh.py", "", BAD_RETURN)
    assert verdict.blocked
    assert snapshot(root) == before


def test_a_batch_with_one_new_error_is_refused_as_a_whole(root: Path) -> None:
    before = text_of(root, "blog/services.py")
    batch = mypy_gate(root).check_batch(
        {
            "blog/models.py": ("", "VALUE = 1\n"),
            "blog/services.py": (
                before,
                before.replace('"-".join(title.lower().split())', "len(title)"),
            ),
        }
    )
    assert not batch.writable
    assert "blog/services.py" in batch.blocked
    assert "return-value" in batch.blocked or "type errors" in batch.blocked
    assert not (root / "blog" / "models.py").exists()


def test_a_batch_may_change_a_signature_and_its_caller_together(root: Path) -> None:
    before = text_of(root, "blog/services.py")
    (root / "blog" / "use.py").write_text(
        "from blog.services import slugify_title\n\nVALUE: str = slugify_title('A B')\n",
        encoding="utf-8",
    )
    use = text_of(root, "blog/use.py")
    new_services = before.replace(
        "(title: str) -> str", '(title: str, sep: str = "-") -> str'
    ).replace('"-".join', "sep.join")
    new_use = use.replace("('A B')", "('A B', '_')")
    batch = mypy_gate(root).check_batch(
        {"blog/services.py": (before, new_services), "blog/use.py": (use, new_use)}
    )
    assert batch.writable, batch.blocked


def test_a_new_module_and_its_import_in_one_batch_have_no_false_import_error(
    root: Path,
) -> None:
    before = text_of(root, "blog/services.py")
    helpers = '"""Helpers."""\n\n\ndef shout(text: str) -> str:\n    """Return the text in capitals."""\n    return text.upper()\n'
    after = (
        before
        + '\n\nfrom blog.helpers import shout\n\n\ndef loud(title: str) -> str:\n    """Return the title in capitals."""\n    return shout(title)\n'
    )
    batch = mypy_gate(root).check_batch(
        {"blog/helpers.py": ("", helpers), "blog/services.py": (before, after)}
    )
    assert batch.writable, batch.blocked
    assert not (
        root / "blog" / "helpers.py"
    ).exists(), "the new file was on disk only for the check"


def test_a_refused_batch_leaves_no_new_file_behind(root: Path) -> None:
    before = snapshot(root)
    batch = mypy_gate(root).check_batch(
        {
            "blog/helpers.py": (
                "",
                '"""Helpers."""\n\n\ndef shout(text: str) -> str:\n    """Return it."""\n    return 5\n',
            )
        }
    )
    assert not batch.writable
    assert "type errors" in batch.blocked
    assert snapshot(root) == before


# -- the report -------------------------------------------------------------------------------------------


# The report says what the gate did and does not list old findings again.
UGLY = 'def slugify_title(title: str,) -> str:\n    """Return a slug."""\n    return "-".join(\n        title.lower().split()\n    )\n'


def test_formatting_that_was_done_on_the_text_is_reported_as_formatted(
    root: Path,
) -> None:
    before = text_of(root, "blog/services.py")
    after = before.replace(before.split('"""Services."""')[1], "\n\n" + UGLY)
    verdict = gate_for(root, "black_api", "ast_check").check(
        "blog/services.py", before, after
    )
    assert (
        '    return "-".join(title.lower().split())\n' in verdict.text
    ), "black joined the lines"
    assert "formatted: yes (black" in verdict.report()
    assert "formatted: no" not in verdict.report()
    assert verdict.card_line().startswith("Checks: formatted")


def test_a_file_that_was_not_clean_is_not_formatted_whole(root: Path) -> None:
    before = text_of(root, "blog/services.py").replace(
        "def slugify_title", "def  slugify_title"
    )
    (root / "blog" / "services.py").write_text(before, encoding="utf-8")
    after = before + "\n\nVALUE=1\n"
    verdict = gate_for(root, "black_api", "ast_check").check(
        "blog/services.py", before, after
    )
    assert verdict.text == after, "the model's lines stay as they are"
    assert "formatted: no" in verdict.report()


def test_findings_that_the_lines_had_before_are_counted_not_listed(root: Path) -> None:
    before = (
        text_of(root, "blog/services.py")
        + "\n\ndef quiet() -> int:\n    return undefined_name_here\n"
    )
    after = before.replace("undefined_name_here", "undefined_name_here + 0")
    verdict = gate_for(root, "ast_check").check("blog/services.py", before, after)
    assert verdict.blocked == ""
    assert "1 lint findings on the changed lines existed before" in verdict.report()
    assert "services.py:9" not in verdict.report()


def test_a_new_finding_in_the_same_lines_is_still_listed(root: Path) -> None:
    before = text_of(root, "blog/services.py")
    after = before.replace('    return "-"', '    import os\n    return "-"')
    verdict = gate_for(root, "ast_check").check("blog/services.py", before, after)
    assert "os" in verdict.report().rsplit("Open", maxsplit=1)[-1]
    assert "existed before" not in verdict.report()


def test_the_code_of_a_new_definition_is_formatted_at_its_depth(root: Path) -> None:
    gate = gate_for(root, "black_api", "ast_check")
    text, formatted, _note = gate.prepare_code(
        "blog/services.py", "def f(a,b):\n    return a\n", 4
    )
    assert formatted
    assert text.startswith("    def f(a, b):")


def test_the_gate_names_what_the_change_removed(root: Path) -> None:
    before = (
        text_of(root, "blog/services.py") + "\n\ndef helper() -> int:\n    return 1\n"
    )
    after = text_of(root, "blog/services.py")
    verdict = gate_for(root, "black_api", "ast_check").check(
        "blog/services.py", before, after
    )
    assert "Removed, not just changed: helper" in verdict.report()
