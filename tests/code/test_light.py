# Copyright 2026 The Fachwerk authors. Released under the MIT license.
"""The profile `light`: syntax, a small fixed set of ruff rules, new findings only, the text is written as submitted, a change over several files is all or nothing."""

from __future__ import annotations

import json
import sys
from typing import TYPE_CHECKING

import pytest

from fachwerk_mcp.code import gate_verdict, light
from fachwerk_mcp.code.gate import CodeGate
from fachwerk_mcp.code.index import Index
from fachwerk_mcp.code.project_settings import GateSettings
from fachwerk_mcp.code.toolbox import FileAccess, Toolbox, ToolError
from tests.toolbox.support_writing import build_project, snapshot

if TYPE_CHECKING:
    from pathlib import Path

BROKEN = "def broken(value: int) -> bool:\n    return value is 1\n"
UNDEFINED = "def undefined() -> int:\n    return missing_name\n"
UNUSED_IMPORT = "import os\n\nVALUE = 1\n"


def covers(code: str) -> bool:
    """Tell whether the blocking rules of the profile include a rule (a rule list is a prefix list)."""
    return any(
        code.startswith(rule.strip()) for rule in light.UNIVERSAL_RULES.split(",")
    )


@pytest.fixture
def root(tmp_path: Path) -> Path:
    return build_project(tmp_path / "shop")


def make_toolbox(root: Path) -> Toolbox:
    """Return the whole toolbox over the project with the default gate (the profile light, no setting given)."""
    gate = CodeGate.from_config(root, None)
    index = Index(root)
    index.build()
    return Toolbox(FileAccess(root), index, gate, python=sys.executable)


@pytest.fixture
def box(root: Path) -> Toolbox:
    return make_toolbox(root)


def read(root: Path, rel: str) -> str:
    return (root / rel).read_text(encoding="utf-8")


def test_without_a_stored_choice_the_profile_is_light(box: Toolbox) -> None:
    assert not GateSettings.from_table({}).problems
    assert box.gate.settings.missing_tool == "block"


def test_the_constants_name_the_starting_rules() -> None:
    assert light.UNIVERSAL_RULES
    assert isinstance(light.ADVISORY_RULES, str)
    command = light.argv(light.Target((3, 9), light.SERVER_PYTHON))
    assert command[command.index("--target-version") + 1] == "py39"


def test_a_new_file_with_a_syntax_error_is_refused(box: Toolbox, root: Path) -> None:
    with pytest.raises(ToolError, match="not be valid Python"):
        box.write_file("pkg/new.py", "def f(:\n    pass\n")
    assert not (root / "pkg" / "new.py").exists()


@pytest.mark.skipif(not covers("F632"), reason="F632 is not in the set")
def test_a_blocking_finding_is_refused(box: Toolbox, root: Path) -> None:
    with pytest.raises(ToolError, match="F632") as caught:
        box.write_file("pkg/new.py", BROKEN)
    assert "value is 1" in str(caught.value)
    assert "Nothing was written" in str(caught.value)
    assert not (root / "pkg" / "new.py").exists()


@pytest.mark.skipif(covers("F401"), reason="F401 is in the set")
def test_an_unused_import_does_not_block_while_it_is_not_in_the_set(
    box: Toolbox, root: Path
) -> None:
    answer = box.write_file("pkg/new.py", UNUSED_IMPORT)
    assert "written" in answer
    assert read(root, "pkg/new.py") == UNUSED_IMPORT


def test_the_text_is_written_as_submitted_without_format_or_fixes(
    box: Toolbox, root: Path
) -> None:
    ugly = "import sys,os\nx=1\n\n\n\ndef f( a ):\n    return a\n"
    answer = box.write_file("pkg/ugly.py", ugly)
    assert read(root, "pkg/ugly.py") == ugly
    assert "formatted" not in answer
    assert "The gate changed your text" not in answer


def test_the_report_is_one_short_line(box: Toolbox) -> None:
    answer = box.write_file("pkg/clean.py", "VALUE = 1\n")
    assert (
        f"Checks: syntax ok; universal lint: 0 new findings (ruff {light.ruff_version()})"
        in answer
    )


