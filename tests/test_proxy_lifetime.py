# SPDX-License-Identifier: GPL-3.0-only
"""Synthetic sockets only. No traffic is forwarded to the requested host."""

import asyncio
from contextlib import asynccontextmanager

from boringbrowser import proxy

CONNECT = bytes((5, 1, 0, 1, 127, 0, 0, 1, 0, 80))
OK = bytes((5, 0)) + CONNECT[2:]


@asynccontextmanager
async def adapter():
    accepted = asyncio.Queue()

    def connected(reader, writer):
        accepted.put_nowait((reader, writer))

    async with (
        asyncio.timeout(5),
        await asyncio.start_server(connected, "127.0.0.1", 0) as target,
    ):
        bridge = proxy.AuthSocks(
            {
                "server": f"socks5://127.0.0.1:{target.sockets[0].getsockname()[1]}",
                "username": "u",
                "password": "p",
            }
        )
        route = await bridge.start()
        client_r, client_w = await asyncio.open_connection(
            "127.0.0.1", int(route["server"].rsplit(":", 1)[1])
        )
        client_w.write(bytes((5, 1, 0)) + CONNECT)
        assert await client_r.readexactly(2) == bytes((5, 0))
        peer_r, peer_w = await accepted.get()
        try:
            assert await peer_r.readexactly(3) == bytes((5, 1, 2))
            yield bridge, client_r, client_w, peer_r, peer_w
        finally:
            client_w.close()
            peer_w.close()
            await bridge.close()
            await asyncio.gather(
                client_w.wait_closed(), peer_w.wait_closed(), return_exceptions=True
            )


async def establish(r, peer_r, peer_w):
    peer_w.write(bytes((5, 2)))
    assert await peer_r.readexactly(5) == bytes((1, 1, 117, 1, 112))
    peer_w.write(bytes((1, 0)))
    assert await peer_r.readexactly(10) == CONNECT
    peer_w.write(OK)
    assert await r.readexactly(10) == OK


async def test_half_close_preserves_response():
    async with adapter() as (_, r, w, peer_r, peer_w):
        await establish(r, peer_r, peer_w)
        w.write(b"request")
        w.write_eof()
        assert await peer_r.read() == b"request"
        peer_w.write(b"late reply")
        peer_w.write_eof()
        assert await r.read() == b"late reply"


async def test_auth_refuses_anonymous_without_connect():
    async with adapter() as (_, r, _, peer_r, peer_w):
        peer_w.write(bytes((5, 0)))
        assert (await r.read())[1] != 0
        assert await peer_r.read() == b""


async def test_stop_during_auth_cancels_connections():
    async with adapter() as (bridge, r, _, peer_r, _):
        async with asyncio.timeout(1):
            await bridge.close()
        assert not bridge.clients and not bridge.finishing
        assert not bridge.user and not bridge.password
        assert await r.read() == await peer_r.read() == b""


async def test_stalled_auth_closes_both_sides(monkeypatch):
    monkeypatch.setattr(proxy, "HANDSHAKE_TIMEOUT", 0.25)
    async with adapter() as (_, r, _, peer_r, _):
        assert (await r.read())[1] != 0
        assert await peer_r.read() == b""


async def test_idle_half_close_ends_without_protocol_bytes(monkeypatch):
    monkeypatch.setattr(proxy, "HALF_CLOSE_IDLE", 0.1)
    async with adapter() as (_, r, w, peer_r, peer_w):
        await establish(r, peer_r, peer_w)
        w.write_eof()
        assert await peer_r.read() == b""
        assert await r.read() == b""


async def test_half_close_deadline_follows_progress(monkeypatch):
    monkeypatch.setattr(proxy, "HALF_CLOSE_IDLE", 0.4)
    async with adapter() as (_, r, w, peer_r, peer_w):
        await establish(r, peer_r, peer_w)
        w.write_eof()
        assert await peer_r.read() == b""
        for _ in range(6):
            await asyncio.sleep(0.09)
            peer_w.write(b"next")
            assert await r.readexactly(4) == b"next"
        peer_w.write_eof()
        assert await r.read() == b""
