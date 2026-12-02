# Copyright 2026 The Fachwerk authors. Released under the MIT license.
"""The tools beside the toolbox: notes (`memory_*`), the state of the server (`server_info`) and the manual on demand (`fachwerk_info`).

They are not methods of the toolbox: the notes live in the state folders of the server (`fachwerk_mcp.code.memory`), the other two describe the server itself.
`code_peers` of the earlier design (query another project read only) is not ported: every tool of this server takes a `project`, so a model can already read any
allowed project, and a second route into other projects would only add a tool and a way around the allow-list.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Annotated, Final

from pydantic import Field

from fachwerk_mcp.calls import toolbase
from fachwerk_mcp.code.memory import MemoryRequestError, MemoryStore
from fachwerk_mcp.toolsets.code import manual, status
from fachwerk_mcp.toolsets.code.runtime import REFUSED, CallFailedError

if TYPE_CHECKING:
    import threading
    from collections.abc import Callable

    from fachwerk_mcp.toolsets.base import Toolkit
    from fachwerk_mcp.toolsets.code.runtime import Caller, CodeRuntime, Work

NAME = Field(description="Name; `global/<name>` holds for all projects")
SELF_TEST = Field(
    description="also run a self test in a temporary copy (takes some seconds)"
)


def _memory_work(
    runtime: CodeRuntime, action: Callable[[MemoryStore], str]
) -> Callable[[Caller], Callable[[threading.Event, Work], str]]:
    """Return the work of a call that does something with the notes of the project; a refusal of the store becomes the answer for the model."""

    def make(caller: Caller) -> Callable[[threading.Event, Work], str]:
        dirs = runtime.state.dirs
        store = MemoryStore(dirs.project_state(caller.project.root), dirs.global_state)

        def work(_cancel: threading.Event, _record: Work) -> str:
            try:
                return action(store)
            except MemoryRequestError as error:
                raise CallFailedError(REFUSED, str(error)) from None

        return work

    return make


class ExtraTools:
    """The tools beside the toolbox; every public method is a tool (docstring = description, signature = schema)."""

    def __init__(self, runtime: CodeRuntime) -> None:
        """Bind the runtime that runs the calls."""
        self._runtime = runtime

    async def memory_list(self, project: str = "") -> str:
        """List the notes of this project and the global ones (`global/<name>`); notes last across conversations."""
        return await self._runtime.dispatch(
            "memory_list",
            "read",
            project,
            {},
            _memory_work(
                self._runtime,
                lambda s: "\n".join(e.line() for e in s.listing()) or "No notes yet.",
            ),
        )

    async def memory_read(self, name: Annotated[str, NAME], project: str = "") -> str:
        """Read a note."""
        return await self._runtime.dispatch(
            "memory_read",
            "read",
            project,
            {"name": name},
            _memory_work(self._runtime, lambda s: s.read(name)),
        )

    async def memory_write(
        self, name: Annotated[str, NAME], text: str, project: str = ""
    ) -> str:
        """Create or replace a note (Markdown, at most 20,000 characters, never secrets). It lives in the state folder of the user, not in the project."""
        return await self._runtime.dispatch(
            "memory_write",
            "write",
            project,
            {"name": name, "text": text},
            _memory_work(self._runtime, lambda s: s.write(name, text)),
            memory=True,
        )

    async def memory_edit(
        self, name: Annotated[str, NAME], old: str, new: str, project: str = ""
    ) -> str:
        """Replace a piece of text (exactly once) in a note."""
        return await self._runtime.dispatch(
            "memory_edit",
            "write",
            project,
            {"name": name, "old": old, "new": new},
            _memory_work(self._runtime, lambda s: s.edit(name, old, new)),
            memory=True,
        )

    async def memory_delete(self, name: Annotated[str, NAME], project: str = "") -> str:
        """Remove a note."""
        return await self._runtime.dispatch(
            "memory_delete",
            "write",
            project,
            {"name": name},
            _memory_work(self._runtime, lambda s: s.delete(name)),
            memory=True,
        )

    async def server_info(
        self,
        project: str = "",
        *,
        self_test: Annotated[bool, SELF_TEST] = False,
    ) -> str:
        """Show the state of the server: profile, tools, interpreter, checking tools, language servers (missing or degraded ones are named), sandbox, index, settings, limits."""
        runtime = self._runtime
        return await runtime.dispatch(
            "server_info",
            "read",
            project,
            {"self_test": self_test},
            lambda caller: lambda _cancel, _record: status.server_info(
                runtime, caller, self_test=self_test
            ),
        )

    async def fachwerk_info(self, topic: str = "", project: str = "") -> str:
        """Manual on demand. Without a topic: the list (tools, python, checks, memories, profiles, projects, limits, start)."""
        runtime = self._runtime
        if topic.strip().lower() != "start":
            return runtime.plain_call(
                "fachwerk_info",
                {"topic": topic},
                lambda: manual.answer(
                    topic, max_chars=toolbase.max_chars(), seconds=runtime.call_seconds
                ),
            )

        def make(caller: Caller) -> Callable[[threading.Event, Work], str]:
            def work(_cancel: threading.Event, _record: Work) -> str:
                return manual.answer(topic, runtime.box(caller).project_overview())

            return work

        return await runtime.dispatch(
            "fachwerk_info", "read", project, {"topic": topic}, make
        )


#: the extra tools and the level each needs
LEVELS: Final = {
    "memory_list": "read",
    "memory_read": "read",
    "memory_write": "write",
    "memory_edit": "write",
    "memory_delete": "write",
    "server_info": "read",
    "fachwerk_info": "read",
}


def register_extras(kit: Toolkit, runtime: CodeRuntime) -> None:
    """Register the memory tools, `server_info` and `fachwerk_info`."""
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
