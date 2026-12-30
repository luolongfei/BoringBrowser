# SPDX-License-Identifier: GPL-3.0-only
"""Hold a resource reply until the caller has already cancelled."""

import asyncio
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from boringbrowser import Driver, Session
from boringbrowser.api import API
from boringbrowser.client import RemoteSession
from boringbrowser.proxy import AuthSocks

PROXY = {"server": "socks5://127.0.0.1:1", "username": "test", "password": "test"}


class Gate:
    def __init__(self):
        self.entered = asyncio.Event()
        self.respond = asyncio.Event()

    async def hold(self):
        self.entered.set()
        await self.respond.wait()

    async def cancel(self, operation):
        async with asyncio.timeout(10):
            job = asyncio.create_task(operation)
            await self.entered.wait()
            job.cancel("first")
            await asyncio.sleep(0)
            job.cancel("again")
            self.respond.set()
            with pytest.raises(asyncio.CancelledError, match="first"):
                await job


@pytest.mark.parametrize("remote", [False, True])
@pytest.mark.parametrize("fail", [None, "create", "close", "route"])
async def test_context_and_route_cancel(tmp_path, remote, fail, monkeypatch):
    async with Driver(tmp_path, idle_seconds=60) as driver:
        env = driver.configure()
        session = Session(
            driver, driver.store.data["profiles"][env], "resident", "fixed", None
        )
        driver.running[env] = session
        session.phase = "running"
        gate = Gate()
        close = AsyncMock(side_effect=RuntimeError if fail == "close" else None)
        listeners = []

        async def hold(route=None):
            if route is None:
                (route,) = session.routes.values()
            listeners.append(route.server)
            assert route.server.is_serving()
            await gate.hold()

        if fail == "route" and not remote:
            start = AuthSocks.start

            async def delayed(route):
                result = await start(route)
                await hold(route)
                return result

            monkeypatch.setattr(AuthSocks, "start", delayed)

        async def create(**kwargs):
            await hold()
            if fail == "create":
                raise RuntimeError()
            return SimpleNamespace(close=close)

        async def call(path, **data):
            reply = await API(driver, None).dispatch(path, data, ["default"])
            if fail == "route" and path == "/v1/context-route":
                await hold()
            return reply

        session.browser = SimpleNamespace(contexts=[object()], new_context=create)
        target = (
            RemoteSession(SimpleNamespace(call=call), session.info(), session.browser)
            if remote
            else session
        )
        await gate.cancel(target.new_context(PROXY))
        assert close.await_count == int(fail not in ("create", "route"))
        assert not session.contexts and not session.routes
        assert not listeners[0].is_serving()


@pytest.mark.parametrize("mode", ["temporary", "persistent"])
async def test_launch_cleanup_precedes_directory_release(tmp_path, mode):
    gate = Gate()
    writes = []

    async def launch(directory, **kwargs):
        async def close():
            # Chromium may write profile data while shutting down.
            path = Path(directory) / "Default"
            path.mkdir(parents=True)
            writes.append(path)
            raise RuntimeError()

        await gate.hold()
        return SimpleNamespace(close=close)

    async with Driver(tmp_path, idle_seconds=60) as driver:
        driver.pw = SimpleNamespace(
            chromium=SimpleNamespace(launch_persistent_context=launch), stop=AsyncMock()
        )
        env = driver.configure(mode=mode)
        await gate.cancel(driver.launch(env))
        assert not driver.running and not driver._opening
        assert len(writes) == 1 and writes[0].exists() == (mode == "persistent")
        assert not list(tmp_path.glob("bb-*"))


async def test_real_cancelled_context_is_gone(tmp_path, monkeypatch):
    async with Driver(tmp_path) as driver, await driver.launch() as session:
        gate = Gate()
        create = session.browser.new_context

        async def delayed(**kwargs):
            context = await create(**kwargs)
            await gate.hold()
            return context

        monkeypatch.setattr(session.browser, "new_context", delayed)
        await gate.cancel(session.new_context())
        assert session.browser.contexts == [session.context]
        assert await session.page.evaluate("2+2") == 4


async def test_cancelled_stop_finishes_before_unlock(tmp_path):
    async with Driver(tmp_path) as driver:
        gate = Gate()
        env = driver.configure(mode="temporary")
        session = await driver.launch(env)
        session.stack.push_async_callback(gate.hold)
        await gate.cancel(session.stop())
        assert session.closed.is_set() and not session.browser.is_connected()
        assert not driver.running and not list(tmp_path.glob("bb-*"))
        async with await driver.launch(env) as replacement:
            assert replacement.id != session.id
