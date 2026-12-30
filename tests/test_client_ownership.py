# SPDX-License-Identifier: GPL-3.0-only
"""Remote sessions own their original CDP attachment and task generation."""

import asyncio
import tempfile
from contextlib import asynccontextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, Mock, call

import pytest
from aiohttp import ClientSession, TCPConnector, web
from aiohttp.test_utils import TestServer
from playwright.async_api import BrowserType

from boringbrowser import Client, Error
from boringbrowser.client import RemoteSession
from boringbrowser.server import frontend, supervise

OWNER = {"id": "local", "instanceId": "first"}
OTHER = {"id": "other", "instanceId": "next"}
PROXY = {"server": "socks5://127.0.0.1:1", "username": "test", "password": "example"}


@pytest.fixture
async def remote(tmp_path):
    with tempfile.TemporaryDirectory(prefix="bb-owner-", dir="/tmp") as directory:
        sock = Path(directory) / "driver.sock"
        async with (
            supervise(tmp_path, sock, {"demo": "*"}, port=0) as service,
            TestServer(frontend(sock)) as server,
            Client(server.make_url("/"), "demo") as client,
        ):
            env = (await client.create(name="local", mode="temporary"))["id"]
            yield service.driver, client, env


async def test_replaced_instance_survives_old_scope_exit(remote):
    driver, client, env = remote
    failed = RuntimeError("original")
    with pytest.raises(RuntimeError) as error:
        async with client.task(env) as stale:
            assert "ws" not in stale.info
            await client.stop(stale.info)
            replacement = await client.launch(env)
            stale.info.update(replacement)
            with pytest.raises(Error, match="instance_changed"):
                await client.stop(stale.info)
            raise failed
    assert error.value is failed
    assert driver.running[env].id == replacement["instanceId"]
    assert driver.running[env].browser.is_connected()
    await client.stop(replacement)


async def test_cancel_during_cdp_handshake_releases_own_browser(remote, monkeypatch):
    driver, client, env = remote
    connect = BrowserType.connect_over_cdp
    attached = asyncio.Event()
    resume = asyncio.Event()
    browsers = []

    async def delay(*args, **kwargs):
        browser = await connect(*args, **kwargs)
        browsers.append(browser)
        attached.set()
        await resume.wait()
        return browser

    async def work():
        async with client.task(env, mode="resident"):
            pytest.fail("the cancelled task may not run")

    monkeypatch.setattr(BrowserType, "connect_over_cdp", delay)
    async with asyncio.timeout(20):
        job = asyncio.create_task(work())
        try:
            await attached.wait()
            job.cancel("first")
            await asyncio.sleep(0)
            job.cancel("second")
        finally:
            resume.set()
        with pytest.raises(asyncio.CancelledError, match="first"):
            await job
    assert len(browsers) == 1 and not browsers[0].is_connected()
    assert not driver.running


async def test_closed_context_reply_releases_remote_route(remote, monkeypatch):
    driver, client, env = remote
    async with client.task(env) as session:
        create = session.browser.new_context

        async def delayed(**kwargs):
            ctx = await create(**kwargs)
            await ctx.close()
            return ctx

        monkeypatch.setattr(session.browser, "new_context", delayed)
        with pytest.raises(Error, match="task_ended"):
            await session.new_context(PROXY)
        assert not driver.running[env].routes
        assert session.browser.contexts == [session.context]


@pytest.mark.parametrize("reply", [None, OTHER, {"id": "local", "instanceId": ""}])
async def test_invalid_receipt_never_authorizes_a_shutdown(reply):
    client = Client("http://127.0.0.1", "demo")
    client.call = AsyncMock(return_value=reply)
    with pytest.raises(Error, match="invalid_response"):
        async with client.task("local"):
            pytest.fail("invalid launch")
    client.call.assert_awaited_once_with(
        "/v1/start", id="local", requireAttachment=True
    )
    with pytest.raises(Error, match="invalid_response"):
        await client.connect("local")
    client.call.return_value = OWNER
    with pytest.raises(Error, match="instance_changed"):
        await client.connect("local", instance_id="other")


