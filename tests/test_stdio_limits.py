# SPDX-License-Identifier: GPL-3.0-only
"""Local SDK framing and pipe shutdown, using only synthetic requests."""

import asyncio
import json
import os
import subprocess
import sys
import weakref
from types import SimpleNamespace

import pytest

from boringbrowser import __main__ as cli


def child_env(root):
    env = {k: v for k, v in os.environ.items() if not k.startswith("BB_")}
    return {**env, "BB_DATA": str(root)}


@pytest.mark.parametrize("fragmented", [False, True])
async def test_skip_oversized_frame_without_dispatching_its_suffix(fragmented):
    seen = []
    reader, replies = asyncio.StreamReader(limit=64), asyncio.Queue()

    async def dispatch(path, *_):
        seen.append(path)
        return path

    async with asyncio.timeout(3):
        worker = asyncio.create_task(
            cli._stdio_requests(
                SimpleNamespace(dispatch=dispatch), reader, replies.put_nowait
            )
        )
        for _ in range(3):
            reader.feed_data(b"x" * 65)
            if fragmented:
                await asyncio.sleep(0)
        reader.feed_data(b'{"path":"/must-not-run","data":{}}\n')
        reader.feed_data(b'{"requestId":1,"path":"/next","data":{}}\n')
        assert await replies.get() == {"success": False, "code": "request_too_large"}
        assert await replies.get() == {"success": True, "requestId": 1, "data": "/next"}
        reader.feed_data(b"x" * 65)
        reader.feed_eof()
        await worker
    assert seen == ["/next"]
    assert replies.get_nowait() == {"success": False, "code": "request_too_large"}
    assert replies.empty()


async def test_idle_reader_releases_last_payload():
    class Marker:
        pass

    reader, replies = asyncio.StreamReader(), asyncio.Queue()
    references = []

    async def dispatch(path, data, *_):
        data["marker"] = Marker()
        references.append(weakref.ref(data["marker"]))
        return {}

    async with asyncio.timeout(3):
        worker = asyncio.create_task(
            cli._stdio_requests(
                SimpleNamespace(dispatch=dispatch), reader, replies.put_nowait
            )
        )
        try:
            reader.feed_data(b'{"path":"/legacy","data":{}}\n')
            await replies.get()
            assert references[0]() is None
        finally:
            reader.feed_eof()
            await worker


async def test_half_close_only_bounds_stalled_output():
    reader, replies = asyncio.StreamReader(), cli._Replies()
    replies.transport = SimpleNamespace(
        get_write_buffer_size=lambda: 100, abort=lambda: None
    )
    requests = cli._Requests(reader, replies)
    replies.pause_writing()
    assert replies.deadline is None
    replies.resume_writing()
    requests.eof_received()
    assert replies.deadline is None
    replies.pause_writing()
    deadline = replies.deadline
    assert deadline is not None
    replies.resume_writing()
    assert deadline.cancelled()


async def test_backpressure_is_cancellable_and_does_not_block_release(monkeypatch):
    monkeypatch.setattr(cli, "_MAX_CALLS", 1)
    reader, replies = asyncio.StreamReader(), asyncio.Queue()
    writable, entered, stopped = asyncio.Event(), asyncio.Event(), asyncio.Event()

    async def dispatch(path, *_):
        (stopped if path == "/v1/stop" else entered).set()
        return path

    async with asyncio.timeout(3):
        worker = asyncio.create_task(
            cli._stdio_requests(
                SimpleNamespace(dispatch=dispatch), reader, replies.put_nowait, writable
            )
        )
        reader.feed_data(b'{"requestId":1,"path":"/v1/start","data":{}}\n')
        await entered.wait()
        reader.feed_data(b'{"requestId":2,"path":"/v1/stop","data":{}}\n')
        await stopped.wait()
        assert replies.empty()
        reader.feed_data(b'{"cancel":1}\n')
        await asyncio.sleep(0)
        writable.set()
        assert (await replies.get())["requestId"] == 2
        reader.feed_eof()
        await worker
    assert replies.empty()


def test_cli_byte_limit_and_legacy_replies(tmp_path):
    # Legacy requests still receive one reply per line, in order.
    prefix = b'{"path":"/v1/health","data":{"value":"'
    suffix = b'"}}\n'
    fill = b"x" * (1024**2 - len(prefix + suffix))
    exact = prefix + fill + suffix
    oversized = prefix + fill + b"x" + suffix
    stream = exact + oversized + b"invalid\n" + prefix + suffix
    child = subprocess.run(
        [sys.executable, "-m", "boringbrowser", "stdio"],
        env=child_env(tmp_path),
        input=stream,
        capture_output=True,
        timeout=10,
    )
    assert child.returncode == 0 and not child.stderr
    ok = {"success": True, "data": {"ok": True}}
    assert list(map(json.loads, child.stdout.splitlines())) == [
        ok,
        {"success": False, "code": "request_too_large"},
        {"success": False, "code": "invalid_request"},
        ok,
    ]


def test_cli_closed_output_releases_child_without_stdin_eof(tmp_path):
    with subprocess.Popen(
        [sys.executable, "-m", "boringbrowser", "stdio"],
        env=child_env(tmp_path),
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    ) as child:
        child.stdout.close()
        try:
            assert child.wait(timeout=10) == 0
            assert not child.stderr.read()
        finally:
            if child.poll() is None:
                child.kill()
