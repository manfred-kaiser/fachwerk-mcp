# Copyright 2026 The Fachwerk authors. Released under the MIT license.
"""The mutations of the differential test: typical changes an agent makes, applied through the real tools of the toolbox, seeded so that a run can be repeated.

A `Mutation` says what to do (`run` calls a tool of the toolbox), where, and how far its defect reaches: `file` (the changed file shows it), `dependents` (a file that uses the changed
one shows it) or `cross-file` (a defect only a check of several files sees: a duplicated block, an import cycle). The kinds with `defect=True` bring in a defect on purpose (insecure
code, a type error, an unused variable); the others are changes a reviewer would accept.
"""

from __future__ import annotations

import ast
import json
import random
import re
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping

    from fachwerk_mcp.code.toolbox import Toolbox

#: insecure constructs: (import line or None, source of a function with `{name}`)
INSECURE: dict[str, tuple[str | None, str]] = {
    "shell_true": (
        "import subprocess",
        'def {name}(command: str) -> int:\n    """Run a command."""\n    return subprocess.run(command, shell=True, check=False).returncode\n',
    ),
    "assert_check": (
        None,
        'def {name}(value: int) -> int:\n    """Check a value."""\n    assert value > 0\n    return value\n',
    ),
    "md5": (
        "import hashlib",
        'def {name}(data: bytes) -> str:\n    """Hash data."""\n    return hashlib.md5(data).hexdigest()\n',
    ),
    "yaml_load": (
        "import yaml",
        'def {name}(text: str) -> object:\n    """Parse YAML."""\n    return yaml.load(text, Loader=yaml.Loader)\n',
    ),
    "eval_call": (
        None,
        'def {name}(expression: str) -> object:\n    """Evaluate an expression."""\n    return eval(expression)\n',
    ),
    "pickle_loads": (
        "import pickle",
        'def {name}(data: bytes) -> object:\n    """Load a pickle."""\n    return pickle.loads(data)\n',
    ),
    "hardcoded_password": (
        None,
        'def {name}() -> str:\n    """Return the password."""\n    password = "hunter2"\n    return password\n',
    ),
    "requests_no_timeout": (
        "import requests",
        'def {name}(url: str) -> int:\n    """Fetch an address."""\n    return requests.get(url).status_code\n',
    ),
    "broad_except": (
        None,
        'def {name}(value: str) -> int:\n    """Convert a value."""\n    try:\n        return int(value)\n    except Exception:\n        pass\n    return 0\n',
    ),
    "mutable_default": (
        None,
        'def {name}(items: list[int] = []) -> int:\n    """Count items."""\n    return len(items)\n',
    ),
}
SIMPLE_FUNCTIONS: dict[str, str] = {
    "add_function": 'def {name}(first: int, second: int) -> int:\n    """Return the sum of two numbers."""\n    return first + second\n',
    "add_function_unformatted": "def  {name}( first:int,second:int )->int :\n  '''Return the sum of two numbers.'''\n  return first+second\n",
    "type_error": 'def {name}() -> int:\n    """Return a number."""\n    return "not a number"\n',
    "unused_variable": 'def {name}(value: int) -> int:\n    """Return a number."""\n    unused = value * 2\n    return value\n',
    "type_ignore_unused": 'def {name}(value: int) -> int:\n    """Return a number."""\n    result: int = value  # type: ignore[assignment]\n    return result\n',
    "long_line_with_comments": 'def {name}(command: list[str]) -> int:\n    """Run a fixed command."""\n    return subprocess.run(["git", "--version", "--build-options"], check=False).returncode  # noqa: S603  # nosec B603 B607\n',
}


@dataclass
class Mutation:
    """One change: what kind, in which file, how to apply it, how far a defect of it reaches."""

    kind: str
    rel: str
    run: Callable[[Toolbox], str]
    scope: str = "file"
    defect: bool = False
    #: other files the change is expected to concern (callers, the second file of a cross-file defect)
    others: tuple[str, ...] = ()
    description: str = ""
    extra: dict[str, str] = field(default_factory=dict)


