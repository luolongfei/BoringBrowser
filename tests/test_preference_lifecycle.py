# SPDX-License-Identifier: GPL-3.0-only
"""Preference precedence on actual browser pages, locally and through CDP."""

import tempfile
from contextlib import asynccontextmanager
from pathlib import Path

import pytest
from aiohttp.test_utils import TestServer

from boringbrowser import Client, Driver, Error
from boringbrowser.server import frontend, supervise

SAVED = {
    "locale": "de-DE",
    "timezoneId": "Asia/Tokyo",
    "colorScheme": "dark",
    "reducedMotion": "reduce",
}
READ = """() => [
    navigator.language, Intl.DateTimeFormat().resolvedOptions().timeZone,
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

            yield launch
        return
    with tempfile.TemporaryDirectory(prefix="bb-", dir="/tmp") as sockdir:
        sock = Path(sockdir) / "driver.sock"
        async with (
            supervise(root, sock, {"test": ["default"]}, port=0),
            TestServer(frontend(sock)) as server,
            Client(server.make_url("/"), "test") as client,
        ):
            env = await client.create(mode="temporary", **SAVED)
            yield lambda **kwargs: client.task(env["id"], **kwargs)
            assert not await client.instances()
            saved = await client.detail(env["id"])
            assert {k: saved[k] for k in SAVED} == SAVED


@pytest.mark.parametrize("remote", [False, True], ids=["local", "http-cdp"])
async def test_launch_and_context_overrides(tmp_path, remote):
    async with provider(tmp_path, remote) as launch:
        with pytest.raises(Error, match="invalid_preferences"):
            async with launch(preferences={"args": ["--invalid"]}):
                pytest.fail("untrusted arguments accepted")

        async with launch(preferences={"locale": "en-gb", "timezoneId": "UTC"}) as task:
            expected = ["en-GB", "UTC", True, True]
            assert await task.page.evaluate(READ) == expected
            ctx = await task.new_context()
            assert await (await ctx.new_page()).evaluate(READ) == expected
            await ctx.close()
            ctx = await task.new_context(
                preferences={
                    "locale": "fr-FR",
                    "colorScheme": "light",
                    "reducedMotion": "no-preference",
                }
            )
            assert await (await ctx.new_page()).evaluate(READ) == [
                "fr-FR",
                "UTC",
                False,
                False,
            ]
            await ctx.close()
            assert await task.page.evaluate(READ) == expected
        async with launch() as task:
            assert await task.page.evaluate(READ) == ["de-DE", "Asia/Tokyo", True, True]
