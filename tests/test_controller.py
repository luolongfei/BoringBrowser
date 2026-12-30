# SPDX-License-Identifier: GPL-3.0-only
"""Private controller lifetimes and persistent tabs across a real CDP lease."""

import asyncio
import tempfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from aiohttp import web
from aiohttp.test_utils import TestServer

from boringbrowser import Client, Driver, controller
from boringbrowser.server import frontend, supervise


@pytest.fixture
def copies(monkeypatch):
    paths = []
    original = controller._entrypoint

    def track(cli, private):
        paths.append(private)
        return original(cli, private)

    monkeypatch.setattr(controller, "_entrypoint", track)
    return paths


async def test_local_driver_needs_no_private_copy(tmp_path, copies):
    async with Driver(tmp_path) as driver:
        assert driver.pw is not None
    assert copies == []


async def test_unknown_bundle_leaves_installation_untouched(
    tmp_path, monkeypatch, copies
):
    cli = tmp_path / "cli.js"
    cli.write_bytes(b"unchanged")
    source = tmp_path / "lib" / "coreBundle.js"
    source.parent.mkdir()
    source.write_bytes(b"unrecognized")
    monkeypatch.setattr(
        controller, "compute_driver_executable", lambda: ("unused", cli)
    )
    with pytest.raises(ValueError, match="checksum"):
        await controller.start_controller()
    (private,) = copies
    assert not private.exists()
    assert cli.read_bytes() == b"unchanged" and source.read_bytes() == b"unrecognized"


async def test_failed_wrapper_releases_started_controller(monkeypatch, copies):
    ready = asyncio.get_running_loop().create_future()
    ready.set_result(object())
    client = SimpleNamespace(_playwright=ready, stop=AsyncMock())
    monkeypatch.setattr(controller, "_Client", lambda *_: client)
    monkeypatch.setattr(
        controller, "Playwright", Mock(side_effect=RuntimeError("wrapper"))
    )
    with pytest.raises(RuntimeError, match="wrapper"):
        await controller.start_controller()
    client.stop.assert_awaited_once()
    assert not copies[0].exists()


async def test_cancelled_start_waits_for_controller_cleanup(monkeypatch, copies):
    started = asyncio.Event()
    ready = asyncio.get_running_loop().create_future()
    stop = AsyncMock()

    def pending(*_):
        started.set()
        return SimpleNamespace(_playwright=ready, stop=stop)

    monkeypatch.setattr(controller, "_Client", pending)
    async with asyncio.timeout(5):
        task = asyncio.create_task(controller.start_controller())
        await started.wait()
        task.cancel()
        ready.set_result(object())
        with pytest.raises(asyncio.CancelledError):
            await task
    stop.assert_awaited_once()
    assert not copies[0].exists()


async def test_failed_shutdown_still_removes_copy(monkeypatch, copies):
    stop = controller._Client.stop

    async def failed(self):
        await stop(self)
        raise RuntimeError("shutdown")

    monkeypatch.setattr(controller._Client, "stop", failed)
    runtime = await controller.start_controller()
    with pytest.raises(RuntimeError, match="shutdown"):
        await runtime.stop()
    assert not copies[0].exists()


async def test_stop_while_remote_tab_is_open_restores_only_primary(tmp_path, copies):
    primary = "http://restore.test/primary"
    other = "http://restore.test/other"
    requests = []

    async def reply(request):
        # Only serve the two synthetic URLs. Never resolve or forward them.
        if request.raw_path not in (primary, other):
            return web.Response(status=403)
        requests.append(request.raw_path)
        return web.Response(text="local", headers={"Cache-Control": "no-store"})

    app = web.Application()
    app.router.add_route("*", "/{path:.*}", reply)
    with tempfile.TemporaryDirectory(dir="/tmp", prefix="bb-") as folder:
        sock = Path(folder) / "driver.sock"
        async with (
            TestServer(app, host="127.0.0.1") as site,
            supervise(tmp_path, sock, {"test": ["default"]}, port=0) as api,
            TestServer(frontend(sock)) as server,
            Client(server.make_url("/"), "test") as client,
        ):
            profile = await client.create(
                mode="persistent",
                startup={"restoreTabs": True},
                proxy={"server": f"http://127.0.0.1:{site.port}"},
            )
            ident = profile["id"]
            info = await client.launch(ident)
            async with client.attach(info) as task:
                await task.page.goto(primary)
                extra = await task.new_context()
                foreign = await extra.new_page()
                await foreign.goto(other)
                assert requests == [primary, other] and not foreign.is_closed()
                # Stop before SDK detachment can dispose of its own context.
                await client.stop(info)
            assert api.driver.store.data["profiles"][ident]["lastTabs"] == [primary]
            async with client.task(ident):
                assert requests == [primary, other, primary]
            (private,) = copies
            assert (private / "lib/coreBundle.js").is_file()
    assert not private.exists()


@pytest.mark.parametrize("compact", [False, True])
async def test_only_private_controller_may_get_compact_heap(monkeypatch, compact):
    key = "BB_COMPACT_CONTROLLER"
    if compact:
        monkeypatch.setenv(key, "1")
    else:
        monkeypatch.delenv(key, raising=False)
    original = asyncio.create_subprocess_exec
    calls = []

    async def capture(*args, **kwargs):
        calls.append(args)
        return await original(*args, **kwargs)

    monkeypatch.setattr(asyncio, "create_subprocess_exec", capture)
    runtime = await controller.start_controller()
    try:
        assert len(calls) == 1
        args = calls[0]
        assert args[-1] == "run-driver" and Path(args[-2]).name == "cli.js"
        assert args[1:-2] == (("--max-semi-space-size=2",) if compact else ())
    finally:
        await runtime.stop()
