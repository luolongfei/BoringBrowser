# SPDX-License-Identifier: GPL-3.0-only
"""Exercise Chromium's HTTP 407 handling using loopback-only, non-forwarding proxies."""

import base64
import secrets
from contextlib import asynccontextmanager
from urllib.parse import urlsplit

import pytest
from aiohttp import web
from aiohttp.test_utils import TestServer
from playwright.async_api import Error as PlaywrightError

from boringbrowser import Driver, Error

ORIGIN = "http://probe.test"


@asynccontextmanager
async def proxy(name, *, status=200):
    """Never resolve the request target. Only answer our synthetic test origin."""
    username = f"test-{name}"
    password = secrets.token_hex(12)
    expected = "Basic " + base64.b64encode(f"{username}:{password}".encode()).decode()
    hits = []

    async def respond(req):
        target = urlsplit(req.raw_path)
        if req.method != "GET" or target.hostname != "probe.test":
            return web.Response(status=403)
        supplied = req.headers.get("Proxy-Authorization")
        if supplied != expected:
            hits.append((target.path, "missing" if supplied is None else "denied"))
            return web.Response(
                status=407, headers={"Proxy-Authenticate": 'Basic realm="loopback"'}
            )
        hits.append((target.path, "authenticated"))
        return web.Response(
            status=status, text=name, headers={"Cache-Control": "no-store"}
        )

    app = web.Application()
    app.router.add_route("*", "/{target:.*}", respond)
    async with TestServer(app, host="127.0.0.1") as server:
        yield (
            {
                "server": f"http://127.0.0.1:{server.port}",
                "username": username,
                "password": password,
            },
            hits,
        )


async def visit(page, path, expected):
    response = await page.goto(ORIGIN + path, timeout=10000)
    assert response is not None and response.status == 200
    assert await response.text() == expected


async def test_http_proxy_precedence(tmp_path):
    async with (
        proxy("saved") as (saved, saved_hits),
        proxy("launch") as (launch, launch_hits),
        proxy("context") as (override, context_hits),
        Driver(tmp_path) as driver,
    ):
        env = driver.configure(proxy=saved)
        async with await driver.launch(env, proxy=launch) as session:
            await visit(session.page, "/launch", "launch")
            alternate = await session.new_context(proxy=override)
            await visit(await alternate.new_page(), "/context", "context")
            await alternate.close()
            await visit(session.page, "/after", "launch")
            inherited = await session.new_context()
            await visit(await inherited.new_page(), "/inherit", "launch")
            assert not saved_hits
        async with await driver.launch(env) as session:
            await visit(session.page, "/saved", "saved")
        assert ("/saved", "authenticated") in saved_hits
        assert ("/context", "authenticated") in context_hits
        for route in ("/launch", "/after", "/inherit"):
            assert (route, "authenticated") in launch_hits


async def test_http_proxy_rejection_stays_in_one_context(tmp_path):
    async with (
        proxy("default") as (default, default_hits),
        proxy("restricted") as (restricted, restricted_hits),
        Driver(tmp_path) as driver,
        await driver.launch(proxy=default) as session,
    ):
        isolated = await session.new_context(
            proxy={**restricted, "password": "synthetic-invalid"}
        )
        page = await isolated.new_page()
        try:
            response = await page.goto(ORIGIN + "/reject", timeout=10000)
        except PlaywrightError as exc:
            # Linux system Chrome can map the same verified 407 to a generic
            # HTTP error. The peer and isolation assertions below are required.
            assert any(
                code in str(exc)
                for code in (
                    "ERR_INVALID_AUTH_CREDENTIALS",
                    "ERR_PROXY_AUTH_REQUESTED",
                    "ERR_HTTP_RESPONSE_CODE_FAILURE",
                )
            )
        else:
            assert response is not None and response.status == 407
        assert ("/reject", "denied") in restricted_hits
        assert not any(path == "/reject" for path, _ in default_hits)
        await visit(session.page, "/unaffected", "default")
        assert ("/unaffected", "authenticated") in default_hits


@pytest.mark.parametrize("failure", ["auth", "tunnel"])
async def test_proxy_failure_keeps_startup_queue(tmp_path, failure):
    async with proxy("startup") as (route, hits), Driver(tmp_path) as driver:
        url = ORIGIN + "/startup?private=synthetic"
        if failure == "auth":
            route = {**route, "password": "deliberately-invalid"}
        else:
            # This peer refuses CONNECT requests and never forwards anything.
            url = url.replace("http://", "https://")
        ident = driver.configure(
            mode="temporary",
            proxy=route,
            urls=[url],
            startupCookies=[{"cookie": "retry=synthetic", "hostname": "probe.test"}],
        )
        before = driver.store.file.read_bytes()
        with pytest.raises(Error, match="^proxy_check_failed$") as caught:
            await driver.launch(ident)
        assert caught.value.status == 502
        assert not driver.running and driver.store.file.read_bytes() == before
        assert driver.store.data["profiles"][ident]["startupCookies"]
        if failure == "auth":
            assert ("/startup", "denied") in hits
            async with (
                proxy("retry") as (valid, _),
                await driver.launch(ident, proxy=valid) as session,
            ):
                assert session.phase == "running"
                assert not driver.store.data["profiles"][ident]["startupCookies"]


@pytest.mark.parametrize("status", [401, 404])
async def test_origin_error_document_is_a_valid_start_page(tmp_path, status):
    async with (
        proxy("origin", status=status) as (route, hits),
        Driver(tmp_path) as driver,
    ):
        ident = driver.configure(
            mode="temporary", proxy=route, urls=[ORIGIN + "/document"]
        )
        async with await driver.launch(ident) as session:
            assert session.phase == "running"
            assert await session.page.text_content("body") == "origin"
            assert ("/document", "authenticated") in hits
