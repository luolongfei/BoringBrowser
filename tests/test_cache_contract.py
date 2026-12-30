# SPDX-License-Identifier: GPL-3.0-only
"""Cache inspection must be bounded, read-only, and at least as selective as cleaning."""

import asyncio
import tempfile
from pathlib import Path

import pytest
from aiohttp.test_utils import TestServer

from boringbrowser import Client, Driver, Error, cache
from boringbrowser.api import API
from boringbrowser.server import frontend, supervise

USAGE = "/v1/environments/cache-usage"
CLEAR = "/v1/environments/clear-cache"


async def test_cache_bytes_via_independent_api():
    with tempfile.TemporaryDirectory(dir="/tmp") as tmp:
        root = Path(tmp)
        sock = root / "run" / "bb.sock"
        async with (
            supervise(root, sock, {"fixture": ["default"]}, port=0) as control,
            TestServer(frontend(sock)) as server,
            Client(server.make_url("/"), "fixture") as client,
        ):
            first = control.driver.configure(name="One")
            second = control.driver.configure(name="Two")
            base = root / "profiles" / first
            for folder, size in (
                ("Default/Cache/site", 237),
                ("GPUCache", 121),
                ("Default/Local Storage", 81),
                ("extensions_crx_cache", 83),
                ("Default/Code Cache", 99),
            ):
                file = base / folder / "a"
                file.parent.mkdir(parents=True)
                file.write_bytes(b"a" * size)
            expected = {
                "profiles": 2,
                "directories": 2,
                "files": 2,
                "bytes": 336,
                "partial": False,
            }
            assert await client.cache_usage(first, second, first) == expected
            assert await client.cache_usage(
                first, second, include_extension_cache=True
            ) == {**expected, "bytes": 419, "files": 3, "directories": 3}
            assert await control.driver.cache_usage(first, second) == expected
            assert (base / "Default/Cache/site/a").exists()
            assert await client.clear_cache(first) == {"profiles": 1, "directories": 2}
            assert (await client.cache_usage(first))["bytes"] == 0
            assert (await client.cache_usage(first, include_extension_cache=True))[
                "bytes"
            ] == 83
            assert (base / "Default/Local Storage/a").stat().st_size == 81


@pytest.mark.parametrize("path", [USAGE, CLEAR])
async def test_stale_or_unauthorized_batch_cannot_scan_or_remove(
    path, tmp_path, monkeypatch
):
    async with Driver(tmp_path) as drv:

        def forbidden(*a, **kw):
            pytest.fail("reached disk despite invalid request")

        monkeypatch.setattr(cache, "usage", forbidden)
        monkeypatch.setattr(cache, "discard", forbidden)
        api = API(drv, None)
        drv.store.data["groups"]["other"] = "Other"
        ids = [drv.configure(), drv.configure(groupId="other")]
        rows = await api.dispatch("/v1/environments", {}, "*", True)
        rev = {p["id"]: p["revision"] for p in rows}
        with pytest.raises(Error, match="not_found"):
            await api.dispatch(path, {"ids": ids}, ["default"])
        for fields in (
            {"includeExtensionCache": "1"},
            {"revisions": rev},
            {"path": "/"},
        ):
            with pytest.raises(Error):
                await api.dispatch(path, {"ids": ids, **fields}, "*")
        with pytest.raises(Error):
            await api.dispatch(path, {"ids": ids, "revisions": {}}, "*", True)
        drv.configure(ids[-1], name="Stop stale requests")
        with pytest.raises(Error, match="profile_changed"):
            await api.dispatch(path, {"ids": ids, "revisions": rev}, "*", True)


@pytest.mark.parametrize("mode", ["edit", "busy", "cancel", "shutdown"])
async def test_slow_measurement_does_not_block_profile_actions(
    mode, tmp_path, monkeypatch
):
    entered = asyncio.Event()
    release = asyncio.Event()

    async def slow(*args):
        entered.set()
        await release.wait()
        return {"bytes": 42}

    monkeypatch.setattr(cache, "usage", slow)
    async with Driver(tmp_path) as drv:
        a, b = drv.configure(), drv.configure()
        reading = asyncio.create_task(drv.cache_usage(a))
        await asyncio.wait_for(entered.wait(), timeout=2)
        with pytest.raises(Error, match="cache_usage_busy"):
            await drv.cache_usage(b)
        closing = None
        if mode == "edit":
            drv.configure(a, name="Updated")
        elif mode == "busy":
            drv.running[a] = object()
        elif mode == "shutdown":
            closing = asyncio.create_task(drv.close())
            await asyncio.sleep(0)
            assert not closing.done()
        else:
            reading.cancel()
        release.set()
        try:
            if mode == "cancel":
                with pytest.raises(asyncio.CancelledError):
                    await reading
            else:
                code = {
                    "edit": "profile_changed",
                    "busy": "environment_busy",
                    "shutdown": "driver_closed",
                }[mode]
                with pytest.raises(Error, match=code):
                    await reading
        finally:
            drv.running.pop(a, None)
            if closing:
                await closing
        assert not drv._cache_measuring
        if mode != "shutdown":
            assert await drv.cache_usage(a) == {"bytes": 42}


@pytest.mark.parametrize("read", ["available", "zero", "denied", "invalid"])
async def test_optional_volume_capacity_is_admin_only(tmp_path, monkeypatch, read):
    from types import SimpleNamespace

    calls = []

    def space(root):
        calls.append(root)
        assert root == tmp_path
        if read == "denied":
            raise OSError("private storage location")
        free = {"available": 100, "zero": 0, "invalid": -1}[read]
        return SimpleNamespace(total=2048, free=free)

    async with Driver(tmp_path, idle_seconds=60) as drv:
        api = API(drv, None)
        ident = drv.configure()
        monkeypatch.setattr(cache.shutil, "disk_usage", space)
        request = {"ids": [ident], "includeStorage": True}
        for scope, admin, path in [
            ("*", False, USAGE),
            (["default"], True, USAGE),
            ("*", True, CLEAR),
        ]:
            with pytest.raises(Error, match="unsupported_field"):
                await api.dispatch(path, request, scope, admin)
        with pytest.raises(Error):
            await api.dispatch(USAGE, dict(request, includeStorage=1), "*", True)
        with pytest.raises(Error, match="profile_changed"):
            await api.dispatch(
                USAGE, dict(request, revisions={ident: "stale"}), "*", True
            )
        reference = await api.dispatch(USAGE, {"ids": [ident]}, "*", True)
        assert "storage" not in reference and not calls
        result = await api.dispatch(USAGE, request, "*", True)
        assert calls == [tmp_path]
        expected = (
            {"totalBytes": 2048, "freeBytes": 100 if read == "available" else 0}
            if read in ("available", "zero")
            else None
        )
        assert result == {**reference, "storage": expected}
        assert drv.pw is None
