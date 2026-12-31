# SPDX-License-Identifier: GPL-3.0-only
"""One sandboxed browser at a time, no external navigation or user data."""

import asyncio
import json
import time

from aiohttp import web
from aiohttp.test_utils import TestServer

from boringbrowser import Driver
from boringbrowser.api import API

COOKIES = "/browser/cookies/"
SCOPE = ["default"]


async def test_bit_persistent_cookie_round_trip_and_offline_clear(tmp_path):
    seed = {
        "name": "synthetic",
        "value": "yes",
        "domain": "example.test",
        "expirationDate": int(time.time()) + 7200,
        "sameSite": "lax",
    }
    async with Driver(tmp_path) as driver:
        api = API(driver, relay=None)
        ident = driver.configure(mode="persistent")
        ref = {"browserId": ident}
        await api.dispatch(
            "/browser/modify", {"id": ident, "cookie": json.dumps([seed])}, SCOPE
        )
        async with await driver.launch(ident) as session:
            items = await api.dispatch(COOKIES + "get", ref, SCOPE)
            assert len(items) == 1
            row = items[0]
            assert row["name"] == "synthetic" and row["value"] == "yes"
            assert row["session"] is False and row["sameParty"] is False
            assert row["sameSite"] == "Lax" and row["path"] == "/"
            assert not driver.store.data["profiles"][ident].get("startupCookies")
            ready = await api.dispatch(
                COOKIES + "format", {"cookie": json.dumps(items)}, SCOPE
            )
            other = await session.new_context()
            context_id = next(k for k, v in session.contexts.items() if v is other)
            other_ref = {**ref, "context": context_id, "instanceId": session.id}
            await api.dispatch(COOKIES + "set", {**other_ref, "cookies": ready}, SCOPE)
            assert await api.dispatch(COOKIES + "get", other_ref, SCOPE) == items
            await api.dispatch(
                COOKIES + "clear", {**other_ref, "saveSynced": False}, SCOPE
            )
            assert not await api.dispatch(COOKIES + "get", other_ref, SCOPE)
            assert await api.dispatch(COOKIES + "get", ref, SCOPE) == items
            await other.close()

        # A fresh process must read the persisted row before the offline clear,
        # otherwise an in-memory browser would make the last assertion trivial.
        async with await driver.launch(ident):
            saved = await api.dispatch(COOKIES + "get", ref, SCOPE)
            assert [(r["name"], r["value"]) for r in saved] == [("synthetic", "yes")]
        assert not driver.running
        await api.dispatch(COOKIES + "clear", {**ref, "saveSynced": True}, SCOPE)
        assert not driver.running
        async with await driver.launch(ident):
            assert not await api.dispatch(COOKIES + "get", ref, SCOPE)


async def test_consent_reload_and_context_teardown_preserve_forms(tmp_path):
    async def fixture(request):
        accepted = request.cookies.get("consent") == "yes"
        return web.Response(
            content_type="text/html",
            text=f"""<!doctype html><meta name="color-scheme" content="light dark">
            <title>{"Saved" if accepted else "New"}</title>
            <form><input type="text" id="field"><input type="date"></form>
            <button onclick="document.cookie='consent=yes; SameSite=Lax; Path=/';
              location.reload()">Accept</button>""",
        )

    app = web.Application()
    app.router.add_get("/", fixture)
    async with TestServer(app, host="127.0.0.1") as site, Driver(tmp_path) as driver:
        url = str(site.make_url("/"))
        async with await driver.launch(preferences={"colorScheme": "dark"}) as session:
            main = session.page
            extra = await session.new_context(preferences={"colorScheme": "light"})
            peer = await extra.new_page()
            await asyncio.gather(main.goto(url), peer.goto(url))
            assert await main.title() == await peer.title() == "New"
            dark = "matchMedia('(prefers-color-scheme: dark)').matches"
            assert await main.evaluate(dark) and not await peer.evaluate(dark)
            async with main.expect_navigation(
                wait_until="domcontentloaded", timeout=10000
            ):
                await main.click("button")
            assert await main.title() == "Saved"
            assert not await extra.cookies()
            await main.fill("#field", "kept")
            await extra.close()
            assert list(session.contexts) == ["default"]
            assert await main.input_value("#field") == "kept"
            assert await main.evaluate(dark)
            assert session.browser.is_connected()
