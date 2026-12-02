# Copyright 2026 The Fachwerk authors. Released under the MIT license.
"""The baseline of the gate: fingerprints, the two matching passes, the result cache, the before state (git HEAD, rename, no git), and the gate against legacy code."""

from __future__ import annotations

import shutil

# git in a temporary repository, with fixed arguments
import subprocess  # nosec B404
import sys
from typing import TYPE_CHECKING

import pytest

from fachwerk_mcp.code import baseline, baseline_report, recommended
from fachwerk_mcp.code.adapter_base import Finding
from fachwerk_mcp.code.gate import CodeGate
from fachwerk_mcp.code.gate_profile import profile_summary
from tests.code.gate_support import NEEDS_CHAIN

if TYPE_CHECKING:
    from pathlib import Path

GIT = shutil.which("git")
PYPROJECT = '[project]\nname = "demo"\nrequires-python = ">=3.11"\n'
CLEAN = '"""Demo."""\n\n\ndef first() -> int:\n    """Return one."""\n    return 1\n'


def finding(
    line: int, code: str = "B101", text: str = "Use of assert", source: str = "bandit"
) -> Finding:
    return Finding(line, code, text, "chain", 1, source)


# -- fingerprints and the two passes --------------------------------------------------------------------------------


def test_an_old_finding_that_moved_to_another_line_is_old() -> None:
    before = "x = 1\nassert x\n"
    after = "y = 2\nz = 3\nx = 1\nassert x\n"
    split = baseline.split_findings([finding(4)], after, [finding(2)], before)
    assert (split.new, split.old, split.fixed) == ([], 1, 0)


def test_a_second_finding_of_the_same_kind_is_new() -> None:
    before = "assert 1\n"
    after = "assert 1\nassert 2\n"
    split = baseline.split_findings(
        [finding(1), finding(2)], after, [finding(1)], before
    )
    assert [f.line for f in split.new] == [2]
    assert split.old == 1


def test_an_old_finding_on_an_edited_line_stays_old_by_the_relaxed_pass() -> None:
    before = "def f(a):\n    assert a\n"
    after = "def f(a):\n    assert a, 'given'\n"
    split = baseline.split_findings([finding(2)], after, [finding(2)], before)
    assert (split.new, split.old) == ([], 1)


def test_the_same_message_in_another_definition_is_new() -> None:
    before = "def f(a):\n    assert a\n"
    after = "def f(a):\n    assert a\n\n\ndef g(a):\n    assert a\n"
    split = baseline.split_findings(
        [finding(2), finding(6)], after, [finding(2)], before
    )
    assert [f.line for f in split.new] == [6]


def test_an_old_finding_in_a_renamed_definition_stays_old() -> None:
    before = "def f(a):\n    assert a\n"
    after = "def renamed(a):\n    assert a\n"
    split = baseline.split_findings([finding(2)], after, [finding(2)], before)
    assert (split.new, split.old) == ([], 1)


def test_an_old_finding_that_names_the_renamed_definition_stays_old() -> None:
    before = "def old_name():\n    pass\n"
    after = "def new_name():\n    pass\n"
    old = finding(
        1,
        "ANN201",
        "Missing return type annotation for public function `old_name`",
        "ruff",
    )
    now = finding(
        1,
        "ANN201",
        "Missing return type annotation for public function `new_name`",
        "ruff",
    )
    assert not baseline.split_findings([now], after, [old], before).new
    two = baseline.split_findings([now, now], after, [old], before)
    assert (
        len(two.new) == 2
    ), "when it is not the only one of its rule the gate does not guess"


def test_numbers_in_the_message_do_not_make_a_finding_new() -> None:
    before = "x = 1\n"
    old = finding(1, "C901", "too complex (11)", "pylint")
    now = finding(1, "C901", "too complex (12)", "pylint")
    assert not baseline.split_findings([now], before, [old], before).new


def test_findings_that_are_gone_are_counted_as_fixed() -> None:
    before = "assert 1\nassert 2\n"
    split = baseline.split_findings(
        [finding(1)], "assert 1\n", [finding(1), finding(2)], before
    )
    assert (split.new, split.old, split.fixed) == ([], 1, 1)


def test_an_empty_baseline_makes_everything_new() -> None:
    split = baseline.split_findings([finding(1), finding(2)], "a\nb\n", [], "")
    assert len(split.new) == 2


# -- the result cache -----------------------------------------------------------------------------------------------


