# SPDX-License-Identifier: GPL-3.0-only
"""Real loopback listeners, no upstream connection or external browser."""

import asyncio
from unittest.mock import AsyncMock, Mock

import pytest

from boringbrowser import Driver, Error, Session
from boringbrowser.api import API

PROXY = {"server": "socks5://127.0.0.1:1", "username": "test", "password": "test"}


@pytest.fixture
async def session(tmp_path):
    driver = Driver(tmp_path)
    try:
        env = driver.configure()
        profile = driver.store.data["profiles"][env]
        item = Session(driver, profile, "resident", "fixed", None)
        driver.running[env] = item
        item.phase = "running"
        yield item
    finally:
        await driver.close()


@pytest.mark.parametrize("fail", [False, True])
async def test_new_context_releases_listener(session, fail):
    listeners = []

    async def create(**kwargs):
        (route,) = session.routes.values()
        listeners.append(route.server)
        assert route.server.is_serving()
        if fail:
            raise RuntimeError("context failed")
        return Mock()

    session.browser = Mock(new_context=AsyncMock(side_effect=create))
    if fail:
        with pytest.raises(RuntimeError, match="context failed"):
            await session.new_context(PROXY)
    else:
        ctx = await session.new_context(PROXY)
        event, callback = ctx.on.call_args.args
        assert event == "close"
        callback(ctx)
        await asyncio.gather(*session.driver.tasks)
    assert not session.routes and not session.contexts
    assert not listeners[0].is_serving()


async def test_remote_route_scope_and_release(session):
    api = API(session.driver, None)
    ref = {"id": session.env, "instanceId": session.id}
    path = "/v1/context-route"
    request = {**ref, "proxy": PROXY}
    route = await api.dispatch(path, request, ["default"])
    rid = route["routeId"]
    release = {**ref, "routeId": rid}
    listener = session.routes[rid].server
    for endpoint, payload in ((path, request), (path + "/release", release)):
        with pytest.raises(Error, match="not_found"):
            await api.dispatch(endpoint, payload, ["other"])
        with pytest.raises(Error, match="instance_changed"):
            await api.dispatch(
                endpoint, {**payload, "instanceId": "stale"}, ["default"]
            )
    assert list(session.routes) == [rid] and listener.is_serving()
    for _ in range(2):
        await api.dispatch(path + "/release", release, ["default"])
    assert not session.routes and not listener.is_serving()

    # A client may disconnect before it releases its next route.
    await api.dispatch(path, request, ["default"])
    (orphan,) = session.routes.values()
    await session.stop()
    assert not session.routes and not orphan.server.is_serving()
