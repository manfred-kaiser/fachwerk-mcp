# Copyright 2026 The Fachwerk authors. Released under the MIT license.
"""The language-server tools against the scripted fake server: places by line, by name and by pattern, non-ASCII positions, findings, and what is said when the server is unavailable or switched off."""

# pylint: disable=protected-access  # one test looks at the list of places a tool builds

from __future__ import annotations

import inspect
from typing import TYPE_CHECKING

import pytest

from fachwerk_mcp.code.libs import MAX_PLACES
from fachwerk_mcp.code.toolbox.constants import LSP_TOOLS
from fachwerk_mcp.code.toolbox.helpers import ToolError
from fachwerk_mcp.lsp.config import LspConfig
from fachwerk_mcp.lsp.models import Location, Position, Range
from tests.lsp.support import make_hub, wait_for
from tests.toolbox.support_lsp import LspBox, make_box

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator
    from pathlib import Path

    from fachwerk_mcp.lsp.hub import LspHub

MODEL = (
    "class Outer:\n"  # 1
    "    def inner(self):\n"  # 2
    "        return TARGET\n"  # 3
    "\n"
    "\n"
    "def second(value):\n"  # 6
    "    return value\n"  # 7
)
DECORATED = "import functools\n\n\n@functools.cache\ndef cached(x):\n    return x\n"
BAD = (
    "def first() -> None:\n"  # 1
    "    a = 1  # TYPE_ERROR\n"  # 2
    "\n"
    "\n"
    "class Holder:\n"  # 5
    "    def second(self) -> None:\n"  # 6
    "        b = 1  # WARN_ONLY\n"  # 7
)
# non-ASCII text before the names: ä, é, € (3 bytes) and 😀 (4 bytes, 2 UTF-16 units)
UNICODE = 'äb = "é€😀"; value = TARGET\nsecond = 1\n'
FILES = {
    "m.py": MODEL,
    "other.py": "a = 1\nb = 2\nc = Outer()\n",
    "found.py": "x = 1\n\n\n\nclass Foo:\n    pass\n",
    "deco.py": DECORATED,
    "bad.py": BAD,
    "u.py": UNICODE,
}


@pytest.fixture
def hubs() -> Iterator[list[LspHub]]:
    made: list[LspHub] = []
    yield made
    for hub in made:
        hub.close()


def build(
    root: Path,
    hubs: list[LspHub],
    files: dict[str, str] | None = None,
    **env: str,
) -> LspBox:
    hub = make_hub(**env)
    hubs.append(hub)
    return make_box(root, FILES if files is None else files, hub)


def fails(call: Callable[[], str]) -> str:
    with pytest.raises(ToolError) as raised:
        call()
    return str(raised.value)


# -- the surface
def test_the_tools_keep_their_names_and_parameters() -> None:
    expected = {
        "lsp_definition": ["path", "line", "symbol", "pattern"],
        "lsp_references": ["path", "line", "symbol", "limit"],
        "lsp_hover": ["path", "line", "symbol"],
        "lsp_symbols": ["path", "query", "module"],
        "lsp_diagnostics": [
            "path",
            "all_findings",
            "symbol",
            "min_severity",
            "references",
        ],
        "restart_language_server": ["name", "restart"],
    }
    assert set(expected) == set(LSP_TOOLS)
    for name, parameters in expected.items():
        method = getattr(LspBox, name)
        assert list(inspect.signature(method).parameters)[1:] == parameters
        assert (method.__doc__ or "").strip()


# -- navigation by line and name
def test_definition_references_hover_symbols_and_diagnostics(
    tmp_path: Path, hubs: list[LspHub]
) -> None:
    box = build(tmp_path, hubs)
    column = MODEL.split("\n")[2].index("TARGET") + 1
    assert box.lsp_definition("m.py", 3, "TARGET") == (f"m.py:3:{column} return TARGET")
    refs = box.lsp_references("m.py", 3, "TARGET")
    assert refs.splitlines() == ["m.py:1:1 class Outer:", "other.py:3:5 c = Outer()"]
    assert "passwd" not in refs  # places outside the project never come back
    assert "hosts" not in refs
    assert box.lsp_symbols("m.py") == "L1 Outer\n  L2 inner"
    assert box.lsp_diagnostics("m.py") == (
        "m.py: no errors or warnings from the language server."
    )


