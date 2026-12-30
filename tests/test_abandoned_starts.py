# SPDX-License-Identifier: GPL-3.0-only
"""A broken public request must not leave a launch queued in the driver."""

import asyncio
import tempfile
from contextlib import asynccontextmanager
from pathlib import Path

import pytest
from aiohttp import web

from boringbrowser import Client, Driver, Session
from boringbrowser.server import frontend, supervise


@asynccontextmanager
async def gateway(sock):
    # TestServer enables handler cancellation by default. Exercise the normal
    # AppRunner defaults here so both TCP and Unix hop settings are tested.
    runner = web.AppRunner(frontend(sock), access_log=None, shutdown_timeout=0.25)
    await runner.setup()
    try:
        await web.TCPSite(runner, "127.0.0.1", 0).start()
        yield f"http://127.0.0.1:{runner.addresses[0][1]}"
    finally:
        await runner.cleanup()


@pytest.fixture
async def service(monkeypatch):
    opened = []

    async def dummy(*a):
        pass

    async def opened_session(s, *a):
        opened.append(s.id)
        s.phase = "running"

    monkeypatch.setattr(Driver, "_ensure_runtime", dummy)
    monkeypatch.setattr(Session, "_open", opened_session)
    with tempfile.TemporaryDirectory(dir="/tmp") as tmp:
        sock = Path(tmp) / "run" / "driver.sock"
        async with supervise(tmp, sock, {"one": "*", "two": "*"}, port=0) as api:
            yield api, sock, opened


async def wait_until(predicate):
    async with asyncio.timeout(3):
        while not predicate():
            await asyncio.sleep(0.01)


@pytest.mark.parametrize("operation", ["launch", "compat", "scope", "capacity"])
async def test_abandoned_request_leaves_no_waiter(operation, service):
    api, sock, opened = service
    drv = api.driver
    key = drv.configure(mode="temporary", startup={"waitMs": 3600000})
    if operation == "capacity":
        drv.max_instances = 1
        drv._capacity = asyncio.Event()
    owner = await drv.launch(None if operation == "capacity" else key)
    async with gateway(sock) as url, Client(url, "one") as client:

        async def request():
            if operation == "compat":
                return await client.call("/browser/open", id=key, queue=True)
            if operation == "scope":
                async with client.task(key):
                    pytest.fail("Unowned task started")
            return await client.launch(key)

        task = asyncio.create_task(request())
        try:
            await wait_until(lambda: drv._waiters == 1)
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await asyncio.wait_for(task, timeout=1)
            await wait_until(lambda: drv._waiters == 0)
            assert not api.queued_starts.locked()
            assert opened == [owner.id] and not owner.stopping
        finally:
            await owner.stop()
            await asyncio.gather(task, return_exceptions=True)
        assert not drv.running and not list(drv.store.root.glob("bb-*"))
    assert opened == [owner.id]


async def test_same_scope_second_request_still_starts_and_survives_api_restart(service):
    api, sock, opened = service
    drv = api.driver
    key = drv.configure(mode="temporary")
    original = await drv.launch(key)
    async with gateway(sock) as url, Client(url, "one") as a, Client(url, "two") as b:
        first = asyncio.create_task(a.launch(key, wait_ms=20000))
        second = asyncio.create_task(b.launch(key, wait_ms=20000))
        try:
            await wait_until(lambda: drv._waiters == 2)
            first.cancel()
            with pytest.raises(asyncio.CancelledError):
                await first
            await wait_until(lambda: drv._waiters == 1)
            await original.stop()
            response = await asyncio.wait_for(second, timeout=3)
        finally:
            for t in (first, second):
                t.cancel()
            await asyncio.gather(first, second, return_exceptions=True)
    assert opened == [original.id, response["instanceId"]]
    assert drv.running[key].id == response["instanceId"]
    async with gateway(sock) as url, Client(url, "two") as b:
        await b.stop(response)
    assert not drv.running


async def test_disconnect_joins_launch_rollback(service, monkeypatch):
    api, sock, opened = service
    drv = api.driver
    entered = asyncio.Event()
    release = asyncio.Event()
    cleaned = []

    async def starting(s, *a):
        opened.append(s.id)
        s.stack.callback(cleaned.append, s.id)
        entered.set()
        await release.wait()

    monkeypatch.setattr(Session, "_open", starting)
    key = drv.configure(mode="temporary")
    async with gateway(sock) as url, Client(url, "one") as client:
        task = asyncio.create_task(client.launch(key))
        try:
            await wait_until(entered.is_set)
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
            await wait_until(lambda: key not in drv.running)
            assert cleaned == opened and len(cleaned) == 1
            assert not drv._opening and not list(drv.store.root.glob("bb-*"))
        finally:
            release.set()
            await asyncio.gather(task, return_exceptions=True)
