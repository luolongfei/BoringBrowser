# SPDX-License-Identifier: GPL-3.0-only
"""Preference precedence on actual browser pages, locally and through CDP."""

import tempfile
from contextlib import asynccontextmanager
from pathlib import Path

import pytest
from aiohttp import web
from aiohttp.test_utils import TestServer

from boringbrowser import Client, Driver, Error
from boringbrowser.server import frontend, supervise

SAVED = {
    "locale": "de-DE",
    "timezoneId": "UTC",
    "colorScheme": "dark",
    "reducedMotion": "reduce",
}
READ = """() => [
    navigator.language, Intl.DateTimeFormat().resolvedOptions().locale,
    Intl.DateTimeFormat().resolvedOptions().timeZone,
    matchMedia("(prefers-color-scheme: dark)").matches,
    matchMedia("(prefers-reduced-motion: reduce)").matches
]"""


@asynccontextmanager
async def provider(root, remote):
    if not remote:
        async with Driver(root) as driver:
            env = driver.configure(mode="temporary", **SAVED)

            @asynccontextmanager
            async def launch(**kwargs):
                async with await driver.launch(env, **kwargs) as task:
                    yield task

            yield launch, lambda: driver.running[env].context
        return
    with tempfile.TemporaryDirectory(prefix="bb-", dir="/tmp") as sockdir:
        sock = Path(sockdir) / "driver.sock"
        async with (
            supervise(root, sock, {"test": ["default"]}, port=0) as api,
            TestServer(frontend(sock)) as server,
            Client(server.make_url("/"), "test") as client,
        ):
            env = await client.create(mode="temporary", **SAVED)
            yield (
                (lambda **kwargs: client.task(env["id"], **kwargs)),
                (lambda: api.driver.running[env["id"]].context),
            )
            assert not await client.instances()
            saved = await client.detail(env["id"])
            assert {k: saved[k] for k in SAVED} == SAVED


async def echo(request):
    language = request.headers.get("Accept-Language", "").split(",")[0]
    return web.Response(
        text="<!doctype html><link rel=icon href=data:,>",
        content_type="text/html",
        headers={"Cache-Control": "no-store", "X-Test-Language": language},
    )


async def verify(page, site, locale, zone, dark, reduce):
    blank = await page.evaluate(READ)
    response = await page.goto(str(site.make_url("/")))
    loaded = await page.evaluate(READ)
    language = await response.header_value("x-test-language")
    expected = [locale, locale, zone, dark, reduce]
    assert (blank, loaded, language) == (expected, expected, locale)


@pytest.mark.parametrize("remote", [False, True], ids=["local", "http-cdp"])
async def test_launch_and_context_overrides(tmp_path, remote):
    app = web.Application()
    app.router.add_get("/", echo)
    async with TestServer(app) as site, provider(tmp_path, remote) as (launch, owner):
        with pytest.raises(Error, match="invalid_preferences"):
            async with launch(preferences={"args": ["--invalid"]}):
                pytest.fail("untrusted arguments accepted")

        async with launch(
            preferences={"locale": "en-gb", "timezoneId": "Asia/Tokyo"}
        ) as task:
            expected = ("en-GB", "Asia/Tokyo", True, True)
            main = task.page
            original = owner().pages[0]
            await verify(main, site, *expected)
            alternate = dict(
                locale="fr-FR",
                timezoneId="Europe/Paris",
                colorScheme="light",
                reducedMotion="no-preference",
            )
            for overrides, values in [
                (alternate, ("fr-FR", "Europe/Paris", False, False)),
                (None, expected),
            ]:
                ctx = await task.new_context(preferences=overrides)
                try:
                    await verify(await ctx.new_page(), site, *values)
                    assert task.context.pages == [main]
                    assert owner().pages == [original]
                finally:
                    await ctx.close()
            assert await main.evaluate(READ) == [expected[0], *expected]
        async with launch() as task:
            await verify(task.page, site, "de-DE", "UTC", True, True)
