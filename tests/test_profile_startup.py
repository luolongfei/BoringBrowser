# SPDX-License-Identifier: GPL-3.0-only
"""Startup behavior on synthetic profiles and loopback pages only."""

import json
import time
from types import SimpleNamespace

import pytest
from aiohttp import web
from aiohttp.test_utils import TestServer
from playwright.async_api import BrowserContext, BrowserType

from boringbrowser import Driver, Error
from boringbrowser.api import API
from boringbrowser.settings import Store, public, validate_profile
from boringbrowser.startup import clear_history, local_tabs


@pytest.fixture
async def site():
    requests = []

    async def record(request):
        requests.append((request.path_qs, dict(request.cookies)))
        return web.Response(
            text='<link rel="icon" href="data:,"><p>Local</p>',
            content_type="text/html",
            headers={"Cache-Control": "no-store"},
        )

    app = web.Application()
    for path in ("/start", "/extra", "/transient"):
        app.router.add_get(path, record)
    async with TestServer(app, host="127.0.0.1") as server:
        yield str(server.make_url("/start")), requests


def snapshot(root, ident):
    store = Store(root)
    try:
        return store.data["profiles"][ident]
    finally:
        store.close()


async def test_first_request_is_isolated_and_pending_cookies_apply_only_once(
    tmp_path, site
):
    url, requests = site
    async with Driver(tmp_path) as driver:
        first = driver.configure(
            urls=[url],
            startupCookies=[
                {
                    "url": url,
                    "name": "seed",
                    "value": "synthetic-seed",
                    "expires": int(time.time()) + 600,
                }
            ],
        )
        second = driver.configure(
            urls=[url],
            startupCookies=[
                {"cookie": "Cookie: second=fixture", "hostname": "127.0.0.1"}
            ],
        )
        async with await driver.launch(first) as s:
            assert requests == [("/start", {"seed": "synthetic-seed"})]
            assert "startupCookies" not in s.profile
            assert "synthetic-seed" not in json.dumps(s.info())
        assert public(snapshot(tmp_path, first))["pendingCookieCount"] == 0
        assert public(snapshot(tmp_path, second))["pendingCookieCount"] == 1
        async with await driver.launch(second):
            assert requests[-1] == ("/start", {"second": "fixture"})

        # Confirm the original cookie actually persisted before testing its removal.
        async with await driver.launch(first):
            assert requests[-1] == ("/start", {"seed": "synthetic-seed"})

        driver.configure(
            first,
            startup={"clearCookies": True},
            startupCookies=[
                {"cookie": "Cookie: next=demo", "hostname": "127.0.0.1"},
                {"cookie": json.dumps({"url": url, "name": "kind", "value": "json"})},
            ],
        )
        async with await driver.launch(first):
            assert requests[-1] == ("/start", {"next": "demo", "kind": "json"})
        async with await driver.launch(first):
            assert requests[-1] == ("/start", {})
        assert len(requests) == 5


@pytest.mark.parametrize("failure", ["import", "save"])
async def test_failed_launch_preserves_pending_cookies_for_retry(
    tmp_path, site, monkeypatch, failure
):
    url, requests = site
    async with Driver(tmp_path) as driver:
        ident = driver.configure(
            urls=[url],
            startup={"clearCookies": True},
            startupCookies=[{"cookie": "stage=retry", "hostname": "127.0.0.1"}],
        )

        def fail_save():
            raise OSError("synthetic write failure")

        async def fail_import(*_):
            raise RuntimeError("synthetic browser rejection")

        # A rejected import must prevent navigation. A failed vault commit
        # after the first request must restore the same pending batch.
        with monkeypatch.context() as patch:
            if failure == "import":
                patch.setattr(BrowserContext, "add_cookies", fail_import)
                with pytest.raises(Error, match="^invalid_cookies$"):
                    await driver.launch(ident)
            else:
                patch.setattr(driver.store, "save", fail_save)
                with pytest.raises(OSError, match="synthetic write failure"):
                    await driver.launch(ident)
        assert ident not in driver.running
        first = [("/start", {"stage": "retry"})]
        assert requests == ([] if failure == "import" else first)
        assert public(driver.store.data["profiles"][ident])["pendingCookieCount"] == 1
        assert public(snapshot(tmp_path, ident))["pendingCookieCount"] == 1
        requests.clear()
        async with await driver.launch(ident):
            assert requests == first
        assert public(snapshot(tmp_path, ident))["pendingCookieCount"] == 0


