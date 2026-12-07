# Copyright 2026 Manfred Kaiser. Released under the MIT license.
"""`config_get`, `config_propose`, `config_status` and the gate profile, with a fake client that accepts, declines, cancels or cannot ask.

Both protocols are driven: the 2026 one (the question rides an input-required round trip) and the 2025 one (a request in the middle of the call).
"""

from __future__ import annotations

import json
import sys
from typing import TYPE_CHECKING, Any

import anyio
import pytest
from mcp.client import Client
from mcp_types import ElicitResult

from fachwerk_mcp.projectconfig import service, store
from fachwerk_mcp.toolsets.code import config_tools
from tests.toolsets.support import call, make_server

if TYPE_CHECKING:
    from pathlib import Path

    from mcp.client.context import ClientRequestContext
    from mcp_types import ElicitRequestParams

    from fachwerk_mcp.storage.dirs import Dirs

MODES = ["auto", "legacy"]


class User:
    """The person behind the client: answers each question the way the test says and remembers what was asked."""

    def __init__(
        self,
        action: str = "accept",
        content: dict[str, str | int | float | bool | list[str] | None] | None = None,
    ) -> None:
        """Say how to answer (`accept` with `content`, `decline` or `cancel`)."""
        self.action = action
        self.content: dict[str, str | int | float | bool | list[str] | None] = (
            content if content is not None else {"apply": True}
        )
        self.asked: list[str] = []

    async def __call__(
        self,
        context: ClientRequestContext,
        params: ElicitRequestParams,
    ) -> ElicitResult:
        """Answer one question and remember its text."""
        del context  # the protocol of the callback names it
        self.asked.append(params.message)
        if self.action == "accept":
            return ElicitResult(action="accept", content=self.content)
        return ElicitResult(action=self.action)  # type: ignore[arg-type]


def settings_file(dirs: Dirs, root: Path) -> dict[str, Any]:
    return store.SettingsFile(dirs.project_config(root)).read()


# -- the tools and their levels -----------------------------------------------------------------------------


@pytest.mark.anyio
async def test_the_proposal_is_a_tool_of_the_write_level_and_nothing_approves_it(
    dirs: Dirs,
    shop: Path,
) -> None:
    async with Client(make_server(dirs, shop)) as client:
        listed = {tool.name: tool for tool in (await client.list_tools()).tools}
    assert {"fachwerk", "config"} <= set(listed)
    assert not [name for name in listed if "approve" in name or "confirm" in name]
    assert listed["fachwerk"].annotations is not None
    assert listed["fachwerk"].annotations.read_only_hint
    assert not (
        listed["config"].annotations and listed["config"].annotations.read_only_hint
    )
    assert set(listed["config"].input_schema["properties"]) == {
        "settings",
        "reason",
        "project",
    }


@pytest.mark.anyio
async def test_a_read_caller_can_read_the_settings_but_not_propose(
    dirs: Dirs,
    shop: Path,
) -> None:
    async with Client(make_server(dirs, shop, level="read")) as client:
        failed, text = await call(client, "fachwerk", topic="settings")
        proposed, message = await call(
            client,
            "config",
            settings={"ignore": ["gen/"]},
            reason="x",
        )
        status_failed, _ = await call(client, "fachwerk", topic="proposals")
    assert not failed
    assert text.startswith("Settings of project shop")
    assert proposed
    assert "needs level write" in message
    assert not status_failed


@pytest.mark.anyio
async def test_config_get_lists_settings_sources_questions_and_what_is_missing(
    dirs: Dirs,
    shop: Path,
) -> None:
    for name in (".venv", "venv"):
        (shop / name / "bin").mkdir(parents=True)
        (shop / name / "bin" / "python").symlink_to(sys.executable)
    async with Client(make_server(dirs, shop)) as client:
        failed, text = await call(client, "fachwerk", topic="settings")
    assert not failed
    assert "language_server: on (default)" in text
    assert "test_runner: pytest (detected)" in text
    assert "Open questions (the server did not decide" in text
    assert "candidates:" in text
    assert "Missing or degraded:" in text
    assert "language server for types" in text
    assert "Never proposable" in text


# -- the user confirms through the client -----------------------------------------------------------------------


@pytest.mark.anyio
@pytest.mark.parametrize("mode", MODES)
async def test_an_accepted_proposal_is_applied_at_once(
    dirs: Dirs,
    shop: Path,
    mode: str,
) -> None:
    user = User("accept")
    async with Client(
        make_server(dirs, shop),
        elicitation_callback=user,
        mode=mode,
    ) as client:
        failed, text = await call(
            client,
            "config",
            settings={"ignore": ["gen/"]},
            reason="we want it tight",
        )
        _, got = await call(client, "fachwerk", topic="settings")
        _, status = await call(client, "fachwerk", topic="proposals")
    assert not failed
    assert "the user confirmed and it is applied: ignore" in text
    assert len(user.asked) == 1
    assert "ignore: " in user.asked[0]
    assert "we want it tight" in user.asked[0]
    assert settings_file(dirs, shop)["ignore"] == ["gen/"]
    assert "ignore: gen/ (user)" in got
    assert " approved " in status


