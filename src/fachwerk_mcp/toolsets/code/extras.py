# Copyright 2026 Manfred Kaiser. Released under the MIT license.
"""The tool beside the toolbox: `fachwerk`, the manual on demand and the state of the server (topics `info`, `status`, `settings`, `proposals`, `servers`).

They are not methods of the toolbox: they describe the server itself.
`code_peers` of the earlier design (query another project read only) is not ported: every tool of this server takes a `project`, so a model can already read any
allowed project, and a second route into other projects would only add a tool and a way around the allow-list.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Annotated, Final

from pydantic import Field

from fachwerk_mcp.calls import toolbase
from fachwerk_mcp.code import ty_guide
from fachwerk_mcp.toolsets.code import manual, status

if TYPE_CHECKING:
    import threading
    from collections.abc import Callable

    from fachwerk_mcp.toolsets.base import Toolkit
    from fachwerk_mcp.toolsets.code.config_tools import ConfigTools
    from fachwerk_mcp.toolsets.code.runtime import Caller, CodeRuntime, Work

SELF_TEST = Field(
    description="also run a self test in a temporary copy (takes some seconds)"
)
TOPIC = Field(
    description="a manual topic (tools, python, checks, profiles, projects, limits, start, setup), or: info (profile, tools, interpreter, checking tools, language servers, index, settings, limits), status (is ty set up, what is missing), settings (effective settings, their source, open questions), proposals (proposals for settings), servers (the language servers)"
)
RESTART = Field(
    description="with topic servers: all, types or lint starts those language servers again; empty shows their state"
)


class ExtraTools:
    """The tool beside the toolbox: `fachwerk`, the manual and the state of the server; every public method is a tool (docstring = description, signature = schema)."""

    def __init__(self, runtime: CodeRuntime, config: ConfigTools) -> None:
        """Bind the runtime that runs the calls and the tools of the settings that answer two topics."""
        self._runtime = runtime
        self._config = config

    async def fachwerk(
        self,
        topic: Annotated[str, TOPIC] = "",
        project: str = "",
        restart: Annotated[str, RESTART] = "",
        *,
        self_test: Annotated[bool, SELF_TEST] = False,
    ) -> str:
        """Show the manual and the state of this server: how the tools work, what is set up, what is degraded. Without a topic: the list of topics."""
        key = topic.strip().lower()
        if key == "info":
            return await self._info(project, self_test=self_test)
        if key == "status":
            return await self._status(project)
        if key == "settings":
            return await self._config.settings(project)
        if key == "proposals":
            return await self._config.proposals(project)
        if key == "servers":
            return await self._servers(project, restart)
        return await self._manual(topic, project)

    async def _info(self, project: str, *, self_test: bool) -> str:
        """Show the state of the server: profile, tools, interpreter, checking tools, language servers, index, settings, limits."""
        runtime = self._runtime
        listing = "" if project else runtime.projects_text()
        if listing:
            return runtime.plain_call("fachwerk", {"topic": "info"}, lambda: listing)
        return await runtime.dispatch(
            "fachwerk",
            "read",
            project,
            {"topic": "info", "self_test": self_test},
            lambda caller: lambda _cancel, _record: status.server_info(
                runtime, caller, self_test=self_test
            ),
        )

    async def _status(self, project: str) -> str:
        """Show whether ty is set up for the project (program, version, configuration, environment, rules) and what is still missing."""
        runtime = self._runtime

        def report(caller: Caller) -> Callable[[threading.Event, Work], str]:
            def work(_cancel: threading.Event, _record: Work) -> str:
                setup = runtime.ty_setup(caller.project.root)
                return ty_guide.status_text(setup, ty_guide.live_checks(setup))

            return work

        return await runtime.dispatch(
            "fachwerk", "read", project, {"topic": "status"}, report
        )

    async def _servers(self, project: str, restart: str) -> str:
        """Show the language servers of the project, and start the ones named in `restart` again."""
        runtime = self._runtime

        def make(caller: Caller) -> Callable[[threading.Event, Work], str]:
            def work(_cancel: threading.Event, _record: Work) -> str:
                wanted = restart.strip().lower()
                return runtime.box(caller).restart_language_server(
                    wanted or "all", restart=bool(wanted)
                )

            return work

        return await runtime.dispatch(
            "fachwerk", "read", project, {"topic": "servers", "restart": restart}, make
        )

    async def _manual(self, topic: str, project: str) -> str:
        """Answer a topic of the manual; `start` and `setup` need the project."""
        runtime = self._runtime
        key = topic.strip().lower()
        if key not in {"start", "setup"}:
            return runtime.plain_call(
                "fachwerk",
                {"topic": topic},
                lambda: manual.answer(
                    topic, max_chars=toolbase.max_chars(), seconds=runtime.call_seconds
                ),
            )

        def make(caller: Caller) -> Callable[[threading.Event, Work], str]:
            def work(_cancel: threading.Event, _record: Work) -> str:
                if key == "setup":
                    return ty_guide.setup_guide(runtime.ty_setup(caller.project.root))
                return manual.answer(topic, runtime.box(caller).project_overview())

            return work

        return await runtime.dispatch(
            "fachwerk", "read", project, {"topic": topic}, make
        )


#: the extra tools and the level each needs
LEVELS: Final = {"fachwerk": "read"}


def register_extras(kit: Toolkit, runtime: CodeRuntime, config: ConfigTools) -> None:
    """Register `fachwerk`, the manual and the state of the server; `config` answers the topics about the settings."""
    tools = ExtraTools(runtime, config)
    for name, level in LEVELS.items():
        function = getattr(tools, name)
        kit.add(
            function,
            name=name,
            level=level,
            description=function.__doc__ or "",
            read_only=level == "read",
        )
        runtime.tools[name] = level
