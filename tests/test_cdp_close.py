# SPDX-License-Identifier: GPL-3.0-only
"""Client.close withdraws direct CDP handshakes without cancelling their callers."""

import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from aiohttp import WSMsgType

from boringbrowser import Client, Error


def info(key):
    return {
        "id": key,
        "instanceId": "instance-" + key,
        "ws": "ws://127.0.0.1:1/connect/" + key * 43,
    }


class Peer:
    def __init__(self, hold=None):
        self.entered = asyncio.Event()
        self.closing = asyncio.Event()
        self.release = asyncio.Event()
        self.release.set()
        self.ws = SimpleNamespace(closed=False, send_str=AsyncMock(), close=AsyncMock())

        async def wait(stage):
            if hold == stage:
                self.entered.set()
                await asyncio.Event().wait()

        async def connect(*_, **kwargs):
            await wait("upgrade")
            return self.ws

        async def receive():
            await wait("version")
            data = json.dumps({"id": self.ws.send_str.await_count, "result": {}})
            return SimpleNamespace(type=WSMsgType.TEXT, data=data)

        async def close():
            self.closing.set()
            await self.release.wait()

        self.ws.receive = receive
        self.http = SimpleNamespace(
            ws_connect=connect, close=AsyncMock(side_effect=close)
        )


@pytest.mark.parametrize("stage", ["upgrade", "version"])
@pytest.mark.parametrize("owned", [False, True])
async def test_close_withdraws_handshake_and_only_stops_owned_launch(
    monkeypatch, stage, owned
):
    client = Client("http://127.0.0.1:1", "fixture")
    peer = Peer(stage)
    monkeypatch.setattr(
        "boringbrowser._cdp.ClientSession", Mock(return_value=peer.http)
    )
    client.launch = AsyncMock(return_value=info("a"))
    client.stop, client.finish = AsyncMock(), AsyncMock()

    async def worker():
        scope = client.cdp_task("a") if owned else client.attach_cdp(info("a"))
        async with scope:
            pytest.fail("withdrawn connection was delivered")

    async with asyncio.timeout(3):
        job = asyncio.create_task(worker())
        await peer.entered.wait()
        await client.close()
        peer.http.close.assert_awaited_once()
        assert peer.ws.close.await_count == (stage == "version")
        with pytest.raises(Error) as failure:
            await job
    assert (failure.value.code, failure.value.status) == ("driver_disconnected", 502)
    assert failure.value.__context__ is None and not job.cancelling()
    if owned:
        client.stop.assert_awaited_once_with({"id": "a", "instanceId": "instance-a"})
    else:
        client.stop.assert_not_awaited()
    client.finish.assert_not_awaited()


async def test_close_joins_cleanup_but_leaves_delivered_and_next_generation(
    monkeypatch,
):
    client = Client("http://127.0.0.1:1", "fixture")
    live, pending, fresh = Peer(), Peer("version"), Peer()
    pending.release.clear()
    monkeypatch.setattr(
        "boringbrowser._cdp.ClientSession",
        Mock(side_effect=[live.http, pending.http, fresh.http]),
    )
    async with asyncio.timeout(3), client.attach_cdp(info("a")) as active:
        job = asyncio.create_task(client.attach_cdp(info("b")).__aenter__())
        await pending.entered.wait()
        first = asyncio.create_task(client.close())
        try:
            await pending.closing.wait()
            second = asyncio.create_task(client.close())
            await asyncio.sleep(0)
            first.cancel("first")
            await asyncio.sleep(0)
            first.cancel("again")
            async with client.attach_cdp(info("c")) as other:
                assert not first.done() and not second.done()
                pending.release.set()
                await second
                with pytest.raises(asyncio.CancelledError, match="first"):
                    await first
                with pytest.raises(Error, match="driver_disconnected"):
                    await job
                for connection in active, other:
                    assert await connection.send("Fixture.echo") == {}
        finally:
            pending.release.set()
    for peer in live, pending, fresh:
        peer.http.close.assert_awaited_once()
        peer.ws.close.assert_awaited_once()


async def test_caller_cancellation_wins_while_close_drains(monkeypatch):
    client = Client("http://127.0.0.1:1", "fixture")
    peer = Peer("upgrade")
    peer.release.clear()
    monkeypatch.setattr(
        "boringbrowser._cdp.ClientSession", Mock(return_value=peer.http)
    )
    async with asyncio.timeout(3):
        job = asyncio.create_task(client.attach_cdp(info("a")).__aenter__())
        await peer.entered.wait()
        job.cancel("caller")
        try:
            await peer.closing.wait()
            closing = asyncio.create_task(client.close())
            await asyncio.sleep(0)
            job.cancel("again")
            assert not job.done() and not closing.done()
        finally:
            peer.release.set()
        await closing
        with pytest.raises(asyncio.CancelledError, match="caller"):
            await job
    peer.http.close.assert_awaited_once()


async def test_transport_initiated_close_never_waits_for_itself(monkeypatch):
    client = Client("http://127.0.0.1:1", "fixture")
    peer = Peer()

    async def connect(*_, **kwargs):
        await client.close()
        return peer.ws

    peer.http.ws_connect = connect
    monkeypatch.setattr(
        "boringbrowser._cdp.ClientSession", Mock(return_value=peer.http)
    )
    async with asyncio.timeout(3):
        with pytest.raises(Error, match="driver_disconnected"):
            async with client.attach_cdp(info("a")):
                pytest.fail("stale connection was delivered")
    peer.ws.send_str.assert_not_awaited()
    peer.ws.close.assert_awaited_once()
    peer.http.close.assert_awaited_once()