async def test_profile_apis_only_return_pending_counts(tmp_path):
    async with Driver(tmp_path) as driver:
        api = API(driver, None)
        row = {
            "cookie": "sample=private-fixture; extra=demo",
            "hostname": "example.test",
        }
        created = await api.dispatch(
            "/v1/environments/create", {"startupCookies": [row]}, "*"
        )
        target = {"id": created["id"]}
        views = [
            created,
            await api.dispatch(
                "/v1/environments/edit", {**target, "remark": "updated"}, "*"
            ),
        ]
        for admin in (False, True):
            views.extend(
                [
                    await api.dispatch("/v1/environments/detail", target, "*", admin),
                    await api.dispatch("/browser/detail", target, "*", admin),
                    (await api.dispatch("/v1/environments", {}, "*", admin))[0],
                    (await api.dispatch("/browser/list", {}, "*", admin))["list"][0],
                ]
            )
        for view in views:
            assert view["pendingCookieCount"] == 2
            assert "startupCookies" not in view
            assert "private-fixture" not in json.dumps(view)
        cleared = await api.dispatch(
            "/v1/environments/edit", {**target, "startupCookies": []}, "*"
        )
        assert cleared["pendingCookieCount"] == 0


async def test_restore_tabs_is_private_and_skips_temporary_launches(tmp_path, site):
    start, requests = site
    extra = start.replace("/start", "/extra")
    async with Driver(tmp_path) as driver:
        ident = driver.configure(
            urls=[start], startup={"restoreTabs": True, "showHome": True}
        )
        async with await driver.launch(ident) as s:
            for suffix in ("?test=fixture#part", "?test=duplicate"):
                page = await s.context.new_page()
                await page.goto(extra + suffix)
        assert snapshot(tmp_path, ident)["lastTabs"] == [start, extra]
        view = await API(driver, None).dispatch(
            "/v1/environments/detail", {"id": ident}, "*", True
        )
        assert "lastTabs" not in view and "/extra" not in json.dumps(view)

        async with await driver.launch(ident, mode="temporary") as s:
            assert [p.url for p in s.context.pages] == [start]
            await s.page.goto(start.replace("/start", "/transient"))
        assert snapshot(tmp_path, ident)["lastTabs"] == [start, extra]

        requests.clear()
        async with await driver.launch(ident) as s:
            assert [p.url for p in s.context.pages] == [start, extra]
            assert requests == [("/start", {}), ("/extra", {})]
        driver.configure(ident, startup={"clearHistory": True})
        assert "lastTabs" not in snapshot(tmp_path, ident)


def test_restore_filters_unsupported_urls_and_limits_tab_count():
    urls = [
        "chrome://settings",
        "file:///tmp/synthetic",
        "https://user@example.test/",
        "https://example.test:99999/",
    ]
    urls += [f"https://example.test/{i}?q=hidden#part" for i in range(15)]
    assert local_tabs([SimpleNamespace(url=url) for url in urls]) == [
        f"https://example.test/{i}" for i in range(12)
    ]


async def test_local_home_escapes_the_profile_name(tmp_path):
    async with Driver(tmp_path) as driver:
        name = '<b>Test</b> & "demo"'
        ident = driver.configure(name=name, startup={"showHome": True})
        async with await driver.launch(ident) as s:
            assert await s.page.title() == "BoringBrowser"
            assert await s.page.locator("h1").text_content() == name
            assert not await s.page.locator("h1 *").count()


async def test_launch_wait_override_does_not_change_saved_default(tmp_path):
    async with Driver(tmp_path) as driver:
        ident = driver.configure(startup={"waitMs": 20})
        async with await driver.launch(ident):
            with pytest.raises(Error, match="environment_busy"):
                await driver.launch(ident, wait_ms=0)
            with pytest.raises(Error, match="wait_timeout"):
                await driver.launch(ident)
        assert snapshot(tmp_path, ident)["startup"] == {"waitMs": 20}


