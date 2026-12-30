# SPDX-License-Identifier: GPL-3.0-only
"""A loopback proxy answers synthetic .test requests without forwarding them."""

import asyncio
import base64
import secrets
from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from aiohttp import web
from aiohttp.test_utils import TestServer

from boringbrowser import Driver, Error, proxy_check
from boringbrowser.proxy_check import check_proxy

URL = "http://health.test/check"
PROXY = {"server": "http://127.0.0.1:1234"}


@pytest.mark.parametrize(
    "url",
    [
        None,
        "file:///etc/hosts",
        "http://name:secret@health.test/",
        "http://health.test/?",
        "https://health.test/endpoint?url=other",
        "http://health.test/#fragment",
        "http://health.test:65536/",
        "http://localhost/",
        "http://x.LOCALHOST/",
        "http://localhost./",
        "http://127.1/",
        "http://0x7f.0x1/",
        "http://2130706433/",
        "http://169.254.169.254/",
        "http://[::1]/",
        "http://[::ffff:127.0.0.1]/",
        "http://local%68ost/",
        "http://health.test\\@localhost/",
        "http://health.test/\r\n",
        "http://health.test/check/%2e%2e/other",
    ],
)
async def test_unconfigured_or_unsafe_endpoint_never_launches(monkeypatch, url):
    if url is None:
        monkeypatch.delenv("BB_PROXY_CHECK_URL", raising=False)
    else:
        monkeypatch.setenv("BB_PROXY_CHECK_URL", url)
    launch = AsyncMock()
    with pytest.raises(Error, match="^proxy_check_unavailable$") as caught:
        await check_proxy(SimpleNamespace(launch=launch), PROXY)
    assert caught.value.status == 409
    launch.assert_not_awaited()


@pytest.mark.parametrize(
    "proxy",
    [
        None,
        {},
        {"server": "direct://"},
        {"server": "http://user:password@proxy.test:88"},
        {"server": "http://proxy.test:88/path"},
        {"server": "http://proxy.test:88,direct://"},
        {**PROXY, "bypass": "*"},
        {**PROXY, "url": "http://other.test/"},
        {**PROXY, "username": "synthetic"},
    ],
)
async def test_no_direct_fallback_or_caller_supplied_target(monkeypatch, proxy):
    monkeypatch.setenv("BB_PROXY_CHECK_URL", URL)
    launch = AsyncMock()
    with pytest.raises(Error, match="^invalid_proxy$"):
        await check_proxy(SimpleNamespace(launch=launch), proxy)
    launch.assert_not_awaited()


@asynccontextmanager
async def synthetic_proxy(status, hits, pause=None):
    password = secrets.token_hex(12)
    auth = "Basic " + base64.b64encode(f"test:{password}".encode()).decode()

    async def serve(req):
        supplied = req.headers.get("Proxy-Authorization")
        hits.append((req.method, req.raw_path, supplied == auth))
        if req.method != "HEAD" or req.raw_path != URL:
            return web.Response(status=403)
        if supplied != auth:
            return web.Response(
                status=407, headers={"Proxy-Authenticate": 'Basic realm="local"'}
            )
        if pause:
            pause[0].set()
            await pause[1].wait()
        return web.Response(
            status=status,
            headers={
                "Location": "/other"
                if status == 307
                else "http://unexpected.test/redirect",
                "Refresh": "0; url=http://unexpected.test/refresh",
                "Link": "<http://unexpected.test/resource>; rel=preload; as=image",
            },
            content_type="text/html",
            text='<script>fetch("http://unexpected.test/script")</script>',
        )

    app = web.Application()
    app.router.add_route("*", "/{target:.*}", serve)
    async with TestServer(app, host="127.0.0.1") as server:
        yield {
            "server": f"http://127.0.0.1:{server.port}",
            "username": "test",
            "password": password,
        }


@pytest.mark.parametrize(
    "status,valid", [(200, True), (302, True), (307, True), (503, True), (200, False)]
)
async def test_only_fixed_head_reaches_authenticated_proxy(
    tmp_path, monkeypatch, status, valid
):
    monkeypatch.setenv("BB_PROXY_CHECK_URL", URL)
    hits = []
    async with Driver(tmp_path) as driver, synthetic_proxy(status, hits) as config:
        if not valid:
            config["password"] = "wrong"
        if valid and status == 200:
            result = await check_proxy(driver, config)
            assert set(result) == {"ok", "elapsedMs"}
            assert result["ok"] is True and result["elapsedMs"] >= 0
        else:
            with pytest.raises(Error, match="^proxy_check_failed$"):
                await check_proxy(driver, config)
        assert hits and {hit[:2] for hit in hits} == {("HEAD", URL)}
        assert any(hit[2] for hit in hits) is valid
        assert not driver.running and not driver.store.data["profiles"]
        assert not list(tmp_path.glob("bb-*"))


async def test_cancellation_releases_browser_and_profile(tmp_path, monkeypatch):
    monkeypatch.setenv("BB_PROXY_CHECK_URL", URL)
    started, release = asyncio.Event(), asyncio.Event()
    async with (
        Driver(tmp_path) as driver,
        synthetic_proxy(200, [], (started, release)) as config,
    ):
        task = asyncio.create_task(check_proxy(driver, config))
        try:
            await asyncio.wait_for(started.wait(), 10)
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
            assert not driver.running and not list(tmp_path.glob("bb-*"))
        finally:
            release.set()
            await asyncio.gather(task, return_exceptions=True)


async def test_single_deadline_and_capacity_errors(monkeypatch):
    monkeypatch.setenv("BB_PROXY_CHECK_URL", "https://health.test:443/")
    monkeypatch.setattr(proxy_check, "_TIMEOUT", 0.03)

    async def stall(**kwargs):
        await asyncio.Event().wait()

    driver = SimpleNamespace(launch=AsyncMock(side_effect=stall))
    with pytest.raises(Error, match="^proxy_check_failed$"):
        await check_proxy(driver, PROXY)
    driver.launch.side_effect = Error("instance_limit", 429)
    with pytest.raises(Error, match="^instance_limit$") as caught:
        await check_proxy(driver, PROXY)
    assert caught.value.status == 429
    driver.launch.side_effect = RuntimeError("synthetic private details")
    with pytest.raises(Error, match="^proxy_check_failed$") as caught:
        await check_proxy(driver, PROXY)
    assert caught.value.status == 502
    assert caught.value.__suppress_context__