@pytest.mark.anyio
@pytest.mark.parametrize("mode", MODES)
async def test_a_declined_proposal_is_not_applied_and_not_asked_again(
    dirs: Dirs,
    shop: Path,
    mode: str,
) -> None:
    user = User("decline")
    async with Client(
        make_server(dirs, shop),
        elicitation_callback=user,
        mode=mode,
    ) as client:
        _, first = await call(
            client,
            "config",
            settings={"ignore": ["build/"]},
            reason="r",
        )
        _, again = await call(
            client,
            "config",
            settings={"ignore": ["build/"]},
            reason="r",
        )
        _, other = await call(
            client,
            "config",
            settings={"ignore": ["gen/"]},
            reason="r",
        )
    assert "the user declined" in first
    assert "Do not propose it again" in first
    assert "declined this change earlier in this session" in again
    assert "the user declined" in other
    assert len(user.asked) == 2  # the repeated proposal was not put to the user
    assert not settings_file(dirs, shop)


@pytest.mark.anyio
async def test_the_user_can_accept_the_form_and_still_not_apply(
    dirs: Dirs,
    shop: Path,
) -> None:
    user = User("accept", {"apply": False})
    async with Client(make_server(dirs, shop), elicitation_callback=user) as client:
        _, text = await call(
            client,
            "config",
            settings={"ignore": ["build/"]},
            reason="r",
        )
    assert "the user declined" in text
    assert not settings_file(dirs, shop)


@pytest.mark.anyio
async def test_a_question_without_an_answer_leaves_the_proposal_pending(
    dirs: Dirs,
    shop: Path,
) -> None:
    user = User("cancel")
    async with Client(make_server(dirs, shop), elicitation_callback=user) as client:
        _, text = await call(
            client,
            "config",
            settings={"ignore": ["build/"]},
            reason="r",
        )
        _, status = await call(client, "fachwerk", topic="proposals")
    assert "The user did not answer" in text
    assert "NOT applied" in text
    assert " pending " in status
    assert not settings_file(dirs, shop)


