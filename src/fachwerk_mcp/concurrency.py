# Copyright 2026 The Fachwerk authors. Released under the MIT license.
"""Running blocking work for a tool call without losing cancellation.

The SDK waits for a worker thread to finish before it reports a cancelled request, and it
cannot stop the thread. `run_cancellable` hands the blocking function a `threading.Event`
that is set the moment the request is cancelled, so long work can stop early.
"""

from __future__ import annotations

import functools
import threading
from typing import TYPE_CHECKING, Concatenate

import anyio
import anyio.to_thread

if TYPE_CHECKING:
    from collections.abc import Callable


async def run_cancellable[**P, T](
    function: Callable[Concatenate[threading.Event, P], T],
    *args: P.args,
    **kwargs: P.kwargs,
) -> T:
    """Run `function(cancel, *args, **kwargs)` in a worker thread.

    `cancel` is set as soon as the awaiting task is cancelled; the function is expected to
    check it between steps and return early. The result of a cancelled call is discarded by
    the SDK. An exception of the function reaches the caller as itself, not wrapped in an exception group.
    """
    cancel = threading.Event()
    done: list[T] = []

    async def watch() -> None:
        try:
            await anyio.sleep_forever()
        finally:
            # Runs on cancellation, and when the call ends normally (harmless then).
            cancel.set()

    try:
        async with anyio.create_task_group() as group:
            group.start_soon(watch)
            try:
                done.append(
                    await anyio.to_thread.run_sync(
                        functools.partial(function, cancel, *args, **kwargs)
                    )
                )
            finally:
                group.cancel_scope.cancel()
    except BaseExceptionGroup as error:
        # The task group wraps what the function raised; the caller wants the exception itself.
        if len(error.exceptions) == 1:
            raise error.exceptions[0] from None
        raise
    return done[0]
