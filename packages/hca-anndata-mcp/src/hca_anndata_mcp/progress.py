"""Tell the client that a tool call is still running, so that a long call is not taken for a hung one.

The rule is in ``docs/anndata-mcp-concurrency-contract.md``.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import TYPE_CHECKING, Any

import anyio
from fastmcp.server.middleware import Middleware

if TYPE_CHECKING:
    from fastmcp.server.middleware import CallNext, MiddlewareContext
    from fastmcp.tools.tool import ToolResult
    from mcp.types import CallToolRequestParams

PROGRESS_SECONDS = 60.0


async def with_progress(
    call: Callable[[], Awaitable[Any]], report: Callable[[float], Awaitable[None]], every: float
) -> Any:
    """Await ``call``, awaiting ``report(seconds elapsed)`` after every ``every`` seconds until it ends.

    Whatever ``call`` raises propagates unchanged.
    """

    async def beat() -> None:
        start = anyio.current_time()
        while True:
            await anyio.sleep(every)
            await report(anyio.current_time() - start)

    result: Any = None
    failure: Exception | None = None
    async with anyio.create_task_group() as tg:
        tg.start_soon(beat)
        # Raised inside the task group, it would reach the caller wrapped in an ExceptionGroup.
        try:
            result = await call()
        except Exception as exc:
            failure = exc
        tg.cancel_scope.cancel()
    if failure is not None:
        raise failure
    return result


def progress_message(tool_name: str, elapsed: float) -> str:
    """What the client shows after ``elapsed`` seconds."""
    return f"{tool_name}: still running after {elapsed / 60:.0f} min"


class ProgressMiddleware(Middleware):
    """Sends a progress notification every ``PROGRESS_SECONDS`` while a tool call waits or runs.

    Writes block the event loop, so nothing is sent for any call until the last queued one ends.
    """

    async def on_call_tool(
        self, context: MiddlewareContext[CallToolRequestParams], call_next: CallNext[CallToolRequestParams, ToolResult]
    ) -> ToolResult:
        ctx = context.fastmcp_context
        assert ctx is not None  # FastMCP sets it for every tool call

        async def report(elapsed: float) -> None:
            await ctx.report_progress(elapsed, message=progress_message(context.message.name, elapsed))

        return await with_progress(lambda: call_next(context), report, PROGRESS_SECONDS)
