# SPDX-License-Identifier: GPL-3.0-only
"""Borrowing consumes one ticket and never owns the running instance."""

import asyncio
from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, Mock, call

import pytest
from aiohttp import WSMsgType

from boringbrowser import Client, Error
from boringbrowser.client import CDPConnection, RemoteSession

OWNER = {"id": "sample", "instanceId": "a1" * 16}
TICKET = "ws://127.0.0.1:1/connect/" + "t" * 43
INFO = {**OWNER, "ws": TICKET, "mode": "resident"}


@pytest.fixture(params=["connection", "cdp_connection"])
def peer(request, monkeypatch):
    api = Client("http://127.0.0.1:1", "fixture")
    api.call = AsyncMock(return_value=INFO)
    direct = request.param == "cdp_connection"
    # Replace both transports so no selection error can start a driver or socket.
    reply = SimpleNamespace(type=WSMsgType.TEXT, data='{"id":1,"result":{}}')
    socket = Mock(
        closed=False,
        send_str=AsyncMock(),
        receive=AsyncMock(return_value=reply),
        close=AsyncMock(),
    )
    http = Mock(ws_connect=AsyncMock(return_value=socket), close=AsyncMock())
    monkeypatch.setattr("boringbrowser._cdp.ClientSession", lambda **kw: http)
    browser = Mock(contexts=[object()], is_connected=lambda: True, close=AsyncMock())
    handshake = AsyncMock(return_value=browser)
    runtime = MagicMock()
    runtime.__aenter__.return_value.chromium.connect_over_cdp = handshake
    monkeypatch.setattr("playwright.async_api.async_playwright", lambda: runtime)
    return SimpleNamespace(
        api=api,
        borrow=getattr(api, request.param),
        attach="attach_cdp" if direct else "attach",
        handshake=http.ws_connect if direct else handshake,
        close=socket.close if direct else browser.close,
        session=CDPConnection if direct else RemoteSession,
    )


async def test_single_launch_url_has_no_effect_on_later_launches_or_ownership(peer):
    api = peer.api
    guard = "1a" * 16
    start = {"ignore_urls": True, "start_url": "https://example.test/read?a=b"}
    api.call.side_effect = [{**INFO, "startId": guard}, {}, INFO]
    task = api.cdp_task if peer.attach == "attach_cdp" else api.task
    async with task("sample", **start):
        pass
    await api.launch("sample")
    assert api.call.await_args_list == [
        call("/v1/start", id="sample", **start, requireAttachment=True),
        call("/v1/finish", **OWNER, ifStartId=guard),
        call("/v1/start", id="sample"),
    ]


async def test_single_launch_url_requires_an_explicit_override(peer):
    start = {"start_url": "https://example.test/"}
    for options in (
        start,
        {**start, "ignore_urls": False},
        {**start, "ignore_urls": 1},
        {"start_url": None, "ignore_urls": True},
        {"start_url": [], "ignore_urls": True},
        {"startUrl": "https://example.test/", "ignore_urls": True},
        {**start, "ignoreUrls": True},
        {"newPageUrl": "https://example.test/", "ignoreDefaultUrls": True},
    ):
        with pytest.raises(Error, match="^invalid_url_override$"):
            await peer.api.launch("sample", **options)
    with pytest.raises(TypeError):
        await peer.api.connect("sample", ignore_urls=True, **start)
    with pytest.raises(TypeError):
        peer.borrow("sample", ignore_urls=True, **start)
    peer.api.call.assert_not_awaited()
    peer.handshake.assert_not_awaited()


async def test_borrow_listed_instance_without_changing_ownership(peer):
    api = peer.api
    api.call.side_effect = [[OWNER], INFO, {}]
    (row,) = await api.instances()
    server = "http://127.0.0.1:18081"
    async with peer.borrow(
        row["id"], instance_id=row["instanceId"], proxy={"server": server + "/"}
    ) as session:
        assert isinstance(session, peer.session)
        assert "ws" not in session.info
        await api.close()  # Delivered connections outlive the HTTP pool.
        peer.close.assert_not_awaited()
        session.info.update(id="other", instanceId="replacement")
        await session.checkpoint()
    assert api.call.await_args_list == [
        call("/v1/instances"),
        call("/v1/connect", **OWNER, proxy={"server": server}),
        call("/v1/checkpoint", **OWNER),
    ]
    peer.handshake.assert_awaited_once()
    assert peer.handshake.await_args.args == (TICKET,)
    peer.close.assert_awaited_once_with()


@pytest.mark.parametrize("failure", [RuntimeError("body"), asyncio.CancelledError()])
async def test_unpinned_borrow_preserves_body_failure(peer, failure):
    with pytest.raises(type(failure)) as raised:
        async with peer.borrow("sample"):
            raise failure
    assert raised.value is failure
    peer.api.call.assert_awaited_once_with("/v1/connect", id="sample")
    peer.close.assert_awaited_once_with()


async def test_invalid_borrow_never_requests_a_ticket(peer):
    for options in ({"instance_id": ""}, {"instance_id": 1}, {"proxy": {}}):
        with pytest.raises(Error):
            async with peer.borrow("sample", **options):
                pytest.fail("invalid selector")
    peer.api.call.assert_not_awaited()


@pytest.mark.parametrize(
    "override,code",
    [
        ({"id": "other"}, "invalid_response"),
        ({"instanceId": "new"}, "instance_changed"),
    ],
)
async def test_mismatched_receipt_is_never_consumed(peer, override, code):
    peer.api.call.return_value = {**INFO, **override}
    with pytest.raises(Error, match=code):
        async with peer.borrow("sample", instance_id=OWNER["instanceId"]):
            pytest.fail("wrong instance")
    peer.api.call.assert_awaited_once_with("/v1/connect", **OWNER)
    peer.handshake.assert_not_awaited()


async def test_failed_handshake_does_not_retry_or_stop(peer):
    peer.handshake.side_effect = OSError("synthetic")
    with pytest.raises(Error, match="cdp_connect_failed"):
        async with peer.borrow("sample"):
            pytest.fail("attachment failed")
    peer.handshake.assert_awaited_once()
    peer.api.call.assert_awaited_once_with("/v1/connect", id="sample")


@pytest.mark.parametrize("stage", ["receipt", "delivery"])
async def test_close_invalidates_pending_borrow_only(peer, stage):
    api = peer.api
    attach = getattr(api, peer.attach)

    async def receipt(*args, **kwargs):
        if stage == "receipt":
            await api.close()
        return INFO

    @asynccontextmanager
    async def before_delivery(info):
        async with attach(info) as session:
            await api.close()
            yield session

    api.call.side_effect = receipt
    setattr(api, peer.attach, before_delivery)
    with pytest.raises(Error, match="driver_disconnected"):
        async with peer.borrow("sample"):
            pytest.fail("abandoned connection delivered")
    api.call.assert_awaited_once_with("/v1/connect", id="sample")
    assert peer.handshake.await_count == peer.close.await_count == (stage == "delivery")