async def test_nested_scope_cleanup_preserves_the_first_failure(remote):
    driver, client, env = remote
    peer = (await client.create(name="peer", mode="temporary"))["id"]
    async with client.task(env) as first:
        fail = ValueError("peer task")
        with pytest.raises(ValueError) as caught:
            async with client.task(peer) as second:
                second.info.update(first.info)
                second.browser = first.browser
                second.context = first.context
                raise fail
        assert caught.value is fail
        assert list(driver.running) == [env]
        assert first.browser.is_connected()
        assert (await first.checkpoint())["state"] == "running"
    assert not driver.running


async def test_only_scoped_launch_requires_an_attachment_and_keeps_primary():
    client = Client("http://127.0.0.1", "demo")
    client.call = AsyncMock(return_value=dict(OWNER))

    @asynccontextmanager
    async def attach(info):
        yield info

    client.attach = attach
    primary = RuntimeError("task failed")
    close = client.close

    async def fail_close():
        await close()
        raise ValueError("cleanup failed")

    client.close = fail_close
    with pytest.raises(RuntimeError) as caught:
        async with client:
            await client.launch("local")
            async with client.task("local", requireAttachment=False, wait_ms=100):
                raise primary
    assert caught.value is primary
    assert client.call.await_args_list == [
        call("/v1/start", id="local"),
        call("/v1/start", id="local", requireAttachment=True, wait_ms=100),
        call("/v1/finish", **OWNER),
    ]
    assert client._http is None


async def test_scoped_routes_and_commands_ignore_public_snapshot_mutations():
    client = Client("http://127.0.0.1", "demo")
    route = {"server": PROXY["server"], "routeId": "route"}
    client.call = AsyncMock(return_value=route)
    info = {**OWNER, "size": [960, 540], "preferences": {"locale": "en-US"}}
    context = Mock(is_closed=Mock(return_value=False))
    browser = Mock(contexts=[object()], new_context=AsyncMock(return_value=context))
    endpoints = {
        "ws": "ws://host/receipt",
        "http": "host/receipt",
        "httpUrl": "http://host/receipt",
    }
    info.update(endpoints)
    session = RemoteSession(client, info, browser)
    assert not (endpoints.keys() & session.info.keys())
    assert endpoints.items() <= info.items()
    session.info.update(OTHER)
    session.info["size"][0] = 1200
    session.info["preferences"]["locale"] = "zh-CN"
    session.browser = Mock(contexts=[object()], new_context=AsyncMock())
    session.client = AsyncMock()
    await session.resources()
    await session.checkpoint()
    await client.finish(session.info)
    await client.stop(session)
    ctx = await session.new_context(PROXY)
    assert ctx is context
    session.browser.new_context.assert_not_called()
    assert browser.new_context.await_args.kwargs["viewport"] == {
        "width": 960,
        "height": 540,
    }
    assert browser.new_context.await_args.kwargs["locale"] == "en-US"
    event, release = ctx.once.call_args.args
    assert event == "close"
    session.info = {}
    await release()
    assert client.call.await_args_list == [
        call("/v1/instances/resources", **OWNER),
        call("/v1/checkpoint", **OWNER),
        call("/v1/finish", **OWNER),
        call("/v1/stop", **OWNER),
        call("/v1/context-route", **OWNER, proxy=PROXY),
        call("/v1/context-route/release", **OWNER, routeId="route"),
    ]


async def test_attachment_preserves_primary_error_and_closes_both_layers(monkeypatch):
    client = Client("http://127.0.0.1", "demo")
    info = {**OWNER, "ws": "ws://127.0.0.1:1/example"}
    browser = Mock(
        contexts=[object()],
        is_connected=Mock(return_value=True),
        close=AsyncMock(side_effect=RuntimeError("close failed")),
    )
    stopped = Mock()

    @asynccontextmanager
    async def runtime():
        try:
            yield SimpleNamespace(
                chromium=SimpleNamespace(
                    connect_over_cdp=AsyncMock(return_value=browser)
                )
            )
        finally:
            stopped()

    monkeypatch.setattr("playwright.async_api.async_playwright", runtime)
    client.launch = AsyncMock(return_value=info)
    client.finish = AsyncMock(side_effect=Error("cleanup_failed"))
    primary = LookupError("task failed")
    with pytest.raises(LookupError) as raised:
        async with client.task("local") as session:
            session.info.update(OTHER)
            raise primary
    assert raised.value is primary
    client.finish.assert_awaited_once_with(OWNER)
    stopped.assert_called_once_with()
    browser.close.assert_awaited_once_with()
    assert "close failed" not in " ".join(raised.value.__notes__)


