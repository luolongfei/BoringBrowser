# SPDX-License-Identifier: GPL-3.0-only
"""CDP relay lifetime checks with in-memory endpoints and no browser."""

import asyncio
import weakref
from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from aiohttp import WSMsgType

from boringbrowser import server


class Record(SimpleNamespace):
    """Weak-referenceable stand-in for a session or a WebSocket message."""


class Text(str):
    pass


class Binary(bytearray):
    pass


class Socket:
    def __init__(self):
        self.queue = asyncio.Queue()
        self.reading = asyncio.Event()
        self.sending = asyncio.Event()
        self.writable = asyncio.Event()
        self.prepare = AsyncMock()
        self.close = AsyncMock()

    def can_prepare(self, request):
        return True

    def __aiter__(self):
        return self

    async def __anext__(self):
        self.reading.set()
        message = await self.queue.get()
        if message is None:
            raise StopAsyncIteration
        return message

    async def send_str(self, data):
        self.sent = weakref.ref(data)
        self.sending.set()
        await self.writable.wait()

    send_bytes = send_str


@pytest.fixture
async def link(monkeypatch):
    downstream, upstream = Socket(), Socket()
    client = SimpleNamespace(ws_connect=lambda *_a, **_kw: nullcontext(upstream))
    monkeypatch.setattr(server, "ClientSession", lambda: nullcontext(client))
    monkeypatch.setattr(server.web, "WebSocketResponse", lambda **kw: downstream)
    auth = SimpleNamespace(
        request=lambda text: Text("request " + text), close=AsyncMock()
    )

    async def observe(text):
        pass

    auth.response = observe
    monkeypatch.setattr(server.context_proxy, "for_session", lambda *_: auth)
    monkeypatch.setattr(
        server.context_proxy, "clean_event", lambda text: Text("response " + text)
    )
    relay = server.Relay(public_url="ws://test.invalid")
    session = Record(id="one", phase="running", connections=set(), endpoint="test")
    token = relay.grant(session)["ws"].split("/")[-1]
    request = SimpleNamespace(headers={}, match_info={"ticket": token})
    task = asyncio.create_task(relay.connect(request))
    try:
        async with asyncio.timeout(2):
            for socket in downstream, upstream:
                await socket.reading.wait()
                socket.reading.clear()
        assert session.connections == {downstream}
        yield downstream, upstream, auth, task, session
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        relay._expiry.cancel()


@pytest.mark.parametrize("direction", ["request", "response"])
@pytest.mark.parametrize("binary", [False, True])
async def test_idle_relay_releases_frame_after_backpressure(link, direction, binary):
    downstream, upstream, *_ = link
    source, dest = (
        (downstream, upstream) if direction == "request" else (upstream, downstream)
    )
    frame = Record(
        type=WSMsgType.BINARY if binary else WSMsgType.TEXT,
        data=Binary(b"value") if binary else Text("value"),
    )
    message, original = weakref.ref(frame), weakref.ref(frame.data)
    source.queue.put_nowait(frame)
    del frame
    async with asyncio.timeout(2):
        await dest.sending.wait()
        assert dest.sent() == (b"value" if binary else direction + " value")
        dest.writable.set()
        await source.reading.wait()
    assert message() is None and original() is None and dest.sent() is None


async def test_cancelled_disconnect_drains_auth_and_releases_slot(link):
    downstream, _, auth, task, session = link
    started, released, drained = asyncio.Event(), asyncio.Event(), asyncio.Event()

    async def teardown():
        started.set()
        await released.wait()
        drained.set()

    auth.close.side_effect = teardown
    task.cancel()
    try:
        async with asyncio.timeout(2):
            await started.wait()
            task.cancel()
            await asyncio.sleep(0)
            assert session.connections == {downstream}
    finally:
        released.set()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert drained.is_set()
    assert not session.connections
    downstream.close.assert_awaited_once()


async def test_auth_cleanup_failure_still_releases_slot(link):
    downstream, upstream, auth, task, session = link
    auth.close.side_effect = RuntimeError("synthetic cleanup error")
    upstream.queue.put_nowait(None)
    async with asyncio.timeout(2):
        with pytest.raises(RuntimeError, match="synthetic cleanup error"):
            await task
    assert not session.connections
    downstream.close.assert_awaited_once()
