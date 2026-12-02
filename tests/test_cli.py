# Copyright 2026 The Fachwerk authors. Released under the MIT license.
"""The command line entry point."""

from __future__ import annotations

import json
import tomllib
from typing import TYPE_CHECKING

import pytest

from fachwerk_mcp import __version__
from fachwerk_mcp.calls import log as call_log
from fachwerk_mcp.cli import build_parser, main, prepare_serve
from fachwerk_mcp.code.baseline import Baseline, ResultCache
from fachwerk_mcp.settings import SettingsError
from fachwerk_mcp.storage.dirs import Dirs

if TYPE_CHECKING:
    import argparse
    from pathlib import Path


@pytest.fixture(autouse=True)
def _sandbox(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    for name in ("CONFIG", "STATE", "CACHE"):
        monkeypatch.setenv(f"XDG_{name}_HOME", str(tmp_path / name.lower()))


def test_version_flag_prints_the_version(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as stop:
        main(["--version"])
    assert stop.value.code == 0
    assert capsys.readouterr().out.strip() == f"fachwerk-mcp {__version__}"


def test_no_arguments_prints_help(capsys: pytest.CaptureFixture[str]) -> None:
    assert main([]) == 0
    assert "stdio" in capsys.readouterr().out


def test_token_lifecycle(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["token", "create", "laptop", "--level", "write"]) == 0
    token = capsys.readouterr().out.strip()
    assert len(token) >= 40
    assert main(["token", "list"]) == 0
    assert capsys.readouterr().out.strip() == "laptop\twrite"
    assert main(["token", "revoke", "laptop"]) == 0
    assert main(["token", "revoke", "laptop"]) == 1


def _serve_args(*extra: str) -> argparse.Namespace:
    return build_parser().parse_args(["serve", *extra])


def test_serve_creates_the_first_token_and_serves_the_current_directory(
    dirs: Dirs, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.chdir(tmp_path)
    settings, store, created = prepare_serve(dirs, _serve_args())
    assert settings.roots == (tmp_path.resolve(),)
    assert created is not None
    assert store.lookup(created) is not None
    assert store.names() == [("default", "run")]
    # A second start keeps the token and does not print another one.
    assert prepare_serve(dirs, _serve_args())[2] is None


def test_serve_refuses_a_public_bind_without_allowed_hosts(
    dirs: Dirs, tmp_path: Path
) -> None:
    with pytest.raises(SettingsError, match="allowed_hosts"):
        prepare_serve(dirs, _serve_args("--root", str(tmp_path), "--host", "0.0.0.0"))


@pytest.mark.parametrize("client", ["claude-code", "codex", "cursor", "vscode", "zed"])
@pytest.mark.parametrize("level", ["run", "read"])
def test_print_config_for_every_client(
    client: str, level: str, capsys: pytest.CaptureFixture[str]
) -> None:
    argv = ["print-config", client, "--level", level]
    assert main(argv) == 0
    captured = capsys.readouterr()
    out = captured.out
    assert "fachwerk-mcp" in out
    assert captured.err.strip()  # where the entry goes
    if client == "codex":
        assert tomllib.loads(out)["mcp_servers"]["fachwerk"]["command"] == "uvx"
    elif client != "claude-code":
        json.loads(out)
    assert ("--level" in out) == (level != "run")


def test_broken_configuration_is_reported_not_raised(
    capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    config = tmp_path / "config" / "fachwerk-mcp" / "config.toml"
    config.parent.mkdir(parents=True)
    config.write_text("nonsense = 1\n")
    assert main(["serve", "--root", str(tmp_path)]) == 2
    assert "nonsense" in capsys.readouterr().err


# -- fachwerk-mcp calls ---------------------------------------------------------------------------------------------------


def _write_calls(tmp_path: Path) -> Path:
    state = tmp_path / "state" / "fachwerk-mcp"
    for tool, kind, seconds, arguments in [
        ("code_read_file", "ok", 0.1, {"path": "a.py"}),
        ("code_read_file", "ok", 0.2, {"path": "a.py"}),
        ("code_read_file", "ok", 0.1, {"path": "a.py"}),
        ("code_run_tests", "ok", 9.5, {}),
        ("code_replace_symbol", "refused", 0.0, {"name": "x"}),
    ]:
        call_log.record(
            tool,
            call_log.Outcome(
                kind,
                seconds,
                message="syntax error" if kind == "refused" else "",
                args_key=call_log.args_digest(arguments),
            ),
            state_dir=state,
            root=tmp_path,
        )
    return state


def test_calls_reports_counts_refusals_slow_calls_and_repeated_reads(
    capsys: pytest.CaptureFixture[str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv(call_log.ENV, raising=False)
    _write_calls(tmp_path)
    assert main(["calls"]) == 0
    out = capsys.readouterr().out
    assert "5 calls, 4 without error" in out
    assert "code_read_file" in out
    assert "refused" in out
    assert "Slow calls" in out
    assert "code_run_tests" in out
    assert "Repeated reads" in out
    assert "3x" in out
    assert "a.py" not in out  # the arguments are never in the log


def test_calls_can_narrow_by_tool_and_threshold(
    capsys: pytest.CaptureFixture[str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv(call_log.ENV, raising=False)
    _write_calls(tmp_path)
    assert main(["calls", "--tool", "code_run_tests", "--slow", "20"]) == 0
    out = capsys.readouterr().out
    assert "1 calls, 1 without error" in out
    assert "Slow calls" not in out


def test_calls_since_a_day_in_the_future_finds_nothing(
    capsys: pytest.CaptureFixture[str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv(call_log.ENV, raising=False)
    _write_calls(tmp_path)
    assert main(["calls", "--since", "2999-01-01"]) == 0
    assert "No calls in the log." in capsys.readouterr().out


def test_calls_without_a_log_says_so(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv(call_log.ENV, raising=False)
    assert main(["calls"]) == 1
    assert "no call log" in capsys.readouterr().err


def test_calls_rejects_a_wrong_date(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["calls", "--since", "yesterday"]) == 2
    assert "needs a date" in capsys.readouterr().err


def test_calls_reads_a_named_file(
    capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    named = tmp_path / "elsewhere.jsonl"
    named.write_text('{"tool":"code_grep","ok":true,"kind":"ok","sec":0.1}\nbroken\n')
    assert main(["calls", "--file", str(named)]) == 0
    assert "1 calls, 1 without error" in capsys.readouterr().out


def test_baseline_clear_removes_the_cached_results_and_snapshots(
    capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    project = tmp_path / "project"
    project.mkdir()
    folder = Dirs.from_environment(
        {"XDG_CACHE_HOME": str(tmp_path / "cache")}
    ).project_cache(project)
    ResultCache(folder).put(("k",), [])
    Baseline(project, folder).touch("a.py", "x = 1\n")
    assert main(["baseline", "clear", "--project", str(project)]) == 0
    assert "baseline cleared: 2 files removed" in capsys.readouterr().out
    assert ResultCache(folder).get(("k",)) is None
    assert main(["baseline", "clear"]) == 0
    assert "0 files removed" in capsys.readouterr().out
