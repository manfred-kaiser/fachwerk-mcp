# Copyright 2026 Manfred Kaiser. Released under the MIT license.
"""The local call log: one line per call, never contents, never tokens, mode 0600, rotated, never breaks a call."""

from __future__ import annotations

import json
import stat
import sys
from typing import TYPE_CHECKING

import pytest

from fachwerk_mcp.calls import log

if TYPE_CHECKING:
    from pathlib import Path

LEAK = "fwk_s3cr3t-T0KEN-abcdef0123456789"


@pytest.fixture(autouse=True)
def _no_override(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(log.ENV, raising=False)


def lines(state: Path) -> list[dict[str, object]]:
    return list(log.read_records(state / log.FILE_NAME))


def test_every_call_leaves_one_line_without_contents(tmp_path: Path) -> None:
    root = tmp_path / "geheimprojekt"
    log.record(
        "code_project_overview",
        log.Outcome(kind="ok", seconds=0.12),
        state_dir=tmp_path,
        root=root,
    )
    log.record(
        "code_replace_symbol",
        log.Outcome(
            kind="refused",
            seconds=1.5,
            waited=0.25,
            message="The result is not valid Python (def slugify_title(x:\n  PRIVATE_SOURCE)",
            args_chars=120,
            result_chars=40,
        ),
        state_dir=tmp_path,
        root=root,
    )
    rows = lines(tmp_path)
    assert [row["tool"] for row in rows] == [
        "code_project_overview",
        "code_replace_symbol",
    ]
    assert [row["ok"] for row in rows] == [True, False]
    assert rows[1]["reason"] == "syntax"
    assert rows[1]["kind"] == "refused"
    assert rows[1]["wait"] == 0.25
    assert (rows[1]["args"], rows[1]["out"]) == (120, 40)
    raw = (tmp_path / log.FILE_NAME).read_text(encoding="utf-8")
    for secret in ("PRIVATE_SOURCE", "slugify_title", "geheimprojekt", str(tmp_path)):
        assert secret not in raw


def test_the_log_never_contains_a_token_or_a_path(tmp_path: Path) -> None:
    message = (
        f"Authorization: Bearer {LEAK} for /home/someone/project/a.py is not allowed"
    )
    log.record(
        f"tool {LEAK}\n/etc/passwd",
        log.Outcome(kind="error", seconds=0.1, message=message),
        state_dir=tmp_path,
        root=f"/home/someone/{LEAK}",
    )
    raw = (tmp_path / log.FILE_NAME).read_text(encoding="utf-8")
    assert LEAK not in raw
    assert "/home/someone" not in raw
    assert "/etc/passwd" not in raw
    assert "Bearer" not in raw
    (row,) = lines(tmp_path)
    assert row["reason"] == "no_permission"
    assert set(row) == {
        "t",
        "tool",
        "root",
        "kind",
        "ok",
        "sec",
        "wait",
        "reason",
        "args",
        "out",
    }
    assert row["tool"] == "unknown"


def test_only_the_shape_of_a_tool_name_is_logged() -> None:
    assert log.safe_tool_name("code_grep") == "code_grep"
    assert log.safe_tool_name('a b/c"d\n') == "unknown"
    assert log.safe_tool_name(LEAK) == "unknown"
    assert log.safe_tool_name("x" * 500) == "unknown"
    assert log.safe_tool_name("") == "unknown"


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX file modes")
def test_the_file_has_mode_0600_also_when_it_existed_wider(tmp_path: Path) -> None:
    path = tmp_path / log.FILE_NAME
    path.write_text("", encoding="utf-8")
    path.chmod(0o644)
    log.record(
        "code_grep",
        log.Outcome(kind="ok", seconds=0.1),
        state_dir=tmp_path,
        root=tmp_path,
    )
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert stat.S_IMODE(tmp_path.stat().st_mode) != 0  # the directory exists


def test_a_new_state_directory_is_created_private(tmp_path: Path) -> None:
    state = tmp_path / "a" / "b"
    log.record(
        "code_grep", log.Outcome(kind="ok", seconds=0.1), state_dir=state, root=tmp_path
    )
    assert stat.S_IMODE(state.stat().st_mode) == 0o700
    assert len(lines(state)) == 1


def test_an_unknown_kind_counts_as_an_error(tmp_path: Path) -> None:
    log.record(
        "code_grep",
        log.Outcome(kind="weird", seconds=0),
        state_dir=tmp_path,
        root=tmp_path,
    )
    (row,) = lines(tmp_path)
    assert (row["kind"], row["ok"]) == ("error", False)


def test_a_log_that_cannot_be_written_never_breaks_a_call(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    blocker = tmp_path / "file"
    blocker.write_text("x", encoding="utf-8")
    log.record(
        "code_grep",
        log.Outcome(kind="ok", seconds=0),
        state_dir=blocker / "sub",
        root=tmp_path,
    )
    monkeypatch.setenv(log.ENV, str(blocker / "x" / "calls.jsonl"))
    log.record(
        "code_grep",
        log.Outcome(kind="ok", seconds=0),
        state_dir=tmp_path,
        root=tmp_path,
    )


def test_a_symlink_as_log_file_is_not_followed(tmp_path: Path) -> None:
    target = tmp_path / "target.txt"
    target.write_text("keep", encoding="utf-8")
    (tmp_path / log.FILE_NAME).symlink_to(target)
    log.record(
        "code_grep",
        log.Outcome(kind="ok", seconds=0),
        state_dir=tmp_path,
        root=tmp_path,
    )
    assert target.read_text(encoding="utf-8") == "keep"


def test_the_log_can_be_switched_off(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(log.ENV, "off")
    assert log.log_path(tmp_path) is None
    log.record(
        "code_grep",
        log.Outcome(kind="ok", seconds=0),
        state_dir=tmp_path,
        root=tmp_path,
    )
    assert not (tmp_path / log.FILE_NAME).exists()


def test_another_file_can_be_named(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    other = tmp_path / "elsewhere.jsonl"
    monkeypatch.setenv(log.ENV, str(other))
    log.record(
        "code_grep",
        log.Outcome(kind="ok", seconds=0),
        state_dir=tmp_path,
        root=tmp_path,
    )
    assert len(list(log.read_records(other))) == 1
    assert not (tmp_path / log.FILE_NAME).exists()


def test_the_log_is_rotated(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(log, "MAX_BYTES", 300)
    for _ in range(8):
        log.record(
            "code_grep",
            log.Outcome(kind="ok", seconds=0.1),
            state_dir=tmp_path,
            root=tmp_path,
        )
    path = tmp_path / log.FILE_NAME
    assert path.with_name(path.name + ".1").exists()
    assert path.stat().st_size < 600


@pytest.mark.parametrize(
    ("message", "code"),
    [
        ("The result is not valid Python (line 3).", "syntax"),
        ("a.py changed since you read it", "stale_file"),
        ("Path is outside the project", "outside_root"),
        ("The call timed out", "abandoned"),
        ("Project is still running another call", "busy"),
        ("Symbol not found: x", "not_found"),
        ("The name is ambiguous", "ambiguous"),
        ("ruff found problems", "gate_lint"),
        ("mypy found problems", "gate_types"),
        ("The language server did not answer", "language_server"),
        ("The change would also alter code outside of what was meant: f.", "structure"),
        ("The change would also change code outside what was meant: f.", "structure"),
        ("f is still used in 2 places; nothing was deleted.", "still_used"),
        ("old_string does not occur in A.f. Nothing was written.", "no_match"),
        ("old_string occurs 3 times in A.f.", "no_match"),
        ("The pattern matches nowhere in f.", "no_match"),
        ('new_source contains a placeholder comment ("...").', "placeholder"),
        ("new_source contains g, but f is to be replaced: use add_code.", "wrong_name"),
        ("The changes concern 31 files, at most 30 per call.", "too_many"),
        ("completely unknown", "other"),
    ],
)
def test_reason_codes(message: str, code: str) -> None:
    assert log.classify(message) == code


def test_damaged_lines_are_skipped(tmp_path: Path) -> None:
    path = tmp_path / "x.jsonl"
    path.write_text('{"tool":"a"}\nnot json\n[1]\n{"tool":"b"}\n', encoding="utf-8")
    assert [row["tool"] for row in log.read_records(path)] == ["a", "b"]
    assert not list(log.read_records(tmp_path / "missing"))


def test_the_summary_has_a_table_and_the_reasons(tmp_path: Path) -> None:
    for seconds in (0.1, 0.2, 0.3):
        log.record(
            "code_grep",
            log.Outcome(kind="ok", seconds=seconds),
            state_dir=tmp_path,
            root=tmp_path,
        )
    log.record(
        "code_replace_symbol",
        log.Outcome(
            kind="refused", seconds=1.5, waited=2.0, message="not valid Python"
        ),
        state_dir=tmp_path,
        root=tmp_path,
    )
    text = log.summarize(lines(tmp_path))
    assert "4 calls, 3 without error" in text
    assert "code_grep" in text
    assert "refused" in text
    assert "syntax" in text
    assert log.summarize([]) == "No calls in the log."


def test_every_line_is_compact_json(tmp_path: Path) -> None:
    log.record(
        "code_grep",
        log.Outcome(kind="ok", seconds=0.5),
        state_dir=tmp_path,
        root=tmp_path,
    )
    raw = (tmp_path / log.FILE_NAME).read_text(encoding="utf-8")
    assert raw.endswith("\n")
    assert json.loads(raw)["sec"] == 0.5


def test_the_steps_of_a_call_are_logged_by_name_and_seconds_only(
    tmp_path: Path,
) -> None:
    log.record(
        "code_replace_in_symbol",
        log.Outcome(
            kind="ok",
            seconds=21.0,
            steps={"pylint": 6.8, "old pylint": 6.7, "rest": 1.0, LEAK: 9.0},
        ),
        state_dir=tmp_path,
        root=tmp_path,
    )
    row = lines(tmp_path)[0]
    assert row["steps"] == {"pylint": 6.8, "old pylint": 6.7, "rest": 1.0}
    assert LEAK not in (tmp_path / log.FILE_NAME).read_text(encoding="utf-8")


def test_a_call_without_steps_has_no_steps_field(tmp_path: Path) -> None:
    log.record(
        "code_grep",
        log.Outcome(kind="ok", seconds=1.0),
        state_dir=tmp_path,
        root=tmp_path,
    )
    assert "steps" not in lines(tmp_path)[0]


def test_slow_calls_name_the_three_longest_steps() -> None:
    rows: list[dict[str, object]] = [
        {
            "t": "2026-12-03T10:00:00+0100",
            "tool": "code_replace_in_symbol",
            "sec": 21.0,
            "wait": 0.0,
            "kind": "ok",
            "steps": {"pylint": 6.8, "old pylint": 6.7, "black": 2.0, "rest": 1.0},
        },
        {"t": "x", "tool": "code_grep", "sec": 9.0, "wait": 0.0, "kind": "ok"},
    ]
    text = log.slow_calls(rows)
    assert "mostly: pylint 6.8 s, old pylint 6.7 s, black 2.0 s" in text
    assert text.count("mostly:") == 1
