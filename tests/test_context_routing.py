# SPDX-License-Identifier: GPL-3.0-only
"""Playwright request routing and origin login through a loopback HTTP proxy."""

import base64
import secrets
from urllib.parse import urlsplit

import pytest
from aiohttp import web
from aiohttp.test_utils import TestServer
from test_context_proxy import challenge
from test_context_proxy import remote as remote
from test_proxy_browser import ORIGIN, proxy, visit


async def test_inherited_proxy_with_request_routing(remote):
    _, client = remote
    async with proxy("saved") as (saved, hits):
        profile = await client.create(mode="temporary", proxy=saved)
        async with client.task(profile["id"]) as task:
            routed = []

            async def forward(route):
                routed.append(urlsplit(route.request.url).path)
                await route.fallback()

            for path in ("/first", "/reopened"):
                async with await task.new_context() as ctx:
                    page = await ctx.new_page()
                    await page.route("**/*", forward)
                    await visit(page, path, "saved")
                    assert path in routed and (path, "authenticated") in hits
            async with await task.new_context() as ctx:
                # Even an unrelated route enables Playwright's auth handler.
                await ctx.route("**/unused", forward)
                await visit(await ctx.new_page(), "/unmatched", "saved")
                assert "/unmatched" not in routed


async def test_routed_explicit_proxy_never_falls_back(remote):
    _, client = remote
    async with proxy("default") as (saved, stored), proxy("other") as (other, hits):
        profile = await client.create(mode="temporary", proxy=saved)
        async with (
            client.task(profile["id"]) as task,
            await task.new_context() as inherited,
        ):
            original = await inherited.new_page()
            await visit(original, "/default", "default")
            for valid in (True, False, True):
                override = other if valid else {**other, "password": "invalid"}
                async with await task.new_context(proxy=override) as ctx:
                    page = await ctx.new_page()
                    await page.route("**/*", lambda route: route.fallback())
                    if valid:
                        await visit(page, "/ok", "other")
                    else:
                        await challenge(page, ORIGIN + "/reject", 407)
            await visit(original, "/after", "default")
            assert hits.count(("/ok", "authenticated")) == 2
            assert ("/reject", "denied") in hits
            assert ("/reject", "authenticated") not in hits
            assert not any(path in ("/ok", "/reject") for path, _ in stored)
            assert not any(path in ("/default", "/after") for path, _ in hits)


@pytest.fixture
async def login_proxy():
    """Validate only synthetic credentials. Never resolve or forward a request."""
    network = {"username": "network", "password": secrets.token_hex(12)}
    website = {
        "username": "website",
        "password": secrets.token_hex(12),
        "origin": ORIGIN,
    }
    challenges = []

    def basic(account):
        pair = f"{account['username']}:{account['password']}".encode()
        return "Basic " + base64.b64encode(pair).decode()

    async def respond(req):
        if req.method != "GET" or req.raw_path != ORIGIN + "/login":
            return web.Response(status=403)
        if req.headers.get("Proxy-Authorization") != basic(network):
            challenges.append(407)
            return web.Response(
                status=407, headers={"Proxy-Authenticate": 'Basic realm="proxy"'}
            )
        if req.headers.get("Authorization") != basic(website):
            challenges.append(401)
            return web.Response(
                status=401, headers={"WWW-Authenticate": 'Basic realm="site"'}
            )
        return web.Response(text="ok", headers={"Cache-Control": "no-store"})

    app = web.Application()
    app.router.add_route("*", "/{target:.*}", respond)
    async with TestServer(app, host="127.0.0.1") as server:
        yield (
            {**network, "server": f"http://127.0.0.1:{server.port}"},
            website,
            challenges,
        )


@pytest.mark.parametrize("explicit", [False, True], ids=["inherited", "explicit"])
async def test_site_login_through_proxy(remote, login_proxy, explicit):
    _, client = remote
    network, website, challenges = login_proxy
    profile = await client.create(mode="temporary", proxy=network)
    async with client.task(profile["id"]) as task:
        options = {"proxy": network} if explicit else {}
        async with await task.browser.new_context(
            http_credentials=website, **options
        ) as ctx:
            await visit(await ctx.new_page(), "/login", "ok")
            assert challenges == [407, 401]
