# SPDX-License-Identifier: GPL-3.0-only
"""Observe Playwright controller exits and isolate external CDP attachments.

The public launch API has no hook for target ownership. Only this adapter
depends on the transport in the pinned Python package. It never edits a shared
installation, sets process-global environment variables or runs in a page.
"""

import asyncio
import os
import shutil
import tempfile
from pathlib import Path

from playwright._impl._driver import compute_driver_executable, get_driver_env
from playwright._impl.out_of_process import PlaywrightClient
from playwright._impl.transport import PipeTransport
from playwright.async_api import Playwright

from ._lifecycle import protected, rollback
from .controller_source import patched_bundle


def _entrypoint(original: Path, private: Path) -> Path:
    package = original.parent
    lib = private / "lib"
    lib.mkdir()
    for path in package.iterdir():
        if path.name not in ("lib", "cli.js"):
            (private / path.name).symlink_to(path)
    for path in (package / "lib").iterdir():
        if path.name != "coreBundle.js":
            (lib / path.name).symlink_to(path)

    # Resolve all browser data, support modules and upstream notices from the
    # installed package. Only the command and the changed file need copies.
    bundle = (package / "lib/coreBundle.js").read_bytes()
    (lib / "coreBundle.js").write_bytes(patched_bundle(bundle))
    shutil.copyfile(original, private / "cli.js")
    return private / "cli.js"


class _Pipe(PipeTransport):
    async def connect(self):
        self._stopped_future = asyncio.get_running_loop().create_future()
        # Bound the controller's young generation independently of Chromium.
        compact = os.environ.get("BB_COMPACT_CONTROLLER") == "1"
        self._proc = await asyncio.create_subprocess_exec(
            self.node,
            *(("--max-semi-space-size=2",) if compact else ()),
            self.entry,
            "run-driver",
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            limit=32768,
            env=get_driver_env(),
        )
        self._output = self._proc.stdin


class _Client(PlaywrightClient):
    def __init__(self, node, entry):
        self.node, self.entry = node, entry
        super().__init__()

    async def _run(self, connection):
        # Keep the original dispatcher, reader, error handling and shutdown.
        pipe = _Pipe(asyncio.get_running_loop())
        pipe.node, pipe.entry = self.node, self.entry
        pipe.on_message = self._transport.on_message
        connection.onmessage = pipe.send
        self._transport = pipe
        return await super()._run(connection)


def _watch_exit(client, runtime, callback):
    # Playwright 1.66.1 resolves this after joining the Node transport. A pipe
    # loss can skip the usual per-browser disconnection events.
    if not isinstance(client, PlaywrightClient):
        return

    def closed(_):
        error = client._transport.on_error_future
        if error.done() and not error.cancelled():
            error.exception()  # EOF after initialization has no other waiter.
        if callback is not None:
            callback(runtime)

    client._close_promise.add_done_callback(closed)


async def start_controller(on_exit=None, *, manager=None):
    if manager is not None:
        runtime = await manager.start()
        _watch_exit(getattr(manager, "_client", None), runtime, on_exit)
        return runtime

    node, cli = compute_driver_executable()
    private = tempfile.TemporaryDirectory(prefix="bb-controller-")
    client = None
    try:
        entry = _entrypoint(Path(cli).resolve(), Path(private.name))
        client = _Client(node, entry)
        playwright = Playwright(await protected(client._playwright))
    except BaseException as cause:
        if client is not None:
            await rollback(client.stop(), cause)
        private.cleanup()
        raise

    async def stop():
        nonlocal private
        try:
            await protected(client.stop())
        finally:
            if private is not None:
                private.cleanup()
                private = None

    playwright.stop = stop
    _watch_exit(client, playwright, on_exit)
    return playwright