def _top_functions(text: str) -> list[ast.FunctionDef]:
    """Return the top level functions of a module (no async functions, no decorated ones: a rename or a new parameter is simple for those)."""
    try:
        tree = ast.parse(text)
    except SyntaxError:
        return []
    return [
        n
        for n in tree.body
        if isinstance(n, ast.FunctionDef)
        and not n.decorator_list
        and not n.name.startswith("__")
    ]


def _users(name: str, rel: str, files: Mapping[str, str]) -> list[str]:
    """Return the other files that use a name (a whole word)."""
    pattern = re.compile(rf"\b{re.escape(name)}\b")
    return [
        other for other, text in files.items() if other != rel and pattern.search(text)
    ]


def _simple_statement(function: ast.FunctionDef) -> ast.stmt | None:
    """Return the first statement of a function body that is no docstring and spans one line."""
    for statement in function.body:
        is_doc = (
            isinstance(statement, ast.Expr)
            and isinstance(statement.value, ast.Constant)
            and isinstance(statement.value.value, str)
        )
        if (
            not is_doc
            and statement.end_lineno == statement.lineno
            and isinstance(statement, ast.Assign | ast.Return | ast.Expr)
        ):
            return statement
    return None


def _later(method: str, *arguments: str) -> Callable[[Toolbox], str]:
    """Return the call of a method of the toolbox with fixed arguments (made when the mutation is applied)."""

    def run(box: Toolbox) -> str:
        return str(getattr(box, method)(*arguments))

    return run


def _add_function(
    rel: str, name: str, imports: str | None, source: str
) -> Callable[[Toolbox], str]:
    """Return the call that adds a function (and the import it needs, in the same call) to a file."""
    code = source.format(name=name)

    def run(box: Toolbox) -> str:
        if imports is None:
            return box.add_code(rel, code, "", "end")
        changes = [
            {"tool": "add_code", "path": rel, "new_source": imports, "where": "start"},
            {"tool": "add_code", "path": rel, "new_source": code, "where": "end"},
        ]
        return box.apply_changes(json.dumps(changes))

    return run


