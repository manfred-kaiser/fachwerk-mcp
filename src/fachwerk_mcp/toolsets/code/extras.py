# Copyright 2026 Manfred Kaiser. Released under the MIT license.
"""The tools beside the toolbox: the state of the server (`server_info`, `setup_status`) and the manual on demand (`fachwerk_info`).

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
    from fachwerk_mcp.toolsets.code.runtime import Caller, CodeRuntime, Work

SELF_TEST = Field(
    description="also run a self test in a temporary copy (takes some seconds)"
)


class ExtraTools:
    """The tools beside the toolbox; every public method is a tool (docstring = description, signature = schema)."""

    def __init__(self, runtime: CodeRuntime) -> None:
        """Bind the runtime that runs the calls."""
        self._runtime = runtime

    async def server_info(
        self,
        project: str = "",
        *,
        self_test: Annotated[bool, SELF_TEST] = False,
    ) -> str:
        """Show the state of the server: profile, tools, interpreter, checking tools, language servers (missing or degraded ones are named), index, settings, limits."""
        runtime = self._runtime
        listing = "" if project else runtime.projects_text()
        if listing:
            return runtime.plain_call("server_info", {}, lambda: listing)
        return await runtime.dispatch(
            "server_info",
            "read",
            project,
            {"self_test": self_test},
            lambda caller: lambda _cancel, _record: status.server_info(
                runtime, caller, self_test=self_test
            ),
        )

    async def setup_status(self, project: str = "") -> str:
        """Show whether ty is set up for the project (program, version, configuration, environment, rules) and what is still missing. Without ty the server refuses every other tool."""
        runtime = self._runtime

        def report(caller: Caller) -> Callable[[threading.Event, Work], str]:
            def work(_cancel: threading.Event, _record: Work) -> str:
                setup = runtime.ty_setup(caller.project.root)
                return ty_guide.status_text(setup, ty_guide.live_checks(setup))

            return work

        return await runtime.dispatch("setup_status", "read", project, {}, report)

    async def fachwerk_info(self, topic: str = "", project: str = "") -> str:
        """Manual on demand. Without a topic: the list (tools, python, checks, profiles, projects, limits, start)."""
        runtime = self._runtime
        if topic.strip().lower() not in {"start", "setup"}:
            return runtime.plain_call(
                "fachwerk_info",
                {"topic": topic},
                lambda: manual.answer(
                    topic, max_chars=toolbase.max_chars(), seconds=runtime.call_seconds
                ),
            )

        def make(caller: Caller) -> Callable[[threading.Event, Work], str]:
            def work(_cancel: threading.Event, _record: Work) -> str:
                if topic.strip().lower() == "setup":
                    return ty_guide.setup_guide(runtime.ty_setup(caller.project.root))
                return manual.answer(topic, runtime.box(caller).project_overview())

            return work

        return await runtime.dispatch(
            "fachwerk_info", "read", project, {"topic": topic}, make
        )


#: the extra tools and the level each needs
LEVELS: Final = {
    "server_info": "read",
    "setup_status": "read",
    "fachwerk_info": "read",
}


def register_extras(kit: Toolkit, runtime: CodeRuntime) -> None:
    """Register `server_info`, `setup_status` and `fachwerk_info`."""
    tools = ExtraTools(runtime)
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
