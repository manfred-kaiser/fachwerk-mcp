# Copyright 2026 The Fachwerk authors. Released under the MIT license.
"""Uses of one definition are assigned by imports, scopes and the receiver of an attribute, not by the spelling alone."""

from __future__ import annotations

import ast

import pytest

from fachwerk_mcp.code.pyast import imported_module
from fachwerk_mcp.code.refs import (
    LIKELY,
    MAYBE,
    OVERRIDE,
    SURE,
    RefTarget,
    Resolver,
    references,
)
from tests.code.miniproject import MiniProject, dotted_name
from tests.support.sources import REFERENCE_FILES as FILES


@pytest.fixture
def demo() -> MiniProject:
    return MiniProject(FILES)


def test_a_function_is_found_through_imports_aliases_and_modules_only(
    demo: MiniProject,
) -> None:
    sure = demo.uses("pkg/core.py:probe")
    assert ("pkg/core.py", 9) in sure
    assert ("pkg/__init__.py", 1) in sure
    assert ("pkg/user.py", 3) in sure
    assert ("pkg/user.py", 8) in sure  # through the alias `p`
    assert ("pkg/user.py", 17) in sure  # `core.probe` and `pkg.core.probe`
    assert ("pkg/user.py", 13) not in sure  # a local variable of the same name
    assert ("pkg/user.py", 14) not in sure
    assert not any(rel == "pkg/unrelated.py" for rel, _line in sure)
    assert demo.uses("pkg/core.py:probe", MAYBE) == set()


def test_the_other_probe_has_its_own_uses(demo: MiniProject) -> None:
    assert demo.uses("pkg/unrelated.py:probe") == {("pkg/unrelated.py", 13)}


def test_self_super_and_the_class_name_count_within_the_family(
    demo: MiniProject,
) -> None:
    sure = demo.uses("pkg/core.py:Base.report")
    assert ("pkg/core.py", 17) in sure  # self.report() in Base.call
    assert ("pkg/core.py", 22) in sure  # super().report() in a subclass
    assert ("pkg/user.py", 22) in sure  # self.report() in a subclass in another file
    assert ("pkg/user.py", 27) in sure  # Base.report
    assert not any(rel == "pkg/unrelated.py" for rel, _line in sure)


def test_an_unknown_receiver_is_only_possible_and_says_what_it_is(
    demo: MiniProject,
) -> None:
    maybe = [r for r in demo.refs("pkg/core.py:Base.report") if r.how == MAYBE]
    assert [(r.rel, r.line, r.note) for r in maybe] == [("pkg/user.py", 26, "thing")]


def test_a_member_of_an_unrelated_class_stays_out(demo: MiniProject) -> None:
    sure = demo.uses("pkg/unrelated.py:Printer.report")
    assert sure == {("pkg/unrelated.py", 14)}
    assert ("pkg/user.py", 22) not in sure


def test_the_best_judgement_wins_and_the_result_is_sorted(demo: MiniProject) -> None:
    refs = demo.refs("pkg/core.py:Base.report")
    order = {SURE: 0, OVERRIDE: 1, LIKELY: 2, MAYBE: 3}
    ranks = [order[r.how] for r in refs]
    assert ranks == sorted(ranks)
    lines = [(r.rel, r.line) for r in refs]
    assert len(lines) == len(set(lines))  # one entry per line


def test_the_definition_itself_is_no_use() -> None:
    project = MiniProject({"m.py": "def f():\n    return 1\n\n\nX = f()\n"})
    assert project.uses("m.py:f") == {("m.py", 5)}


# Edge cases


def test_a_parameter_shadows_the_module_name() -> None:
    project = MiniProject(
        {
            "m.py": "def probe():\n    return 1\n\n\n"
            "def uses(probe):\n    return probe()\n\n\n"
            "def real():\n    return probe()\n"
        }
    )
    assert project.uses("m.py:probe") == {("m.py", 10)}


