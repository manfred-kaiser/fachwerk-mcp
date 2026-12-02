# Copyright 2026 The Fachwerk authors. Released under the MIT license.
"""Implementations of a class or a method (`find_implementations`): subclasses, overrides, inherited members and, for protocols and abstract classes, classes that only fit by their method names."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping

    from fachwerk_mcp.code.refs import RefTarget

ABSTRACT_BASES = {"Protocol", "ABC", "ABCMeta"}
MAX_SHOWN = 40
MAX_STRUCTURAL = 20
MAX_DEPTH = 12

Key = tuple[str, str]  # (file, qualified class name)


@dataclass(frozen=True)
class Subclass:
    """A class that inherits from the target class, `depth` 1 for a direct subclass; `via` is the class it inherits through."""

    key: Key
    depth: int
    via: Key


def is_abstract(files: Mapping[str, Any], key: Key) -> bool:
    """Return True when the class names Protocol or ABC as a base: its implementations may exist without inheriting from it."""
    rel, qual = key
    bases = files[rel]["classes"].get(qual, {"b": []})["b"]
    return any(b.split("[")[0].rsplit(".", 1)[-1] in ABSTRACT_BASES for b in bases)


def descendants(
    start: Key,
    subs: Mapping[str, list[Key]],
    base_of: Callable[[str, str], list[Key]],
) -> list[Subclass]:
    """Return the direct and indirect subclasses of a class, nearest first; a candidate with the same name counts only when its resolved bases name the class."""
    found: list[Subclass] = []
    seen = {start}
    level = [start]
    depth = 0
    while level and depth < MAX_DEPTH:
        depth += 1
        following: list[Key] = []
        for parent in level:
            for child in sorted(subs.get(parent[1].rsplit(".", 1)[-1], [])):
                if child in seen or parent not in base_of(*child):
                    continue
                seen.add(child)
                found.append(Subclass(child, depth, parent))
                following.append(child)
        level = following
    return found


def public_methods(files: Mapping[str, Any], key: Key) -> dict[str, int]:
    """Return the public methods defined directly in a class: name to line."""
    rel, qual = key
    return {
        s["n"]: s["l"]
        for s in files[rel]["symbols"]
        if s["k"] == "method"
        and s["q"] == f"{qual}.{s['n']}"
        and not s["n"].startswith("_")
    }


def member_line(files: Mapping[str, Any], key: Key, name: str) -> int:
    """Return the line of a member defined directly in a class, 0 when it has none."""
    rel, qual = key
    return next(
        (
            s["l"]
            for s in files[rel]["symbols"]
            if s["q"] == f"{qual}.{name}" and s["k"] in ("method", "variable")
        ),
        0,
    )


def structural(
    files: Mapping[str, Any],
    names: set[str],
    excluded: set[Key],
) -> list[tuple[Key, int]]:
    """Return the classes outside the family that define every one of `names` (public methods), with the line of the first name; fits by names only."""
    if not names:
        return []
    hits: list[tuple[Key, int]] = []
    for rel, record in sorted(files.items()):
        for qual in record["classes"]:
            key = (rel, qual)
            if "." in qual or key in excluded:
                continue
            own = public_methods(files, key)
            if names <= set(own):
                hits.append((key, min(own[n] for n in names)))
    return hits


def class_lines(files: Mapping[str, Any], family: list[Subclass]) -> list[str]:
    """Return the subclasses as an indented tree, one line each."""
    lines: list[str] = []
    for sub in family[:MAX_SHOWN]:
        rel, qual = sub.key
        line = next((s["l"] for s in files[rel]["symbols"] if s["q"] == qual), 0)
        via = "" if sub.depth == 1 else f"  [via {sub.via[1]}]"
        bases = files[rel]["classes"].get(qual, {"b": []})["b"]
        lines.append(
            f"{'  ' * sub.depth}{rel}:{line} {qual}({', '.join(bases)}){via}",
        )
    if len(family) > MAX_SHOWN:
        lines.append(f"[{len(family) - MAX_SHOWN} more]")
    return lines


def member_lines(
    files: Mapping[str, Any],
    family: list[Subclass],
    name: str,
) -> list[str]:
    """Return the overrides of a member and, in one line, the subclasses that inherit it unchanged."""
    lines: list[str] = []
    inherited: list[Subclass] = []
    for sub in family:
        line = member_line(files, sub.key, name)
        if line:
            how = "overrides" if sub.depth == 1 else "overrides (indirectly)"
            lines.append(f"{sub.key[0]}:{line} {sub.key[1]}.{name}  [{how}]")
        else:
            inherited.append(sub)
    if inherited:
        # an inheriting class has no line of its own: it uses the nearest definition above it
        names = ", ".join(s.key[1] for s in inherited[:MAX_SHOWN])
        rest = len(inherited) - MAX_SHOWN
        more = f" and {rest} more" if rest > 0 else ""
        lines.append(f"inherit {name} without overriding it: {names}{more}")
    return lines


def render(
    target: RefTarget,
    files: Mapping[str, Any],
    subs: Mapping[str, list[Key]],
    base_of: Callable[[str, str], list[Key]],
) -> str:
    """Return the report for a class (its subclasses) or a method (overrides and inheritors) of the project."""
    is_class = target.kind == "class"
    owner = (target.rel, target.qual if is_class else target.owner)
    family = descendants(owner, subs, base_of)
    span = f"({target.rel}:{target.first}-{target.last})"
    if is_class:
        head = f"Subclasses of {target.qual} {span}:"
        lines = class_lines(files, family)
        wanted = set(public_methods(files, owner))
        subject = "all public methods of the class"
    else:
        head = f"Implementations of {target.qual} {span}:"
        lines = member_lines(files, family, target.name)
        wanted = {target.name}
        subject = f"the method {target.name}"
    lines = lines or ["No subclass in the project."]
    fits = (
        structural(files, wanted, {owner, *(s.key for s in family)})
        if is_abstract(files, owner)
        else []
    )
    if fits:
        lines.append(
            f"Fit by names only ({subject}), without inheritance and without type checking:",
        )
        lines.extend(
            f"  {rel}:{line} {qual}" for (rel, qual), line in fits[:MAX_STRUCTURAL]
        )
        if len(fits) > MAX_STRUCTURAL:
            lines.append(f"  [{len(fits) - MAX_STRUCTURAL} more]")
    return "\n".join([head, *lines])