def test_a_place_in_a_package_is_not_shown_as_a_place_of_the_project(
    tmp_path: Path, hubs: list[LspHub]
) -> None:
    box = build(tmp_path, hubs)
    assert "etc/passwd" not in box.lsp_definition("m.py", 3, "TARGET")


def test_the_hover_text_comes_back(tmp_path: Path, hubs: list[LspHub]) -> None:
    box = build(tmp_path, hubs)
    # `TARGET` has six letters: the position is in its middle
    assert box.lsp_hover("m.py", 3, "TARGET") == "pos=2:" + str(
        MODEL.split("\n")[2].index("TARGET") + 3
    )


def test_a_name_instead_of_a_line_finds_the_definition_line(
    tmp_path: Path, hubs: list[LspHub]
) -> None:
    box = build(tmp_path, hubs)
    # def line 2, `inner` starts in column 8 (from 0), the position is two letters in
    assert box.lsp_hover(symbol="Outer.inner") == "pos=1:10"
    assert box.lsp_hover("m.py", symbol="second") == "pos=5:7"


def test_a_decorated_definition_is_asked_at_its_def_line(
    tmp_path: Path, hubs: list[LspHub]
) -> None:
    box = build(tmp_path, hubs)
    assert box.lsp_hover(symbol="deco.py:cached") == "pos=4:7"


def test_a_regular_expression_names_the_place(
    tmp_path: Path, hubs: list[LspHub]
) -> None:
    box = build(tmp_path, hubs)
    column = MODEL.split("\n")[2].index("TARGET") + 1
    found = box.lsp_definition("m.py", pattern=r"return (TARGET)")
    assert found == f"m.py:3:{column} return TARGET"
    assert "one group" in fails(
        lambda: box.lsp_definition("m.py", pattern=r"return TARGET")
    )
    assert "path" in fails(lambda: box.lsp_definition(pattern=r"return (TARGET)"))
    assert "does not match" in fails(
        lambda: box.lsp_definition("m.py", pattern=r"(zzz)")
    )


def test_a_wrong_place_is_a_clear_error(tmp_path: Path, hubs: list[LspHub]) -> None:
    box = build(tmp_path, hubs)
    assert "`nowhere` is not on line 3" in fails(
        lambda: box.lsp_hover("m.py", 3, "nowhere")
    )
    assert "There is no line 9999" in fails(lambda: box.lsp_hover("m.py", 9999, "x"))
    assert "Give line" in fails(box.lsp_hover)
    assert "No definition named" in fails(lambda: box.lsp_hover(symbol="Nope"))


def test_the_tools_for_python_refuse_other_files(
    tmp_path: Path, hubs: list[LspHub]
) -> None:
    box = build(tmp_path, hubs, {"README.md": "# Title\n"})
    for call in (
        lambda: box.lsp_symbols("README.md"),
        lambda: box.lsp_diagnostics("README.md"),
        lambda: box.lsp_hover("README.md", 1, "Title"),
        lambda: box.lsp_definition("README.md", 1, "Title"),
    ):
        assert "understands only Python files" in fails(call)


def test_a_protected_file_is_not_asked_about(
    tmp_path: Path, hubs: list[LspHub]
) -> None:
    box = build(tmp_path, hubs, {"id_rsa_helper.py": "TOKEN = 1\n"})
    for call in (
        lambda: box.lsp_hover("id_rsa_helper.py", 1, "TOKEN"),
        lambda: box.lsp_diagnostics("id_rsa_helper.py"),
        lambda: box.lsp_symbols("id_rsa_helper.py"),
    ):
        assert "protected" in fails(call)


def test_the_lines_of_a_reference_do_not_touch_the_write_guard(
    tmp_path: Path, hubs: list[LspHub]
) -> None:
    box = build(tmp_path, hubs)
    assert "other.py" in box.lsp_references("m.py", 3, "TARGET")
    assert "other.py" not in box.files.hashes  # showing a line is not reading the file
    assert "m.py" in box.files.hashes


def test_a_long_list_of_places_is_counted_not_cut_silently(
    tmp_path: Path, hubs: list[LspHub]
) -> None:
    box = build(tmp_path, hubs)
    here = Range(Position(1, 1), Position(1, 2))
    places = [Location("m.py", here) for _ in range(MAX_PLACES + 5)]
    rows = box._place_lines(places)
    assert len(rows) == MAX_PLACES + 1
    assert rows[-1] == "[5 more]"