@pytest.mark.anyio
async def test_a_question_that_is_never_answered_does_not_hold_the_call(
    dirs: Dirs,
    shop: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def silent(
        context: ClientRequestContext, params: ElicitRequestParams
    ) -> ElicitResult:
        del context, params
        await anyio.sleep(3600)
        return ElicitResult(action="cancel")

    monkeypatch.setattr(config_tools, "ASK_SECONDS", 0.3)
    async with Client(
        make_server(dirs, shop), elicitation_callback=silent, mode="legacy"
    ) as client:
        with anyio.fail_after(20):
            _, text = await call(
                client,
                "config",
                settings={"ignore": ["build/"]},
                reason="r",
            )
        _, status = await call(client, "fachwerk", topic="proposals")
    assert "The user did not answer" in text
    assert "NOT applied" in text
    assert " pending " in status
    assert not settings_file(dirs, shop)


@pytest.mark.anyio
async def test_a_client_that_cannot_ask_gets_a_pending_proposal_the_user_approves_on_the_command_line(
    dirs: Dirs,
    shop: Path,
) -> None:
    async with Client(make_server(dirs, shop)) as client:
        failed, text = await call(
            client,
            "config",
            settings={"protected": ["*.secret"]},
            reason="keys",
        )
        (shop / "token.secret").write_text("s3cret\n")
        _, before = await call(
            client, "code_read", view="source", target="token.secret"
        )
        assert not failed
        assert "NOT applied" in text
        assert "The client cannot ask the user a question" in text
        ident = text.split("Proposal ")[1].split()[0]
        assert f"fachwerk-mcp config approve {ident}" in text
        assert not settings_file(dirs, shop)
        # the user, in another process, decides
        service.ConfigService(dirs).approve(ident, "alice", service.CLI)
        _, status = await call(client, "fachwerk", topic="proposals")
        _, after = await call(client, "code_read", view="source", target="token.secret")
    assert "s3cret" in before
    assert (
        "s3cret" not in after
    )  # the running server took the new setting without a restart
    assert " approved " in status


@pytest.mark.anyio
async def test_the_model_cannot_approve_by_calling_a_tool_with_a_proposal_id(
    dirs: Dirs,
    shop: Path,
) -> None:
    async with Client(make_server(dirs, shop)) as client:
        _, text = await call(
            client,
            "config",
            settings={"ignore": ["build/"]},
            reason="r",
        )
        ident = text.split("Proposal ")[1].split()[0]
        failed, message = await call(client, "config_approve", id=ident)
    assert failed
    assert "config_approve" in message
    assert not settings_file(dirs, shop)


# -- what is refused --------------------------------------------------------------------------------------


@pytest.mark.anyio
@pytest.mark.parametrize(
    "changes",
    [
        {"code_gate": {"profile": "project"}},
        {"code_gate.tools": {"py": {"lint": ["x"]}}},
        {"code_gate": {"missing_tool": "warn"}},
        {"level": "write"},
        {"roots": ["/"]},
        {"test_command": "pytest"},
        {"colour": "red"},
        {"gate_mode": "strict"},
        {},
    ],
)
async def test_proposals_that_widen_or_weaken_or_are_wrong_are_refused_without_a_question(
    dirs: Dirs,
    shop: Path,
    changes: dict[str, Any],
) -> None:
    user = User("accept")
    async with Client(make_server(dirs, shop), elicitation_callback=user) as client:
        failed, text = await call(client, "config", settings=changes, reason="r")
        _, status = await call(client, "fachwerk", topic="proposals")
    assert failed
    assert "Not recorded" in text
    assert not user.asked
    assert status == "No proposals for this project."
    assert not settings_file(dirs, shop)


@pytest.mark.anyio
async def test_a_proposal_may_arrive_as_json_text(dirs: Dirs, shop: Path) -> None:
    user = User("accept")
    async with Client(make_server(dirs, shop), elicitation_callback=user) as client:
        failed, text = await call(
            client,
            "config",
            settings=json.dumps({"ignore": ["gen/"]}),
            reason="r",
        )
    assert not failed
    assert "applied" in text


@pytest.mark.anyio
async def test_the_audit_log_says_who_proposed_who_confirmed_and_what_changed(
    dirs: Dirs,
    shop: Path,
) -> None:
    user = User("accept")
    async with Client(make_server(dirs, shop), elicitation_callback=user) as client:
        await call(
            client,
            "config",
            settings={"ignore": ["gen/"]},
            reason="generated",
        )
    # the first call of the project also records the tool versions
    events = [
        e
        for e in service.ConfigService(dirs).audit.read()
        if not e["event"].startswith("gate.versions")
    ]
    assert [e["event"] for e in events] == ["config.proposed", "config.changed"]
    proposed, changed = events
    assert proposed["reason"] == "generated"
    assert changed["key"] == "ignore"
    assert changed["old"] is None
    assert changed["new"] == ["gen/"]
    assert changed["proposed_by"] == "local"
    assert changed["confirmed_by"] == "user (through the client)"
    assert changed["via"] == "elicitation"
    assert "t" in changed


# -- the settings act ---------------------------------------------------------------------------------------


@pytest.mark.anyio
async def test_ignored_folders_leave_the_index_and_the_language_server_switch_removes_its_tools(
    dirs: Dirs,
    shop: Path,
) -> None:
    (shop / "gen").mkdir()
    (shop / "gen" / "made.py").write_text(
        "def generated_thing() -> int:\n    return 1\n",
    )
    user = User("accept")
    async with Client(make_server(dirs, shop), elicitation_callback=user) as client:
        _, before = await call(client, "code_find", query="generated_thing")
        await call(client, "config", settings={"ignore": ["gen/"]}, reason="r")
        _, after = await call(client, "code_find", query="generated_thing")
        await call(
            client,
            "config",
            settings={"language_server": False},
            reason="r",
        )
        failed, hover = await call(
            client,
            "code_read",
            target="shop/pricing.py:net",
            view="type",
        )
    assert "gen/made.py" in before
    assert "No definition matches" in after
    assert failed
    assert "no language server" in hover


@pytest.mark.anyio
async def test_the_tools_that_depend_on_an_open_question_say_which_assumption_they_used(
    dirs: Dirs,
    shop: Path,
) -> None:
    for name in (".venv", "venv"):
        (shop / name / "bin").mkdir(parents=True)
        (shop / name / "bin" / "python").symlink_to(sys.executable)
    async with Client(make_server(dirs, shop)) as client:
        _, overview = await call(client, "code_read")
        _, checked = await call(client, "code_check", target="shop/pricing.py")
        _, grep = await call(client, "code_grep", query="net")
    assert "Assumed python:" in overview
    assert "Assumed python:" in checked
    assert "Assumed" not in grep


# -- the gate profile ---------------------------------------------------------------------------------------


@pytest.mark.anyio
async def test_no_question_is_put_to_the_user_about_the_gate(
    dirs: Dirs,
    shop: Path,
) -> None:
    user = User("accept", {"choice": "custom"})
    async with Client(make_server(dirs, shop), elicitation_callback=user) as client:
        _, overview = await call(client, "code_read")
        _, info = await call(client, "fachwerk", topic="info")
    assert not user.asked
    assert "The user chose" not in overview
    assert "Gate profile: light (the only profile)" in info
    assert "not checked: format" in info
    assert not settings_file(dirs, shop)


@pytest.mark.anyio
async def test_a_former_profile_in_the_configuration_is_named_by_server_info(
    dirs: Dirs,
    shop: Path,
) -> None:
    dirs.config.mkdir(parents=True, exist_ok=True)
    dirs.config_file.write_text('[code_gate]\nprofile = "recommended"\nmode = "off"\n')
    async with Client(make_server(dirs, shop)) as client:
        _, info = await call(client, "fachwerk", topic="info")
        _, missing = await call(client, "fachwerk", topic="settings")
    assert "Gate profile: light (the only profile)" in info
    assert "code_gate.profile = 'recommended': not available" in info
    assert "code_gate.mode: this setting does not exist any more" in info
    assert "gate settings: code_gate.profile" in missing
