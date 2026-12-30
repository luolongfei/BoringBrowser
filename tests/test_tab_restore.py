# SPDX-License-Identifier: GPL-3.0-only
"""Restored tabs never add hidden navigations to explicit startup choices."""

import asyncio
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from aiohttp import web
from aiohttp.test_utils import TestServer

from boringbrowser import Driver
from boringbrowser.api import API
from boringbrowser.startup import restore_urls


@pytest.fixture
async def site():
    requests = []

    async def record(request):
        requests.append(request.path_qs)
        return web.Response(
            text='<link rel="icon" href="data:,"><p>Local</p>',
            content_type="text/html",
            headers={"Cache-Control": "no-store"},
        )

    app = web.Application()
    for path in ("/start", "/history", "/once"):
        app.router.add_get(path, record)
    async with TestServer(app, host="127.0.0.1") as server:
        yield str(server.make_url("/")).rstrip("/"), requests


async def test_one_off_url_neither_reads_nor_replaces_saved_tabs(tmp_path, site):
    base, requests = site
    async with Driver(tmp_path) as driver:
        env = driver.configure(
            urls=[base + "/start"], startup={"restoreTabs": True, "showHome": True}
        )
        async with await driver.launch(env) as session:
            await session.page.goto(base + "/history?session=1")

        api = API(driver, SimpleNamespace(grant=lambda *args, **kwargs: {}))
        once = base + "/once?mode=test#section"
        profile = await api.dispatch("/v1/environments/detail", {"id": env}, "*", True)
        options = {"ignore_urls": True, "start_url": once}
        for route, extra in (
            ("/browser/open", {"ignoreDefaultUrls": True, "newPageUrl": once}),
            ("/v1/start", options),
            ("/v1/console/start", {**options, "revision": profile["revision"]}),
        ):
            requests.clear()
            await api.dispatch(
                route, {"id": env, **extra}, "*", route == "/v1/console/start"
            )
            async with driver.running[env] as session:
                assert [page.url for page in session.context.pages] == [once]
                assert requests == ["/once?mode=test"]
            saved = await api.dispatch(
                "/v1/environments/detail", {"id": env}, "*", True
            )
            assert saved == profile

        requests.clear()
        async with await driver.launch(env, ignore_urls=True) as session:
            assert session.page.url == "about:blank"
            assert requests == []
        async with await driver.launch(env):
            assert requests == ["/start", "/history"]


async def test_driver_preserves_explicit_query_without_opening_stripped_copy(
    tmp_path, site
):
    base, requests = site
    start = base + "/start?region=en#top"
    async with Driver(tmp_path) as driver:
        env = driver.configure(urls=[start], startup={"restoreTabs": True})
        async with await driver.launch(env) as session:
            page = await session.context.new_page()
            await page.goto(base + "/history?discard=1#part")
        requests.clear()
        async with await driver.launch(env) as session:
            assert [p.url for p in session.context.pages] == [start, base + "/history"]
            assert requests == ["/start?region=en", "/history"]


def test_restore_uses_origin_and_path_but_preserves_explicit_variants():
    root = "https://example.test"
    configured = [root, root + "/shop?region=en", root + "/shop?region=fr#offers"]
    additional = [
        "http://example.test/shop",
        root + ":444/shop",
        root + "/Shop",
        root + "/shop/",
    ]
    saved = ["https://EXAMPLE.test:443/", root + "/shop", *additional, *additional]
    assert restore_urls([*configured, root], saved) == [*configured, *additional]


def test_restore_normalizes_chromium_paths_without_decoding_escaped_slashes():
    root = "https://example.test"
    explicit = [root + "/猫?lang=zh", root + "/old/../shop#offers", root + "/a%2Fb"]
    saved = [root + "/%E7%8C%AB", root + "/shop", root + "/a/b"]
    assert restore_urls(explicit, saved) == [*explicit, root + "/a/b"]


def test_restore_fills_remaining_slots_after_deduplication():
    start = "https://example.test/start"
    saved = [start, *(f"https://example.test/{i}" for i in range(11))]
    configured = [start + "?q=1", start + "?q=2"]
    assert restore_urls(configured, saved) == [*configured, *saved[1:11]]


async def test_browser_exit_writes_one_sanitized_default_context_snapshot(
    tmp_path, site, monkeypatch
):
    base, requests = site
    async with (
        Driver(tmp_path) as driver,
        TestServer(web.Application(), host="127.0.0.1") as other,
    ):
        env = driver.configure(startup={"restoreTabs": True})
        async with await driver.launch(env) as previous:
            await previous.page.goto(base + "/start")

        session = await driver.launch(env)
        save = Mock(wraps=driver.store.save)
        monkeypatch.setattr(driver.store, "save", save)
        await session.page.evaluate("history.pushState({}, '', '/history?q=1#part')")
        page = await session.context.new_page()
        await page.goto(base + "/start")
        await page.goto(str(other.make_url("/cross?discard=1#part")))
        extra = await session.context.new_page()
        await extra.goto(base + "/once?drop=1")
        separate = await session.new_context()
        outside = await separate.new_page()
        await outside.goto(base + "/start")
        save.assert_not_called()
        await session.browser.close()
        await asyncio.wait_for(session.closed.wait(), 5)
        save.assert_called_once_with()
        expected = [base + "/history", str(other.make_url("/cross")), base + "/once"]
        assert driver.store.data["profiles"][env]["lastTabs"] == expected
        requests.clear()
        async with await driver.launch(env) as reopened:
            assert [page.url for page in reopened.context.pages] == expected
            assert requests == ["/history", "/once"]


async def test_browser_exit_skips_a_deliberately_closed_tab(tmp_path, site):
    base, _ = site
    async with Driver(tmp_path) as driver:
        env = driver.configure(startup={"restoreTabs": True})
        session = await driver.launch(env)
        await session.page.goto(base + "/start")
        removed = await session.context.new_page()
        await removed.goto(base + "/once")
        kept = await session.context.new_page()
        await kept.goto(base + "/history")
        await removed.close()
        await session.browser.close()
        await asyncio.wait_for(session.closed.wait(), 5)
        assert driver.store.data["profiles"][env]["lastTabs"] == [
            base + "/start",
            base + "/history",
        ]


@pytest.mark.parametrize("normal_stop", [True, False])
async def test_empty_live_context_clears_previous_tabs(tmp_path, site, normal_stop):
    base, _ = site
    async with Driver(tmp_path) as driver:
        env = driver.configure(startup={"restoreTabs": True})
        async with await driver.launch(env) as previous:
            await previous.page.goto(base + "/history")
        session = await driver.launch(env)
        await session.page.close()
        if normal_stop:
            await session.stop()
        else:
            # A live empty context is distinct from a window's close cascade.
            await asyncio.sleep(0.35)
            await session.browser.close()
        await asyncio.wait_for(session.closed.wait(), 5)
        assert driver.store.data["profiles"][env]["lastTabs"] == []