@pytest.mark.parametrize("cache", ["resources", "all"])
async def test_cleanup_happens_before_chromium_can_recreate_files(
    tmp_path, monkeypatch, cache
):
    async with Driver(tmp_path) as driver:
        ident = driver.configure(startup={"cache": cache, "clearHistory": True})
        profile = tmp_path / "profiles" / ident
        default = profile / "Default"
        profile.parent.mkdir(mode=0o700, exist_ok=True)
        profile.mkdir(mode=0o700)

        def seed(parent, name):
            path = parent / name
            path.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
            path.write_text("synthetic")
            return path

        deleted = [
            seed(default, n)
            for n in (
                "History",
                "History-journal",
                "History-wal",
                "History-shm",
                "Cache/example",
                "Code Cache/example",
            )
        ]
        kept = [
            seed(default, n)
            for n in (
                "Bookmarks",
                "Extensions/example",
                "Local Extension Settings/example",
                "Local Storage/example",
            )
        ]
        archive = seed(profile, "extensions_crx_cache/example")
        (deleted if cache == "all" else kept).append(archive)

        async def before_open(_, user_data_dir, **options):
            assert user_data_dir == str(profile)
            assert all(not path.exists() for path in deleted)
            assert all(path.read_text() == "synthetic" for path in kept)
            raise RuntimeError("end before browser startup")

        monkeypatch.setattr(BrowserType, "launch_persistent_context", before_open)
        with pytest.raises(RuntimeError, match="end before browser startup"):
            await driver.launch(ident)


@pytest.mark.parametrize("link", ["profile", "Default", "History-wal"])
def test_history_cleanup_rejects_links_before_any_deletion(tmp_path, link):
    profile = tmp_path / "profile"
    default = profile / "Default"
    outside = tmp_path / "outside"
    outside.mkdir()
    if link == "profile":
        profile.symlink_to(outside, target_is_directory=True)
    else:
        profile.mkdir()
    if link == "Default":
        default.symlink_to(outside, target_is_directory=True)
    else:
        default.mkdir()
    history = default / "History"
    history.write_text("retained")
    if link == "History-wal":
        (default / link).symlink_to(history)
    with pytest.raises(Error, match="history_unavailable"):
        clear_history(profile)
    assert history.read_text() == "retained"


@pytest.mark.parametrize(
    "raw",
    [
        None,
        {"showHome": 1},
        {"cache": "unknown"},
        {"unexpected": True},
        {"clearHistory": True, "restoreTabs": True},
    ],
)
def test_invalid_startup_options(raw):
    with pytest.raises(Error, match="invalid_startup"):
        validate_profile({"id": "sample", "seq": 1, "startup": raw})


def test_header_and_json_inputs_produce_the_same_pending_cookies():
    record = {"name": "lang", "value": "demo", "domain": "example.test", "path": "/"}
    for batch in (
        [record],
        [{"cookie": json.dumps([record])}],
        [{"cookie": "Cookie: lang=demo", "hostname": "example.test"}],
    ):
        profile = validate_profile({"id": "sample", "seq": 1, "startupCookies": batch})
        assert profile["startupCookies"] == [record]


def test_direct_json_cookie_list_defaults_to_root_path():
    item = {"name": "lang", "value": "demo", "domain": "example.test"}
    profile = validate_profile({"id": "sample", "seq": 1, "startupCookies": [item]})
    assert profile["startupCookies"] == [{**item, "path": "/"}]
    assert "path" not in item


@pytest.mark.parametrize(
    "invalid",
    [
        None,
        [{"cookie": "a=b"}],
        [{"cookie": "broken", "hostname": "example.test"}],
        [{"cookie": "x=y", "hostname": "example.test", "extra": True}],
        [{"cookie": "x=y", "hostname": "example.test"}] * 21,
        [
            {"cookie": "x=y;" * 5000, "hostname": "example.test"},
            {"cookie": "one=more", "hostname": "example.test"},
        ],
    ],
)
def test_invalid_pending_batch_is_atomic(tmp_path, invalid):
    store = Store(tmp_path)
    try:
        original = store.put(
            {"startupCookies": [{"cookie": "demo=kept", "hostname": "example.test"}]}
        )
        with pytest.raises(Error, match="invalid_cookies"):
            store.put({"startupCookies": invalid}, original)
        assert (
            store.data["profiles"][original["id"]]
            == original
            == snapshot(tmp_path, original["id"])
        )
    finally:
        store.close()
