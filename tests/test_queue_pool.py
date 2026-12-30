# SPDX-License-Identifier: GPL-3.0-only
"""Long instance waits cannot monopolize either hop of the HTTP control path."""

import asyncio
import tempfile
from contextlib import AsyncExitStack, asynccontextmanager
from pathlib import Path

import pytest
from aiohttp import BaseConnector, web

from boringbrowser import Client, Driver, Session
from boringbrowser.control import control
from boringbrowser.server import frontend, supervise

# Keep the actual request count while fitting the macOS 256-descriptor limit.
POOL = 4
REQUESTS = 100


@pytest.fixture
async def backend(monkeypatch):
    connect = BaseConnector.__init__

    def small_pool(self, **kwargs):
        connect(self, **{**kwargs, "limit": POOL})

    async def ready(*args):
        pass

    async def opened(session, *args):
        session.phase = "running"

    monkeypatch.setattr(BaseConnector, "__init__", small_pool)
    monkeypatch.setattr(Driver, "_ensure_runtime", ready)
    monkeypatch.setattr(Session, "_open", opened)
    with tempfile.TemporaryDirectory(dir="/tmp") as root:
        sock = Path(root) / "run" / "driver.sock"
        async with supervise(root, sock, {"one": "*", "two": "*"}, port=0) as service:
            try:
                yield service.driver, sock
            finally:
                # Wake any remaining waits even when a control request timed out.
                await service.driver.close()


@asynccontextmanager
async def gateway(sock):
    runner = web.AppRunner(frontend(sock), access_log=None, shutdown_timeout=0.15)
    await runner.setup()
    try:
        await web.TCPSite(runner, "127.0.0.1", 0).start()
        yield f"http://127.0.0.1:{runner.addresses[0][1]}"
    finally:
        await runner.cleanup()


async def wait_for_queue(driver, count):
    async with asyncio.timeout(4):
        while driver._waiters != count:
            await asyncio.sleep(0.005)


@asynccontextmanager
async def full_pool(driver, client, env):
    jobs = [
        asyncio.create_task(client.launch(env, wait_ms=20000)) for _ in range(REQUESTS)
    ]
    try:
        await wait_for_queue(driver, POOL)
        assert all(not job.done() for job in jobs)
        yield
    finally:
        for job in jobs:
            job.cancel()
        await asyncio.gather(*jobs, return_exceptions=True)


@pytest.mark.parametrize("same_client", [True, False])
async def test_full_pools_still_serve_health_and_stop(backend, same_client):
    driver, sock = backend
    owner = await driver.launch(driver.configure(mode="temporary"))
    # Stop a second instance so the queue remains full for both assertions.
    second = await driver.launch(driver.configure(mode="temporary"))
    async with (
        gateway(sock) as url,
        Client(url, "one") as client,
        Client(url, "two") as other,
        full_pool(driver, client, owner.env),
        asyncio.timeout(2),
    ):
        control = client if same_client else other
        assert await control.call("/v1/health") == {"ok": True}
        await control.stop(second.info())
        assert second.closed.is_set()
        assert driver.running == {owner.env: owner}
        assert driver._waiters == POOL


async def test_checkpoint_pool_works_alongside_starts_and_controls(
    backend, monkeypatch
):
    driver, sock = backend
    owner = await driver.launch(driver.configure(mode="resident"))
    ticket = await control(owner, "request", {}, 30)
    wait = owner.ready.wait
    paused = asyncio.Event()
    arrivals = 0

    async def count_pauses():
        nonlocal arrivals
        arrivals += 1
        if arrivals == POOL:
            paused.set()
        return await wait()

    monkeypatch.setattr(owner.ready, "wait", count_pauses)
    async with (
        gateway(sock) as url,
        Client(url, "one") as client,
        full_pool(driver, client, owner.env),
        asyncio.timeout(4),
        asyncio.TaskGroup() as group,
    ):
        for _ in range(POOL):
            group.create_task(client.checkpoint(owner.info()))
        await paused.wait()
        assert owner.phase == "paused"
        assert await client.instances() == [owner.info()]
        await control(owner, "release", ticket, 30)
    assert owner.phase == "running"


async def test_restart_while_pools_full_keeps_current_owner(backend):
    driver, sock = backend
    owner = await driver.launch(driver.configure(mode="resident"))
    # Stop the gateway with live requests, before closing the HTTP client.
    async with AsyncExitStack() as requests:
        async with gateway(sock) as url:
            client = await requests.enter_async_context(Client(url, "one"))
            await requests.enter_async_context(full_pool(driver, client, owner.env))
        await wait_for_queue(driver, 0)
    async with gateway(sock) as url, Client(url, "two") as client:
        assert driver.running == {owner.env: owner}
        assert await client.instances() == [owner.info()]
        await client.stop(owner.info())
        assert not driver.running
