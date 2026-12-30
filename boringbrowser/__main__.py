"""Start a desktop window, service or local SDK child."""

import argparse
import asyncio
import json
import os
import signal
import sys

from .api import API
from .driver import Driver
from .gateway import start
from .open_browser import add_open_options, run_open
from .server import Relay, handle, keyring, supervise


async def stdio():
    async with Relay(port=0) as relay, Driver() as driver:
        api = API(driver, relay)
        while line := await asyncio.to_thread(sys.stdin.buffer.readline):
            try:
                rpc = json.loads(line)
                result, _ = await handle(api, rpc["path"], rpc["data"], "*", False)
            except (KeyError, ValueError, TypeError):
                result = {"success": False, "code": "invalid_request"}
            print(json.dumps(result), flush=True)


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
