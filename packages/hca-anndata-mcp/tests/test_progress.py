"""Progress notifications while a tool call runs."""

import os

import anyio
import pytest
from fastmcp import Client, FastMCP

from hca_anndata_mcp import progress
from hca_anndata_mcp.progress import ProgressMiddleware, progress_message, with_progress
from hca_anndata_mcp.scheduling import Registrar, Settings
from hca_anndata_mcp.server import mcp as real_server
from tests import worker_fixtures as fx


async def _ignore(elapsed: float) -> None:
    pass


@pytest.mark.asyncio
async def test_reports_until_the_call_ends_and_returns_its_result():
    reports: list[float] = []
    third = anyio.Event()

    async def report(elapsed: float) -> None:
        reports.append(elapsed)
        if len(reports) == 3:
            third.set()

    async def call() -> str:
        await third.wait()
        return "done"

    with anyio.fail_after(60):
        assert await with_progress(call, report, 0.001) == "done"
    assert len(reports) >= 3
    assert reports == sorted(set(reports))


@pytest.mark.asyncio
async def test_an_exception_arrives_unwrapped():
    error = ValueError("bad value")

    async def call() -> None:
        raise error

    with pytest.raises(ValueError) as raised, anyio.fail_after(60):
        await with_progress(call, _ignore, 60)
    assert raised.value is error


@pytest.mark.asyncio
async def test_cancelling_the_caller_cancels_the_call():
    ended = []

    async def call() -> None:
        try:
            await anyio.sleep_forever()
        finally:
            ended.append(True)

    with anyio.fail_after(60):
        async with anyio.create_task_group() as tg:
            tg.start_soon(with_progress, call, _ignore, 60)
            await anyio.wait_all_tasks_blocked()
            tg.cancel_scope.cancel()
    assert ended == [True]


@pytest.mark.asyncio
async def test_a_client_hears_progress_while_a_worker_is_busy(tmp_path, monkeypatch):
    monkeypatch.setattr(progress, "PROGRESS_SECONDS", 0.01)
    server = FastMCP("progress-tests")
    server.add_middleware(ProgressMiddleware())
    Registrar(server, Settings(2, 1, 2**30)).register(fx.rendezvous, kind="slow")
    fifo = tmp_path / "barrier"
    os.mkfifo(fifo)
    heard: list[tuple[float, str | None]] = []
    heard_two = anyio.Event()

    async def on_progress(value: float, total: float | None, message: str | None) -> None:
        heard.append((value, message))
        if len(heard) == 2:
            heard_two.set()

    async def release_after_two() -> None:
        await heard_two.wait()
        await anyio.to_thread.run_sync(fx.rendezvous, str(fifo), "write", abandon_on_cancel=True)

    with anyio.fail_after(60):
        async with Client(server) as client, anyio.create_task_group() as tg:
            tg.start_soon(release_after_two)
            args = {"fifo": str(fifo), "end": "read"}
            result = await client.call_tool("rendezvous", args, progress_handler=on_progress)
    assert result.data["pid"] != os.getpid()
    assert 0 < heard[0][0] < heard[1][0]
    assert heard[0][1] == "rendezvous: still running after 0 min"


def test_the_message_gives_the_minutes():
    assert progress_message("validate_schema", 300) == "validate_schema: still running after 5 min"


def test_the_server_sends_progress_every_minute():
    assert progress.PROGRESS_SECONDS == 60
    assert any(isinstance(m, ProgressMiddleware) for m in real_server.middleware)
