# Copyright 2026 The Fachwerk authors. Released under the MIT license.
"""The helpers of the language-server tools: places in installed packages, a position by regular expression or by definition, the files of installed packages."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from fachwerk_mcp.code import libs
from fachwerk_mcp.code.adapter_base import Finding
from fachwerk_mcp.code.index import analyse_source
from fachwerk_mcp.lsp import config as lsp_config
from fachwerk_mcp.lsp.hub import LspHub
from fachwerk_mcp.lsp.models import Location, Position, Range
from tests.lsp.support import make_client, small_limits

if TYPE_CHECKING:
    from pathlib import Path

HAVE_TY = lsp_config.bundled("ty") is not None


@pytest.fixture
def env(tmp_path: Path) -> tuple[Path, Path]:
    """Make an environment with a package `pkg` and return (the interpreter path, the site-packages folder)."""
    base = tmp_path / "env"
    site = base / "lib" / "python3.13" / "site-packages"
    (site / "pkg").mkdir(parents=True)
    (site / "pkg" / "__init__.py").write_text("raise SystemExit\n")
    (site / "pkg" / "api.py").write_text(
        'TIMEOUT = 5\n\n\ndef get(url: str) -> str:\n    """Get it."""\n    return url\n\n\nclass Session:\n    def send(self) -> None: ...\n\n    def close(self) -> None: ...\n'
    )
    (base / "bin").mkdir()
    return base / "bin" / "python", site


# -- labels ---------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("path", "label"),
    [
        ("/opt/env/lib/python3.13/site-packages/requests/api.py", "requests/api.py"),
        ("/x/basedpyright/typeshed-fallback/stdlib/os/__init__.pyi", "os/__init__.pyi"),
        (
            "/home/u/.cache/ty/vendored/typeshed/2e4d4dcf657f/stdlib/posixpath.pyi",
            "posixpath.pyi",
        ),
        (
            "/home/u/.cache/ty/vendored/typeshed/2e4d4dcf657f/stubs/six/six/__init__.pyi",
            "six/__init__.pyi",
        ),
        ("/usr/lib/python3.13/json/__init__.py", "json/__init__.py"),
        ("/opt/data/id_rsa", None),
        ("/opt/env/lib/python3.13/site-packages/x/key.pem", None),
        ("/home/u/project/src/app.py", None),
    ],
)
def test_library_paths_get_a_short_label_and_nothing_else_does(
    path: str, label: str | None
) -> None:
    assert libs.library_label(path) == label


def location(
    path: str, line: int = 3, column: int = 5, *, external: bool = True
) -> Location:
    place = Position(line, column)
    return Location(path, Range(place, place), external=external)


def test_only_external_places_in_installed_packages_are_listed() -> None:
    found = libs.outside_places(
        [
            location("/opt/env/lib/python3.13/site-packages/requests/api.py", 62, 5),
            location("/opt/data/id_rsa"),
            location("app.py", external=False),
            location(
                "/home/u/.cache/ty/vendored/typeshed/ab12/stdlib/os/__init__.pyi", 1, 1
            ),
        ]
    )
    assert [(label, line, col) for label, line, col, _path in found] == [
        ("requests/api.py", 62, 5),
        ("os/__init__.pyi", 1, 1),
    ]


def test_a_place_inside_the_project_is_never_a_library_place() -> None:
    inside = location("pkg/site-packages/x.py", external=False)
    assert not libs.outside_places([inside])


def test_a_line_of_a_library_file_is_read_and_nothing_else_is(
    env: tuple[Path, Path], tmp_path: Path
) -> None:
    _python, site = env
    assert (
        libs.library_line(str(site / "pkg" / "api.py"), 4)
        == "def get(url: str) -> str:"
    )
    assert libs.library_line(str(site / "pkg" / "api.py"), 99) == ""
    secret = tmp_path / "secret.py"
    secret.write_text("TOKEN = 1\n")
    assert (
        libs.library_line(str(secret), 1) == ""
    ), "a file outside installed packages is not read"
    assert libs.library_line(str(site / "missing.py"), 1) == ""


def test_the_places_are_text_with_the_line_of_the_file(env: tuple[Path, Path]) -> None:
    _python, site = env
    path = str(site / "pkg" / "api.py")
    rows = [("pkg/api.py", 4, 5, path), ("pkg/api.py", 1, 1, path)]
    assert (
        libs.places_text(rows)
        == "[library] pkg/api.py:4:5 def get(url: str) -> str:\n[library] pkg/api.py:1:1 TIMEOUT = 5"
    )
    assert libs.places_text(rows, shown=1).endswith("[1 more]")
    assert libs.places_text([]) == ""


# -- positions ---------------------------------------------------------------------------------------------


def test_a_regular_expression_needs_one_group_and_names_what_failed() -> None:
    text = "import os\nvalue = os.path.join('a')\n"
    assert libs.regex_spot(text, r"os\.path\.(join)") == (2, 16, "join", 1)
    with pytest.raises(ValueError, match="exactly one group"):
        libs.regex_spot(text, r"os\.path\.join")
    with pytest.raises(ValueError, match="does not match in line 1"):
        libs.regex_spot(text, r"(join)", line=1)
    with pytest.raises(ValueError, match="Invalid"):
        libs.regex_spot(text, r"(join")
    with pytest.raises(ValueError, match="no line 9"):
        libs.regex_spot(text, r"(join)", line=9)


def test_regex_spot_counts_the_matches_and_limits_to_a_line() -> None:
    text = "a = f(1)\nb = f(2)\n"
    assert libs.regex_spot(text, r"(f)\(") == (1, 4, "f", 2)
    assert libs.regex_spot(text, r"(f)\(", line=2) == (2, 4, "f", 1)


def test_the_definition_line_comes_after_the_decorators() -> None:
    rows = ["@property", "@cache", "def value(self):", "    return 1"]
    assert libs.name_line(rows, 1, 4, "value") == (3, 4)
    assert libs.name_line(["# value", "x = 1"], 1, 2, "value") == (
        1,
        0,
    ), "not found: the first line"


def test_the_position_is_in_the_middle_of_a_long_name_and_counts_from_one() -> None:
    assert libs.position_at(7, 4, "ab") == Position(7, 5), "a short name: its start"
    assert libs.position_at(7, 4, "value") == Position(7, 7), "a long name: its middle"
    assert libs.position_at(7, 0, "abc") == Position(7, 1)


# -- installed packages ---------------------------------------------------------------------------------


def test_modules_of_installed_packages_are_found_without_importing_them(
    env: tuple[Path, Path],
) -> None:
    python, site = env
    assert libs.site_dirs(str(python)) == [site]
    folders = libs.site_dirs(str(python))
    assert libs.module_file(folders, "pkg.api") == site / "pkg" / "api.py"
    assert libs.module_file(folders, "pkg") == site / "pkg" / "__init__.py"
    assert libs.module_file(folders, "pkg.missing") is None
    assert libs.module_file(folders, "../etc") is None
    assert libs.module_file(folders, "") is None
    assert libs.site_dirs("") == []


def test_a_module_found_through_a_link_that_leaves_the_folder_is_refused(
    env: tuple[Path, Path], tmp_path: Path
) -> None:
    _python, site = env
    outside = tmp_path / "outside.py"
    outside.write_text("SECRET = 1\n")
    (site / "linked.py").symlink_to(outside)
    assert libs.module_file([site], "linked") is None


def test_the_outline_of_an_installed_module_is_read_from_the_source(
    env: tuple[Path, Path],
) -> None:
    _python, site = env
    path = site / "pkg" / "api.py"
    text = libs.library_symbols(path, "pkg.api")
    assert text.startswith("[library] pkg/api.py (")
    assert "get" in text
    assert "Session" in text
    assert "send" in text
    only = libs.library_symbols(path, "pkg.api", "send")
    assert "send" in only
    assert "close" not in only
    assert libs.library_symbols(path, "pkg.api", "zzz") == "pkg.api: nothing found."


def test_a_library_file_that_is_too_large_or_missing_is_a_sentence(
    env: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _python, site = env
    monkeypatch.setattr(libs, "MAX_LIBRARY_BYTES", 10)
    assert "too large for an outline" in libs.library_symbols(
        site / "pkg" / "api.py", "pkg.api"
    )
    assert "cannot be read" in libs.library_symbols(tmp_path / "nothing.py", "nothing")


# -- severities and the grouped report -----------------------------------------------------------------


def test_severities_are_ranked_and_named() -> None:
    assert libs.known_severity("Warning") == "warning"
    assert libs.known_severity(" ERROR ") == "error"
    assert libs.known_severity("loud") == ""
    assert libs.severity_rank("warning") < libs.severity_rank("error")
    assert libs.severity_rank("hint") == libs.severity_rank("unknown") == 0


def test_the_counts_are_text() -> None:
    err = Finding(1, "E", "x", severity="error")
    warn = Finding(2, "W", "x", severity="warning")
    assert libs.count_text([err, err, warn]) == "2 errors, 1 warning"
    assert libs.count_text([err]) == "1 error"
    assert libs.count_text([warn, warn]) == "2 warnings"
    assert libs.count_text([]) == ""


SOURCE = "def a() -> int:\n    return 1\n\n\nclass B:\n    def m(self) -> int:\n        return undefined\n\n\nVALUE = 3\n"


def test_the_innermost_definition_around_a_line() -> None:
    symbols = analyse_source(SOURCE, "m.py")["symbols"]
    method = libs.innermost(symbols, 7)
    function = libs.innermost(symbols, 2)
    assert method is not None
    assert function is not None
    assert method["q"] == "B.m"
    assert function["q"] == "a"
    assert libs.innermost(symbols, 10) is None


def test_findings_are_grouped_by_the_definition_that_holds_them() -> None:
    symbols = analyse_source(SOURCE, "m.py")["symbols"]
    found = [
        Finding(7, "F821", "Undefined name `undefined`", "name", 16, "ruff"),
        Finding(2, "E1", "bad", "lint", 5, "ruff", "warning"),
        Finding(10, "E2", "bad value", "lint", 0, "ruff", "warning"),
    ]
    lines = libs.group_report("m.py", SOURCE, found, symbols, limit=10, tool="check")
    assert "a (lines 1-2): 1 warning" in lines
    assert "B.m (lines 6-7): 1 error" in lines
    assert "(module level) (outside of definitions): 1 warning" in lines
    assert lines.index("a (lines 1-2): 1 warning") < lines.index(
        "B.m (lines 6-7): 1 error"
    ), "by line"
    assert any(line.startswith("- m.py:7:16 ruff F821 [error]") for line in lines)


def test_a_cap_counts_the_rest_by_definition() -> None:
    symbols = analyse_source(SOURCE, "m.py")["symbols"]
    found = [Finding(n, "E", "x", "lint", 0, "ruff", "warning") for n in (2, 7, 7, 10)]
    lines = libs.group_report("m.py", SOURCE, found, symbols, limit=1, tool="find")
    assert lines[-1].startswith("(+3 more findings in: B.m (2x), (module level) (1x);")
    assert "`find` with all_findings=true shows all" in lines[-1]


# -- the state of a server -------------------------------------------------------------------------------


def test_the_state_of_a_server_that_never_started_and_of_one_that_runs(
    tmp_path: Path,
) -> None:
    root = tmp_path / "p"
    root.mkdir()
    (root / "a.py").write_text("x = 1\n")
    client = make_client(root, limits=small_limits())
    try:
        assert libs.server_state(client).startswith("not running, last used ")
        with client.session():
            pass
        state = libs.server_state(client)
        assert state.startswith("running (PID ")
        assert "open documents" in state
    finally:
        client.close()
    assert libs.server_state(client).startswith("not running")


def test_the_state_of_a_server_that_was_switched_off(tmp_path: Path) -> None:
    root = tmp_path / "p"
    root.mkdir()
    client = make_client(root, limits=small_limits())
    client.degraded = True
    client.degraded_reason = "boom: it crashed twice"
    state = libs.server_state(client)
    assert state.startswith("switched off (boom: it crashed twice)")


# -- places in installed packages from the real ty ---------------------------------------------------------


@pytest.mark.skipif(
    not HAVE_TY, reason="ty is not installed next to the interpreter or on PATH"
)
def test_the_places_ty_gives_for_the_standard_library_are_recognized(
    tmp_path: Path,
) -> None:
    root = tmp_path / "project"
    root.mkdir()
    (root / "t.py").write_text("import os\nx = os.path.join('a')\n")
    with LspHub(
        limits=small_limits(
            request=30.0, start=30.0, diagnostic=30.0, registration=15.0
        ),
        python_for=lambda _root: "",
        tick_seconds=3600,
    ) as hub:
        answer = hub.operations(root.resolve(), "types").definition(
            "t.py", 2, 13, include_external=True
        )
    rows = libs.outside_places(answer.value)
    assert rows, "the definition of os.path.join lies in the unpacked typeshed of ty"
    # the stub of ty's typeshed or the module of the standard library on disk, whichever the language server names first
    assert rows[0][0].endswith(
        ("posixpath.pyi", "ntpath.pyi", "posixpath.py", "ntpath.py"),
    )
    assert libs.places_text(rows).startswith("[library] ")