@pytest.mark.parametrize("cancel_at", ["launch", "attach", "finish"])
async def test_repeated_cancellation_joins_remote_cleanup(cancel_at):
    client = Client("http://127.0.0.1", "demo")
    entered = asyncio.Event()
    release = asyncio.Event()
    completed = asyncio.Event()

    async def hold(*args, **kwargs):
        entered.set()
        await release.wait()
        completed.set()
        return dict(OWNER)

    @asynccontextmanager
    async def attach(info):
        if cancel_at == "attach":
            entered.set()
            await asyncio.Event().wait()
        yield info

    client.attach = attach
    client.launch = AsyncMock(
        return_value=dict(OWNER), side_effect=hold if cancel_at == "launch" else None
    )
    client.stop = AsyncMock(side_effect=hold if cancel_at == "attach" else None)
    client.finish = AsyncMock(side_effect=hold if cancel_at == "finish" else None)

    async def work():
        async with client.task("local", wait_ms=3_600_000):
            assert cancel_at == "finish"

    async with asyncio.timeout(5):
        job = asyncio.create_task(work())
        await entered.wait()
        job.cancel("first")
        await asyncio.sleep(0)
        job.cancel("again")
        release.set()
        with pytest.raises(asyncio.CancelledError, match="first"):
            await job
    if cancel_at == "launch":
        client.stop.assert_not_awaited()
        client.finish.assert_not_awaited()
        assert not completed.is_set()
    elif cancel_at == "attach":
        client.stop.assert_awaited_once_with(OWNER)
        client.finish.assert_not_awaited()
        assert completed.is_set()
    else:
        client.finish.assert_awaited_once_with(OWNER)
        client.stop.assert_not_awaited()
        assert completed.is_set()


async def test_saturated_wait_pools_do_not_block_control_requests(monkeypatch):
    # One slot per test pool reproduces the production queue limit with two
    # waiting requests. Exercise both the native and compatibility paths.
    started, paused, release = asyncio.Event(), asyncio.Event(), asyncio.Event()
    sessions = []
    transports = {}

    async def respond(req):
        await req.read()
        transports[req.path] = req.transport
        if req.path in ("/v1/start", "/browser/open"):
            started.set()
            await release.wait()
        if req.path in ("/v1/checkpoint", "/v1/ack-pause"):
            paused.set()
            await release.wait()
        return web.json_response({"success": True, "data": {}})

    def open_pool():
        session = ClientSession(connector=TCPConnector(limit=1))
        sessions.append(session)
        return session

    app = web.Application()
    app.router.add_post("/{rest:.*}", respond)
    async with TestServer(app) as server:
        client = Client(server.make_url("/"), "demo")
        monkeypatch.setattr(client, "_open", open_pool)
        async with client:
            await client.instances()
            assert len(sessions) == 1
            jobs = [
                asyncio.create_task(client.call(path))
                for path in ("/v1/start", "/v1/checkpoint")
            ]
            try:
                async with asyncio.timeout(3):
                    await started.wait()
                    await paused.wait()
                    await client.stop(OWNER)
                    await client.finish(OWNER)
                    assert len(sessions) == 3
            finally:
                release.set()
                await asyncio.gather(*jobs)
            await client.call("/browser/open")
            await client.call("/v1/ack-pause")
            assert len(sessions) == 3 and not any(s.closed for s in sessions)
            assert transports["/v1/start"] is transports["/browser/open"]
            assert transports["/v1/checkpoint"] is transports["/v1/ack-pause"]
            assert transports["/v1/stop"] is transports["/v1/finish"]
            assert len(set(transports.values())) == 3
        assert all(s.closed for s in sessions)
        await client.launch("local")
        assert len(sessions) == 4 and sessions[-1].closed


