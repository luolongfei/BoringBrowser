# SPDX-License-Identifier: GPL-3.0-only
"""Exercise desktop routing on loopback without launching a visible browser."""

import tempfile
from pathlib import Path
from unittest.mock import AsyncMock

import pytest
from aiohttp import web
from aiohttp.test_utils import TestServer

from boringbrowser import Client, Error
from boringbrowser.server import frontend, supervise


async def test_layout_wire_options():
    async def echo(request):
        assert request.headers["X-Api-Key"] == "demo"
        return web.json_response(
            {"success": True, "data": [request.path, await request.json()]}
        )

    app = web.Application()
    app.router.add_post("/{rest:.*}", echo)
    async with TestServer(app) as site, Client(site.make_url("/"), "demo") as client:
        assert await client.displays() == ["/alldisplays", {}]
        box = dict(type="box", width=600, height=360, col=2, ids=["a", "b"], spaceX=8)
        diagonal = dict(type="diagonal", width=600, height=360, offsetX=20, offsetY=12)
        for layout in (box, diagonal):
            assert await client.arrange_windows(**layout) == ["/windowbounds", layout]
        auto = dict(screenId=2, seqlist=[], orderBy="desc")
        assert await client.arrange_windows(flexible=True, **auto) == [
            "/windowbounds/flexable",
            auto,
        ]
        for options in ({}, {"headed": False}, {"headed": True}):
            assert await client.launch("a", **options) == [
                "/v1/start",
                {"id": "a", **options},
            ]
        with pytest.raises(Error, match="invalid_request"):
            await client.arrange_windows(flexible="false")
        with pytest.raises(Error, match="invalid_request"):
            await client.launch("a", headed=1)


async def test_layout_client_cannot_enable_desktop(tmp_path, monkeypatch):
    monkeypatch.delenv("BB_DESKTOP", raising=False)
    with tempfile.TemporaryDirectory(prefix="bb-layout-", dir="/tmp") as temp:
        sock = Path(temp) / "driver.sock"
        async with (
            supervise(tmp_path, sock, {"demo": "*"}, port=0) as api,
            TestServer(frontend(sock)) as site,
            Client(site.make_url("/"), "demo") as client,
        ):
            launch = AsyncMock(side_effect=AssertionError("unexpected browser launch"))
            monkeypatch.setattr(api.driver, "launch", launch)
            ident = (await client.create(name="synthetic"))["id"]
            with pytest.raises(Error, match="desktop_disabled"):
                await client.displays()
            with pytest.raises(Error, match="desktop_disabled"):
                await client.arrange_windows(type="box", width=600, height=360, col=1)
            with pytest.raises(Error, match="desktop_disabled"):
                await client.arrange_windows(flexible=True)
            with pytest.raises(Error, match="desktop_disabled"):
                await client.launch(ident, headed=True, BB_DESKTOP="1")
            launch.assert_not_awaited()
