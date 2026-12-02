# Copyright 2026 The Fachwerk authors. Released under the MIT license.
"""`config_get`, `config_propose`, `config_status` and the first-use question, with a fake client that accepts, declines, cancels or cannot ask.

Both protocols are driven: the 2026 one (the question rides an input-required round trip) and the 2025 one (a request in the middle of the call).
"""

from __future__ import annotations

import json
import sys
from typing import TYPE_CHECKING, Any

import pytest
from mcp.client import Client
from mcp_types import ElicitResult

from fachwerk_mcp.projectconfig import first_use, service, store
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
async def test_the_three_tools_are_listed_with_their_levels_and_there_is_no_tool_that_approves(
    dirs: Dirs,
    shop: Path,
) -> None:
    async with Client(make_server(dirs, shop)) as client:
        listed = {tool.name: tool for tool in (await client.list_tools()).tools}
    assert {"config_get", "config_propose", "config_status"} <= set(listed)
    assert not [name for name in listed if "approve" in name or "confirm" in name]
    assert listed["config_get"].annotations is not None
    assert listed["config_get"].annotations.read_only_hint
    assert not (
        listed["config_propose"].annotations
        and listed["config_propose"].annotations.read_only_hint
    )
    assert set(listed["config_propose"].input_schema["properties"]) == {
        "changes",
        "reason",
        "project",
    }


@pytest.mark.anyio
async def test_a_read_caller_can_read_the_settings_but_not_propose(
    dirs: Dirs,
    shop: Path,
) -> None:
    async with Client(make_server(dirs, shop, level="read")) as client:
        failed, text = await call(client, "config_get")
        proposed, message = await call(
            client,
            "config_propose",
            changes={"gate_mode": "strict"},
            reason="x",
        )
        status_failed, _ = await call(client, "config_status")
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
        failed, text = await call(client, "config_get")
    assert not failed
    assert "gate_mode: normal (default)" in text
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
            "config_propose",
            changes={"gate_mode": "strict"},
            reason="we want it tight",
        )
        _, got = await call(client, "config_get")
        _, status = await call(client, "config_status")
    assert not failed
    assert "the user confirmed and it is applied: gate_mode" in text
    assert len(user.asked) == 1
    assert "gate_mode: normal (default) -> strict" in user.asked[0]
    assert "we want it tight" in user.asked[0]
    assert settings_file(dirs, shop)["code_gate"]["mode"] == "strict"
    assert "gate_mode: strict (user)" in got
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
            "config_propose",
            changes={"gate_mode": "off"},
            reason="r",
        )
        _, again = await call(
            client,
            "config_propose",
            changes={"gate_mode": "off"},
            reason="r",
        )
        _, other = await call(
            client,
            "config_propose",
            changes={"gate_mode": "strict"},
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
            "config_propose",
            changes={"gate_mode": "off"},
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
            "config_propose",
            changes={"gate_mode": "off"},
            reason="r",
        )
        _, status = await call(client, "config_status")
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
            "config_propose",
            changes={"protected": ["*.secret"]},
            reason="keys",
        )
        (shop / "token.secret").write_text("s3cret\n")
        _, before = await call(client, "code_read_file", path="token.secret")
        assert not failed
        assert "NOT applied" in text
        assert "The client cannot ask the user a question" in text
        ident = text.split("Proposal ")[1].split()[0]
        assert f"fachwerk-mcp config approve {ident}" in text
        assert not settings_file(dirs, shop)
        # the user, in another process, decides
        service.ConfigService(dirs).approve(ident, "alice", service.CLI)
        _, status = await call(client, "config_status")
        _, after = await call(client, "code_read_file", path="token.secret")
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
            "config_propose",
            changes={"gate_mode": "off"},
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
        {"level": "run"},
        {"roots": ["/"]},
        {"protect_git": False},
        {"colour": "red"},
        {"gate_mode": "lenient"},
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
        failed, text = await call(client, "config_propose", changes=changes, reason="r")
        _, status = await call(client, "config_status")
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
            "config_propose",
            changes=json.dumps({"gate_mode": "strict"}),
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
            "config_propose",
            changes={"ignore": ["gen/"]},
            reason="generated",
        )
    events = service.ConfigService(dirs).audit.read()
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
        _, before = await call(client, "code_find_symbol", name="generated_thing")
        await call(client, "config_propose", changes={"ignore": ["gen/"]}, reason="r")
        _, after = await call(client, "code_find_symbol", name="generated_thing")
        await call(
            client,
            "config_propose",
            changes={"language_server": False},
            reason="r",
        )
        failed, hover = await call(
            client,
            "code_lsp_hover",
            path="shop/pricing.py",
            line=1,
            column=1,
        )
    assert "gen/made.py" in before
    assert "No definition matches" in after
    assert failed
    assert "switched off" in hover


