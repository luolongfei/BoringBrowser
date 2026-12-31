"""Start a desktop window, service or local SDK child."""

import argparse
import asyncio
import json
import os
import signal
import stat
import sys

from .gateway import desktop_mode, request_json, start
from .open_browser import add_open_options, run_open

_MAX_CALLS = 32
_MAX_FRAME = 1024**2  # Includes the line feed, as in the Node client.
_RELEASE = {
    "/v1/stop",
    "/v1/finish",
    "/v1/stop-all",
    "/browser/close",
    "/browser/close/all",
    "/browser/close/byseqs",
    "/rpa/stop",
}


async def _read_frame(reader):
    """Discard one oversized frame, including fragments after the limit."""
    oversized = False
    while True:
        try:
            line = await reader.readuntil()
        except asyncio.LimitOverrunError as exc:
            # readline() loses the distinction between an overlong fragment
            # and a complete line. Keep the delimiter for the next read.
            await reader.readexactly(exc.consumed)
            oversized = True
            continue
        except asyncio.IncompleteReadError as exc:
            line = exc.partial
        except ConnectionError:
            return b""
        return None if oversized else line


async def _stdio_requests(api, reader, send, writable=None):
    """Multiplex local calls. A waiting launch must never block its own release."""
    from .server import handle

    pending = {}

    async def reply(ident, result):
        if writable is not None:
            while not writable.is_set():
                await writable.wait()
        if ident is not None:
            result["requestId"] = ident
        send(result)

    async def run(ident, path, data):
        result, _ = await handle(api, path, data, "*", False)
        await reply(ident, result)

    async with asyncio.TaskGroup() as tasks:
        try:
            while True:
                # The next read may be hours away. Only active jobs should
                # retain a parsed payload, especially large cookie imports.
                line = rpc = ident = path = data = job = None
                line = await _read_frame(reader)
                if line == b"":
                    break
                if line is None:
                    await reply(None, {"success": False, "code": "request_too_large"})
                    continue
                try:
                    rpc = request_json(line)
                except (ValueError, RecursionError):
                    rpc = None
                if not isinstance(rpc, dict):
                    await reply(None, {"success": False, "code": "invalid_request"})
                    continue
                if set(rpc) == {"cancel"} and type(rpc["cancel"]) is int:
                    if job := pending.get(rpc["cancel"]):
                        job.cancel()
                    continue
                ident = rpc.get("requestId")
                if "requestId" in rpc and (
                    type(ident) is not int or not 0 < ident < 2**53 or ident in pending
                ):
                    # An untrusted or duplicate ID cannot safely identify a caller.
                    await reply(None, {"success": False, "code": "invalid_request"})
                    continue
                path, data = rpc.get("path"), rpc.get("data")
                if (
                    not isinstance(path, str)
                    or not path.startswith("/")
                    or path.startswith("//")
                    or not isinstance(data, dict)
                ):
                    await reply(ident, {"success": False, "code": "invalid_request"})
                elif ident is None:
                    # Pre-0.2 clients match untagged responses in input order.
                    await run(None, path, data)
                elif len(pending) >= (
                    _MAX_CALLS * 2 if path in _RELEASE else _MAX_CALLS
                ):
                    await reply(ident, {"success": False, "code": "driver_busy"})
                else:
                    job = tasks.create_task(run(ident, path, data))
                    pending[ident] = job
                    job.add_done_callback(lambda _, key=ident: pending.pop(key, None))
        finally:
            for job in pending.values():
                job.cancel()


class _Replies(asyncio.Protocol):
    """Writing a slow SDK pipe must not stall browser cleanup or task timers."""

    worker = None
    transport = None
    ending = False
    deadline = None

    def __init__(self):
        self.writable = asyncio.Event()
        self.writable.set()
        self.closed = asyncio.Event()

    def pause_writing(self):
        self.writable.clear()
        if self.ending:
            self.bound_flush()

    def resume_writing(self):
        self.writable.set()
        if self.deadline is not None:
            self.deadline.cancel()
            self.deadline = None

    def connection_lost(self, exc):
        self.closed.set()
        self.resume_writing()
        if self.worker is not None:
            self.worker.cancel()

    def bound_flush(self):
        # The SDK escalates to SIGTERM after five seconds. Cap only a stalled
        # output pipe on shutdown, never a slow but valid legacy operation.
        if self.deadline is None and self.transport.get_write_buffer_size():
            self.deadline = asyncio.get_running_loop().call_later(
                2, self.transport.abort
            )

    def send(self, result):
        if self.transport is None:
            print(json.dumps(result), flush=True)
        elif not self.transport.is_closing():
            self.transport.write((json.dumps(result) + "\n").encode())


class _Requests(asyncio.StreamReaderProtocol):
    def __init__(self, reader, replies):
        super().__init__(reader)
        self.replies = replies

    def eof_received(self):
        self.replies.ending = True
        if not self.replies.writable.is_set():
            self.replies.bound_flush()
        return super().eof_received()


async def stdio():
    from .api import API
    from .driver import Driver
    from .server import Relay

    loop = asyncio.get_running_loop()
    replies = _Replies()
    reader = asyncio.StreamReader(limit=_MAX_FRAME - 1)
    transport = None
    try:
        mode = os.fstat(sys.stdout.fileno()).st_mode
        if stat.S_ISFIFO(mode) or stat.S_ISSOCK(mode):
            replies.transport, _ = await loop.connect_write_pipe(
                lambda: replies, sys.stdout.buffer
            )
        transport, _ = await loop.connect_read_pipe(
            lambda: _Requests(reader, replies), sys.stdin.buffer
        )
        idle = int(os.getenv("BB_IDLE_SECONDS", "60"))
        async with (
            Relay(port=0) as relay,
            Driver(idle_seconds=idle, external_cdp=True) as driver,
            asyncio.TaskGroup() as group,
        ):
            if replies.closed.is_set():
                return
            replies.worker = group.create_task(
                _stdio_requests(
                    API(driver, relay, desktop=desktop_mode()),
                    reader,
                    replies.send,
                    replies.writable,
                )
            )
    finally:
        if transport is not None:
            transport.close()
        if replies.transport is not None:
            replies.bound_flush()
            replies.transport.close()
            await replies.closed.wait()


async def serve(root, sock, host):
    from .server import keyring, supervise

    stop = asyncio.Event()
    for sig in (signal.SIGINT, signal.SIGTERM):
        asyncio.get_running_loop().add_signal_handler(sig, stop.set)
    async with supervise(
        root,
        sock,
        keyring(),
        int(os.getenv("BB_CDP_PORT", "8830")),
        host,
        os.getenv("BB_CDP_URL"),
    ):
        await stop.wait()


def main():
    parser = argparse.ArgumentParser(prog="boringbrowser")
    services = parser.add_subparsers(dest="service", required=True)
    for name in ("driver", "api", "web", "stdio"):
        services.add_parser(name)
    add_open_options(services.add_parser("open", help="Open a desktop browser"))
    args = parser.parse_args()
    if args.service == "open":
        run_open(args)
        return
    root = os.getenv("BB_DATA", "var")
    host = os.getenv("BB_HOST", "127.0.0.1")
    sock = os.getenv("BB_SOCKET", os.path.join(root, "run", "driver.sock"))
    if args.service == "stdio":
        asyncio.run(stdio())
    elif args.service == "driver":
        asyncio.run(serve(root, sock, host))
    else:
        start(args.service == "web", sock, host)


if __name__ == "__main__":
    main()
