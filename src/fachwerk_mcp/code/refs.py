# Copyright 2026 The Fachwerk authors. Released under the MIT license.
"""Uses of one definition, assigned to it by the syntax: imports, scopes and the receiver of an attribute decide, not only the name.

A naive `find_references` would list every `name`, `.name` and import with the same spelling: a local variable `probe`, an attribute `.report` of another class and a function of the same name in another module would all count. Here a use counts for a *target* (file, qualified name) when

- a bare name is the module level definition in its own file, or imported from the module that defines it (also under an alias, also one hop through a re-export), and not a local variable of the function it stands in;
- `module.name` goes through an import of the defining module;
- `self.name`, `cls.name` and `super().name` stand in a class of the family of the owner (the class, its bases and its subclasses), or `Class.name` names such a class;
- every other receiver (`obj.name`) is only *possible*: it is listed apart and says what the receiver is.

The module needs nothing from the toolbox: it works on the texts and the index records it is given.
"""

from __future__ import annotations

import ast
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from fachwerk_mcp.code.pyast import imported_module, parameter_names

if TYPE_CHECKING:
    from collections.abc import Callable

SURE = "sure"
LIKELY = "likely"
MAYBE = "possible"
OVERRIDE = "override"


@dataclass(frozen=True)
class RefTarget:
    """A definition whose uses are wanted: the file, the qualified name, the kind and the lines of the definition."""

    rel: str
    qual: str
    kind: str
    first: int
    last: int

    @property
    def name(self) -> str:
        """Return the last part of the qualified name."""
        return self.qual.rsplit(".", 1)[-1]

    @property
    def owner(self) -> str:
        """Return the qualified name of the class that holds the definition (empty at module level)."""
        return self.qual.rpartition(".")[0]


@dataclass
class Ref:
    """One use: the file, the line, how sure the assignment is and, for a possible one, the receiver."""

    rel: str
    line: int
    how: str
    note: str = ""


@dataclass
class Resolver:
    """What the scan of a file needs to know about the project: the files by their dotted names, the parser and the family of the owner class; it also keeps what was worked out (one per call of the tool, `family` is set per target)."""

    modules: dict[str, str]
    parse: Callable[[str], ast.Module | None]
    family: set[tuple[str, str]] = field(default_factory=set)
    _reexports: dict[tuple[str, str, str], str] = field(default_factory=dict)
    _locals: dict[int, set[str]] = field(default_factory=dict)

    def file_of(self, dotted: str) -> str:
        """Return the file of a dotted module name (empty when it is not in the project)."""
        return self.modules.get(dotted, "")

    def local_names(
        self,
        func: ast.FunctionDef | ast.AsyncFunctionDef | ast.Lambda,
    ) -> set[str]:
        """Return the local names of a function (worked out once, the trees stay alive during a call)."""
        key = id(func)
        if key not in self._locals:
            self._locals[key] = _local_names(func)
        return self._locals[key]

    def defines_or_exports(self, rel: str, name: str, target_rel: str) -> bool:
        """Tell whether `rel` is the defining file or re-exports `name` from it (`from .x import name`, one hop, or a star import of it)."""
        if rel == target_rel:
            return True
        key = (rel, name, target_rel)
        if key not in self._reexports:
            tree = self.parse(rel)
            found = ""
            if tree is not None:
                for node in ast.walk(tree):
                    if not isinstance(node, ast.ImportFrom):
                        continue
                    source = self.file_of(imported_module(node, rel))
                    if source != target_rel:
                        continue
                    if any(a.name in {name, "*"} for a in node.names):
                        found = source
                        break
            self._reexports[key] = found
        return bool(self._reexports[key])


def _local_names(func: ast.FunctionDef | ast.AsyncFunctionDef | ast.Lambda) -> set[str]:
    """Return the names that are local in a function: parameters, assigned names, loop and `with` targets, handlers, imports; names declared `global` or `nonlocal` are not."""
    bound = set(parameter_names(func.args))
    declared: set[str] = set()
    for node in ast.walk(func):
        if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store | ast.Del):
            bound.add(node.id)
        elif isinstance(node, ast.ExceptHandler) and node.name:
            bound.add(node.name)
        elif isinstance(node, ast.Import | ast.ImportFrom):
            bound.update((a.asname or a.name).split(".")[0] for a in node.names)
        elif isinstance(node, ast.Global | ast.Nonlocal):
            declared.update(node.names)
    return bound - declared