def test_shadowing_covers_nested_functions_but_not_the_outer_one() -> None:
    text = (
        "def probe():\n"  # 1
        "    return 1\n"
        "\n\n"
        "def outer():\n"  # 5
        "    probe = 2\n"
        "\n"
        "    def inner():\n"
        "        return probe\n"  # 9: the local of `outer`
        "\n"
        "    return inner, probe\n"  # 11
        "\n\n"
        "def clean():\n"  # 14
        "    return probe()\n"  # 15
    )
    assert MiniProject({"m.py": text}).uses("m.py:probe") == {("m.py", 15)}


def test_a_lambda_parameter_shadows_the_name() -> None:
    text = (
        "def probe():\n    return 1\n\n\nA = lambda probe: probe\nB = lambda: probe()\n"
    )
    assert MiniProject({"m.py": text}).uses("m.py:probe") == {("m.py", 6)}


@pytest.mark.parametrize(
    "binder",
    [
        "for probe in range(3):\n        pass",
        "with open('x') as probe:\n        pass",
        "try:\n        pass\n    except OSError as probe:\n        pass",
        "import probe",
        "probe: int = 3",
    ],
)
def test_every_kind_of_local_binding_shadows(binder: str) -> None:
    text = f"def probe():\n    return 1\n\n\ndef f():\n    {binder}\n    return probe\n"
    assert MiniProject({"m.py": text}).uses("m.py:probe") == set()


def test_a_global_declaration_keeps_the_module_name() -> None:
    text = (
        "def probe():\n    return 1\n\n\n"
        "def f():\n    global probe\n    probe = 5\n    return probe\n"
    )
    # `probe = 5` stores to the module name but is not inside the definition's lines
    assert MiniProject({"m.py": text}).uses("m.py:probe") == {("m.py", 7), ("m.py", 8)}


def test_the_same_name_in_two_modules_is_kept_apart() -> None:
    project = MiniProject(
        {
            "a.py": "def helper():\n    return 1\n",
            "b.py": "def helper():\n    return 2\n",
            "use_a.py": "from a import helper\n\nx = helper()\n",
            "use_b.py": "import b\n\ny = b.helper()\n",
            "both.py": "from a import helper\nimport b\n\nz = helper() + b.helper()\n",
        }
    )
    assert project.uses("a.py:helper") == {
        ("use_a.py", 1),
        ("use_a.py", 3),
        ("both.py", 1),
        ("both.py", 4),
    }
    assert project.uses("b.py:helper") == {("use_b.py", 3), ("both.py", 4)}


def test_an_attribute_of_a_module_level_name_is_no_use() -> None:
    project = MiniProject(
        {
            "m.py": "def probe():\n    return 1\n",
            "n.py": "import m\n\n\ndef f(obj):\n    return obj.probe, m.probe\n",
        }
    )
    # `obj.probe` is not `m.probe`: only the module access counts
    assert project.uses("m.py:probe") == {("n.py", 5)}
    assert project.uses("m.py:probe", MAYBE) == set()


def test_relative_imports_and_the_reexport_are_followed() -> None:
    project = MiniProject(
        {
            "pkg/__init__.py": "from .core import probe\n",
            "pkg/core.py": "def probe():\n    return 1\n",
            "pkg/sub/__init__.py": "",
            "pkg/sub/deep.py": "from .. import probe\nfrom ..core import probe as q\n\nprobe()\nq()\n",
            "pkg/star.py": "from pkg.core import *\n\nprobe()\n",
            "pkg/viaall.py": "from pkg import probe\n\nprobe()\n",
        }
    )
    sure = project.uses("pkg/core.py:probe")
    assert ("pkg/__init__.py", 1) in sure
    assert {
        ("pkg/sub/deep.py", 2),
        ("pkg/sub/deep.py", 4),
        ("pkg/sub/deep.py", 5),
    } <= sure
    assert ("pkg/viaall.py", 1) in sure  # one hop through the re-export
    assert ("pkg/viaall.py", 3) in sure


