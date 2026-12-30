# SPDX-License-Identifier: GPL-3.0-only
"""Exercise actual GUI processes only on the explicitly selected Xvfb worker."""

import asyncio
import json
import os
import sys
from contextlib import suppress
from pathlib import Path

import pytest
from aiohttp import web
from aiohttp.test_utils import TestServer

from boringbrowser import Driver

pytestmark = pytest.mark.skipif(
    os.getenv("BB_TEST_DESKTOP") != "1" or not sys.platform.startswith("linux"),
    reason="Requires an isolated Linux desktop",
)


def pages(visited):
    async def serve(request):
        if request.path == "/download":
            return web.Response(
                body=b"test payload",
                headers={"Content-Disposition": 'attachment; filename="sample.txt"'},
            )
        if request.path == "/ready":
            visited.set()
        return web.Response(
            text='<h1>Local test</h1><a href="/download">Download</a>',
            content_type="text/html",
        )

    app = web.Application()
    app.router.add_get("/{name}", serve)
    return TestServer(app, host="127.0.0.1")


async def test_actual_window_and_extension(tmp_path):
    sample = tmp_path / "example"
    sample.mkdir()
    (sample / "manifest.json").write_text(
        json.dumps(
            {
                "manifest_version": 3,
                "name": "Local extension",
                "version": "1.0",
                "content_scripts": [
                    {"matches": ["http://127.0.0.1/*"], "js": ["local.js"]}
                ],
            }
        )
    )
    (sample / "local.js").write_text(
        "document.querySelector('h1').textContent = 'Extension loaded'"
    )
    async with pages(asyncio.Event()) as site, Driver(tmp_path / "user") as driver:
        assert Path(driver.pw.chromium.executable_path).is_file()
        async with await driver.launch(headed=True, extensions=[sample]) as task:
            page = task.page
            assert page.viewport_size is None
            page.set_default_timeout(10000)
            await page.goto(str(site.make_url("/one")))
            await page.get_by_text("Extension loaded", exact=True).wait_for()
            await page.goto(str(site.make_url("/two")))
            await page.go_back()
            assert page.url == str(site.make_url("/one"))
            await page.go_forward()
            assert page.url == str(site.make_url("/two"))
            async with page.expect_download() as result:
                await page.get_by_text("Download", exact=True).click()
            downloaded = await result.value
            assert downloaded.suggested_filename == "sample.txt"
            assert (await downloaded.path()).read_bytes() == b"test payload"


async def test_open_command_releases_profile(tmp_path):
    seen = asyncio.Event()
    async with pages(seen) as site:
        root = tmp_path / "desktop"
        for _ in range(2):
            seen.clear()
            proc = await asyncio.create_subprocess_exec(
                sys.executable,
                "-m",
                "boringbrowser",
                "open",
                "--data",
                str(root),
                "--profile",
                "review",
                str(site.make_url("/ready")),
                stdout=asyncio.subprocess.DEVNULL,
            )
            try:
                await asyncio.wait_for(seen.wait(), 30)
                proc.terminate()
                assert await asyncio.wait_for(proc.wait(), 20) == 143
            finally:
                if proc.returncode is None:
                    with suppress(ProcessLookupError):
                        proc.kill()
                    await proc.wait()
        assert len(list(root.glob("profile-*/settings.bin"))) == 1
