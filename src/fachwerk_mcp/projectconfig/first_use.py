# Copyright 2026 The Fachwerk authors. Released under the MIT license.
"""The first-use question, how the write gate should check this project.

The first time a project is used, the **user** (not the model) is asked once, through the client's form: what the server found, what the recommended chain is, where the
project's own linters differ, and which of three profiles to use (`recommended`, `project`, `custom`). The answer is stored as `code_gate.chosen = true` plus the profile in the
settings file of the project. A client that cannot show a form is not asked: the default (`recommended`) applies, `server_info` says it was not confirmed, and the user answers
with `fachwerk-mcp gate set ...`.

The question text comes from a `SummaryLike` (what the summary of the gate profile says). `gather_facts` is the one place that turns a project into such a summary.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Final, Literal, Protocol

from pydantic import BaseModel, Field

from fachwerk_mcp.code import gate_profile
from fachwerk_mcp.code.chain import CHAIN_TOOLS
from fachwerk_mcp.code.project_settings import CHAIN_CHOICES, GATE_PROFILES
from fachwerk_mcp.projectconfig import store

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence
    from pathlib import Path

    from fachwerk_mcp.projectconfig.service import ConfigService

RECOMMENDED_NOTICE: Final = (
    "If your project checks with other linters than these, the results can differ: this chain may report things your own checks accept, "
    "or accept things they report. Keep running your own checks too."
)
PROJECT_NOTICE: Final = (
    "The server can then no longer ensure that our strict rules are all kept: only the tools your project names run, with your settings."
)
TESTED_STATEMENT: Final = (
    "Only the recommended chain is tested and measured by us (conformance tests); other combinations work, but we do not verify them."
)
CHOSEN_BY: Final = "user"


class SummaryLike(Protocol):
    """What the question needs to know about the project (the summary of the gate profile gives it)."""

    @property
    def profile(self) -> str:
        """The profile that is active now."""

    @property
    def differences(self) -> Sequence[str]:
        """Where the project's own settings differ from the recommended chain (one sentence each)."""

    @property
    def unsupported(self) -> Sequence[tuple[str, str]]:
        """Linters the project names that the gate does not run: (name, where it is named)."""

    @property
    def existing_findings(self) -> int:
        """How many findings of the recommended policy the project has already (they never block; only new ones do)."""

    @property
    def high_severity(self) -> Sequence[str]:
        """The names of the existing findings of high severity."""


@dataclass(frozen=True)
class Facts:
    """A plain `SummaryLike`."""

    profile: str = "recommended"
    differences: tuple[str, ...] = ()
    unsupported: tuple[tuple[str, str], ...] = ()
    existing_findings: int = 0
    high_severity: tuple[str, ...] = ()


def gather_facts(root: Path, code_gate: Mapping[str, object]) -> SummaryLike:
    """Return what the question says about a project.

    The profile, the linters the project names that the gate does not run, and where the project's own settings differ from the recommended policy come from
    `gate_profile.profile_summary`, which only reads files. The count of existing findings and the names of the serious ones need a measurement of the project
    (`baseline_report.Magnitude`); the question does not run one, so it says nothing about them.
    """
    summary = gate_profile.profile_summary(root, code_gate)
    return Facts(
        profile=summary.profile,
        differences=summary.differences,
        unsupported=summary.unsupported,
    )


class ProfileAnswer(BaseModel):
    """The form shown to the user."""

    choice: Literal["recommended", "project", "custom"] = Field(
        default="recommended",
        description="recommended: our strict chain with our settings (default); project: the tools your project names, with your settings; custom: choose per tool later on the command line",
    )


class NotAsked:
    """Marker: the question was not put to the user (no form, already answered, or nothing to ask)."""

    def __init__(self, reason: str = "") -> None:
        """Keep the reason."""
        self.reason = reason


def question_text(name: str, facts: SummaryLike, *, chosen: bool = False) -> str:
    """Return the text of the question for a project."""
    state = "" if chosen else " (the default, not confirmed by you yet)"
    lines = [
        f'How should the write gate check "{name}"?',
        "",
        f"Now: profile {facts.profile}{state}.",
    ]
    if facts.existing_findings:
        lines.append(
            f"Findings of the recommended policy that exist already: {facts.existing_findings}. They never block a change (only new findings do) but they are counted.",
        )
    if facts.high_severity:
        lines.append(
            "Existing findings of high severity: " + ", ".join(facts.high_severity),
        )
    lines.extend(f"Difference: {sentence}" for sentence in facts.differences)
    lines.extend(
        f"Named by your project, not run by the gate: {tool} ({where})"
        for tool, where in facts.unsupported
    )
    lines.extend(
        [
            "",
            "recommended (default): our strict chain with our settings. "
            + RECOMMENDED_NOTICE,
            "project: only the tools your project names, with your settings. "
            + PROJECT_NOTICE,
            "custom: you choose per tool (off, project or recommended) on the command line: `fachwerk-mcp gate set custom --tool NAME=off`. Until you do, it works like project.",
            "",
            TESTED_STATEMENT,
            "You can change this at any time with `fachwerk-mcp gate set`.",
        ],
    )
    return "\n".join(lines)


class GateChoiceError(ValueError):
    """The profile or a per-tool choice is not valid."""


def choose(
    service: ConfigService,
    root: Path,
    profile: str,
    chain: Mapping[str, str] | None = None,
    *,
    via: str,
    by: str = CHOSEN_BY,
) -> list[str]:
    """Store the user's choice of the gate profile (and the per-tool choices for `custom`) in the settings file of the project, audited. Returns what was stored as lines.

    `GateChoiceError` for an unknown profile or tool, or `chain` with a profile other than `custom`.
    """
    chain = dict(chain or {})
    if profile not in GATE_PROFILES:
        msg = f"the profile is one of {', '.join(GATE_PROFILES)}"
        raise GateChoiceError(msg)
    if chain and profile != "custom":
        msg = "per-tool choices (--tool) belong to the profile custom"
        raise GateChoiceError(msg)
    for tool, setting in chain.items():
        if tool not in CHAIN_TOOLS:
            msg = f"unknown tool {tool!r}; the tools are {', '.join(CHAIN_TOOLS)}"
            raise GateChoiceError(msg)
        if setting not in CHAIN_CHOICES:
            msg = f"{tool}: one of {', '.join(CHAIN_CHOICES)} is expected"
            raise GateChoiceError(msg)
    file = store.SettingsFile(service.dirs.project_config(root))
    old = {
        "profile": file.get(("code_gate", "profile")),
        "chain": file.get(("code_gate", "chain")),
    }
    file.apply(
        {
            ("code_gate", "profile"): profile,
            ("code_gate", "chosen"): True,
            ("code_gate", "chain"): chain if profile == "custom" and chain else None,
        },
    )
    service.audit.record(
        "gate.chosen",
        project=str(root),
        profile=profile,
        chain=chain,
        old=old,
        confirmed_by=by,
        via=via,
    )
    return [f"profile: {profile}", *(f"{t}: {s}" for t, s in sorted(chain.items()))]