def test_strings_and_comments_are_no_uses() -> None:
    text = (
        "def probe():\n    return 1\n\n\n"
        '# probe is called here\nNAME = "probe"\nDOC = """probe()"""\n'
    )
    assert MiniProject({"m.py": text}).uses("m.py:probe") == set()


def test_unicode_identifiers_are_assigned_like_any_other() -> None:
    project = MiniProject(
        {
            "größe.py": "def größe():\n    return 1\n\n\nclass Fläche:\n    def inhalt(self):\n        return größe() + self.inhalt()\n",
            "nutzer.py": "from größe import größe\n\n\ndef messe():\n    größe = 1\n    return größe\n\n\ndef echt():\n    return größe()\n",
        }
    )
    assert project.uses("größe.py:größe") == {
        ("größe.py", 7),
        ("nutzer.py", 1),
        ("nutzer.py", 10),
    }
    assert project.uses("größe.py:Fläche.inhalt") == {("größe.py", 7)}


def test_an_instance_of_a_class_of_the_family_is_sure_but_literals_are_not_listed() -> (
    None
):
    project = MiniProject(
        {
            "m.py": "class A:\n    def run(self):\n        return 1\n\n\n"
            "A().run()\n'x'.run()\n[1].run()\n(1, 2).run()\nfactory().run()\n",
        }
    )
    refs = project.refs("m.py:A.run")
    assert {(r.line, r.how) for r in refs} == {(6, SURE), (10, MAYBE)}
    assert next(r for r in refs if r.line == 10).note == "factory()"


def test_a_class_name_shadowed_by_a_local_is_only_possible() -> None:
    text = (
        "class A:\n    def run(self):\n        return 1\n\n\n"
        "def f(A):\n    return A.run()\n\n\ndef g():\n    return A.run()\n"
    )
    project = MiniProject({"m.py": text})
    assert project.uses("m.py:A.run") == {("m.py", 11)}
    assert project.uses("m.py:A.run", MAYBE) == {("m.py", 7)}


def test_self_in_an_unrelated_class_and_in_a_nested_class() -> None:
    text = (
        "class A:\n"
        "    def run(self):\n"
        "        return 1\n"
        "\n"
        "    class Inner:\n"
        "        def go(self):\n"
        "            return self.run()\n"  # 7: another class: not `A`
        "\n"
        "    def again(self):\n"
        "        return self.run()\n"  # 10
    )
    project = MiniProject({"m.py": text})
    assert project.uses("m.py:A.run") == {("m.py", 10)}


def test_a_module_that_does_not_parse_is_skipped() -> None:
    files = {"a.py": "def f():\n    return 1\n", "b.py": "x = f()\n"}
    project = MiniProject(files)
    resolver = Resolver(
        project.modules, lambda rel: None if rel == "b.py" else project.trees[rel]
    )
    assert references(project.target("a.py:f"), ["a.py", "b.py"], resolver) == []


def test_the_target_properties() -> None:
    target = RefTarget("m.py", "A.B.run", "method", 3, 5)
    assert target.name == "run"
    assert target.owner == "A.B"
    assert RefTarget("m.py", "f", "function", 1, 2).owner == ""


@pytest.mark.parametrize(
    ("source", "rel", "expected"),
    [
        ("from a.b import c", "x/y.py", "a.b"),
        ("from .b import c", "pkg/y.py", "pkg.b"),
        ("from . import c", "pkg/y.py", "pkg"),
        ("from .. import c", "pkg/sub/y.py", "pkg"),
        ("from ..b import c", "pkg/sub/y.py", "pkg.b"),
        ("from ... import c", "y.py", ""),
    ],
)
def test_imported_module_resolves_relative_imports(
    source: str, rel: str, expected: str
) -> None:
    node = ast.parse(source).body[0]
    assert isinstance(node, ast.ImportFrom)
    assert imported_module(node, rel) == expected


def test_dotted_name_helper() -> None:
    assert dotted_name("pkg/__init__.py") == "pkg"
    assert dotted_name("pkg/core.py") == "pkg.core"