@pytest.mark.parametrize("fail", [False, True])
async def test_join_repeated_close_and_release_every_pool(monkeypatch, fail):
    entered, release = asyncio.Event(), asyncio.Event()
    sessions = []

    async def hold():
        entered.set()
        async with asyncio.timeout(3):
            await release.wait()
        if fail:
            raise RuntimeError("close failed")

    def open_pool():
        session = MagicMock()
        response = session.post.return_value.__aenter__.return_value
        response.status = 200
        response.json.return_value = {"success": True, "data": {}}
        session.close = AsyncMock(side_effect=hold)
        sessions.append(session)
        return session

    client = Client("http://127.0.0.1", "demo")
    monkeypatch.setattr(client, "_open", open_pool)
    async with client, asyncio.timeout(5):
        await client.call("/browser/open")
        await client.call("/v1/ack-pause")
        assert len(sessions) == 3
        assert sessions[1].post.call_args.kwargs["timeout"].total == 3900
        assert sessions[2].post.call_args.kwargs["timeout"].total is None
        first = asyncio.create_task(client.close())
        await entered.wait()
        second = asyncio.create_task(client.close())
        await asyncio.sleep(0)
        first.cancel("first")
        await asyncio.sleep(0)
        first.cancel("second")
        release.set()
        with pytest.raises(asyncio.CancelledError, match="first"):
            await first
        if fail:
            with pytest.raises(RuntimeError, match="close failed"):
                await second
        else:
            await second
    assert client._http is None
    for session in sessions:
        session.close.assert_awaited_once_with()


async def test_close_only_withdraws_own_one_shot_requests():
    paths = (
        "/v1/start",
        "/browser/open",
        "/v1/checkpoint",
        "/v1/ack-pause",
        "/v1/groups",
    )
    entered, cancelled = asyncio.Queue(), asyncio.Queue()
    release = asyncio.Event()

    async def respond(req):
        await req.read()
        if req.path != "/v1/instances":
            entered.put_nowait(req.path)
            try:
                await release.wait()
            except asyncio.CancelledError:
                cancelled.put_nowait(req.path)
                raise
        return web.json_response({"success": True, "data": []})

    app = web.Application()
    app.router.add_post("/{rest:.*}", respond)
    async with TestServer(app) as peer, asyncio.timeout(5):
        owner = Client(peer.make_url("/"), "first")
        other = Client(peer.make_url("/"), "other")
        calls = [asyncio.create_task(owner.call(path)) for path in paths]
        sibling = asyncio.create_task(other.call("/v1/start"))
        try:
            for _ in range(len(calls) + 1):
                await entered.get()
            await asyncio.gather(owner.close(), owner.close())
            errors = await asyncio.gather(*calls, return_exceptions=True)
            assert all(
                isinstance(e, Error) and e.code == "driver_disconnected" for e in errors
            )
            assert {await cancelled.get() for _ in paths} == set(paths)
            assert not sibling.done()
            assert await owner.instances() == []
            assert not owner._one_shots
        finally:
            release.set()
            await asyncio.gather(*calls, sibling, return_exceptions=True)
        assert await sibling == []


async def test_one_shot_started_during_close_has_a_separate_owner(monkeypatch):
    client = Client("http://127.0.0.1", "fixture")
    entered, closing, release = asyncio.Queue(), asyncio.Queue(), asyncio.Event()
    sessions = []

    def open_session():
        http = MagicMock()
        sessions.append(http)

        async def read():
            entered.put_nowait(http)
            await asyncio.Future()

        async def close():
            closing.put_nowait(http)
            if http is sessions[0]:
                await release.wait()

        http.post.return_value.__aenter__.side_effect = read
        http.close = AsyncMock(side_effect=close)
        return http

    monkeypatch.setattr(client, "_open", open_session)
    jobs = []
    async with asyncio.timeout(3):
        try:
            for _ in range(2):
                jobs.append(asyncio.create_task(client.instances()))
                http = await entered.get()
                jobs.append(asyncio.create_task(client.close()))
                assert await closing.get() is http
            assert not jobs[-1].done()
            jobs[1].cancel()
            await asyncio.sleep(0)
            assert not jobs[-1].done()
        finally:
            release.set()
            for request in jobs[::2]:
                request.cancel()
            results = await asyncio.gather(*jobs, return_exceptions=True)
    assert isinstance(results[1], asyncio.CancelledError)
    assert results[-1] is None
    for session in sessions:
        session.close.assert_awaited_once_with()


