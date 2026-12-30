# SPDX-License-Identifier: GPL-3.0-only
"""A failed launch must leave both the pending import and previous tabs retryable."""

import asyncio
from contextlib import closing

import pytest
from aiohttp import web
from aiohttp.test_utils import TestServer

from boringbrowser import Driver, Error, proxy_check, startup
from boringbrowser.api import API
from boringbrowser.settings import Store


async def test_rejected_edit_cannot_change_profiles_created_from_the_same_template(
    tmp_path,
):
    template = {
        "urls": ["http://127.0.0.1:1/start"],
        "tags": ["test"],
        "size": [960, 600],
        "startupCookies": [{"cookie": "sample=demo", "hostname": "127.0.0.1"}],
    }
    async with Driver(tmp_path, idle_seconds=60) as driver:
        first, second = driver.configure(**template), driver.configure(**template)
        with closing(Store(tmp_path)) as saved:
            before = saved.data["profiles"]
        template["urls"].append("invalid")
        with pytest.raises(Error, match="invalid_url"):
            driver.configure(first, urls=template["urls"], startupCookies=[])
        template["tags"].clear()
        template["size"][0] = 1024
        template["startupCookies"].clear()
        driver.configure(name="Unrelated save")
        with closing(Store(tmp_path)) as saved:
            for ident in (first, second):
                assert saved.data["profiles"][ident] == before[ident]


async def test_api_and_session_edits_cannot_change_subsequent_launch_settings(tmp_path):
    async with Driver(tmp_path) as driver:
        ident = driver.configure(
            urls=["http://127.0.0.1:1/start"],
            startup={"windowSize": [960, 600]},
            browsing={"muteAudio": True},
        )
        with closing(Store(tmp_path)) as saved:
            before = saved.data["profiles"][ident]

        details = await API(driver, None).dispatch(
            "/v1/environments/detail", {"id": ident}, "*"
        )
        details["browsing"].clear()
        details["startup"]["windowSize"][0] = 800
        details["size"][1] = 900
        details["tags"].append("draft")
        details["urls"].clear()
        assert driver.store.data["profiles"][ident] == before

        async with await driver.launch(ident, ignore_urls=True) as session:
            session.profile["urls"].clear()
            session.profile["startup"]["windowSize"][0] = 1024
            session.profile["tags"].append("temporary")
            session.size[0] = 800
        assert driver.store.data["profiles"][ident] == before


@pytest.mark.parametrize("failure", ["cancel", "snapshot", "commit"])
async def test_retry_after_interrupted_tab_restore(tmp_path, monkeypatch, failure):
    seen = []
    restoring, release = asyncio.Event(), asyncio.Event()

    async def record(request):
        seen.append((request.method, request.path_qs, dict(request.cookies)))
        if request.path == "/check":
            return web.Response(headers={"Set-Cookie": "probe=private; Path=/"})
        if request.path == "/saved" and failure == "cancel":
            restoring.set()
            await release.wait()
        return web.Response(
            text='<link rel="icon" href="data:,"><p>Local</p>',
            content_type="text/html",
            headers={"Cache-Control": "no-store"},
        )

    app = web.Application()
    for path in ("/check", "/start", "/saved", "/other"):
        app.router.add_get(path, record)
    async with TestServer(app, host="127.0.0.1") as site, Driver(tmp_path) as driver:
        base = str(site.make_url("/")).rstrip("/")
        monkeypatch.setattr(proxy_check, "endpoint", lambda: base + "/check")

        def seed(tab):
            ident = driver.configure(
                startup={
                    "restoreTabs": True,
                    "clearCookies": True,
                    "requireNetwork": True,
                },
                urls=[base + "/start?test=1"],
                startupCookies=[{"cookie": f"stage={tab}", "hostname": "127.0.0.1"}],
            )
            startup.store_private(driver.store, ident, "lastTabs", [base + "/" + tab])
            return ident

        target, other = seed("saved"), seed("other")
        with closing(Store(tmp_path)) as saved:
            before = saved.data["profiles"]

        if failure == "cancel":
            launch = asyncio.create_task(driver.launch(target))
            try:
                await asyncio.wait_for(restoring.wait(), 10)
                with pytest.raises(Error, match="environment_busy"):
                    await API(driver, None).dispatch(
                        "/v1/environments/edit",
                        {"id": target, "startupCookies": []},
                        "*",
                    )
                launch.cancel()
                with pytest.raises(asyncio.CancelledError):
                    await asyncio.wait_for(launch, 10)
            finally:
                release.set()
                launch.cancel()
                await asyncio.gather(launch, return_exceptions=True)
        else:
            # Fail only once. A misplaced callback must not overwrite the old
            # tab list during rollback after the first vault write failed.
            with monkeypatch.context() as patch:

                def fail_once(*args):
                    patch.undo()
                    raise OSError("synthetic late failure")

                if failure == "snapshot":
                    patch.setattr(startup, "TabSnapshot", fail_once)
                else:
                    patch.setattr(driver.store, "save", fail_once)
                with pytest.raises(OSError, match="synthetic late failure"):
                    await driver.launch(target)

        expected = [
            ("HEAD", "/check", {}),
            ("GET", "/start?test=1", {"stage": "saved"}),
            ("GET", "/saved", {"stage": "saved"}),
        ]
        assert seen == expected
        assert not driver.running
        assert driver.store.data["profiles"] == before
        with closing(Store(tmp_path)) as saved:
            assert saved.data["profiles"] == before

        seen.clear()
        async with await driver.launch(target):
            assert seen == expected
        after = driver.store.data["profiles"]
        assert after[other] == before[other]
        assert after[target]["startupCookies"] == []
        assert after[target]["lastTabs"] == [base + "/start", base + "/saved"]
        with closing(Store(tmp_path)) as saved:
            assert saved.data["profiles"] == after
