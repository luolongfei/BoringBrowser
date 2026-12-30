import asyncio
import tempfile
from pathlib import Path
from unittest.mock import AsyncMock

import pytest
from aiohttp import web
from aiohttp.test_utils import TestServer

from boringbrowser import Client, Error
from boringbrowser.client import RemoteSession
from boringbrowser.control import control
from boringbrowser.server import frontend, supervise


async def test_keepalive_and_no_redirect():
    transports = []

    async def respond(req):
        assert req.headers["X-Api-Key"] == "example"
        if req.path == "/redirect":
            raise web.HTTPTemporaryRedirect("/forbidden")
        assert req.path != "/forbidden"
        transports.append(req.transport)
        return web.json_response({"success": True, "data": []})

    app = web.Application()
    app.router.add_post("/{rest:.*}", respond)
    async with TestServer(app) as server:
        client = Client(server.make_url("/"), "example")
        async with client:
            assert await client.groups() == []
            assert await client.instances() == []
            assert transports[0] is transports[1]
            with pytest.raises(Error, match="unexpected_redirect"):
                await client.call("/redirect")
        assert await client.groups() == []
        assert transports[-1] is not transports[0]
        with pytest.raises(Error, match="invalid_api_path"):
            await client.call("@example.invalid/")


async def test_remote_lifecycle(tmp_path):
    with tempfile.TemporaryDirectory(prefix="bb-", dir="/tmp") as d:
        sock = Path(d) / "driver.sock"
        async with (
            supervise(tmp_path / "data", sock, {"demo": "*"}, port=0) as api,
            TestServer(frontend(sock)) as server,
            Client(server.make_url("/"), "demo") as client,
        ):
            env = (await client.create(name="synthetic", mode="resident"))["id"]
            assert (await client.detail(env))["name"] == "synthetic"
            assert (await client.edit(env, remark="test"))["remark"] == "test"
            assert [e["id"] for e in await client.environments()] == [env]
            async with client.task(env) as session:
                info = session.info
                await session.page.set_content("<input id=field>")
                await session.page.fill("#field", "value")
                s = api.driver.running[env]
                ticket = await control(s, "request", {}, 10)
                waiting = asyncio.create_task(session.checkpoint())
                async with asyncio.timeout(3):
                    while s.phase != "paused":
                        await asyncio.sleep(0.01)
                assert not waiting.done()
                await control(s, "release", ticket, 10)
                assert (await waiting)["state"] == "running"
            assert len(await client.instances()) == 1
            with pytest.raises(Error, match="instance_changed"):
                await client.connect(env, instance_id="stale")
            async with client.attach(
                await client.connect(env, instance_id=info["instanceId"])
            ) as again:
                assert await again.page.input_value("#field") == "value"
            await client.stop(info)
            async with client.task(env, mode="temporary") as session:
                assert session.info["mode"] == "temporary"
                with pytest.raises(Error, match="instance_changed"):
                    await client.stop(info)
            assert not await client.instances()
            await client.delete(env)
            assert not await client.environments()


async def test_context_proxy_is_scoped():
    client = AsyncMock()
    client.call.return_value = {"server": "socks5://127.0.0.1:32001"}
    browser = AsyncMock()
    browser.contexts = [object()]
    session = RemoteSession(
        client, {"id": "env", "instanceId": "task", "size": [1200, 800]}, browser
    )
    socks = {
        "server": "socks5://127.0.0.1:40000",
        "username": "synthetic",
        "password": "test",
    }
    await session.new_context(socks)
    client.call.assert_awaited_once_with(
        "/v1/context-route", id="env", instanceId="task", proxy=socks
    )
    assert browser.new_context.await_args.kwargs["proxy"] == client.call.return_value
    http = {**socks, "server": "http://127.0.0.1:40001"}
    await session.new_context(http)
    assert browser.new_context.await_args.kwargs["proxy"] == http
    await session.new_context()
    assert browser.new_context.await_args.kwargs["proxy"] is None
    assert client.call.await_count == 1


async def test_failed_attach_releases_only_new_instance():
    from contextlib import asynccontextmanager

    @asynccontextmanager
    async def failed(info):
        raise Error("failed_attach")
        yield

    client = Client("http://127.0.0.1", "example")
    info = {"id": "env", "instanceId": "session"}
    client.launch = AsyncMock(return_value=info)
    client.stop = AsyncMock(side_effect=Error("failed_cleanup"))
    client.attach = failed
    with pytest.raises(Error, match="failed_attach"):
        async with client.task("env"):
            pytest.fail("cannot enter task after an attachment failure")
    client.stop.assert_awaited_once_with(info)