def test_references_take_a_limit_and_count_the_rest(
    tmp_path: Path, hubs: list[LspHub]
) -> None:
    box = build(tmp_path, hubs)
    here = Range(Position(1, 1), Position(1, 2))
    places = [Location("m.py", here) for _ in range(120)]
    assert len(box._place_lines(places, 100)) == 101
    assert box._place_lines(places, 100)[-1] == "[20 more]"
    assert box.lsp_references("m.py", 3, "TARGET", limit=1).splitlines() == [
        "m.py:1:1 class Outer:",
        "[1 more]",
    ]
    assert len(box.lsp_references("m.py", 3, "TARGET", limit=999).splitlines()) == 2


# -- positions with non-ASCII text
@pytest.mark.parametrize(
    ("encoding", "units"),
    [
        ("utf-8", lambda head: len(head.encode("utf-8"))),
        ("utf-16", lambda head: len(head.encode("utf-16-le")) // 2),
        ("", lambda head: len(head.encode("utf-16-le")) // 2),
    ],
)
def test_the_position_sent_follows_the_encoding_of_the_server(
    tmp_path: Path,
    hubs: list[LspHub],
    encoding: str,
    units: Callable[[str], int],
) -> None:
    box = build(tmp_path, hubs, FAKE_ENCODING=encoding)
    first_line = UNICODE.split("\n", maxsplit=1)[0]
    # `value` has five letters: two letters in
    head = first_line[: first_line.index("value") + 2]
    assert box.lsp_hover("u.py", 1, "value") == f"pos=0:{units(head)}"


@pytest.mark.parametrize("encoding", ["utf-8", "utf-16", ""])
def test_the_places_read_are_columns_of_characters(
    tmp_path: Path, hubs: list[LspHub], encoding: str
) -> None:
    box = build(tmp_path, hubs, FAKE_ENCODING=encoding)
    first_line = UNICODE.split("\n", maxsplit=1)[0]
    column = first_line.index("TARGET") + 1
    found = box.lsp_definition("u.py", 1, "value")
    assert found == f"u.py:1:{column} {first_line}"
    assert first_line[column - 1 : column + 5] == "TARGET"


def test_a_name_behind_non_ascii_text_is_found_by_pattern(
    tmp_path: Path, hubs: list[LspHub]
) -> None:
    box = build(tmp_path, hubs, FAKE_ENCODING="utf-8")
    first_line = UNICODE.split("\n", maxsplit=1)[0]
    column = first_line.index("TARGET") + 1
    found = box.lsp_definition("u.py", pattern=r"; (value)")
    assert found == f"u.py:1:{column} {first_line}"


# -- the symbols
def test_the_symbols_of_the_project_by_a_query(
    tmp_path: Path, hubs: list[LspHub]
) -> None:
    box = build(tmp_path, hubs)
    found = box.lsp_symbols(query="Foo")
    assert found == "found.py:4 Foo"  # the place outside the project is dropped


def test_the_symbols_of_an_installed_module_come_from_its_source(
    tmp_path: Path, hubs: list[LspHub]
) -> None:
    box = build(tmp_path, hubs)
    env = tmp_path / "env"
    site = env / "lib" / "python3.13" / "site-packages" / "pkg"
    site.mkdir(parents=True)
    (site / "api.py").write_text("def get(url):\n    return url\n", encoding="utf-8")
    (env / "bin").mkdir()
    box.python = str(env / "bin" / "python")
    text = box.lsp_symbols(module="pkg.api")
    assert text.startswith("[library] pkg/api.py")
    assert "get(url)" in text
    assert "is not installed" in box.lsp_symbols(module="pkg.missing")
    assert "is not installed" in box.lsp_symbols(module="../etc/passwd")


def test_a_second_call_for_the_same_text_needs_no_server(
    tmp_path: Path, hubs: list[LspHub]
) -> None:
    cache = tmp_path / "cache"
    project = tmp_path / "project"
    project.mkdir()
    first_hub = make_hub()
    hubs.append(first_hub)
    first = make_box(project, FILES, first_hub, cache_dir=cache)
    text = first.lsp_symbols("m.py")
    assert text == "L1 Outer\n  L2 inner"
    second_hub = make_hub()
    hubs.append(second_hub)
    second = make_box(project, {}, second_hub, cache_dir=cache)
    assert second.lsp_symbols("m.py") == text
    assert not second_hub.clients()  # the server was not even asked
    (project / "m.py").write_text(MODEL + "\n\nclass Extra:\n    pass\n", "utf-8")
    assert second.lsp_symbols("m.py") == text  # the fake always says the same
    assert second_hub.clients()  # another text is asked again


# -- findings
def test_findings_are_grouped_by_the_definition_that_holds_them(
    tmp_path: Path, hubs: list[LspHub]
) -> None:
    report = build(tmp_path, hubs).lsp_diagnostics("bad.py")
    assert "bad.py: 1 error, 1 warning" in report
    assert "first (lines 1-2): 1 error" in report
    assert "Holder.second (lines 6-7): 1 warning" in report
    assert "Fake problem" in report


def test_a_definition_or_a_range_of_lines_limits_the_report(
    tmp_path: Path, hubs: list[LspHub]
) -> None:
    box = build(tmp_path, hubs)
    only = box.lsp_diagnostics("bad.py", symbol="Holder.second")
    assert "Holder.second (" in only
    assert "first (" not in only
    lines = box.lsp_diagnostics("bad.py", symbol="1-3")
    assert "first (" in lines
    assert "Holder.second" not in lines
    assert "no errors or warnings" in box.lsp_diagnostics("bad.py", symbol="3-4")


def test_the_severity_is_chosen_and_checked(tmp_path: Path, hubs: list[LspHub]) -> None:
    box = build(tmp_path, hubs)
    errors = box.lsp_diagnostics("bad.py", min_severity="error")
    assert "first (" in errors
    assert "Holder.second" not in errors
    assert "error, warning, information or hint" in fails(
        lambda: box.lsp_diagnostics("bad.py", min_severity="loud")
    )
    assert "no findings from the language server (from error up)" in (
        box.lsp_diagnostics("m.py", min_severity="error")
    )


def test_findings_beyond_the_cap_are_counted(
    tmp_path: Path, hubs: list[LspHub]
) -> None:
    many = "".join(f"x{n} = 1  # TYPE_ERROR\n" for n in range(14))
    box = build(tmp_path, hubs, {"many.py": many})
    report = box.lsp_diagnostics("many.py")
    assert "+4 more findings" in report
    assert "+4 more" not in box.lsp_diagnostics("many.py", all_findings=True)


def test_the_uses_of_a_changed_definition_can_be_checked_too(
    tmp_path: Path, hubs: list[LspHub]
) -> None:
    files = {
        "lib.py": "def double(value):\n    return value * 2\n",
        "user.py": "from lib import double\n\nresult = double('x')  # TYPE_ERROR\nother = 1  # TYPE_ERROR\n",
        "id_rsa_helper.py": "from lib import double\nsecret = double(1)  # TYPE_ERROR\n",
    }
    box = build(tmp_path, hubs, files)
    report = box.lsp_diagnostics("lib.py", symbol="double", references=True)
    assert "user.py: 1 error at places with double" in report
    assert "result = double" in report
    assert "user.py:4" not in report  # the other error does not name `double`
    assert "id_rsa_helper" not in report  # protected files are not shown
    assert "user.py" not in box.files.hashes


# -- what is said when the server cannot answer
TOOLS_AND_ALTERNATIVES: list[tuple[str, Callable[[LspBox], str], str]] = [
    ("definition", lambda b: b.lsp_definition("m.py", 3, "TARGET"), "find_symbol"),
    ("references", lambda b: b.lsp_references("m.py", 3, "TARGET"), "find_references"),
    ("hover", lambda b: b.lsp_hover("m.py", 3, "TARGET"), "read_symbol"),
    ("symbols", lambda b: b.lsp_symbols("m.py"), "outline"),
    ("project symbols", lambda b: b.lsp_symbols(query="Foo"), "find_symbol"),
    ("diagnostics", lambda b: b.lsp_diagnostics("m.py"), "check"),
]


@pytest.mark.parametrize(
    ("call", "alternative"),
    [(item[1], item[2]) for item in TOOLS_AND_ALTERNATIVES],
    ids=[item[0] for item in TOOLS_AND_ALTERNATIVES],
)
def test_a_missing_server_is_said_plainly_and_a_tool_without_one_is_named(
    tmp_path: Path,
    hubs: list[LspHub],
    call: Callable[[LspBox], str],
    alternative: str,
) -> None:
    gone = LspConfig("ty", ("/nonexistent/ty",), role="types", source="bundled")
    hub = make_hub({"ty": gone})
    hubs.append(hub)
    text = call(make_box(tmp_path, FILES, hub))
    assert text.startswith("language-server checks unavailable: the program `ty`")
    assert alternative in text
    assert "no references" not in text.lower()
    assert "restart_language_server" not in text  # a restart cannot install a program


def test_without_a_hub_the_tools_say_so_instead_of_returning_nothing(
    tmp_path: Path,
) -> None:
    box = make_box(tmp_path, FILES, None)
    for call in (
        lambda: box.lsp_references("m.py", 3, "TARGET"),
        lambda: box.lsp_diagnostics("m.py"),
        box.restart_language_server,
    ):
        message = fails(call)
        assert message.startswith("language-server checks unavailable")
        assert "find_references" in message


def test_a_server_that_keeps_crashing_is_switched_off_and_a_restart_ends_it(
    tmp_path: Path, hubs: list[LspHub]
) -> None:
    files = {**FILES, "crash.py": "x = 1\n"}
    box = build(tmp_path, hubs, files, FAKE_CRASH_ON="crash.py")
    first = box.lsp_diagnostics("crash.py")
    assert first.startswith("language-server checks unavailable:")
    assert "check" in first
    # the server is started again once; its second crash switches the checks off
    assert wait_for(lambda: all(c.degraded for c in hubs[0].clients()))
    again = box.lsp_references("m.py", 3, "TARGET")
    assert again.startswith("language-server checks unavailable:")
    assert "find_references" in again
    assert "restart_language_server" in again
    state = box.restart_language_server("python", restart=False)
    assert "switched off" in state
    report = box.restart_language_server("python")
    assert "restarted. Before: switched off" in report
    assert "Now: running" in report
    assert "m.py:3:" in box.lsp_definition("m.py", 3, "TARGET")


def test_one_failed_request_is_reported_and_switches_nothing_off(
    tmp_path: Path, hubs: list[LspHub]
) -> None:
    box = build(tmp_path, hubs, FAKE_FAIL_ONCE="1")
    first = box.lsp_diagnostics("m.py")
    assert first.startswith("language-server checks unavailable:")
    assert "one failure" in first
    assert "restart_language_server" not in first  # nothing was switched off
    assert "no errors or warnings" in box.lsp_diagnostics("m.py")


# -- restart
def test_a_restart_shows_the_state_before_and_after(
    tmp_path: Path, hubs: list[LspHub]
) -> None:
    box = build(tmp_path, hubs)
    idle = box.restart_language_server(restart=False)
    assert idle.splitlines()[0].startswith("Language server ty: not running")
    assert idle.splitlines()[1].startswith("Language server ruff: not running")
    box.lsp_hover("m.py", 3, "TARGET")
    assert "running (PID" in box.restart_language_server("ty", restart=False)
    report = box.restart_language_server("python")
    assert report.startswith("Language server ty restarted. Before: running (PID")
    assert "Now: running (PID" in report
    assert "pos=2:" in box.lsp_hover("m.py", 3, "TARGET")


def test_all_servers_of_the_project_are_restarted_by_default(
    tmp_path: Path, hubs: list[LspHub]
) -> None:
    box = build(tmp_path, hubs)
    lines = box.restart_language_server().splitlines()
    assert [line.partition(" restarted")[0] for line in lines] == [
        "Language server ty",
        "Language server ruff",
    ]
    only = box.restart_language_server("ruff")
    assert only.startswith("Language server ruff restarted")
    assert "ty" not in only.partition(" restarted")[0]


def test_an_unknown_server_name_is_refused(tmp_path: Path, hubs: list[LspHub]) -> None:
    box = build(tmp_path, hubs)
    assert "name: all, types" in fails(lambda: box.restart_language_server("gopls"))


@pytest.mark.parametrize(
    ("name", "label"),
    [("types", "ty"), ("python", "ty"), ("lint", "ruff"), ("ruff", "ruff")],
)
def test_a_server_is_named_by_its_role_or_by_its_program(
    tmp_path: Path, hubs: list[LspHub], name: str, label: str
) -> None:
    box = build(tmp_path, hubs)
    answer = box.restart_language_server(name, restart=False)
    assert answer.startswith(f"Language server {label}:")
    assert len(answer.splitlines()) == 1


def test_a_restart_names_a_server_that_is_not_installed(
    tmp_path: Path, hubs: list[LspHub]
) -> None:
    gone = LspConfig("ty", ("/nonexistent/ty",), role="types", source="bundled")
    hub = make_hub({"ty": gone})
    hubs.append(hub)
    text = make_box(tmp_path, FILES, hub).restart_language_server("python")
    assert text.startswith("Language server ty: language-server checks unavailable:")
