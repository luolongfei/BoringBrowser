# SPDX-License-Identifier: GPL-3.0-only
"""Only loopback listeners and synthetic browser sessions."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from test_cancellation import Gate
from test_proxy_lifetime import adapter, establish

from boringbrowser import Session, proxy, proxy_check


def bridge():
    return proxy.AuthSocks(
        {"server": "socks5://127.0.0.1:1", "username": "u", "password": "p"}
    )


async def test_concurrent_start_cannot_orphan_a_listener(monkeypatch):
    handle = bridge()
    bind = asyncio.start_server
    listeners = []

    async def observe(*args, **kwargs):
        await asyncio.sleep(0)
        server = await bind(*args, **kwargs)
        listeners.append(server)
        return server

    monkeypatch.setattr(asyncio, "start_server", observe)
    try:
        results = await asyncio.gather(
            handle.start(), handle.start(), return_exceptions=True
        )
        await handle.close()
        assert not any(server.is_serving() for server in listeners)
        assert len(listeners) == 1
        assert {type(value) for value in results} == {dict, RuntimeError}
    finally:
        for server in listeners:
            server.close()
            await server.wait_closed()


async def test_cancel_during_listener_activation(monkeypatch):
    handle = bridge()
    activate = asyncio.Server.start_serving

    async def cancel(server):
        await activate(server)
        assert server.is_serving()
        asyncio.current_task().cancel()
        await asyncio.sleep(0)

    monkeypatch.setattr(asyncio.Server, "start_serving", cancel)
    try:
        with pytest.raises(asyncio.CancelledError):
            await asyncio.create_task(handle.start())
        assert not handle.server.is_serving()
        assert not handle.user and not handle.password
    finally:
        await handle.close()


@pytest.mark.parametrize("connected", [False, True])
async def test_cancel_close_still_releases_both_streams(monkeypatch, connected):
    gate = Gate()
    shutdown = proxy._shutdown
    writers = []

    async def blocked(writer):
        writers.append(writer)
        await gate.hold()
        await shutdown(writer)

    async with adapter() as (handle, reader, _, peer_r, peer_w):
        if connected:
            await establish(reader, peer_r, peer_w)
        monkeypatch.setattr(proxy, "_shutdown", blocked)
        try:
            await gate.cancel(handle.close())
            assert not handle.clients and not handle.finishing
            assert not handle.server.is_serving()
            assert len(writers) == 2 and all(w.is_closing() for w in writers)
            assert await reader.read() == await peer_r.read() == b""
        finally:
            for writer in writers:
                writer.close()


@pytest.mark.parametrize("startup", [False, True])
async def test_probe_cleanup_failure_preserves_cancellation(monkeypatch, startup):
    url = "http://health.test/check"
    route = {"server": "http://127.0.0.1:1"}
    monkeypatch.setenv("BB_PROXY_CHECK_URL", url)
    close = AsyncMock(side_effect=OSError("synthetic details"))
    context = SimpleNamespace(
        pages=[object()],
        new_page=AsyncMock(),
        close=close,
        route=AsyncMock(side_effect=asyncio.CancelledError("cancel check")),
    )
    if startup:
        browser = SimpleNamespace(new_context=AsyncMock(return_value=context))
        check = proxy_check.require_network(browser, route, url)
    else:
        profile = {"id": "probe", "size": [800, 600]}
        session = Session(None, profile, "temporary", "fixed", None)
        session.context = context
        session.finish = close
        driver = SimpleNamespace(launch=AsyncMock(return_value=session))
        check = proxy_check.check_proxy(driver, route)
    with pytest.raises(asyncio.CancelledError, match="cancel check") as caught:
        await check
    close.assert_awaited_once()
    assert not any("synthetic details" in n for n in caught.value.__notes__)
