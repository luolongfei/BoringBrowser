# SPDX-License-Identifier: GPL-3.0-only
"""Cache cleanup must never erase a profile or race its next session."""

import asyncio
import os
import tempfile
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest
from aiohttp.test_utils import TestServer

from boringbrowser import Client, Driver, Error
from boringbrowser.api import API
from boringbrowser.server import frontend, supervise


def make(parent, name):
    path = parent / name
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    (path / "sentinel").write_text("example")
    return path


async def test_cache_contract_over_http():
    with tempfile.TemporaryDirectory(prefix="bb-cache-", dir="/tmp") as tmp:
        root = Path(tmp)
        sock = root / "run" / "bb.sock"
        async with (
            supervise(root, sock, {"test": ["default"]}, port=0) as api,
            TestServer(frontend(sock)) as server,
            Client(server.make_url("/"), "test") as client,
        ):
            ident = (await client.create(name="Example"))["id"]
            folder = root / "profiles" / ident
            default = folder / "Default"
            kept = [
                make(default, name)
                for name in (
                    "Extensions",
                    "Local Extension Settings",
                    "Local Storage",
                    "Service Worker/CacheStorage",
                    "IndexedDB",
                )
            ]
            for item in ("Cookies", "History", "Preferences", "Bookmarks"):
                (default / item).write_text("kept")
            extension = make(folder, "extensions_crx_cache")
            make(default, "Cache")
            make(default, "Code Cache")
            make(folder, "ShaderCache")
            expected = {"profiles": 1, "directories": 3}
            ids = [ident, ident]
            assert (
                await client.call("/cache/clear/exceptExtensions", ids=ids) == expected
            )
            assert await client.clear_cache(ident) == {"profiles": 1, "directories": 0}
            assert (extension / "sentinel").exists()
            assert (await client.call("/cache/clear", ids=[ident]))["directories"] == 1
            assert not extension.exists()
            assert (await client.detail(ident))["name"] == "Example"
            for item in kept:
                assert (item / "sentinel").read_text() == "example"
            for name in ("Cookies", "History", "Preferences", "Bookmarks"):
                assert (default / name).read_text() == "kept"
            assert not list(root.glob("bb-cache-*"))
            assert api.driver.pw is None


async def test_reject_entire_batch_without_touching_other_profiles(tmp_path):
    driver = Driver(tmp_path)
    api = API(driver, None)
    try:
        a = driver.configure()
        b = driver.configure()
        cache = make(tmp_path / "profiles" / a, "Default/Cache")
        other = await api.dispatch("/group/add", {"groupName": "Other"}, "*")
        c = driver.configure(groupId=other["id"])
        driver.running[b] = SimpleNamespace(
            profile=driver.store.data["profiles"][b], phase="starting"
        )
        for ids in ([a, c], [a, b], [a, "missing"], [a, ".."], [a] * 101, [], None):
            with pytest.raises(Error):
                await api.dispatch("/cache/clear", {"ids": ids}, ["default"])
            assert cache.is_dir()
        with pytest.raises(Error, match="unsupported_field"):
            await api.dispatch("/cache/clear", {"ids": [a], "path": "/"}, "*")
        with pytest.raises(Error):
            await driver.clear_cache(a, include_extension_cache="false")
    finally:
        driver.running.clear()
        await driver.close()


@pytest.mark.parametrize("entry", ["profiles", "{id}", "Default", "Cache"])
async def test_refuse_linked_directories(tmp_path, entry):
    async with Driver(tmp_path, idle_seconds=30) as driver:
        ident = driver.configure()
        current = tmp_path
        outside = make(tmp_path, "outside")
        for name in ("profiles", "{id}", "Default", "Cache"):
            current /= name.format(id=ident)
            if name == entry:
                current.symlink_to(outside, target_is_directory=True)
                break
            current.mkdir(mode=0o700)
        with pytest.raises(Error, match="cache_directory_unavailable"):
            await driver.clear_cache(ident)
        assert (outside / "sentinel").exists()


