"""Start a desktop window, service or local SDK child."""

import argparse
import asyncio
import json
import os
import signal
import sys

from .api import API
from .driver import Driver
from .gateway import desktop_mode, start
from .open_browser import add_open_options, run_open
from .server import Relay, handle, keyring, supervise

_MAX_CALLS = 32
_RELEASE = {
    "/v1/stop",
    "/v1/finish",
    "/v1/stop-all",
    "/browser/close",
    "/browser/close/all",
    "/browser/close/byseqs",
}


async def _stdio_requests(api, reader, send):
    """Multiplex local calls. A waiting launch must never block its own release."""
    pending = {}

    def reply(ident, result):
        if ident is not None:
            result["requestId"] = ident
        send(result)

    async def run(ident, path, data):
        result, _ = await handle(api, path, data, "*", False)
        reply(ident, result)

    async with asyncio.TaskGroup() as tasks:
        try:
            while line := await reader.readline():
                try:
                    rpc = json.loads(line)
                except (ValueError, RecursionError):
                    rpc = None
                if not isinstance(rpc, dict):
                    reply(None, {"success": False, "code": "invalid_request"})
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
                    reply(None, {"success": False, "code": "invalid_request"})
                    continue
                path, data = rpc.get("path"), rpc.get("data")
                if (
                    not isinstance(path, str)
                    or not path.startswith("/")
                    or path.startswith("//")
                    or not isinstance(data, dict)
                ):
                    reply(ident, {"success": False, "code": "invalid_request"})
                elif ident is None:
                    # Pre-0.2 clients match untagged responses in input order.
                    await run(None, path, data)
                elif len(pending) >= (
                    _MAX_CALLS * 2 if path in _RELEASE else _MAX_CALLS
                ):
                    reply(ident, {"success": False, "code": "driver_busy"})
                else:
                    job = tasks.create_task(run(ident, path, data))
                    pending[ident] = job
                    job.add_done_callback(lambda _, key=ident: pending.pop(key, None))
        finally:
            for job in pending.values():
                job.cancel()


async def stdio():
    reader = asyncio.StreamReader(limit=1024**2)
    transport, _ = await asyncio.get_running_loop().connect_read_pipe(
        lambda: asyncio.StreamReaderProtocol(reader), sys.stdin.buffer
    )
    try:
        async with Relay(port=0) as relay, Driver(external_cdp=True) as driver:
            await _stdio_requests(
                API(driver, relay, desktop=desktop_mode()),
                reader,
                lambda result: print(json.dumps(result), flush=True),
            )
    finally:
        transport.close()


async def serve(root, sock, host):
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
