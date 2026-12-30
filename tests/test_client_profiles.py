# SPDX-License-Identifier: GPL-3.0-only
"""Exercise SDK profile defaults using only a loopback driver and synthetic pages."""

import tempfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from aiohttp import web
from aiohttp.test_utils import TestServer

from boringbrowser import Client, Error
from boringbrowser.client import RemoteSession
from boringbrowser.server import frontend, supervise


async def test_remote_profile_defaults_and_context_inheritance(tmp_path):
    requests = []

    async def respond(request):
        requests.append((request.path, request.headers.get("DNT")))
        return web.Response(
            text='<link rel="icon" href="data:,"><audio src="/media" preload="auto"></audio>',
            content_type="text/html",
        )

    app = web.Application()
    app.router.add_get("/", respond)
    app.router.add_get("/media", respond)
    with tempfile.TemporaryDirectory(prefix="bb-sdk-", dir="/tmp") as d:
        sock = Path(d) / "driver.sock"
        async with (
            supervise(tmp_path, sock, {"demo": "*"}, port=0),
            TestServer(frontend(sock)) as server,
            TestServer(app, host="127.0.0.1") as page_server,
            Client(server.make_url("/"), "demo") as client,
        ):
            browsing = {"doNotTrack": True, "blockLocation": True, "blockMedia": True}
            startup = {"showHome": True, "waitMs": 30}
            saved = await client.create(
                name="Local test",
                platform="Test",
                tags=["sample"],
                startup=startup,
                browsing={**browsing, "muteAudio": True},
            )
            ident = saved["id"]
            assert saved["startup"] == startup and saved["platform"] == "Test"
            assert saved["tags"] == ["sample"]
            updated = await client.edit(
                ident,
                startupCookies=[
                    {"name": "lang", "value": "demo", "domain": "example.test"}
                ],
            )
            assert updated["pendingCookieCount"] == 1
            assert "startupCookies" not in updated
            assert await client.edit(ident, startupCookies=[]) == saved

            async with client.task(ident, browsing={"muteAudio": False}) as session:
                assert session.info["browsing"] == browsing
                assert await session.page.title() == "BoringBrowser"
                with pytest.raises(Error, match="wait_timeout"):
                    await client.launch(ident)
                with pytest.raises(Error, match="environment_busy"):
                    await client.launch(ident, wait_ms=0)
                async with await session.new_context() as context:
                    assert not context.pages
                    page = await context.new_page()
                    await page.goto(str(page_server.make_url("/")))
                    await page.wait_for_function(
                        "!!document.querySelector('audio').error"
                    )
                    assert requests == [("/", "1")]
                    assert (
                        await page.evaluate(
                            "async () => (await navigator.permissions.query({name:'geolocation'})).state"
                        )
                        == "denied"
                    )

            assert await client.detail(ident) == saved


async def test_launch_budget_never_changes_the_wire_default():
    client = Client("http://127.0.0.1", "demo")
    client._http = MagicMock()
    response = client._http.post.return_value.__aenter__.return_value
    response.status = 200
    response.json.return_value = {"success": True, "data": {}}
    for options, payload, budget in [
        ({}, {}, 3900),
        ({"wait_ms": 0}, {"wait_ms": 0}, 300),
        ({"waitMs": 1500}, {"wait_ms": 1500}, 301.5),
    ]:
        await client.launch("demo", **options)
        request = client._http.post.call_args.kwargs
        assert request["json"] == {"id": "demo", **payload}
        assert request["timeout"].total == budget
    for options in ({"waitMs": 0, "wait_ms": 0}, {"wait_ms": None}, {"waitMs": False}):
        with pytest.raises(Error, match="invalid_wait"):
            await client.launch("demo", **options)
    with pytest.raises(Error, match="forbidden"):
        await client.edit("demo", account={})
    with pytest.raises(Error, match="forbidden"):
        await client.call("/v1/environments/account", id="demo")
    assert client._http.post.call_count == 3


async def test_failed_context_configuration_closes_browser_context_and_route(
    monkeypatch,
):
    client = AsyncMock()
    client.call.return_value = {"server": "socks5://127.0.0.1:1", "routeId": "stub"}
    context = SimpleNamespace(close=AsyncMock())
    browser = SimpleNamespace(
        contexts=[object()], new_context=AsyncMock(return_value=context)
    )
    info = {
        "id": "env",
        "instanceId": "task",
        "size": [800, 600],
        "browsing": {"blockMedia": True},
    }
    setup = AsyncMock(side_effect=Error("invalid_browsing"))
    monkeypatch.setattr("boringbrowser.browsing.configure_context", setup)
    session = RemoteSession(client, info, browser)
    with pytest.raises(Error, match="invalid_browsing"):
        await session.new_context(
            {
                "server": "socks5://127.0.0.1:1",
                "username": "test",
                "password": "synthetic",
            }
        )
    setup.assert_awaited_once_with(context, info["browsing"])
    context.close.assert_awaited_once()
    client.call.assert_awaited_with(
        "/v1/context-route/release", id="env", instanceId="task", routeId="stub"
    )