@pytest.mark.skipif(not covers("F632"), reason="F632 is not in the set")
def test_an_old_finding_of_the_old_text_does_not_block(root: Path) -> None:
    old = BROKEN + "\n\nVALUE = 1\n"
    (root / "pkg" / "old.py").write_text(old, encoding="utf-8")
    box = make_toolbox(root)
    box.edit_file("pkg/old.py", "VALUE = 1", "VALUE = 2")
    assert "VALUE = 2" in read(root, "pkg/old.py")
    with pytest.raises(ToolError, match="F632"):
        box.edit_file(
            "pkg/old.py",
            "VALUE = 2",
            "VALUE = 2\n\n\ndef other(value: int) -> bool:\n    return value is 2\n",
        )
    assert "is 2" not in read(root, "pkg/old.py")


def test_an_intermediate_state_in_one_call_is_judged_at_the_end(
    box: Toolbox, root: Path
) -> None:
    changes = [
        {
            "tool": "write_file",
            "path": "pkg/user.py",
            "content": "from pkg.helper import helper\n\n\ndef use() -> int:\n    return helper()\n",
        },
        {
            "tool": "write_file",
            "path": "pkg/helper.py",
            "content": "def helper() -> int:\n    return 1\n",
        },
    ]
    box.apply_changes(json.dumps(changes))
    assert (root / "pkg" / "user.py").is_file()
    assert (root / "pkg" / "helper.py").is_file()


@pytest.mark.skipif(not covers("F632"), reason="F632 is not in the set")
def test_apply_changes_is_all_or_nothing_with_one_bad_change(
    box: Toolbox, root: Path
) -> None:
    before = snapshot(root)
    history = len(box.history)
    changes = [
        {"tool": "write_file", "path": "pkg/good.py", "content": "GOOD = 1\n"},
        {"tool": "write_file", "path": "pkg/bad.py", "content": BROKEN},
    ]
    with pytest.raises(ToolError, match="F632"):
        box.apply_changes(json.dumps(changes))
    assert snapshot(root) == before
    assert len(box.history) == history


@pytest.mark.skipif(not covers("F632"), reason="F632 is not in the set")
def test_replace_symbol_is_checked_and_a_bad_one_changes_nothing(
    box: Toolbox, root: Path
) -> None:
    before = snapshot(root)
    with pytest.raises(ToolError, match="F632"):
        box.replace_symbol(
            "pkg/services.py",
            "slugify_title",
            "def slugify_title(title: str) -> str:\n    return title is 1\n",
        )
    assert snapshot(root) == before


def test_rename_symbol_changes_all_files_and_undo_puts_them_back(
    box: Toolbox, root: Path
) -> None:
    before = snapshot(root)
    box.rename_symbol("slugify_title", "make_slug")
    assert "make_slug" in read(root, "pkg/services.py")
    assert "make_slug" in read(root, "pkg/views.py")
    assert "make_slug(" in read(root, "tests/test_services.py")
    assert "import slugify_title" not in read(root, "tests/test_services.py")
    box.undo_changes()
    assert snapshot(root) == before


def test_a_change_that_breaks_a_caller_elsewhere_is_not_checked(
    box: Toolbox, root: Path
) -> None:
    """The profile light does not look at the files that use a changed name (that is part of the strict chain)."""
    box.replace_symbol(
        "pkg/services.py",
        "slugify_title",
        "def slugify_title(title: str, separator: str) -> str:\n    return separator.join(title.split())\n",
    )
    assert "separator" in read(root, "pkg/services.py")


def test_new_syntax_and_new_builtins_are_not_reported(box: Toolbox, root: Path) -> None:
    text = "def f(value: object) -> str:\n    match value:\n        case int():\n            return 'int'\n        case _:\n            return 'other'\n\n\ntype Alias = int\n"
    box.write_file("pkg/modern.py", text)
    assert read(root, "pkg/modern.py") == text


def test_an_undefined_name_is_advice_and_does_not_block_a_single_write(
    box: Toolbox, root: Path
) -> None:
    """A name is often defined only in the next step: the write goes through and the answer carries the advice."""
    assert "F821" in light.ADVISORY_RULES
    assert not covers("F821")
    answer = box.write_file("pkg/new.py", UNDEFINED)
    assert (root / "pkg" / "new.py").read_text(encoding="utf-8") == UNDEFINED
    assert "Advice (ruff " in answer
    assert "F821" in answer
    assert "missing_name" in answer
    assert "universal lint: 0 new findings" in answer