class Scan:
    """The scan of one file for one target: walks the tree with the class and function it is in and collects the uses."""

    def __init__(
        self, rel: str, tree: ast.Module, target: RefTarget, resolver: Resolver
    ) -> None:
        """Prepare the scan of one file: read its imports."""
        self.rel = rel
        self.tree = tree
        self.target = target
        self.resolver = resolver
        self.refs: list[Ref] = []
        self.names: set[str] = set()
        self.module_aliases: dict[str, str] = {}
        self.import_aliases: set[str] = set()
        self.family_names = {qual.rsplit(".", 1)[-1] for _rel, qual in resolver.family}
        self._read_imports()

    def _read_imports(self) -> None:
        """Find out which names of this file mean the target and which mean its module (`import m as x`, `from m import name as y`)."""
        target = self.target
        if self.rel == target.rel and not target.owner:
            self.names.add(target.name)
        for node in ast.walk(self.tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    bound = alias.asname or alias.name.split(".")[0]
                    dotted = alias.name if alias.asname else alias.name.split(".")[0]
                    self.import_aliases.add(bound)
                    if self.resolver.file_of(dotted):
                        self.module_aliases[bound] = self.resolver.file_of(dotted)
            elif isinstance(node, ast.ImportFrom):
                module = imported_module(node, self.rel)
                for alias in node.names:
                    bound = alias.asname or alias.name
                    self.import_aliases.add(bound)
                    sub = self.resolver.file_of(
                        f"{module}.{alias.name}" if module else alias.name
                    )
                    if sub:
                        self.module_aliases[bound] = sub
                    source = self.resolver.file_of(module)
                    if (
                        alias.name == target.name
                        and source
                        and self.resolver.defines_or_exports(
                            source, target.name, target.rel
                        )
                    ):
                        self.names.add(bound)

    def run(self) -> list[Ref]:
        """Walk the file and return the uses of the target."""
        self._walk(self.tree, classes=(), method_self="", locals_=frozenset())
        return self.refs

    def _walk(
        self,
        node: ast.AST,
        *,
        classes: tuple[str, ...],
        method_self: str,
        locals_: frozenset[str],
    ) -> None:
        """Visit a node and its children; `classes` is the chain of enclosing classes, `method_self` the first parameter of the enclosing method, `locals_` the local names of the enclosing functions."""
        for child in ast.iter_child_nodes(node):
            inner_classes, inner_self, inner_locals = classes, method_self, locals_
            if isinstance(child, ast.ClassDef):
                inner_classes = (*classes, child.name)
                inner_self = ""
            elif isinstance(child, ast.FunctionDef | ast.AsyncFunctionDef):
                inner_locals = locals_ | self.resolver.local_names(child)
                args = child.args.posonlyargs + child.args.args
                if classes and args and isinstance(node, ast.ClassDef):
                    inner_self = args[0].arg
            elif isinstance(child, ast.Lambda):
                inner_locals = locals_ | self.resolver.local_names(child)
            self._visit(child, classes, method_self, locals_)
            self._walk(
                child,
                classes=inner_classes,
                method_self=inner_self,
                locals_=inner_locals,
            )

    def _visit(
        self,
        node: ast.AST,
        classes: tuple[str, ...],
        method_self: str,
        locals_: frozenset[str],
    ) -> None:
        """Judge one node."""
        target = self.target
        if isinstance(node, ast.Name):
            if (
                not target.owner
                and node.id in self.names
                and node.id not in locals_
                and not (
                    self.rel == target.rel
                    and target.first <= node.lineno <= target.last
                    and isinstance(node.ctx, ast.Store)
                )
            ):
                self.refs.append(Ref(self.rel, node.lineno, SURE))
        elif isinstance(node, ast.Attribute) and node.attr == target.name:
            self._attribute(node, classes, method_self, locals_)
        elif isinstance(node, ast.ImportFrom) and not target.owner:
            module = imported_module(node, self.rel)
            source = self.resolver.file_of(module)
            if (
                any(a.name == target.name for a in node.names)
                and source
                and self.resolver.defines_or_exports(source, target.name, target.rel)
            ):
                self.refs.append(Ref(self.rel, node.lineno, SURE))

    def _attribute(
        self,
        node: ast.Attribute,
        classes: tuple[str, ...],
        method_self: str,
        locals_: frozenset[str],
    ) -> None:
        """Judge `receiver.name`: through the defining module, through `self`/`cls`/`super()`/a class of the family, or an unknown receiver."""
        receiver = node.value
        line = node.end_lineno or node.lineno
        if not self.target.owner:
            self._through_module(receiver, line, locals_)
            return
        how = self._judge_receiver(receiver, classes, method_self, locals_)
        if how == SURE:
            self.refs.append(Ref(self.rel, line, SURE))
        elif how == MAYBE:
            self.refs.append(Ref(self.rel, line, MAYBE, _short(receiver)))

    def _through_module(
        self, receiver: ast.expr, line: int, locals_: frozenset[str]
    ) -> None:
        """Judge `mod.name` or `pkg.mod.name` for a module level definition: it counts when the receiver is the module that defines it."""
        # a module level definition is reached through its module
        dotted = _dotted(receiver)
        if dotted and (
            (
                dotted in self.module_aliases
                and dotted not in locals_
                and self.module_aliases[dotted] == self.target.rel
            )
            or self.resolver.file_of(dotted) == self.target.rel
        ):
            self.refs.append(Ref(self.rel, line, SURE))

    def _judge_receiver(
        self,
        receiver: ast.expr,
        classes: tuple[str, ...],
        method_self: str,
        locals_: frozenset[str],
    ) -> str:
        """Judge the receiver of a member access: `SURE` (it is of the family), an empty string (it is certainly something else) or `MAYBE` (unknown)."""
        if isinstance(receiver, ast.Name):
            return self._judge_name(receiver.id, classes, method_self, locals_)
        if isinstance(receiver, ast.Call) and isinstance(receiver.func, ast.Name):
            return self._judge_call(receiver.func.id, classes, locals_)
        if isinstance(
            receiver, ast.Constant | ast.List | ast.Dict | ast.Set | ast.Tuple
        ):
            return ""
        return MAYBE

    def _of_family(self, classes: tuple[str, ...]) -> str:
        """Return `SURE` when the enclosing class is of the family of the owner, else an empty string."""
        return SURE if (self.rel, ".".join(classes)) in self.resolver.family else ""

    def _judge_name(
        self,
        name: str,
        classes: tuple[str, ...],
        method_self: str,
        locals_: frozenset[str],
    ) -> str:
        """Judge a plain name as the receiver (see `_judge_receiver`): `self`/`cls`, a class of the family, a module."""
        if method_self and name == method_self and classes:
            return self._of_family(classes)
        if name in self.family_names and name not in locals_:
            return SURE
        if name in self.import_aliases and name in self.module_aliases:
            return ""
        return MAYBE

    def _judge_call(
        self, func: str, classes: tuple[str, ...], locals_: frozenset[str]
    ) -> str:
        """Judge the result of a call as the receiver (see `_judge_receiver`): `super()` or an instance of a class of the family."""
        if func == "super" and classes:
            return self._of_family(classes)
        if func in self.family_names and func not in locals_:
            # `Class(...).name`: the receiver is an instance of a class of the family
            return SURE
        return MAYBE


def _dotted(node: ast.AST) -> str:
    """Return `a.b.c` for a chain of names and attributes, else an empty string."""
    parts: list[str] = []
    while isinstance(node, ast.Attribute):
        parts.append(node.attr)
        node = node.value
    if isinstance(node, ast.Name):
        parts.append(node.id)
        return ".".join(reversed(parts))
    return ""


def _short(node: ast.AST, limit: int = 28) -> str:
    """Return the source of an expression on one line, cut at `limit` characters."""
    text = " ".join(ast.unparse(node).split())
    return text if len(text) <= limit else text[: limit - 1] + "…"


def references(
    target: RefTarget,
    files: list[str],
    resolver: Resolver,
) -> list[Ref]:
    """Return the uses of one target in the given files, one entry per line (the surest judgement wins), best first."""
    found: dict[tuple[str, int], Ref] = {}
    order = {SURE: 0, OVERRIDE: 1, LIKELY: 2, MAYBE: 3}
    for rel in files:
        tree = resolver.parse(rel)
        if tree is None:
            continue
        for ref in Scan(rel, tree, target, resolver).run():
            if (
                rel == target.rel
                and target.first <= ref.line <= target.last
                and ref.how == MAYBE
            ):
                continue
            key = (ref.rel, ref.line)
            if key not in found or order[ref.how] < order[found[key].how]:
                found[key] = ref
    return sorted(found.values(), key=lambda r: (order[r.how], r.rel, r.line))