async def test_rename_failure_restores_previously_moved_cache(tmp_path, monkeypatch):
    async with Driver(tmp_path, idle_seconds=3) as driver:
        ident = driver.configure()
        profile = tmp_path / "profiles" / ident
        a = make(profile, "Default/Cache")
        b = make(profile, "Default/Code Cache")
        rename = os.rename

        def fail(source, *args, **kwargs):
            if source == "Code Cache":
                raise OSError("synthetic")
            return rename(source, *args, **kwargs)

        monkeypatch.setattr("boringbrowser.cache.os.rename", fail)
        with pytest.raises(Error, match="cache_cleanup_failed"):
            await driver.clear_cache(ident)
        assert a.is_dir() and b.is_dir() and not list(tmp_path.glob("bb-cache-*"))


async def test_next_session_protected_during_cancelled_cleanup(tmp_path, monkeypatch):
    from boringbrowser import cache

    detached, proceed = threading.Event(), threading.Event()
    remove = cache.shutil.rmtree

    def blocked(path):
        detached.set()
        assert proceed.wait(10)
        remove(path)

    outside = make(tmp_path, "outside")
    async with Driver(tmp_path, idle_seconds=3) as driver:
        ident = driver.configure()
        default = tmp_path / "profiles" / ident / "Default"
        make(default, "Cache").joinpath("external").symlink_to(outside)
        with monkeypatch.context() as patch:
            patch.setattr(cache.shutil, "rmtree", blocked)
            task = asyncio.create_task(driver.clear_cache(ident))
            try:
                assert await asyncio.to_thread(detached.wait, 5)
                task.cancel()
                assert not (default / "Cache").exists()
                fresh = make(default, "Cache")
            finally:
                proceed.set()
            with pytest.raises(asyncio.CancelledError):
                await task
        assert (fresh / "sentinel").is_file()
        assert (outside / "sentinel").is_file()
        assert not list(tmp_path.glob("bb-cache-*"))


async def test_clear_cache_preserves_saved_browser_data(tmp_path):
    from aiohttp import web

    async def login(request):
        response = web.Response(text="Login", content_type="text/html")
        response.set_cookie("session", "fixture", httponly=True, max_age=600)
        return response

    async def account(request):
        if request.cookies.get("session") != "fixture":
            raise web.HTTPUnauthorized()
        return web.Response(
            text="Account",
            content_type="text/html",
            headers={"Cache-Control": "no-store"},
        )

    site = web.Application()
    site.router.add_get("/login", login)
    site.router.add_get("/", account)
    async with TestServer(site) as server, Driver(tmp_path) as driver:
        ident = driver.configure(mode="persistent")

        async def check_saved(page, stage):
            response = await page.goto(str(server.make_url("/")))
            assert response.status == 200, stage
            item = await page.evaluate("localStorage.getItem('item')")
            assert item == "retained", stage
            assert await page.evaluate("document.cookie") == "example=retained", stage

        async with await driver.launch(ident) as first:
            # Closing the origin's last tab lets Chromium commit pending storage
            # while the initial blank tab keeps the browser alive.
            page = await first.context.new_page()
            await page.goto(str(server.make_url("/login")))
            await page.evaluate("""() => {
                localStorage.setItem("item", "retained")
                document.cookie = "example=retained; Max-Age=600; Path=/"
            }""")
            await check_saved(page, "initial write")
            await page.close()
            with pytest.raises(Error, match="environment_busy"):
                await driver.clear_cache(ident)

        async with await driver.launch(ident) as baseline:
            await check_saved(baseline.page, "reopened before clearing cache")

        cache = make(tmp_path / "profiles" / ident, "Default/Code Cache")
        result = await driver.clear_cache(ident)
        assert result["directories"] >= 1
        assert not cache.exists()
        async with await driver.launch(ident) as reopened:
            await check_saved(reopened.page, "reopened after clearing cache")
