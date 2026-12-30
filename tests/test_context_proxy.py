# SPDX-License-Identifier: GPL-3.0-only
"""Exercise proxy isolation across a real HTTP client, CDP relay and Chromium."""

import asyncio
import base64
import secrets
import tempfile
from pathlib import Path
from urllib.parse import urlsplit

import pytest
from aiohttp import web
from aiohttp.test_utils import TestServer
from playwright.async_api import Error as PlaywrightError
from test_proxy_browser import ORIGIN, proxy, visit

from boringbrowser import Client, context_proxy
from boringbrowser.server import frontend, supervise


@pytest.fixture
def workers(monkeypatch):
    observed = []
    listen = context_proxy.InheritedAuth._listen

    async def observe(self, ready):
        observed.append(asyncio.current_task())
        await listen(self, ready)

    monkeypatch.setattr(context_proxy.InheritedAuth, "_listen", observe)
    return observed


@pytest.fixture
async def remote(monkeypatch):
    monkeypatch.delenv("BB_DESKTOP", raising=False)
    with tempfile.TemporaryDirectory(prefix="bb-", dir="/tmp") as runtime:
        sock = Path(runtime) / "driver.sock"
        root = Path(runtime) / "data"
        async with (
            supervise(root, sock, {"test": ["default"]}, port=0) as api,
            TestServer(frontend(sock)) as server,
            Client(server.make_url("/"), "test") as client,
        ):
            yield api, client
            assert not await client.instances()
            assert not list(root.glob("bb-*"))


async def test_inherit_admin_proxy_and_launch_override(remote, workers):
    api, client = remote
    async with proxy("saved") as (saved, stored), proxy("launch") as (launch, once):
        entry = await api.dispatch(
            "/v1/proxies/create", {"name": "Office", "proxy": saved}, "*", True
        )
        profile = await api.dispatch(
            "/v1/environments/create",
            {"proxyId": entry["id"], "mode": "temporary"},
            "*",
            True,
        )
        env = profile["id"]
        for name, options, hits, unused in (
            ("launch", {"proxy": launch}, once, stored),
            ("saved", {}, stored, once),
        ):
            async with client.task(env, **options) as task:
                owner = api.driver.running[env]
                detail = await client.detail(env)
                public = repr(
                    (entry, profile, detail, task.info, await client.instances())
                )
                assert not any(
                    route[key] in public
                    for route in (saved, launch)
                    for key in ("username", "password")
                )
                assert detail["proxy"] == {
                    "server": saved["server"],
                    "authenticated": True,
                }
                # The new context must authenticate even before the first main request.
                context = await task.new_context()
                await visit(await context.new_page(), f"/{name}/first", name)
                await visit(task.page, f"/{name}/main", name)
                for suffix in ("first", "main"):
                    assert (f"/{name}/{suffix}", "authenticated") in hits
                # Deliberately leave the context open when the client disconnects.
            assert owner.closed.is_set() and not owner.browser.is_connected()
            assert not owner.connections and not owner.routes
            assert workers and all(worker.done() for worker in workers)
            assert not unused
            hits.clear()


async def test_proxy_login_not_exposed_in_network_events(remote):
    api, client = remote
    async with proxy("admin") as (route, _):
        env = await api.dispatch(
            "/v1/environments/create", {"mode": "temporary", "proxy": route}, "*", True
        )
        username, password = route["username"], route["password"]
        token = base64.b64encode(f"{username}:{password}".encode()).decode()
        exposed = []

        def check_event(event):
            # Keep only the outcome, never log or retain the headers.
            exposed.append(
                any(
                    k.lower() == "proxy-authorization" for k in event.get("headers", {})
                )
                or any(secret in repr(event) for secret in (username, password, token))
            )

        async with client.task(env["id"]) as task:
            inherited = await task.new_context()
            for page in (task.page, await inherited.new_page()):
                before = len(exposed)
                cdp = await page.context.new_cdp_session(page)
                try:
                    cdp.on("Network.requestWillBeSentExtraInfo", check_event)
                    await cdp.send("Network.enable")
                    await visit(page, "/first", "admin")
                    await visit(page, "/again", "admin")
                finally:
                    await cdp.detach()
                assert len(exposed) > before
        assert not any(exposed)


@pytest.fixture
async def shared_proxy():
    """One loopback peer, two valid accounts and a second, challenging origin."""
    keys, hits, origin_auth = {}, [], []

    async def respond(req):
        target = urlsplit(req.raw_path)
        if req.method != "GET" or target.hostname not in (
            "probe.test",
            "challenge.test",
        ):
            return web.Response(status=403)
        supplied = req.headers.get("Proxy-Authorization")
        label = keys.get(supplied, "denied" if supplied else "missing")
        hits.append((target.path, label))
        if supplied not in keys:
            return web.Response(
                status=407, headers={"Proxy-Authenticate": 'Basic realm="loopback"'}
            )
        if target.hostname == "challenge.test":
            origin_auth.append("Authorization" in req.headers)
            return web.Response(
                status=401, headers={"WWW-Authenticate": 'Basic realm="loopback"'}
            )
        return web.Response(text=label, headers={"Cache-Control": "no-store"})

    app = web.Application()
    app.router.add_route("*", "/{path:.*}", respond)
    async with TestServer(app, host="127.0.0.1") as server:

        def account(label):
            username, password = f"test-{label}", secrets.token_hex(12)
            token = base64.b64encode(f"{username}:{password}".encode()).decode()
            keys[f"Basic {token}"] = label
            return {
                "server": f"http://127.0.0.1:{server.port}",
                "username": username,
                "password": password,
            }

        yield account("first"), account("second"), hits, origin_auth


async def challenge(page, url, status):
    try:
        response = await page.goto(url, timeout=10000)
    except PlaywrightError as exc:
        # Chrome may reject the navigation instead of rendering a 401/407 body.
        assert any(
            code in str(exc)
            for code in (
                "ERR_INVALID_AUTH_CREDENTIALS",
                "ERR_PROXY_AUTH_REQUESTED",
                "ERR_HTTP_RESPONSE_CODE_FAILURE",
            )
        )
    else:
        assert response is not None and response.status == status


async def test_same_endpoint_accounts_and_site_challenge(remote, shared_proxy, workers):
    _, client = remote
    first, second, hits, origin_auth = shared_proxy
    env = await client.create(mode="temporary", proxy=first)
    async with client.task(env["id"]) as task:
        alternate = await task.new_context(proxy=second)
        rejected = await task.new_context(proxy={**first, "password": "invalid"})
        assert not workers
        inherited = await task.new_context()
        main, other, bad, site = await asyncio.gather(
            inherited.new_page(),
            alternate.new_page(),
            rejected.new_page(),
            inherited.new_page(),
        )
        await asyncio.gather(
            visit(main, "/inherited", "first"),
            visit(other, "/explicit", "second"),
            challenge(bad, ORIGIN + "/bad", 407),
            challenge(site, "http://challenge.test/site", 401),
        )
        assert ("/bad", "denied") in hits
        assert not any(p == "/bad" and who in ("first", "second") for p, who in hits)
        assert ("/site", "first") in hits and origin_auth and not any(origin_auth)
        await inherited.close()
        assert len(workers) == 1 and workers[0].done()
        await visit(other, "/still-explicit", "second")
        await visit(task.page, "/main", "first")
        fresh = await task.new_context()
        await visit(await fresh.new_page(), "/again", "first")
    assert len(workers) == 2 and workers[1].done()