@pytest.mark.anyio
async def test_the_tools_that_depend_on_an_open_question_say_which_assumption_they_used(
    dirs: Dirs,
    shop: Path,
) -> None:
    for name in (".venv", "venv"):
        (shop / name / "bin").mkdir(parents=True)
        (shop / name / "bin" / "python").symlink_to(sys.executable)
    async with Client(make_server(dirs, shop)) as client:
        _, overview = await call(client, "code_project_overview")
        _, checked = await call(client, "code_check", path="shop/pricing.py")
        _, grep = await call(client, "code_grep", pattern="net")
    assert "Assumed python:" in overview
    assert "Assumed python:" in checked
    assert "Assumed" not in grep


# -- the first-use question ---------------------------------------------------------------------------------


def unconfirmed(dirs: Dirs) -> None:
    """Write a user configuration that does not answer the question (`make_server` pins an answer otherwise)."""
    dirs.config.mkdir(parents=True, exist_ok=True)
    dirs.config_file.write_text("")


@pytest.mark.anyio
@pytest.mark.parametrize("mode", MODES)
async def test_the_first_use_question_is_put_to_the_user_once_and_the_answer_is_stored(
    dirs: Dirs,
    shop: Path,
    mode: str,
) -> None:
    unconfirmed(dirs)
    user = User("accept", {"choice": "project"})
    async with Client(
        make_server(dirs, shop),
        elicitation_callback=user,
        mode=mode,
    ) as client:
        _, first = await call(client, "code_project_overview")
        _, second = await call(client, "code_project_overview")
        _, info = await call(client, "server_info")
    assert len(user.asked) == 1
    question = user.asked[0]
    assert "results can differ" in question
    assert "no longer ensure that our strict rules are all kept" in question
    assert "Only the recommended chain is tested and measured by us" in question
    assert first.startswith("The user chose the gate profile project for this project.")
    assert "The user chose" not in second
    assert settings_file(dirs, shop)["code_gate"] == {
        "profile": "project",
        "chosen": True,
    }
    assert "Gate profile: project, chosen by the user" in info


@pytest.mark.anyio
async def test_the_default_choice_is_recommended(dirs: Dirs, shop: Path) -> None:
    unconfirmed(dirs)
    user = User("accept", {})
    async with Client(make_server(dirs, shop), elicitation_callback=user) as client:
        await call(client, "config_get")
    assert settings_file(dirs, shop)["code_gate"] == {
        "profile": "recommended",
        "chosen": True,
    }


@pytest.mark.anyio
@pytest.mark.parametrize("action", ["decline", "cancel"])
async def test_a_declined_first_use_question_keeps_the_default_and_is_not_asked_again(
    dirs: Dirs,
    shop: Path,
    action: str,
) -> None:
    unconfirmed(dirs)
    user = User(action)
    async with Client(make_server(dirs, shop), elicitation_callback=user) as client:
        _, first = await call(client, "code_project_overview")
        await call(client, "code_project_overview")
        _, info = await call(client, "server_info")
    assert len(user.asked) == 1
    assert "the default (recommended) applies" in first
    assert not settings_file(dirs, shop)
    assert "NOT confirmed by the user" in info


@pytest.mark.anyio
async def test_a_client_that_cannot_ask_is_not_asked_and_server_info_says_so(
    dirs: Dirs,
    shop: Path,
) -> None:
    unconfirmed(dirs)
    async with Client(make_server(dirs, shop)) as client:
        _, overview = await call(client, "code_project_overview")
        _, info = await call(client, "server_info")
    assert "The user chose" not in overview
    assert "Gate profile: recommended, the default, NOT confirmed by the user" in info
    assert "fachwerk-mcp gate set" in info
    assert "results can differ" in info
    assert not settings_file(dirs, shop)


@pytest.mark.anyio
async def test_a_confirmed_profile_is_not_asked_about(dirs: Dirs, shop: Path) -> None:
    user = User("accept", {"choice": "custom"})
    async with Client(make_server(dirs, shop), elicitation_callback=user) as client:
        await call(client, "code_project_overview")
    assert not user.asked  # `make_server` pins an answer


@pytest.mark.anyio
async def test_the_user_can_answer_on_the_command_line_instead(
    dirs: Dirs,
    shop: Path,
) -> None:
    unconfirmed(dirs)
    async with Client(make_server(dirs, shop)) as client:
        _, before = await call(client, "server_info")
        first_use.choose(
            service.ConfigService(dirs),
            shop,
            "recommended",
            via=service.CLI,
            by="alice",
        )
        _, after = await call(client, "server_info")
    assert "NOT confirmed" in before
    assert "Gate profile: recommended, chosen by the user" in after