@pytest.mark.parametrize("owned", [True, False], ids=["task", "external"])
@pytest.mark.parametrize("stage", ["runtime", "handshake", "delivered", "disconnected"])
async def test_only_pending_attachments_are_withdrawn(monkeypatch, owned, stage):
    client = Client("http://127.0.0.1", "fixture")
    info = {**OWNER, "ws": "ws://127.0.0.1:1/synthetic"}
    client.launch = AsyncMock(return_value=info)
    client.stop, client.finish = AsyncMock(), AsyncMock()
    entered, release = asyncio.Event(), asyncio.Event()
    browser = Mock(
        contexts=[object()],
        is_connected=Mock(return_value=stage != "disconnected"),
        close=AsyncMock(),
    )
    delivered, stopped = Mock(), Mock()

    async def hold(at):
        if at == stage:
            entered.set()
            await release.wait()

    async def handshake(*args, **kwargs):
        await hold("handshake")
        return browser

    connect = AsyncMock(side_effect=handshake)

    @asynccontextmanager
    async def runtime():
        try:
            await hold("runtime")
            yield SimpleNamespace(chromium=SimpleNamespace(connect_over_cdp=connect))
        finally:
            stopped()

    monkeypatch.setattr("playwright.async_api.async_playwright", runtime)

    async def use():
        async with client.task("local") if owned else client.attach(info) as session:
            delivered()
            await hold("delivered")
            assert session.browser.is_connected()

    async with asyncio.timeout(3):
        job = asyncio.create_task(use())
        try:
            if stage != "disconnected":
                await entered.wait()
                await client.close()
                browser.close.assert_not_awaited()
            async with client:  # Reopening cannot revive a stale handshake.
                release.set()
                if stage == "delivered":
                    await job
                    delivered.assert_called_once()
                else:
                    code = (
                        "cdp_connect_failed"
                        if stage == "disconnected"
                        else "driver_disconnected"
                    )
                    with pytest.raises(Error, match=code):
                        await job
                    delivered.assert_not_called()
        finally:
            release.set()
            await asyncio.gather(job, return_exceptions=True)

    assert connect.await_count == int(stage != "runtime")
    assert browser.close.await_count == int(stage in ("handshake", "delivered"))
    stopped.assert_called_once_with()
    assert client.stop.await_args_list == (
        [call(OWNER)] if owned and stage != "delivered" else []
    )
    assert client.finish.await_args_list == (
        [call(OWNER)] if owned and stage == "delivered" else []
    )
    browser.is_connected.return_value = True
    async with client.attach({**OTHER, "ws": info["ws"]}) as fresh:
        assert fresh.info["instanceId"] == OTHER["instanceId"]


async def test_close_during_start_receipt_never_begins_handshake():
    client = Client("http://127.0.0.1", "fixture")

    async def launch(*args, **kwargs):
        await client.close()
        return dict(OWNER)

    client.launch = launch
    client.attach, client.stop, client.finish = Mock(), AsyncMock(), AsyncMock()
    with pytest.raises(Error, match="driver_disconnected"):
        async with client.task("local"):
            pytest.fail("stale task ran")
    client.attach.assert_not_called()
    client.stop.assert_awaited_once_with(OWNER)
    client.finish.assert_not_awaited()


@pytest.mark.parametrize(
    "closed,code", [(False, "cdp_connect_failed"), (True, "driver_disconnected")]
)
async def test_failed_handshake_drops_ticket_from_exception_chain(
    monkeypatch, closed, code
):
    client = Client("http://127.0.0.1", "fixture")

    async def connect(url, **_):
        if closed:
            await client.close()
        raise RuntimeError(url)

    @asynccontextmanager
    async def runtime():
        yield SimpleNamespace(chromium=SimpleNamespace(connect_over_cdp=connect))

    monkeypatch.setattr("playwright.async_api.async_playwright", runtime)
    info = {**OWNER, "ws": "ws://127.0.0.1:1/synthetic-ticket"}
    with pytest.raises(Error) as raised:
        async with client.attach(info):
            pytest.fail("failed attachment delivered")
    error = raised.value
    if error.__context__ is not None or error.__cause__ is not None:
        pytest.fail("retained private handshake error", pytrace=False)
    assert (error.code, error.status) == (code, 502)