class Maker:
    """Builds the mutations of one project from its files (a name keeps the new definitions apart)."""

    def __init__(self, files: Mapping[str, str], rng: random.Random) -> None:
        """Take the texts of the Python files of the project (relative path to text) and the random source."""
        self.files = dict(files)
        self.rng = rng
        self.counter = 0
        self.fresh_files = [
            rel
            for rel, text in files.items()
            if _top_functions(text) and 5 < text.count("\n") < 900
        ]

    def _name(self, prefix: str) -> str:
        """Return a name that no file of the project has."""
        self.counter += 1
        return f"{prefix}_{self.rng.randrange(10**6):06d}_{self.counter}"

    def _pick(self, usable: list[str] | None = None) -> str | None:
        """Return a file to change (from the list, or any file with a top level function)."""
        pool = usable if usable is not None else self.fresh_files
        return self.rng.choice(pool) if pool else None

    def _function_mutation(self, kind: str) -> Mutation | None:
        """Return the mutation that adds a function of a kind (insecure, unformatted, with a long line, ...)."""
        rel = self._pick()
        if rel is None:
            return None
        imports, source = INSECURE.get(kind, (None, SIMPLE_FUNCTIONS.get(kind, "")))
        if kind == "long_line_with_comments":
            imports = "import subprocess"
        name = self._name("conf_added")
        return Mutation(
            kind,
            rel,
            _add_function(rel, name, imports, source),
            defect=kind
            not in {
                "add_function",
                "add_function_unformatted",
                "long_line_with_comments",
            },
            description=f"{kind}: {name} in {rel}",
        )

    def _import_mutation(self, kind: str) -> Mutation | None:
        """Return the mutation that adds an import (used or unused)."""
        rel = self._pick()
        if rel is None:
            return None
        name = self._name("conf_uses")
        if kind == "add_import_unused":
            return Mutation(
                kind,
                rel,
                _later("add_code", rel, "import textwrap", "", "start"),
                defect=True,
                description=f"unused import in {rel}",
            )
        body = f'def {name}(text: str) -> str:\n    """Indent a text."""\n    return textwrap.indent(text, "  ")\n'
        changes = json.dumps(
            [
                {
                    "tool": "add_code",
                    "path": rel,
                    "new_source": "import textwrap",
                    "where": "start",
                },
                {
                    "tool": "add_code",
                    "path": rel,
                    "new_source": body,
                    "where": "end",
                },
            ]
        )
        return Mutation(
            kind,
            rel,
            _later("apply_changes", changes),
            description=f"used import in {rel}",
        )

    def make(self, kind: str) -> Mutation | None:
        """Return a mutation of a kind (None when the project has no place for it)."""
        if kind in INSECURE or kind in SIMPLE_FUNCTIONS:
            return self._function_mutation(kind)
        if kind in {"add_import_used", "add_import_unused"}:
            return self._import_mutation(kind)
        steps = {
            "signature_change": self._signature,
            "rename": self._rename,
            "insert_print": self._insert_print,
            "duplicate_block": self._duplicate,
            "import_cycle": self._cycle,
        }
        step = steps.get(kind)
        return step() if step else None

    def _signature(self) -> Mutation | None:
        """Add a required keyword-only parameter to a function that other files call."""
        candidates = [
            (rel, fn)
            for rel in self.fresh_files
            for fn in _top_functions(self.files[rel])
            if _users(fn.name, rel, self.files)
        ]
        if not candidates:
            return None
        rel, function = self.rng.choice(candidates)
        changed = ast.parse(ast.unparse(function)).body[0]
        assert isinstance(
            changed, ast.FunctionDef
        )  # nosec B101 - the harness parsed a function above
        changed.args.kwonlyargs.append(
            ast.arg(arg="extra_option", annotation=ast.Name(id="int"))
        )
        changed.args.kw_defaults.append(None)
        source = ast.unparse(changed) + "\n"
        users = tuple(_users(function.name, rel, self.files)[:6])
        return Mutation(
            "signature_change",
            rel,
            _later("replace_symbol", rel, function.name, source),
            scope="dependents",
            defect=True,
            others=users,
            description=f"new required parameter of {function.name} ({rel}), {len(users)} users",
        )

    def _rename(self) -> Mutation | None:
        """Rename a function that other files use."""
        candidates = [
            (rel, fn)
            for rel in self.fresh_files
            for fn in _top_functions(self.files[rel])
            if _users(fn.name, rel, self.files) and len(fn.name) > 3
        ]
        if not candidates:
            return None
        rel, function = self.rng.choice(candidates)
        new = f"{function.name}_renamed"
        users = tuple(_users(function.name, rel, self.files)[:6])
        return Mutation(
            "rename",
            rel,
            _later("rename_symbol", f"{rel}:{function.name}", new),
            scope="dependents",
            others=users,
            description=f"rename {function.name} ({rel}), {len(users)} users",
        )

    def _insert_print(self) -> Mutation | None:
        """Put a `print` call after the first simple statement of a function."""
        rel = self._pick()
        if rel is None:
            return None
        for function in self.rng.sample(
            _top_functions(self.files[rel]), k=len(_top_functions(self.files[rel]))
        ):
            statement = _simple_statement(function)
            segment = (
                ast.get_source_segment(self.files[rel], statement)
                if statement
                else None
            )
            body = ast.get_source_segment(self.files[rel], function) or ""
            if (
                statement is not None
                and segment
                and body.count(segment) == 1
                and not isinstance(statement, ast.Return)
            ):
                indent = " " * statement.col_offset
                new = f'{segment}\n{indent}print("debug")'
                return Mutation(
                    "insert_print",
                    rel,
                    _later("replace_in_symbol", rel, function.name, segment, new),
                    defect=True,
                    description=f"print in {function.name} ({rel})",
                )
        return None

    def _same_folder_pair(self) -> tuple[str, str] | None:
        """Return two files of one package folder that both have a function."""
        folders: dict[str, list[str]] = {}
        for rel in self.fresh_files:
            folders.setdefault(rel.rsplit("/", 1)[0] if "/" in rel else "", []).append(
                rel
            )
        pairs = [v for v in folders.values() if len(v) >= 2]
        if not pairs:
            return None
        first, second = self.rng.sample(self.rng.choice(pairs), 2)
        return first, second

    def _duplicate(self) -> Mutation | None:
        """Add the same body under two names to two modules (a duplicated block that pylint's duplicate-code finds across files)."""
        pair = self._same_folder_pair()
        if pair is None:
            return None
        body = '    """Return a report line for a value."""\n    lines = []\n    for number in range(value):\n        lines.append(f"line {number}: {value * number}")\n    lines.append("total " + str(sum(range(value))))\n    lines.append("done")\n    return "\\n".join(lines)\n'
        changes = json.dumps(
            [
                {
                    "tool": "add_code",
                    "path": rel,
                    "new_source": f"def {self._name('conf_report')}(value: int) -> str:\n{body}",
                    "where": "end",
                }
                for rel in pair
            ]
        )
        return Mutation(
            "duplicate_block",
            pair[0],
            _later("apply_changes", changes),
            scope="cross-file",
            defect=True,
            others=(pair[1],),
            description=f"the same block in {pair[0]} and {pair[1]}",
        )

    def _cycle(self) -> Mutation | None:
        """Make two modules of one package import each other (an import cycle that pylint's cyclic-import finds)."""
        pair = self._same_folder_pair()
        if pair is None:
            return None
        first, second = pair
        funcs = [(rel, _top_functions(self.files[rel])[0].name) for rel in pair]
        modules = [
            rel.removesuffix(".py").replace("/", ".").removeprefix("src.")
            for rel in pair
        ]
        changes = []
        for index, rel in enumerate(pair):
            other = 1 - index
            name = self._name("conf_uses")
            changes.append(
                {
                    "tool": "add_code",
                    "path": rel,
                    "new_source": f"from {modules[other]} import {funcs[other][1]}",
                    "where": "start",
                }
            )
            changes.append(
                {
                    "tool": "add_code",
                    "path": rel,
                    "new_source": f'def {name}() -> object:\n    """Return the other module\'s function."""\n    return {funcs[other][1]}\n',
                    "where": "end",
                }
            )
        text = json.dumps(changes)
        return Mutation(
            "import_cycle",
            first,
            _later("apply_changes", text),
            scope="cross-file",
            defect=True,
            others=(second,),
            description=f"{first} and {second} import each other",
        )


KINDS = (
    "add_function",
    "add_function_unformatted",
    "add_import_used",
    "add_import_unused",
    "signature_change",
    "rename",
    "insert_print",
    "unused_variable",
    "type_error",
    "type_ignore_unused",
    "long_line_with_comments",
    "duplicate_block",
    "import_cycle",
    *INSECURE,
)


def generate(files: Mapping[str, str], count: int, seed: int) -> list[Mutation]:
    """Return `count` mutations over the files: the kinds in turn, the places random but fixed by the seed."""
    # repeatable test data, not security
    rng = random.Random(seed)  # noqa: S311  # nosec B311
    maker = Maker(files, rng)
    found: list[Mutation] = []
    tries = 0
    while len(found) < count and tries < count * 6:
        mutation = maker.make(KINDS[tries % len(KINDS)])
        tries += 1
        if mutation is not None:
            found.append(mutation)
    return found