def test_an_unused_import_is_advice(box: Toolbox) -> None:
    answer = box.write_file("pkg/new.py", UNUSED_IMPORT)
    assert "written" in answer
    assert "F401" in answer
    assert "Advice" in answer


def test_a_name_in_the_advisory_list_never_blocks(
    box: Toolbox, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(light, "ADVISORY_RULES", "F632")
    monkeypatch.setattr(light, "UNIVERSAL_RULES", "E9")
    assert "written" in box.write_file("pkg/new.py", BROKEN)


@pytest.mark.parametrize(
    ("command", "word"),
    [
        ([sys.executable, "-m", "ruff_is_not_there"], "not available"),
        (
            [sys.executable, "-c", "raise RuntimeError('boom inside ruff')"],
            "crashed",
        ),
        ([sys.executable, "-c", "print('no json')"], "not available"),
    ],
)
def test_a_ruff_that_cannot_run_blocks_the_write_with_the_reason(
    box: Toolbox,
    root: Path,
    monkeypatch: pytest.MonkeyPatch,
    command: list[str],
    word: str,
) -> None:
    monkeypatch.setattr(light, "argv", lambda _target, _rel="": command)
    before = snapshot(root)
    with pytest.raises(ToolError) as caught:
        box.write_file("pkg/new.py", "VALUE = 1\n")
    assert "Nothing was written" in str(caught.value)
    assert "ruff" in str(caught.value)
    assert word in str(caught.value)
    assert "NOT checked" in str(caught.value)
    assert snapshot(root) == before


def test_a_read_only_check_reports_a_ruff_that_cannot_run_without_blocking(
    box: Toolbox, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        light,
        "argv",
        lambda _target, _rel="": [sys.executable, "-m", "ruff_is_not_there"],
    )
    answer = box.check("pkg/services.py")
    assert "not run" in answer
    assert "NOT checked" in answer


@pytest.mark.skipif(not covers("F632"), reason="F632 is not in the set")
def test_the_read_only_check_lists_findings_of_an_existing_file(
    root: Path,
) -> None:
    (root / "pkg" / "old.py").write_text(BROKEN, encoding="utf-8")
    box = make_toolbox(root)
    answer = box.check("pkg/old.py")
    assert "F632" in answer


def test_the_description_names_the_rules_and_what_is_not_checked() -> None:
    text = "\n".join(light.describe())
    assert light.UNIVERSAL_RULES in text
    assert "not checked" in text
    assert "type checks" in text


def write_pyproject(root: Path, body: str) -> None:
    (root / "pyproject.toml").write_text(body, encoding="utf-8")


@pytest.mark.parametrize(
    ("spec", "expected"),
    [
        (">=3.9", "py39"),
        (">=3.9,<3.13", "py39"),
        (">=3.8, !=3.9.*", "py38"),
        (">3.9", "py310"),
        ("~=3.10", "py310"),
        ("==3.11.*", "py311"),
        (">=3.12.4", "py312"),
        (">=3.5", "py37"),
        (">=3.99", "py315"),
    ],
)
def test_the_target_is_the_lower_bound_of_requires_python(
    root: Path, spec: str, expected: str
) -> None:
    write_pyproject(root, f'[project]\nname = "x"\nrequires-python = "{spec}"\n')
    target = light.target_version(root)
    assert target.ruff == expected
    assert target.origin == light.REQUIRES_PYTHON


@pytest.mark.parametrize(
    "body",
    [
        '[project]\nname = "x"\n',
        '[project]\nname = "x"\nrequires-python = "<3.13"\n',
        '[project]\nname = "x"\nrequires-python = "garbage"\n',
        "not = [valid toml",
        "[project]\nrequires-python = 3\n",
    ],
)
def test_without_a_usable_lower_bound_the_target_is_the_python_of_the_server(
    root: Path, body: str
) -> None:
    write_pyproject(root, body)
    target = light.target_version(root)
    assert target.version == (sys.version_info.major, sys.version_info.minor)
    assert target.origin == light.SERVER_PYTHON


def test_without_a_pyproject_the_target_is_the_python_of_the_server(
    tmp_path: Path,
) -> None:
    assert light.target_version(tmp_path).origin == light.SERVER_PYTHON


MATCH = "def f(x: int) -> int:\n    match x:\n        case 1:\n            return 1\n    return 0\n"
ALIAS = "type Number = int\n"
STAR = "try:\n    pass\nexcept* ValueError:\n    pass\n"


@pytest.mark.parametrize(
    ("text", "spec", "blocks"),
    [
        (MATCH, ">=3.9", True),
        (MATCH, ">=3.10", False),
        (ALIAS, ">=3.11", True),
        (ALIAS, ">=3.12", False),
        (STAR, ">=3.10", True),
        (STAR, ">=3.11", False),
    ],
)
def test_syntax_newer_than_the_target_blocks_with_its_origin(
    root: Path, text: str, spec: str, *, blocks: bool
) -> None:
    write_pyproject(root, f'[project]\nname = "x"\nrequires-python = "{spec}"\n')
    result = light.check(root, "pkg/new.py", "", text)
    if blocks:
        assert [f.code for f in result.blocking] == ["invalid-syntax"]
        message = result.blocking[0].text
        assert "requires-python" in message
        assert f"Python {spec.lstrip('>=')}" in message
    else:
        assert not result.blocking


def test_syntax_newer_than_the_target_names_the_server_python_without_requires_python(
    root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    write_pyproject(root, '[project]\nname = "x"\nrequires-python = "<4"\n')
    monkeypatch.setattr(light, "server_python", lambda: (3, 9))
    result = light.check(root, "pkg/new.py", "", MATCH)
    assert [f.code for f in result.blocking] == ["invalid-syntax"]
    assert "Python of the server" in result.blocking[0].text
    assert "Python 3.9" in result.blocking[0].text
    monkeypatch.setattr(light, "server_python", lambda: (3, 12))
    assert not light.check(root, "pkg/new.py", "", MATCH).blocking


# --------------------------------------------------------------------------------------------------------------------------- security rules
INSECURE = {
    "S506": [
        "import yaml\n\n\ndef f(s: str) -> object:\n    return yaml.load(s)\n",
        "import yaml\n\n\ndef f(s: str) -> object:\n    return yaml.load(s, Loader=yaml.Loader)\n",
        "import yaml\n\n\ndef f(s: str) -> object:\n    return yaml.load(s, Loader=yaml.UnsafeLoader)\n",
    ],
    "S501": [
        "import requests\n\n\ndef f(u: str) -> object:\n    return requests.get(u, verify=False, timeout=5)\n",
        "import requests\n\n\ndef f(u: str) -> object:\n    return requests.post(u, data={}, verify=False, timeout=5)\n",
        "import httpx\n\n\ndef f(u: str) -> object:\n    return httpx.get(u, verify=False)\n",
    ],
    "S602": [
        "import subprocess\n\n\ndef f(n: str) -> None:\n    subprocess.run('ls ' + n, shell=True)\n",
        "import subprocess\n\n\ndef f(n: str) -> None:\n    subprocess.call(f'ls {n}', shell=True)\n",
        "import subprocess\n\n\ndef f(c: str) -> bytes:\n    return subprocess.check_output(c, shell=True)\n",
    ],
    "S605": [
        "import os\n\n\ndef f(n: str) -> None:\n    os.system('ls ' + n)\n",
        "import os\n\n\ndef f(n: str) -> None:\n    os.system(f'rm {n}')\n",
        "import os\n\n\ndef f(c: str) -> None:\n    os.popen(c)\n",
    ],
    "S307": [
        "def f(s: str) -> object:\n    return eval(s)\n",
        "def f(s: str) -> object:\n    return eval('1 + ' + s)\n",
        "def f(s: str, g: dict) -> object:\n    return eval(compile(s, 'x', 'eval'), g)\n",
    ],
    "S102": [
        "def f(s: str) -> None:\n    exec(s)\n",
        "def f(s: str, g: dict) -> None:\n    exec(s, g)\n",
        "def f(s: str) -> None:\n    exec(compile(s, 'x', 'exec'))\n",
    ],
    "S301": [
        "import pickle\n\n\ndef f(b: bytes) -> object:\n    return pickle.loads(b)\n",
        "import pickle\n\n\ndef f(fh: object) -> object:\n    return pickle.load(fh)\n",
        "import pickle as p\n\n\ndef f(b: bytes) -> object:\n    return p.loads(b)\n",
    ],
    "S306": [
        "import tempfile\n\n\ndef f() -> str:\n    return tempfile.mktemp()\n",
        "from tempfile import mktemp\n\n\ndef f() -> str:\n    return mktemp(suffix='.txt')\n",
        "import tempfile\n\n\ndef f() -> str:\n    return tempfile.mktemp(dir='/var/tmp')\n",
    ],
    "S701": [
        "import jinja2\n\nenv = jinja2.Environment(autoescape=False)\n",
        "from jinja2 import Environment\n\nenv = Environment(loader=None, autoescape=False)\n",
        "import jinja2\n\nenv = jinja2.Environment(loader=jinja2.FileSystemLoader('t'))\n",
    ],
    "S314": [
        "import xml.etree.ElementTree as ET\n\n\ndef f(s: str) -> object:\n    return ET.fromstring(s)\n",
        "from xml.etree import ElementTree\n\n\ndef f(p: str) -> object:\n    return ElementTree.parse(p)\n",
        "import xml.etree.ElementTree as ET\n\n\ndef f(s: str) -> object:\n    return ET.XMLParser()\n",
    ],
}

HARMLESS = [
    "import yaml\n\n\ndef f(s: str) -> object:\n    return yaml.safe_load(s)\n",
    "import yaml\n\n\ndef f(s: str) -> object:\n    return yaml.load(s, Loader=yaml.SafeLoader)\n",
    "import requests\n\n\ndef f(u: str) -> object:\n    return requests.get(u, timeout=5)\n",
    "import requests\n\n\ndef f(u: str, v: str) -> object:\n    return requests.get(u, verify=v, timeout=5)\n",
    "import subprocess\n\n\ndef f(n: str) -> None:\n    subprocess.run(['ls', n], check=True)\n",
    "import subprocess\n\n\ndef f() -> None:\n    subprocess.run(['ls', '-l'], check=True)\n",
    "import subprocess\n\n\ndef f() -> None:\n    subprocess.run('git log', shell=True, check=True)\n",
    "import os\n\n\ndef f() -> None:\n    os.system('clear')\n",
    "import ast\n\n\ndef f(s: str) -> object:\n    return ast.literal_eval(s)\n",
    "import json\n\n\ndef f(b: str) -> object:\n    return json.loads(b)\n",
    "import tempfile\n\n\ndef f() -> object:\n    return tempfile.mkstemp()\n",
    "import jinja2\n\nenv = jinja2.Environment(autoescape=True)\n",
    "from jinja2 import Environment, select_autoescape\n\nenv = Environment(autoescape=select_autoescape())\n",
    "import secrets\n\n\ndef f() -> str:\n    return secrets.token_hex(16)\n",
    "import defusedxml.ElementTree as ET\n\n\ndef f(s: str) -> object:\n    return ET.fromstring(s)\n",
    "import xml.etree.ElementTree as ET\n\n\ndef f() -> object:\n    return ET.Element('a')\n",
    "import hashlib\n\n\ndef f(d: bytes) -> str:\n    return hashlib.sha256(d).hexdigest()\n",
    "def f(user: object) -> None:\n    if not user:\n        raise PermissionError\n",
]

ADVICE_ONLY = [
    (
        "S324",
        "import hashlib\n\n\ndef f(p: bytes) -> str:\n    return hashlib.md5(p).hexdigest()\n",
    ),
    ("S311", "import random\n\n\ndef f() -> int:\n    return random.randint(1, 9)\n"),
    ("S105", "SECRET_KEY = 'changeme'\n"),
    (
        "S608",
        "def f(c: object, n: str) -> None:\n    c.execute(f\"SELECT * FROM t WHERE a = '{n}'\")\n",
    ),
    (
        "S602",
        "import subprocess\n\n\ndef f() -> None:\n    subprocess.run('git log', shell=True)\n",
    ),
]


def codes(result: light.LightResult) -> list[str]:
    return [f.code for f in result.blocking]


def flat_cases() -> list[tuple[str, str]]:
    return [(code, text) for code, texts in INSECURE.items() for text in texts]


@pytest.mark.parametrize(("code", "text"), flat_cases())
def test_an_insecure_pattern_blocks_a_new_file(
    root: Path, code: str, text: str
) -> None:
    result = light.check(root, "pkg/new.py", "", text)
    assert code in codes(result) or (
        code == "S314" and any(c.startswith("S31") for c in codes(result))
    ), result
    assert result.blocking[0].level == "security"


@pytest.mark.parametrize("text", HARMLESS)
def test_a_harmless_counterpart_does_not_block(root: Path, text: str) -> None:
    assert not light.check(root, "pkg/new.py", "", text).blocking


@pytest.mark.parametrize(("code", "text"), ADVICE_ONLY)
def test_noisy_rules_are_advice_and_never_block(
    root: Path, code: str, text: str
) -> None:
    result = light.check(root, "pkg/new.py", "", text)
    assert not result.blocking
    assert code in [f.code for f in result.advice]


def test_the_message_names_the_safe_alternative_and_the_way_out(root: Path) -> None:
    result = light.check(root, "pkg/new.py", "", INSECURE["S506"][0])
    text = result.blocking[0].text
    assert "Safe alternative" in text
    assert "safe_load" in text
    assert "# noqa: S506" in text


def test_noqa_and_nosec_accept_a_finding(root: Path) -> None:
    base = "import yaml\n\n\ndef f(s: str) -> object:\n    return yaml.load(s){}\n"
    assert not light.check(
        root, "pkg/new.py", "", base.format("  # noqa: S506")
    ).blocking
    assert not light.check(root, "pkg/new.py", "", base.format("  # nosec")).blocking
    assert not light.check(
        root, "pkg/new.py", "", base.format("  # nosec B506")
    ).blocking
    assert light.check(root, "pkg/new.py", "", base.format("  # noqa: E501")).blocking


@pytest.mark.parametrize(
    "rel",
    ["tests/test_a.py", "pkg/test_b.py", "pkg/conftest.py", "tests/unit/helper.py"],
)
def test_security_rules_are_not_applied_to_test_files(root: Path, rel: str) -> None:
    assert light.is_test_file(rel)
    assert not light.check(root, rel, "", INSECURE["S301"][0]).blocking


def test_a_non_test_path_is_checked(root: Path) -> None:
    assert not light.is_test_file("pkg/testing_tools.py")
    assert light.check(root, "pkg/testing_tools.py", "", INSECURE["S301"][0]).blocking


def test_an_old_insecure_finding_does_not_block_an_unrelated_change(root: Path) -> None:
    before = INSECURE["S307"][0]
    after = before + "\n\ndef other() -> int:\n    return 1\n"
    result = light.check(root, "pkg/old.py", before, after)
    assert not result.blocking
    assert result.legacy == 1


def test_a_second_identical_write_is_blocked_again(root: Path) -> None:
    box = make_toolbox(root)
    text = INSECURE["S306"][0]
    for _ in range(2):
        with pytest.raises(ToolError, match="insecure patterns"):
            box.write_file("pkg/new.py", text)
    assert not (root / "pkg/new.py").exists()


def test_python_requires_of_setup_cfg_and_setup_py_gives_the_target(
    root: Path,
) -> None:
    (root / "setup.py").write_text(
        'from setuptools import setup\n\nsetup(name="x", python_requires=">=3.9")\n',
        encoding="utf-8",
    )
    target = light.target_version(root)
    assert target.ruff == "py39"
    assert target.origin == "python_requires (setup.py)"
    (root / "setup.cfg").write_text(
        "[options]\npython_requires = >=3.10\n", encoding="utf-8"
    )
    target = light.target_version(root)
    assert target.ruff == "py310"
    assert target.origin == "python_requires (setup.cfg)"
    write_pyproject(root, '[project]\nname = "x"\nrequires-python = ">=3.11"\n')
    assert light.target_version(root).origin == light.REQUIRES_PYTHON


def test_setup_py_is_read_from_the_syntax_tree_and_never_run(root: Path) -> None:
    (root / "setup.py").write_text(
        'raise SystemExit("run")\nsetup(python_requires=version)\n', encoding="utf-8"
    )
    assert light.target_version(root).origin == light.SERVER_PYTHON


@pytest.mark.parametrize(("code", "text"), ADVICE_ONLY)
def test_advice_of_ruff_is_labelled_a_hint(root: Path, code: str, text: str) -> None:
    """Advice never blocks, so the report must not call it an error."""
    result = light.check(root, "pkg/new.py", "", text)
    advice = [f for f in result.advice if f.code == code]
    assert advice
    assert {gate_verdict.label_of(f) for f in advice} == {"hint"}
