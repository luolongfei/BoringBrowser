# SPDX-License-Identifier: GPL-3.0-only
"""Local SDK requests can finish in any order, including during shutdown."""

import asyncio
import json
from contextlib import asynccontextmanager
from types import SimpleNamespace

from boringbrowser import __main__ as cli


@asynccontextmanager
async def channel(dispatch):
    reader, replies = asyncio.StreamReader(), asyncio.Queue()

    def send(**rpc):
        reader.feed_data(json.dumps(rpc).encode() + b"\n")

    async with asyncio.timeout(3):
        task = asyncio.create_task(
            cli._stdio_requests(
                SimpleNamespace(dispatch=dispatch), reader, replies.put_nowait
            )
        )
        try:
            yield send, replies.get
        finally:
            reader.feed_eof()
            await task


async def test_waiters_leave_room_for_release(monkeypatch):
    monkeypatch.setattr(cli, "_MAX_CALLS", 1)
    released = asyncio.Event()

    async def dispatch(path, data, scope, admin):
        assert scope == "*" and not admin
        if path == "/v1/start":
            await released.wait()
        elif path == "/v1/finish":
            released.set()
        return data["label"]

    async with channel(dispatch) as (send, read):
        send(requestId=1, path="/v1/start", data={"label": "next"})
        send(requestId=2, path="/v1/start", data={})
        assert await read() == {"requestId": 2, "success": False, "code": "driver_busy"}
        send(requestId=3, path="/v1/finish", data={"label": "previous"})
        assert await read() == {"requestId": 3, "success": True, "data": "previous"}
        assert await read() == {"requestId": 1, "success": True, "data": "next"}


async def test_cancel_and_eof_clean_up_only_outstanding_calls():
    entered, exited = asyncio.Queue(), asyncio.Queue()

    async def dispatch(path, data, *_):
        entered.put_nowait(path)
        try:
            await asyncio.Event().wait()
        finally:
            exited.put_nowait(path)

    async with channel(dispatch) as (send, read):
        send(requestId=1, path="/first", data={})
        send(requestId=2, path="/second", data={})
        assert {await entered.get(), await entered.get()} == {"/first", "/second"}
        send(requestId=1, path="/duplicate", data={})
        assert await read() == {"success": False, "code": "invalid_request"}
        send(cancel=1)
        assert await exited.get() == "/first"
        assert exited.empty()
    assert exited.get_nowait() == "/second"


async def test_legacy_calls_and_redacted_errors():
    async def dispatch(path, *_):
        if path == "/error":
            raise RuntimeError("synthetic-secret")
        return path

    async with channel(dispatch) as (send, read):
        send(path="/legacy", data={})
        assert await read() == {"success": True, "data": "/legacy"}
        send(requestId=7, path="//invalid", data={})
        assert await read() == {
            "requestId": 7,
            "success": False,
            "code": "invalid_request",
        }
        send(requestId=8, path="/error", data={})
        assert await read() == {
            "requestId": 8,
            "success": False,
            "code": "operation_failed",
            "msg": "operation_failed",
        }
