# SPDX-License-Identifier: GPL-3.0-only
"""Compare both image limits on the same isolated Linux candidate and workload."""

import json
import os
import sys
from pathlib import Path

import pytest
from aiohttp import web
from aiohttp.test_utils import TestServer

from boringbrowser import Driver, resource_limits

CHROME = os.getenv("BB_CHROME", "")
pytestmark = pytest.mark.skipif(
    not sys.platform.startswith("linux")
    or os.getenv("BB_TEST_NATIVE_IMAGES") != "1"
    or not Path(CHROME).is_absolute(),
    reason="Requires isolated Linux candidate, BB_TEST_NATIVE_IMAGES=1 and absolute BB_CHROME",
)

IMAGES = ("/1023", "/1024", "/1025", "/chunked")


def site(hits):
    async def serve(request):
        path = request.path
        headers = {"Cache-Control": "no-store"}
        if path == "/":
            return web.Response(
                text="".join(f'<img src="{src}">' for src in IMAGES)
                + '<audio preload="auto" src="/audio"></audio>',
                content_type="text/html",
                headers=headers,
            )
        hits.add(path)
        if path not in IMAGES:
            # Both a blocked request and a 404 settle the silent audio probe.
            return web.Response(status=404, headers=headers)
        headers["Content-Type"] = "image/svg+xml"
        size = 4096 if path == "/chunked" else int(path[1:])
        body = b'<svg xmlns="http://www.w3.org/2000/svg" width="1" height="1"/>'.ljust(
            size
        )
        if path == "/chunked":
            response = web.StreamResponse(headers=headers)
            response.enable_chunked_encoding()
            await response.prepare(request)
            await response.write(body)
            await response.write_eof()
            return response
        return web.Response(body=body, headers=headers)

    app = web.Application()
    app.router.add_get("/{name:.*}", serve)
    return TestServer(app, host="127.0.0.1")


async def check_page(page, hits, limited, media):
    await page.wait_for_load_state()
    await page.wait_for_function("!!document.querySelector('audio')?.error")
    widths = await page.locator("img").evaluate_all("a => a.map(i => i.naturalWidth)")
    assert widths == ([1, 0, 0, 1] if limited else [1, 1, 1, 1])
    assert set(IMAGES) <= hits
    assert ("/audio" in hits) == (not media)
    hits.clear()


async def browser_arguments(browser):
    session = await browser.new_browser_cdp_session()
    try:
        return (await session.send("Browser.getBrowserCommandLine"))["arguments"]
    finally:
        await session.detach()


def image_features(args):
    return [
        feature
        for arg in args
        if arg.startswith("--enable-features=")
        for feature in arg.partition("=")[2].split(",")
        if feature.startswith("ImageResponseLimit")
    ]


@pytest.mark.parametrize("native", [False, True], ids=["cdp", "native"])
async def test_candidate_image_limit(tmp_path, monkeypatch, native):
    monkeypatch.setenv("BB_NATIVE_IMAGE_LIMIT", "1" if native else "0")
    install = resource_limits.enable_resource_limits
    calls, hits = [], set()

    async def record(browser, limit_kib=0, *, block_media=False):
        calls.append((limit_kib, block_media))
        return await install(browser, limit_kib, block_media=block_media)

    monkeypatch.setattr(resource_limits, "enable_resource_limits", record)
    async with site(hits) as server, Driver(tmp_path, executable=CHROME) as driver:
        url = str(server.make_url("/"))
        profile = driver.configure(mode="persistent", urls=[url])
        limit = {"blockImages": True, "imageLimitKiB": 1}
        for options in ({}, limit, {**limit, "blockMedia": True}, {}):
            limited = "imageLimitKiB" in options
            media = options.get("blockMedia", False)
            driver.configure(profile, browsing=options)
            calls.clear()
            async with await driver.launch(profile, full_browser=True) as task:
                assert image_features(await browser_arguments(task.browser)) == (
                    ["ImageResponseLimit:max_bytes/1024"] if limited and native else []
                )
                await check_page(task.page, hits, limited, media)
                async with await task.new_context() as context:
                    page = await context.new_page()
                    await page.goto(url)
                    await check_page(page, hits, limited, media)
            kib = int(limited and not native)
            assert calls == ([(kib, media)] if kib or media else [])


@pytest.mark.skipif(
    os.getenv("BB_TEST_DESKTOP") != "1" or not os.getenv("DISPLAY"),
    reason="Requires the candidate's Xvfb desktop",
)
async def test_headed_mv3_with_native_image_limit(tmp_path, monkeypatch):
    """A local MV3 worker must answer its content script on the filtered page."""
    expected = os.environ["BB_EXPECTED_VERSION"]
    monkeypatch.setenv("BB_NATIVE_IMAGE_LIMIT", "1")
    extension = tmp_path / "extension"
    extension.mkdir()
    (extension / "manifest.json").write_text(
        json.dumps(
            {
                "manifest_version": 3,
                "name": "Desktop fixture",
                "version": "1.0",
                "background": {"service_worker": "worker.js"},
                "content_scripts": [
                    {"matches": ["http://127.0.0.1/*"], "js": ["content.js"]}
                ],
            }
        )
    )
    (extension / "worker.js").write_text(
        """chrome.runtime.onMessage.addListener((message, sender, reply) => {
            if (message === "ping") reply("pong");
        });"""
    )
    (extension / "content.js").write_text(
        """chrome.runtime.sendMessage("ping", reply => {
            if (reply === "pong") document.documentElement.dataset.mv3 = "ready";
        });"""
    )
    hits = set()
    async with (
        site(hits) as server,
        Driver(tmp_path / "data", executable=CHROME) as driver,
        await driver.launch(
            headed=True,
            extensions=[extension],
            browsing={"blockImages": True, "imageLimitKiB": 1},
        ) as task,
    ):
        assert task.browser.version == expected
        assert task.page.viewport_size is None
        args = await browser_arguments(task.browser)
        assert not {"--headless", "--no-sandbox"} & {a.split("=", 1)[0] for a in args}
        assert image_features(args) == ["ImageResponseLimit:max_bytes/1024"]
        await task.page.goto(str(server.make_url("/")))
        await task.page.locator('html[data-mv3="ready"]').wait_for(timeout=10000)
        await check_page(task.page, hits, limited=True, media=False)
