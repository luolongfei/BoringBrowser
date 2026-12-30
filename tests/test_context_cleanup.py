# SPDX-License-Identifier: GPL-3.0-only
"""Real loopback listeners, no upstream connection or external browser."""

import asyncio
import gc
import weakref
from unittest.mock import AsyncMock, Mock

import pytest

from boringbrowser import Driver, Error, Session
from boringbrowser.api import API
from boringbrowser.control import control, resume_resident
from boringbrowser.proxy import AuthSocks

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
        event, callback = ctx.once.call_args.args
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


async def test_paused_api_request_does_not_hold_other_instances(session):
    api = API(session.driver, None)
    ref = {"id": session.env, "instanceId": session.id}
    other = Session(
        session.driver,
        {**session.profile, "id": "unrelated"},
        "temporary",
        "fixed",
        None,
    )
    other.phase = "running"
    session.driver.running[other.env] = other
    retained = weakref.ref(other)
    ticket = await control(session, "request", {}, 60)
    paused = asyncio.create_task(api.dispatch("/v1/checkpoint", ref, "*"))
    try:
        await asyncio.sleep(0)
        assert session.phase == "paused"
        await other.stop()
        del other
        gc.collect()
        assert retained() is None
    finally:
        await control(session, "release", ticket, 60)
        await paused


async def expire_resident(session):
    await control(session, "request", {}, 60)
    task = asyncio.create_task(session.checkpoint())
    await asyncio.sleep(0)
    assert session.phase == "paused"
    session.paused_until = 0
    with pytest.raises(Error, match="control_expired"):
        await control(session, "heartbeat", {}, 60)
    with pytest.raises(Error, match="task_ended"):
        await task
    assert session.phase == "ended"


async def test_handoff_expiry_releases_remote_routes_only(session):
    api = API(session.driver, None)
    path = "/v1/context-route"
    session.browser = Mock(new_context=AsyncMock(return_value=Mock()))
    local = await session.new_context(PROXY)
    (ident,) = session.contexts
    ref = {"id": session.env, "instanceId": session.id}
    remote = await api.dispatch(path, {**ref, "proxy": PROXY}, "*")
    rid = remote["routeId"]
    listener = session.routes[rid].server
    assert listener.is_serving()
    await expire_resident(session)
    assert not listener.is_serving()
    assert session.id != ref["instanceId"]
    with pytest.raises(Error, match="instance_changed"):
        await api.dispatch(path + "/release", {**ref, "routeId": rid}, "*")
    resume_resident(session)
    await api.dispatch(
        path + "/release", {**ref, "instanceId": session.id, "routeId": ident}, "*"
    )
    assert list(session.routes) == [ident] and session.routes[ident].server.is_serving()
    assert session.contexts[ident] is local


async def test_late_remote_route_cannot_cross_handoff(session, monkeypatch):
    api = API(session.driver, None)
    ref = {"id": session.env, "instanceId": session.id, "proxy": PROXY}
    started, release = asyncio.Event(), asyncio.Event()
    original = AuthSocks.start
    listeners = []

    async def stalled(handle):
        route = await original(handle)
        listeners.append(handle.server)
        started.set()
        await release.wait()
        return route

    monkeypatch.setattr(AuthSocks, "start", stalled)
    pending = asyncio.create_task(api.dispatch("/v1/context-route", ref, "*"))
    try:
        await asyncio.wait_for(started.wait(), 3)
        await expire_resident(session)
        resume_resident(session)
    finally:
        release.set()
    with pytest.raises(Error, match="instance_changed"):
        await pending
    assert not session.routes and not listeners[0].is_serving()
