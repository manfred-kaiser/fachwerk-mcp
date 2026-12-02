# Copyright 2026 The Fachwerk authors. Released under the MIT license.
"""Run the conformance harness on copies of projects.

    python -m tests.conformance --scratch DIR --mutations 20 [--profile recommended|project] NAME=PATH ...

The projects are copied into the scratch folder first (they are never changed). The result is a table per project and profile (the classes of `differential.classify`) and the
first examples of every class that is not agreement; `--json FILE` keeps all outcomes. Heavy runs: start them under `systemd-run --user --scope -q -p MemoryMax=3G -p MemorySwapMax=0`.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from dataclasses import asdict
from pathlib import Path

from fachwerk_mcp.code import workers
from tests.conformance import differential, legacy, mutations

EXAMPLES = 3


def python_files(root: Path) -> dict[str, str]:
    """Return the Python sources of a project (relative path to text), without hidden folders and environments."""
    found: dict[str, str] = {}
    for path in sorted(root.rglob("*.py")):
        parts = path.relative_to(root).parts
        if any(
            p.startswith(".") or p in {"node_modules", "__pycache__", "build", "dist"}
            for p in parts[:-1]
        ):
            continue
        try:
            found["/".join(parts)] = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
    return found


def run_project(
    name: str,
    source: Path,
    profile: str,
    count: int,
    seed: int,
    scratch: Path,
    python: str,
) -> list[differential.Outcome]:
    """Run the mutations of one project under one profile."""
    run = differential.Run(
        name,
        source,
        scratch / f"{name}-{profile}",
        profile,
        python,
        scratch / f"{name}-{profile}-tmp",
    )
    planned = mutations.generate(python_files(run.work), count, seed)
    return [run.apply(mutation, name) for mutation in planned]


def summary(outcomes: list[differential.Outcome]) -> list[str]:
    """Return the lines of the table for a list of outcomes: counts per class, then examples of what is not agreement."""
    done = [o for o in outcomes if not o.skipped]
    classes = Counter(o.verdict for o in done)
    lines = [
        f"{len(outcomes)} mutations, {len(done)} judged, {len(outcomes) - len(done)} skipped: "
        + ", ".join(f"{k} {v}" for k, v in sorted(classes.items()))
    ]
    seconds = sorted(o.gate_seconds for o in done)
    if seconds:
        lines.append(
            f"gate time per mutation: median {seconds[len(seconds) // 2]:.1f} s, longest {seconds[-1]:.1f} s"
        )
    for kind in ("GAP", "GAP_SCOPE", "FALSE_BLOCK", "CONFLICT"):
        for outcome in [o for o in done if o.verdict == kind][:EXAMPLES]:
            detail = (
                outcome.conflict
                or outcome.gate_reason
                or ", ".join(outcome.truth_new or outcome.truth_scope_new)
            )
            lines.append(
                f"  {kind}: {outcome.kind} in {outcome.rel}: {detail[:200]} (chain: {dict(outcome.truth_new or outcome.truth_scope_new)})"
            )
    return lines


def main(argv: list[str] | None = None) -> int:
    """Run the harness; return 0."""
    parser = argparse.ArgumentParser(prog="python -m tests.conformance")
    parser.add_argument(
        "projects", nargs="+", help="NAME=PATH of a project to copy and test"
    )
    parser.add_argument("--scratch", type=Path, required=True)
    parser.add_argument("--mutations", type=int, default=20)
    parser.add_argument("--seed", type=int, default=1)
    parser.add_argument(
        "--profile", action="append", choices=["recommended", "project"]
    )
    parser.add_argument("--python", default=sys.executable)
    parser.add_argument("--json", type=Path)
    parser.add_argument(
        "--legacy",
        type=int,
        default=0,
        help="also run the legacy scenario on this many files per project",
    )
    args = parser.parse_args(argv)
    everything: list[differential.Outcome] = []
    try:
        for item in args.projects:
            name, _, path = item.partition("=")
            for profile in args.profile or ["recommended"]:
                outcomes = run_project(
                    name,
                    Path(path),
                    profile,
                    args.mutations,
                    args.seed,
                    args.scratch,
                    args.python,
                )
                everything.extend(outcomes)
                emit(f"== {name} ({profile})")
                emit("\n".join(summary(outcomes)))
                if args.legacy:
                    names = list(python_files(Path(path)))
                    chosen = [
                        names[int(i * len(names) / args.legacy)]
                        for i in range(min(args.legacy, len(names)))
                    ]
                    emit(
                        "\n".join(
                            legacy_lines(
                                legacy.run(
                                    name,
                                    Path(path),
                                    profile,
                                    chosen,
                                    args.scratch,
                                    args.python,
                                )
                            )
                        ),
                    )
    finally:
        workers.close_shared()
    if args.json:
        args.json.write_text(
            json.dumps([asdict(o) for o in everything], indent=1), encoding="utf-8"
        )
    return 0


def legacy_lines(results: list[legacy.LegacyResult]) -> list[str]:
    """Return the lines of the legacy scenario: how many correct changes went through and what the reports said about the old findings."""
    through = [r for r in results if r.written]
    median = sorted(r.seconds for r in results)[len(results) // 2]
    counted, listed = sum(r.counted for r in results), sum(r.listed for r in results)
    lines = [
        f"legacy: {len(through)} of {len(results)} correct changes written; existing findings counted: {counted}, listed in reports: {listed}; median {median:.1f} s"
    ]
    lines.extend(
        f"  refused: {r.rel}: {r.reason[:200]}" for r in results if not r.written
    )
    return lines


def emit(text: str) -> None:
    """Write a line to the standard output."""
    sys.stdout.write(text + "\n")
    sys.stdout.flush()


if __name__ == "__main__":
    sys.exit(main())