def test_the_result_cache_returns_what_was_stored(tmp_path: Path) -> None:
    cache = baseline.ResultCache(tmp_path)
    key = (
        "bandit",
        "1.9",
        "recommended",
        "abc",
        "1",
        "a.py",
        baseline.content_hash("x"),
    )
    assert cache.get(key) is None
    cache.put(key, [finding(3)])
    assert cache.get(key) == [finding(3)]
    assert (
        cache.get((*key[:-1], baseline.content_hash("y"))) is None
    ), "another text is another key"
    assert (
        cache.get((key[0], "1.10", *key[2:])) is None
    ), "another tool version is another key"


def test_an_unreadable_cache_entry_is_a_miss(tmp_path: Path) -> None:
    cache = baseline.ResultCache(tmp_path)
    key = ("k",)
    cache.put(key, [finding(1)])
    next((tmp_path / "results").glob("*/*.json")).write_text(
        "{broken", encoding="utf-8"
    )
    assert cache.get(key) is None


def test_the_result_cache_is_bounded(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(baseline, "CACHE_FILES", 5)
    monkeypatch.setattr(baseline, "PRUNE_EVERY", 10)
    cache = baseline.ResultCache(tmp_path)
    for number in range(40):
        cache.put((str(number),), [finding(number + 1)])
    assert len(list((tmp_path / "results").glob("*/*.json"))) <= 14


def test_the_result_cache_can_be_cleared(tmp_path: Path) -> None:
    cache = baseline.ResultCache(tmp_path)
    cache.put(("a",), [])
    cache.put(("b",), [])
    assert cache.clear() == 2
    assert cache.get(("a",)) is None


# -- the before state -----------------------------------------------------------------------------------------------


def git(root: Path, *arguments: str) -> None:
    assert GIT
    subprocess.run(  # noqa: S603 - fixed arguments in a temporary repository  # nosec B603
        [
            GIT,
            "-C",
            str(root),
            "-c",
            "user.name=t",
            "-c",
            "user.email=t@example.org",
            *arguments,
        ],
        check=True,
        capture_output=True,
    )


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    root.mkdir()
    (root / "a.py").write_text(
        "old = 1\nkept = 2\nalso = 3\nmore = 4\n", encoding="utf-8"
    )
    if GIT:
        git(root, "init", "-q")
        git(root, "add", ".")
        git(root, "commit", "-q", "-m", "first")
    return root


@pytest.mark.skipif(GIT is None, reason="git is needed")
def test_the_before_state_of_a_tracked_file_is_head(repo: Path, tmp_path: Path) -> None:
    (repo / "a.py").write_text("new = 2\n", encoding="utf-8")
    base = baseline.Baseline(repo, tmp_path / "cache")
    assert base.text_before("a.py", "new = 2\n").startswith("old = 1\n")
    assert base.source == "git HEAD"


@pytest.mark.skipif(GIT is None, reason="git is needed")
def test_the_before_state_follows_a_rename(repo: Path, tmp_path: Path) -> None:
    git(repo, "mv", "a.py", "b.py")
    (repo / "b.py").write_text(
        "old = 1\nkept = 2\nalso = 3\nmore = 4\nadded = 5\n", encoding="utf-8"
    )
    git(repo, "add", "b.py")
    assert (
        baseline.Baseline(repo, tmp_path / "cache")
        .text_before("b.py", "x")
        .startswith("old = 1\n")
    )


@pytest.mark.skipif(GIT is None, reason="git is needed")
def test_a_new_file_has_an_empty_baseline(repo: Path, tmp_path: Path) -> None:
    (repo / "fresh.py").write_text("x = 1\n", encoding="utf-8")
    assert (
        baseline.Baseline(repo, tmp_path / "cache").text_before("fresh.py", "x = 1\n")
        == ""
    )


def test_without_git_the_first_touch_is_the_baseline(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(baseline, "_git_text", lambda *_a: None)
    root = tmp_path / "plain"
    root.mkdir()
    base = baseline.Baseline(root, tmp_path / "cache")
    assert base.text_before("a.py", "first = 1\n") == "first = 1\n"
    assert base.source == "the first look of the server"
    assert (
        base.text_before("a.py", "second = 2\n") == "first = 1\n"
    ), "the first text stays"
    assert (
        baseline.Baseline(root, tmp_path / "cache").text_before("a.py", "third = 3\n")
        == "first = 1\n"
    ), "also in a new session"
    assert base.clear() >= 1
    assert base.text_before("a.py", "fourth = 4\n") == "fourth = 4\n"


# -- the gate against legacy code -----------------------------------------------------------------------------------

LEGACY = (
    CLEAN + '\n\ndef old(x: int) -> int:\n    """Old."""\n    assert x\n    return x\n'
)


def make_gate(root: Path, tools: tuple[str, ...]) -> CodeGate:
    gate = CodeGate.from_config(
        root, sys.executable, None, cache_dir=root.parent / "cache"
    )
    gate.mode = "normal"
    gate.adapters = [a for a in gate.adapters if a.name in tools]
    return gate


@pytest.fixture
def project(tmp_path: Path) -> Path:
    root = tmp_path / "proj"
    (root / "pkg").mkdir(parents=True)
    (root / "pyproject.toml").write_text(PYPROJECT, encoding="utf-8")
    (root / "pkg" / "__init__.py").write_text('"""Pkg."""\n', encoding="utf-8")
    (root / "pkg" / "mod.py").write_text(LEGACY, encoding="utf-8")
    return root


@NEEDS_CHAIN
def test_a_correct_change_in_legacy_code_is_not_blocked_and_counts_the_old_findings(
    project: Path,
) -> None:
    gate = make_gate(project, ("bandit",))
    after = LEGACY.replace("return 1", "return 2")
    verdict = gate.check("pkg/mod.py", LEGACY, after)
    assert verdict.blocked == ""
    assert verdict.findings == []
    assert verdict.legacy == 1
    assert "1 existing findings" in verdict.report()


@NEEDS_CHAIN
def test_a_new_finding_in_legacy_code_blocks_and_the_old_one_is_not_listed(
    project: Path,
) -> None:
    gate = make_gate(project, ("bandit",))
    after = (
        LEGACY
        + '\n\ndef newer(x: int) -> int:\n    """New."""\n    assert x > 1\n    return x\n'
    )
    verdict = gate.check("pkg/mod.py", LEGACY, after)
    assert "B101" in verdict.blocked
    assert verdict.blocked.count("B101") == 1, "only the new assert is named"


@NEEDS_CHAIN
def test_the_before_run_is_served_from_the_cache_the_second_time(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    gate = make_gate(project, ("bandit",))
    adapter = gate.adapters[0]
    calls: list[str] = []
    original = type(adapter).lint

    def counting(self: object, rel: str, text: str) -> object:
        calls.append(text)
        return original(self, rel, text)  # type: ignore[arg-type]

    monkeypatch.setattr(type(adapter), "lint", counting)
    after = LEGACY.replace("return 1", "return 2")
    gate.check("pkg/mod.py", LEGACY, after)
    first = len(calls)
    gate.check("pkg/mod.py", LEGACY, after.replace("return 2", "return 3"))
    assert (
        len(calls) - first == 1
    ), "the candidate runs again, the unchanged before text does not"


@NEEDS_CHAIN
def test_check_shows_only_what_is_new_against_the_baseline(project: Path) -> None:
    gate = make_gate(project, ("bandit",))
    file = project / "pkg" / "mod.py"
    shown = gate.check_read_only("pkg/mod.py", file.read_text(encoding="utf-8"))
    assert (shown.findings, shown.legacy) == (
        [],
        1,
    ), "the first look: everything is old"
    file.write_text(
        LEGACY
        + '\n\ndef newer(x: int) -> int:\n    """New."""\n    assert x > 1\n    return x\n',
        encoding="utf-8",
    )
    shown = gate.check_read_only("pkg/mod.py", file.read_text(encoding="utf-8"))
    assert [f.code for f in shown.findings] == ["B101"]
    assert shown.legacy == 1
    everything = gate.check_read_only(
        "pkg/mod.py", file.read_text(encoding="utf-8"), existing=True
    )
    assert len(everything.findings) == 2


@NEEDS_CHAIN
def test_a_new_file_has_no_existing_findings(project: Path) -> None:
    gate = make_gate(project, ("bandit",))
    new = '"""New."""\n\n\ndef f(x: int) -> int:\n    """F."""\n    assert x\n    return x\n'
    assert "B101" in gate.check("pkg/new.py", "", new).blocked


@NEEDS_CHAIN
def test_a_new_rule_does_not_turn_existing_code_into_new_findings(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    original = recommended.load_policy
    policy = original()

    def old_policy() -> dict[str, object]:
        data = original()
        data["policy_version"] = 1
        data["bandit"] = {**policy["bandit"], "skips": ["B101"]}
        return data

    def new_policy() -> dict[str, object]:
        data = original()
        data["policy_version"] = 2
        data["bandit"] = {**policy["bandit"], "skips": []}
        return data

    monkeypatch.setattr(recommended, "load_policy", old_policy)
    first = make_gate(project, ("bandit",))
    key_old = first.adapters[0].cache_key("pkg/mod.py")
    assert (
        first.check(
            "pkg/mod.py", LEGACY, LEGACY.replace("return 1", "return 2")
        ).findings
        == []
    )
    monkeypatch.setattr(recommended, "load_policy", new_policy)
    second = make_gate(project, ("bandit",))
    assert (
        second.adapters[0].cache_key("pkg/mod.py") != key_old
    ), "the version and the rules are part of the key"
    verdict = second.check("pkg/mod.py", LEGACY, LEGACY.replace("return 1", "return 2"))
    assert (
        verdict.blocked == ""
    ), "the assert that was there before is not new under the new rule"
    assert verdict.legacy == 1


def test_the_policy_names_its_version() -> None:
    assert recommended.policy_version().isdigit()
    assert "policy_version" in recommended.load_policy()


# -- a batch: pylint sees the planned texts of all files ------------------------------------------------------------

MODULE_B = '"""B."""\n\n\ndef keep() -> int:\n    """Keep."""\n    return 1\n'
MODULE_B_NEW = MODULE_B + '\n\ndef drop_x() -> int:\n    """Drop."""\n    return 2\n'
MODULE_A = '"""A."""\n'
MODULE_A_NEW = '"""A."""\n\nfrom pkg.b import drop_x\n\n\ndef use() -> int:\n    """Use."""\n    return drop_x()\n'


@NEEDS_CHAIN
def test_a_batch_that_adds_a_name_and_imports_it_is_not_refused_by_pylint(
    project: Path,
) -> None:
    (project / "pkg" / "b.py").write_text(MODULE_B, encoding="utf-8")
    (project / "pkg" / "a.py").write_text(MODULE_A, encoding="utf-8")
    gate = make_gate(project, ("pylint",))
    changes = {
        "pkg/b.py": (MODULE_B, MODULE_B_NEW),
        "pkg/a.py": (MODULE_A, MODULE_A_NEW),
    }
    result = gate.check_batch(changes)
    assert result.blocked == "", result.blocked
    alone = make_gate(project, ("pylint",)).check("pkg/a.py", MODULE_A, MODULE_A_NEW)
    assert (
        "E0611" in alone.blocked
    ), "without the planned text of b the import is wrong (the gate is right to refuse it alone)"


# -- the magnitude and the serious findings -------------------------------------------------------------------------

SERIOUS = (
    '"""Serious."""\n\nimport hashlib\nimport subprocess  # nosec B404 - the test needs it\n\n\n'
    'def run(command: str) -> int:\n    """Run."""\n    subprocess.run(command, shell=True, check=False)  # nosec B602 - removed below\n    return 1\n'
)


@NEEDS_CHAIN
def test_the_magnitude_is_estimated_from_a_sample_and_serious_findings_are_named(
    project: Path,
) -> None:
    for number in range(12):
        (project / "pkg" / f"m{number}.py").write_text(LEGACY, encoding="utf-8")
    (project / "pkg" / "weak.py").write_text(
        '"""Weak."""\n\nimport hashlib\n\n\ndef digest(data: bytes) -> str:\n    """Digest."""\n    return hashlib.md5(data).hexdigest()\n',
        encoding="utf-8",
    )
    gate = make_gate(project, ("bandit", "ast_check"))
    found = baseline_report.measure(gate, sample=4)
    assert (found.files, found.sampled) == (15, 4)
    assert found.by_tool["bandit"] >= 1
    assert [(path, code) for path, _line, code, _text in found.high] == [
        ("pkg/weak.py", "B324")
    ]
    lines = "\n".join(found.lines())
    assert "estimate from 4 of 15 files" in lines
    assert "pkg/weak.py:8 B324" in lines
    assert "never block" in lines


def test_the_sample_is_spread_over_the_files_and_the_same_every_time() -> None:
    files = [f"f{number:02d}.py" for number in range(20)]
    first = baseline_report.sample_files(files, 4)
    assert first == ["f00.py", "f05.py", "f10.py", "f15.py"]
    assert baseline_report.sample_files(files, 4) == first
    assert baseline_report.sample_files(files[:3], 4) == files[:3]


def test_a_project_summary_carries_the_existing_findings(project: Path) -> None:
    summary = profile_summary(project, {"profile": "recommended"})
    shown = summary.with_existing(
        [
            "Existing findings under the chain: about 12 (estimate from 4 of 15 files: bandit 1)."
        ]
    ).lines()
    assert any("estimate from 4 of 15 files" in line for line in shown)
    assert not any("estimate" in line for line in summary.lines())
